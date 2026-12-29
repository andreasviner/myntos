"""Pass-3 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oidc import OidcProfile
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity import email_tokens, provider_signup, totp_service
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    EmailAlreadyRegisteredError,
    EmailBelongsToBankidAccountError,
    InvalidProviderSignupError,
    NoLinkedAccountError,
    ReleasedEmailMissingError,
    UnverifiedProviderEmailError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyStop,
    EmailTokenPurpose,
    GovernmentLoginAttempt,
    IdentityProvider,
    OrganizationInvitation,
    OrganizationRole,
    PendingProviderSignup,
    User,
    UserGovernmentIdentity,
    UserIdentity,
)
from myntos.domain.ledger.models import Company, CompanyRegisterSnapshot
from myntos.integrations import brreg
from tests.conftest import (
    PASSWORD,
    RecordingMailer,
    agent_header,
    register,
    verify_latest_email,
    write,
)
from tests.test_cashflow_api import create_company
from tests.test_register_access_api import ORGNR, ROLES, UNIT
from tests.test_totp_auth import _enable_totp

KARI = "kari@example.no"
OLA = "ola@example.no"


@pytest.fixture
def totp_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", key)
    get_settings.cache_clear()
    yield key
    get_settings.cache_clear()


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


def _stub_brreg(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/roller"):
            return httpx.Response(200, json=ROLES)
        return httpx.Response(200, json=UNIT)

    monkeypatch.setattr(
        brreg,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


def _seed_gov_state(
    db: AsyncSession,
    *,
    user_id: int,
    full_name: str,
    prefix: str,
    include_used_attempt: bool = False,
) -> None:
    now = utc_now()
    db.add(
        UserGovernmentIdentity(
            user_id=user_id,
            pid=None,
            full_name=full_name,
            acr="idporten-loa-high",
            linked_at=now,
            verified_at=now,
        )
    )
    db.add(
        GovernmentLoginAttempt(
            user_id=user_id,
            state=f"{prefix}-pending-state",
            nonce=f"{prefix}-pending-nonce",
            code_verifier="a" * 43,
            created_at=now,
            expires_at=now + timedelta(minutes=10),
            consumed_at=now,
            sealed_token=b"encrypted-live-token",
            token_expires_at=now + timedelta(minutes=30),
            used_at=None,
        )
    )
    if include_used_attempt:
        db.add(
            GovernmentLoginAttempt(
                user_id=user_id,
                state=f"{prefix}-used-state",
                nonce=f"{prefix}-used-nonce",
                code_verifier="b" * 43,
                created_at=now - timedelta(minutes=5),
                expires_at=now + timedelta(minutes=5),
                consumed_at=now - timedelta(minutes=4),
                sealed_token=b"encrypted-used-token",
                token_expires_at=now + timedelta(minutes=25),
                used_at=now - timedelta(minutes=3),
            )
        )


def test_register_with_access_excludes_expired_invitations_and_inactive_users(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expired/unauthorized invitations and disabled/erased members never show live access."""
    _stub_brreg(monkeypatch)
    kari_session = register(client, KARI, full_name="Kari Nordmann")
    org_id = int(kari_session["memberships"][0]["organization_id"])
    company_resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Fjord Regnskap AS",
            "first_financial_year": 2026,
        },
    )
    assert company_resp.status_code == 201, company_resp.text
    cid = int(company_resp.json()["id"])

    # Invite Andreas by name -> initially shows as "invitert".
    invited = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/invitations",
        json={
            "email": "andreas@example.no",
            "role": "admin",
            "full_name": "Andreas Edvardsen Lindeman",
        },
    )
    assert invited.status_code == 201, invited.text
    inv_id = int(invited.json()["id"])

    def _andreas_role() -> dict[str, Any]:
        reg = client.get(f"/api/v1/companies/{cid}/register")
        assert reg.status_code == 200, reg.text
        roles = {r["name"]: r for r in reg.json()["roles"]}
        return cast(dict[str, Any], roles["Andreas Edvardsen Lindeman"])

    assert _andreas_role()["access"] == "invitert"
    assert _andreas_role()["access_email"] == "andreas@example.no"

    # 1) Expire the invitation -> board table drops back to "ingen" while
    # GET /invitations still lists the row so admins can resend it.
    async def _expire(db: AsyncSession) -> None:
        inv = await db.get(OrganizationInvitation, inv_id)
        assert inv is not None
        inv.created_at = utc_now() - timedelta(days=10)
        inv.expires_at = utc_now() - timedelta(minutes=5)

    _in_app(client, _expire)
    expired_view = _andreas_role()
    assert expired_view["access"] == "ingen"
    assert expired_view["access_email"] is None
    listed_invs = client.get(f"/api/v1/companies/{cid}/invitations").json()
    assert any(item["id"] == inv_id for item in listed_invs)

    # 2) Re-extend expiry, then clear invited_by_user_id (GDPR-erased sender):
    # invitation remains valid per docs/gdpr.md and must still match as "invitert".
    async def _erased_sender_live(db: AsyncSession) -> None:
        inv = await db.get(OrganizationInvitation, inv_id)
        assert inv is not None
        inv.expires_at = utc_now() + timedelta(days=3)
        inv.invited_by_user_id = None

    _in_app(client, _erased_sender_live)
    assert _andreas_role()["access"] == "invitert"

    # 3) Add an inactive admin member who is also the sender of an invitation
    # -> neither the inactive member nor their invitation shows live access.
    ola_client = TestClient(client.app, base_url=str(client.base_url))
    ola_session = register(ola_client, OLA, full_name="Andreas Lindeman")
    ola_id = int(ola_session["user"]["id"])

    async def _attach_and_deactivate_ola(db: AsyncSession) -> None:
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_id, role=OrganizationRole.ADMIN
        )
        inv = await db.get(OrganizationInvitation, inv_id)
        assert inv is not None
        inv.invited_by_user_id = ola_id
        ola = await db.get(User, ola_id)
        assert ola is not None
        ola.is_active = False

    _in_app(client, _attach_and_deactivate_ola)
    inactive_view = _andreas_role()
    assert inactive_view["access"] == "ingen"
    assert inactive_view["access_email"] is None


