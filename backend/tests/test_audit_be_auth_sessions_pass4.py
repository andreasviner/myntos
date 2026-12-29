"""Pass 4 deep-audit regression tests for ``be-auth-sessions``.

Covers:
1. ``idempotency.claim_or_replay`` conditional stale-lock ``DELETE`` never wipes
   a concurrently completed record or renewed heartbeat lock (prevents double
   execution of writes).
2. ``oidc_callback._finish_link`` re-verifies live initiating ``UserSession``
   and active ``User`` directly from DB *after* external OIDC ``exchange_code``
   so a mid-flight session revocation or account deactivation cannot link a
   provider or mint a rotated BankID session cookie.
3. ``passkeys.finish_login`` reloads & locks ``User`` (``with_for_update`` +
   ``populate_existing``) before locking ``PasskeyCredential`` (eliminating
   AB-BA lock-order inversion against BankID switches and catching mid-flight
   account deactivation/deletion).
4. ``AppleIdentityVerifier.verify`` rejects whitespace-only ``kid`` headers
   before fetching Apple's JWKS or consuming the forced-refresh cooldown.
5. Soft-deleted users (``deleted_at IS NOT NULL`` even if ``is_active=True``)
   are rejected across password login, TOTP step-2 login, native Apple login,
   and OIDC web login callbacks.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import struct
from datetime import timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.v1 import auth as auth_endpoints
from myntos.auth import idempotency, passkeys
from myntos.auth.oidc import AppleIdentityVerifier, OidcClient, OidcError, OidcProfile
from myntos.auth.oidc import client as oidc_client_mod
from myntos.auth.passkey_models import PasskeyCredential
from myntos.auth.totp import totp_code
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import AccountDisabledError, IdempotencyInProgressError
from myntos.domain.identity.models import IdempotencyRecord, User
from tests.conftest import PASSWORD, TEST_ORIGIN, RecordingMailer, register, write
from tests.test_auth_bankid import (
    KARI_BANKID,
    StubBroker,
    broker,  # noqa: F401 - pytest fixture
    keys,  # noqa: F401 - pytest fixture
)
from tests.test_mobile_oauth import StubMobileProvider, _rsa_keypair, _sign_apple_jwt

# --- 1. Idempotency stale-lock conditional delete race -------------------------


@pytest.mark.asyncio
async def test_idempotency_stale_lock_delete_does_not_wipe_concurrently_completed_row(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If a stale ``in_progress`` lock completes before cleanup, replay it instead of rerunning."""
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        path = "/api/v1/companies/1/parties"
        body = b'{"name":"Stale Race AS"}'
        req_hash = hashlib.sha256(f"POST\n{path}\n\n".encode() + body).hexdigest()

        async with sessions() as db:
            rec = IdempotencyRecord(
                actor_key="user:777",
                company_scope=1,
                method="POST",
                path=path,
                idempotency_key="stale-complete-race-1",
                request_hash=req_hash,
                state="in_progress",
                created_at=now - idempotency.STALE_LOCK_AFTER - timedelta(minutes=2),
                expires_at=now + timedelta(hours=23),
            )
            db.add(rec)
            await db.commit()
            rec_id = rec.id

        # Simulate the original slow worker completing the row right after the
        # challenger's first SELECT observes it as stale ``in_progress``.
        db_file_path = database_url.removeprefix("sqlite+aiosqlite:///")
        orig_scalar = AsyncSession.scalar
        completed_once = False

        async def _scalar_with_race(
            self: AsyncSession, stmt: Any, *args: Any, **kwargs: Any
        ) -> Any:
            nonlocal completed_once
            result = await orig_scalar(self, stmt, *args, **kwargs)
            if (
                not completed_once
                and isinstance(result, IdempotencyRecord)
                and result.id == rec_id
                and result.state == "in_progress"
            ):
                completed_once = True
                with sqlite3.connect(db_file_path) as conn:
                    conn.execute(
                        "UPDATE idempotency_record "
                        "SET state = 'completed', status_code = 201, "
                        "content_type = 'application/json', response_body = ? "
                        "WHERE id = ?",
                        (b'{"id":42,"name":"Stale Race AS"}', rec_id),
                    )
                    conn.commit()
            return result

        monkeypatch.setattr(AsyncSession, "scalar", _scalar_with_race)

        from myntos.api.v1.saft_innlesing import get_import_sessions

        app = cast(Any, client.app)
        prev = app.dependency_overrides.get(get_import_sessions)
        app.dependency_overrides[get_import_sessions] = lambda: sessions
        try:
            sent = False

            async def _receive() -> dict[str, Any]:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.request", "body": b"", "more_body": False}

            req = Request(
                {
                    "type": "http",
                    "app": app,
                    "method": "POST",
                    "path": path,
                    "query_string": b"",
                    "headers": [
                        (b"idempotency-key", b"stale-complete-race-1"),
                        (b"content-type", b"application/json"),
                    ],
                },
                _receive,
            )
            with pytest.raises(idempotency.IdempotencyReplayedError) as replayed:
                await idempotency.claim_or_replay(req, actor_key="user:777", company_scope=1)
            assert replayed.value.status_code == 201
            assert replayed.value.body == b'{"id":42,"name":"Stale Race AS"}'
        finally:
            if prev is None:
                app.dependency_overrides.pop(get_import_sessions, None)
            else:
                app.dependency_overrides[get_import_sessions] = prev
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_idempotency_stale_lock_delete_respects_concurrent_heartbeat_renewal(
    client: TestClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If an ``in_progress`` lock renews its heartbeat before cleanup, return 409 in_progress."""
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        now = utc_now()
        path = "/api/v1/companies/1/parties"
        body = b'{"name":"Heartbeat Race AS"}'
        req_hash = hashlib.sha256(f"POST\n{path}\n\n".encode() + body).hexdigest()

        async with sessions() as db:
            rec = IdempotencyRecord(
                actor_key="user:778",
                company_scope=1,
                method="POST",
                path=path,
                idempotency_key="stale-hb-race-1",
                request_hash=req_hash,
                state="in_progress",
                created_at=now - idempotency.STALE_LOCK_AFTER - timedelta(minutes=2),
                expires_at=now + timedelta(hours=23),
            )
            db.add(rec)
            await db.commit()
            rec_id = rec.id

        db_file_path = database_url.removeprefix("sqlite+aiosqlite:///")
        orig_scalar = AsyncSession.scalar
        renewed_once = False

        async def _scalar_with_hb(self: AsyncSession, stmt: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal renewed_once
            result = await orig_scalar(self, stmt, *args, **kwargs)
            if (
                not renewed_once
                and isinstance(result, IdempotencyRecord)
                and result.id == rec_id
                and result.state == "in_progress"
            ):
                renewed_once = True
                fresh_ts = utc_now().replace(tzinfo=None).isoformat(" ")
                with sqlite3.connect(db_file_path) as conn:
                    conn.execute(
                        "UPDATE idempotency_record SET created_at = ? WHERE id = ?",
                        (fresh_ts, rec_id),
                    )
                    conn.commit()
            return result

        monkeypatch.setattr(AsyncSession, "scalar", _scalar_with_hb)

        from myntos.api.v1.saft_innlesing import get_import_sessions

        app = cast(Any, client.app)
        prev = app.dependency_overrides.get(get_import_sessions)
        app.dependency_overrides[get_import_sessions] = lambda: sessions
        try:
            sent = False

            async def _receive() -> dict[str, Any]:
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.request", "body": b"", "more_body": False}

            req = Request(
                {
                    "type": "http",
                    "app": app,
                    "method": "POST",
                    "path": path,
                    "query_string": b"",
                    "headers": [
                        (b"idempotency-key", b"stale-hb-race-1"),
                        (b"content-type", b"application/json"),
                    ],
                },
                _receive,
            )
            with pytest.raises(IdempotencyInProgressError):
                await idempotency.claim_or_replay(req, actor_key="user:778", company_scope=1)
        finally:
            if prev is None:
                app.dependency_overrides.pop(get_import_sessions, None)
            else:
                app.dependency_overrides[get_import_sessions] = prev
    finally:
        await engine.dispose()


# --- 2. _finish_link re-verifies session & user AFTER OIDC token exchange ------


def test_bankid_link_callback_rejects_session_revoked_during_token_exchange(
    client: TestClient,
    database_url: str,
    broker: StubBroker,  # noqa: F811 - pytest fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the initiating session while BankID token exchange runs blocks the switch."""
    register(client, "bankid-midflight-rev@example.no")
    start = write(client, "POST", "/api/v1/auth/bankid/link", json={"password": PASSWORD})
    assert start.status_code == 200, start.text
    auth_url = start.json()["authorization_url"]
    params = broker.login(auth_url, KARI_BANKID)

    # Hook broker's token endpoint to revoke all user sessions mid-exchange.
    db_file_path = database_url.removeprefix("sqlite+aiosqlite:///")
    orig_handle = broker.handle
    triggered = 0

    def _revoke_then_handle(req: httpx.Request) -> httpx.Response:
        nonlocal triggered
        if req.url.path.endswith("/token"):
            triggered += 1
            with sqlite3.connect(db_file_path) as conn:
                conn.execute(
                    "UPDATE user_session SET revoked_at = ?",
                    (utc_now().replace(tzinfo=None).isoformat(" "),),
                )
                conn.commit()
        return orig_handle(req)

    monkeypatch.setattr(broker, "handle", _revoke_then_handle)
    done = client.get(
        "/api/v1/auth/bankid/callback",
        params=params,
        follow_redirects=False,
    )

    assert triggered == 1
    assert done.status_code == 303
    assert parse_qs(urlparse(done.headers["location"]).query).get("error") == [
        "kobling_annen_konto"
    ]
    # Must NOT have issued a fresh rotated BankID session cookie.
    set_cookies = done.headers.get_list("set-cookie")
    session_cookie_name = get_settings().session_cookie_name
    assert not any(c.startswith(f"{session_cookie_name}=") for c in set_cookies)
    with sqlite3.connect(db_file_path) as conn:
        linked = conn.execute("SELECT COUNT(*) FROM user_identity").fetchone()[0]
    assert linked == 0


def test_bankid_link_callback_rejects_user_deactivated_during_token_exchange(
    client: TestClient,
    database_url: str,
    broker: StubBroker,  # noqa: F811 - pytest fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deactivating the user while BankID token exchange runs blocks linking & cookie rotation."""
    register(client, "bankid-midflight-dis@example.no")
    start = write(client, "POST", "/api/v1/auth/bankid/link", json={"password": PASSWORD})
    assert start.status_code == 200, start.text
    auth_url = start.json()["authorization_url"]
    params = broker.login(auth_url, KARI_BANKID)

    db_file_path = database_url.removeprefix("sqlite+aiosqlite:///")
    orig_handle = broker.handle
    triggered = 0

    def _deactivate_then_handle(req: httpx.Request) -> httpx.Response:
        nonlocal triggered
        if req.url.path.endswith("/token"):
            triggered += 1
            with sqlite3.connect(db_file_path) as conn:
                conn.execute(
                    "UPDATE app_user SET is_active = 0 WHERE email = ?",
                    ("bankid-midflight-dis@example.no",),
                )
                conn.commit()
        return orig_handle(req)

    monkeypatch.setattr(broker, "handle", _deactivate_then_handle)
    done = client.get(
        "/api/v1/auth/bankid/callback",
        params=params,
        follow_redirects=False,
    )

    assert triggered == 1
    assert done.status_code == 303
    assert parse_qs(urlparse(done.headers["location"]).query).get("error") == [
        "kobling_annen_konto"
    ]
    session_cookie_name = get_settings().session_cookie_name
    assert not any(
        c.startswith(f"{session_cookie_name}=") for c in done.headers.get_list("set-cookie")
    )
    with sqlite3.connect(db_file_path) as conn:
        linked = conn.execute("SELECT COUNT(*) FROM user_identity").fetchone()[0]
    assert linked == 0


# --- 3. passkeys.finish_login reloads fresh User state under FOR UPDATE --------


@pytest.mark.asyncio
async def test_passkey_finish_login_catches_midflight_user_deactivation_with_fresh_reload(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even when ``User`` is already in the ORM identity map, ``finish_login`` reloads it fresh."""
    register(client, "pk-p4-reload@example.no")
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    try:
        priv_key = ec.generate_private_key(ec.SECP256R1())
        pub_pem = (
            priv_key.public_key()
            .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
            .decode("ascii")
        )
        cred_id = passkeys.b64url_encode(b"p4-reload-cred-id-123456")

        async with sf() as setup_db:
            user = await setup_db.scalar(
                select(User).where(User.email == "pk-p4-reload@example.no")
            )
            assert user is not None
            user_id = user.id
            setup_db.add(
                PasskeyCredential(
                    user_id=user_id,
                    credential_id=cred_id,
                    public_key_pem=pub_pem,
                    algorithm=-7,
                    sign_count=0,
                    device_name="Reload Key",
                )
            )
            await setup_db.commit()
            opts = await passkeys.begin_login(setup_db, rp_id="app.example")
            await setup_db.commit()

        rp_hash = hashlib.sha256(opts.rp_id.encode("utf-8")).digest()
        auth_data = rp_hash + bytes([0x05]) + struct.pack(">I", 1)
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": opts.challenge,
                "origin": "https://app.example",
                "crossOrigin": False,
            }
        ).encode("utf-8")
        sig = priv_key.sign(
            auth_data + hashlib.sha256(client_data).digest(),
            ec.ECDSA(hashes.SHA256()),
        )

        db_file_path = database_url.removeprefix("sqlite+aiosqlite:///")
        orig_verify = passkeys.verify_webauthn_signature

        def _verify_and_disable(**kwargs: Any) -> bool:
            ok = orig_verify(**kwargs)
            assert ok is True
            with sqlite3.connect(db_file_path) as conn:
                conn.execute("UPDATE app_user SET is_active = 0 WHERE id = ?", (user_id,))
                conn.commit()
            return ok

        monkeypatch.setattr(passkeys, "verify_webauthn_signature", _verify_and_disable)

        async with sf() as login_db:
            # Pre-hydrate User into login_db's identity map as is_active=True
            # so a plain db.get(User, user_id) would have returned stale state!
            preloaded = await login_db.get(User, user_id)
            assert preloaded is not None and preloaded.is_active is True

            with pytest.raises(AccountDisabledError):
                await passkeys.finish_login(
                    login_db,
                    credential_id=cred_id,
                    client_data_json_b64=passkeys.b64url_encode(client_data),
                    authenticator_data_b64=passkeys.b64url_encode(auth_data),
                    signature_b64=passkeys.b64url_encode(sig),
                    allowed_origins=frozenset({"https://app.example"}),
                )
    finally:
        await engine.dispose()


# --- 4. AppleIdentityVerifier rejects blank/whitespace kid before JWKS fetch ---


@pytest.mark.asyncio
async def test_apple_verifier_rejects_whitespace_kid_without_fetching_jwks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whitespace-only ``kid`` headers fail immediately without hitting Apple's JWKS endpoint."""
    network_calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        return httpx.Response(500)

    monkeypatch.setattr(
        oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    for bad_kid in ("", "   ", "\t\n"):
        token = jwt.encode(
            {
                "sub": "apple-sub",
                "iss": "https://appleid.apple.com",
                "aud": "no.myntos.app",
                "exp": 9999999999,
                "iat": 1,
                "nonce": hashlib.sha256(b"raw-nonce-value-1234").hexdigest(),
            },
            "test-hmac-key-with-at-least-32-bytes",
            algorithm="HS256",
            headers={"kid": bad_kid},
        )
        with pytest.raises(OidcError, match="no key id"):
            await verifier.verify(identity_token=token, raw_nonce="raw-nonce-value-1234")
    assert network_calls == 0


# --- 5. Soft-deleted user rejected across login, TOTP, Apple native, and OIDC --


def test_soft_deleted_user_rejected_across_password_totp_apple_and_oidc_logins(
    client: TestClient,
    database_url: str,
    outbox: RecordingMailer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A user with ``deleted_at`` set (even if ``is_active=True``) cannot log in anywhere."""
    monkeypatch.setenv("TOTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()

    private_key, jwks = _rsa_keypair()
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=jwks))
    monkeypatch.setattr(oidc_client_mod, "_http", lambda: httpx.AsyncClient(transport=transport))

    verifier = AppleIdentityVerifier(audience="no.myntos.app")
    stub = StubMobileProvider(code="google")
    stub.profile = OidcProfile(
        subject="google-softdel-sub",
        email="softdel-login@example.no",
        email_verified=True,
        full_name="Soft Del Login",
    )
    app = cast(Any, client.app)
    app.dependency_overrides[auth_endpoints._apple_verifier] = lambda: verifier
    app.dependency_overrides[auth_endpoints._client_for] = lambda: cast(OidcClient, stub)
    try:
        register(client, email="softdel-login@example.no", password=PASSWORD, full_name="Soft Del")
        verify_token = outbox.sent[-1].text.split("#token=", maxsplit=1)[1].split()[0]
        assert (
            write(
                client, "POST", "/api/v1/auth/email/verify", json={"token": verify_token}
            ).status_code
            == 204
        )
        setup = write(client, "POST", "/api/v1/account/totp/setup", json={"password": PASSWORD})
        assert setup.status_code == 200, setup.text
        secret = setup.json()["secret"]
        confirm = write(
            client, "POST", "/api/v1/account/totp/confirm", json={"code": totp_code(secret)}
        )
        assert confirm.status_code == 200, confirm.text
        recovery_code = confirm.json()["recovery_codes"][0]

        # Start a valid TOTP challenge BEFORE soft-delete so we can test step-2 rejection too.
        anon = TestClient(client.app, base_url=TEST_ORIGIN)
        step1 = anon.post(
            "/api/v1/auth/login",
            json={"email": "softdel-login@example.no", "password": PASSWORD},
        )
        assert step1.status_code == 200 and step1.json()["totp_required"] is True
        challenge_token = step1.json()["challenge_token"]

        # Start an OIDC web flow BEFORE soft-delete.
        start_oidc = anon.get("/api/v1/auth/google/start", follow_redirects=False)
        assert start_oidc.status_code == 303
        oidc_state = parse_qs(urlparse(start_oidc.headers["location"]).query)["state"][0]

        # Mark user soft-deleted while leaving is_active = 1.
        engine = sa.create_engine(database_url.replace("+aiosqlite", ""))
        try:
            with engine.begin() as conn:
                conn.execute(
                    sa.text("UPDATE app_user SET deleted_at = :now WHERE email = :e"),
                    {"now": utc_now(), "e": "softdel-login@example.no"},
                )
        finally:
            engine.dispose()

        # 1. Password login must fail 403 account_disabled (no new challenge or session).
        sent_before = len(outbox.sent)
        pw_res = anon.post(
            "/api/v1/auth/login",
            json={"email": "softdel-login@example.no", "password": PASSWORD},
        )
        assert pw_res.status_code == 403, pw_res.text
        assert pw_res.json()["code"] == "account_disabled"
        assert len(outbox.sent) == sent_before

        # 2. Step-2 TOTP login must fail 403 account_disabled.
        totp_res = anon.post(
            "/api/v1/auth/login/totp",
            json={"challenge_token": challenge_token, "code": recovery_code},
        )
        assert totp_res.status_code == 403, totp_res.text
        assert totp_res.json()["code"] == "account_disabled"

        # 3. Native Apple sign-in must fail 403 account_disabled.
        raw_nonce = secrets.token_urlsafe(32)
        apple_jwt = _sign_apple_jwt(
            private_key,
            sub="001234.softdel-apple.8888",
            raw_nonce=raw_nonce,
            email="softdel-login@example.no",
            email_verified="true",
        )
        apple_res = anon.post(
            "/api/v1/auth/apple/native",
            json={"identity_token": apple_jwt, "raw_nonce": raw_nonce, "issue_bearer_token": True},
        )
        assert apple_res.status_code == 403, apple_res.text
        assert apple_res.json()["code"] == "account_disabled"

        # 4. OIDC web callback must redirect with ?error=account_disabled and set no session cookie.
        oidc_res = anon.get(
            "/api/v1/auth/google/callback",
            params={"code": "ok-code", "state": oidc_state},
            follow_redirects=False,
        )
        assert oidc_res.status_code == 303
        assert parse_qs(urlparse(oidc_res.headers["location"]).query).get("error") == [
            "account_disabled"
        ]
        session_cookie_name = get_settings().session_cookie_name
        assert not any(
            c.startswith(f"{session_cookie_name}=") for c in oidc_res.headers.get_list("set-cookie")
        )
    finally:
        app.dependency_overrides.pop(auth_endpoints._apple_verifier, None)
        app.dependency_overrides.pop(auth_endpoints._client_for, None)
        get_settings.cache_clear()
