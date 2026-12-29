"""Pass-4 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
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
from myntos.auth import company_2fa
from myntos.auth.oidc import OidcProfile
from myntos.auth.passkey_models import (
    CompanySecurityPolicy,
    PasskeyChallenge,
    PasskeyCredential,
)
from myntos.auth.passwords import hashed as orig_hashed
from myntos.auth.passwords import verified as orig_verified
from myntos.auth.totp import totp_code
from myntos.core import brand
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity import (
    agent_key_mail,
    biometric_service,
    email_tokens,
    provider_signup,
    totp_service,
)
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import (
    AccountDisabledError,
    AccountLockedError,
    BankidAccountError,
    InvalidCredentialsError,
    InvalidEmailTokenError,
    InvalidTotpCodeError,
    InvitationEmailMismatchError,
    ReauthenticationFailedError,
    TwoFactorRequiredError,
)
from myntos.domain.identity.models import (
    AgentKeyStop,
    BiometricLoginChallenge,
    BiometricPlatform,
    EmailTokenPurpose,
    GovernmentLoginAttempt,
    IdentityProvider,
    OrganizationRole,
    User,
    UserSession,
)
from myntos.domain.ledger.models import Company
from myntos.domain.lonn.models import Employee
from myntos.integrations import brreg, norgesbank
from tests.conftest import PASSWORD, TEST_ORIGIN, RecordingMailer, register, write
from tests.test_biometric_auth import _generate_p256_pair
from tests.test_cashflow_api import create_company
from tests.test_totp_auth import _enable_totp, _verify_email_from_outbox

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


def test_authenticate_and_confirm_identity_guard_against_post_argon2_races(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutations committing during Argon2 verification must never be bypassed or overwritten."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    sessions = _sessions(client)
    from myntos.domain.identity.service import passwords as passwords_mod

    async def exercise(db: AsyncSession) -> None:
        # 1. Password changed while authenticate_with_password is running Argon2
        #    (even when needs_rehash=True): must refuse and keep the newer hash.
        new_hash_marker = await orig_hashed("NyttSterktPassord!2026")

        async def verified_with_pw_change(raw: str, stored: str | None) -> bool:
            ok = await orig_verified(raw, stored)
            async with sessions() as side:
                await side.execute(
                    sa.update(User).where(User.id == uid).values(password_hash=new_hash_marker)
                )
                await side.commit()
            return ok

        monkeypatch.setattr(passwords_mod, "verified", verified_with_pw_change)
        monkeypatch.setattr(passwords_mod, "needs_rehash", lambda _h: True)
        try:
            with pytest.raises(InvalidCredentialsError):
                await identity_service.authenticate_with_password(db, email=KARI, password=PASSWORD)
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)
            monkeypatch.undo()

        reloaded = await db.scalar(
            select(User).where(User.id == uid).execution_options(populate_existing=True)
        )
        assert reloaded is not None and reloaded.password_hash == new_hash_marker

        # Reset back to PASSWORD for subsequent race scenarios.
        original_hash = await orig_hashed(PASSWORD)
        reloaded.password_hash = original_hash
        await db.commit()

        # 2. Account switches to BankID during authenticate_with_password Argon2.
        async def verified_with_bankid_switch(raw: str, stored: str | None) -> bool:
            ok = await orig_verified(raw, stored)
            async with sessions() as side:
                side_user = await side.get(User, uid)
                assert side_user is not None
                await identity_service.link_provider(
                    side,
                    side_user,
                    IdentityProvider.BANKID,
                    OidcProfile(
                        subject="bankid-login-race-sub",
                        email=None,
                        email_verified=False,
                        full_name="Kari Nordmann",
                    ),
                )
                await side.commit()
            return ok

        monkeypatch.setattr(passwords_mod, "verified", verified_with_bankid_switch)
        try:
            with pytest.raises(BankidAccountError):
                await identity_service.authenticate_with_password(db, email=KARI, password=PASSWORD)
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)

        # Restore password-only state.
        async with sessions() as side:
            await side.execute(sa.text("DELETE FROM user_identity WHERE user_id = :u"), {"u": uid})
            await side.execute(
                sa.update(User).where(User.id == uid).values(password_hash=original_hash)
            )
            await side.commit()

        # 3. Account locked out during authenticate_with_password Argon2 -> AccountLockedError.
        async def verified_with_lockout(raw: str, stored: str | None) -> bool:
            ok = await orig_verified(raw, stored)
            async with sessions() as side:
                await side.execute(
                    sa.update(User)
                    .where(User.id == uid)
                    .values(locked_until=utc_now() + timedelta(minutes=10))
                )
                await side.commit()
            return ok

        monkeypatch.setattr(passwords_mod, "verified", verified_with_lockout)
        try:
            with pytest.raises(AccountLockedError):
                await identity_service.authenticate_with_password(db, email=KARI, password=PASSWORD)
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)

        async with sessions() as side:
            await side.execute(sa.update(User).where(User.id == uid).values(locked_until=None))
            await side.commit()

        # 4. confirm_identity rejects concurrent password rotation and deactivation during Argon2.
        user_obj = await db.scalar(
            select(User).where(User.id == uid).execution_options(populate_existing=True)
        )
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        assert user_obj is not None and user_session is not None

        monkeypatch.setattr(passwords_mod, "verified", verified_with_pw_change)
        try:
            with pytest.raises(ReauthenticationFailedError):
                await identity_service.confirm_identity(
                    db, user_obj, password=PASSWORD, session=user_session, action="teste"
                )
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)

        # Restore hash, then deactivate during Argon2.
        async with sessions() as side:
            await side.execute(
                sa.update(User).where(User.id == uid).values(password_hash=original_hash)
            )
            await side.commit()

        async def verified_with_disable(raw: str, stored: str | None) -> bool:
            ok = await orig_verified(raw, stored)
            async with sessions() as side:
                await side.execute(sa.update(User).where(User.id == uid).values(is_active=False))
                await side.commit()
            return ok

        monkeypatch.setattr(passwords_mod, "verified", verified_with_disable)
        try:
            with pytest.raises(AccountDisabledError):
                await identity_service.confirm_identity(
                    db, user_obj, password=PASSWORD, session=user_session, action="teste"
                )
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)

    _in_app(client, exercise)


def test_totp_transitions_clear_stale_mfa_and_purge_challenges_and_gov_attempts(
    client: TestClient, totp_key: str
) -> None:
    """Disabling TOTP clears stale MFA; all TOTP transitions purge in-flight challenges."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    company = create_company(client, session["memberships"][0]["organization_id"])
    cid = int(company["id"])
    _verify_email_from_outbox(client)
    _priv, spki_b64, _ = _generate_p256_pair()

    async def seed_transients(db: AsyncSession, prefix: str) -> None:
        now = utc_now()
        user = await db.get(User, uid)
        assert user is not None
        devices = await biometric_service.list_active_devices(db, uid)
        if not devices:
            enrolled = await biometric_service.enroll_device(
                db,
                user,
                device_name="iPhone 16",
                platform=BiometricPlatform.IOS,
                public_key_spki=spki_b64,
            )
            await biometric_service.issue_login_challenge(db, device_key_id=enrolled.device_key_id)
        else:
            db.add(
                BiometricLoginChallenge(
                    device_id=devices[0].id,
                    user_id=uid,
                    token_hash=f"bio-{prefix}".ljust(64, "a")[:64],
                    nonce=f"nonce-{prefix}",
                    attempts=0,
                    created_at=now,
                    expires_at=now + timedelta(minutes=2),
                )
            )
        db.add_all(
            [
                PasskeyChallenge(
                    user_id=uid,
                    challenge=f"pk-{prefix}-" + "c" * 30,
                    purpose="login",
                    rp_id="app.example",
                    created_at=now,
                    expires_at=now + timedelta(minutes=5),
                ),
                GovernmentLoginAttempt(
                    user_id=uid,
                    state=f"gov-pending-{prefix}",
                    nonce=f"gov-n-{prefix}",
                    code_verifier="v" * 43,
                    created_at=now,
                    expires_at=now + timedelta(minutes=10),
                    sealed_token=b"pending-token",
                    used_at=None,
                ),
                GovernmentLoginAttempt(
                    user_id=uid,
                    state=f"gov-used-{prefix}",
                    nonce=f"gov-u-{prefix}",
                    code_verifier="w" * 43,
                    created_at=now - timedelta(minutes=5),
                    expires_at=now + timedelta(minutes=5),
                    sealed_token=b"used-token",
                    used_at=now - timedelta(minutes=1),
                ),
            ]
        )
        await db.flush()

    async def counts(db: AsyncSession) -> tuple[int, int, int, int]:
        bio = len(
            (
                await db.scalars(
                    select(BiometricLoginChallenge.id).where(BiometricLoginChallenge.user_id == uid)
                )
            ).all()
        )
        pk = len(
            (
                await db.scalars(select(PasskeyChallenge.id).where(PasskeyChallenge.user_id == uid))
            ).all()
        )
        gov_pending = len(
            (
                await db.scalars(
                    select(GovernmentLoginAttempt.id).where(
                        GovernmentLoginAttempt.user_id == uid,
                        GovernmentLoginAttempt.used_at.is_(None),
                    )
                )
            ).all()
        )
        gov_used = len(
            (
                await db.scalars(
                    select(GovernmentLoginAttempt.id).where(
                        GovernmentLoginAttempt.user_id == uid,
                        GovernmentLoginAttempt.used_at.is_not(None),
                    )
                )
            ).all()
        )
        return bio, pk, gov_pending, gov_used

    # 1. Confirm TOTP purges biometric/passkey challenges + unused gov attempts (keeps used).
    setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    _in_app(client, lambda db: seed_transients(db, "c1"))
    confirmed = write(
        client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret)}
    )
    assert confirmed.status_code == 200
    codes = confirmed.json()["recovery_codes"]
    assert _in_app(client, counts) == (0, 0, 0, 1)

    # 2. Regenerate recovery codes purges challenges + unused gov attempts.
    _in_app(client, lambda db: seed_transients(db, "r1"))
    regen = write(
        client,
        "POST",
        "/api/v1/account/totp/recovery-codes",
        json={"password": PASSWORD, "code": codes[0]},
    )
    assert regen.status_code == 200
    new_codes = regen.json()["recovery_codes"]
    assert _in_app(client, counts) == (0, 0, 0, 2)

    # 3. Enable mandatory 2FA on company AND register a passkey that was NEVER used
    #    in this session (which is a password/TOTP session). Disabling TOTP must
    #    clear session.mfa_verified_at so the session no longer satisfies 2FA.
    async def attach_unused_passkey_and_policy(db: AsyncSession) -> None:
        now = utc_now()
        db.add(
            PasskeyCredential(
                user_id=uid,
                credential_id="unused-passkey-cred-id",
                public_key_pem="-----BEGIN PUBLIC KEY-----\nTEST\n-----END PUBLIC KEY-----",
                algorithm=-7,
                sign_count=0,
                device_name="YubiKey",
                transports="usb",
                created_at=now,
            )
        )
        db.add(
            CompanySecurityPolicy(
                company_id=cid,
                require_2fa_all=True,
                require_2fa_accountants=True,
                updated_by_user_id=uid,
                updated_at=now,
            )
        )
        await db.flush()

    _in_app(client, attach_unused_passkey_and_policy)
    _in_app(client, lambda db: seed_transients(db, "d1"))

    disabled = write(
        client,
        "POST",
        "/api/v1/account/totp/disable",
        json={"password": PASSWORD, "code": new_codes[0]},
    )
    assert disabled.status_code == 204
    assert _in_app(client, counts) == (0, 0, 0, 3)

    async def assert_session_mfa_cleared(db: AsyncSession) -> None:
        live_sess = await db.scalar(
            select(UserSession).where(UserSession.user_id == uid, UserSession.revoked_at.is_(None))
        )
        assert live_sess is not None
        assert live_sess.mfa_verified_at is None
        comp = await db.get(Company, cid)
        user = await db.get(User, uid)
        assert comp is not None and user is not None
        with pytest.raises(TwoFactorRequiredError):
            await company_2fa.assert_company_2fa_satisfied(db, comp, user, session=live_sess)

    _in_app(client, assert_session_mfa_cleared)

    # 4. Conversely, if the current session genuinely authenticated via passkey,
    #    disabling TOTP keeps session.mfa_verified_at intact.
    _secret2, codes2 = _enable_totp(client)

    async def mark_passkey_session(db: AsyncSession) -> None:
        live_sess = await db.scalar(
            select(UserSession).where(UserSession.user_id == uid, UserSession.revoked_at.is_(None))
        )
        assert live_sess is not None
        live_sess.auth_method = "passkey"
        live_sess.mfa_verified_at = utc_now()

    _in_app(client, mark_passkey_session)
    disabled2 = write(
        client,
        "POST",
        "/api/v1/account/totp/disable",
        json={"password": PASSWORD, "code": codes2[0]},
    )
    assert disabled2.status_code == 204

    async def assert_passkey_mfa_kept(db: AsyncSession) -> None:
        live_sess = await db.scalar(
            select(UserSession).where(UserSession.user_id == uid, UserSession.revoked_at.is_(None))
        )
        assert live_sess is not None
        assert live_sess.mfa_verified_at is not None

    _in_app(client, assert_passkey_mfa_kept)


