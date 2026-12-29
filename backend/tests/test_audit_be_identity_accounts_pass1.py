"""Pass-1 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, cast
from unittest.mock import patch

import httpx
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oauth_models import OAuthAuthCode, OAuthClient
from myntos.auth.oidc import OidcProfile
from myntos.auth.totp import seal_secret, totp_code
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.domain.identity import (
    biometric_service,
    email_tokens,
    provider_signup,
    totp_service,
)
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    IdentityAlreadyLinkedError,
    InvalidInvitationError,
    PermissionDeniedError,
    TotpAlreadyEnabledError,
    TotpNotEnabledError,
)
from myntos.domain.identity.models import (
    BiometricPlatform,
    CompanyMembership,
    EmailTokenPurpose,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    OrganizationRole,
    User,
    UserEmailToken,
    UserRecoveryCode,
    UserSession,
    UserTotp,
)
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Company
from myntos.integrations import brreg, norgesbank
from tests.conftest import PASSWORD, TEST_ORIGIN, agent_header, register, write
from tests.test_biometric_auth import _generate_p256_pair
from tests.test_cashflow_api import create_company
from tests.test_totp_auth import _enable_totp, _verify_email_from_outbox

_REAL_NORGESBANK_RATE_FOR = norgesbank.rate_for

KARI = "kari@example.no"
OLA = "ola@example.no"
ORGNR = "923609016"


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


async def _seed_oauth_pending(
    db: AsyncSession,
    *,
    user_id: int,
    company_id: int,
    suffix: str,
) -> None:
    now = utc_now()
    client_id = f"cid-{suffix}"
    existing_client = await db.scalar(select(OAuthClient).where(OAuthClient.client_id == client_id))
    if existing_client is None:
        db.add(
            OAuthClient(
                client_id=client_id,
                name="Test MCP Client",
                redirect_uris_json='["https://client.example/cb"]',
                created_at=now,
            )
        )
        await db.flush()
    db.add_all(
        [
            OAuthLoginAttempt(
                provider=IdentityProvider.GOOGLE,
                state=f"pending-state-{suffix}",
                nonce=f"nonce-{suffix}",
                code_verifier="v" * 48,
                created_at=now,
                expires_at=now + timedelta(minutes=10),
                consumed_at=None,
                intent=OAuthIntent.LINK,
                user_id=user_id,
            ),
            OAuthLoginAttempt(
                provider=IdentityProvider.GOOGLE,
                state=f"consumed-state-{suffix}",
                nonce=f"nonce-done-{suffix}",
                code_verifier="v" * 48,
                created_at=now,
                expires_at=now + timedelta(minutes=10),
                consumed_at=now,
                intent=OAuthIntent.LINK,
                user_id=user_id,
            ),
            OAuthAuthCode(
                code_hash=f"pending-code-hash-{suffix}".ljust(64, "0")[:64],
                client_id=client_id,
                user_id=user_id,
                company_id=company_id,
                redirect_uri="https://client.example/cb",
                code_challenge="c" * 43,
                scopes="read",
                created_at=now,
                expires_at=now + timedelta(minutes=10),
                consumed_at=None,
            ),
            OAuthAuthCode(
                code_hash=f"consumed-code-hash-{suffix}".ljust(64, "1")[:64],
                client_id=client_id,
                user_id=user_id,
                company_id=company_id,
                redirect_uri="https://client.example/cb",
                code_challenge="c" * 43,
                scopes="read",
                created_at=now,
                expires_at=now + timedelta(minutes=10),
                consumed_at=now,
            ),
        ]
    )
    await db.flush()


async def _pending_oauth_counts(db: AsyncSession, user_id: int) -> tuple[int, int, int, int]:
    pending_attempts = len(
        (
            await db.scalars(
                select(OAuthLoginAttempt.id).where(
                    OAuthLoginAttempt.user_id == user_id,
                    OAuthLoginAttempt.consumed_at.is_(None),
                )
            )
        ).all()
    )
    consumed_attempts = len(
        (
            await db.scalars(
                select(OAuthLoginAttempt.id).where(
                    OAuthLoginAttempt.user_id == user_id,
                    OAuthLoginAttempt.consumed_at.is_not(None),
                )
            )
        ).all()
    )
    pending_codes = len(
        (
            await db.scalars(
                select(OAuthAuthCode.id).where(
                    OAuthAuthCode.user_id == user_id,
                    OAuthAuthCode.consumed_at.is_(None),
                )
            )
        ).all()
    )
    consumed_codes = len(
        (
            await db.scalars(
                select(OAuthAuthCode.id).where(
                    OAuthAuthCode.user_id == user_id,
                    OAuthAuthCode.consumed_at.is_not(None),
                )
            )
        ).all()
    )
    return pending_attempts, consumed_attempts, pending_codes, consumed_codes


def test_revoke_others_and_totp_transitions_purge_pending_oauth_attempts_and_codes(
    client: TestClient, totp_key: str
) -> None:
    """Session revocation & TOTP confirm/regenerate/disable kill pending OAuth attempts & codes."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    company = create_company(client, session["memberships"][0]["organization_id"])
    cid = int(company["id"])

    # 1. POST /account/sessions/revoke-others
    _in_app(client, lambda db: _seed_oauth_pending(db, user_id=uid, company_id=cid, suffix="ro"))
    assert write(client, "POST", "/api/v1/account/sessions/revoke-others").status_code == 204
    assert _in_app(client, lambda db: _pending_oauth_counts(db, uid)) == (0, 1, 0, 1)

    # 2. POST /account/totp/confirm
    _verify_email_from_outbox(client)
    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    _in_app(client, lambda db: _seed_oauth_pending(db, user_id=uid, company_id=cid, suffix="tc"))
    confirmed = write(
        client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret)}
    )
    assert confirmed.status_code == 200
    codes = confirmed.json()["recovery_codes"]
    assert _in_app(client, lambda db: _pending_oauth_counts(db, uid)) == (0, 2, 0, 2)

    # 3. POST /account/totp/recovery-codes
    _in_app(client, lambda db: _seed_oauth_pending(db, user_id=uid, company_id=cid, suffix="tr"))
    regen = write(
        client,
        "POST",
        "/api/v1/account/totp/recovery-codes",
        json={"password": PASSWORD, "code": codes[0]},
    )
    assert regen.status_code == 200
    new_codes = regen.json()["recovery_codes"]
    assert _in_app(client, lambda db: _pending_oauth_counts(db, uid)) == (0, 3, 0, 3)

    # 4. POST /account/totp/disable
    _in_app(client, lambda db: _seed_oauth_pending(db, user_id=uid, company_id=cid, suffix="td"))
    disabled = write(
        client,
        "POST",
        "/api/v1/account/totp/disable",
        json={"password": PASSWORD, "code": new_codes[0]},
    )
    assert disabled.status_code == 204
    assert _in_app(client, lambda db: _pending_oauth_counts(db, uid)) == (0, 4, 0, 4)


