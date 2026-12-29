"""Pass 9 security & reliability regression tests for ``be-auth-sessions``.

Covers:
1. ``bankid_profile`` blocking assurance-level (LoA) downgrade from BankID HIGH
   (``urn:grn:authn:no:bankid``) to BankID Biometrics SUBSTANTIAL
   (``urn:grn:authn:no:bankid:substantial``) or arbitrary sub-schemes, while
   supporting explicit tier matching and space-separated ``BANKID_ACR_VALUES``.
2. ``IdempotencyMiddleware`` deleting the ``in_progress`` claim *before*
   transmitting non-2xx error headers, ``text/event-stream`` headers, or
   flushing oversized 2xx responses so immediate client retries never race
   ahead of post-send cleanup and hit spurious 409 conflicts.
3. OIDC ``subject`` and ``email`` claim sanitization and DB-length bounds across
   ``default_profile``, ``OidcClient._verify_id_token``, ``microsoft_profile``,
   ``bankid_profile``, ``apple_profile``, and ``AppleIdentityVerifier.verify``.
4. ``DELETE /api/v1/account/passkeys/{passkey_id}`` clearing passkey-derived
   ``UserSession.mfa_verified_at`` markers (blocking revoked-passkey sessions
   from satisfying mandatory company 2FA even when TOTP is enabled or another
   passkey is later added, while preserving ``password_totp`` sessions) and
   purging pending ``PasskeyChallenge`` rows for the user.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta
from typing import Any

import httpx
import jwt
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.types import Message, Receive, Scope, Send

from myntos.auth import idempotency
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcError, ProviderConfig
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.oidc.apple import apple_profile
from myntos.auth.oidc.providers import bankid_profile, microsoft_profile
from myntos.auth.passkeys import b64url_encode
from myntos.auth.totp import totp_code
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.models import IdempotencyRecord
from tests.conftest import PASSWORD, TEST_ORIGIN, login_with_password, register, write
from tests.test_passkeys_oauth_mcp import (
    _make_assertion,
    _make_es256_attestation,
    _verify_email,
    setup_company,
)


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


# --- 1. BankID ACR LoA downgrade protection -----------------------------------


def test_bankid_high_acr_rejects_substantial_downgrade_and_accepts_high_variants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Configuring BankID HIGH must never accept SUBSTANTIAL via prefix matching."""
    base = {
        "sub": "bankid-sub-high-1",
        "name": "Kari Nordmann",
        "identityscheme": "nobankid-oidc",
    }
    monkeypatch.setenv("BANKID_ACR_VALUES", "urn:grn:authn:no:bankid")
    get_settings.cache_clear()
    try:
        for claim_key in ("acr", "authenticationtype"):
            for downgraded in (
                "urn:grn:authn:no:bankid:substantial",
                "urn:grn:authn:no:bankid:substantial:app",
                "urn:grn:authn:no:bankid:low",
                "urn:grn:authn:no:bankid:unknown",
                "urn:grn:authn:no:vipps",
                "",
                123,
            ):
                with pytest.raises(OidcError, match="does not satisfy"):
                    bankid_profile({**base, claim_key: downgraded})

            for valid_high in (
                "urn:grn:authn:no:bankid",
                "urn:grn:authn:no:bankid:high",
                "urn:grn:authn:no:bankid:central",
                "urn:grn:authn:no:bankid:mobile",
            ):
                profile = bankid_profile({**base, claim_key: valid_high})
                assert profile.subject == "bankid-sub-high-1"

        # Mixed claims where one satisfies HIGH and the other is downgraded must fail.
        with pytest.raises(OidcError, match="does not satisfy"):
            bankid_profile(
                {
                    **base,
                    "acr": "urn:grn:authn:no:bankid",
                    "authenticationtype": "urn:grn:authn:no:bankid:substantial",
                }
            )
    finally:
        get_settings.cache_clear()


