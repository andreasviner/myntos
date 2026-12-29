"""Pass 6 security & reliability regression tests for ``be-auth-digdir-altinn``."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, status
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1 import saft_innlesing, systembruker
from myntos.api.v1 import skatt as skatt_api
from myntos.api.v1.skatt_helpers import _MOBILE_PENDING
from myntos.auth.idporten import testid
from myntos.auth.idporten.client import GovernmentLogin, IdPortenClient, IdPortenError
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.domain.altinn import service as systemuser_service
from myntos.domain.altinn.models import CompanySystemUser
from myntos.domain.identity import service as identity_service
from myntos.domain.identity.errors import AccountDisabledError
from myntos.domain.identity.models import (
    GovernmentLoginAttempt,
    User,
    UserGovernmentIdentity,
    UserSession,
)
from myntos.domain.ledger.errors import CompanyOrgnrLockedError
from myntos.domain.ledger.models import Company
from myntos.integrations import _http_safety
from myntos.integrations.altinn import systemregister, systemuser
from tests.conftest import PASSWORD, register, write

PID = "08866995401"
VAULT_KEY = Fernet.generate_key().decode()
ORGNR = "987654325"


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


class _StubIdp:
    def __init__(self, *, on_auth_url: Any = None, on_exchange: Any = None) -> None:
        self._on_auth_url = on_auth_url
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
        if self._on_auth_url is not None:
            await self._on_auth_url()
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
            subject="sub-pass6",
            refresh_token=None,
            name="Kari Nordmann",
            scope="openid",
        )


# --- 1. idporten_callback: FOR UPDATE lock order, AccountDisabledError, partial seal --


def test_idporten_callback_locks_user_for_update_before_attempt_and_catches_disabled_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """idporten_callback locks User FOR UPDATE first and catches AccountDisabledError cleanly."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", _StubIdp)

    try:
        # Case A: Verify canonical lock order (app_user FOR UPDATE before attempt reload)
        # by inspecting compiled statements executed during callback completion.
        reg = register(client, "lockorder-pass6@example.no")
        uid = int(reg["user"]["id"])

        start = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        assert start.status_code == 303
        state = str(start.headers["location"]).split("state=")[1]

        seen_for_update_tables: list[str] = []
        orig_scalar = AsyncSession.scalar

        async def _spy_scalar(self: AsyncSession, statement: Any, *args: Any, **kwargs: Any) -> Any:
            if getattr(statement, "_for_update_arg", None) is not None:
                sql = str(statement)
                if "FROM app_user" in sql:
                    seen_for_update_tables.append("app_user")
                elif "FROM government_login_attempt" in sql:
                    seen_for_update_tables.append("government_login_attempt")
            return await orig_scalar(self, statement, *args, **kwargs)

        monkeypatch.setattr(AsyncSession, "scalar", _spy_scalar)
        cb = client.get(
            f"/api/v1/skatt/idporten/callback?code=ok&state={state}",
            follow_redirects=False,
        )
        monkeypatch.setattr(AsyncSession, "scalar", orig_scalar)

        assert cb.status_code == 303
        assert "error=" not in str(cb.headers["location"])
        assert seen_for_update_tables[:2] == ["app_user", "government_login_attempt"]

        # Case B: AccountDisabledError raised by link_government_identity rolls back
        # fresh_attempt mutations and redirects cleanly to innlogging_annen_konto.
        start2 = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state2 = str(start2.headers["location"]).split("state=")[1]

        async def _raise_disabled(*_args: Any, **_kwargs: Any) -> Any:
            raise AccountDisabledError("kontoen er deaktivert")

        monkeypatch.setattr(identity_service, "link_government_identity", _raise_disabled)
        cb2 = client.get(
            f"/api/v1/skatt/idporten/callback?code=ok&state={state2}",
            follow_redirects=False,
        )
        assert cb2.status_code == 303
        assert str(cb2.headers["location"]).endswith("error=innlogging_annen_konto")

        async def _inspect_attempt(db: AsyncSession) -> tuple[bytes | None, bytes | None]:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state2)
            )
            assert att is not None
            return att.sealed_token, att.sealed_pid

        assert _in_app(client, _inspect_attempt) == (None, None)

        # Case C: If seal() fails on the second call (pid), fresh_attempt.sealed_token
        # is never dirtied or committed.
        start3 = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        state3 = str(start3.headers["location"]).split("state=")[1]

        seal_calls = 0

        def _flaky_seal(value: str) -> bytes:
            nonlocal seal_calls
            seal_calls += 1
            if seal_calls == 2:
                raise IdPortenError("simulated vault error on pid")
            return f"sealed:{value}".encode()

        monkeypatch.setattr(skatt_api, "seal", _flaky_seal)
        cb3 = client.get(
            f"/api/v1/skatt/idporten/callback?code=ok&state={state3}",
            follow_redirects=False,
        )
        assert cb3.status_code == 303
        assert str(cb3.headers["location"]).endswith("error=innlogging_feilet")

        async def _inspect_attempt3(db: AsyncSession) -> tuple[bytes | None, bytes | None, int]:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.state == state3)
            )
            ident = await db.scalar(
                select(UserGovernmentIdentity).where(UserGovernmentIdentity.user_id == uid)
            )
            assert att is not None
            return att.sealed_token, att.sealed_pid, 1 if ident is not None else 0

        sealed_tok3, sealed_pid3, _ = _in_app(client, _inspect_attempt3)
        assert sealed_tok3 is None
        assert sealed_pid3 is None
    finally:
        get_settings.cache_clear()