def test_totp_setup_confirm_disable_and_regenerate_race_guards(
    client: TestClient, totp_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stale pre-Argon2 reads must never wipe confirmed 2FA or create orphaned recovery codes."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _verify_email_from_outbox(client)

    # Start setup -> pending UserTotp exists.
    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 200
    secret = setup.json()["secret"]

    # Race 1: begin_setup runs while another request confirms the pending UserTotp
    # during confirm_identity (Argon2). begin_setup must refuse with TotpAlreadyEnabledError
    # and keep the confirmed UserTotp intact.
    orig_confirm = identity_service.confirm_identity

    async def confirm_and_activate_totp(db: AsyncSession, user: User, **kwargs: Any) -> None:
        await orig_confirm(db, user, **kwargs)
        await db.execute(
            sa.update(UserTotp)
            .where(UserTotp.user_id == user.id)
            .values(confirmed_at=utc_now(), last_used_step=12345)
        )
        await db.flush()

    async def race_begin_setup(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        assert user is not None and user_session is not None
        monkeypatch.setattr(identity_service, "confirm_identity", confirm_and_activate_totp)
        try:
            with pytest.raises(TotpAlreadyEnabledError):
                await totp_service.begin_setup(db, user, password=PASSWORD, session=user_session)
        finally:
            monkeypatch.setattr(identity_service, "confirm_identity", orig_confirm)

        # Confirmed row must still be present and confirmed!
        row = await db.scalar(
            select(UserTotp)
            .where(UserTotp.user_id == uid)
            .execution_options(populate_existing=True)
        )
        assert row is not None and row.confirmed_at is not None

    _in_app(client, race_begin_setup)

    # Race 2: regenerate_recovery_codes and disable_totp when UserTotp is deleted
    # concurrently during confirm_identity must raise TotpNotEnabledError and leave
    # zero orphaned recovery codes.
    async def confirm_and_delete_totp(db: AsyncSession, user: User, **kwargs: Any) -> None:
        await orig_confirm(db, user, **kwargs)
        await db.execute(delete(UserTotp).where(UserTotp.user_id == user.id))
        await db.flush()

    async def race_regenerate_and_disable(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        assert user is not None and user_session is not None
        monkeypatch.setattr(identity_service, "confirm_identity", confirm_and_delete_totp)
        try:
            with pytest.raises(TotpNotEnabledError):
                await totp_service.regenerate_recovery_codes(
                    db, user, password=PASSWORD, code=totp_code(secret), session=user_session
                )
        finally:
            monkeypatch.setattr(identity_service, "confirm_identity", orig_confirm)

        # Zero orphaned recovery codes were written.
        rc_count = len(
            (
                await db.scalars(select(UserRecoveryCode.id).where(UserRecoveryCode.user_id == uid))
            ).all()
        )
        assert rc_count == 0

        # Re-insert confirmed TOTP to test the same race in disable_totp.
        db.add(
            UserTotp(
                user_id=uid,
                secret_encrypted=seal_secret(secret),
                confirmed_at=utc_now(),
                last_used_step=None,
                created_at=utc_now(),
            )
        )
        await db.flush()
        monkeypatch.setattr(identity_service, "confirm_identity", confirm_and_delete_totp)
        try:
            with pytest.raises(TotpNotEnabledError):
                await totp_service.disable_totp(
                    db, user, password=PASSWORD, code=totp_code(secret), session=user_session
                )
        finally:
            monkeypatch.setattr(identity_service, "confirm_identity", orig_confirm)

    _in_app(client, race_regenerate_and_disable)

    # Confirm setup double-submit fails cleanly on the second call.
    secret2, _codes2 = _enable_totp(client)
    second_confirm = write(
        client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret2)}
    )
    assert second_confirm.status_code == 409
    assert second_confirm.json()["code"] == "totp_already_enabled"


def test_password_reset_retires_all_live_email_tokens(client: TestClient) -> None:
    """Completing reset_password retires verify, change, release, and reset tokens."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])

    async def work(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        await email_tokens.issue_link(db, user, EmailTokenPurpose.VERIFY_EMAIL)
        await email_tokens.issue_link(db, user, EmailTokenPurpose.RELEASE_UNCONFIRMED_EMAIL)
        await email_tokens.request_email_change(db, user, new_email="ny@example.no")
        reset_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        await email_tokens.reset_password(
            db, token=reset_link.token, new_password="NyttSterktPassord!2026"
        )
        live = (
            await db.scalars(
                select(UserEmailToken.id).where(
                    UserEmailToken.user_id == uid,
                    UserEmailToken.consumed_at.is_(None),
                )
            )
        ).all()
        assert live == []

    _in_app(client, work)


def test_sign_in_with_provider_rejects_second_subject_for_same_provider(
    client: TestClient,
) -> None:
    """A verified account already linked to Google sub-1 refuses Google sub-2 cleanly."""

    async def work(db: AsyncSession) -> None:
        # Create account with very long name (>255 chars) -> truncated cleanly.
        signed = await identity_service.sign_in_with_provider(
            db,
            IdentityProvider.GOOGLE,
            OidcProfile(
                subject="google-sub-1",
                email="alice@example.no",
                email_verified=True,
                full_name="A" * 300,
            ),
        )
        assert len(signed.user.full_name) == 255

        # Different Google subject asserting the same verified email must raise
        # IdentityAlreadyLinkedError rather than crashing with IntegrityError.
        with pytest.raises(IdentityAlreadyLinkedError):
            await identity_service.sign_in_with_provider(
                db,
                IdentityProvider.GOOGLE,
                OidcProfile(
                    subject="google-sub-2",
                    email="alice@example.no",
                    email_verified=True,
                    full_name="New Alice",
                ),
            )

    _in_app(client, work)


def test_biometric_enroll_sanitizes_control_chars_in_device_name(client: TestClient) -> None:
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _priv, spki_b64, _ = _generate_p256_pair()

    async def work(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        enrolled = await biometric_service.enroll_device(
            db,
            user,
            device_name="iPhone\x00\x07\n16\r\nPro",
            platform=BiometricPlatform.IOS,
            public_key_spki=spki_b64,
        )
        assert enrolled.device.device_name == "iPhone 16 Pro"

    _in_app(client, work)


def test_provider_signup_handles_duplicate_identity_cleanly(client: TestClient) -> None:
    """Two holds for the same BankID subject fail cleanly on the second completion."""

    async def work(db: AsyncSession) -> None:
        profile = OidcProfile(
            subject="bankid-race-sub",
            email=None,
            email_verified=False,
            full_name="Kari Nordmann",
        )
        tok1 = await provider_signup.hold(db, IdentityProvider.BANKID, profile, redirect_to="/")
        tok2 = await provider_signup.hold(db, IdentityProvider.BANKID, profile, redirect_to="/")
        await provider_signup.complete_signup(db, token=tok1, email="bankid1@example.no")
        with pytest.raises(IdentityAlreadyLinkedError):
            await provider_signup.complete_signup(db, token=tok2, email="bankid2@example.no")

    _in_app(client, work)


def test_remove_member_and_downgrade_to_revisor_purge_pending_oauth_codes(
    client: TestClient,
) -> None:
    """Removing a member or downgrading below AGENT_KEY_CREATE deletes pending OAuthAuthCodes."""
    owner = register(client, KARI, full_name="Kari Eier")
    owner_uid = int(owner["user"]["id"])
    company = create_company(client, owner["memberships"][0]["organization_id"])
    cid = int(company["id"])

    other = TestClient(client.app, base_url=TEST_ORIGIN)
    ola = register(other, OLA, full_name="Ola Medlem")
    ola_uid = int(ola["user"]["id"])

    async def setup_and_test(db: AsyncSession) -> None:
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.MEMBER
        )
        await _seed_oauth_pending(db, user_id=ola_uid, company_id=cid, suffix="mem1")

        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        ola_mem = await identity_service.get_company_membership(db, company_id=cid, user_id=ola_uid)

        # Downgrade to REVISOR (lacks AGENT_KEY_CREATE) -> unconsumed OAuthAuthCode purged.
        await identity_service.change_member_role(
            db, actor=owner_mem, target=ola_mem, role=OrganizationRole.REVISOR
        )
        _, _, pending_codes, consumed_codes = await _pending_oauth_counts(db, ola_uid)
        assert pending_codes == 0
        assert consumed_codes == 1

        # Seed another pending code and remove member -> unconsumed OAuthAuthCode purged.
        await _seed_oauth_pending(db, user_id=ola_uid, company_id=cid, suffix="mem2")
        await identity_service.remove_member(db, actor=owner_mem, target=ola_mem)
        _, _, pending_codes2, _ = await _pending_oauth_counts(db, ola_uid)
        assert pending_codes2 == 0

    _in_app(client, setup_and_test)


def test_resend_revoke_and_accept_invitation_guards(client: TestClient) -> None:
    """portal_only enforced under lock; resend blocks existing member; accept blocks inactive."""
    owner = register(client, KARI, full_name="Kari Eier")
    owner_uid = int(owner["user"]["id"])
    company = create_company(client, owner["memberships"][0]["organization_id"])
    cid = int(company["id"])

    other = TestClient(client.app, base_url=TEST_ORIGIN)
    ola = register(other, OLA, full_name="Ola Kollega")
    ola_uid = int(ola["user"]["id"])

    async def work(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        assert comp is not None
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        inv, tok = await identity_service.invite_member(
            db, company=comp, actor=owner_mem, email=OLA, role=OrganizationRole.MEMBER
        )

        # Separated portal origin cannot resend or revoke a non-employee invitation.
        with pytest.raises(PermissionDeniedError):
            await identity_service.resend_invitation(
                db, company_id=cid, invitation_id=inv.id, actor=owner_mem, portal_only=True
            )
        with pytest.raises(PermissionDeniedError):
            await identity_service.revoke_invitation(
                db, company_id=cid, invitation_id=inv.id, actor=owner_mem, portal_only=True
            )

        # Deactivated user cannot accept invitation.
        ola_user = await db.get(User, ola_uid)
        assert ola_user is not None
        ola_user.is_active = False
        await db.flush()
        with pytest.raises(AccountDisabledError):
            await identity_service.accept_invitation(db, token=tok, user=ola_user)
        ola_user.is_active = True
        await db.flush()

        # Once the invited address becomes a member, resend refuses instead of emailing again.
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.VIEWER
        )
        with pytest.raises(InvalidInvitationError):
            await identity_service.resend_invitation(
                db, company_id=cid, invitation_id=inv.id, actor=owner_mem
            )

    _in_app(client, work)


def test_whitespace_only_names_rejected_on_organizations_and_company_update(
    client: TestClient,
) -> None:
    session = register(client, KARI, full_name="Kari Nordmann")
    org_id = session["memberships"][0]["organization_id"]
    company = create_company(client, org_id, name="Skikkelig Selskap AS")

    assert write(client, "POST", "/api/v1/organizations", json={"name": "   "}).status_code == 422
    assert (
        write(client, "PATCH", f"/api/v1/organizations/{org_id}", json={"name": "   "}).status_code
        == 422
    )
    assert (
        write(
            client, "PATCH", f"/api/v1/companies/{company['id']}", json={"name": "   "}
        ).status_code
        == 422
    )
    assert client.get(f"/api/v1/companies/{company['id']}").json()["name"] == "Skikkelig Selskap AS"


def test_companies_register_refresh_rechecks_membership_after_brreg_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the caller is removed or demoted during Brreg I/O, _refresh refuses without writing."""
    owner = register(client, KARI, full_name="Kari Eier")
    company = create_company(client, owner["memberships"][0]["organization_id"], orgnr=ORGNR)
    cid = int(company["id"])

    other = TestClient(client.app, base_url=TEST_ORIGIN)
    ola = register(other, OLA, full_name="Ola Admin")
    ola_uid = int(ola["user"]["id"])

    async def grant_admin(db: AsyncSession) -> None:
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.ADMIN
        )

    _in_app(client, grant_admin)

    # 1. Agent key refresh skips board access lookup and returns empty roles.
    unit_payload = {
        "organisasjonsnummer": ORGNR,
        "navn": "EQUINOR ASA",
        "organisasjonsform": {"kode": "AS", "beskrivelse": "Aksjeselskap"},
        "forretningsadresse": {
            "adresse": ["Forusbeen 50"],
            "postnummer": "4035",
            "poststed": "STAVANGER",
        },
        "registrertIMvaregisteret": True,
        "registrertIForetaksregisteret": True,
    }
    roles_payload = {
        "rollegrupper": [
            {
                "type": {"kode": "STYR", "beskrivelse": "Styre"},
                "roller": [
                    {
                        "type": {"kode": "LEDE", "beskrivelse": "Styrets leder"},
                        "person": {"navn": {"fornavn": "Kari", "etternavn": "Eier"}},
                        "avregistrert": False,
                    }
                ],
            }
        ]
    }

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/roller"):
            return httpx.Response(200, json=roles_payload)
        return httpx.Response(200, json=unit_payload)

    monkeypatch.setattr(
        brreg, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    )
    key_headers = agent_header(client, cid, scopes=["read", "write"])
    agent_refresh = write(client, "POST", f"/api/v1/companies/{cid}/hent", headers=key_headers)
    assert agent_refresh.status_code == 200, agent_refresh.text
    assert agent_refresh.json()["roles"] == []

    # 2. Simulate Ola being demoted to viewer mid-Brreg lookup -> 403 PermissionDeniedError.
    from myntos.api.v1 import companies_register

    sessions = _sessions(client)

    async def demote_during_lookup(orgnr: str) -> brreg.RegisteredUnit:
        async with sessions() as side_db:
            mem = await side_db.scalar(
                select(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == ola_uid,
                )
            )
            assert mem is not None
            mem.role = OrganizationRole.VIEWER
            await side_db.commit()
        return brreg._unit_from(unit_payload)

    async def test_demoted(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        mem = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == cid,
                CompanyMembership.user_id == ola_uid,
            )
        )
        assert comp is not None and mem is not None
        monkeypatch.setattr(brreg, "lookup_unit", demote_during_lookup)
        with pytest.raises(PermissionDeniedError):
            await companies_register._refresh(db, comp, mem)

    _in_app(client, test_demoted)

    # 3. Simulate Ola being removed mid-Brreg lookup -> 404 CompanyNotFoundError.
    async def remove_during_lookup(orgnr: str) -> brreg.RegisteredUnit:
        async with sessions() as side_db:
            await side_db.execute(
                delete(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == ola_uid,
                )
            )
            await side_db.commit()
        return brreg._unit_from(unit_payload)

    async def test_removed(db: AsyncSession) -> None:
        comp = await db.scalar(select(Company).where(Company.id == cid))
        mem = await db.scalar(
            select(CompanyMembership).where(
                CompanyMembership.company_id == cid,
                CompanyMembership.user_id == ola_uid,
            )
        )
        assert comp is not None and mem is not None
        mem.role = OrganizationRole.ADMIN
        await db.commit()
        monkeypatch.setattr(brreg, "lookup_unit", remove_during_lookup)
        with pytest.raises(CompanyNotFoundError):
            await companies_register._refresh(db, comp, mem)

    _in_app(client, test_removed)


