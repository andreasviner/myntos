"""Pass 1 deep-audit regression tests for ``be-auth-sessions``.

Covers:
1. Apple native single-use replay protection against JWS signature-segment
   base64url padding malleability.
2. Passkey ``finish_login`` closing the 422-vs-401 credential-existence oracle.
3. Passkey CBOR/COSE bool-as-int rejection, duplicate CBOR map key rejection,
   ``credentialId`` DB column length bound, and ``Retry-After`` on 429.
4. BankID switch session rotation (anti-session-fixation).
5. Microsoft ``preferred_username`` fallback never inheriting ``xms_edov`` plus
   blank ``sub``/``email`` rejection.
6. Mobile OAuth PKCE exchange TOCTOU refusal when TOTP is enabled mid-flight.
7. Pre-DB rate limiting on anonymous OIDC start/callback routes and failed
   biometric login attempts feeding the IP failed-login limiter.
8. Idempotency race-safe expired-row deletion (no ``StaleDataError``),
   double-slash normalization, and live SCA/Altinn/account exclusions.
9. OIDC / Apple JWKS ``_find_key`` resilience against unrelated JWKs and
   rejection of ``use="enc"`` encryption keys.
10. Production ``_trusted_redirect_origins`` sanitization, ``deleted_at`` user
    refusal in ``deps.get_caller``, Apple LINK idle-session enforcement, and
    batched BankID member counting in ``summarize_company_2fa_compliance``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import struct
from datetime import timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.v1 import auth as auth_endpoints
from myntos.api.v1 import passkeys as passkeys_api
from myntos.api.v1.auth import helpers as auth_helpers
from myntos.api.v1.auth import oidc_callback
from myntos.auth import company_2fa, idempotency, passkeys, rate_limit
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcError, OidcProfile
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.providers import microsoft_profile
from myntos.auth.tokens import hash_token
from myntos.auth.totp import totp_code
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import IdempotencyInProgressError
from myntos.domain.identity.models import (
    IdempotencyRecord,
    IdentityProvider,
    OAuthIntent,
    OAuthLoginAttempt,
    UserIdentity,
    UserSession,
)
from myntos.domain.ledger.models import Company
from tests.conftest import PASSWORD, TEST_ORIGIN, RecordingMailer, register, write
from tests.test_auth_bankid import (
    KARI_BANKID,
    StubBroker,
    _link,
    broker,  # noqa: F401 - pytest fixture
    keys,  # noqa: F401 - pytest fixture
)
from tests.test_mobile_oauth import (
    StubMobileProvider,
    _pkce_pair,
    _rsa_keypair,
    _sign_apple_jwt,
    _start_mobile,
)
from tests.test_passkeys_oauth_mcp import (
    _encode_cbor,
    _make_es256_attestation,
    _verify_email,
    setup_company,
)

# --- 1. Apple native JWS signature padding replay protection ---------------------


def test_apple_native_replay_blocked_even_with_padded_signature(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Appending '=' padding to the JWS signature segment must not bypass single-use replay."""
    private_key, jwks = _rsa_keypair()
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=jwks))
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._apple_verifier] = lambda: verifier
    try:
        register(client, email="apple-pad@example.no", password=PASSWORD, full_name="Apple Pad")
        write(client, "POST", "/api/v1/auth/logout")

        raw_nonce = secrets.token_urlsafe(32)
        token = _sign_apple_jwt(
            private_key,
            sub="001234.apple-pad-sub.9999",
            raw_nonce=raw_nonce,
            email="apple-pad@example.no",
            email_verified="true",
        )
        hdr, pay, sig = token.split(".")
        pad_len = (-len(sig)) % 4
        assert pad_len > 0
        padded_token = f"{hdr}.{pay}.{sig}{'=' * pad_len}"
        assert padded_token != token

        first = client.post(
            "/api/v1/auth/apple/native",
            json={
                "identity_token": token,
                "raw_nonce": raw_nonce,
                "issue_bearer_token": True,
            },
        )
        assert first.status_code == 200, first.text

        # Replaying the exact same JWS with padded signature must be rejected 401.
        replayed = client.post(
            "/api/v1/auth/apple/native",
            json={
                "identity_token": padded_token,
                "raw_nonce": raw_nonce,
                "issue_bearer_token": True,
            },
        )
        assert replayed.status_code == 401, replayed.text
        assert replayed.json()["code"] == "invalid_credentials"
    finally:
        app.dependency_overrides.pop(auth_endpoints._apple_verifier, None)


