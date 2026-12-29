"""Pass 3 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import saft_innlesing
from myntos.api.v1 import skatt as skatt_api
from myntos.auth.idporten.client import GovernmentLogin, IdPortenClient
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.identity.models import (
    GovernmentLoginAttempt,
    User,
    UserGovernmentIdentity,
)
from myntos.integrations import _http_safety
from myntos.integrations.altinn import client_delegations
from tests.conftest import register

PID = "08866995401"
VAULT_KEY_OLD = Fernet.generate_key().decode()
VAULT_KEY_NEW = Fernet.generate_key().decode()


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


# --- 1. _http_safety: local stub HTTPS SSRF, fragments, port 0, malformed well-known --


@pytest.mark.parametrize(
    ("candidate", "well_known"),
    [
        # Local HTTP stub must not redirect outbound calls to HTTPS metadata or external hosts.
        (
            "https://169.254.169.254/latest/meta-data/",
            "http://localhost:9999/.well-known/oauth-authorization-server",
        ),
        (
            "https://10.0.0.1/token",
            "http://localhost:9999/.well-known/oauth-authorization-server",
        ),
        (
            "https://evil.example/token",
            "http://localhost:9999/.well-known/oauth-authorization-server",
        ),
        # Local loopback HTTPS stub must also stay on loopback, never metadata/private/external.
        (
            "https://169.254.169.254/token",
            "https://localhost:8443/.well-known/openid-configuration",
        ),
        (
            "https://10.0.0.1/token",
            "https://localhost:8443/.well-known/openid-configuration",
        ),
        (
            "https://evil.example/token",
            "https://localhost:8443/.well-known/openid-configuration",
        ),
        # Malformed / non-HTTP(S) well_known_url fails closed.
        (
            "https://169.254.169.254/token",
            "ftp://example.com/.well-known/openid-configuration",
        ),
        (
            "https://idporten.no/token",
            "",
        ),
        # Fragments are forbidden on OAuth/OIDC discovery endpoints (RFC 6749 § 3.1/3.2).
        (
            "https://login.idporten.no/authorize#frag",
            "https://idporten.no/.well-known/openid-configuration",
        ),
        (
            "http://localhost:9999/token#frag",
            "http://localhost:9999/.well-known/oauth-authorization-server",
        ),
        # Explicit port 0 is invalid and must never pass port normalization.
        (
            "https://idporten.no:0/token",
            "https://idporten.no/.well-known/openid-configuration",
        ),
        (
            "http://localhost:0/token",
            "http://localhost:9999/.well-known/oauth-authorization-server",
        ),
    ],
)
def test_normalize_discovery_endpoint_blocks_stub_ssrf_fragments_and_port_zero(
    candidate: str, well_known: str
) -> None:
    assert (
        _http_safety.normalize_discovery_endpoint_url(candidate, well_known_url=well_known) is None
    )


def test_normalize_discovery_endpoint_still_allows_valid_local_stubs() -> None:
    wk_http = "http://localhost:9999/.well-known/oauth-authorization-server"
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "https://localhost:9999/token", well_known_url=wk_http
        )
        == "https://localhost:9999/token"
    )
    wk_https_loop = "https://localhost:8443/.well-known/openid-configuration"
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "https://127.0.0.1:8443/token", well_known_url=wk_https_loop
        )
        == "https://127.0.0.1:8443/token"
    )


# --- 2. idporten/client: authorization_endpoint with existing query params --------


@pytest.mark.asyncio
async def test_idporten_authorization_url_appends_with_ampersand_when_endpoint_has_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    idp = IdPortenClient(
        client_id="cid",
        redirect_uri="https://api.example/cb",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="sec",
    )

    async def fake_meta() -> dict[str, Any]:
        return {
            "issuer": "https://test.idporten.no",
            "authorization_endpoint": "https://login.test.idporten.no/authorize?tenant=demo",
            "token_endpoint": "https://test.idporten.no/token",
            "jwks_uri": "https://test.idporten.no/jwk",
        }

    monkeypatch.setattr(idp, "_get_metadata", fake_meta)
    url = await idp.authorization_url(state="s1", nonce="n1", code_challenge="c1")
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert params["tenant"] == ["demo"]
    assert params["state"] == ["s1"]
    assert params["nonce"] == ["n1"]
    assert params["code_challenge"] == ["c1"]


# --- 3. altinn/client_delegations: encoded traversal, port 0, and fragments -------


@pytest.mark.parametrize(
    "bad_next",
    [
        "https://platform.altinn.no/accessmanagement/%2e%2e/authentication/api/v1/exchange",
        "https://platform.altinn.no/accessmanagement/%2E%2E/correspondence/api/v1/correspondence",
        "/accessmanagement/%2e%2e/authentication/api/v1/exchange",
        "https://platform.altinn.no/accessmanagement/..%2fauthentication/api/v1/exchange",
        "https://platform.altinn.no/accessmanagement/api/%5c..%5cauthentication",
        "https://platform.altinn.no:0/accessmanagement/api/v1/enduser/clientdelegations/my/clients",
        "https://platform.altinn.no/accessmanagement/api/v1/enduser/clientdelegations/my/clients#p2",
    ],
)
def test_client_delegations_same_origin_next_blocks_encoded_traversal_port_zero_and_fragment(
    bad_next: str,
) -> None:
    base = "https://platform.altinn.no"
    assert client_delegations._same_origin_next(base, bad_next) is None


def test_client_delegations_same_origin_next_allows_encoded_query_tokens() -> None:
    base = "https://platform.altinn.no"
    good = (
        "https://platform.altinn.no/accessmanagement/api/v1/enduser/clientdelegations/"
        "my/clients?continuationToken=abc%2Fdef%2B123"
    )
    assert client_delegations._same_origin_next(base, good) == good


# --- 4. skatt_helpers: vault key rotation hides undecryptable logins immediately --


class _SimpleStubIdp:
    def __init__(self, *, on_exchange: Any = None) -> None:
        self.on_exchange = on_exchange
        self.exchange_calls = 0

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
        self.exchange_calls += 1
        if self.on_exchange is not None:
            await self.on_exchange()
        return GovernmentLogin(
            access_token=f"gov-token-{self.exchange_calls}",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr="idporten-loa-high",
            subject="sub-pass3",
            refresh_token=None,
            name="Kari Nordmann",
        )


def test_vault_key_rotation_marks_old_login_unusable_in_status_and_has_usable_login(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY_OLD)
    monkeypatch.setenv(
        "IDPORTEN_SCOPES",
        "profile altinn:accessmanagement/authorizedparties "
        "skatteetaten:mvameldingvalidering altinn:instances.read altinn:instances.write",
    )
    get_settings.cache_clear()
    stub = _SimpleStubIdp()
    monkeypatch.setattr(skatt_api, "get_client", lambda: stub)
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)

    try:
        reg = register(client, "key-rotate-pass3@example.no")
        uid = int(reg["user"]["id"])

        # Complete an MVA login under the old vault key.
        s1 = client.get("/api/v1/skatt/idporten/start?purpose=mva", follow_redirects=False)
        state1 = str(s1.headers["location"]).split("state=")[1]
        cb1 = client.get(
            f"/api/v1/skatt/idporten/callback?code=c1&state={state1}", follow_redirects=False
        )
        assert cb1.status_code == 303
        assert client.get("/api/v1/skatt/status?purpose=mva").json()["logged_in"] is True

        # Rotate GOVERNMENT_TOKEN_KEY: old login must immediately report unusable.
        monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY_NEW)
        get_settings.cache_clear()

        rotated_status = client.get("/api/v1/skatt/status?purpose=mva").json()
        assert rotated_status["logged_in"] is False
        assert rotated_status["purposes"] == []

        async def _check_usable(db: AsyncSession) -> bool:
            user = await db.get(User, uid)
            assert user is not None
            return await skatt_api.has_usable_login(db, user, purpose="mva")

        assert _in_app(client, _check_usable) is False

        # Completing a new bekreft login under the new key makes bekreft usable
        # while the old undecryptable mva row stays excluded.
        s2 = client.get("/api/v1/skatt/idporten/start?purpose=bekreft", follow_redirects=False)
        state2 = str(s2.headers["location"]).split("state=")[1]
        cb2 = client.get(
            f"/api/v1/skatt/idporten/callback?code=c2&state={state2}", follow_redirects=False
        )
        assert cb2.status_code == 303
        assert client.get("/api/v1/skatt/status?purpose=bekreft").json()["logged_in"] is True
        assert client.get("/api/v1/skatt/status?purpose=mva").json()["logged_in"] is False
    finally:
        get_settings.cache_clear()


# --- 5. skatt.py: post-exchange deactivation/deletion TOCTOU, empty params, FNR scrub --


def test_idporten_callback_aborts_cleanly_if_user_deactivated_or_deleted_mid_exchange(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY_NEW)
    get_settings.cache_clear()
    sessions = _sessions(client)
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)

    try:
        # Case A: User deactivated mid-exchange -> no token stored, no identity linked.
        reg_a = register(client, "mid-deact-pass3@example.no")
        uid_a = int(reg_a["user"]["id"])

        async def _deactivate_a() -> None:
            async with sessions() as db2:
                await db2.execute(update(User).where(User.id == uid_a).values(is_active=False))
                await db2.commit()

        stub_a = _SimpleStubIdp(on_exchange=_deactivate_a)
        monkeypatch.setattr(skatt_api, "get_client", lambda: stub_a)

        s_a = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state_a = str(s_a.headers["location"]).split("state=")[1]
        cb_a = client.get(
            f"/api/v1/skatt/idporten/callback?code=ok&state={state_a}",
            follow_redirects=False,
        )
        assert cb_a.status_code == 303
        assert cb_a.headers["location"].endswith("error=innlogging_annen_konto")

        async def _inspect_a(db: AsyncSession) -> tuple[bytes | None, bool]:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state_a)
            )
            ident = await db.scalar(
                select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid_a)
            )
            assert att is not None
            return att.sealed_token, ident is not None

        assert _in_app(client, _inspect_a) == (None, False)

        # Case B: User hard-deleted mid-exchange -> 303 redirect, never 500 StaleDataError.
        client.cookies.clear()
        reg_b = register(client, "mid-del-pass3@example.no")
        uid_b = int(reg_b["user"]["id"])

        async def _delete_b() -> None:
            async with sessions() as db2:
                await db2.execute(delete(User).where(User.id == uid_b))
                await db2.commit()

        stub_b = _SimpleStubIdp(on_exchange=_delete_b)
        monkeypatch.setattr(skatt_api, "get_client", lambda: stub_b)

        s_b = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state_b = str(s_b.headers["location"]).split("state=")[1]
        cb_b = client.get(
            f"/api/v1/skatt/idporten/callback?code=ok&state={state_b}",
            follow_redirects=False,
        )
        assert cb_b.status_code == 303
        assert cb_b.headers["location"].endswith("error=innlogging_annen_konto")
    finally:
        get_settings.cache_clear()


def test_idporten_callback_scrubs_fnr_in_error_description_and_ignores_blank_code_or_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY_NEW)
    get_settings.cache_clear()
    stub = _SimpleStubIdp()
    monkeypatch.setattr(skatt_api, "get_client", lambda: stub)
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)

    try:
        register(client, "err-hygiene-pass3@example.no")

        # 1. Verified error callback with FNR + control chars in error_description scrubs both.
        s1 = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state1 = str(s1.headers["location"]).split("state=")[1]
        with caplog.at_level(logging.WARNING, logger="myntos.api.v1.skatt"):
            resp1 = client.get(
                f"/api/v1/skatt/idporten/callback?state={state1}&error=invalid_scope"
                f"&error_description=scope%20refused%20for%20{PID}%1b[31m%0aforged",
                follow_redirects=False,
            )
        assert resp1.status_code == 303
        assert resp1.headers["location"].endswith("error=innlogging_ikke_mulig")
        logged = "\n".join(r.getMessage() for r in caplog.records)
        assert PID not in logged
        assert "[fnr]" in logged
        assert "\x1b" not in logged
        assert "\nforged" not in logged

        # 2. Empty error="" on a verified flow does NOT log at ERROR.
        caplog.clear()
        s2 = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state2 = str(s2.headers["location"]).split("state=")[1]
        with caplog.at_level(logging.ERROR, logger="myntos.api.v1.skatt"):
            resp2 = client.get(
                f"/api/v1/skatt/idporten/callback?state={state2}&error=",
                follow_redirects=False,
            )
        assert resp2.status_code == 303
        assert resp2.headers["location"].endswith("error=innlogging_avbrutt")
        assert caplog.records == []

        # 3. Blank code="" does NOT call exchange_code or emit ERROR logs.
        caplog.clear()
        s3 = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state3 = str(s3.headers["location"]).split("state=")[1]
        with caplog.at_level(logging.ERROR, logger="myntos.api.v1.skatt"):
            resp3 = client.get(
                f"/api/v1/skatt/idporten/callback?state={state3}&code=%20%20",
                follow_redirects=False,
            )
        assert resp3.status_code == 303
        assert resp3.headers["location"].endswith("error=innlogging_avbrutt")
        assert stub.exchange_calls == 0
        assert caplog.records == []
    finally:
        get_settings.cache_clear()
