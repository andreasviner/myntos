"""Pass-8 deep-audit regression tests for ``be-identity-accounts``."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import account_profile as account_profile_mod
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.totp import totp_code as generate_totp
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.data_sharing import service as data_sharing_service
from myntos.domain.data_sharing.models import DataSharingLevel
from myntos.domain.identity import biometric_service, email_tokens
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import AccountDisabledError
from myntos.domain.identity.models import (
    BiometricDevice,
    BiometricPlatform,
    EmailTokenPurpose,
    IdempotencyRecord,
    IdentityProvider,
    OrganizationRole,
    User,
    UserEmailToken,
    UserIdentity,
    UserSession,
    UserTotp,
)
from myntos.integrations import brreg
from tests.conftest import PASSWORD, TEST_ORIGIN, join_company, register, write
from tests.test_biometric_auth import _generate_p256_pair
from tests.test_cashflow_api import create_company

KARI = "kari-p8@example.no"
OLA = "ola-p8@example.no"
PER = "per-p8@example.no"
ANSATT_ORIGIN = "https://ansatt.myntos.no"
TIMELISTER_ORIGIN = "https://timelister.myntos.no"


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


def _enable_totp_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    get_settings.cache_clear()


def _enable_separated_portals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRONTEND_BASE_URL", TEST_ORIGIN)
    monkeypatch.setenv("ANSATT_BASE_URL", ANSATT_ORIGIN)
    monkeypatch.setenv("TIMELISTER_BASE_URL", TIMELISTER_ORIGIN)
    get_settings.cache_clear()


def _register_bearer(client: TestClient, email: str, *, full_name: str) -> dict[str, Any]:
    resp = write(
        client,
        "POST",
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "password": PASSWORD,
            "issue_bearer_token": True,
        },
    )
    assert resp.status_code == 201, resp.text
    return cast(dict[str, Any], resp.json())


def test_revoked_session_toctou_rejected_across_account_security_endpoints(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session revoked mid-flight before User FOR UPDATE is rejected across account routes."""
    _enable_totp_key(monkeypatch)
    sess_a = _register_bearer(client, KARI, full_name="Kari Nordmann")
    uid = int(sess_a["user"]["id"])
    token_a = str(sess_a["session_token"])
    hdr_a = {"Authorization": f"Bearer {token_a}"}

    # Open a second independent session (victim's live session B).
    login_b = client.post(
        "/api/v1/auth/login",
        json={"email": KARI, "password": PASSWORD, "issue_bearer_token": True},
    )
    assert login_b.status_code == 200, login_b.text
    token_b = str(login_b.json()["session_token"])
    hdr_b = {"Authorization": f"Bearer {token_b}"}

    listed = client.get("/api/v1/account/sessions", headers=hdr_a).json()
    session_a_id = next(s["id"] for s in listed if s["current"])
    session_b_id = next(s["id"] for s in listed if not s["current"])

    async def mark_kari_verified(db: AsyncSession) -> None:
        await db.execute(update(User).where(User.id == uid).values(email_verified_at=utc_now()))

    _in_app(client, mark_kari_verified)

    # Seed a pending TOTP setup, a linked Google identity, a biometric device, and
    # a pending reset link so we can confirm none are mutated by a revoked session.
    _, spki_b64, _ = _generate_p256_pair()
    setup_res = client.post(
        "/api/v1/account/totp/setup",
        json={"password": PASSWORD},
        headers=hdr_a,
    )
    assert setup_res.status_code == 200, setup_res.text
    totp_secret = str(setup_res.json()["secret"])

    async def seed_factors(db: AsyncSession) -> int:
        user = await db.get(User, uid)
        assert user is not None
        db.add(
            UserIdentity(
                user_id=uid,
                provider=IdentityProvider.GOOGLE,
                subject="google-sub-p8-toctou",
                email_at_provider=KARI,
            )
        )
        enrolled = await biometric_service.enroll_device(
            db,
            user,
            device_name="iPhone 16",
            platform=BiometricPlatform.IOS,
            public_key_spki=spki_b64,
        )
        await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        return enrolled.device.id

    device_id = _in_app(client, seed_factors)

    # Simulate session A being revoked concurrently right after get_caller()
    # resolved it, right before lock_live_user_and_session acquires User FOR UPDATE.
    sessions = _sessions(client)
    orig_lock = account_profile_mod.lock_live_user_and_session

    async def revoke_a_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        if session_id == session_a_id:
            async with sessions() as side:
                await side.execute(
                    update(UserSession)
                    .where(UserSession.id == session_a_id)
                    .values(revoked_at=utc_now())
                )
                await side.commit()
        return await orig_lock(db, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(account_profile_mod, "lock_live_user_and_session", revoke_a_before_lock)
    from myntos.api.v1 import account as account_mod

    monkeypatch.setattr(account_mod, "_lock_live_user_and_session", revoke_a_before_lock)

    async def revive_session_a(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == session_a_id).values(revoked_at=None)
        )

    totp_code = generate_totp(totp_secret)
    cases: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", "/api/v1/account/sessions/revoke-others", None),
        ("DELETE", f"/api/v1/account/sessions/{session_b_id}", None),
        ("POST", "/api/v1/account/totp/confirm", {"code": totp_code}),
        ("DELETE", "/api/v1/account/identities/google", None),
        ("DELETE", f"/api/v1/account/devices/{device_id}", None),
        ("POST", "/api/v1/account/devices/revoke-all", None),
        ("PUT", "/api/v1/account/profile", {"full_name": "Kapret Navn"}),
    ]
    for method, path, body in cases:
        _in_app(client, revive_session_a)
        resp = client.request(method, path, json=body, headers=hdr_a)
        assert resp.status_code == 401, f"{method} {path}: expected 401, got {resp.status_code}"

    # Verify victim session B, pending TOTP, Google link, biometric device, reset link,
    # and user display name all remained completely intact.
    assert client.get("/api/v1/auth/me", headers=hdr_b).status_code == 200

    async def verify_intact(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None and user.full_name == "Kari Nordmann"
        totp = await db.scalar(select(UserTotp).where(UserTotp.user_id == uid))
        assert totp is not None and totp.confirmed_at is None
        google = await db.scalar(
            select(UserIdentity).where(
                UserIdentity.user_id == uid, UserIdentity.provider == IdentityProvider.GOOGLE
            )
        )
        assert google is not None
        dev = await db.get(BiometricDevice, device_id)
        assert dev is not None and dev.revoked_at is None
        reset_row = await db.scalar(
            select(UserEmailToken).where(
                UserEmailToken.user_id == uid,
                UserEmailToken.purpose == EmailTokenPurpose.RESET_PASSWORD,
                UserEmailToken.consumed_at.is_(None),
            )
        )
        assert reset_row is not None

    _in_app(client, verify_intact)

    # Also verify BankID-only PUT /account/email and POST /account/switch-to-email
    # reject a concurrently revoked session without mutating email or minting a link.
    sess_bankid = _register_bearer(client, "bankid-p8-toctou@example.no", full_name="BankID Bruker")
    bid_uid = int(sess_bankid["user"]["id"])
    bid_hdr = {"Authorization": f"Bearer {sess_bankid['session_token']}"}
    bid_sess_id = next(
        s["id"]
        for s in client.get("/api/v1/account/sessions", headers=bid_hdr).json()
        if s["current"]
    )

    async def make_bankid_user(db: AsyncSession) -> None:
        await db.execute(
            update(User)
            .where(User.id == bid_uid)
            .values(password_hash=None, email_verified_at=None)
        )
        db.add(
            UserIdentity(
                user_id=bid_uid,
                provider=IdentityProvider.BANKID,
                subject="bankid-sub-p8-toctou",
                email_at_provider=None,
            )
        )

    _in_app(client, make_bankid_user)

    async def revoke_bid_before_lock(db: AsyncSession, *, user_id: int, session_id: int) -> Any:
        if session_id == bid_sess_id:
            async with sessions() as side:
                await side.execute(
                    update(UserSession)
                    .where(UserSession.id == bid_sess_id)
                    .values(revoked_at=utc_now())
                )
                await side.commit()
        return await orig_lock(db, user_id=user_id, session_id=session_id)

    monkeypatch.setattr(account_profile_mod, "lock_live_user_and_session", revoke_bid_before_lock)
    monkeypatch.setattr(account_mod, "_lock_live_user_and_session", revoke_bid_before_lock)

    async def revive_bid_session(db: AsyncSession) -> None:
        await db.execute(
            update(UserSession).where(UserSession.id == bid_sess_id).values(revoked_at=None)
        )

    _in_app(client, revive_bid_session)
    assert (
        client.put(
            "/api/v1/account/email",
            json={"email": "kapret-bankid@example.no"},
            headers=bid_hdr,
        ).status_code
        == 401
    )
    _in_app(client, revive_bid_session)
    assert client.post("/api/v1/account/switch-to-email", headers=bid_hdr).status_code == 401

    async def verify_bankid_intact(db: AsyncSession) -> None:
        bu = await db.get(User, bid_uid)
        assert bu is not None and bu.email == "bankid-p8-toctou@example.no"
        sw = await db.scalar(
            select(UserEmailToken.id).where(
                UserEmailToken.user_id == bid_uid,
                UserEmailToken.purpose == EmailTokenPurpose.SWITCH_TO_PASSWORD,
            )
        )
        assert sw is None

    _in_app(client, verify_bankid_intact)

    # Restore real lock helper and confirm TOTP confirmation + recovery-code rotation
    # both purge cached IdempotencyRecord rows for the user.
    monkeypatch.setattr(account_profile_mod, "lock_live_user_and_session", orig_lock)
    monkeypatch.setattr(account_mod, "_lock_live_user_and_session", orig_lock)

    async def seed_idempotency(db: AsyncSession, key: str) -> None:
        now = utc_now()
        db.add(
            IdempotencyRecord(
                actor_key=f"user:{uid}",
                company_scope=0,
                method="POST",
                path="/api/v1/organizations",
                idempotency_key=key,
                request_hash="a" * 64,
                state="completed",
                status_code=201,
                content_type="application/json",
                response_body=b"{}",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )

    _in_app(client, lambda db: seed_idempotency(db, "idem-before-totp-confirm"))
    confirmed = client.post(
        "/api/v1/account/totp/confirm",
        json={"code": generate_totp(totp_secret)},
        headers=hdr_b,
    )
    assert confirmed.status_code == 200, confirmed.text
    codes = confirmed.json()["recovery_codes"]
    assert len(codes) == 8

    async def count_idem(db: AsyncSession) -> int:
        rows = list(
            await db.scalars(
                select(IdempotencyRecord.id).where(IdempotencyRecord.actor_key == f"user:{uid}")
            )
        )
        return len(rows)

    assert _in_app(client, count_idem) == 0

    _in_app(client, lambda db: seed_idempotency(db, "idem-before-recovery-rotate"))
    rotated = client.post(
        "/api/v1/account/totp/recovery-codes",
        json={"password": PASSWORD, "code": codes[0]},
        headers=hdr_b,
    )
    assert rotated.status_code == 200, rotated.text
    assert _in_app(client, count_idem) == 0

    # Verify service.update_full_name locks User FOR UPDATE and refuses overwriting a
    # concurrently tombstoned (soft-deleted) account.
    async def check_tombstone_guard(db: AsyncSession) -> None:
        stale_user = await db.get(User, uid)
        assert stale_user is not None
        assert stale_user.deleted_at is None
        # Soft-delete in a separate session so ``stale_user`` still looks live in memory.
        async with sessions() as side:
            await side.execute(
                update(User).where(User.id == uid).values(is_active=False, deleted_at=utc_now())
            )
            await side.commit()
        with pytest.raises(AccountDisabledError):
            await identity_service.update_full_name(db, stale_user, full_name="Overskrevet Navn")
        async with sessions() as check_db:
            reloaded = await check_db.get(User, uid)
            assert reloaded is not None and reloaded.full_name == "Kari Nordmann"

    _in_app(client, check_tombstone_guard)


def test_unconfirmed_totp_discarded_on_credential_changes_and_revoke_others(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pending unconfirmed TOTP is cleared on password/email/revoke-others; confirmed TOTP stays."""
    _enable_totp_key(monkeypatch)
    sess = _register_bearer(client, OLA, full_name="Ola Nordmann")
    uid = int(sess["user"]["id"])
    hdr = {"Authorization": f"Bearer {sess['session_token']}"}

    async def mark_verified(db: AsyncSession) -> None:
        await db.execute(update(User).where(User.id == uid).values(email_verified_at=utc_now()))

    _in_app(client, mark_verified)

    def stage_pending_totp(current_password: str) -> str:
        res = client.post(
            "/api/v1/account/totp/setup",
            json={"password": current_password},
            headers=hdr,
        )
        assert res.status_code == 200, res.text
        return str(res.json()["secret"])

    async def get_totp_state(db: AsyncSession) -> tuple[bool, bool]:
        row = await db.scalar(select(UserTotp).where(UserTotp.user_id == uid))
        if row is None:
            return False, False
        return True, row.confirmed_at is not None

    # 1. POST /account/sessions/revoke-others clears unconfirmed TOTP.
    stage_pending_totp(PASSWORD)
    assert _in_app(client, get_totp_state) == (True, False)
    assert client.post("/api/v1/account/sessions/revoke-others", headers=hdr).status_code == 204
    assert _in_app(client, get_totp_state) == (False, False)

    # 2. service.change_password clears unconfirmed TOTP.
    stage_pending_totp(PASSWORD)
    new_pw_1 = "PassordEndret!2026"

    async def run_change_pw(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        await identity_service.change_password(db, user, current=PASSWORD, new=new_pw_1)

    _in_app(client, run_change_pw)
    assert _in_app(client, get_totp_state) == (False, False)

    # 3. email_tokens.reset_password (on verified account) clears unconfirmed TOTP.
    stage_pending_totp(new_pw_1)
    new_pw_2 = "PassordReset!2026"

    async def run_reset_pw(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        link = await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        await email_tokens.reset_password(db, token=link.token, new_password=new_pw_2)

    _in_app(client, run_reset_pw)
    assert _in_app(client, get_totp_state) == (False, False)

    # 4. email_tokens.confirm_email_change clears unconfirmed TOTP.
    stage_pending_totp(new_pw_2)

    async def run_email_change(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        link = await email_tokens.request_email_change(db, user, new_email="ola-ny-p8@example.no")
        assert link is not None
        await email_tokens.confirm_email_change(db, token=link.token)

    _in_app(client, run_email_change)
    assert _in_app(client, get_totp_state) == (False, False)

    # 5. Now confirm TOTP and prove confirmed TOTP is strictly preserved across all four paths!
    secret = stage_pending_totp(new_pw_2)
    confirm_res = client.post(
        "/api/v1/account/totp/confirm",
        json={"code": generate_totp(secret)},
        headers=hdr,
    )
    assert confirm_res.status_code == 200, confirm_res.text
    assert _in_app(client, get_totp_state) == (True, True)

    assert client.post("/api/v1/account/sessions/revoke-others", headers=hdr).status_code == 204
    assert _in_app(client, get_totp_state) == (True, True)

    new_pw_3 = "PassordEndretIgjen!2026"

    async def exercise_confirmed_preserved(db: AsyncSession) -> None:
        user = await db.get(User, uid)
        assert user is not None
        await identity_service.change_password(db, user, current=new_pw_2, new=new_pw_3)
        reset_link = await email_tokens.issue_link(db, user, EmailTokenPurpose.RESET_PASSWORD)
        await email_tokens.reset_password(db, token=reset_link.token, new_password=PASSWORD)
        change_link = await email_tokens.request_email_change(
            db, user, new_email="ola-final-p8@example.no"
        )
        assert change_link is not None
        await email_tokens.confirm_email_change(db, token=change_link.token)

    _in_app(client, exercise_confirmed_preserved)
    assert _in_app(client, get_totp_state) == (True, True)


def test_portal_origins_redact_company_books_and_narrow_members_without_government_pii(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SEC-31: portal origins get redacted /companies and manager-only /members without gov PII."""
    _enable_separated_portals(monkeypatch)
    owner_sess = register(client, KARI, full_name="Kari Eier")
    kari_uid = int(owner_sess["user"]["id"])
    org_id = int(owner_sess["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr="984851006", name="Portal Sikkerhet AS")
    cid = int(company["id"])

    assert (
        write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/bankkontoer",
            json={"account": "15062033158", "label": "Driftskonto"},
        ).status_code
        == 201
    )
    assert (
        write(
            client,
            "PATCH",
            f"/api/v1/companies/{cid}",
            json={
                "vat_registered": True,
                "in_foretaksregisteret": True,
                "invoice_bcc_email": "bcc@example.no",
            },
        ).status_code
        == 200
    )

    async def seed_sharing_and_gov_id(db: AsyncSession) -> None:
        from myntos.domain.ledger.models import Company

        co = await db.get(Company, cid)
        assert co is not None
        await data_sharing_service.choose(db, co, DataSharingLevel.USAGE, user_id=kari_uid)
        await identity_service.link_government_identity(
            db,
            user_id=kari_uid,
            full_name="Kari Folkeregisteret Nordmann",
            acr="idporten-loa-high",
        )

    _in_app(client, seed_sharing_and_gov_id)

    # Primary accounting origin gets full company & government identity metadata.
    primary_cos = client.get("/api/v1/companies", headers={"Origin": TEST_ORIGIN}).json()
    assert len(primary_cos) == 1
    assert len(primary_cos[0]["bank_accounts"]) == 1
    assert primary_cos[0]["vat_registered"] is True
    assert primary_cos[0]["in_foretaksregisteret"] is True
    assert primary_cos[0]["invoice_bcc_email"] == "bcc@example.no"
    assert primary_cos[0]["first_financial_year"] is not None
    assert primary_cos[0]["data_sharing"] == "usage"

    primary_members = client.get(
        f"/api/v1/companies/{cid}/members", headers={"Origin": TEST_ORIGIN}
    ).json()
    assert primary_members[0]["government_linked"] is True
    assert primary_members[0]["government_name"] == "Kari Folkeregisteret Nordmann"
    assert primary_members[0]["government_verified_at"] is not None

    # Both separated portal origins receive redacted /companies even for OWNER.
    for portal_origin in (ANSATT_ORIGIN, TIMELISTER_ORIGIN):
        portal_res = client.get("/api/v1/companies", headers={"Origin": portal_origin})
        assert portal_res.status_code == 200, portal_res.text
        item = portal_res.json()[0]
        assert item["id"] == cid
        assert item["name"] == "Portal Sikkerhet AS"
        assert item["role"] == "owner"
        assert item["bank_accounts"] == []
        assert item["vat_registered"] is False
        assert item["in_foretaksregisteret"] is False
        assert item["invoice_bcc_email"] is None
        assert item["first_financial_year"] is None
        assert item["unbooked_incoming_count"] == 0
        assert item["setup_pending_steps"] == []
        assert item["data_sharing"] == "none"

    # Owner calling GET /members from timelister portal succeeds without government PII.
    tl_members = client.get(
        f"/api/v1/companies/{cid}/members", headers={"Origin": TIMELISTER_ORIGIN}
    )
    assert tl_members.status_code == 200, tl_members.text
    owner_row = tl_members.json()[0]
    assert owner_row["full_name"] == "Kari Eier"
    assert owner_row["email"] == KARI
    assert owner_row["government_linked"] is False
    assert owner_row["government_name"] is None
    assert owner_row["government_verified_at"] is None

    # A regnskapsforer (has ledger:close) CAN read redacted /members on timelister,
    # whereas a viewer (member:read only) is denied 403 on timelister portal.
    join_company(client, cid, email=OLA, role=OrganizationRole.REGNSKAPSFORER.value)
    regn_res = client.get(f"/api/v1/companies/{cid}/members", headers={"Origin": TIMELISTER_ORIGIN})
    assert regn_res.status_code == 200, regn_res.text
    assert all(row["government_linked"] is False for row in regn_res.json())

    write(client, "POST", "/api/v1/auth/logout")
    write(client, "POST", "/api/v1/auth/login", json={"email": KARI, "password": PASSWORD})
    join_company(client, cid, email=PER, role=OrganizationRole.VIEWER.value)
    viewer_primary = client.get(f"/api/v1/companies/{cid}/members", headers={"Origin": TEST_ORIGIN})
    assert viewer_primary.status_code == 200
    viewer_portal = client.get(
        f"/api/v1/companies/{cid}/members", headers={"Origin": TIMELISTER_ORIGIN}
    )
    assert viewer_portal.status_code == 403, viewer_portal.text
    assert viewer_portal.json()["code"] == "permission_denied"


@pytest.mark.asyncio
async def test_enhetsregisteret_and_brreg_search_sanitize_control_chars_and_newlines(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """brreg.search_by_name and GET /enhetsregisteret sanitize control chars and line breaks."""
    seen_urls: list[str] = []

    async def fake_fetch(_http: httpx.AsyncClient, url: str) -> dict[str, Any] | None:
        seen_urls.append(url)
        if "/enheter/984851006" in url:
            return {
                "organisasjonsnummer": "984851006",
                "navn": "EQUINOR ASA",
                "organisasjonsform": {"kode": "ASA", "beskrivelse": "Allmennaksjeselskap"},
            }
        return {
            "_embedded": {
                "enheter": [
                    {
                        "organisasjonsnummer": "984851006",
                        "navn": "EQUINOR ASA",
                        "organisasjonsform": {"kode": "ASA", "beskrivelse": "Allmennaksjeselskap"},
                    }
                ]
            }
        }

    monkeypatch.setattr(brreg, "_fetch", fake_fetch)

    # Pure control chars / surrogates return [] without making any outbound HTTP call.
    assert await brreg.search_by_name("\x00\x01\r\n\x85\u2028\ud800") == []
    assert seen_urls == []

    # Multi-line / control-char-bearing pasted name is sanitized cleanly before querying Brreg.
    hits = await brreg.search_by_name("Equinor\r\n\x00ASA")
    assert len(hits) == 1
    assert hits[0].name == "EQUINOR ASA"
    assert len(seen_urls) == 1
    assert "navn=Equinor+ASA" in seen_urls[0] or "navn=Equinor%20ASA" in seen_urls[0]

    # Route-level check with pasted multiline orgnr and multiline name.
    register(client, "brreg-p8@example.no", full_name="Brreg Test")
    seen_urls.clear()
    empty_res = client.get("/api/v1/enhetsregisteret", params={"q": "\x00\x01\x02"})
    assert empty_res.status_code == 200
    assert empty_res.json() == []
    assert seen_urls == []

    orgnr_res = client.get("/api/v1/enhetsregisteret", params={"q": "984\n851\t006"})
    assert orgnr_res.status_code == 200, orgnr_res.text
    assert [u["orgnr"] for u in orgnr_res.json()] == ["984851006"]


def test_company_create_and_update_reject_whitespace_only_names(client: TestClient) -> None:
    """Company create and update reject ASCII and Unicode whitespace-only names."""
    session = register(client, "ws-name-p8@example.no", full_name="Kari Hvitrom")
    org_id = int(session["memberships"][0]["organization_id"])
    company = create_company(client, org_id, orgnr="984851006", name="Gyldig Navn AS")
    cid = int(company["id"])

    for blank in ("   ", "\u00a0\u2003"):
        create_res = write(
            client,
            "POST",
            "/api/v1/companies",
            json={
                "organization_id": org_id,
                "name": blank,
                "address_line": "Storgata 1",
                "is_private": True,
            },
        )
        assert create_res.status_code == 422, f"create blank={blank!r}: {create_res.text}"
        patch_res = write(client, "PATCH", f"/api/v1/companies/{cid}", json={"name": blank})
        assert patch_res.status_code == 422, f"patch blank={blank!r}: {patch_res.text}"

    still = client.get(f"/api/v1/companies/{cid}").json()
    assert still["name"] == "Gyldig Navn AS"
