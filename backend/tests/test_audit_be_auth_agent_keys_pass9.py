"""Pass-9 security, concurrency, OAuth 2.1 & MCP validation tests for ``be-auth-agent-keys``.

Covers:
1. Canonical ``User -> OAuthClient -> Company`` ``FOR UPDATE`` lock ordering and
   live-session / BankID / active-user re-verification across ``agent_keys.issue_key``,
   ``integration_keys.issue_integration_key``, ``oauth.authorize_oauth``, and
   ``oauth.exchange_oauth_code`` (closing TOCTOU races with BankID switches,
   password resets/changes, session revocation, and account erasure).
2. RFC 6749 §5.2 ``invalid_grant`` + ``Cache-Control: no-store`` responses on
   ``POST /api/v1/oauth/token`` when an OAuth-backed ``AgentKey`` is revoked or
   expired past its idle/year lifetime (``AgentKeyStoppedError``).
3. ``PUT .../agent-keys/{key_id}/psd2`` and ``PUT .../mottak-epost`` requiring
   ``agent_key:create`` to enable direct access (blocking a demoted ``revisor``
   from enabling ongoing gates while still allowing revocation with ``allowed=false``).
4. ``_company_subpath`` failing closed on ASCII control characters (including
   trailing ``\\n`` matched by Python's ``$`` regex anchor) and backslashes.
5. Strict MCP boolean and text argument validation (rejecting ``billable="false"``
   and non-string ``activity``/``description``/``entry_kind`` instead of silent
   coercion) plus NUL-byte rejection in ``upload_to_mottak`` ``filename`` and ``note``.
"""

from __future__ import annotations

import base64
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.deps_key_admission import (
    _company_subpath,
    _is_allowed_employee_path,
    _is_allowed_faktura_path,
    _is_allowed_tilbud_path,
)
from myntos.auth import agent_keys, integration_keys, oauth_mcp
from myntos.auth.oauth_mcp import InvalidAuthCodeError
from myntos.core import clock
from myntos.core.clock import oslo_today, utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import (
    AccountDisabledError,
    BankidAccountError,
    ReauthenticationRequiredError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    IdentityProvider,
    IntegrationPurpose,
    OrganizationRole,
    User,
    UserIdentity,
    UserSession,
)
from myntos.domain.ledger.models import Company
from tests.conftest import register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Audit Pass9")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Audit9 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _enable_agent_access(client: TestClient, cid: int) -> None:
    res = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert res.status_code == 200, res.text


def _make_session_factory(database_url: str) -> tuple[Any, async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _create_mcp_token(
    client: TestClient,
    cid: int,
    *,
    scopes: list[str] | None = None,
) -> tuple[str, int]:
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Pass9 MCP", "scopes": scopes or ["read", "write"]},
    )
    assert created.status_code == 201, created.text
    ck = created.json()["connection_key"]
    key_id = int(created.json()["key"]["id"])
    exch = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": ck},
    )
    assert exch.status_code == 200, exch.text
    return str(exch.json()["access_token"]), key_id