def test_refresh_company_with_agent_key_aborts_if_key_stopped_during_brreg_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revoking an agent key or disabling agent_access during Brreg I/O aborts refresh."""
    kari_session = register(client, KARI, full_name="Kari Nordmann")
    company = create_company(client, int(kari_session["memberships"][0]["organization_id"]))
    cid = int(company["id"])
    header = agent_header(client, cid, scopes=["read", "write"])

    sessions = _sessions(client)
    original_lookup = brreg.lookup_unit

    # Case 1: revoke key while brreg.lookup_unit is in flight.
    async def _lookup_and_revoke_key(orgnr: str) -> brreg.RegisteredUnit:
        async with sessions() as db:
            key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
            assert key is not None
            key.revoked_at = utc_now()
            key.revoked_reason = AgentKeyStop.PERSON
            await db.commit()
        return brreg.RegisteredUnit(
            orgnr=orgnr,
            name="FJORD REGNSKAP AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Storgata 99",
            postal_code="0184",
            city="OSLO",
            registered_in_vat_register=True,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
        )

    monkeypatch.setattr(brreg, "lookup_unit", _lookup_and_revoke_key)
    monkeypatch.setattr(brreg, "fetch_roles", lambda *a, **k: _async_empty_roles())

    revoked_resp = client.post(f"/api/v1/companies/{cid}/hent", headers=header)
    assert revoked_resp.status_code == 400, revoked_resp.text
    assert revoked_resp.json()["code"] == "agent_key_stopped"

    # Verify the company address & snapshot were NOT mutated by the aborted refresh.
    async def _check_unmutated(
        db: AsyncSession,
    ) -> tuple[str | None, CompanyRegisterSnapshot | None]:
        comp = await db.get(Company, cid)
        assert comp is not None
        snap = await db.scalar(
            select(CompanyRegisterSnapshot).where(CompanyRegisterSnapshot.company_id == cid)
        )
        return comp.address_line, snap

    addr, snap = _in_app(client, _check_unmutated)
    assert addr != "Storgata 99"
    assert snap is None

    # Case 2: fresh key, but owner disables agent_access_enabled during Brreg I/O.
    header2 = agent_header(client, cid, scopes=["read", "write"])

    async def _lookup_and_disable_access(orgnr: str) -> brreg.RegisteredUnit:
        async with sessions() as db:
            comp = await db.get(Company, cid)
            assert comp is not None
            comp.agent_access_enabled = False
            await db.commit()
        return brreg.RegisteredUnit(
            orgnr=orgnr,
            name="FJORD REGNSKAP AS",
            organisation_form="AS",
            organisation_form_description="Aksjeselskap",
            address_line="Storgata 100",
            postal_code="0184",
            city="OSLO",
            registered_in_vat_register=True,
            registered_in_foretaksregisteret=True,
            bankrupt=False,
            under_liquidation=False,
        )

    monkeypatch.setattr(brreg, "lookup_unit", _lookup_and_disable_access)
    disabled_resp = client.post(f"/api/v1/companies/{cid}/hent", headers=header2)
    assert disabled_resp.status_code == 403, disabled_resp.text
    assert disabled_resp.json()["code"] == "agent_access_disabled"

    addr2, snap2 = _in_app(client, _check_unmutated)
    assert addr2 != "Storgata 100"
    assert snap2 is None
    monkeypatch.setattr(brreg, "lookup_unit", original_lookup)


async def _async_empty_roles() -> list[brreg.Role]:
    return []


def test_sign_in_with_provider_rejects_blank_email_and_handles_concurrent_user_race(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Blank provider emails are rejected and concurrent signup IntegrityError resolves cleanly."""

    async def _test_blank_emails(db: AsyncSession) -> None:
        blank = OidcProfile(
            subject="sub-blank", email="   ", email_verified=True, full_name="Blank"
        )
        with pytest.raises(ValueError, match="asserts no email"):
            await identity_service.sign_in_with_provider(
                db, IdentityProvider.GOOGLE, blank, allow_create=True
            )
        with pytest.raises(NoLinkedAccountError):
            await identity_service.sign_in_with_provider(
                db, IdentityProvider.GOOGLE, blank, allow_create=False
            )

    _in_app(client, _test_blank_emails)

    # Concurrent race A: double-click Google login (same identity commits between
    # initial lookup and User insert flush).
    sessions = _sessions(client)

    async def _test_race_same_identity(db: AsyncSession) -> None:
        email = "race-same@example.no"
        profile = OidcProfile(
            subject="google-sub-race-same",
            email=email,
            email_verified=True,
            full_name="Race Same",
        )
        # Pre-create via separate session, but stub get_user_by_email & _identity_for
        # on the first call only to simulate the exact TOCTOU window.
        async with sessions() as other:
            await identity_service.sign_in_with_provider(other, IdentityProvider.GOOGLE, profile)
            await other.commit()

        from myntos.domain.identity.service import providers as providers_mod

        orig_identity_for = providers_mod._identity_for
        orig_get_by_email = identity_service.get_user_by_email
        calls = {"id": 0, "email": 0}

        async def _stale_identity_for(
            s: AsyncSession, p: IdentityProvider, sub: str
        ) -> UserIdentity | None:
            calls["id"] += 1
            if calls["id"] == 1:
                return None
            return await orig_identity_for(s, p, sub)

        async def _stale_get_by_email(s: AsyncSession, e: str) -> User | None:
            calls["email"] += 1
            if calls["email"] == 1:
                return None
            return await orig_get_by_email(s, e)

        monkeypatch.setattr(providers_mod, "_identity_for", _stale_identity_for)
        monkeypatch.setattr(providers_mod, "get_user_by_email", _stale_get_by_email)
        try:
            signed = await identity_service.sign_in_with_provider(
                db, IdentityProvider.GOOGLE, profile
            )
            assert signed.created is False
            assert signed.reclaimed is False
            assert signed.user.email == email
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", orig_identity_for)
            monkeypatch.setattr(providers_mod, "get_user_by_email", orig_get_by_email)

    _in_app(client, _test_race_same_identity)

    # Concurrent race B/C/D: password/BankID signup commits between lookup and flush.
    async def _test_race_other_signup(db: AsyncSession) -> None:
        from myntos.domain.identity.service import providers as providers_mod

        orig_get_by_email = identity_service.get_user_by_email

        # Case B: unverified password signup won, unverified Microsoft login loses -> 403.
        email_b = "race-unverified@example.no"
        async with sessions() as other:
            await identity_service.register_with_password(
                other, email=email_b, full_name="Race B", password=PASSWORD
            )
            await other.commit()

        seen_b = {"n": 0}

        async def _stale_b(s: AsyncSession, e: str) -> User | None:
            seen_b["n"] += 1
            return None if seen_b["n"] == 1 else await orig_get_by_email(s, e)

        monkeypatch.setattr(providers_mod, "get_user_by_email", _stale_b)
        try:
            with pytest.raises(UnverifiedProviderEmailError):
                await identity_service.sign_in_with_provider(
                    db,
                    IdentityProvider.MICROSOFT,
                    OidcProfile(
                        subject="ms-sub-b",
                        email=email_b,
                        email_verified=False,
                        full_name="Race B",
                    ),
                )
        finally:
            monkeypatch.setattr(providers_mod, "get_user_by_email", orig_get_by_email)

        # Case C: unverified password signup won, verified Google login loses -> reclaims cleanly.
        seen_c = {"n": 0}

        async def _stale_c(s: AsyncSession, e: str) -> User | None:
            seen_c["n"] += 1
            return None if seen_c["n"] == 1 else await orig_get_by_email(s, e)

        monkeypatch.setattr(providers_mod, "get_user_by_email", _stale_c)
        try:
            reclaimed = await identity_service.sign_in_with_provider(
                db,
                IdentityProvider.GOOGLE,
                OidcProfile(
                    subject="google-sub-c",
                    email=email_b,
                    email_verified=True,
                    full_name="Real Owner",
                ),
            )
            assert reclaimed.created is False
            assert reclaimed.reclaimed is True
            assert reclaimed.user.email_verified is True
        finally:
            monkeypatch.setattr(providers_mod, "get_user_by_email", orig_get_by_email)

        # Commit Case C before opening another SQLite writer session for Case D.
        await db.commit()

        # Case D: BankID signup won, verified Google login loses -> BankID error.
        email_d = "race-bankid@example.no"
        async with sessions() as other:
            hold_tok = await provider_signup.hold(
                other,
                IdentityProvider.BANKID,
                OidcProfile(
                    subject="bankid-sub-d", email=None, email_verified=False, full_name="BankID D"
                ),
                redirect_to=None,
            )
            await provider_signup.complete_signup(other, token=hold_tok, email=email_d)
            await other.commit()

        seen_d = {"n": 0}

        async def _stale_d(s: AsyncSession, e: str) -> User | None:
            seen_d["n"] += 1
            return None if seen_d["n"] == 1 else await orig_get_by_email(s, e)

        monkeypatch.setattr(providers_mod, "get_user_by_email", _stale_d)
        try:
            with pytest.raises(EmailBelongsToBankidAccountError):
                await identity_service.sign_in_with_provider(
                    db,
                    IdentityProvider.GOOGLE,
                    OidcProfile(
                        subject="google-sub-d",
                        email=email_d,
                        email_verified=True,
                        full_name="Other D",
                    ),
                )
        finally:
            monkeypatch.setattr(providers_mod, "get_user_by_email", orig_get_by_email)

    _in_app(client, _test_race_other_signup)