def test_verify_second_factor_observes_fresh_totp_under_lock(
    client: TestClient, totp_key: str
) -> None:
    """verify_second_factor locks and refreshes User so newly enabled TOTP is never skipped."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _verify_email_from_outbox(client)
    secret, codes = _enable_totp(client)
    del secret

    async def work(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        with pytest.raises(InvalidTotpCodeError):
            await totp_service.verify_second_factor(db, user, code=None)
        assert await totp_service.verify_second_factor(db, user, code=codes[0]) is True

    _in_app(client, work)


def test_email_token_expiry_checked_under_lock_and_bankid_email_release_resend(
    client: TestClient, outbox: RecordingMailer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expired links fail under User lock; BankID PUT /account/email detects concurrent release."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])

    # 1. Token expires between initial lookup and post-User-lock update.
    async def test_redeem_expiry_after_lock(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        verify_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.VERIFY_EMAIL)
        change_link = await email_tokens.request_email_change(
            db, user, new_email="ny-kari@example.no"
        )
        assert change_link is not None
        await db.flush()

        base_now = utc_now()
        calls = {"n": 0}

        def advancing_clock() -> Any:
            calls["n"] += 1
            # First call (pre-lock check) sees live token; second call (post-lock) sees expired.
            return base_now if calls["n"] == 1 else base_now + timedelta(days=5)

        monkeypatch.setattr(email_tokens, "utc_now", advancing_clock)
        try:
            with pytest.raises(InvalidEmailTokenError):
                await email_tokens.verify_email(db, token=verify_link.token)
            calls["n"] = 0
            with pytest.raises(InvalidEmailTokenError):
                await email_tokens.confirm_email_change(db, token=change_link.token)
        finally:
            monkeypatch.undo()

    _in_app(client, test_redeem_expiry_after_lock)

    # 2. BankID account whose unconfirmed email is concurrently released to
    #    @released.invalid still sends verification mail if user re-submits original email.
    async def make_bankid_and_release(db: AsyncSession) -> int:
        hold_tok = await provider_signup.hold(
            db,
            IdentityProvider.BANKID,
            OidcProfile(
                subject="bankid-put-email-race",
                email=None,
                email_verified=False,
                full_name="BankID Bruker",
            ),
            redirect_to=None,
        )
        bankid_user = await provider_signup.complete_signup(
            db, token=hold_tok, email="bankid-race@example.no"
        )
        return bankid_user.id

    bankid_uid = _in_app(client, make_bankid_and_release)
    # Sign in with a fresh session for the BankID user.
    from myntos.auth.sessions import issue_session

    async def mint_bankid_token(db: AsyncSession) -> str:
        bu = await db.get(User, bankid_uid)
        assert bu is not None
        issued = await issue_session(db, bu, auth_method="bankid", mfa_verified_at=utc_now())
        return issued.token

    bankid_token = _in_app(client, mint_bankid_token)

    # Simulate concurrent release before PUT /account/email runs.
    async def release_in_db(db: AsyncSession) -> None:
        bu = await db.get(User, bankid_uid)
        assert bu is not None
        bu.email = email_tokens.released_unconfirmed_email(bankid_uid)

    _in_app(client, release_in_db)
    outbox.sent.clear()

    res = client.put(
        "/api/v1/account/email",
        json={"email": "bankid-race@example.no"},
        headers={"Authorization": f"Bearer {bankid_token}"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["email"] == "bankid-race@example.no"
    assert len(outbox.sent) == 1
    assert outbox.sent[0].to == "bankid-race@example.no"


def test_accept_invitation_reloads_locked_user_and_trims_employee_email(
    client: TestClient,
) -> None:
    """accept_invitation observes fresh User email/status under lock and trims Employee.email."""
    owner = register(client, KARI, full_name="Kari Eier")
    owner_uid = int(owner["user"]["id"])
    company = create_company(client, owner["memberships"][0]["organization_id"])
    cid = int(company["id"])

    ola_client = TestClient(client.app, base_url=TEST_ORIGIN)
    ola = register(ola_client, OLA, full_name="Ola Ansatt")
    ola_uid = int(ola["user"]["id"])
    sessions = _sessions(client)

    async def work(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        owner_mem = await identity_service.get_company_membership(
            db, company_id=cid, user_id=owner_uid
        )
        assert comp is not None
        _inv, inv_token = await identity_service.invite_member(
            db,
            company=comp,
            actor=owner_mem,
            email=OLA,
            role=OrganizationRole.EMPLOYEE,
        )
        # Seed unlinked Employee row with mixed case + leading/trailing spaces in email.
        emp = Employee(
            company_id=cid,
            full_name="Ola Ansatt",
            email="  OLA@Example.NO  ",
            fnr_encrypted=b"test-encrypted-fnr",
            fnr_hmac="0" * 64,
            fnr_masked="010190 *****",
            is_active=True,
        )
        db.add(emp)
        await db.commit()

        # Load Ola into this session, then change Ola's email in a separate session.
        stale_ola = await db.get(User, ola_uid)
        assert stale_ola is not None
        assert stale_ola.email == OLA

        async with sessions() as side:
            await side.execute(
                sa.update(User).where(User.id == ola_uid).values(email="ola-changed@example.no")
            )
            await side.commit()

        # accept_invitation must observe the fresh DB email and refuse without claiming.
        with pytest.raises(InvitationEmailMismatchError):
            await identity_service.accept_invitation(db, token=inv_token, user=stale_ola)

        # Restore email, then accept -> Employee with padded/mixed-case email auto-links.
        async with sessions() as side:
            await side.execute(sa.update(User).where(User.id == ola_uid).values(email=OLA))
            await side.commit()

        membership = await identity_service.accept_invitation(db, token=inv_token, user=stale_ola)
        assert membership.role is OrganizationRole.EMPLOYEE
        reloaded_emp = await db.scalar(
            select(Employee)
            .where(Employee.company_id == cid, Employee.user_id == ola_uid)
            .execution_options(populate_existing=True)
        )
        assert reloaded_emp is not None

    _in_app(client, work)


def test_agent_key_mail_uses_active_brand_name_in_nb_and_en(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All agent/integration key mails interpolate brand.brand_name() instead of 'Myntos'."""
    monkeypatch.setattr(brand, "brand_name", lambda: "NordRegnskap")
    for lang in ("nb", "en"):
        mails = [
            agent_key_mail.key_created_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="Bot",
                company_name="Fjord AS",
                url="https://app.example/organisasjon/#tilgang",
                language=lang,
            ),
            agent_key_mail.batch_keys_created_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="BatchBot",
                company_names=["Fjord AS", "Dal AS"],
                url="https://app.example/klienter/#api-nokler",
                language=lang,
            ),
            agent_key_mail.key_first_used_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="Bot",
                company_name="Fjord AS",
                client="Claude",
                url="https://app.example/organisasjon/#tilgang",
                language=lang,
            ),
            agent_key_mail.key_stopped_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="Bot",
                company_name="Fjord AS",
                reason=AgentKeyStop.REUSE,
                url="https://app.example/organisasjon/#tilgang",
                language=lang,
            ),
            agent_key_mail.integration_key_created_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="Shop",
                company_name="Fjord AS",
                url="https://app.example/organisasjon/#integrasjoner",
                language=lang,
            ),
            agent_key_mail.integration_key_stopped_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="Shop",
                company_name="Fjord AS",
                reason=AgentKeyStop.REFUSALS,
                url="https://app.example/organisasjon/#integrasjoner",
                language=lang,
            ),
            agent_key_mail.integration_key_stopped_mail(
                to="kari@example.no",
                full_name="Kari Nordmann",
                key_name="Shop",
                company_name="Fjord AS",
                reason=AgentKeyStop.PERSON,
                url="https://app.example/organisasjon/#integrasjoner",
                language=lang,
            ),
        ]
        for message in mails:
            assert "Myntos" not in message.subject
            assert "Myntos" not in message.text
            assert message.html is not None
            assert "Myntos" not in message.html
            assert "NordRegnskap" in message.text
            assert "NordRegnskap" in message.html