# --- 2 & 3. Passkey oracle closure, CBOR/COSE hardening, Retry-After ------------


def test_passkey_finish_login_closes_422_vs_401_credential_existence_oracle(
    client: TestClient,
) -> None:
    """Malformed assertion payloads return identical 422 for registered and unknown credentials."""
    register(client, email="oracle-pk@example.no", full_name="Oracle Test")
    _verify_email(client, email="oracle-pk@example.no")

    opts = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    ).json()
    priv = ec.generate_private_key(ec.SECP256R1())
    reg_cred_id = secrets.token_bytes(32)
    reg_cred_b64 = passkeys.b64url_encode(reg_cred_id)
    att = _make_es256_attestation(
        private_key=priv, rp_id=opts["rp"]["id"], credential_id=reg_cred_id
    )
    cd = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    assert (
        write(
            client,
            "POST",
            "/api/v1/account/passkeys/register/finish",
            json={
                "credential_id": reg_cred_b64,
                "client_data_json": passkeys.b64url_encode(cd),
                "attestation_object": passkeys.b64url_encode(att),
                "device_name": "Oracle Key",
            },
        ).status_code
        == 201
    )

    unknown_cred_b64 = passkeys.b64url_encode(secrets.token_bytes(32))
    anon = TestClient(client.app, base_url=TEST_ORIGIN)

    # Probe with short (malformed) authenticatorData: both registered & unknown must answer 422.
    malformed_outcomes = []
    for cid in (reg_cred_b64, unknown_cred_b64):
        l_opts = anon.post(
            "/api/v1/auth/passkeys/login/begin",
            json={},
            headers={"Origin": TEST_ORIGIN},
        ).json()
        cd_get = passkeys.b64url_encode(
            json.dumps(
                {
                    "type": "webauthn.get",
                    "challenge": l_opts["challenge"],
                    "origin": TEST_ORIGIN,
                }
            ).encode("utf-8")
        )
        res = anon.post(
            "/api/v1/auth/passkeys/login/finish",
            json={
                "credential_id": cid,
                "client_data_json": cd_get,
                "authenticator_data": passkeys.b64url_encode(b"short"),
                "signature": passkeys.b64url_encode(b"sig"),
            },
            headers={"Origin": TEST_ORIGIN},
        )
        malformed_outcomes.append((res.status_code, res.json()["code"], res.json()["detail"]))
    assert malformed_outcomes[0] == malformed_outcomes[1]
    assert malformed_outcomes[0][0] == 422

    # Probe with missing UV flag: both registered & unknown answer identical 401 and consume.
    no_uv_outcomes = []
    for cid in (reg_cred_b64, unknown_cred_b64):
        l_opts = anon.post(
            "/api/v1/auth/passkeys/login/begin",
            json={},
            headers={"Origin": TEST_ORIGIN},
        ).json()
        cd_get = passkeys.b64url_encode(
            json.dumps(
                {
                    "type": "webauthn.get",
                    "challenge": l_opts["challenge"],
                    "origin": TEST_ORIGIN,
                }
            ).encode("utf-8")
        )
        rp_hash = hashlib.sha256(l_opts["rpId"].encode("utf-8")).digest()
        ad_no_uv = passkeys.b64url_encode(rp_hash + bytes([0x01]) + struct.pack(">I", 1))
        res = anon.post(
            "/api/v1/auth/passkeys/login/finish",
            json={
                "credential_id": cid,
                "client_data_json": cd_get,
                "authenticator_data": ad_no_uv,
                "signature": passkeys.b64url_encode(b"sig-bytes"),
            },
            headers={"Origin": TEST_ORIGIN},
        )
        no_uv_outcomes.append((res.status_code, res.json()["code"], res.json()["detail"]))
    assert no_uv_outcomes[0] == no_uv_outcomes[1]
    assert no_uv_outcomes[0][0] == 401