def test_reclaim_and_credential_invalidations_purge_government_identity_and_attempts(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """Unverified reclaim purges squatter ID-porten identity & tokens; verified resets keep link."""
    del outbox

    # Case A: verified Google reclaim of squatted unverified account deletes BOTH
    # UserGovernmentIdentity and unused GovernmentLoginAttempt.
    async def _reclaim_oauth_purges_gov(db: AsyncSession) -> None:
        squatted, _ = await identity_service.register_with_password(
            db, email="squat-oauth@example.no", full_name="Squatter", password=PASSWORD
        )
        _seed_gov_state(db, user_id=squatted.id, full_name="Squatter Gov", prefix="reclaim-oauth")
        await db.flush()

        res = await identity_service.sign_in_with_provider(
            db,
            IdentityProvider.GOOGLE,
            OidcProfile(
                subject="google-reclaim-gov",
                email="squat-oauth@example.no",
                email_verified=True,
                full_name="Real Owner",
            ),
        )
        assert res.reclaimed is True
        gov_id = await db.scalar(
            select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == squatted.id)
        )
        attempts = list(
            await db.scalars(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.user_id == squatted.id)
            )
        )
        assert gov_id is None
        assert attempts == []

    _in_app(client, _reclaim_oauth_purges_gov)

    # Case B: unverified password reset reclaim deletes BOTH UserGovernmentIdentity
    # and unused GovernmentLoginAttempt.
    async def _reclaim_reset_purges_gov(db: AsyncSession) -> None:
        squatted, _ = await identity_service.register_with_password(
            db, email="squat-reset@example.no", full_name="Squatter 2", password=PASSWORD
        )
        _seed_gov_state(db, user_id=squatted.id, full_name="Squatter Gov 2", prefix="reclaim-reset")
        link = await email_tokens.issue_link(db, squatted, EmailTokenPurpose.RESET_PASSWORD)
        await email_tokens.reset_password(
            db, token=link.token, new_password="NewStrongPassword123!"
        )
        gov_id = await db.scalar(
            select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == squatted.id)
        )
        attempts = list(
            await db.scalars(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.user_id == squatted.id)
            )
        )
        assert gov_id is None
        assert attempts == []

    _in_app(client, _reclaim_reset_purges_gov)

    # Case C: verified account password reset, password change, email change, and
    # revoke-others purge unused GovernmentLoginAttempt while preserving durable
    # UserGovernmentIdentity and historical used_at attempts.
    session = register(client, KARI, full_name="Kari Nordmann")
    kari_id = int(session["user"]["id"])

    async def _verify_and_seed_kari_gov(db: AsyncSession) -> None:
        user = await db.get(User, kari_id)
        assert user is not None
        user.email_verified_at = utc_now()
        _seed_gov_state(
            db,
            user_id=kari_id,
            full_name="Kari Berit Nordmann",
            prefix="kari-revoke-others",
            include_used_attempt=True,
        )

    _in_app(client, _verify_and_seed_kari_gov)
    revoke_resp = write(client, "POST", "/api/v1/account/sessions/revoke-others")
    assert revoke_resp.status_code == 204, revoke_resp.text

    async def _assert_only_pending_attempt_gone(db: AsyncSession) -> None:
        gov_id = await db.scalar(
            select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == kari_id)
        )
        assert gov_id is not None
        assert gov_id.full_name == "Kari Berit Nordmann"
        pending = list(
            await db.scalars(
                select(GovernmentLoginAttempt).where(
                    GovernmentLoginAttempt.user_id == kari_id,
                    GovernmentLoginAttempt.used_at.is_(None),
                )
            )
        )
        used = list(
            await db.scalars(
                select(GovernmentLoginAttempt).where(
                    GovernmentLoginAttempt.user_id == kari_id,
                    GovernmentLoginAttempt.used_at.is_not(None),
                )
            )
        )
        assert pending == []
        assert len(used) == 1

    _in_app(client, _assert_only_pending_attempt_gone)

    # Also verify change_password & confirm_email_change & verified reset_password clear pending.
    async def _test_other_credential_changes(db: AsyncSession) -> None:
        user = await db.get(User, kari_id)
        assert user is not None
        now = utc_now()

        # change_password
        db.add(
            GovernmentLoginAttempt(
                user_id=kari_id,
                state="kari-pw-change",
                nonce="n1",
                code_verifier="a" * 43,
                created_at=now,
                expires_at=now + timedelta(minutes=10),
                sealed_token=b"tok",
                used_at=None,
            )
        )
        await db.flush()
        new_pw = "UpdatedStrongPass999!"
        await identity_service.change_password(db, user, current=PASSWORD, new=new_pw)
        assert (
            await db.scalar(
                select(GovernmentLoginAttempt.id).where(
                    GovernmentLoginAttempt.user_id == kari_id,
                    GovernmentLoginAttempt.used_at.is_(None),
                )
            )
            is None
        )

        # confirm_email_change
        db.add(
            GovernmentLoginAttempt(
                user_id=kari_id,
                state="kari-email-change",
                nonce="n2",
                code_verifier="a" * 43,
                created_at=now,
                expires_at=now + timedelta(minutes=10),
                sealed_token=b"tok",
                used_at=None,
            )
        )
        change_link = await email_tokens.request_email_change(
            db, user, new_email="kari-new@example.no"
        )
        assert change_link is not None
        await email_tokens.confirm_email_change(db, token=change_link.token)
        assert (
            await db.scalar(
                select(GovernmentLoginAttempt.id).where(
                    GovernmentLoginAttempt.user_id == kari_id,
                    GovernmentLoginAttempt.used_at.is_(None),
                )
            )
            is None
        )
        assert (
            await db.scalar(
                select(UserGovernmentIdentity.id).where(UserGovernmentIdentity.user_id == kari_id)
            )
            is not None
        )

    _in_app(client, _test_other_credential_changes)


