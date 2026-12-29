"""Wave 16 security & correctness regression tests for identity, attestering, webhooks,
notifications, audit, status, server_errors, altinn, frister, crm, byraa, kontohjelp, and klima.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth import tokens as auth_tokens
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.altinn import dialoger as dialoger_domain
from myntos.domain.altinn import service as systemuser_domain
from myntos.domain.attestering import service as attestering_service
from myntos.domain.attestering.errors import (
    ApprovalConflictError,
    ApprovalForbiddenError,
    ApprovalRequiredBeforePaymentError,
    InvalidApprovalError,
)
from myntos.domain.attestering.models import (
    DocumentKind,
    RequiredApproverRole,
    RuleDocumentKind,
)
from myntos.domain.byraa import service as byraa_service
from myntos.domain.crm import service as crm_service
from myntos.domain.frister.rules import Kind, Recipient
from myntos.domain.frister.skatteetaten_overlay import merge_skatteetaten_frister
from myntos.domain.frister.types import DoneBy, Frist
from myntos.domain.identity import email_tokens
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    InvalidInvitationError,
    LastOwnerError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    CompanyMembership,
    EmailTokenPurpose,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    OrganizationInvitation,
    OrganizationRole,
    User,
    UserIdentity,
)
from myntos.domain.klima import service as klima_service
from myntos.domain.kontohjelp import catalogue as kontohjelp_catalogue
from myntos.domain.ledger import parties as ledger_parties
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.notifications import service as notifications_service
from myntos.domain.notifications import transport as push_transport
from myntos.domain.notifications.models import (
    NotificationCategory,
    NotificationPreference,
    PushDevice,
    PushPlatform,
)
from myntos.domain.reise.rates import RATES_BY_YEAR, DiettType
from myntos.domain.server_errors import recorder as err_recorder
from myntos.domain.server_errors import service as err_service
from myntos.domain.status import service as status_service
from myntos.domain.status.models import IncidentImpact, IncidentStatus, StatusIncident
from myntos.domain.webhooks import delivery as webhook_delivery
from myntos.domain.webhooks import service as webhook_service
from myntos.domain.webhooks import ssrf as webhook_ssrf
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.models import WebhookDelivery
from myntos.integrations.altinn import dialogporten
from tests.conftest import PASSWORD, register, write

D = Decimal
THIS_YEAR = utc_now().year


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _in_app(client: TestClient, fn: Any) -> Any:
    sessions = _sessions(client)
    assert client.portal is not None

    async def runner() -> Any:
        async with sessions() as db:
            res = await fn(db)
            await db.commit()
            return res

    return client.portal.call(runner)


def _setup_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = "910000004",
    name: str = "Wave16 Test AS",
) -> tuple[dict[str, Any], int]:
    session = register(client, email, full_name="Eier Test")
    org_id = session["memberships"][0]["organization_id"]
    created = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": THIS_YEAR,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": True,
            "bank_account": "15062033158",
        },
    )
    assert created.status_code == 201, created.text
    return session, int(created.json()["id"])


def _join_member(
    client: TestClient,
    company_id: int,
    *,
    email: str,
    role: str,
    full_name: str,
) -> tuple[dict[str, Any], int]:
    new_user = register(client, email, full_name=full_name)
    uid = int(new_user["user"]["id"])

    async def work(db: AsyncSession) -> None:
        await identity_service.grant_company_access(
            db,
            company_id=company_id,
            user_id=uid,
            role=OrganizationRole(role),
        )

    _in_app(client, work)
    return new_user, uid


def _make_attempt(
    user_id: int,
    *,
    state: str,
    consumed: bool = False,
    intent: OAuthIntent = OAuthIntent.LINK,
) -> OAuthLoginAttempt:
    now = utc_now()
    return OAuthLoginAttempt(
        provider=IdentityProvider.APPLE,
        state=state,
        nonce="n-" + state,
        code_verifier="v" * 48,
        created_at=now,
        expires_at=now + timedelta(minutes=15),
        consumed_at=now if consumed else None,
        intent=intent,
        user_id=user_id,
    )


def test_w16_4_pending_oauth_attempts_purged_on_credential_invalidation(
    client: TestClient,
) -> None:
    """#4: Unconsumed OAuthLoginAttempt rows die on password change/reset/email-change/switch."""
    sess, _ = _setup_company(client, email="oauth4@example.no")
    uid = int(sess["user"]["id"])

    async def work(db: AsyncSession) -> None:
        user = await db.scalar(select(User).where(User.id == uid))
        assert user is not None

        # 1. change_password purges pending attempt, keeps consumed replay row.
        db.add_all(
            [
                _make_attempt(uid, state="s-pw-change-pending"),
                _make_attempt(uid, state="s-pw-change-consumed", consumed=True),
            ]
        )
        await db.flush()
        await identity_service.change_password(db, user, current=PASSWORD, new="NewStrongPass!234")
        states = set(
            await db.scalars(
                select(OAuthLoginAttempt.state).where(OAuthLoginAttempt.user_id == uid)
            )
        )
        assert states == {"s-pw-change-consumed"}

        # 2. reset_password purges pending attempt.
        reset_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        db.add(_make_attempt(uid, state="s-reset-pending"))
        await db.flush()
        await email_tokens.reset_password(db, token=reset_link.token, new_password="ResetPass!5678")
        states = set(
            await db.scalars(
                select(OAuthLoginAttempt.state).where(OAuthLoginAttempt.user_id == uid)
            )
        )
        assert states == {"s-pw-change-consumed"}

        # 3. confirm_email_change purges pending attempt.
        change_link = await email_tokens.request_email_change(
            db, user, new_email="oauth4-new@example.no"
        )
        assert change_link is not None
        db.add(_make_attempt(uid, state="s-email-change-pending"))
        await db.flush()
        await email_tokens.confirm_email_change(db, token=change_link.token)
        states = set(
            await db.scalars(
                select(OAuthLoginAttempt.state).where(OAuthLoginAttempt.user_id == uid)
            )
        )
        assert states == {"s-pw-change-consumed"}

        # 4. complete_switch_to_email purges pending attempt.
        db.add(
            UserIdentity(
                user_id=uid,
                provider=IdentityProvider.BANKID,
                subject="bankid-sub-4",
            )
        )
        await db.flush()
        switch_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.SWITCH_TO_PASSWORD)
        db.add(_make_attempt(uid, state="s-switch-pending"))
        await db.flush()
        await email_tokens.complete_switch_to_email(
            db, token=switch_link.token, new_password="SwitchedPass!999"
        )
        states = set(
            await db.scalars(
                select(OAuthLoginAttempt.state).where(OAuthLoginAttempt.user_id == uid)
            )
        )
        assert states == {"s-pw-change-consumed"}

    _in_app(client, work)