def test_cbor_cose_and_auth_data_hardening() -> None:
    """Reject boolean CBOR keys, duplicate CBOR keys, bool COSE fields, and oversized cred_id."""
    # Boolean key in CBOR map: {True: 2} -> major 5 len 1, simple 21 (0xf5), uint 2 (0x02)
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.decode_cbor(b"\xa1\xf5\x02")

    # Duplicate key in CBOR map: {1: 2, 1: 3} -> major 5 len 2, 1, 2, 1, 3
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.decode_cbor(b"\xa2\x01\x02\x01\x03")

    # Boolean crv=True (equals 1 in Python) must be rejected by COSE EC2 parser.
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.cose_key_to_public_key_pem(
            {1: 2, 3: passkeys.COSE_ALG_ES256, -1: True, -2: b"\x01" * 32, -3: b"\x02" * 32}
        )
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.cose_key_to_public_key_pem(
            {1: True, 3: passkeys.COSE_ALG_ES256, -1: 1, -2: b"\x01" * 32, -3: b"\x02" * 32}
        )

    # Raw credentialId > 384 bytes would exceed PasskeyCredential.credential_id String(512).
    rp_hash = hashlib.sha256(b"myntos.no").digest()
    oversized_cred_id = b"x" * 385
    cose_tail = _encode_cbor({1: 2})
    auth_data = (
        rp_hash
        + bytes([0x45])
        + struct.pack(">I", 0)
        + (b"\x00" * 16)
        + struct.pack(">H", len(oversized_cred_id))
        + oversized_cred_id
        + cose_tail
    )
    with pytest.raises(passkeys.InvalidPasskeyPayloadError):
        passkeys.parse_auth_data(auth_data, expect_attested_credential=True)


def test_passkey_login_rate_limit_sets_retry_after_header(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Passkey login rate limit runs as a pre-DB dependency and sets Retry-After."""
    passkeys_api.reset_passkey_login_rate_limits()
    monkeypatch.setattr(passkeys_api, "_PASSKEY_LOGIN_RATE_LIMIT", 1)
    try:
        ok = client.post(
            "/api/v1/auth/passkeys/login/begin",
            json={},
            headers={"Origin": TEST_ORIGIN},
        )
        assert ok.status_code == 200
        limited = client.post(
            "/api/v1/auth/passkeys/login/begin",
            json={},
            headers={"Origin": TEST_ORIGIN},
        )
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
    finally:
        passkeys_api.reset_passkey_login_rate_limits()


# --- 4. BankID switch rotates session cookie (anti-session-fixation) -----------


def test_switching_to_bankid_rotates_session_cookie_and_revokes_old_token(
    client: TestClient,
    broker: StubBroker,  # noqa: F811 - pytest fixture
) -> None:
    """Switching to BankID must revoke the pre-BankID cookie and issue a fresh BankID session."""
    register(client, "bankid-rotate@example.no")
    old_cookie = client.cookies.get(get_settings().session_cookie_name)
    assert old_cookie

    done = _link(client, broker, KARI_BANKID)
    assert done.status_code == 303
    assert done.headers["location"] == "https://app.example/konto/"

    new_cookie = client.cookies.get(get_settings().session_cookie_name)
    assert new_cookie
    assert new_cookie != old_cookie

    # The rotated BankID cookie works.
    me_new = client.get("/api/v1/auth/me")
    assert me_new.status_code == 200
    assert me_new.json()["user"]["providers"] == ["bankid"]

    # Replaying the pre-BankID session token (as Cookie or Bearer) must fail 401.
    stale = TestClient(client.app, base_url=TEST_ORIGIN)
    replayed = stale.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_cookie}"})
    assert replayed.status_code == 401


# --- 5. Microsoft preferred_username fallback & blank subject ------------------


def test_microsoft_preferred_username_fallback_never_inherits_xms_edov() -> None:
    """``xms_edov`` only certifies ``email``, never the mutable ``preferred_username`` fallback."""
    fallback = microsoft_profile(
        {
            "sub": "ms-sub-1",
            "preferred_username": "kari@firma.no",
            "xms_edov": True,
        }
    )
    assert fallback.email == "kari@firma.no"
    assert fallback.email_verified is False

    direct = microsoft_profile(
        {
            "sub": "ms-sub-1",
            "email": "kari@firma.no",
            "xms_edov": True,
        }
    )
    assert direct.email_verified is True

    with pytest.raises(OidcError):
        microsoft_profile({"sub": "   ", "email": "kari@firma.no"})
    with pytest.raises(OidcError):
        oidc_client_mod.default_profile({"sub": "  ", "email": "kari@firma.no"})
    with pytest.raises(OidcError):
        oidc_client_mod.default_profile({"sub": "sub-1", "email": "   "})


# --- 6. Mobile OAuth PKCE exchange TOCTOU TOTP check ---------------------------


def test_mobile_oauth_exchange_rejects_and_burns_code_if_totp_enabled_mid_flight(
    client: TestClient,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enabling TOTP between mobile callback and /mobile/exchange must block exchange."""
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()

    stub = StubMobileProvider(code="google")
    stub.profile = OidcProfile(
        subject="google-toctou-sub",
        email="toctou-mobil@gmail.com",
        email_verified=True,
        full_name="Kari Toctou",
    )
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    try:
        register(client, email="toctou-mobil@gmail.com", password=PASSWORD)
        verify_token = outbox.sent[-1].text.split("#token=", maxsplit=1)[1].split()[0]
        assert (
            write(
                client, "POST", "/api/v1/auth/email/verify", json={"token": verify_token}
            ).status_code
            == 204
        )

        # Start and finish mobile OAuth callback while TOTP is still off.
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

        # Now user enables TOTP on their web session BEFORE mobile exchanges the code.
        setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
        assert setup.status_code == 200, setup.text
        secret = setup.json()["secret"]
        confirm = write(
            client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret)}
        )
        assert confirm.status_code == 200, confirm.text

        # Mobile PKCE exchange must now refuse (401) rather than bypassing TOTP.
        exchanged = mobile_browser.post(
            "/api/v1/auth/mobile/exchange",
            json={"code": exchange_code, "code_verifier": verifier, "issue_bearer_token": True},
        )
        assert exchanged.status_code == 401, exchanged.text
        assert exchanged.json()["code"] == "invalid_credentials"
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)
        get_settings.cache_clear()


