"""Pass-5 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oidc import OidcProfile
from myntos.auth.passwords import hashed as orig_hashed
from myntos.auth.passwords import verified as orig_verified
from myntos.auth.totp import totp_code
from myntos.core.clock import utc_now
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
    AccountLockedError,
    BankidAccountError,
    InvalidBiometricDeviceError,
    InvalidCredentialsError,
    InvalidEmailTokenError,
    InvalidTotpChallengeError,
    NoLinkedAccountError,
    UnverifiedProviderEmailError,
)
from myntos.domain.identity.models import (
    BiometricDevice,
    BiometricPlatform,
    EmailTokenPurpose,
    IdentityProvider,
    Organization,
    OrganizationMembership,
    TotpLoginChallenge,
    User,
    UserIdentity,
)
from myntos.domain.identity.service import passwords as passwords_mod
from myntos.domain.identity.service import providers as providers_mod
from tests.conftest import PASSWORD, register
from tests.test_biometric_auth import _generate_p256_pair, _sign_der
from tests.test_totp_auth import _enable_totp, _verify_email_from_outbox

KARI = "kari@example.no"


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


def test_change_password_rejects_concurrent_password_rotation_and_retires_reset_links(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """change_password refuses concurrent password rotation and retires reset links."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        newer_hash = await orig_hashed("OfferetsNyePassord!2026")

        # 1. Simulate a concurrent password reset/change committing while
        #    change_password is verifying the old password in Argon2.
        async def verified_with_concurrent_rotation(raw: str, stored: str | None) -> bool:
            ok = await orig_verified(raw, stored)
            async with sessions() as side:
                await side.execute(
                    sa.update(User).where(User.id == uid).values(password_hash=newer_hash)
                )
                await side.commit()
            return ok

        monkeypatch.setattr(passwords_mod, "verified", verified_with_concurrent_rotation)
        try:
            with pytest.raises(InvalidCredentialsError):
                await identity_service.change_password(
                    db, user, current=PASSWORD, new="AngriperPassord!2026"
                )
        finally:
            monkeypatch.setattr(passwords_mod, "verified", orig_verified)

        reloaded = await db.scalar(
            select(User).where(User.id == uid).execution_options(populate_existing=True)
        )
        assert reloaded is not None
        assert reloaded.password_hash == newer_hash

        # 2. Normal password change retires pending RESET_PASSWORD and
        #    CHANGE_EMAIL links and clears any expired locked_until timestamp.
        reloaded.locked_until = utc_now() - timedelta(minutes=5)
        reloaded.failed_login_attempts = 2
        await db.flush()
        reset_link = await email_tokens.issue_link(db, reloaded, EmailTokenPurpose.RESET_PASSWORD)
        change_link = await email_tokens.request_email_change(
            db, reloaded, new_email="ny-kari@example.no"
        )
        assert change_link is not None
        await db.flush()

        await identity_service.change_password(
            db,
            reloaded,
            current="OfferetsNyePassord!2026",
            new="KariSittEndeligePassord!2026",
        )
        assert reloaded.locked_until is None
        assert reloaded.failed_login_attempts == 0

        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.reset_password(
                db, token=reset_link.token, new_password="UgyldigGjenbruk!2026"
            )
        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.confirm_email_change(db, token=change_link.token)

    _in_app(client, exercise)


