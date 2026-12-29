"""Pass 2 deep-audit regression tests for ``be-auth-sessions``.

Covers:
1. ``POST /companies/slettede/{company_id}/gjenapne`` idempotency replay enforces
   mandatory 2FA and owner membership before replaying cached 200 responses.
2. Soft-deleted users (``deleted_at IS NOT NULL``) are rejected by ``deps.get_caller``
   for agent keys and integration keys, and ``preferred_language="en"`` applies
   to early gate refusals without an explicit ``Accept-Language`` header.
3. Passkey COSE RSA public exponent / parameter size bounds and non-boolean
   ``crossOrigin`` rejection.
4. Production ``allowed_webauthn_origins()``, ``resolve_rp_id()``, and
   ``_trusted_redirect_origins()`` never re-include insecure HTTP/loopback
   ``FRONTEND_BASE_URL``.
5. Passkey ``finish_login`` permanently consumes single-use challenges on
   post-spend failures (e.g. disabled account) so challenges cannot be re-probed.
6. Mobile OAuth PKCE ``/mobile/exchange`` rejects and burns exchange codes if
   the federated provider identity was unlinked mid-flight (TOCTOU).
7. Apple ``form_post`` LINK fallback rejects cross-client-class replay.
8. ``OidcClient._get_metadata()`` and ``_get_jwks()`` validate shape inside the
   stale-fallback path so malformed HTTP 200 JSON never poisons the 1-hour cache.
9. ``rate_limit.normalize_rate_limit_ip`` handles bare zone-only input cleanly.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import struct
from datetime import timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import sqlalchemy as sa
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.v1 import auth as auth_endpoints
from myntos.api.v1.auth import helpers as auth_helpers
from myntos.api.v1.auth import oidc_callback
from myntos.auth import passkeys, rate_limit
from myntos.auth.oidc import OidcClient, OidcError, OidcProfile
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.client import ProviderConfig
from myntos.auth.tokens import hash_token
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.models import (
    IdempotencyRecord,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    UserSession,
)
from tests.conftest import PASSWORD, TEST_ORIGIN, RecordingMailer, agent_header, register, write
from tests.test_mobile_oauth import StubMobileProvider, _pkce_pair, _start_mobile
from tests.test_passkeys_oauth_mcp import (
    _make_es256_attestation,
    _verify_email,
    setup_company,
)

# --- 1. Closed-company reopen idempotency 2FA & ownership enforcement ----------


@pytest.mark.asyncio
async def test_slettede_reopen_idempotency_enforces_2fa_and_ownership(
    client: TestClient, database_url: str, outbox: RecordingMailer
) -> None:
    """Non-MFA sessions and non-owners cannot replay a cached ``gjenapne`` 200 response."""
    reg = register(client, email="reopen-2fa@example.no", full_name="Reopen Owner")
    owner_id = int(reg["user"]["id"])
    _verify_email(client, email="reopen-2fa@example.no")
    cid = setup_company(client, orgnr="999000010", name="Reopen 2FA AS")

    # Register a passkey so owner satisfies 2FA on passkey sessions (no TOTP, so
    # password login creates a non-MFA session with mfa_verified_at=None).
    opts = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    ).json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    cred_b64 = passkeys.b64url_encode(cred_id)
    att = _make_es256_attestation(private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id)
    cd = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    assert (
        write(
            client,
            "POST",
            "/api/v1/account/passkeys/register/finish",
            json={
                "credential_id": cred_b64,
                "client_data_json": passkeys.b64url_encode(cd),
                "attestation_object": passkeys.b64url_encode(att),
                "device_name": "Owner Key",
            },
        ).status_code
        == 201
    )

    # Turn on mandatory 2FA for the company.
    pol = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/sikkerhet/2fa-policy",
        json={"require_2fa_all": True, "require_2fa_accountants": True},
    )
    assert pol.status_code == 200, pol.text

    # Seed a cached 200 reopen response (simulating a prior MFA-verified reopen).
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        path = f"/api/v1/companies/slettede/{cid}/gjenapne"
        req_hash = hashlib.sha256(f"POST\n{path}\n\n".encode()).hexdigest()
        async with sessions() as db:
            db.add(
                IdempotencyRecord(
                    actor_key=f"user:{owner_id}",
                    company_scope=cid,
                    method="POST",
                    path=path,
                    idempotency_key="reopen-idem-key-1",
                    request_hash=req_hash,
                    state="completed",
                    status_code=200,
                    content_type="application/json",
                    response_body=b'{"id":' + str(cid).encode() + b',"name":"Reopen 2FA AS"}',
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
            )
            await db.commit()
    finally:
        await engine.dispose()

    # 1. MFA-verified owner retrying the exact same Idempotency-Key gets the 200 replay.
    mfa_retry = write(
        client,
        "POST",
        f"/api/v1/companies/slettede/{cid}/gjenapne",
        headers={"Idempotency-Key": "reopen-idem-key-1"},
    )
    assert mfa_retry.status_code == 200, mfa_retry.text
    assert mfa_retry.headers.get("Idempotency-Replayed") == "true"

    # 2. Password + email-OTP session (no TOTP/passkey/BankID MFA on session) MUST
    # be blocked with 403 two_factor_required instead of replaying the cached 200.
    pw_client = TestClient(client.app, base_url=TEST_ORIGIN)
    pw_login = pw_client.post(
        "/api/v1/auth/login",
        json={"email": "reopen-2fa@example.no", "password": PASSWORD},
        headers={"Origin": TEST_ORIGIN},
    )
    assert pw_login.status_code == 200, pw_login.text
    login_body = pw_login.json()
    if login_body.get("totp_required"):
        code_match = re.search(r"\b(\d{3}\s*\d{3})\b", outbox.sent[-1].text)
        assert code_match is not None, outbox.sent[-1].text
        step2 = pw_client.post(
            "/api/v1/auth/login/totp",
            json={
                "challenge_token": login_body["challenge_token"],
                "code": code_match.group(1).replace(" ", ""),
            },
            headers={"Origin": TEST_ORIGIN},
        )
        assert step2.status_code == 200, step2.text
    assert pw_client.get("/api/v1/auth/me").status_code == 200

    blocked = pw_client.post(
        f"/api/v1/companies/slettede/{cid}/gjenapne",
        headers={"Origin": TEST_ORIGIN, "Idempotency-Key": "reopen-idem-key-1"},
    )
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["code"] == "two_factor_required"

    # 3. Stranger gets 404 before idempotency replay.
    stranger = TestClient(client.app, base_url=TEST_ORIGIN)
    register(stranger, email="reopen-stranger@example.no", full_name="Stranger")
    denied = stranger.post(
        f"/api/v1/companies/slettede/{cid}/gjenapne",
        headers={"Origin": TEST_ORIGIN, "Idempotency-Key": "reopen-idem-key-1"},
    )
    assert denied.status_code == 404, denied.text


# --- 2. Soft-deleted user rejected on agent keys + early English locale --------


def test_soft_deleted_user_rejected_on_agent_key_and_early_english_locale(
    client: TestClient, database_url: str
) -> None:
    """Agent keys honor ``preferred_language='en'`` on gate refusals and reject ``deleted_at``."""
    register(client, email="en-agent@example.no", full_name="English Agent")
    assert (
        write(
            client,
            "PATCH",
            "/api/v1/account/preferences",
            json={"preferred_language": "en"},
        ).status_code
        == 200
    )
    cid = setup_company(client, orgnr="999000010", name="English Key AS")
    hdr = agent_header(client, cid, scopes=("read",))

    # Gate refusal (not_for_agent_keys) runs inside get_caller BEFORE get_current_user,
    # yet must still localize to English using user.preferred_language without Accept-Language.
    refused = client.get("/api/v1/auth/me", headers=hdr)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "not_for_agent_keys"
    assert "api key" in refused.json()["detail"].lower()

    # Soft-deleting the user (even with is_active=True) must invalidate their agent key.
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE app_user SET deleted_at = :now WHERE email = :e"),
                {"now": utc_now(), "e": "en-agent@example.no"},
            )
    finally:
        engine.dispose()

    after_delete = client.get(f"/api/v1/companies/{cid}", headers=hdr)
    assert after_delete.status_code == 401, after_delete.text


# --- 3. Passkey COSE RSA exponent cap & strict crossOrigin check ---------------


def test_passkey_cose_rsa_exponent_cap_and_strict_cross_origin() -> None:
    """Huge RSA exponents (> 256 bits), oversized parameter blobs, and non-bool crossOrigin fail."""
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = rsa_priv.public_key().public_numbers()
    n_bytes = pub_nums.n.to_bytes((pub_nums.n.bit_length() + 7) // 8, "big")

    # Standard e=65537 succeeds.
    pem, alg = passkeys.cose_key_to_public_key_pem(
        {1: 3, 3: passkeys.COSE_ALG_RS256, -1: n_bytes, -2: (65537).to_bytes(3, "big")}
    )
    assert alg == passkeys.COSE_ALG_RS256
    assert "BEGIN PUBLIC KEY" in pem

    # 300-bit odd exponent is rejected.
    huge_e = ((1 << 300) | 1).to_bytes(38, "big")
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.cose_key_to_public_key_pem(
            {1: 3, 3: passkeys.COSE_ALG_RS256, -1: n_bytes, -2: huge_e}
        )

    # 2048-byte zero-padded modulus is rejected.
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.cose_key_to_public_key_pem(
            {
                1: 3,
                3: passkeys.COSE_ALG_RS256,
                -1: (b"\x00" * 1800) + n_bytes,
                -2: (65537).to_bytes(3, "big"),
            }
        )

    # Non-boolean crossOrigin values (e.g. "true" or 1) must be rejected.
    bad_cross_values: tuple[object, ...] = ("true", 1, "false", [])
    for bad_cross in bad_cross_values:
        cd_b64 = passkeys.b64url_encode(
            json.dumps(
                {
                    "type": "webauthn.get",
                    "challenge": "abc",
                    "origin": "https://myntos.no",
                    "crossOrigin": bad_cross,
                }
            ).encode("utf-8")
        )
        with pytest.raises(passkeys.PasskeyVerificationError):
            passkeys._parse_client_data(
                cd_b64,
                expected_type="webauthn.get",
                allowed_origins=frozenset({"https://myntos.no"}),
            )


# --- 4. Production WebAuthn & redirect origins strip insecure FRONTEND_BASE_URL -


def test_production_webauthn_and_redirect_origins_strip_insecure_frontend_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In production, an insecure HTTP/loopback FRONTEND_BASE_URL is never trusted."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://prod:secret@db.example/myntos")
    monkeypatch.setenv("FRONTEND_BASE_URL", "http://localhost:4321")
    monkeypatch.setenv("CORS_ORIGINS", '["https://myntos.no"]')
    monkeypatch.setenv("ANSATT_BASE_URL", "https://ansatt.myntos.no")
    get_settings.cache_clear()
    try:
        webauthn_origins = passkeys.allowed_webauthn_origins()
        assert "https://myntos.no" in webauthn_origins
        assert "https://ansatt.myntos.no" in webauthn_origins
        assert "http://localhost:4321" not in webauthn_origins

        assert passkeys.resolve_rp_id() == "myntos.no"
        assert passkeys.resolve_rp_id("http://localhost:4321") == "myntos.no"

        redirect_origins = auth_helpers._trusted_redirect_origins()
        assert "https://myntos.no" in redirect_origins
        assert "http://localhost:4321" not in redirect_origins
    finally:
        get_settings.cache_clear()


# --- 5. Passkey finish_login consumes challenge on post-spend failures ---------


def test_passkey_finish_login_consumes_challenge_when_account_disabled(
    client: TestClient, database_url: str
) -> None:
    """A valid assertion against a disabled account still permanently consumes its challenge."""
    register(client, email="pk-disabled@example.no", full_name="Disabled PK")
    _verify_email(client, email="pk-disabled@example.no")

    opts = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    ).json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    cred_b64 = passkeys.b64url_encode(cred_id)
    att = _make_es256_attestation(private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id)
    cd_reg = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    assert (
        write(
            client,
            "POST",
            "/api/v1/account/passkeys/register/finish",
            json={
                "credential_id": cred_b64,
                "client_data_json": passkeys.b64url_encode(cd_reg),
                "attestation_object": passkeys.b64url_encode(att),
                "device_name": "Disabled Test Key",
            },
        ).status_code
        == 201
    )

    # Disable the account before login assertion completes.
    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE app_user SET is_active = 0 WHERE email = :e"),
                {"e": "pk-disabled@example.no"},
            )
    finally:
        engine.dispose()

    anon = TestClient(client.app, base_url=TEST_ORIGIN)
    l_opts = anon.post(
        "/api/v1/auth/passkeys/login/begin", json={}, headers={"Origin": TEST_ORIGIN}
    ).json()
    cd_get = json.dumps(
        {"type": "webauthn.get", "challenge": l_opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    rp_hash = hashlib.sha256(l_opts["rpId"].encode("utf-8")).digest()
    auth_data = rp_hash + bytes([0x05]) + struct.pack(">I", 1)
    sig = priv.sign(auth_data + hashlib.sha256(cd_get).digest(), ec.ECDSA(hashes.SHA256()))
    payload = {
        "credential_id": cred_b64,
        "client_data_json": passkeys.b64url_encode(cd_get),
        "authenticator_data": passkeys.b64url_encode(auth_data),
        "signature": passkeys.b64url_encode(sig),
    }

    first = anon.post(
        "/api/v1/auth/passkeys/login/finish", json=payload, headers={"Origin": TEST_ORIGIN}
    )
    assert first.status_code == 403, first.text
    assert first.json()["code"] == "account_disabled"

    # Replaying the exact same challenge must fail as already consumed (400 passkey_challenge),
    # not re-run credential checks.
    second = anon.post(
        "/api/v1/auth/passkeys/login/finish", json=payload, headers={"Origin": TEST_ORIGIN}
    )
    assert second.status_code == 400, second.text
    assert second.json()["code"] == "passkey_challenge"


# --- 6. Mobile OAuth PKCE exchange rejects unlinked provider (TOCTOU) ----------


def test_mobile_oauth_exchange_rejects_if_provider_unlinked_mid_flight(
    client: TestClient,
    outbox: RecordingMailer,
) -> None:
    """Unlinking Google between callback and ``/mobile/exchange`` must block redemption."""
    stub = StubMobileProvider(code="google")
    stub.profile = OidcProfile(
        subject="google-unlink-sub",
        email="unlink-mobil@gmail.com",
        email_verified=True,
        full_name="Unlink Mobil",
    )
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    try:
        register(client, email="unlink-mobil@gmail.com", password=PASSWORD)
        verify_token = outbox.sent[-1].text.split("#token=", maxsplit=1)[1].split()[0]
        assert (
            write(
                client, "POST", "/api/v1/auth/email/verify", json={"token": verify_token}
            ).status_code
            == 204
        )

        mobile_browser = TestClient(client.app, base_url=TEST_ORIGIN)
        verifier, challenge = _pkce_pair()
        state = _start_mobile(mobile_browser, challenge, provider="google")
        cb = mobile_browser.get(
            "/api/v1/auth/google/callback",
            params={"code": "ok-code", "state": state},
            follow_redirects=False,
        )
        assert cb.status_code == 303
        exchange_code = parse_qs(urlparse(cb.headers["location"]).fragment)["code"][0]

        # User unlinks Google on web before mobile redeems the exchange code.
        unlinked = write(client, "DELETE", "/api/v1/account/identities/google")
        assert unlinked.status_code == 204, unlinked.text

        exchanged = mobile_browser.post(
            "/api/v1/auth/mobile/exchange",
            json={"code": exchange_code, "code_verifier": verifier, "issue_bearer_token": True},
        )
        assert exchanged.status_code == 401, exchanged.text
        assert exchanged.json()["code"] == "invalid_credentials"
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)


# --- 7. Apple LINK fallback enforces client_class consistency ------------------


@pytest.mark.asyncio
async def test_apple_link_fallback_rejects_cross_client_class_replay(
    client: TestClient, database_url: str
) -> None:
    """Apple LINK fallback refuses a browser session when callback arrives from a script UA."""
    reg = register(client, email="apple-ua@example.no", full_name="Apple UA")
    user_id = int(reg["user"]["id"])

    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        async with sessions() as db:
            browser_sess = UserSession(
                user_id=user_id,
                token_hash=hash_token("apple-browser-sess-token"),
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=5),
                user_agent="Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Safari/605.1.15",
                revoked_at=None,
            )
            db.add(browser_sess)
            await db.flush()
            attempt = OAuthLoginAttempt(
                provider=IdentityProvider.APPLE,
                state="apple-ua-state",
                nonce="nonce-ua",
                code_verifier="verifier-ua",
                redirect_to=auth_helpers._encode_link_redirect(browser_sess.id, "/konto/"),
                created_at=now,
                expires_at=now + timedelta(minutes=15),
                intent=OAuthIntent.LINK,
                user_id=user_id,
            )
            db.add(attempt)
            await db.flush()

            class _FakePost:
                configured = False

            script_req = Request(
                {
                    "type": "http",
                    "method": "POST",
                    "path": "/api/v1/auth/apple/callback",
                    "headers": [(b"user-agent", b"curl/8.5.0")],
                    "client": ("127.0.0.1", 12345),
                }
            )
            resp = await oidc_callback._finish_link(
                db,
                attempt,
                IdentityProvider.APPLE,
                OidcProfile(
                    subject="apple-ua-sub",
                    email="apple-ua@example.no",
                    email_verified=True,
                    full_name="Apple UA",
                ),
                None,
                None,
                cast(Any, _FakePost()),
                cast(Any, None),
                request=script_req,
            )
            assert parse_qs(urlparse(resp.headers["location"]).query).get("error") == [
                "kobling_annen_konto"
            ]
            await db.rollback()
    finally:
        await engine.dispose()


# --- 8. OidcClient malformed discovery / JWKS never poisons cache --------------


@pytest.mark.asyncio
async def test_oidc_client_malformed_discovery_and_jwks_reuse_stale_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed HTTP 200 JSON on refresh reuses valid stale cache instead of poisoning it."""
    mode = {"meta_bad": False, "jwks_bad": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("openid-configuration"):
            if mode["meta_bad"]:
                return httpx.Response(200, json={"issuer": ""})
            return httpx.Response(
                200,
                json={
                    "issuer": "https://idp.test",
                    "authorization_endpoint": "https://idp.test/auth",
                    "token_endpoint": "https://idp.test/token",
                    "jwks_uri": "https://idp.test/jwks",
                },
            )
        if mode["jwks_bad"]:
            return httpx.Response(200, json={"error": "upstream_busy"})
        return httpx.Response(200, json={"keys": [{"kid": "k1"}]})

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )

    client = OidcClient(
        ProviderConfig(
            code="google",
            label="Google",
            scope="openid email",
            client_id="cid",
            client_secret="csec",
            redirect_uri="https://app.example/cb",
            well_known_url="https://idp.test/.well-known/openid-configuration",
        )
    )
    meta = await client._get_metadata()
    jwks = await client._get_jwks()
    assert meta["issuer"] == "https://idp.test"
    assert jwks == {"keys": [{"kid": "k1"}]}

    # Age cache past 1h TTL (but inside 24h stale window), then serve malformed HTTP 200 JSON.
    client._metadata_fetched_at = utc_now() - timedelta(hours=2)
    client._jwks_fetched_at = utc_now() - timedelta(hours=2)
    mode["meta_bad"] = True
    mode["jwks_bad"] = True

    meta_reused = await client._get_metadata()
    assert meta_reused["issuer"] == "https://idp.test"
    jwks_reused = await client._get_jwks()
    assert jwks_reused == {"keys": [{"kid": "k1"}]}

    # On cold cache (no valid stale entry), malformed JWKS/metadata raises OidcError cleanly.
    cold = OidcClient(
        ProviderConfig(
            code="google",
            label="Google",
            scope="openid email",
            client_id="cid",
            client_secret="csec",
            redirect_uri="https://app.example/cb",
            well_known_url="https://idp.test/.well-known/openid-configuration",
        )
    )
    with pytest.raises(OidcError, match="missing 'authorization_endpoint'"):
        await cold._get_metadata()
    mode["meta_bad"] = False
    with pytest.raises(OidcError, match="unexpected shape"):
        await cold._get_jwks()


# --- 9. normalize_rate_limit_ip edge case --------------------------------------


def test_normalize_rate_limit_ip_zone_only_returns_unknown() -> None:
    assert rate_limit.normalize_rate_limit_ip("%eth0") == "unknown"
    assert rate_limit.normalize_rate_limit_ip("  %lo  ") == "unknown"
    assert rate_limit.normalize_rate_limit_ip("fe80::1%eth0") == "fe80::/64"