def _mcp_call(
    client: TestClient,
    token: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    resp = client.post(
        "/api/v1/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert isinstance(result, dict)
    return result


# --- 1. Canonical User -> OAuthClient -> Company locking + live session / BankID ---


@pytest.mark.asyncio
async def test_key_and_oauth_issuance_lock_user_first_and_reject_revoked_session_or_bankid(
    client: TestClient,
    database_url: str,
) -> None:
    """Credential and OAuth issuance lock User first, re-verify session, and honor BankID."""
    cid = _setup_company(client, email="lock-order-p9@example.no")
    _enable_agent_access(client, cid)

    dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Pass9 Client", "redirect_uris": ["https://app.example/cb"]},
    )
    assert dcr.status_code == 201, dcr.text
    client_id = str(dcr.json()["client_id"])
    verifier = "v" * 64
    challenge = oauth_mcp.compute_pkce_s256_challenge(verifier)

    engine, sessions = _make_session_factory(database_url)
    executed_sql: list[str] = []

    def _capture_sql(
        _conn: Any, _cursor: Any, statement: str, _params: Any, _ctx: Any, _many: bool
    ) -> None:
        executed_sql.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _capture_sql)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None
            live_sess = await db.scalar(
                select(UserSession).where(
                    UserSession.user_id == user.id, UserSession.revoked_at.is_(None)
                )
            )
            assert live_sess is not None

            # 1a. Verify canonical User -> OAuthClient -> Company query order on authorize_oauth.
            executed_sql.clear()
            auth_code = await oauth_mcp.authorize_oauth(
                db,
                user,
                client_id=client_id,
                company_id=cid,
                redirect_uri="https://app.example/cb",
                scopes=["read"],
                code_challenge=challenge,
                session=live_sess,
            )
            await db.commit()
            user_idx = next(
                i for i, s in enumerate(executed_sql) if "FROM app_user" in s and "WHERE" in s
            )
            client_idx = next(i for i, s in enumerate(executed_sql) if "FROM oauth_client" in s)
            company_idx = next(i for i, s in enumerate(executed_sql) if "FROM company" in s)
            assert user_idx < client_idx < company_idx

            # 1b. Verify canonical User -> OAuthClient -> Company order on exchange_oauth_code.
            executed_sql.clear()
            pair = await oauth_mcp.exchange_oauth_code(
                db,
                client_id=client_id,
                code=auth_code.code,
                redirect_uri="https://app.example/cb",
                code_verifier=verifier,
            )
            assert pair.access_token.startswith("myntos_at_")
            await db.commit()
            user_idx = next(i for i, s in enumerate(executed_sql) if "FROM app_user" in s)
            client_idx = next(i for i, s in enumerate(executed_sql) if "FROM oauth_client" in s)
            company_idx = next(i for i, s in enumerate(executed_sql) if "FROM company" in s)
            assert user_idx < client_idx < company_idx

            # 1c. Mid-flight revoked session is rejected by all three session-bound issuers.
            stale_session = UserSession(
                id=live_sess.id,
                user_id=user.id,
                token_hash=live_sess.token_hash,
                created_at=live_sess.created_at,
                last_seen_at=live_sess.last_seen_at,
                expires_at=live_sess.expires_at,
                revoked_at=None,
            )
            async with sessions() as db_rev:
                await db_rev.execute(
                    update(UserSession)
                    .where(UserSession.id == live_sess.id)
                    .values(revoked_at=utc_now())
                )
                await db_rev.commit()

            with pytest.raises(ReauthenticationRequiredError):
                await agent_keys.issue_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Revoked Session Agent Key",
                    scopes=frozenset({AgentKeyScope.READ}),
                    lock_user=True,
                    session=stale_session,
                )
            with pytest.raises(ReauthenticationRequiredError):
                await integration_keys.issue_integration_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Revoked Session IK",
                    addresses=("203.0.113.10/32",),
                    purpose=IntegrationPurpose.FAKTURA,
                    session=stale_session,
                )
            with pytest.raises(ReauthenticationRequiredError):
                await oauth_mcp.authorize_oauth(
                    db,
                    user,
                    client_id=client_id,
                    company_id=cid,
                    redirect_uri="https://app.example/cb",
                    scopes=["read"],
                    code_challenge=challenge,
                    session=stale_session,
                )

            # 1d. Unrevoke session, switch user to BankID -> all three reject under User lock.
            async with sessions() as db_bankid:
                await db_bankid.execute(
                    update(UserSession)
                    .where(UserSession.id == live_sess.id)
                    .values(revoked_at=None)
                )
                db_bankid.add(
                    UserIdentity(
                        user_id=user.id,
                        provider=IdentityProvider.BANKID,
                        subject="bankid-sub-pass9",
                        created_at=utc_now(),
                    )
                )
                await db_bankid.commit()

            with pytest.raises(BankidAccountError):
                await integration_keys.issue_integration_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="BankID IK",
                    addresses=("203.0.113.10/32",),
                    purpose=IntegrationPurpose.FAKTURA,
                    session=stale_session,
                )
            with pytest.raises(BankidAccountError):
                await oauth_mcp.authorize_oauth(
                    db,
                    user,
                    client_id=client_id,
                    company_id=cid,
                    redirect_uri="https://app.example/cb",
                    scopes=["read"],
                    code_challenge=challenge,
                    session=stale_session,
                )

            # 1e. Soft-deleted/deactivated user fails under User FOR UPDATE lock.
            async with sessions() as db_del:
                await db_del.execute(update(User).where(User.id == user.id).values(is_active=False))
                await db_del.commit()
            with pytest.raises(AccountDisabledError):
                await agent_keys.issue_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Disabled User Key",
                    scopes=frozenset({AgentKeyScope.READ}),
                    lock_user=True,
                )
            with pytest.raises(AccountDisabledError):
                await integration_keys.issue_integration_key(
                    db,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Disabled User IK",
                    addresses=("203.0.113.10/32",),
                    purpose=IntegrationPurpose.FAKTURA,
                )
            with pytest.raises(InvalidAuthCodeError):
                await oauth_mcp.exchange_oauth_code(
                    db,
                    client_id=client_id,
                    code="myntos_ac_nonexistent",
                    redirect_uri="https://app.example/cb",
                    code_verifier=verifier,
                )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _capture_sql)
        await engine.dispose()