def test_w16_17_18_97_member_locks_and_invitation_guards(client: TestClient) -> None:
    """#17, #18, #97: last-owner reload, owner-invite protection, and atomic accept."""
    owner_sess, cid = _setup_company(client, email="owner17@example.no", orgnr="910000012")
    owner_uid = int(owner_sess["user"]["id"])
    _, admin_uid = _join_member(
        client, cid, email="admin17@example.no", role="admin", full_name="Admin 17"
    )
    _, invitee_uid = _join_member(
        client, cid, email="invitee97@example.no", role="viewer", full_name="Invitee 97"
    )
    # Remove invitee so they can accept a fresh invitation.
    _in_app(
        client,
        lambda db: _remove_membership_raw(db, cid, invitee_uid),
    )

    async def work(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        admin_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=admin_uid
        )
        # #17: Last owner cannot demote or remove themselves.
        with pytest.raises(LastOwnerError):
            await identity_service.change_member_role(
                db, actor=owner_mem, target=owner_mem, role=OrganizationRole.ADMIN
            )
        with pytest.raises(LastOwnerError):
            await identity_service.remove_member(db, actor=owner_mem, target=owner_mem)

        # #18: Owner invites an address as OWNER; ADMIN cannot supersede it.
        owner_inv, owner_tok = await identity_service.invite_member(
            db,
            company=comp,
            actor=owner_mem,
            email="newowner18@example.no",
            role=OrganizationRole.OWNER,
        )
        with pytest.raises(PermissionDeniedError):
            await identity_service.invite_member(
                db,
                company=comp,
                actor=admin_mem,
                email="newowner18@example.no",
                role=OrganizationRole.MEMBER,
            )
        still_there = await db.scalar(
            select(OrganizationInvitation.id).where(OrganizationInvitation.id == owner_inv.id)
        )
        assert still_there == owner_inv.id

        # #18: portal_only blocks superseding a non-employee invitation.
        admin_inv, _ = await identity_service.invite_member(
            db,
            company=comp,
            actor=owner_mem,
            email="staff18@example.no",
            role=OrganizationRole.MEMBER,
        )
        with pytest.raises(PermissionDeniedError):
            await identity_service.invite_member(
                db,
                company=comp,
                actor=owner_mem,
                email="staff18@example.no",
                role=OrganizationRole.EMPLOYEE,
                portal_only=True,
            )
        assert (
            await db.scalar(
                select(OrganizationInvitation.id).where(OrganizationInvitation.id == admin_inv.id)
            )
            == admin_inv.id
        )

        # #97: Resending rotates token; old token fails atomically on accept.
        inv97, old_tok = await identity_service.invite_member(
            db,
            company=comp,
            actor=owner_mem,
            email="invitee97@example.no",
            role=OrganizationRole.MEMBER,
        )
        _, new_tok = await identity_service.resend_invitation(
            db, company_id=cid, invitation_id=inv97.id, actor=owner_mem
        )
        invitee_user = await db.scalar(select(User).where(User.id == invitee_uid))
        assert invitee_user is not None
        with pytest.raises(InvalidInvitationError):
            await identity_service.accept_invitation(db, token=old_tok, user=invitee_user)
        membership = await identity_service.accept_invitation(db, token=new_tok, user=invitee_user)
        assert membership.role is OrganizationRole.MEMBER
        # Double-accept fails cleanly.
        with pytest.raises(InvalidInvitationError):
            await identity_service.accept_invitation(db, token=new_tok, user=invitee_user)
        _ = owner_tok

    _in_app(client, work)


