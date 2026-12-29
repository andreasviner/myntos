"""Pass-2 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import companies as companies_endpoints
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.oidc import OidcProfile
from myntos.auth.passkey_models import PasskeyChallenge
from myntos.auth.passwords import hashed as orig_hashed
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
    BankidAccountError,
    InvalidEmailTokenError,
    InvalidInvitationError,
    InvalidProviderSignupError,
)
from myntos.domain.identity.invitation_mail import _first_name
from myntos.domain.identity.models import (
    BiometricLoginChallenge,
    BiometricPlatform,
    CompanyMembership,
    EmailTokenPurpose,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    OrganizationRole,
    PendingProviderSignup,
    TotpLoginChallenge,
    User,
    UserEmailToken,
    UserIdentity,
    UserSession,
    UserTotp,
)
from myntos.domain.ledger.models import Company
from myntos.integrations import brreg
from myntos.integrations.altinn.authorized_parties import AuthorizedParty
from tests.conftest import (
    PASSWORD,
    TEST_ORIGIN,
    RecordingMailer,
    join_company,
    register,
    write,
)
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


def test_soft_deleted_user_rejected_across_all_identity_domain_helpers(
    client: TestClient, totp_key: str
) -> None:
    """Soft-deleted rows (deleted_at IS NOT NULL, even with is_active=True) fail closed.

    Covers both pending handoffs from be-auth-sessions plus every other identity
    domain helper: no password rehash/lockout mutation, no TOTP challenge spend,
    no email-token spend, no provider sign-in/link/unlink, no biometric enroll,
    and no inviter authority from a soft-deleted account.
    """
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    company = create_company(client, session["memberships"][0]["organization_id"])
    cid = int(company["id"])
    _verify_email_from_outbox(client)
    secret, _codes = _enable_totp(client)
    _priv, spki_b64, _ = _generate_p256_pair()

    other = TestClient(client.app, base_url=TEST_ORIGIN)
    register(other, OLA, full_name="Ola Kollega")

    async def exercise(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        comp = await db.scalar(select(Company).where(Company.id == cid))
        kari_mem = await identity_service.get_company_membership(db, company_id=cid, user_id=uid)
        assert user is not None and user_session is not None and comp is not None

        # Seed linked provider, pending TOTP login challenge, email tokens, and invitation.
        db.add(
            UserIdentity(
                user_id=uid,
                provider=IdentityProvider.GOOGLE,
                subject="soft-del-google-sub",
                email_at_provider=KARI,
            )
        )
        challenge = await totp_service.issue_login_challenge(db, user, issue_bearer_token=False)
        reset_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        change_link = await email_tokens.request_email_change(db, user, new_email="ny@example.no")
        assert change_link is not None
        _inv, inv_token = await identity_service.invite_member(
            db, company=comp, actor=kari_mem, email=OLA, role=OrganizationRole.MEMBER
        )
        await db.flush()

        # Soft-delete the row while leaving is_active=True and password_hash intact.
        original_hash = user.password_hash
        user.failed_login_attempts = 2
        user.deleted_at = utc_now()
        user.is_active = True
        await db.flush()

        # 1. Password helpers refuse without rehashing or touching lockout counters.
        with pytest.raises(AccountDisabledError):
            await identity_service.authenticate_with_password(db, email=KARI, password=PASSWORD)
        assert user.password_hash == original_hash
        assert user.failed_login_attempts == 2

        with pytest.raises(AccountDisabledError):
            await identity_service.confirm_identity(
                db, user, password=PASSWORD, session=user_session, action="teste"
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.change_password(
                db, user, current=PASSWORD, new="NyttSterktPassord!2026"
            )

        # 2. Federated provider helpers refuse both by sub and by verified email.
        with pytest.raises(AccountDisabledError):
            await identity_service.sign_in_with_provider(
                db,
                IdentityProvider.GOOGLE,
                OidcProfile(
                    subject="soft-del-google-sub",
                    email=KARI,
                    email_verified=True,
                    full_name="Kari Nordmann",
                ),
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.sign_in_with_provider(
                db,
                IdentityProvider.MICROSOFT,
                OidcProfile(
                    subject="soft-del-ms-sub",
                    email=KARI,
                    email_verified=True,
                    full_name="Kari Nordmann",
                ),
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.sign_in_with_linked_identity(
                db, IdentityProvider.GOOGLE, "soft-del-google-sub"
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.link_provider(
                db,
                user,
                IdentityProvider.MICROSOFT,
                OidcProfile(
                    subject="soft-del-ms-link",
                    email=KARI,
                    email_verified=True,
                    full_name="Kari Nordmann",
                ),
            )
        with pytest.raises(AccountDisabledError):
            await identity_service.unlink_provider(db, user, IdentityProvider.GOOGLE)

        # 3. TOTP helpers refuse WITHOUT spending attempts or consuming the challenge.
        with pytest.raises(AccountDisabledError):
            await totp_service.verify_login_challenge(
                db, challenge_token=challenge.token, code=totp_code(secret)
            )
        stored_challenge = await db.scalar(
            select(TotpLoginChallenge).where(TotpLoginChallenge.user_id == uid)
        )
        assert stored_challenge is not None
        assert stored_challenge.attempts == 0
        assert stored_challenge.consumed_at is None

        with pytest.raises(AccountDisabledError):
            await totp_service.issue_login_challenge(db, user, issue_bearer_token=False)
        with pytest.raises(AccountDisabledError):
            await totp_service.issue_email_otp_challenge(db, user, issue_bearer_token=False)
        with pytest.raises(AccountDisabledError):
            await totp_service.verify_second_factor(db, user, code=totp_code(secret))

        # 4. Email token helpers refuse WITHOUT spending tokens.
        assert await email_tokens.request_password_reset(db, email=KARI) is None
        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.reset_password(
                db, token=reset_link.token, new_password="NyttSterktPassord!2026"
            )
        with pytest.raises(InvalidEmailTokenError):
            await email_tokens.confirm_email_change(db, token=change_link.token)
        with pytest.raises(AccountDisabledError):
            await email_tokens.issue_link(db, user, EmailTokenPurpose.VERIFY_EMAIL)
        with pytest.raises(AccountDisabledError):
            await email_tokens.request_email_change(db, user, new_email="ny2@example.no")
        with pytest.raises(AccountDisabledError):
            await email_tokens.update_unconfirmed_bankid_email(
                db, user, new_email="bankid-ny@example.no"
            )
        refreshed_reset = await db.get(UserEmailToken, reset_link.row.id)
        refreshed_change = await db.get(UserEmailToken, change_link.row.id)
        assert refreshed_reset is not None and refreshed_reset.consumed_at is None
        assert refreshed_change is not None and refreshed_change.consumed_at is None

        # 5. Profile edit, biometric enrollment, and inviter authority refuse soft-deleted users.
        with pytest.raises(AccountDisabledError):
            await identity_service.update_full_name(db, user, full_name="Nytt Navn")
        with pytest.raises(AccountDisabledError):
            await biometric_service.enroll_device(
                db,
                user,
                device_name="iPhone 16",
                platform=BiometricPlatform.IOS,
                public_key_spki=spki_b64,
            )
        with pytest.raises(InvalidInvitationError):
            await identity_service.describe_invitation(db, token=inv_token)

    _in_app(client, exercise)


def test_change_password_and_totp_setup_refuse_concurrent_bankid_switch_race(
    client: TestClient, totp_key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent BankID switch during Argon2 cannot be overwritten by password/TOTP writes."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _verify_email_from_outbox(client)

    from myntos.domain.identity.service import passwords as passwords_mod

    orig_confirm = identity_service.confirm_identity

    async def race_work(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        user_session = await db.scalar(select(UserSession).where(UserSession.user_id == uid))
        assert user is not None and user_session is not None

        # 1. During change_password's Argon2 hash, account switches to BankID.
        async def hash_while_switching_to_bankid(raw: str) -> str:
            digest = await orig_hashed(raw)
            await identity_service.link_provider(
                db,
                user,
                IdentityProvider.BANKID,
                OidcProfile(
                    subject="bankid-race-pw-sub",
                    email=None,
                    email_verified=False,
                    full_name="Kari Nordmann",
                ),
            )
            return digest

        monkeypatch.setattr(passwords_mod, "hashed", hash_while_switching_to_bankid)
        try:
            with pytest.raises(BankidAccountError):
                await identity_service.change_password(
                    db, user, current=PASSWORD, new="NyttSterktPassord!2026"
                )
        finally:
            monkeypatch.setattr(passwords_mod, "hashed", orig_hashed)

        reloaded = await db.scalar(
            select(User).where(User.id == uid).execution_options(populate_existing=True)
        )
        assert reloaded is not None and reloaded.password_hash is None

        # Restore password-only state to test begin_setup race against BankID switch.
        await db.execute(delete(UserIdentity).where(UserIdentity.user_id == uid))
        reloaded.password_hash = await orig_hashed(PASSWORD)
        await db.flush()

        async def confirm_while_switching_to_bankid(
            db_inner: AsyncSession, u: User, **kwargs: Any
        ) -> None:
            await orig_confirm(db_inner, u, **kwargs)
            await identity_service.link_provider(
                db_inner,
                u,
                IdentityProvider.BANKID,
                OidcProfile(
                    subject="bankid-race-totp-sub",
                    email=None,
                    email_verified=False,
                    full_name="Kari Nordmann",
                ),
            )

        monkeypatch.setattr(identity_service, "confirm_identity", confirm_while_switching_to_bankid)
        try:
            with pytest.raises(BankidAccountError):
                await totp_service.begin_setup(
                    db, reloaded, password=PASSWORD, session=user_session
                )
        finally:
            monkeypatch.setattr(identity_service, "confirm_identity", orig_confirm)

        assert await db.scalar(select(UserTotp.id).where(UserTotp.user_id == uid)) is None

    _in_app(client, race_work)


def test_revoke_others_and_recovery_rotation_purge_in_flight_login_challenges(
    client: TestClient, totp_key: str
) -> None:
    """Signing out other devices or rotating recovery codes kills pending login challenges."""
    del totp_key
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _verify_email_from_outbox(client)
    _priv, spki_b64, _ = _generate_p256_pair()

    async def seed_challenges(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        enrolled = await biometric_service.enroll_device(
            db,
            user,
            device_name="iPhone 16",
            platform=BiometricPlatform.IOS,
            public_key_spki=spki_b64,
        )
        await biometric_service.issue_login_challenge(db, device_key_id=enrolled.device_key_id)
        await totp_service.issue_login_challenge(db, user, issue_bearer_token=False)
        now = utc_now()
        db.add(
            PasskeyChallenge(
                user_id=uid,
                challenge="p" * 43,
                purpose="login",
                rp_id="app.example",
                created_at=now,
                expires_at=now + timedelta(minutes=5),
            )
        )
        await db.flush()

    async def challenge_counts(db: AsyncSession) -> tuple[int, int, int]:
        totp_c = len(
            (
                await db.scalars(
                    select(TotpLoginChallenge.id).where(TotpLoginChallenge.user_id == uid)
                )
            ).all()
        )
        bio_c = len(
            (
                await db.scalars(
                    select(BiometricLoginChallenge.id).where(BiometricLoginChallenge.user_id == uid)
                )
            ).all()
        )
        pk_c = len(
            (
                await db.scalars(select(PasskeyChallenge.id).where(PasskeyChallenge.user_id == uid))
            ).all()
        )
        return totp_c, bio_c, pk_c

    _in_app(client, seed_challenges)
    assert _in_app(client, challenge_counts) == (1, 1, 1)
    assert write(client, "POST", "/api/v1/account/sessions/revoke-others").status_code == 204
    assert _in_app(client, challenge_counts) == (0, 0, 0)

    # Rotating recovery codes also purges pending TOTP login challenges.
    _secret, codes = _enable_totp(client)

    async def seed_totp_only(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        await totp_service.issue_login_challenge(db, user, issue_bearer_token=False)

    _in_app(client, seed_totp_only)
    regen = write(
        client,
        "POST",
        "/api/v1/account/totp/recovery-codes",
        json={"password": PASSWORD, "code": codes[0]},
    )
    assert regen.status_code == 200, regen.text
    assert _in_app(client, challenge_counts) == (0, 0, 0)


def test_unlink_identity_and_revoke_all_devices_emit_security_alerts(
    client: TestClient, outbox: RecordingMailer
) -> None:
    """Unlinking a provider or revoking all biometric devices alerts the user and cleans state."""
    session = register(client, KARI, full_name="Kari Nordmann")
    uid = int(session["user"]["id"])
    _priv, spki_b64, _ = _generate_p256_pair()

    async def link_google_and_seed_attempt(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        now = utc_now()
        db.add_all(
            [
                UserIdentity(
                    user_id=uid,
                    provider=IdentityProvider.GOOGLE,
                    subject="unlink-alert-sub",
                    email_at_provider=KARI,
                ),
                OAuthLoginAttempt(
                    provider=IdentityProvider.GOOGLE,
                    state="unlink-pending-state",
                    nonce="unlink-nonce",
                    code_verifier="v" * 48,
                    created_at=now,
                    expires_at=now + timedelta(minutes=10),
                    intent=OAuthIntent.LINK,
                    user_id=uid,
                ),
            ]
        )
        await db.flush()

    _in_app(client, link_google_and_seed_attempt)
    outbox.sent.clear()

    unlinked = write(client, "DELETE", "/api/v1/account/identities/google")
    assert unlinked.status_code == 204, unlinked.text
    assert len(outbox.sent) == 1
    assert "Google" in outbox.sent[0].subject or "Google" in outbox.sent[0].text

    async def remaining_google_attempts(db: AsyncSession) -> int:
        rows = (
            await db.scalars(
                select(OAuthLoginAttempt.id).where(
                    OAuthLoginAttempt.user_id == uid,
                    OAuthLoginAttempt.provider == IdentityProvider.GOOGLE,
                    OAuthLoginAttempt.consumed_at.is_(None),
                )
            )
        ).all()
        return len(rows)

    assert _in_app(client, remaining_google_attempts) == 0

    # Enroll one biometric device and call revoke-all -> emits one alert.
    enrolled = write(
        client,
        "POST",
        "/api/v1/account/devices",
        json={
            "device_name": "iPhone 16",
            "platform": "ios",
            "public_key_spki": spki_b64,
            "password": PASSWORD,
        },
    )
    assert enrolled.status_code == 201
    outbox.sent.clear()

    assert write(client, "POST", "/api/v1/account/devices/revoke-all").status_code == 204
    assert len(outbox.sent) == 1

    # Second revoke-all when zero active devices remain sends no extra alert.
    outbox.sent.clear()
    assert write(client, "POST", "/api/v1/account/devices/revoke-all").status_code == 204
    assert outbox.sent == []


def test_companies_logos_handles_unicode_digits_and_redacts_recurring_channel_for_zero_books_roles(
    client: TestClient,
) -> None:
    """Non-ASCII digits never crash /companies/logos; zero-books roles redact recurring channel."""
    owner = register(client, KARI, full_name="Kari Eier")
    company = create_company(client, owner["memberships"][0]["organization_id"])
    cid = int(company["id"])

    # 1. Superscript '²' (isdigit() == True, int('²') raises ValueError) must return 200, not 500.
    logos_resp = client.get("/api/v1/companies/logos", params={"company_ids": "²,١٢٣,abc,-1,0"})
    assert logos_resp.status_code == 200, logos_resp.text
    assert logos_resp.json() == {"logos": []}

    # 2. Set a non-default recurring channel; ansatt/tilbud see "auto" while owner sees it.
    patched = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}",
        json={"recurring_default_channel": "ehf_og_epost"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["recurring_default_channel"] == "ehf_og_epost"

    join_company(client, cid, email="ansatt@example.no", role="ansatt", full_name="Anne Ansatt")
    ansatt_companies = client.get("/api/v1/companies").json()
    assert ansatt_companies[0]["recurring_default_channel"] == "auto"

    # Re-login as Kari to invite tilbud role.
    write(client, "POST", "/api/v1/auth/logout")
    write(client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD})
    join_company(client, cid, email="tilbud@example.no", role="tilbud", full_name="Tor Tilbud")
    tilbud_companies = client.get("/api/v1/companies").json()
    assert tilbud_companies[0]["recurring_default_channel"] == "auto"


def test_verify_company_rechecks_membership_and_role_after_altinn_io(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Demoting or removing a caller during Altinn HTTP I/O blocks POST /companies/{id}/bekreft."""
    owner = register(client, KARI, full_name="Kari Eier")
    company = create_company(client, owner["memberships"][0]["organization_id"], orgnr=ORGNR)
    cid = int(company["id"])

    ola_client = TestClient(client.app, base_url=TEST_ORIGIN)
    ola = register(ola_client, OLA, full_name="Ola Admin")
    ola_uid = int(ola["user"]["id"])

    async def grant_admin(db: AsyncSession) -> None:
        await identity_service.grant_company_access(
            db, company_id=cid, user_id=ola_uid, role=OrganizationRole.ADMIN
        )

    _in_app(client, grant_admin)
    sessions = _sessions(client)
    party = AuthorizedParty(
        party_id=42,
        name="Test AS",
        orgnr=ORGNR,
        person_id=None,
        party_uuid=None,
        type="Organization",
        unit_type="AS",
        is_deleted=False,
        only_hierarchy_element_with_no_access=False,
        authorized_roles=("REGNA",),
    )

    # 1. Demote Ola mid-Altinn call -> 403 permission_denied, company stays unverified.
    async def demote_mid_altinn(_db: AsyncSession, _user: User) -> list[AuthorizedParty]:
        async with sessions() as side_db:
            await side_db.execute(
                sa.update(CompanyMembership)
                .where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == ola_uid,
                )
                .values(role=OrganizationRole.VIEWER)
            )
            await side_db.commit()
        return [party]

    monkeypatch.setattr(companies_endpoints, "authorized_parties_for", demote_mid_altinn)
    demoted_resp = write(ola_client, "POST", f"/api/v1/companies/{cid}/bekreft")
    assert demoted_resp.status_code == 403, demoted_resp.text
    assert demoted_resp.json()["code"] == "permission_denied"
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is False

    # 2. Restore admin, then remove Ola mid-Altinn call -> 404 company_not_found, EN localized.
    async def restore_admin(db: AsyncSession) -> None:
        await db.execute(
            sa.update(CompanyMembership)
            .where(
                CompanyMembership.company_id == cid,
                CompanyMembership.user_id == ola_uid,
            )
            .values(role=OrganizationRole.ADMIN)
        )

    _in_app(client, restore_admin)

    async def remove_mid_altinn(_db: AsyncSession, _user: User) -> list[AuthorizedParty]:
        async with sessions() as side_db:
            await side_db.execute(
                delete(CompanyMembership).where(
                    CompanyMembership.company_id == cid,
                    CompanyMembership.user_id == ola_uid,
                )
            )
            await side_db.commit()
        return [party]

    monkeypatch.setattr(companies_endpoints, "authorized_parties_for", remove_mid_altinn)
    removed_resp = write(
        ola_client,
        "POST",
        f"/api/v1/companies/{cid}/bekreft",
        headers={"Accept-Language": "en"},
    )
    assert removed_resp.status_code == 404, removed_resp.text
    assert removed_resp.json()["code"] == "company_not_found"
    assert removed_resp.json()["detail"] == "Company not found."
    assert client.get(f"/api/v1/companies/{cid}").json()["verified"] is False