# --- 7. OIDC start/callback rate limit & biometric failed-attempt throttling ---


def test_oidc_start_and_callback_enforce_rate_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anonymous OIDC start and callback endpoints enforce pre-DB per-IP rate limiting."""
    stub = StubMobileProvider(code="google")
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    monkeypatch.setattr(rate_limit, "_PUBLIC_TOKEN_MAX_PER_IP_PER_MINUTE", 2)
    rate_limit.reset_auth_rate_limits()
    try:
        r1 = client.get("/api/v1/auth/google/start", follow_redirects=False)
        r2 = client.get("/api/v1/auth/google/callback", follow_redirects=False)
        r3 = client.get("/api/v1/auth/google/start", follow_redirects=False)
        assert r1.status_code == 303
        assert r2.status_code == 303
        assert r3.status_code == 429
        assert r3.json()["code"] == "auth_rate_limited"
    finally:
        app.dependency_overrides.pop(auth_endpoints._client_for, None)
        rate_limit.reset_auth_rate_limits()


def test_biometric_failed_attempts_trigger_login_ip_rate_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed biometric challenge/verify requests count toward the failed-login IP cap."""
    monkeypatch.setattr(rate_limit, "_LOGIN_FAILED_MAX_PER_IP", 2)
    rate_limit.reset_auth_rate_limits()
    try:
        for _ in range(2):
            bad = client.post(
                "/api/v1/auth/biometric/challenge",
                json={"device_key_id": "unknown-device-key-id-123456"},
            )
            assert bad.status_code == 401
        blocked = client.post(
            "/api/v1/auth/biometric/challenge",
            json={"device_key_id": "unknown-device-key-id-123456"},
        )
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "auth_rate_limited"
    finally:
        rate_limit.reset_auth_rate_limits()


# --- 8. Idempotency paths & race-safe expired-row deletion ---------------------


def test_idempotency_forbidden_paths_collapses_double_slashes() -> None:
    """Double slashes are collapsed so path variations cannot bypass forbidden-path checks."""
    for path in (
        "/api/v1//companies/1//agent-keys",
        "//api/v1/auth/login",
        "/api/v1/companies/12//betalinger/bankkobling/betalinger/99/avbryt",
        "/api/v1/companies/12/betalinger/bankkobling//samtykke/7/oppdater",
    ):
        assert idempotency.is_forbidden_path(path), f"Expected forbidden: {path}"


