"""Pass 8 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import saft_innlesing, skatt_helpers
from myntos.api.v1 import skatt as skatt_api
from myntos.auth.idporten.client import GovernmentLogin
from myntos.auth.maskinporten.client import JwtGrantTokenProvider, MaskinportenError
from myntos.auth.signing_keys import SigningKey
from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.identity.models import (
    GovernmentLoginAttempt,
    UserGovernmentIdentity,
    UserSession,
)
from myntos.integrations import _http_safety
from myntos.integrations.altinn import (
    AltinnError,
    MachineTokenSource,
    client_delegations,
    systemregister,
)
from tests.conftest import PASSWORD, register

PID = "08866995401"
VAULT_KEY = Fernet.generate_key().decode()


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


class _MobileStubIdp:
    def __init__(self, *, on_exchange: Any = None) -> None:
        self._on_exchange = on_exchange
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
        if self._on_exchange is not None:
            await self._on_exchange()
        return GovernmentLogin(
            access_token="gov-mobile-token",
            expires_at=utc_now() + timedelta(minutes=30),
            pid=PID,
            acr="idporten-loa-high",
            subject="sub-mobile-pass8",
            refresh_token=None,
            name="Kari Nordmann",
            scope="openid",
        )


def _start_and_launch_mobile(client: TestClient, *, email: str) -> tuple[int, str, str]:
    reg = register(client, email, password=PASSWORD)
    uid = int(reg["user"]["id"])
    client.cookies.clear()
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD, "issue_bearer_token": True},
    )
    assert login.status_code == 200, login.text
    bearer = str(login.json()["session_token"])
    client.cookies.clear()

    started = client.post(
        "/api/v1/skatt/idporten/mobile/start",
        headers={"Authorization": f"Bearer {bearer}"},
    )
    assert started.status_code == 200, started.text
    launch_q = started.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[1]

    launched = client.get(
        f"/api/v1/skatt/idporten/mobile/launch{launch_q}",
        follow_redirects=False,
    )
    assert launched.status_code == 303, launched.text
    location = str(launched.headers["location"])
    assert location.startswith("https://test.idporten.no/authorize?state="), location
    state = location.split("state=", 1)[1]
    return uid, bearer, state


# --- 1. Mobile ID-porten callback: initiating session revoked after /mobile/launch ----


def test_mobile_callback_aborts_before_exchange_if_session_revoked_after_launch(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the mobile session after /mobile/launch aborts callback before code exchange."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    stub = _MobileStubIdp()
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", lambda: stub)

    try:
        uid, _bearer, state = _start_and_launch_mobile(
            client, email="mob-revoke-before-cb@example.no"
        )

        # Revoke the initiating mobile session after the auth sheet was already launched.
        async def _revoke(db: AsyncSession) -> None:
            await db.execute(
                update(UserSession).where(UserSession.user_id == uid).values(revoked_at=utc_now())
            )

        _in_app(client, _revoke)

        cb = client.get(
            f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert cb.headers["location"] == "myntos://idporten/callback?error=innlogging_annen_konto"
        assert stub.exchange_calls == 0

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


def test_mobile_callback_aborts_after_exchange_if_session_revoked_mid_exchange(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the mobile session during exchange_code prevents storing token or identity."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    sessions = _sessions(client)
    uid_holder: list[int] = []

    async def _revoke_mid_exchange() -> None:
        async with sessions() as db2:
            await db2.execute(
                update(UserSession)
                .where(UserSession.user_id == uid_holder[0])
                .values(revoked_at=utc_now())
            )
            await db2.commit()

    stub = _MobileStubIdp(on_exchange=_revoke_mid_exchange)
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", lambda: stub)

    try:
        uid, _bearer, state = _start_and_launch_mobile(
            client, email="mob-revoke-mid-exch@example.no"
        )
        uid_holder.append(uid)

        cb = client.get(
            f"/api/v1/skatt/idporten/callback?code=auth-code&state={state}",
            follow_redirects=False,
        )
        assert cb.status_code == 303
        assert cb.headers["location"] == "myntos://idporten/callback?error=innlogging_annen_konto"
        assert stub.exchange_calls == 1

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


def test_mobile_launched_sentinel_parsing_handles_sid_legacy_and_malformed_values() -> None:
    assert skatt_helpers._mobile_launched_redirect(42) == "mobile:idporten:launched:42"
    assert skatt_helpers._mobile_launched_redirect(None) == "mobile:idporten:launched"
    assert skatt_helpers._parse_mobile_launched_session_id("mobile:idporten:launched:42") == (
        True,
        42,
    )
    assert skatt_helpers._parse_mobile_launched_session_id("mobile:idporten:launched") == (
        True,
        None,
    )
    for bad in (
        None,
        "/organisasjon/",
        "mobile:idporten:pending",
        "mobile:idporten:launched:0",
        "mobile:idporten:launched:-1",
        "mobile:idporten:launched:abc",
        "mobile:idporten:launched:42:extra",
    ):
        assert skatt_helpers._parse_mobile_launched_session_id(bad) == (False, None)
    assert skatt_helpers._is_mobile_redirect("mobile:idporten:launched:42") is True
    assert skatt_helpers._is_mobile_redirect("mobile:idporten:pending") is True
    assert skatt_helpers._is_mobile_redirect("/organisasjon/") is False


# --- 2. Bare trailing '#' empty fragment & surrogate rejection ------------------------


def test_empty_fragment_rejected_by_discovery_and_client_delegations_url_validators() -> None:
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "https://login.idporten.no/authorize#",
            well_known_url="https://idporten.no/.well-known/openid-configuration",
        )
        is None
    )
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "http://localhost:9999/authorize#",
            well_known_url="http://localhost:9999/.well-known/openid-configuration",
        )
        is None
    )
    base = "https://platform.altinn.no"
    assert (
        client_delegations._same_origin_next(
            base,
            "https://platform.altinn.no/accessmanagement/api/v1/enduser/clientdelegations/my/clients#",
        )
        is None
    )
    assert (
        client_delegations._same_origin_next(
            base,
            "https://platform.altinn.no/accessmanagement/api/v1/enduser/clientdelegations/my/clients?p=\ud800",
        )
        is None
    )


# --- 3. Bare string scopes rejected by Maskinporten & MachineTokenSource --------------


@pytest.mark.asyncio
async def test_maskinporten_and_machine_tokens_reject_bare_string_scopes_and_blank_args() -> None:
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    provider = JwtGrantTokenProvider(
        client_id="cid-pass8",
        signing_key=SigningKey(key=rsa_key, kid="k1"),
        well_known_url="https://test.maskinporten.no/.well-known/oauth-authorization-server",
    )
    with pytest.raises(MaskinportenError, match="single string"):
        await provider.get_access_token("altinn:instances.read")

    class _NeverCalledProvider:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            raise AssertionError("token provider must not be called on invalid inputs")

    source = MachineTokenSource(token_provider=_NeverCalledProvider())
    with pytest.raises(AltinnError, match="single string"):
        await source.get_token(scopes="altinn:instances.read")  # type: ignore[arg-type]
    with pytest.raises(AltinnError, match="at least one scope"):
        await source.get_token(scopes=())
    with pytest.raises(AltinnError, match="never both"):
        await source.get_token(consumer_org="987654325", systemuser_org="987654325")
    with pytest.raises(AltinnError, match="consumer_org"):
        await source.get_token(consumer_org="   ")
    with pytest.raises(AltinnError, match="systemuser_org"):
        await source.get_token(systemuser_org="   ")
    with pytest.raises(AltinnError, match="external_ref"):
        await source.get_token(systemuser_org="987654325", external_ref="   ")


# --- 4. systemregister.sync_missing_rights preserves isVisible=True on null -----------


@pytest.mark.asyncio
async def test_systemregister_sync_missing_rights_treats_null_is_visible_as_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """JSON ``"isVisible": null`` from Altinn must not hide the system on additive sync."""
    sent_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "938193045_myntos",
                    "rights": [
                        {
                            "resource": [
                                {
                                    "id": "urn:altinn:resource",
                                    "value": systemregister.SKATTEMELDING_RESOURCE,
                                }
                            ]
                        }
                    ],
                    "accessPackages": [{"urn": systemregister.MVA_ACCESS_PACKAGE}],
                    "clientId": ["cid-1"],
                    "allowedredirecturls": ["https://myntos.no/organisasjon/"],
                    "isVisible": None,
                },
            )
        if request.method == "PUT":
            sent_bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"succeeded": True})
        raise AssertionError(f"unexpected {request.method} {request.url}")

    monkeypatch.setattr(
        systemregister,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    settings = Settings(
        altinn_vendor_orgnr="938193045",
        altinn_system_name="myntos",
        altinn_system_redirect_url="https://myntos.no/organisasjon/",
        altinn_platform_base_url="https://platform.tt02.altinn.no",
        maskinporten_client_id="cid-1",
    )
    updated = await systemregister.sync_missing_rights(
        "tok",
        required_resources=(systemregister.FRISTER_RESOURCE,),
        settings=settings,
    )
    assert updated is True
    assert len(sent_bodies) == 1
    assert sent_bodies[0]["isVisible"] is True