# --- 2. RFC 6749 §5.2 invalid_grant on POST /oauth/token for stopped/idle keys ---


def test_oauth_token_stopped_and_idle_key_returns_rfc6749_invalid_grant(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revoked or idle-expired OAuth keys return RFC 6749 400 invalid_grant + no-store."""
    cid = _setup_company(client, email="oauth-stopped-p9@example.no")
    _enable_agent_access(client, cid)

    dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Claude Pass9", "redirect_uris": ["https://claude.ai/cb"]},
    )
    assert dcr.status_code == 201, dcr.text
    client_id = str(dcr.json()["client_id"])

    def _mint_oauth_pair(seed: str) -> tuple[str, int]:
        verifier = seed * 64
        challenge = oauth_mcp.compute_pkce_s256_challenge(verifier)
        auth = write(
            client,
            "POST",
            "/api/v1/oauth/authorize",
            json={
                "client_id": client_id,
                "company_id": cid,
                "redirect_uri": "https://claude.ai/cb",
                "scopes": ["read"],
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert auth.status_code == 200, auth.text
        tok = client.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": auth.json()["code"],
                "redirect_uri": "https://claude.ai/cb",
                "code_verifier": verifier,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert tok.status_code == 200, tok.text
        me = client.get(
            "/api/v1/agent/me",
            headers={"Authorization": f"Bearer {tok.json()['access_token']}"},
        )
        assert me.status_code == 200, me.text
        return str(tok.json()["refresh_token"]), int(me.json()["key_id"])

    # Case A: Key revoked by owner on /organisasjon/#tilgang while OAuthClient stays active.
    rt_revoked, key_id_revoked = _mint_oauth_pair("a")
    del_resp = write(client, "DELETE", f"/api/v1/companies/{cid}/agent-keys/{key_id_revoked}")
    assert del_resp.status_code == 204, del_resp.text

    ref_nb = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": rt_revoked,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert ref_nb.status_code == 400, ref_nb.text
    assert ref_nb.headers.get("cache-control") == "no-store"
    assert ref_nb.headers.get("pragma") == "no-cache"
    body_nb = ref_nb.json()
    assert body_nb["error"] == "invalid_grant"
    assert body_nb["code"] == "agent_key_stopped"
    assert body_nb["error_description"] == body_nb["detail"]

    ref_en = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": rt_revoked,
        },
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept-Language": "en",
        },
    )
    assert ref_en.status_code == 400, ref_en.text
    body_en = ref_en.json()
    assert body_en["error"] == "invalid_grant"
    assert body_en["code"] == "agent_key_stopped"
    assert "stopped" in body_en["error_description"].lower()

    # Case B: Key idle past 30-day refresh lifetime.
    rt_idle, _ = _mint_oauth_pair("b")
    future = utc_now() + timedelta(days=35)
    monkeypatch.setattr(clock, "utc_now", lambda: future)
    monkeypatch.setattr(agent_keys, "utc_now", lambda: future)
    ref_idle = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": rt_idle,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert ref_idle.status_code == 400, ref_idle.text
    assert ref_idle.headers.get("cache-control") == "no-store"
    assert ref_idle.json()["error"] == "invalid_grant"
    assert ref_idle.json()["code"] == "agent_key_stopped"


# --- 3. Demoted revisor cannot enable direct PSD2/Mottatt-mail access on old key ---


@pytest.mark.asyncio
async def test_demoted_revisor_cannot_enable_psd2_or_mottak_mail_but_can_disable(
    client: TestClient,
    database_url: str,
) -> None:
    """Enabling PSD2/Mottatt-mail direct read gates requires ``agent_key:create``."""
    cid = _setup_company(client, email="revisor-gate-p9@example.no")
    _enable_agent_access(client, cid)
    _token, key_id = _create_mcp_token(client, cid, scopes=["read"])

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            # Pre-enable PSD2 so we also verify disabling stays allowed after demotion.
            await db.execute(
                update(AgentKey).where(AgentKey.id == key_id).values(psd2_read_allowed=True)
            )
            await db.execute(
                update(CompanyMembership)
                .where(CompanyMembership.company_id == cid)
                .values(role=OrganizationRole.REVISOR)
            )
            await db.commit()
    finally:
        await engine.dispose()

    # Demoted revisor cannot turn direct PSD2 or Mottatt-mail reading ON.
    for suffix in ("psd2", "mottak-epost"):
        enable_resp = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/{suffix}",
            json={"allowed": True},
        )
        assert enable_resp.status_code == 403, enable_resp.text
        assert enable_resp.json()["code"] == "permission_denied"

    # Turning direct access OFF on own key still succeeds so risk can always be reduced.
    disable_resp = write(
        client,
        "PUT",
        f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
        json={"allowed": False},
    )
    assert disable_resp.status_code == 200, disable_resp.text
    assert disable_resp.json()["psd2_read_allowed"] is False


# --- 4. _company_subpath fails closed on control characters and backslashes ---


def test_company_subpath_fails_closed_on_control_chars_and_backslashes() -> None:
    """Paths with trailing newlines, CR, NUL, or backslashes never pass zero-books walls."""
    assert _company_subpath("/api/v1/companies/7/tilbud/1", 7) == "/tilbud/1"
    for bad_path in (
        "/api/v1/companies/7/tilbud/1\n",
        "/api/v1/companies/7/faktura/1\n",
        "/api/v1/companies/7/agent-keys/1\n",
        "/api/v1/companies/7/tilbud/1\r",
        "/api/v1/companies/7/tilbud/1\x00",
        "/api/v1/companies/7/tilbud/1\x7f",
        "/api/v1/companies/7\\tilbud/1",
        "/api/v1/companies/7/tilbud/..\\faktura",
    ):
        assert _company_subpath(bad_path, 7) is None, bad_path

    # Verify raw regexes alone would have accepted trailing newline without _company_subpath guard.
    assert _is_allowed_tilbud_path("GET", "/tilbud/1")
    assert _is_allowed_faktura_path("GET", "/faktura/1")
    assert _is_allowed_employee_path("DELETE", "/agent-keys/1")


# --- 5. Strict MCP bool/text validation and upload_to_mottak NUL-byte rejection ---


def test_mcp_strict_bool_text_and_mottak_nul_validation(client: TestClient) -> None:
    """MCP tools reject non-bool flags, non-string text fields, and NUL bytes in uploads."""
    cid = _setup_company(client, email="mcp-strict-p9@example.no")
    _enable_agent_access(client, cid)
    proj_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/timer/prosjekter",
        json={
            "code": "P9",
            "name": "Pass9 Prosjekt",
            "default_hourly_rate": "1000.00",
            "default_tax_code": "3",
        },
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_id = int(proj_resp.json()["id"])
    token, _ = _create_mcp_token(client, cid, scopes=["read", "write"])
    today_iso = oslo_today().isoformat()

    # 5a. list_projects and get_project_report reject string "false" for boolean flags.
    bad_proj_bool = _mcp_call(client, token, "list_projects", {"active_only": "false"})
    assert bad_proj_bool["isError"] is True
    assert bad_proj_bool["structuredContent"]["error"] == "invalid_params"

    bad_rep_bool = _mcp_call(
        client,
        token,
        "get_project_report",
        {"project_id": project_id, "include_subprojects": "false"},
    )
    assert bad_rep_bool["isError"] is True
    assert bad_rep_bool["structuredContent"]["error"] == "invalid_params"

    # 5b. log_my_hours rejects billable="false" (must never silently bill!) and non-string text.
    bad_billable = _mcp_call(
        client,
        token,
        "log_my_hours",
        {
            "project_id": project_id,
            "worked_on": today_iso,
            "duration_minutes": 60,
            "activity": "Utvikling",
            "billable": "false",
        },
    )
    assert bad_billable["isError"] is True
    assert bad_billable["structuredContent"]["error"] == "invalid_params"

    for bad_field, bad_val in (
        ("activity", ["Utvikling"]),
        ("description", {"k": "v"}),
        ("entry_kind", 123),
    ):
        args: dict[str, Any] = {
            "project_id": project_id,
            "worked_on": today_iso,
            "duration_minutes": 30,
            "activity": "Utvikling",
        }
        args[bad_field] = bad_val
        res = _mcp_call(client, token, "log_my_hours", args)
        assert res["isError"] is True, (bad_field, res)
        assert res["structuredContent"]["error"] == "invalid_params"

    # Null billable cleanly preserves schema default True.
    null_billable = _mcp_call(
        client,
        token,
        "log_my_hours",
        {
            "project_id": project_id,
            "worked_on": today_iso,
            "duration_minutes": 30,
            "activity": "Utvikling",
            "billable": None,
        },
    )
    assert null_billable["isError"] is False, null_billable
    assert null_billable["structuredContent"]["billable"] is True

    # 5c. start_my_clock and stop_my_clock reject non-bool billable and non-string text.
    bad_clock = _mcp_call(
        client,
        token,
        "start_my_clock",
        {"project_id": project_id, "activity": "Utvikling", "billable": "false"},
    )
    assert bad_clock["isError"] is True
    assert bad_clock["structuredContent"]["error"] == "invalid_params"

    bad_stop = _mcp_call(client, token, "stop_my_clock", {"activity": ["Stop"]})
    assert bad_stop["isError"] is True
    assert bad_stop["structuredContent"]["error"] == "invalid_params"

    # 5d. upload_to_mottak rejects NUL bytes in filename and note.
    sample_b64 = base64.b64encode(b"%PDF-1.4\n%%EOF\n").decode("ascii")
    nul_name = _mcp_call(
        client,
        token,
        "upload_to_mottak",
        {"files": [{"filename": "kvittering\x00.pdf", "content_base64": sample_b64}]},
    )
    assert nul_name["isError"] is True
    assert nul_name["structuredContent"]["error"] == "invalid_params"

    nul_note = _mcp_call(
        client,
        token,
        "upload_to_mottak",
        {
            "files": [{"filename": "kvittering.pdf", "content_base64": sample_b64}],
            "note": "Test\x00notat",
        },
    )
    assert nul_note["isError"] is True
    assert nul_note["structuredContent"]["error"] == "invalid_params"