async def _remove_membership_raw(db: AsyncSession, company_id: int, user_id: int) -> None:
    mem = await db.scalar(
        select(CompanyMembership).where(
            CompanyMembership.company_id == company_id,
            CompanyMembership.user_id == user_id,
        )
    )
    if mem is not None:
        await db.delete(mem)


def test_w16_19_20_21_108_attestering_strictest_union_and_owner_rules(
    client: TestClient,
) -> None:
    """#19, #20, #21, #108: OWNER approver enforcement, fallback, inactive users, and re-check."""
    owner_sess, cid = _setup_company(client, email="owner19@example.no", orgnr="910000020")
    owner_uid = int(owner_sess["user"]["id"])
    _, admin_uid = _join_member(
        client, cid, email="admin19@example.no", role="admin", full_name="Admin 19"
    )
    _, owner2_uid = _join_member(
        client, cid, email="owner2_19@example.no", role="owner", full_name="Owner Two"
    )
    _, inactive_uid = _join_member(
        client, cid, email="inactive108@example.no", role="member", full_name="Inactive 108"
    )

    async def work(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        owner = await db.scalar(select(User).where(User.id == owner_uid))
        admin = await db.scalar(select(User).where(User.id == admin_uid))
        owner2 = await db.scalar(select(User).where(User.id == owner2_uid))
        inactive = await db.scalar(select(User).where(User.id == inactive_uid))
        assert comp and owner and admin and owner2 and inactive

        # #108: Deactivated user cannot be pinned as designated approver.
        inactive.is_active = False
        await db.flush()
        with pytest.raises(InvalidApprovalError):
            await attestering_service.create_rule(
                db,
                comp,
                owner,
                attestering_service.RuleCreateInput(
                    name="Inaktiv godkjenner",
                    required_role=RequiredApproverRole.MEMBER,
                    approver_user_id=inactive_uid,
                ),
                actor_role=OrganizationRole.OWNER,
            )

        # #19: OWNER rule rejects non-owner designated approver.
        with pytest.raises(InvalidApprovalError):
            await attestering_service.create_rule(
                db,
                comp,
                owner,
                attestering_service.RuleCreateInput(
                    name="Eier-regel med admin",
                    required_role=RequiredApproverRole.OWNER,
                    approver_user_id=admin_uid,
                ),
                actor_role=OrganizationRole.OWNER,
            )

        # #20: Non-owner cannot create or update OWNER rule (and actor_role is required).
        with pytest.raises(ApprovalForbiddenError):
            await attestering_service.create_rule(
                db,
                comp,
                admin,
                attestering_service.RuleCreateInput(
                    name="Admin prøver eier-regel",
                    required_role=RequiredApproverRole.OWNER,
                ),
                actor_role=OrganizationRole.ADMIN,
            )

        # #21: Blocking lenient rule with approver=None must NOT shadow designated approver rule.
        supplier = await ledger_parties.create_party(
            db, company=comp, party_type=PartyType.LEVERANDOR, name="Attest Lev AS"
        )
        r_desig = await attestering_service.create_rule(
            db,
            comp,
            owner,
            attestering_service.RuleCreateInput(
                name="Utpekt eier2",
                priority=50,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                required_role=RequiredApproverRole.OWNER,
                approver_user_id=owner2_uid,
                block_payment_until_approved=False,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        await attestering_service.create_rule(
            db,
            comp,
            owner,
            attestering_service.RuleCreateInput(
                name="Generell sperre",
                priority=10,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                required_role=RequiredApproverRole.ADMIN,
                block_payment_until_approved=True,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        inv = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=supplier.id,
            invoice_number="ATT-W16-1",
            invoice_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 31),
            description="Test",
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=D("5000.00"),
                    tax_code="1",
                )
            ],
            created_by_user_id=admin.id,
        )
        eff = await attestering_service.evaluate_effective_rules(
            db, comp, document_kind=DocumentKind.LEVERANDORFAKTURA, amount=D("5000.00")
        )
        assert eff is not None
        assert eff.primary_rule.id == r_desig.id
        assert owner2_uid in eff.designated_approver_ids
        assert eff.block_payment_until_approved is True

        req = await attestering_service.submit_for_approval(
            db,
            comp,
            admin,
            role=OrganizationRole.ADMIN,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            document_id=inv.id,
        )
        # Deactivate owner2 -> ADMIN must NOT be allowed as fallback on OWNER rule!
        owner2.is_active = False
        await db.flush()
        with pytest.raises(ApprovalForbiddenError):
            await attestering_service.approve_request(
                db,
                comp,
                admin,
                req.id,
                role=OrganizationRole.ADMIN,
            )
        # Owner CAN approve as fallback on OWNER rule.
        approved = await attestering_service.approve_request(
            db,
            comp,
            owner,
            req.id,
            role=OrganizationRole.OWNER,
        )
        assert approved.status.value == "godkjent"

        # #21: Adding a stricter 2-approver rule post-approval blocks payment in _guards.py.
        owner2.is_active = True
        await db.flush()
        await attestering_service.create_rule(
            db,
            comp,
            owner,
            attestering_service.RuleCreateInput(
                name="Ny strengere 2-trinns",
                priority=1,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                required_role=RequiredApproverRole.OWNER,
                require_two_approvers=True,
                block_payment_until_approved=True,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        with pytest.raises(ApprovalRequiredBeforePaymentError):
            await attestering_service.assert_supplier_invoice_approved_for_payment(db, comp, inv)
        # And resubmitting is no longer blocked as duplicate once rules tightened.
        re_req = await attestering_service.submit_for_approval(
            db,
            comp,
            admin,
            role=OrganizationRole.ADMIN,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            document_id=inv.id,
        )
        assert re_req.required_approvals == 2
        with pytest.raises(ApprovalConflictError):
            # Calling submit_for_approval while open still raises conflict.
            await attestering_service.submit_for_approval(
                db,
                comp,
                admin,
                role=OrganizationRole.ADMIN,
                document_kind=DocumentKind.LEVERANDORFAKTURA,
                document_id=inv.id,
            )

    _in_app(client, work)


def test_w16_35_99_webhook_sweep_lease_and_ssrf_timeout(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#35, #99: sweep excludes webhook.test and respects leases; SSRF bounds DNS & IP count."""
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("WEBHOOK_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    _, cid = _setup_company(client, email="wh35@example.no", orgnr="910000039")
    ep = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/webhooks",
        json={
            "name": "W16 Hook",
            "url": "https://hooks.example.com/w16",
            "events": ["faktura.utstedt"],
        },
    ).json()["endpoint"]
    ep_id = int(ep["id"])
    sessions = _sessions(client)

    async def seed(db: AsyncSession) -> tuple[int, int]:
        old = utc_now() - timedelta(minutes=5)
        test_row = WebhookDelivery(
            company_id=cid,
            endpoint_id=ep_id,
            event_type=webhook_service.WEBHOOK_TEST_EVENT,
            event_id="test-evt-35",
            payload_json="{}",
            status="queued",
            attempts=0,
            created_at=old,
        )
        leased_row = WebhookDelivery(
            company_id=cid,
            endpoint_id=ep_id,
            event_type="faktura.utstedt",
            event_id="leased-evt-35",
            payload_json="{}",
            status="queued",
            attempts=1,
            error_code=webhook_delivery._format_lease_marker(utc_now()),
            created_at=old,
        )
        db.add_all([test_row, leased_row])
        await db.flush()
        return test_row.id, leased_row.id

    test_id, leased_id = _in_app(client, seed)

    called = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called += 1
        return httpx.Response(200)

    async def run_sweep() -> int:
        return await webhook_delivery.sweep_queued_deliveries(
            sessions,
            min_age_seconds=0,
            transport=httpx.MockTransport(handler),
        )

    assert client.portal is not None
    swept = client.portal.call(run_sweep)
    assert swept == 0
    assert called == 0

    # #99: DNS timeout raises InvalidWebhookUrlError instead of hanging forever.
    def slow_resolver(_host: str, _port: int) -> list[Any]:
        time.sleep(0.5)
        return []

    async def run_slow_dns() -> None:
        with pytest.raises(InvalidWebhookUrlError):
            await webhook_ssrf.verify_host_addresses_async(
                "https://slow.example.com/hook",
                resolver=slow_resolver,
                dns_timeout=0.1,
            )

    client.portal.call(run_slow_dns)

    # Confirm rows stayed untouched.
    async def check(db: AsyncSession) -> None:
        r_test = await db.get(WebhookDelivery, test_id)
        r_leased = await db.get(WebhookDelivery, leased_id)
        assert r_test is not None and r_test.status == "queued" and r_test.attempts == 0
        assert r_leased is not None and r_leased.status == "queued" and r_leased.attempts == 1

    _in_app(client, check)


def test_w16_100_170_notifications_attestering_and_device_cap(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#100: attestering push matches exact OWNER role & designated member; #170: 20-device cap."""
    owner_sess, cid = _setup_company(client, email="owner100@example.no", orgnr="910000047")
    owner_uid = int(owner_sess["user"]["id"])
    _, admin_uid = _join_member(
        client, cid, email="admin100@example.no", role="admin", full_name="Admin 100"
    )
    _, member_uid = _join_member(
        client, cid, email="member100@example.no", role="member", full_name="Member 100"
    )

    pushed_users: list[int] = []

    async def fake_send(
        device: PushDevice,
        payload: push_transport.PushPayload,
        settings: Any,
    ) -> push_transport.DeliveryOutcome:
        pushed_users.append(device.user_id)
        return push_transport.DeliveryOutcome(sent=True, provider="fake")

    monkeypatch.setattr(push_transport, "_sender_override", fake_send)
    monkeypatch.setenv("PUSH_NOTIFICATIONS_ENABLED", "true")
    get_settings.cache_clear()

    async def work(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        owner = await db.scalar(select(User).where(User.id == owner_uid))
        admin = await db.scalar(select(User).where(User.id == admin_uid))
        member = await db.scalar(select(User).where(User.id == member_uid))
        assert comp and owner and admin and member

        for u, tok in ((owner, "t-owner"), (admin, "t-admin"), (member, "t-member")):
            db.add(
                PushDevice(
                    user_id=u.id,
                    installation_id=f"inst-{u.id}-0001",
                    platform=PushPlatform.IOS.value,
                    expo_push_token=f"ExponentPushToken[{tok}]",
                    is_active=True,
                )
            )
            db.add(NotificationPreference(user_id=u.id))
        await db.flush()

        sup = await ledger_parties.create_party(
            db, company=comp, party_type=PartyType.LEVERANDOR, name="Push Lev AS"
        )
        # Rule 1: OWNER only -> only owner (not admin!) should be pushed.
        r_owner = await attestering_service.create_rule(
            db,
            comp,
            owner,
            attestering_service.RuleCreateInput(
                name="Eier-push",
                priority=10,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                required_role=RequiredApproverRole.OWNER,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        inv1 = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=sup.id,
            invoice_number="P-100-1",
            invoice_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 31),
            description="Test 1",
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=D("1000.00"),
                    tax_code="1",
                )
            ],
            created_by_user_id=member.id,
        )
        req1 = await attestering_service.submit_for_approval(
            db,
            comp,
            member,
            role=OrganizationRole.MEMBER,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            document_id=inv1.id,
        )
        pushed_users.clear()
        await notifications_service.notify_attestering_request(
            db, company_id=cid, request_id=req1.id
        )
        assert pushed_users == [owner_uid]

        # Rule 2: ADMIN rule with designated member -> push member (no org:manage intersection).
        await attestering_service.update_rule(
            db,
            comp,
            r_owner.id,
            attestering_service.RuleUpdateInput(active=False),
            actor_role=OrganizationRole.OWNER,
        )
        await attestering_service.create_rule(
            db,
            comp,
            owner,
            attestering_service.RuleCreateInput(
                name="Utpekt medlem",
                priority=5,
                document_kind=RuleDocumentKind.LEVERANDORFAKTURA,
                min_amount=D("5000.00"),
                required_role=RequiredApproverRole.ADMIN,
                approver_user_id=member_uid,
            ),
            actor_role=OrganizationRole.OWNER,
        )
        inv2 = await leverandor_service.register_supplier_invoice(
            db,
            company=comp,
            party_id=sup.id,
            invoice_number="P-100-2",
            invoice_date=date(THIS_YEAR, 3, 1),
            due_date=date(THIS_YEAR, 3, 31),
            description="Test 2",
            lines=[
                leverandor_service.SupplierInvoiceLineInput(
                    type_code="kontorrekvisita",
                    gross_amount=D("6000.00"),
                    tax_code="1",
                )
            ],
            created_by_user_id=admin.id,
        )
        req2 = await attestering_service.submit_for_approval(
            db,
            comp,
            admin,
            role=OrganizationRole.ADMIN,
            document_kind=DocumentKind.LEVERANDORFAKTURA,
            document_id=inv2.id,
        )
        pushed_users.clear()
        await notifications_service.notify_attestering_request(
            db, company_id=cid, request_id=req2.id
        )
        assert pushed_users == [member_uid]

        # #170: Registering 25 devices caps stored PushDevice rows at 20.
        for i in range(25):
            await notifications_service.register_device(
                db,
                member,
                installation_id=f"devcap-{i:04d}-1234",
                platform=PushPlatform.IOS,
                expo_push_token=f"ExponentPushToken[cap-{i:04d}]",
            )
        devices = await notifications_service.list_devices(db, member)
        assert len(devices) == 20
        _ = NotificationCategory.APPROVALS

    _in_app(client, work)


def test_w16_115_116_172_173_174_175_176_177_178_179(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify remaining MED/LOW Wave 16 domain fixes in one fast pass."""
    owner_sess, cid = _setup_company(client, email="misc16@example.no", orgnr="910000055")
    owner_uid = int(owner_sess["user"]["id"])

    # #116 & #177: kontohjelp rates and VAT kode 5.
    diett = next(e for e in kontohjelp_catalogue.SCENARIOS if e.id == "diett-reisegodtgjorelse")
    hotel_2026 = int(RATES_BY_YEAR[2026].diett[DiettType.OVER_HOTELL].tax_free)
    assert f"{hotel_2026} kr/døgn" in diett.summary
    assert "678 kr/døgn" not in diett.summary
    salg = next(e for e in kontohjelp_catalogue.SCENARIOS if e.id == "salgsinntekt-faktura")
    assert "kode 5" in salg.vat_rule.lower()

    # #179: merge_skatteetaten_frister keeps past-deadline awaiting-A03 A_MELDING rows.
    today = date(2026, 6, 15)
    awaiting = Frist(
        kind=Kind.A_MELDING,
        deadline=date(2026, 5, 5),
        label="A-melding for april 2026",
        year=2026,
        recipient=Recipient.SKATTEETATEN,
        files_from_myntos=True,
        done=True,
        done_by=DoneBy.MYNTOS,
        note="Sendt fra Myntos, venter på tilbakemelding (A03) fra Skatteetaten.",
        termin=4,
    )
    merged = merge_skatteetaten_frister([awaiting], [], today)
    assert awaiting in merged

    # #172: ErrorRecorder caps retry map size.
    rec = err_recorder.ErrorRecorder()
    now = utc_now()
    many = [
        err_recorder.Occurrence(
            fingerprint=f"fp-{i:05d}",
            logger="myntos.test",
            template="boom",
            route=None,
            exception="ValueError",
            causes=[],
            frames=[],
            first_seen_at=now,
            last_seen_at=now,
        )
        for i in range(err_recorder.MAX_RETRY_MAP_SIZE + 50)
    ]
    rec.put_back_with_retry_cap(many)
    assert len(rec._failed_attempts) <= err_recorder.MAX_RETRY_MAP_SIZE

    async def work(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None

        # #115 & #175: byraa checklist lock + bounded voucher comments.
        cl = await byraa_service.create_checklist(
            db,
            company=comp,
            created_by_user_id=owner_uid,
            period_label=f"{THIS_YEAR}-T1",
            checklist_kind="mva",
        )
        updated_cl = await byraa_service.update_checklist(
            db, company=comp, checklist_id=cl.id, title="Oppdatert sjekkliste"
        )
        assert updated_cl.title == "Oppdatert sjekkliste"
        journal = await db.scalar(select(Journal).where(Journal.company_id == cid))
        assert journal is not None
        acc_bank = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "1920")
        )
        acc_sales = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "3000")
        )
        acc_fin = await db.scalar(
            select(Account).where(Account.company_id == cid, Account.account_number == "8050")
        )
        assert acc_bank is not None and acc_sales is not None and acc_fin is not None
        tx_date = date(THIS_YEAR, 3, 1)
        tx = Transaction(
            journal_id=journal.id,
            transaction_id="W16-1",
            transaction_date=tx_date,
            gl_posting_date=tx_date,
            financial_year=THIS_YEAR,
            period=tx_date.month,
            description="Salg og renteinntekt",
            posted_at=utc_now(),
            created_by_user_id=owner_uid,
        )
        db.add(tx)
        await db.flush()
        db.add_all(
            [
                TransactionLine(
                    transaction_pk=tx.id,
                    record_id="1",
                    account_id=acc_bank.id,
                    description="Innbetaling",
                    debit=D("1200.00"),
                    credit=D("0.00"),
                ),
                TransactionLine(
                    transaction_pk=tx.id,
                    record_id="2",
                    account_id=acc_sales.id,
                    description="Salgsinntekt",
                    debit=D("0.00"),
                    credit=D("1000.00"),
                ),
                TransactionLine(
                    transaction_pk=tx.id,
                    record_id="3",
                    account_id=acc_fin.id,
                    description="Renteinntekt",
                    debit=D("0.00"),
                    credit=D("200.00"),
                ),
            ]
        )
        await db.flush()
        for i in range(5):
            await byraa_service.create_voucher_comment(
                db,
                company=comp,
                transaction_pk=tx.id,
                author_user_id=owner_uid,
                body=f"Kommentar {i}",
            )
        limited = await byraa_service.list_voucher_comments(db, company=comp, limit=2)
        assert len(limited) == 2

        # #174: klima excludes class 80xx financial income from Driftsinntekter.
        report = await klima_service.build_climate_report(
            db, company=comp, financial_year=THIS_YEAR
        )
        assert report.revenue_nok == D("1000.00")

        # #176: crm contact is_primary switches cleanly.
        party = await ledger_parties.create_party(
            db, company=comp, party_type=PartyType.KUNDE, name="CRM Kunde AS"
        )
        c1 = await crm_service.create_contact(
            db, company=comp, party_id=party.id, full_name="Første", is_primary=True
        )
        c2 = await crm_service.create_contact(
            db, company=comp, party_id=party.id, full_name="Andre", is_primary=True
        )
        await db.refresh(c1)
        assert c1.is_primary is False and c2.is_primary is True

        # #173: resolved incident started >90d ago but resolved recently stays visible.
        old_start = datetime.now(UTC) - timedelta(days=120)
        recent_end = datetime.now(UTC) - timedelta(days=2)
        db.add(
            StatusIncident(
                title="Langvarig hendelse",
                body="Løst nylig.",
                status=IncidentStatus.RESOLVED.value,
                impact=IncidentImpact.MINOR.value,
                affected_components=["api"],
                started_at=old_start,
                resolved_at=recent_end,
            )
        )
        await db.flush()
        snap = await status_service.build_public_status(db)
        assert any(inc.title == "Langvarig hendelse" for inc in snap.recent_incidents)

        # #172: server_errors.store upsert handles duplicate fingerprints cleanly.
        occ = err_recorder.Occurrence(
            fingerprint="w16-upsert-fp",
            logger="myntos.test",
            template="upsert test",
            route="/api/v1/test",
            exception="RuntimeError",
            causes=[],
            frames=[],
            first_seen_at=now,
            last_seen_at=now,
        )
        await err_service.store(db, [occ, occ])

    _in_app(client, work)

    # #178: dialoger.list_for_company drops items with empty party.
    class _StubToken:
        async def get_access_token(self, *args: Any, **kwargs: Any) -> str:
            return "tok"

    async def _fake_list_dialogs(*args: Any, **kwargs: Any) -> dialogporten.DialogListPage:
        return dialogporten.DialogListPage(
            items=(
                dialogporten.DialogSummary(
                    dialog_id="11111111-1111-1111-1111-111111111111",
                    org="skd",
                    service_resource="urn:altinn:resource:test",
                    party="",
                    title="Missing party",
                    summary=None,
                    sender_name="Skatteetaten",
                    status="New",
                    extended_status=None,
                    created_at=None,
                    updated_at=None,
                    due_at=None,
                    has_unopened_content=False,
                    is_unread=True,
                    from_service_owner_transmissions_count=0,
                    altinn_url="https://af.altinn.no",
                ),
                dialogporten.DialogSummary(
                    dialog_id="22222222-2222-2222-2222-222222222222",
                    org="skd",
                    service_resource="urn:altinn:resource:test",
                    party="urn:altinn:organization:identifier-no:910000055",
                    title="Matching party",
                    summary=None,
                    sender_name="Skatteetaten",
                    status="New",
                    extended_status=None,
                    created_at=None,
                    updated_at=None,
                    due_at=None,
                    has_unopened_content=False,
                    is_unread=True,
                    from_service_owner_transmissions_count=0,
                    altinn_url="https://af.altinn.no",
                ),
            ),
            has_next_page=False,
            continuation_token=None,
        )

    monkeypatch.setattr(dialoger_domain, "is_dialogporten_available", lambda _cfg=None: True)
    monkeypatch.setattr(dialoger_domain, "get_token_provider", _StubToken)
    monkeypatch.setattr(dialogporten, "list_dialogs", _fake_list_dialogs)

    async def _stub_sysuser(*args: Any, **kwargs: Any) -> Any:
        class _SU:
            external_ref = "ref-178"

        return _SU()

    monkeypatch.setattr(systemuser_domain, "approved_for_company", _stub_sysuser)

    async def check_dialoger(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        comp.verified_at = utc_now()
        await db.flush()
        res = await dialoger_domain.list_for_company(db, company=comp)
        assert [i.title for i in res.items] == ["Matching party"]

    _in_app(client, check_dialoger)

    # #173: cache invalidation is NOT bumped before commit / on rollback.
    v_before = status_service.public_status_cache_version()
    sessions = _sessions(client)
    assert client.portal is not None

    async def check_rollback_no_invalidate() -> None:
        async with sessions() as db:
            await status_service.create_incident(
                db,
                title="Rulles tilbake",
                body="Skal ikke ugyldiggjøre cache.",
                status=IncidentStatus.INVESTIGATING,
                impact=IncidentImpact.MINOR,
                affected_components=["api"],
            )
            assert status_service.public_status_cache_version() == v_before
            await db.rollback()
        assert status_service.public_status_cache_version() == v_before

    client.portal.call(check_rollback_no_invalidate)
    _ = asyncio.sleep
    _ = auth_tokens.hash_token