# --- 2. idporten_start & mobile launch: post-I/O session revocation & lock order ------


def test_idporten_start_rejects_revoked_session_after_discovery_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the caller's session during discovery I/O prevents creating an attempt."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    sessions = _sessions(client)
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)

    try:
        reg = register(client, "start-revoke-pass6@example.no")
        uid = int(reg["user"]["id"])

        async def _revoke_sessions() -> None:
            async with sessions() as db2:
                await db2.execute(
                    update(UserSession)
                    .where(UserSession.user_id == uid)
                    .values(revoked_at=utc_now())
                )
                await db2.commit()

        monkeypatch.setattr(skatt_api, "get_client", lambda: _StubIdp(on_auth_url=_revoke_sessions))
        resp = client.get("/api/v1/skatt/idporten/start", follow_redirects=False)
        assert resp.status_code == 401
        assert "myntos_flow_" not in str(resp.headers.get("set-cookie", ""))

        async def _count_attempts(db: AsyncSession) -> int:
            rows = list(
                await db.scalars(
                    select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.user_id == uid)
                )
            )
            return len(rows)

        assert _in_app(client, _count_attempts) == 0
    finally:
        get_settings.cache_clear()


def test_mobile_launch_checks_locked_owner_before_transitioning_attempt(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deactivated users never transition _MOBILE_PENDING -> _MOBILE_LAUNCHED on launch."""
    monkeypatch.setenv("GOVERNMENT_TOKEN_KEY", VAULT_KEY)
    get_settings.cache_clear()
    monkeypatch.setattr(skatt_api, "is_configured", lambda *a, **k: True)
    monkeypatch.setattr(skatt_api, "get_client", _StubIdp)

    try:
        reg = register(client, "mobile-launch-pass6@example.no", password=PASSWORD)
        uid = int(reg["user"]["id"])
        client.cookies.clear()
        login = client.post(
            "/api/v1/auth/login",
            json={
                "email": "mobile-launch-pass6@example.no",
                "password": PASSWORD,
                "issue_bearer_token": True,
            },
        )
        bearer = login.json()["session_token"]

        started = client.post(
            "/api/v1/skatt/idporten/mobile/start",
            headers={"Authorization": f"Bearer {bearer}"},
        )
        assert started.status_code == 200, started.text
        launch_path = started.json()["launch_url"].split("/api/v1/skatt/idporten/mobile/launch", 1)[
            1
        ]

        async def _deactivate(db: AsyncSession) -> None:
            await db.execute(update(User).where(User.id == uid).values(is_active=False))

        _in_app(client, _deactivate)

        launched = client.get(
            f"/api/v1/skatt/idporten/mobile/launch{launch_path}",
            follow_redirects=False,
        )
        assert launched.status_code == 303
        assert "error=innlogging_utlopt" in str(launched.headers["location"])

        async def _attempt_redirect(db: AsyncSession) -> str | None:
            att = await db.scalar(
                select(GovernmentLoginAttempt).where(GovernmentLoginAttempt.user_id == uid)
            )
            return att.redirect_to if att is not None else None

        assert _in_app(client, _attempt_redirect) == _MOBILE_PENDING
    finally:
        get_settings.cache_clear()


# --- 3. systembruker: post-I/O session revocation & post-commit Brreg errors ----------


def _create_company(client: TestClient, *, email: str) -> tuple[int, int]:
    reg = register(client, email)
    uid = int(reg["user"]["id"])
    org_id = int(reg["memberships"][0]["organization_id"])
    company = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": ORGNR,
            "name": "Systembruker Pass6 AS",
            "first_financial_year": 2025,
            "vat_registered": True,
            "organisation_form": "AS",
        },
    )
    assert company.status_code == 201, company.text
    return uid, int(company.json()["id"])


def test_systembruker_create_rejects_session_revoked_during_altinn_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the caller's session during Altinn POST prevents recording a systembruker."""
    uid, cid = _create_company(client, email="sysuser-create-revoke@example.no")
    sessions = _sessions(client)

    monkeypatch.setattr(systembruker, "is_systemuser_available", lambda _s: True)
    monkeypatch.setattr(systemregister, "system_id", lambda _s: "938193045_myntos")

    class _FakeTokens:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "mp-tok"

    monkeypatch.setattr(systembruker, "get_token_provider", _FakeTokens)

    async def _fake_request(*_args: Any, **kwargs: Any) -> systemuser.SystemUserRequest:
        async with sessions() as db2:
            await db2.execute(
                update(UserSession).where(UserSession.user_id == uid).values(revoked_at=utc_now())
            )
            await db2.commit()
        return systemuser.SystemUserRequest(
            id="req-pass6-create",
            status="New",
            customer_orgnr=ORGNR,
            system_id="938193045_myntos",
            external_ref=str(kwargs["external_ref"]),
            confirm_url="https://am.ui.altinn.no/confirm/pass6",
        )

    monkeypatch.setattr(systemuser, "request_system_user", _fake_request)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker")
    assert resp.status_code == 401

    async def _count_rows(db: AsyncSession) -> int:
        rows = list(
            await db.scalars(select(CompanySystemUser).where(CompanySystemUser.company_id == cid))
        )
        return len(rows)

    assert _in_app(client, _count_rows) == 0


def test_systembruker_refresh_rejects_session_revoked_during_altinn_io(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoking the caller's session during Altinn poll prevents verifying the company."""
    uid, cid = _create_company(client, email="sysuser-refresh-revoke@example.no")
    sessions = _sessions(client)

    async def _seed(db: AsyncSession) -> int:
        comp = await db.get(Company, cid)
        assert comp is not None
        row = await systemuser_service.record_request(
            db,
            company=comp,
            system_id="938193045_myntos",
            external_ref=f"myntos-{cid}-pass6",
            altinn_request_id="req-pass6-refresh",
            status="New",
            resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
            access_packages=(),
            confirm_url="https://am.ui.altinn.no/confirm/pass6",
            requested_by_user_id=uid,
        )
        return row.id

    row_id = _in_app(client, _seed)
    monkeypatch.setattr(systembruker, "is_systemuser_available", lambda _s: True)
    monkeypatch.setattr(systemregister, "system_id", lambda _s: "938193045_myntos")

    class _FakeTokens:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "mp-tok"

    monkeypatch.setattr(systembruker, "get_token_provider", _FakeTokens)

    async def _fake_get_request(*_args: Any, **_kwargs: Any) -> systemuser.SystemUserRequest:
        async with sessions() as db2:
            await db2.execute(
                update(UserSession).where(UserSession.user_id == uid).values(revoked_at=utc_now())
            )
            await db2.commit()
        return systemuser.SystemUserRequest(
            id="req-pass6-refresh",
            status="Accepted",
            customer_orgnr=ORGNR,
            system_id="938193045_myntos",
            external_ref=f"myntos-{cid}-pass6",
            confirm_url="https://am.ui.altinn.no/confirm/pass6",
        )

    monkeypatch.setattr(systemuser, "get_request", _fake_get_request)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert resp.status_code == 401

    async def _inspect(db: AsyncSession) -> tuple[bool, str]:
        comp = await db.get(Company, cid)
        row = await db.get(CompanySystemUser, row_id)
        assert comp is not None and row is not None
        return comp.is_verified, row.status

    assert _in_app(client, _inspect) == (False, "new")


@pytest.mark.parametrize(
    "refresh_exc",
    [
        AccountDisabledError("kontoen er deaktivert"),
        CompanyOrgnrLockedError("orgnr changed"),
        HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="ikke innlogget"),
    ],
)
def test_systembruker_refresh_preserves_committed_confirmation_on_post_commit_brreg_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    refresh_exc: Exception,
) -> None:
    """Post-commit Brreg refresh errors never fail an already-committed confirmation."""
    uid, cid = _create_company(
        client, email=f"sysuser-postcommit-{type(refresh_exc).__name__}@example.no"
    )

    async def _seed(db: AsyncSession) -> None:
        comp = await db.get(Company, cid)
        assert comp is not None
        await systemuser_service.record_request(
            db,
            company=comp,
            system_id="938193045_myntos",
            external_ref=f"myntos-{cid}-postcommit",
            altinn_request_id=f"req-postcommit-{cid}",
            status="New",
            resources=(systemregister.AKSJONAERREGISTER_RESOURCE,),
            access_packages=(),
            confirm_url="https://am.ui.altinn.no/confirm/postcommit",
            requested_by_user_id=uid,
        )

    _in_app(client, _seed)
    monkeypatch.setattr(systembruker, "is_systemuser_available", lambda _s: True)
    monkeypatch.setattr(systemregister, "system_id", lambda _s: "938193045_myntos")

    class _FakeTokens:
        async def get_access_token(self, *_args: Any, **_kwargs: Any) -> str:
            return "mp-tok"

    monkeypatch.setattr(systembruker, "get_token_provider", _FakeTokens)

    async def _fake_get_request(*_args: Any, **_kwargs: Any) -> systemuser.SystemUserRequest:
        return systemuser.SystemUserRequest(
            id=f"req-postcommit-{cid}",
            status="Accepted",
            customer_orgnr=ORGNR,
            system_id="938193045_myntos",
            external_ref=f"myntos-{cid}-postcommit",
            confirm_url="https://am.ui.altinn.no/confirm/postcommit",
        )

    monkeypatch.setattr(systemuser, "get_request", _fake_get_request)

    seen_session_ids: list[int | None] = []

    async def _failing_refresh(*_args: Any, **kwargs: Any) -> Any:
        seen_session_ids.append(kwargs.get("session_id"))
        raise refresh_exc

    monkeypatch.setattr(systembruker, "refresh_company_register", _failing_refresh)

    resp = write(client, "POST", f"/api/v1/companies/{cid}/altinn/systembruker/oppdater")
    assert resp.status_code == 200, resp.text
    assert resp.json()["approved"] is True
    assert resp.json()["company_verified"] is True
    assert len(seen_session_ids) == 1
    assert isinstance(seen_session_ids[0], int)