def test_provider_signup_control_chars_and_expiry_plus_brreg_and_greeting_hardening(
    client: TestClient,
) -> None:
    """Sanitize control chars on provider signup; handle malformed Brreg & tab/newline greetings."""

    async def signup_checks(db: AsyncSession) -> None:
        # Blank or control-only full name is refused.
        with pytest.raises(ValueError):
            await provider_signup.hold(
                db,
                IdentityProvider.BANKID,
                OidcProfile(
                    subject="ctrl-only-sub",
                    email=None,
                    email_verified=False,
                    full_name="\x00\x1b \r\n",
                ),
                redirect_to="/",
            )

        # Control chars inside name are stripped cleanly.
        tok = await provider_signup.hold(
            db,
            IdentityProvider.BANKID,
            OidcProfile(
                subject="ctrl-clean-sub",
                email=None,
                email_verified=False,
                full_name="Kari\x00\x07\nNordmann",
            ),
            redirect_to="/",
        )
        described = await provider_signup.describe(db, token=tok)
        assert described.full_name == "Kari Nordmann"

        # Expired hold cannot be redeemed.
        past = utc_now()
        await db.execute(
            sa.update(PendingProviderSignup).values(
                created_at=past - timedelta(minutes=31),
                expires_at=past - timedelta(seconds=1),
            )
        )
        with pytest.raises(InvalidProviderSignupError):
            await provider_signup.complete_signup(db, token=tok, email="expired-hold@example.no")

    _in_app(client, signup_checks)

    # Brreg defensive parsing: non-list adresse/roller, list-shaped enhet.navn, Decimal capital.
    unit = brreg._unit_from(
        {
            "organisasjonsnummer": ORGNR,
            "navn": "MALFORMED AS",
            "forretningsadresse": {"adresse": 12345, "postnummer": "0150", "poststed": "OSLO"},
            "kapital": {"belop": Decimal("30000.5"), "antallAksjer": 100, "valuta": "NOK"},
        }
    )
    assert unit.address_line is None
    assert unit.postal_code == "0150"
    assert unit.capital is not None and unit.capital.amount == "30000.50"
    assert brreg._capital({"belop": Decimal("NaN"), "valuta": "NOK"}) is None
    assert brreg._capital({"belop": Decimal("Infinity"), "valuta": "NOK"}) is None

    roles = brreg._roles_from(
        {
            "rollegrupper": [
                {"type": {"kode": "BAD", "beskrivelse": "Bad"}, "roller": 999},
                {
                    "type": {"kode": "REVI", "beskrivelse": "Revisor"},
                    "roller": [
                        {
                            "type": {"kode": "REVI", "beskrivelse": "Revisor"},
                            "enhet": {
                                "organisasjonsnummer": "976389387",
                                "navn": ["ERNST & YOUNG", "AS"],
                            },
                            "avregistrert": False,
                        }
                    ],
                },
            ]
        }
    )
    assert len(roles) == 1
    assert roles[0].name == "ERNST & YOUNG AS"

    # Invitation greeting splits cleanly on tabs and newlines.
    assert _first_name("Kari\tNordmann") == "Kari"
    assert _first_name("Kari\nNordmann") == "Kari"