def test_email_token_minting_reloads_locked_user_and_hides_disabled_on_anonymous_reset(
    client: TestClient,
) -> None:
    """Token minting locks & refreshes User so stale caller objects cannot bypass checks."""
    sessions = _sessions(client)

    async def _test_stale_user_checks(db: AsyncSession) -> None:
        # 1) BankID user whose email was concurrently released to @released.invalid.
        hold_tok = await provider_signup.hold(
            db,
            IdentityProvider.BANKID,
            OidcProfile(
                subject="bankid-stale-check",
                email=None,
                email_verified=False,
                full_name="BankID Stale",
            ),
            redirect_to=None,
        )
        bankid_user = await provider_signup.complete_signup(
            db, token=hold_tok, email="bankid-stale@example.no"
        )
        await db.commit()
        bankid_uid = bankid_user.id

        # Simulate another request releasing the unconfirmed address while this
        # request still holds the old in-memory ``bankid_user`` instance.
        async with sessions() as other:
            other_user = await other.get(User, bankid_uid)
            assert other_user is not None
            other_user.email = email_tokens.released_unconfirmed_email(bankid_uid)
            await other.commit()

        # Both switch_to_email and issue_verification_link must observe the
        # freshly locked @released.invalid address and refuse cleanly.
        with pytest.raises(ReleasedEmailMissingError):
            await email_tokens.request_switch_to_email(db, bankid_user)
        with pytest.raises(ReleasedEmailMissingError):
            await email_tokens.issue_verification_link(db, bankid_user)

        # 2) Deactivated user on stale object -> request_email_change refuses,
        # while anonymous request_password_reset returns None (no disabled leak).
        regular, _ = await identity_service.register_with_password(
            db, email="stale-regular@example.no", full_name="Stale Regular", password=PASSWORD
        )
        await db.commit()
        reg_id = regular.id
        async with sessions() as other:
            other_reg = await other.get(User, reg_id)
            assert other_reg is not None
            other_reg.is_active = False
            await other.commit()

        with pytest.raises(AccountDisabledError):
            await email_tokens.request_email_change(db, regular, new_email="other@example.no")
        assert (
            await email_tokens.request_password_reset(db, email="stale-regular@example.no") is None
        )

    _in_app(client, _test_stale_user_checks)