# --- 4. _http_safety: malformed well_known_url & lone surrogates fail closed ----------


def test_normalize_discovery_endpoint_url_handles_malformed_well_known_and_surrogates() -> None:
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "https://idporten.no/token",
            well_known_url="https://[invalid",
        )
        is None
    )
    assert (
        _http_safety.normalize_discovery_endpoint_url(
            "http://127.0.0.1/token\ud800",
            well_known_url="http://127.0.0.1/.well-known/openid-configuration",
        )
        is None
    )
    assert (
        _http_safety._hosts_agree_with_httpx(
            "http://127.0.0.1/\ud800",
            "http",
            "127.0.0.1",
            None,
        )
        is False
    )


# --- 5. testid.headless_login: never echo a real fødselsnummer in exceptions ----------


@pytest.mark.asyncio
async def test_testid_headless_login_never_echoes_real_fnr_in_error_message() -> None:
    real_fnr = "12069599229"
    client = IdPortenClient(
        client_id="cid",
        redirect_uri="http://127.0.0.1/callback",
        well_known_url="https://test.idporten.no/.well-known/openid-configuration",
        scope="openid",
        acr_values="idporten-loa-high",
        client_secret="secret",
    )
    with pytest.raises(testid.NotATestEnvironmentError, match="synthetic") as exc_info:
        await testid.headless_login(client, pid=real_fnr)
    assert real_fnr not in str(exc_info.value)