def test_bankid_substantial_and_custom_and_multi_acr_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = {
        "sub": "bankid-sub-2",
        "name": "Ola Nordmann",
        "identityscheme": "nobankid-oidc",
    }
    try:
        # Default SUBSTANTIAL accepts SUBSTANTIAL and strictly stronger HIGH,
        # while rejecting LOW or unknown sub-schemes.
        monkeypatch.setenv("BANKID_ACR_VALUES", "urn:grn:authn:no:bankid:substantial")
        get_settings.cache_clear()
        assert (
            bankid_profile({**base, "acr": "urn:grn:authn:no:bankid:substantial"}).subject
            == "bankid-sub-2"
        )
        assert bankid_profile({**base, "acr": "urn:grn:authn:no:bankid"}).subject == "bankid-sub-2"
        assert (
            bankid_profile({**base, "acr": "urn:grn:authn:no:bankid:high"}).subject
            == "bankid-sub-2"
        )
        with pytest.raises(OidcError, match="does not satisfy"):
            bankid_profile({**base, "acr": "urn:grn:authn:no:bankid:substantial:low"})

        # Space-separated OIDC acr_values list.
        monkeypatch.setenv("BANKID_ACR_VALUES", "urn:custom:loa3 urn:custom:loa4")
        get_settings.cache_clear()
        assert bankid_profile({**base, "acr": "urn:custom:loa3"}).subject == "bankid-sub-2"
        assert bankid_profile({**base, "acr": "urn:custom:loa4"}).subject == "bankid-sub-2"
        with pytest.raises(OidcError, match="does not satisfy"):
            bankid_profile({**base, "acr": "urn:custom:loa3:downgrade"})
    finally:
        get_settings.cache_clear()


