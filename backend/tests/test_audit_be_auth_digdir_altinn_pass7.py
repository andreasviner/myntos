"""Pass 7 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import saft_innlesing, skatt_helpers
from myntos.api.v1 import skatt as skatt_api
from myntos.api.v1.skatt_helpers import _MOBILE_PENDING
from myntos.auth.idporten import client as idp_client_mod
from myntos.auth.idporten.client import (
    GovernmentLogin,
    IdPortenAssuranceLevelError,
    IdPortenClient,
    IdPortenError,
)
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.models import (
    GovernmentLoginAttempt,
    UserGovernmentIdentity,
    UserSession,
)
from tests.conftest import PASSWORD, register

PID = "08866995401"
VAULT_KEY = Fernet.generate_key().decode()
IDPORTEN_ISSUER = "https://test.idporten.no"
IDPORTEN_CLIENT_ID = "cid-pass7"


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = cast(FastAPI, client.app)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[
        saft_innlesing.get_import_sessions
    ]()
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


# --- 1. Real IdPortenClient low-ACR rejection -> for_lav_sikkerhet & WARNING ---------


def test_real_idporten_client_low_acr_redirects_for_lav_sikkerhet_without_error_log(
    client: TestClient,
    rsa_key: rsa.RSAPrivateKey,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """MinID (loa-substantial) through real IdPortenClient yields for_lav_sikkerhet, not ERROR."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    monkeypatch.setenv("IDPORTEN_ACR_VALUES", "idporten-loa-high")
    get_settings.cache_clear()

    seen_nonce: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": IDPORTEN_ISSUER,
                    "authorization_endpoint": f"{IDPORTEN_ISSUER}/authorize",
                    "token_endpoint": f"{IDPORTEN_ISSUER}/token",
                    "jwks_uri": f"{IDPORTEN_ISSUER}/jwks.json",
                },
            )
        if path.endswith("jwks.json"):
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
            jwk["kid"] = "k-pass7"
            jwk["alg"] = "RS256"
            return httpx.Response(200, json={"keys": [jwk]})
        if path.endswith("/token"):
            now = datetime.now(UTC)
            id_token = jwt.encode(
                {
                    "iss": IDPORTEN_ISSUER,
                    "aud": IDPORTEN_CLIENT_ID,
                    "sub": "sub-low-acr",
                    "pid": PID,
                    "acr": "idporten-loa-substantial",
                    "nonce": seen_nonce["nonce"],
                    "iat": int(now.timestamp()),
                    "exp": int((now + timedelta(minutes=5)).timestamp()),
                },
                rsa_key,
                algorithm="RS256",
                headers={"kid": "k-pass7"},
            )
            return httpx.Response(
                200,
                json={
                    "access_token": "low-acr-token",
                    "id_token": id_token,
                    "expires_in": 1800,
                },
            )
        raise AssertionError(f"unexpected request to {request.url}")

    real_idp = IdPortenClient(
        client_id=IDPORTEN_CLIENT_ID,
        redirect_uri="https://api.example/api/v1/skatt/idporten/callback",
        well_known_url=f"{IDPORTEN_ISSUER}/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="secret",
    )
    monkeypatch.setattr(
        idp_client_mod,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", lambda: real_idp)

    try:
        reg = register(client, "low-acr-real-pass7@example.no")
        uid = int(reg["user"]["id"])

        start = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        assert start.status_code == 303
        params = dict(httpx.URL(str(start.headers["location"])).params)
        state = params["state"]
        seen_nonce["nonce"] = params["nonce"]

        with caplog.at_level(logging.WARNING, logger="myntos.api.v1.skatt"):
            cb = client.get(
                f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
                follow_redirects=False,
            )

        assert cb.status_code == 303
        assert str(cb.headers["location"]).endswith("error=for_lav_sikkerhet")
        assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
        assert any(r.levelno == logging.WARNING for r in caplog.records)

        status_body = client.get("/api/v1/skatt/status").json()
        assert status_body["logged_in"] is False
        assert status_body["linked"] is False

        async def _check_db(db: AsyncSession) -> tuple[bytes | None, bool]:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state)
            )
            ident = await db.scalar(
                select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid)
            )
            assert att is not None
            return att.sealed_token, ident is not None

        assert _in_app(client, _check_db) == (None, False)
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_idporten_assurance_level_error_is_idporten_error_subclass(
    rsa_key: rsa.RSAPrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``IdPortenAssuranceLevelError`` preserves compatibility with ``except IdPortenError``."""
    assert issubclass(IdPortenAssuranceLevelError, IdPortenError)
    idp = IdPortenClient(
        client_id=IDPORTEN_CLIENT_ID,
        redirect_uri="https://api.example/cb",
        well_known_url=f"{IDPORTEN_ISSUER}/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="secret",
    )

    async def fake_meta() -> dict[str, Any]:
        return {
            "issuer": IDPORTEN_ISSUER,
            "authorization_endpoint": f"{IDPORTEN_ISSUER}/authorize",
            "token_endpoint": f"{IDPORTEN_ISSUER}/token",
            "jwks_uri": f"{IDPORTEN_ISSUER}/jwks",
        }

    pub = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key()))
    pub["kid"] = "k1"
    pub["alg"] = "RS256"

    async def fake_jwks(*, refresh: bool = False) -> dict[str, Any]:
        del refresh
        return {"keys": [pub]}

    monkeypatch.setattr(idp, "_get_metadata", fake_meta)
    monkeypatch.setattr(idp, "_get_jwks", fake_jwks)

    low_token = jwt.encode(
        {
            "iss": IDPORTEN_ISSUER,
            "aud": IDPORTEN_CLIENT_ID,
            "sub": "sub-1",
            "pid": PID,
            "acr": "idporten-loa-substantial",
            "nonce": "n1",
            "iat": int(utc_now().timestamp()),
            "exp": int((utc_now() + timedelta(minutes=5)).timestamp()),
        },
        rsa_key,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    with pytest.raises(IdPortenAssuranceLevelError, match="idporten-loa-high"):
        await idp._verify_id_token(low_token, nonce="n1")


# --- 2. Web callback: post-exchange session revocation TOCTOU -------------------------


class _CallbackStubIdp:
    def __init__(self, *, on_exchange: Any = None) -> None:
        self._on_exchange = on_exchange

    async def authorization_url(
        self,
        *,
        state: str,
        nonce: str,
        code_challenge: str,
        ui_locales: str = "nb",
        scope: str | None = None,
    ) -> str:
        del nonce, code_challenge, ui_locales, scope
        return f"https://test.idporten.no/authorize?state={state}"

    async def exchange_code(self, *, code: str, code_verifier: str, nonce: str) -> GovernmentLogin:
        del code, code_verifier, nonce
        if self._on_exchange is not None:
            await self._on_exchange()
        return GovernmentLogin(
            access_token="gov-access-token",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr="idporten-loa-high",
            subject="sub-pass7",
            refresh_token=None,
            name="Kari Nordmann",
            scope="openid",
        )


def test_web_idporten_callback_aborts_if_session_revoked_mid_exchange(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the browser session during exchange_code prevents storing token or identity."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    sessions = _sessions(client)
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)

    try:
        reg = register(client, "web-revoke-pass7@example.no")
        uid = int(reg["user"]["id"])

        async def _revoke_sessions() -> None:
            async with sessions() as db2:
                await db2.execute(
                    update(UserSession)
                    .where(UserSession.user_id == uid)
                    .values(revoked_at=utc_now())
                )
                await db2.commit()

        monkeypatch.setattr(
            skatt_api,
            "get_client",
            lambda: _CallbackStubIdp(on_exchange=_revoke_sessions),
        )

        start = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        assert start.status_code == 303
        state = str(start.headers["location"]).split("state=")[1]

        cb = client.get(
            f"/api/v1/skatt/idporten/callback?code=ok&state={state}",
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert str(cb.headers["location"]).endswith("error=innlogging_annen_konto")

        async def _inspect(db: AsyncSession) -> tuple[bytes | None, bytes | None, bool]:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state)
            )
            ident = await db.scalar(
                select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid)
            )
            assert att is not None
            return att.sealed_token, att.sealed_pid, ident is not None

        assert _in_app(client, _inspect) == (None, None, False)
    finally:
        get_settings.cache_clear()


# --- 3. Mobile launch: revoked initiating session & ticket validation -----------------


def test_mobile_launch_rejects_ticket_when_initiating_session_was_revoked(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the mobile session after /mobile/start blocks /mobile/launch cleanly."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", _CallbackStubIdp)

    try:
        reg = register(client, "mob-session-revoke-pass7@example.no", password=PASSWORD)
        uid = int(reg["user"]["id"])
        client.cookies.clear()
        login = client.post(
            "/api/v1/auth/login",
            json={
                "email": "mob-session-revoke-pass7@example.no",
                "password": PASSWORD,
                "issue_bearer_token": True,
            },
        )
        assert login.status_code == 200
        bearer = login.json()["session_token"]
        client.cookies.clear()

        started = client.post(
            "/api/v1/skatt/idporten/mobile/start",
            headers={"Authorization": f"Bearer {bearer}"},
        )
        assert started.status_code == 200, started.text
        launch_q = started.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]

        # Revoke the initiating mobile session before the auth sheet opens launch_url.
        async def _revoke(db: AsyncSession) -> None:
            await db.execute(
                update(UserSession).where(UserSession.user_id == uid).values(revoked_at=utc_now())
            )

        _in_app(client, _revoke)

        launched = client.get(
            f"/api/v1/skatt/idporten/mobile/launch{launch_q}",
            follow_redirects=False,
        )
        assert launched.status_code == 303
        assert launched.headers["location"] == "myntos://idporten/callback?error=innlogging_utlopt"
        assert "myntos_flow_" not in str(launched.headers.get("set-cookie", ""))

        async def _attempt_redirect(db: AsyncSession) -> str | None:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.user_id == uid)
            )
            return att.redirect_to if att is not None else None

        assert _in_app(client, _attempt_redirect) == _MOBILE_PENDING
    finally:
        get_settings.cache_clear()


def test_mobile_launch_ticket_validates_sid_and_keeps_legacy_compatibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_open_mobile_launch`` rejects bad ``sid`` values while tolerating legacy 3-field tokens."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    try:
        with_sid = skatt_helpers._seal_mobile_launch("st-1", 42, "nb", session_id=99)
        assert skatt_helpers._open_mobile_launch(with_sid) == ("st-1", 42, "nb", 99)

        legacy = skatt_helpers._seal_mobile_launch("st-2", 42, "en")
        assert skatt_helpers._open_mobile_launch(legacy) == ("st-2", 42, "en", None)

        cipher = skatt_helpers._mobile_launch_cipher()
        for bad_sid in (True, False, 0, -5, "99", None):
            raw = json.dumps({"s": "st-3", "u": 42, "l": "nb", "sid": bad_sid}).encode("utf-8")
            bad_tok = cipher.encrypt(raw).decode("ascii")
            assert skatt_helpers._open_mobile_launch(bad_tok) is None
    finally:
        get_settings.cache_clear()


# --- 4. Expired callback from starting browser clears stale flow cookie ---------------


def test_expired_callback_clears_stale_flow_cookie_for_starting_browser(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Returning to callback after attempt expiry clears the browser's dead flow cookie."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", _CallbackStubIdp)

    try:
        register(client, "clear-cookie-pass7@example.no")
        start = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        assert start.status_code == 303
        state = str(start.headers["location"]).split("state=")[1]
        flow_cookies = [name for name in client.cookies if "myntos_flow_" in name]
        assert len(flow_cookies) == 1

        async def _expire(db: AsyncSession) -> None:
            now = utc_now()
            await db.execute(
                update(GovernmentLoginAttempt)
                .where(GovernmentLoginAttempt.state == state)
                .values(
                    created_at=now - timedelta(minutes=11),
                    expires_at=now - timedelta(minutes=1),
                )
            )

        _in_app(client, _expire)

        cb = client.get(
            f"/api/v1/skatt/idporten/callback?code=c&state={state}",
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert str(cb.headers["location"]).endswith("error=innlogging_utlopt")
        set_cookie = str(cb.headers.get("set-cookie", ""))
        assert flow_cookies[0] in set_cookie
        assert "Max-Age=0" in set_cookie or "max-age=0" in set_cookie.lower()
    finally:
        get_settings.cache_clear()