def test_sign_in_with_provider_guards_email_change_and_same_subject_races(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Federated login must never link/reclaim an account whose email moved before FOR UPDATE."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        orig_get_by_email = identity_service.get_user_by_email
        orig_identity_for = providers_mod._identity_for

        original_user = await db.get(User, uid)
        assert original_user is not None
        original_hash = original_user.password_hash
        assert original_hash is not None
        assert original_user.email_verified_at is None

        # 1. Account A currently has unverified KARI. During get_user_by_email,
        #    Account A migrates its email to kari-migrert@example.no before
        #    sign_in_with_provider acquires User FOR UPDATE. sign_in_with_provider
        #    must NOT reclaim or attach Google to Account A; it must create a
        #    separate fresh account for KARI.
        raced_once = False

        async def get_email_then_migrate(s: AsyncSession, email: str) -> User | None:
            nonlocal raced_once
            found = await orig_get_by_email(s, email)
            if not raced_once and found is not None and found.id == uid:
                raced_once = True
                async with sessions() as side:
                    await side.execute(
                        sa.update(User)
                        .where(User.id == uid)
                        .values(email="kari-migrert@example.no")
                    )
                    await side.commit()
            return found

        monkeypatch.setattr(providers_mod, "get_user_by_email", get_email_then_migrate)
        try:
            signed = await identity_service.sign_in_with_provider(
                db,
                IdentityProvider.GOOGLE,
                OidcProfile(
                    subject="google-sub-fresh-owner",
                    email=KARI,
                    email_verified=True,
                    full_name="Ny Kari",
                ),
            )
        finally:
            monkeypatch.setattr(providers_mod, "get_user_by_email", orig_get_by_email)

        assert signed.created is True
        assert signed.reclaimed is False
        assert signed.user.id != uid
        assert signed.user.email == KARI

        # Account A stayed untouched with its migrated address and original password.
        account_a = await db.scalar(
            select(User).where(User.id == uid).execution_options(populate_existing=True)
        )
        assert account_a is not None
        assert account_a.email == "kari-migrert@example.no"
        assert account_a.password_hash == original_hash
        a_identities = await identity_service.list_identities(db, uid)
        assert a_identities == []

        # Commit step 1 so SQLite allows the concurrent writer in step 2.
        fresh_uid = signed.user.id
        await db.commit()

        # 2. Same race with allow_create=False (mobile login) must raise
        #    NoLinkedAccountError rather than attaching to the migrated account.
        raced_mobile = False

        async def get_email_then_migrate_mobile(s: AsyncSession, email: str) -> User | None:
            nonlocal raced_mobile
            found = await orig_get_by_email(s, email)
            if not raced_mobile and found is not None and found.id == uid:
                raced_mobile = True
                async with sessions() as side:
                    await side.execute(
                        sa.update(User)
                        .where(User.id == uid)
                        .values(email="kari-migrert-2@example.no")
                    )
                    await side.commit()
            return found

        monkeypatch.setattr(providers_mod, "get_user_by_email", get_email_then_migrate_mobile)
        try:
            with pytest.raises(NoLinkedAccountError):
                await identity_service.sign_in_with_provider(
                    db,
                    IdentityProvider.GOOGLE,
                    OidcProfile(
                        subject="google-sub-mobile-miss",
                        email="kari-migrert@example.no",
                        email_verified=True,
                        full_name="Mobile Kari",
                    ),
                    allow_create=False,
                )
        finally:
            monkeypatch.setattr(providers_mod, "get_user_by_email", orig_get_by_email)

        # 3. Concurrent duplicate callback with the SAME (provider, subject) on
        #    an already-verified account succeeds cleanly instead of failing with
        #    IdentityAlreadyLinkedError.

        async def miss_identity_once(
            s: AsyncSession, p: IdentityProvider, sub: str
        ) -> UserIdentity | None:
            del s, p, sub
            return None

        monkeypatch.setattr(providers_mod, "_identity_for", miss_identity_once)
        try:
            dup_signed = await identity_service.sign_in_with_provider(
                db,
                IdentityProvider.GOOGLE,
                OidcProfile(
                    subject="google-sub-fresh-owner",
                    email=KARI,
                    email_verified=True,
                    full_name="Ny Kari",
                ),
            )
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", orig_identity_for)

        assert dup_signed.user.id == fresh_uid
        assert dup_signed.created is False
        assert dup_signed.reclaimed is False

    _in_app(client, exercise)


def test_sign_in_with_provider_and_linked_identity_observe_concurrent_unlink_and_bankid_switch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Known-subject provider and BankID logins re-check link & status under User FOR UPDATE."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        orig_identity_for = providers_mod._identity_for
        user = await db.get(User, uid)
        assert user is not None
        user.email_verified_at = utc_now()
        await identity_service.link_provider(
            db,
            user,
            IdentityProvider.MICROSOFT,
            OidcProfile(
                subject="ms-race-sub",
                email=KARI,
                email_verified=True,
                full_name="Kari Nordmann",
            ),
        )
        await db.commit()

        # 1. Microsoft identity is unlinked by a concurrent session right after
        #    _identity_for returns it; an unverified profile must not sign in
        #    through the deleted link and must fail with UnverifiedProviderEmailError.
        async def identity_then_unlink(
            s: AsyncSession, p: IdentityProvider, sub: str
        ) -> UserIdentity | None:
            found = await orig_identity_for(s, p, sub)
            if found is not None:
                async with sessions() as side:
                    side_user = await side.get(User, uid)
                    assert side_user is not None
                    await identity_service.unlink_provider(side, side_user, p)
                    await side.commit()
            return found

        monkeypatch.setattr(providers_mod, "_identity_for", identity_then_unlink)
        try:
            with pytest.raises(UnverifiedProviderEmailError):
                await identity_service.sign_in_with_provider(
                    db,
                    IdentityProvider.MICROSOFT,
                    OidcProfile(
                        subject="ms-race-sub",
                        email=KARI,
                        email_verified=False,
                        full_name="Kari Nordmann",
                    ),
                )
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", orig_identity_for)

        # 2. Re-link Google, then concurrently switch to BankID right after
        #    _identity_for returns Google -> must raise BankidAccountError.
        user = await db.scalar(
            select(User).where(User.id == uid).execution_options(populate_existing=True)
        )
        assert user is not None
        await identity_service.link_provider(
            db,
            user,
            IdentityProvider.GOOGLE,
            OidcProfile(
                subject="google-race-sub",
                email=KARI,
                email_verified=True,
                full_name="Kari Nordmann",
            ),
        )
        await db.commit()

        async def identity_then_bankid(
            s: AsyncSession, p: IdentityProvider, sub: str
        ) -> UserIdentity | None:
            found = await orig_identity_for(s, p, sub)
            if found is not None and p is IdentityProvider.GOOGLE:
                async with sessions() as side:
                    side_user = await side.get(User, uid)
                    assert side_user is not None
                    await identity_service.link_provider(
                        side,
                        side_user,
                        IdentityProvider.BANKID,
                        OidcProfile(
                            subject="bankid-race-sub",
                            email=None,
                            email_verified=False,
                            full_name="Kari Nordmann",
                        ),
                    )
                    await side.commit()
            return found

        monkeypatch.setattr(providers_mod, "_identity_for", identity_then_bankid)
        try:
            with pytest.raises(BankidAccountError):
                await identity_service.sign_in_with_provider(
                    db,
                    IdentityProvider.GOOGLE,
                    OidcProfile(
                        subject="google-race-sub",
                        email=KARI,
                        email_verified=True,
                        full_name="Kari Nordmann",
                    ),
                )
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", orig_identity_for)

        # 3. sign_in_with_linked_identity (BankID): account is deactivated right
        #    after _identity_for -> must raise AccountDisabledError.
        async def bankid_then_disable(
            s: AsyncSession, p: IdentityProvider, sub: str
        ) -> UserIdentity | None:
            found = await orig_identity_for(s, p, sub)
            if found is not None and p is IdentityProvider.BANKID:
                async with sessions() as side:
                    await side.execute(
                        sa.update(User).where(User.id == uid).values(is_active=False)
                    )
                    await side.commit()
            return found

        monkeypatch.setattr(providers_mod, "_identity_for", bankid_then_disable)
        try:
            with pytest.raises(AccountDisabledError):
                await identity_service.sign_in_with_linked_identity(
                    db, IdentityProvider.BANKID, "bankid-race-sub"
                )
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", orig_identity_for)

        # 4. Re-enable account; BankID row is removed (switch to email) right
        #    after _identity_for -> sign_in_with_linked_identity returns None cleanly.
        async with sessions() as side:
            await side.execute(sa.update(User).where(User.id == uid).values(is_active=True))
            await side.commit()

        async def bankid_then_remove(
            s: AsyncSession, p: IdentityProvider, sub: str
        ) -> UserIdentity | None:
            found = await orig_identity_for(s, p, sub)
            if found is not None and p is IdentityProvider.BANKID:
                async with sessions() as side:
                    await side.execute(
                        sa.delete(UserIdentity).where(
                            UserIdentity.user_id == uid,
                            UserIdentity.provider == IdentityProvider.BANKID,
                        )
                    )
                    await side.commit()
            return found

        monkeypatch.setattr(providers_mod, "_identity_for", bankid_then_remove)
        try:
            result = await identity_service.sign_in_with_linked_identity(
                db, IdentityProvider.BANKID, "bankid-race-sub"
            )
            assert result is None
        finally:
            monkeypatch.setattr(providers_mod, "_identity_for", orig_identity_for)

    _in_app(client, exercise)


def test_totp_and_biometric_verify_challenge_observe_fresh_user_state_under_lock(
    client: TestClient, totp_key: str
) -> None:
    """TOTP and biometric step-2 verify must reload User/device/challenge under User FOR UPDATE."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _verify_email_from_outbox(client)
    secret, _codes = _enable_totp(client)
    priv, spki_b64, _ = _generate_p256_pair()
    sessions = _sessions(client)

    async def exercise(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None

        # 1. TOTP verify_login_challenge sees concurrent lockout & deactivation
        #    even when a stale User instance is already cached in the session.
        challenge = await totp_service.issue_login_challenge(db, user, issue_bearer_token=False)
        enrolled = await biometric_service.enroll_device(
            db,
            user,
            device_name="iPhone 16 Pro",
            platform=BiometricPlatform.IOS,
            public_key_spki=spki_b64,
        )
        bio_ch = await biometric_service.issue_login_challenge(
            db, device_key_id=enrolled.device_key_id
        )
        await db.commit()

        # Warm SQLAlchemy identity map with unlocked, active User & active device.
        cached_user = await db.get(User, uid)
        cached_dev = await db.get(BiometricDevice, enrolled.device.id)
        assert cached_user is not None and cached_user.locked_until is None
        assert cached_dev is not None and cached_dev.revoked_at is None

        # Lock out account in another session; TOTP verify must observe it and
        # must NOT overwrite locked_until to None.
        lock_deadline = utc_now() + timedelta(minutes=15)
        async with sessions() as side:
            await side.execute(
                sa.update(User).where(User.id == uid).values(locked_until=lock_deadline)
            )
            await side.commit()

        with pytest.raises(AccountLockedError):
            await totp_service.verify_login_challenge(
                db, challenge_token=challenge.token, code=totp_code(secret)
            )

        # Clear lockout, then deactivate account in another session -> both TOTP
        # and biometric verify must observe is_active=False even with cached User.
        async with sessions() as side:
            await side.execute(
                sa.update(User).where(User.id == uid).values(locked_until=None, is_active=False)
            )
            await side.commit()

        with pytest.raises(AccountDisabledError):
            await totp_service.verify_login_challenge(
                db, challenge_token=challenge.token, code=totp_code(secret)
            )
        sig = _sign_der(priv, device_key_id=enrolled.device_key_id, nonce=bio_ch.nonce)
        with pytest.raises(AccountDisabledError):
            await biometric_service.verify_login_challenge(
                db,
                device_key_id=enrolled.device_key_id,
                challenge_token=bio_ch.challenge_token,
                signature=sig,
            )

        # Re-activate account, then revoke the biometric device and delete the
        # TOTP challenge in another session -> both must fail cleanly.
        async with sessions() as side:
            await side.execute(sa.update(User).where(User.id == uid).values(is_active=True))
            await side.execute(
                sa.update(BiometricDevice)
                .where(BiometricDevice.id == enrolled.device.id)
                .values(revoked_at=utc_now())
            )
            await side.execute(
                sa.delete(TotpLoginChallenge).where(TotpLoginChallenge.user_id == uid)
            )
            await side.commit()

        with pytest.raises(InvalidTotpChallengeError):
            await totp_service.verify_login_challenge(
                db, challenge_token=challenge.token, code=totp_code(secret)
            )
        with pytest.raises(InvalidBiometricDeviceError):
            await biometric_service.verify_login_challenge(
                db,
                device_key_id=enrolled.device_key_id,
                challenge_token=bio_ch.challenge_token,
                signature=sig,
            )

    _in_app(client, exercise)


def test_default_organization_name_respects_255_char_limit_for_long_federated_names(
    client: TestClient,
) -> None:
    """Long OIDC/BankID names must produce an Organization.name <= 255 characters."""
    long_name = "A" * 255
    org_name = identity_service.default_organization_name(long_name, "long@example.no")
    assert len(org_name) <= 255
    assert org_name.endswith(" (privat)")

    long_local = ("b" * 260) + "@example.no"
    org_from_email = identity_service.default_organization_name("   ", long_local)
    assert len(org_from_email) <= 255
    assert org_from_email.endswith(" (privat)")

    async def exercise(db: AsyncSession) -> None:
        # 1. Google OIDC signup with 255-char full_name.
        signed = await identity_service.sign_in_with_provider(
            db,
            IdentityProvider.GOOGLE,
            OidcProfile(
                subject="google-long-name-sub",
                email="long-oidc@example.no",
                email_verified=True,
                full_name="L" * 255,
            ),
        )
        org_oidc = await db.scalar(
            select(Organization)
            .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
            .where(OrganizationMembership.user_id == signed.user.id)
        )
        assert org_oidc is not None
        assert len(org_oidc.name) <= 255
        assert org_oidc.name.endswith(" (privat)")

        # 2. BankID provider_signup with 255-char full_name.
        hold_tok = await provider_signup.hold(
            db,
            IdentityProvider.BANKID,
            OidcProfile(
                subject="bankid-long-name-sub",
                email=None,
                email_verified=False,
                full_name="B" * 255,
            ),
            redirect_to=None,
        )
        bankid_user = await provider_signup.complete_signup(
            db, token=hold_tok, email="long-bankid@example.no"
        )
        org_bankid = await db.scalar(
            select(Organization)
            .join(OrganizationMembership, OrganizationMembership.organization_id == Organization.id)
            .where(OrganizationMembership.user_id == bankid_user.id)
        )
        assert org_bankid is not None
        assert len(org_bankid.name) <= 255
        assert org_bankid.name.endswith(" (privat)")

    _in_app(client, exercise)