# --- 2. IdempotencyMiddleware pre-send claim deletion -------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "content_type", "body_chunks"),
    [
        (422, b"application/json", [b'{"detail":"bad"}']),
        (500, b"application/json", [b'{"detail":"boom"}']),
        (200, b"text/event-stream", [b"data: ping\n\n"]),
        (200, b"application/octet-stream", [b"x" * (idempotency.MAX_CACHED_BODY_BYTES + 16)]),
    ],
)
async def test_idempotency_middleware_deletes_claim_before_sending_non_cached_response(
    database_url: str,
    status_code: int,
    content_type: bytes,
    body_chunks: list[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-2xx, SSE, and oversized responses must delete the in-progress lock BEFORE send()."""
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    delete_calls = 0
    real_delete = idempotency._delete_claim

    async def _counting_delete(pending: idempotency.PendingIdempotency) -> None:
        nonlocal delete_calls
        delete_calls += 1
        await real_delete(pending)

    monkeypatch.setattr(idempotency, "_delete_claim", _counting_delete)

    try:
        now = utc_now()
        async with sessions() as db:
            rec = IdempotencyRecord(
                actor_key="user:901",
                company_scope=1,
                method="POST",
                path="/api/v1/companies/1/parties",
                idempotency_key=f"pre-send-delete-{status_code}-{len(body_chunks[0])}",
                request_hash=hashlib.sha256(b"body").hexdigest(),
                state="in_progress",
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            db.add(rec)
            await db.commit()
            rec_id = rec.id

        idempotency._ACTIVE_IN_PROGRESS_IDS.add(rec_id)
        pending = idempotency.PendingIdempotency(record_id=rec_id, sessions=sessions)

        async def inner_app(scope: Scope, receive: Receive, send: Send) -> None:
            del receive
            scope["state"]["idempotency_pending"] = pending
            await send(
                {
                    "type": "http.response.start",
                    "status": status_code,
                    "headers": [(b"content-type", content_type)],
                }
            )
            for idx, chunk in enumerate(body_chunks):
                await send(
                    {
                        "type": "http.response.body",
                        "body": chunk,
                        "more_body": idx < len(body_chunks) - 1,
                    }
                )

        row_present_at_response_start: bool | None = None
        active_flag_at_response_start: bool | None = None

        async def spy_send(message: Message) -> None:
            nonlocal row_present_at_response_start, active_flag_at_response_start
            if message["type"] == "http.response.start":
                active_flag_at_response_start = rec_id in idempotency._ACTIVE_IN_PROGRESS_IDS
                async with sessions() as check_db:
                    row = await check_db.scalar(
                        select(IdempotencyRecord.id).where(IdempotencyRecord.id == rec_id)
                    )
                    row_present_at_response_start = row is not None

        async def dummy_receive() -> Message:
            return {"type": "http.request", "body": b"", "more_body": False}

        mw = idempotency.IdempotencyMiddleware(inner_app)
        scope: Scope = {"type": "http", "method": "POST", "path": "/api/v1/x", "state": {}}
        await mw(scope, dummy_receive, spy_send)

        assert row_present_at_response_start is False
        assert active_flag_at_response_start is False
        assert delete_calls == 1
    finally:
        idempotency._ACTIVE_IN_PROGRESS_IDS.discard(locals().get("rec_id", -1))
        await engine.dispose()


@pytest.mark.asyncio
async def test_idempotency_middleware_keeps_completed_2xx_claim_and_never_deletes_it(
    database_url: str,
) -> None:
    """Normal cacheable 2xx responses complete before send() and are not deleted after."""
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        async with sessions() as db:
            rec = IdempotencyRecord(
                actor_key="user:902",
                company_scope=1,
                method="POST",
                path="/api/v1/companies/1/parties",
                idempotency_key="pre-send-complete-201",
                request_hash=hashlib.sha256(b"body").hexdigest(),
                state="in_progress",
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            db.add(rec)
            await db.commit()
            rec_id = rec.id

        idempotency._ACTIVE_IN_PROGRESS_IDS.add(rec_id)
        pending = idempotency.PendingIdempotency(record_id=rec_id, sessions=sessions)

        async def inner_app(scope: Scope, receive: Receive, send: Send) -> None:
            del receive
            scope["state"]["idempotency_pending"] = pending
            await send(
                {
                    "type": "http.response.start",
                    "status": 201,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": b'{"id":42}', "more_body": False})

        state_at_start: str | None = None

        async def spy_send(message: Message) -> None:
            nonlocal state_at_start
            if message["type"] == "http.response.start":
                async with sessions() as check_db:
                    row = await check_db.get(IdempotencyRecord, rec_id)
                    state_at_start = row.state if row is not None else None

        async def dummy_receive() -> Message:
            return {"type": "http.request", "body": b"", "more_body": False}

        mw = idempotency.IdempotencyMiddleware(inner_app)
        scope: Scope = {"type": "http", "method": "POST", "path": "/api/v1/x", "state": {}}
        await mw(scope, dummy_receive, spy_send)

        assert state_at_start == "completed"
        async with sessions() as verify_db:
            final_row = await verify_db.get(IdempotencyRecord, rec_id)
            assert final_row is not None
            assert final_row.state == "completed"
            assert final_row.response_body == b'{"id":42}'
    finally:
        idempotency._ACTIVE_IN_PROGRESS_IDS.discard(locals().get("rec_id", -1))
        await engine.dispose()


# --- 3. OIDC subject & email sanitization and DB-length bounds ----------------


@pytest.mark.parametrize(
    "bad_sub",
    [
        "",
        "   ",
        "a" * 256,
        "sub\x00with-nul",
        "sub\nwith-newline",
        "sub\x85with-c1",
        "sub\u2028with-ls",
    ],
)
def test_oidc_profile_extractors_reject_malformed_or_overlong_subjects(bad_sub: str) -> None:
    with pytest.raises(OidcError, match="usable 'sub'"):
        oidc_client_mod.default_profile({"sub": bad_sub, "email": "kari@example.no"})
    with pytest.raises(OidcError, match="usable 'sub'"):
        microsoft_profile({"sub": bad_sub, "email": "kari@example.no"})
    with pytest.raises(OidcError, match="usable 'sub'"):
        bankid_profile({"sub": bad_sub, "name": "Kari Nordmann"})
    with pytest.raises(OidcError, match="usable 'sub'"):
        apple_profile({"sub": bad_sub, "email": "kari@example.no"})


@pytest.mark.parametrize(
    "bad_email",
    [
        "@",
        "no-at-sign",
        "user@nodot",
        "user@.example.no",
        "user@example.no.",
        "user@ex..ample.no",
        "a@b@example.no",
        "user with space@example.no",
        "user\x00@example.no",
        "user\r\n@example.no",
        "user@released.invalid",
        "user@erased.invalid",
        "a" * 65 + "@example.no",
        "u@" + ("a" * 251) + ".no",
        "u@" + ("a" * 316) + ".no",
    ],
)
def test_oidc_profile_extractors_reject_malformed_or_invalid_emails(bad_email: str) -> None:
    with pytest.raises(OidcError):
        oidc_client_mod.default_profile({"sub": "sub-1", "email": bad_email})
    with pytest.raises(OidcError):
        microsoft_profile({"sub": "sub-1", "email": bad_email})

    # Microsoft falls back from malformed ``email`` to valid ``preferred_username``
    # without inheriting ``xms_edov``.
    fallback = microsoft_profile(
        {
            "sub": "sub-1",
            "email": bad_email,
            "preferred_username": "kari@firma.no",
            "xms_edov": True,
        }
    )
    assert fallback.email == "kari@firma.no"
    assert fallback.email_verified is False

    # Apple drops invalid email claims cleanly without crashing or claiming verified.
    apple = apple_profile({"sub": "apple-sub-1", "email": bad_email, "email_verified": True})
    assert apple.email is None
    assert apple.email_verified is False


@pytest.mark.asyncio
async def test_verify_id_token_and_apple_verifier_enforce_subject_and_email_hygiene(
    rsa_key: rsa.RSAPrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    jwk["kid"] = "k-pass9"
    jwk["use"] = "sig"
    jwk["alg"] = "RS256"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/jwks") or req.url.path.endswith("/keys"):
            return httpx.Response(200, json={"keys": [jwk]})
        return httpx.Response(
            200,
            json={
                "issuer": "https://idp.example.no",
                "authorization_endpoint": "https://idp.example.no/authorize",
                "token_endpoint": "https://idp.example.no/token",
                "jwks_uri": "https://idp.example.no/jwks",
            },
        )

    monkeypatch.setattr(
        oidc_client_mod,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )

    now = int(utc_now().timestamp())
    oidc = OidcClient(
        ProviderConfig(
            code="google",
            label="Google",
            scope="openid email",
            client_id="cid-pass9",
            client_secret="csec-pass9",
            redirect_uri="https://api.myntos.no/api/v1/auth/google/callback",
            well_known_url="https://idp.example.no/.well-known/openid-configuration",
        )
    )
    overlong_sub_token = jwt.encode(
        {
            "iss": "https://idp.example.no",
            "aud": "cid-pass9",
            "sub": "s" * 256,
            "nonce": "nonce-pass9",
            "iat": now,
            "exp": now + 300,
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k-pass9"},
    )
    with pytest.raises(OidcError, match="usable 'sub'"):
        await oidc._verify_id_token(overlong_sub_token, nonce="nonce-pass9")

    raw_nonce = "apple-raw-nonce-pass9"
    hashed_nonce = hashlib.sha256(raw_nonce.encode("utf-8")).hexdigest()
    verifier = AppleIdentityVerifier(audience="no.myntos.app")

    nul_sub_apple = jwt.encode(
        {
            "iss": "https://appleid.apple.com",
            "aud": "no.myntos.app",
            "sub": "apple\x00sub",
            "nonce": hashed_nonce,
            "iat": now,
            "exp": now + 300,
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k-pass9"},
    )
    with pytest.raises(OidcError, match="usable 'sub'"):
        await verifier.verify(identity_token=nul_sub_apple, raw_nonce=raw_nonce)

    bad_email_apple = jwt.encode(
        {
            "iss": "https://appleid.apple.com",
            "aud": "no.myntos.app",
            "sub": "apple-clean-sub",
            "email": "attacker@released.invalid",
            "email_verified": "true",
            "nonce": hashed_nonce,
            "iat": now,
            "exp": now + 300,
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k-pass9"},
    )
    profile = await verifier.verify(identity_token=bad_email_apple, raw_nonce=raw_nonce)
    assert profile.subject == "apple-clean-sub"
    assert profile.email is None
    assert profile.email_verified is False


# --- 4. Passkey revocation clears passkey-derived mfa_verified_at & challenges -


def _build_attestation_payload(
    *,
    private_key: ec.EllipticCurvePrivateKey,
    rp_id: str,
    challenge: str,
    origin: str,
) -> tuple[str, str, str]:
    cred_id = secrets.token_bytes(24)
    att_obj = _make_es256_attestation(
        private_key=private_key, rp_id=rp_id, credential_id=cred_id, sign_count=0
    )
    client_data = json.dumps(
        {"type": "webauthn.create", "challenge": challenge, "origin": origin}
    ).encode("utf-8")
    return b64url_encode(cred_id), b64url_encode(client_data), b64url_encode(att_obj)


def _register_passkey(
    session_client: TestClient,
    *,
    password: str = PASSWORD,
    totp_code_value: str | None = None,
    device_name: str = "Pass9 Key",
) -> tuple[int, ec.EllipticCurvePrivateKey, str]:
    body: dict[str, Any] = {"password": password}
    if totp_code_value is not None:
        body["totp_code"] = totp_code_value
    begin = write(
        session_client,
        "POST",
        "/api/v1/account/passkeys/register/begin",
        json=body,
    )
    assert begin.status_code == 200, begin.text
    opts = begin.json()
    priv = ec.generate_private_key(ec.SECP256R1())
    cred_b64, cd_b64, att_b64 = _build_attestation_payload(
        private_key=priv,
        rp_id=opts["rp"]["id"],
        challenge=opts["challenge"],
        origin=TEST_ORIGIN,
    )
    finish = write(
        session_client,
        "POST",
        "/api/v1/account/passkeys/register/finish",
        json={
            "credential_id": cred_b64,
            "client_data_json": cd_b64,
            "attestation_object": att_b64,
            "device_name": device_name,
        },
    )
    assert finish.status_code == 201, finish.text
    return int(finish.json()["id"]), priv, cred_b64


def test_passkey_revocation_clears_passkey_mfa_and_purges_challenges_while_preserving_totp_session(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking a passkey must clear passkey-session mfa_verified_at and pending challenges."""
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    try:
        reg = register(client, email="pk-revoke-totp@example.no", full_name="Passkey Totp")
        _verify_email(client, email="pk-revoke-totp@example.no")
        user_id = int(reg["user"]["id"])
        company_id = setup_company(client)

        # Enable TOTP on the account so has_totp stays True after passkey revocation.
        setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
        assert setup.status_code == 200, setup.text
        secret = setup.json()["secret"]
        confirm = write(
            client,
            "POST",
            "/api/v1/account/totp/confirm",
            json={"code": totp_code(secret)},
        )
        assert confirm.status_code == 200, confirm.text

        # Require mandatory 2FA on the company.
        pol = write(
            client,
            "PUT",
            f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy",
            json={"require_2fa_all": True, "require_2fa_accountants": True},
        )
        assert pol.status_code == 200, pol.text

        # Open a separate password_totp session (must remain MFA-verified after passkey revoke).
        totp_client = TestClient(client.app, base_url=TEST_ORIGIN)
        step1 = write(
            totp_client,
            "POST",
            "/api/v1/auth/login",
            json={"email": "pk-revoke-totp@example.no", "password": PASSWORD},
        )
        assert step1.status_code == 200 and step1.json()["totp_required"] is True
        recovery_codes = confirm.json()["recovery_codes"]
        step2 = write(
            totp_client,
            "POST",
            "/api/v1/auth/login/totp",
            json={"challenge_token": step1.json()["challenge_token"], "code": recovery_codes[0]},
        )
        assert step2.status_code == 200, step2.text

        # Register a passkey using a fresh recovery code.
        passkey_id, priv, cred_b64 = _register_passkey(
            totp_client,
            totp_code_value=recovery_codes[1],
            device_name="YubiKey 5",
        )

        # Open a passkey-authenticated session.
        pk_client = TestClient(client.app, base_url=TEST_ORIGIN)
        lb = pk_client.post(
            "/api/v1/auth/passkeys/login/begin",
            json={},
            headers={"Origin": TEST_ORIGIN},
        ).json()
        cd_l, ad_l, sig_l = _make_assertion(
            private_key=priv,
            rp_id=lb["rpId"],
            challenge=lb["challenge"],
            origin=TEST_ORIGIN,
            sign_count=1,
        )
        lf = pk_client.post(
            "/api/v1/auth/passkeys/login/finish",
            json={
                "credential_id": cred_b64,
                "client_data_json": cd_l,
                "authenticator_data": ad_l,
                "signature": sig_l,
            },
            headers={"Origin": TEST_ORIGIN},
        )
        assert lf.status_code == 200, lf.text

        # Both sessions can currently read the 2FA-enforced company.
        assert pk_client.get(f"/api/v1/companies/{company_id}/parties").status_code == 200
        assert totp_client.get(f"/api/v1/companies/{company_id}/parties").status_code == 200

        # Start an in-flight second passkey registration challenge before revoking.
        pending_reg = write(
            totp_client,
            "POST",
            "/api/v1/account/passkeys/register/begin",
            json={"password": PASSWORD, "totp_code": recovery_codes[2]},
        )
        assert pending_reg.status_code == 200, pending_reg.text
        pending_opts = pending_reg.json()

        # Revoke the passkey from the passkey session itself.
        revoked = write(pk_client, "DELETE", f"/api/v1/account/passkeys/{passkey_id}")
        assert revoked.status_code == 204, revoked.text

        # 1. Even though TOTP is still active on the account, the passkey session
        # lost its passkey-derived mfa_verified_at and is now refused 403.
        blocked = pk_client.get(f"/api/v1/companies/{company_id}/parties")
        assert blocked.status_code == 403, blocked.text
        assert blocked.json()["code"] == "two_factor_required"

        # 2. The password_totp session keeps its TOTP-derived MFA verification.
        assert totp_client.get(f"/api/v1/companies/{company_id}/parties").status_code == 200

        # 3. The pending PasskeyChallenge was purged and can no longer be redeemed.
        priv2 = ec.generate_private_key(ec.SECP256R1())
        cred2_b64, cd2_b64, att2_b64 = _build_attestation_payload(
            private_key=priv2,
            rp_id=pending_opts["rp"]["id"],
            challenge=pending_opts["challenge"],
            origin=TEST_ORIGIN,
        )
        stale_fin = write(
            totp_client,
            "POST",
            "/api/v1/account/passkeys/register/finish",
            json={
                "credential_id": cred2_b64,
                "client_data_json": cd2_b64,
                "attestation_object": att2_b64,
                "device_name": "Stale Key",
            },
        )
        assert stale_fin.status_code == 400, stale_fin.text
        assert stale_fin.json()["code"] == "passkey_challenge"

        engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
        try:
            with engine.connect() as conn:
                remaining_challenges = conn.execute(
                    sa.text("SELECT count(*) FROM passkey_challenge WHERE user_id = :uid"),
                    {"uid": user_id},
                ).scalar_one()
                assert remaining_challenges == 0
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()


def test_passkey_revocation_without_totp_prevents_stale_password_session_mfa_resurrection(
    client: TestClient,
) -> None:
    """Revoking a passkey clears enrollment-stamped mfa_verified_at on password sessions."""
    register(client, email="pk-resurrect@example.no", full_name="Passkey Resurrect")
    _verify_email(client, email="pk-resurrect@example.no")
    company_id = setup_company(client)
    pol = write(
        client,
        "PUT",
        f"/api/v1/companies/{company_id}/sikkerhet/2fa-policy",
        json={"require_2fa_all": True, "require_2fa_accountants": True},
    )
    assert pol.status_code == 200, pol.text

    # Session A (password-only) registers Passkey #1 -> Session A gets mfa_verified_at.
    pk1_id, _priv1, _cred1 = _register_passkey(client, device_name="Old Laptop")
    assert client.get(f"/api/v1/companies/{company_id}/parties").status_code == 200

    # Revoke Passkey #1 from Session A -> clears Session A's passkey-derived mfa_verified_at.
    assert write(client, "DELETE", f"/api/v1/account/passkeys/{pk1_id}").status_code == 204

    # Session B (fresh login on a new trusted device) registers Passkey #2.
    other = TestClient(client.app, base_url=TEST_ORIGIN)
    login_with_password(other, email="pk-resurrect@example.no", password=PASSWORD)
    _pk2_id, _priv2, _cred2 = _register_passkey(other, device_name="New Laptop")
    assert other.get(f"/api/v1/companies/{company_id}/parties").status_code == 200

    # Old password Session A must NOT silently regain 2FA compliance via stale mfa_verified_at.
    res = client.get(f"/api/v1/companies/{company_id}/parties")
    assert res.status_code == 403, res.text
    assert res.json()["code"] == "two_factor_required"