@pytest.mark.asyncio
async def test_brreg_decimal_capital_and_postal_diff_plus_norgesbank_bom_and_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Brreg preserves exact Decimal capital/postal diffs; Norges Bank handles BOM/order."""
    # 1. Exact Decimal parsing for share capital above IEEE 754 float53 precision.
    raw_json = (
        '{"organisasjonsnummer":"923609016","navn":"STOR KAPITAL ASA",'
        '"kapital":{"belop":123456789012345.67,"antallAksjer":1000,"valuta":"NOK"}}'
    )
    monkeypatch.setattr(
        brreg,
        "_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    200,
                    content=raw_json.encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
            )
        ),
    )
    unit = await brreg.lookup_unit(ORGNR)
    assert unit.capital is not None
    assert unit.capital.amount == "123456789012345.67"

    # 2. Same street line (or empty) with different postal code is preserved as postal address.
    distinct_postal = brreg._unit_from(
        {
            "organisasjonsnummer": ORGNR,
            "navn": "POSTKODE AS",
            "forretningsadresse": {
                "adresse": ["Storgata 1"],
                "postnummer": "0150",
                "poststed": "OSLO",
            },
            "postadresse": {
                "adresse": ["Storgata 1"],
                "postnummer": "0101",
                "poststed": "OSLO",
            },
        }
    )
    assert distinct_postal.postal_address_line == "Storgata 1"
    assert distinct_postal.postal_address_postal_code == "0101"
    assert distinct_postal.postal_address_city == "OSLO"

    identical_postal = brreg._unit_from(
        {
            "organisasjonsnummer": ORGNR,
            "navn": "SAMME ADRESSE AS",
            "forretningsadresse": {
                "adresse": ["Storgata 1"],
                "postnummer": "0150",
                "poststed": "OSLO",
            },
            "postadresse": {
                "adresse": ["Storgata 1"],
                "postnummer": "0150",
                "poststed": "OSLO",
            },
        }
    )
    assert identical_postal.postal_address_line is None
    assert identical_postal.postal_address_postal_code is None
    assert identical_postal.postal_address_city is None

    # 3. Norges Bank CSV with leading UTF-8 BOM and descending / out-of-order dates
    #    must still select the most recent observation on or before ``on``.
    csv_bom_desc = (
        "\ufeffTIME_PERIOD;OBS_VALUE;UNIT_MULT\n"
        "2026-06-15;11.8000;0\n"
        "2026-06-12;11.6500;0\n"
        "2026-06-10;11.4000;0\n"
    )
    parsed = norgesbank._parse(csv_bom_desc, currency_code="EUR", on=date(2026, 6, 13))
    assert parsed is not None
    assert parsed.quoted_on == date(2026, 6, 12)
    assert parsed.kroner_per_unit == Decimal("11.6500")