@pytest.mark.asyncio
async def test_brreg_defensive_parsing_rejects_booleans_nonfinite_and_blank_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Booleans, NaN/Inf, malformed address fields, and blank search queries are handled safely."""
    assert brreg._capital({"belop": True, "antallAksjer": True, "valuta": "NOK"}) is None
    assert brreg._capital({"belop": float("nan"), "valuta": "NOK"}) is None
    assert brreg._capital({"belop": float("inf"), "valuta": "NOK"}) is None
    cap = brreg._capital({"belop": 30000, "antallAksjer": True, "valuta": "NOK"})
    assert cap is not None and cap.amount == "30000.00" and cap.shares is None

    unit = brreg._unit_from(
        {
            "organisasjonsnummer": ORGNR,
            "navn": "TEST AS",
            "antallAnsatte": True,
            "harRegistrertAntallAnsatte": True,
            "forretningsadresse": {
                "adresse": ["Gate 1"],
                "postnummer": "",
                "poststed": 1234,
                "kommune": "",
                "kommunenummer": [],
            },
        }
    )
    assert unit.employees is None
    assert unit.postal_code is None
    assert unit.city is None
    assert unit.municipality is None
    assert unit.municipality_number is None

    called = 0

    def fail_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called += 1
        return httpx.Response(500)

    monkeypatch.setattr(
        brreg, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fail_handler))
    )
    assert await brreg.search_by_name("   \t\n  ") == []
    assert called == 0


@pytest.mark.asyncio
async def test_norgesbank_cache_respects_finality_and_ignores_future_rows() -> None:
    """Pre-16:00 today lookups never pin yesterday's rate; future rows are skipped."""
    norgesbank._CACHE.clear()
    today = oslo_today()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)

    # _parse ignores rows dated after ``on``.
    csv_with_future = (
        "UNIT_MULT;TIME_PERIOD;OBS_VALUE\n"
        f"0;{yesterday.isoformat()};11.5000\n"
        f"0;{tomorrow.isoformat()};99.9999\n"
    )
    parsed = norgesbank._parse(csv_with_future, currency_code="EUR", on=today)
    assert parsed is not None
    assert parsed.quoted_on == yesterday
    assert parsed.kroner_per_unit == Decimal("11.5000")

    # Simulate pre-16:00 today (returns yesterday's quote) followed by post-16:00 today
    # (returns today's quote): the second call must NOT receive yesterday's cached rate.
    responses = [
        f"UNIT_MULT;TIME_PERIOD;OBS_VALUE\n0;{yesterday.isoformat()};11.4000\n",
        (
            "UNIT_MULT;TIME_PERIOD;OBS_VALUE\n"
            f"0;{yesterday.isoformat()};11.4000\n"
            f"0;{today.isoformat()};11.7500\n"
        ),
    ]
    calls = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        body = responses[min(calls, len(responses) - 1)]
        calls += 1
        return httpx.Response(200, text=body)

    real_async_client = httpx.AsyncClient

    def fake_client(*_a: Any, **_kw: Any) -> httpx.AsyncClient:
        return real_async_client(transport=httpx.MockTransport(handler))

    with patch("myntos.integrations.norgesbank.httpx.AsyncClient", fake_client):
        r1 = await _REAL_NORGESBANK_RATE_FOR("EUR", on=today)
        assert r1.quoted_on == yesterday
        assert r1.kroner_per_unit == Decimal("11.4000")
        assert calls == 1

        # Today's rate is now published -> refetched and cached since quoted_on == today.
        r2 = await _REAL_NORGESBANK_RATE_FOR("EUR", on=today)
        assert r2.quoted_on == today
        assert r2.kroner_per_unit == Decimal("11.7500")
        assert calls == 2

        # Third call hits cache now that today's rate is final.
        r3 = await _REAL_NORGESBANK_RATE_FOR("EUR", on=today)
        assert r3 == r2
        assert calls == 2

        # Historical date is cached immediately even when quoted_on < on (e.g. weekend).
        past = date(2026, 5, 3)  # Sunday
        past_resp = "UNIT_MULT;TIME_PERIOD;OBS_VALUE\n0;2026-05-01;11.1000\n"
        responses[:] = [past_resp]
        calls = 0
        p1 = await _REAL_NORGESBANK_RATE_FOR("EUR", on=past)
        p2 = await _REAL_NORGESBANK_RATE_FOR("EUR", on=past)
        assert p1 == p2
        assert calls == 1