@pytest.mark.asyncio
async def test_idempotency_concurrent_expired_row_cleanup_never_raises_stale_data_error(
    client: TestClient, database_url: str
) -> None:
    """Two concurrent claims hitting an expired row must not crash with StaleDataError."""
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        async with sessions() as db:
            db.add(
                IdempotencyRecord(
                    actor_key="user:999",
                    company_scope=1,
                    method="POST",
                    path="/api/v1/companies/1/parties",
                    idempotency_key="race-exp-1",
                    request_hash="0" * 64,
                    state="completed",
                    status_code=201,
                    content_type="application/json",
                    response_body=b"{}",
                    created_at=now - timedelta(hours=48),
                    expires_at=now - timedelta(hours=1),
                )
            )
            await db.commit()

        from myntos.api.v1.saft_innlesing import get_import_sessions

        app = cast(Any, client.app)
        prev = app.dependency_overrides.get(get_import_sessions)
        app.dependency_overrides[get_import_sessions] = lambda: sessions
        try:

            def _make_req() -> Request:
                sent = False

                async def _receive() -> dict[str, Any]:
                    nonlocal sent
                    if not sent:
                        sent = True
                        return {"type": "http.request", "body": b'{"name":"A"}', "more_body": False}
                    return {"type": "http.request", "body": b"", "more_body": False}

                scope: dict[str, Any] = {
                    "type": "http",
                    "app": app,
                    "method": "POST",
                    "path": "/api/v1/companies/1/parties",
                    "query_string": b"",
                    "headers": [
                        (b"idempotency-key", b"race-exp-1"),
                        (b"content-type", b"application/json"),
                    ],
                }
                return Request(scope, _receive)

            r1, r2 = _make_req(), _make_req()
            results = await asyncio.gather(
                idempotency.claim_or_replay(r1, actor_key="user:999", company_scope=1),
                idempotency.claim_or_replay(r2, actor_key="user:999", company_scope=1),
                return_exceptions=True,
            )
            # One claim succeeds; the loser sees IdempotencyInProgressError (not StaleDataError).
            successes = [r for r in results if r is None]
            errors = [r for r in results if isinstance(r, BaseException)]
            assert len(successes) == 1, results
            assert len(errors) == 1 and isinstance(errors[0], IdempotencyInProgressError), results

            for req in (r1, r2):
                pending = getattr(req.state, "idempotency_pending", None)
                if pending is not None:
                    await idempotency._delete_claim(pending)
        finally:
            if prev is None:
                app.dependency_overrides.pop(get_import_sessions, None)
            else:
                app.dependency_overrides[get_import_sessions] = prev
    finally:
        await engine.dispose()


# --- 9. OIDC / Apple JWKS _find_key resilience & use="enc" rejection -----------


def test_oidc_and_apple_find_key_ignore_unrelated_keys_and_reject_enc_keys() -> None:
    """JWKS lookup survives unrelated keys and never accepts a ``use='enc'`` key for signing."""
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sig_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    sig_jwk["kid"] = "good-sig"
    sig_jwk["use"] = "sig"
    sig_jwk["alg"] = "RS256"

    enc_jwk = dict(sig_jwk)
    enc_jwk["kid"] = "enc-only"
    enc_jwk["use"] = "enc"

    jwks = {
        "keys": [
            {"kty": "UNSUPPORTED_FUTURE_TYPE", "kid": "other"},
            enc_jwk,
            sig_jwk,
        ]
    }
    found_oidc = OidcClient._find_key(jwks, "good-sig")
    assert found_oidc is not None and found_oidc.key_id == "good-sig"
    assert OidcClient._find_key(jwks, "enc-only") is None

    found_apple = AppleIdentityVerifier._find_key(jwks, "good-sig")
    assert found_apple is not None and found_apple.key_id == "good-sig"
    assert AppleIdentityVerifier._find_key(jwks, "enc-only") is None


# --- 10. Production redirect origins, deleted_at, Apple idle session, 2FA batch -


