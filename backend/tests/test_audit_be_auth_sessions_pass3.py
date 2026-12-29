"""Pass 3 deep-audit regression tests for ``be-auth-sessions``.

Covers:
1. Passkey ``parse_auth_data`` rejecting ``sign_count > 2**31 - 1`` (PostgreSQL
   signed ``INTEGER`` overflow guard) in both registration and login without
   reintroducing a 422-vs-401 credential-existence oracle.
2. Passkey ``finish_registration`` stripping C0/DEL control characters (including
   NUL bytes) from ``device_name`` and sanitizing ``transports``.
3. ``company_2fa.upsert_company_security_policy`` recovering cleanly from
   concurrent first-time insert ``IntegrityError`` races via savepoint.
4. ``idempotency.claim_or_replay`` rejecting paths exceeding ``String(512)``
   and ``Content-Type`` headers with leading whitespace before ``multipart/``.
5. Apple OIDC strict boolean/string ``email_verified`` check (rejecting integer
   ``1``) and C0/DEL control-character stripping in ``parse_apple_form_user``
   and ``AppleIdentityVerifier.verify``.
6. ``OidcClient._verify_id_token`` rejecting empty/whitespace ``kid`` headers
   before touching JWKS or consuming the forced-refresh cooldown.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import struct
from typing import Any, cast

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.auth import company_2fa, idempotency, passkeys
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcError
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.apple import apple_profile, parse_apple_form_user
from myntos.auth.oidc.client import ProviderConfig
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import IdempotencyNotSupportedError
from myntos.domain.ledger.models import Company
from tests.conftest import PASSWORD, TEST_ORIGIN, register, write
from tests.test_mobile_oauth import _rsa_keypair, _sign_apple_jwt
from tests.test_passkeys_oauth_mcp import (
    _make_es256_attestation,
    _verify_email,
    setup_company,
)

# --- 1. Passkey sign_count int32 overflow guard --------------------------------


def test_passkey_parse_auth_data_rejects_sign_count_above_int32_max() -> None:
    """WebAuthn uint32 ``sign_count >= 2**31`` must fail 422 before Postgres int4 overflow."""
    rp_hash = hashlib.sha256(b"myntos.no").digest()

    max_ok = rp_hash + bytes([0x05]) + struct.pack(">I", (1 << 31) - 1)
    parsed = passkeys.parse_auth_data(max_ok, expect_attested_credential=False)
    assert parsed.sign_count == (1 << 31) - 1

    for bad_counter in (1 << 31, 0xFFFFFFFF):
        overflow = rp_hash + bytes([0x05]) + struct.pack(">I", bad_counter)
        with pytest.raises(passkeys.InvalidPasskeyPayloadError):
            passkeys.parse_auth_data(overflow, expect_attested_credential=False)


def test_passkey_registration_and_login_reject_int32_overflow_sign_count(
    client: TestClient,
) -> None:
    """High-bit ``sign_count`` is rejected with 422 on both registration and login."""
    register(client, email="pk-int32@example.no", full_name="Int32 Test")
    _verify_email(client, email="pk-int32@example.no")

    opts = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json={"password": PASSWORD},
    ).json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_id = secrets.token_bytes(32)
    cred_b64 = passkeys.b64url_encode(cred_id)
    bad_att = _make_es256_attestation(
        private_key=priv,
        rp_id=opts["rp"]["id"],
        credential_id=cred_id,
        sign_count=0x80000000,
    )
    cd = json.dumps(
        {"type": "webauthn.create", "challenge": opts["challenge"], "origin": TEST_ORIGIN}
    ).encode("utf-8")
    reg_bad = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_b64,
            "client_data_json": passkeys.b64url_encode(cd),
            "attestation_object": passkeys.b64url_encode(bad_att),
            "device_name": "Overflow Key",
        },
    )
    assert reg_bad.status_code == 422, reg_bad.text
    assert reg_bad.json()["code"] == "invalid_passkey_payload"

    # Register legitimately (sign_count=0), then verify login returns identical 422 for
    # both registered and unknown credentials when sign_count >= 2**31.
    good_att = _make_es256_attestation(
        private_key=priv, rp_id=opts["rp"]["id"], credential_id=cred_id, sign_count=0
    )
    reg_ok = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_b64,
            "client_data_json": passkeys.b64url_encode(cd),
            "attestation_object": passkeys.b64url_encode(good_att),
            "device_name": "Valid Key",
        },
    )
    assert reg_ok.status_code == 201, reg_ok.text

    unknown_b64 = passkeys.b64url_encode(secrets.token_bytes(32))
    anon = TestClient(client.app, base_url=TEST_ORIGIN)
    outcomes = []
    for cid in (cred_b64, unknown_b64):
        l_opts = anon.post(
            "/api/v1/auth/passkeys/login/begin", json={}, headers={"Origin": TEST_ORIGIN}
        ).json()
        cd_get = passkeys.b64url_encode(
            json.dumps(
                {"type": "webauthn.get", "challenge": l_opts["challenge"], "origin": TEST_ORIGIN}
            ).encode("utf-8")
        )
        rp_hash = hashlib.sha256(l_opts["rpId"].encode("utf-8")).digest()
        ad_overflow = passkeys.b64url_encode(
            rp_hash + bytes([0x05]) + struct.pack(">I", 0x80000000)
        )
        res = anon.post(
            "/api/v1/auth/passkeys/login/finish",
            json={
                "credential_id": cid,
                "client_data_json": cd_get,
                "authenticator_data": ad_overflow,
                "signature": passkeys.b64url_encode(b"sig-bytes"),
            },
            headers={"Origin": TEST_ORIGIN},
        )
        outcomes.append((res.status_code, res.json()["code"], res.json()["detail"]))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0] == 422


# --- 2. Passkey device_name & transports control-character sanitization --------


def test_passkey_registration_sanitizes_control_chars_in_name_and_transports(
    client: TestClient,
) -> None:
    """NUL/control characters in ``device_name`` and ``transports`` are stripped cleanly."""
    register(client, email="pk-ctrl@example.no", full_name="Ctrl Test")
    _verify_email(client, email="pk-ctrl@example.no")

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

    # Control-char-only device_name is rejected cleanly with 422.
    only_ctrl = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_b64,
            "client_data_json": passkeys.b64url_encode(cd),
            "attestation_object": passkeys.b64url_encode(att),
            "device_name": "\x00\x07\x1b\x7f",
        },
    )
    assert only_ctrl.status_code == 422, only_ctrl.text

    # Mixed control chars in name & transports are stripped without crashing.
    cleaned = write(
        client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_b64,
            "client_data_json": passkeys.b64url_encode(cd),
            "attestation_object": passkeys.b64url_encode(att),
            "device_name": "MacBook\x00Pro\x07\x7f",
            "transports": ["internal\x00", "smart-card", "  HYBRID,evil\r\n", "\x00"],
        },
    )
    assert cleaned.status_code == 201, cleaned.text
    body = cleaned.json()
    assert body["device_name"] == "MacBook Pro"
    assert "\x00" not in body["device_name"]
    assert body["transports"] == ["hybridevil", "internal", "smart-card"]


# --- 3. Concurrent first-time company 2FA policy upsert ------------------------


@pytest.mark.asyncio
async def test_upsert_company_security_policy_survives_concurrent_first_insert(
    client: TestClient, database_url: str
) -> None:
    """Two simultaneous first-time 2FA policy inserts converge without IntegrityError."""
    reg = register(client, email="policy-race@example.no", full_name="Policy Owner")
    user_id = int(reg["user"]["id"])
    company_id = setup_company(client, orgnr="999000010", name="Policy Race AS")

    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:

        async def _worker(req_all: bool, req_acc: bool) -> tuple[bool, bool]:
            async with sessions() as db:
                company = await db.get(Company, company_id)
                assert company is not None
                row = await company_2fa.upsert_company_security_policy(
                    db,
                    company=company,
                    require_2fa_all=req_all,
                    require_2fa_accountants=req_acc,
                    updated_by_user_id=user_id,
                )
                await db.commit()
                return bool(row.require_2fa_all), bool(row.require_2fa_accountants)

        results = await asyncio.gather(
            _worker(True, True),
            _worker(False, True),
            return_exceptions=True,
        )
        # Neither coroutine may raise IntegrityError; at least one persists cleanly.
        for item in results:
            assert not isinstance(item, BaseException), results

        async with sessions() as db:
            company = await db.get(Company, company_id)
            assert company is not None
            saved = await company_2fa.get_company_security_policy(db, company=company)
            assert saved is not None
            assert saved.require_2fa_accountants is True
    finally:
        await engine.dispose()


# --- 4. Idempotency path-length cap & leading-whitespace multipart check -------


@pytest.mark.asyncio
async def test_idempotency_rejects_overlong_paths_and_padded_multipart_content_type() -> None:
    """Paths exceeding ``String(512)`` and whitespace-padded multipart headers fail 422."""

    def _make_req(path: str, content_type: str) -> Request:
        async def _receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"{}", "more_body": False}

        scope: dict[str, Any] = {
            "type": "http",
            "method": "POST",
            "path": path,
            "query_string": b"",
            "headers": [
                (b"idempotency-key", b"test-key-123"),
                (b"content-type", content_type.encode("latin-1")),
            ],
        }
        return Request(scope, _receive)

    overlong_path = "/api/v1/companies/1/" + ("a" * 510)
    assert len(overlong_path) > idempotency.MAX_IDEMPOTENCY_PATH_LENGTH
    with pytest.raises(IdempotencyNotSupportedError):
        await idempotency.claim_or_replay(
            _make_req(overlong_path, "application/json"),
            actor_key="user:1",
            company_scope=1,
        )

    with pytest.raises(IdempotencyNotSupportedError):
        await idempotency.claim_or_replay(
            _make_req("/api/v1/companies/1/parties", "   multipart/form-data; boundary=abc"),
            actor_key="user:1",
            company_scope=1,
        )


# --- 5. Apple email_verified strictness & control-character stripping ----------


@pytest.mark.asyncio
async def test_apple_profile_and_verifier_strict_email_verified_and_name_sanitization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Integer ``1`` must not count as verified; NUL/control chars are stripped from names."""
    assert apple_profile({"sub": "a1", "email": "a@b.no", "email_verified": True}).email_verified
    assert apple_profile({"sub": "a1", "email": "a@b.no", "email_verified": "true"}).email_verified
    assert not apple_profile({"sub": "a1", "email": "a@b.no", "email_verified": 1}).email_verified
    assert not apple_profile({"sub": "a1", "email": "a@b.no", "email_verified": "1"}).email_verified

    raw_user = json.dumps({"name": {"firstName": "Ola\x00\x07", "lastName": "Nord\x1bmann\x7f"}})
    assert parse_apple_form_user(raw_user) == "Ola Nord mann"
    assert parse_apple_form_user(json.dumps({"name": {"firstName": "\x00\x07"}})) is None

    private_key, jwks = _rsa_keypair()
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=jwks))
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    raw_nonce = secrets.token_urlsafe(32)
    token = _sign_apple_jwt(
        private_key,
        sub="apple-strict-sub",
        raw_nonce=raw_nonce,
        email="strict@example.no",
        email_verified=cast(Any, 1),
    )
    profile = await verifier.verify(
        identity_token=token,
        raw_nonce=raw_nonce,
        full_name="Kari\x00\x07 Nordmann\x7f",
    )
    assert profile.email_verified is False
    assert profile.full_name == "Kari Nordmann"


# --- 6. OidcClient blank kid rejected before JWKS fetch ------------------------


@pytest.mark.asyncio
async def test_oidc_client_rejects_blank_kid_before_fetching_jwks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Blank/whitespace ``kid`` headers must fail immediately without hitting JWKS."""
    network_calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        return httpx.Response(500)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    oidc = OidcClient(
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
    for bad_kid in ("", "   "):
        token = jwt.encode(
            {"sub": "s", "iss": "https://idp.test", "aud": "cid", "exp": 9999999999, "iat": 1},
            "test-hmac-key-with-at-least-32-bytes",
            algorithm="HS256",
            headers={"kid": bad_kid},
        )
        with pytest.raises(OidcError, match="no key id"):
            await oidc._verify_id_token(token, nonce="n")
    assert network_calls == 0