def test_whitespace_org_name_provider_signup_sqlite_spend_and_totp_reset_attempts(
    client: TestClient, outbox: RecordingMailer, totp_key: str
) -> None:
    """Whitespace org names fall back cleanly, SQLite hold spend works, and TOTP resets counter."""
    del totp_key

    # 1) register_with_password & provider_signup.complete_signup with whitespace org name
    # and double-spaced full_name, plus pass-2 handoff check on provider_signup.py:180.
    async def _test_signups(db: AsyncSession) -> None:
        user_pw, org_pw = await identity_service.register_with_password(
            db,
            email="ws-pw@example.no",
            full_name="  Kari   Nordmann  ",
            password=PASSWORD,
            organization_name="   ",
        )
        assert user_pw.full_name == "Kari Nordmann"
        assert org_pw.name == "Kari Nordmann (privat)"
        assert org_pw.name_is_placeholder is True

        # Pass-2 handoff double-check: PendingProviderSignup loaded in session +
        # deleted with expires_at > now and synchronize_session=False on SQLite.
        tok = await provider_signup.hold(
            db,
            IdentityProvider.BANKID,
            OidcProfile(
                subject="bankid-ws-org",
                email=None,
                email_verified=False,
                full_name="Ola Nordmann",
            ),
            redirect_to="/",
        )
        # Ensure the row is loaded in the same session before complete_signup spends it.
        loaded = await db.scalar(select(PendingProviderSignup))
        assert loaded is not None
        bankid_user = await provider_signup.complete_signup(
            db, token=tok, email="ws-bankid@example.no", organization_name="   \t  "
        )
        memberships = await identity_service.list_memberships(db, bankid_user.id)
        assert len(memberships) == 1
        assert memberships[0].organization.name == "Ola Nordmann (privat)"
        assert memberships[0].organization.name_is_placeholder is True
        # Replaying the spent hold token must fail cleanly.
        with pytest.raises(InvalidProviderSignupError):
            await provider_signup.complete_signup(db, token=tok, email="ws-bankid-2@example.no")

        # Duplicate-email IntegrityError inside provider_signup leaves session clean.
        tok2 = await provider_signup.hold(
            db,
            IdentityProvider.BANKID,
            OidcProfile(
                subject="bankid-dup-savepoint",
                email=None,
                email_verified=False,
                full_name="Dup User",
            ),
            redirect_to=None,
        )
        orig_get = identity_service.get_user_by_email
        called = {"n": 0}

        async def _miss_once(s: AsyncSession, e: str) -> User | None:
            called["n"] += 1
            return None if called["n"] == 1 else await orig_get(s, e)

        old_fn = identity_service.get_user_by_email
        identity_service.get_user_by_email = _miss_once  # type: ignore[assignment]
        try:
            with pytest.raises(EmailAlreadyRegisteredError):
                await provider_signup.complete_signup(db, token=tok2, email="ws-pw@example.no")
        finally:
            identity_service.get_user_by_email = old_fn
        # Outer session must still be usable (no lingering failed User in session.new).
        assert await db.scalar(select(sa.literal(1))) == 1

    _in_app(client, _test_signups)

    # 2) totp_service.verify_second_factor resets failed_login_attempts on success.
    del outbox
    session = register(client, OLA, full_name="Ola Nordmann")
    ola_id = int(session["user"]["id"])
    verify_latest_email(client, email=OLA)
    secret, codes = _enable_totp(client)
    del secret

    async def _set_failed_and_verify(db: AsyncSession) -> int:
        user = await db.get(User, ola_id)
        assert user is not None
        user.failed_login_attempts = 4
        await db.flush()
        ok = await totp_service.verify_second_factor(db, user, code=codes[0])
        assert ok is True
        await db.flush()
        fresh = await db.get(User, ola_id)
        assert fresh is not None
        return fresh.failed_login_attempts

    assert _in_app(client, _set_failed_and_verify) == 0