def test_trusted_redirect_origins_drops_insecure_portal_url_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production redirect allow-list never re-adds plain HTTP portal URLs."""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://prod:secret@db.example/myntos")
    monkeypatch.setenv("FRONTEND_BASE_URL", "https://myntos.no")
    monkeypatch.setenv("CORS_ORIGINS", '["https://myntos.no"]')
    monkeypatch.setenv("ANSATT_BASE_URL", "http://ansatt.insecure.local")
    monkeypatch.setenv("TIMELISTER_BASE_URL", "https://timelister.myntos.no")
    get_settings.cache_clear()
    try:
        origins = auth_helpers._trusted_redirect_origins()
        assert "https://myntos.no" in origins
        assert "https://timelister.myntos.no" in origins
        assert "http://ansatt.insecure.local" not in origins
    finally:
        get_settings.cache_clear()


def test_soft_deleted_user_rejected_by_deps_even_if_is_active_true(
    client: TestClient, database_url: str
) -> None:
    """A user with ``deleted_at`` set cannot authenticate even if ``is_active`` were still True."""
    register(client, email="softdel@example.no", full_name="Soft Del")
    assert client.get("/api/v1/auth/me").status_code == 200

    engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
    try:
        with engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE app_user SET deleted_at = :now WHERE email = :e"),
                {"now": utc_now(), "e": "softdel@example.no"},
            )
    finally:
        engine.dispose()

    assert client.get("/api/v1/auth/me").status_code == 401


@pytest.mark.asyncio
async def test_apple_link_fallback_rejects_idle_expired_session_and_2fa_batches_bankid(
    client: TestClient, database_url: str
) -> None:
    """Apple LINK fallback enforces idle timeout; 2FA summary batches BankID counts."""
    reg = register(client, email="apple-idle@example.no", full_name="Apple Idle")
    user_id = int(reg["user"]["id"])
    company_id = setup_company(client, orgnr="999000010", name="Idle & 2FA AS")

    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        async with sessions() as db:
            # 1. Idle-expired initiating session must be rejected by Apple LINK fallback.
            idle_sess = UserSession(
                user_id=user_id,
                token_hash=hash_token("idle-apple-session-token"),
                created_at=now - timedelta(days=2),
                last_seen_at=now - timedelta(hours=get_settings().session_idle_timeout_hours + 1),
                expires_at=now + timedelta(days=5),
                revoked_at=None,
            )
            db.add(idle_sess)
            await db.flush()
            attempt = OAuthLoginAttempt(
                provider=IdentityProvider.APPLE,
                state="apple-idle-state",
                nonce="nonce-idle",
                code_verifier="verifier-idle",
                redirect_to=auth_helpers._encode_link_redirect(idle_sess.id, "/konto/"),
                created_at=now,
                expires_at=now + timedelta(minutes=15),
                intent=OAuthIntent.LINK,
                user_id=user_id,
            )
            db.add(attempt)
            await db.flush()

            class _FakePost:
                configured = False

            resp = await oidc_callback._finish_link(
                db,
                attempt,
                IdentityProvider.APPLE,
                OidcProfile(
                    subject="apple-idle-sub",
                    email="apple-idle@example.no",
                    email_verified=True,
                    full_name="Apple Idle",
                ),
                None,
                None,
                cast(Any, _FakePost()),
                cast(Any, None),
            )
            assert parse_qs(urlparse(resp.headers["location"]).query).get("error") == [
                "kobling_annen_konto"
            ]

            # 2. Batched BankID query in summarize_company_2fa_compliance accurately counts BankID.
            company = await db.get(Company, company_id)
            assert company is not None
            await company_2fa.upsert_company_security_policy(
                db,
                company=company,
                require_2fa_all=True,
                require_2fa_accountants=True,
                updated_by_user_id=user_id,
            )
            s_before = await company_2fa.summarize_company_2fa_compliance(db, company)
            assert s_before.required_members == 1
            assert s_before.compliant_required_members == 0

            db.add(
                UserIdentity(
                    user_id=user_id,
                    provider=IdentityProvider.BANKID,
                    subject="bankid-summary-sub",
                    email_at_provider=None,
                    created_at=now,
                )
            )
            await db.flush()
            s_after = await company_2fa.summarize_company_2fa_compliance(db, company)
            assert s_after.required_members == 1
            assert s_after.compliant_required_members == 1
            assert s_after.non_compliant_required_members == 0
            await db.rollback()
    finally:
        await engine.dispose()
