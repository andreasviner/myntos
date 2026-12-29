"""Pass-2 security & concurrency audit regression tests for ``be-auth-agent-keys``.

Covers:
1. ``User.deleted_at`` rejection across ``agent_keys`` (``resolve_access_token``,
   ``resolve_key_for_replay``, ``exchange_connection_key``, ``refresh``, and
   direct ``GET``/``POST /api/v1/mcp``) and ``integration_keys``
   (``resolve_integration_key``) even if ``User.is_active`` remained ``True``.
2. ``agent_keys.refresh`` checking usability, token expiry, and person liveness
   before reuse detection so expired/closed/deleted-user tokens do not stamp
   ``REUSE`` or send spurious stop mails.
3. ``DELETE /companies/{id}/agent-keys/{key_id}`` atomic conditional revocation
   preserving concurrent security stop reasons (``REUSE`` / ``REFUSALS``).
4. ``oauth.authorize_oauth`` locking ``Company FOR UPDATE`` against concurrent
   ``PUT /agent-access {enabled: false}`` and ``exchange_oauth_code`` rejecting
   control-character-padded ``redirect_uri``.
5. ``POST /api/v1/oauth/token`` returning RFC 6749 400 (never 500) on non-string
   JSON ``grant_type`` and rejecting blank duplicate form parameters, plus
   ``_validate_resource_indicator`` rejecting trailing empty ``?`` / ``;``.
6. ``sandbox.delete_sandbox_company`` scoping pre-lock ``Organization`` lookup
   to caller-owned sandboxes (no cross-tenant ``FOR UPDATE`` lock amplification).
7. ``mcp_idempotency.run_idempotent_mcp_tool`` conditional stale-lock deletion
   preserving a concurrently completed record so writes are never double-executed.
8. ``mcp_accounting`` ``list_invoices`` returning clean ``invalid_params`` (no
   ``ERROR``-level ``TypeError`` log) on unhashable JSON ``status``.
9. ``GET`` / rejected ``POST /api/v1/mcp`` not sliding ``AgentKey.last_used_at``,
   while valid ``POST /api/v1/mcp`` does update ``last_used_at``.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from myntos.api.v1.oauth_mcp import discovery
from myntos.auth import agent_keys, integration_keys, oauth_mcp
from myntos.auth.oauth_mcp import (
    InvalidAuthCodeError,
    InvalidOAuthRequestError,
    SandboxNotFoundError,
    mcp_idempotency,
)
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import (
    AgentKeyStoppedError,
    IntegrationKeyStoppedError,
    InvalidAgentTokenError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyStop,
    AgentToken,
    AgentTokenKind,
    CompanyMembership,
    IdempotencyRecord,
    User,
)
from myntos.domain.ledger.models import Company
from tests.conftest import RecordingMailer, register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Audit Pass2")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Audit2 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _enable_agent_access(client: TestClient, cid: int) -> None:
    res = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert res.status_code == 200, res.text


def _issue_and_exchange(client: TestClient, cid: int, *, scopes: list[str]) -> tuple[int, str, str]:
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Audit2 Bot", "scopes": scopes, "approval_scopes": []},
    )
    assert created.status_code == 201, created.text
    key_id = int(created.json()["key"]["id"])
    conn_key = str(created.json()["connection_key"])
    exchanged = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "connection_key", "connection_key": conn_key},
    )
    assert exchanged.status_code == 200, exchanged.text
    return key_id, str(exchanged.json()["access_token"]), str(exchanged.json()["refresh_token"])


def _make_session_factory(database_url: str) -> tuple[Any, async_sessionmaker[Any]]:
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- 1. User.deleted_at rejection in agent_keys, integration_keys, and MCP --------


@pytest.mark.asyncio
async def test_soft_deleted_user_rejected_by_agent_and_integration_resolvers_and_mcp(
    client: TestClient,
    database_url: str,
) -> None:
    """Soft-deleted user (``deleted_at`` set, ``is_active=True``) is rejected everywhere."""
    cid = _setup_company(client, email="deleted-user-p2@example.no")
    _enable_agent_access(client, cid)
    key_id, access_token, refresh_token = _issue_and_exchange(client, cid, scopes=["read"])

    # Also mint a fresh unexchanged connection key and an integration key for the same user.
    ck_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Unused CK", "scopes": ["read"], "approval_scopes": []},
    )
    assert ck_resp.status_code == 201, ck_resp.text
    unused_ck = str(ck_resp.json()["connection_key"])

    ik_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "Server IK", "allowed_ips": ["203.0.113.5"], "purpose": "faktura"},
    )
    assert ik_resp.status_code == 201, ik_resp.text
    ik_secret = str(ik_resp.json()["secret"])

    engine, sessions = _make_session_factory(database_url)
    try:
        # Simulate soft-delete with is_active still True (defense-in-depth handoff).
        async with sessions() as db:
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            await db.execute(
                update(User)
                .where(User.id == membership.user_id)
                .values(is_active=True, deleted_at=utc_now())
            )
            await db.commit()

        # Direct resolvers must all reject deleted_at.
        async with sessions() as db:
            with pytest.raises(InvalidAgentTokenError):
                await agent_keys.resolve_access_token(db, access_token)
            with pytest.raises(AgentKeyStoppedError):
                await agent_keys.resolve_key_for_replay(db, key_id)
            with pytest.raises(AgentKeyStoppedError):
                await agent_keys.exchange_connection_key(db, unused_ck, client="test")
            with pytest.raises(AgentKeyStoppedError):
                await agent_keys.refresh(db, refresh_token, client="test")
            with pytest.raises(IntegrationKeyStoppedError):
                await integration_keys.resolve_integration_key(db, ik_secret)

        # Direct HTTP MCP endpoints (which bypass deps.py) must also reject deleted_at with 401.
        mcp_post = client.post(
            "/api/v1/mcp",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        )
        assert mcp_post.status_code == 401, mcp_post.text
        mcp_get = client.get(
            "/api/v1/mcp",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        assert mcp_get.status_code == 401, mcp_get.text
    finally:
        await engine.dispose()


# --- 2. refresh() usability/expiry/person checks run before reuse detection -------


@pytest.mark.asyncio
async def test_refresh_expired_spent_token_does_not_stamp_reuse_or_send_mail(
    client: TestClient,
    outbox: RecordingMailer,
    database_url: str,
) -> None:
    """Replaying a spent refresh token after its 30-day expiry does not flag REUSE or mail."""
    cid = _setup_company(client, email="refresh-exp-p2@example.no")
    _enable_agent_access(client, cid)
    key_id, _access, refresh_1 = _issue_and_exchange(client, cid, scopes=["read"])

    # Rotate once so refresh_1 is marked used_at.
    r2 = client.post(
        "/api/v1/agent/token",
        json={"grant_type": "refresh_token", "refresh_token": refresh_1},
    )
    assert r2.status_code == 200, r2.text
    outbox.sent.clear()

    engine, sessions = _make_session_factory(database_url)
    try:
        # Backdate refresh_1 so it is both past REFRESH_REUSE_GRACE and expired (>30 days old)
        # while satisfying CheckConstraint(expires_at > created_at).
        past = utc_now() - timedelta(days=31)
        async with sessions() as db:
            await db.execute(
                update(AgentToken)
                .where(
                    AgentToken.key_id == key_id,
                    AgentToken.kind == AgentTokenKind.REFRESH,
                    AgentToken.used_at.is_not(None),
                )
                .values(
                    created_at=past - timedelta(days=1),
                    used_at=past - timedelta(minutes=5),
                    expires_at=past,
                )
            )
            await db.commit()

        replay = client.post(
            "/api/v1/agent/token",
            json={"grant_type": "refresh_token", "refresh_token": refresh_1},
        )
        assert replay.status_code == 400, replay.text
        assert replay.json()["code"] == "agent_key_stopped"
        assert outbox.sent == []

        async with sessions() as db:
            key = await db.get(AgentKey, key_id)
            assert key is not None
            assert key.revoked_at is None
            assert key.revoked_reason is None
    finally:
        await engine.dispose()


# --- 3. stop_agent_key preserves concurrent security stop reason ------------------


@pytest.mark.asyncio
async def test_stop_agent_key_preserves_concurrent_security_revoked_reason(
    client: TestClient,
    database_url: str,
) -> None:
    """``DELETE /agent-keys/{id}`` uses conditional UPDATE and never overwrites ``REUSE``."""
    cid = _setup_company(client, email="stop-race-p2@example.no")
    _enable_agent_access(client, cid)
    key_id, _access, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    engine, sessions = _make_session_factory(database_url)
    try:
        orig_get_key = agent_keys.get_key

        async def _get_key_then_concurrent_reuse(
            db: Any, *, company_id: int, key_id: int
        ) -> AgentKey:
            loaded = await orig_get_key(db, company_id=company_id, key_id=key_id)
            async with sessions() as peer:
                await peer.execute(
                    update(AgentKey)
                    .where(AgentKey.id == key_id)
                    .values(revoked_at=utc_now(), revoked_reason=AgentKeyStop.REUSE)
                )
                await peer.commit()
            return loaded

        with patch.object(agent_keys, "get_key", side_effect=_get_key_then_concurrent_reuse):
            resp = write(client, "DELETE", f"/api/v1/companies/{cid}/agent-keys/{key_id}")
        assert resp.status_code == 204, resp.text

        async with sessions() as db:
            row = await db.get(AgentKey, key_id)
            assert row is not None
            assert row.revoked_reason is AgentKeyStop.REUSE
    finally:
        await engine.dispose()


# --- 4. authorize_oauth FOR UPDATE + exact redirect_uri in exchange ---------------


@pytest.mark.asyncio
async def test_authorize_oauth_checks_fresh_company_state_and_exchange_rejects_lf_redirect(
    client: TestClient,
    database_url: str,
) -> None:
    """``authorize_oauth`` re-reads locked ``Company`` and ``exchange_oauth_code`` rejects LF."""
    cid = _setup_company(client, email="oauth-lock-p2@example.no")
    _enable_agent_access(client, cid)

    dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Lock Test", "redirect_uris": ["https://app.example/cb"]},
    )
    assert dcr.status_code == 201, dcr.text
    client_id = str(dcr.json()["client_id"])
    verifier = "a" * 64
    challenge = oauth_mcp.compute_pkce_s256_challenge(verifier)

    engine, sessions = _make_session_factory(database_url)
    try:
        # Case A: Hydrate stale company with agent_access_enabled=True, disable in peer,
        # then call authorize_oauth -> must fail closed instead of minting a code.
        async with sessions() as db_a:
            stale_company = await db_a.get(Company, cid)
            assert stale_company is not None and stale_company.agent_access_enabled is True
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db_a.get(User, membership.user_id)
            assert user is not None

            async with sessions() as db_b:
                await db_b.execute(
                    update(Company).where(Company.id == cid).values(agent_access_enabled=False)
                )
                await db_b.commit()

            with pytest.raises(InvalidOAuthRequestError):
                await oauth_mcp.authorize_oauth(
                    db_a,
                    user,
                    client_id=client_id,
                    company_id=cid,
                    redirect_uri="https://app.example/cb",
                    scopes=["read"],
                    code_challenge=challenge,
                )

        # Case B: Re-enable, issue code, and verify exchange rejects LF-padded redirect_uri.
        async with sessions() as db_c:
            await db_c.execute(
                update(Company).where(Company.id == cid).values(agent_access_enabled=True)
            )
            await db_c.commit()
            membership = await db_c.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db_c.get(User, membership.user_id)
            assert user is not None
            issued = await oauth_mcp.authorize_oauth(
                db_c,
                user,
                client_id=client_id,
                company_id=cid,
                redirect_uri="https://app.example/cb",
                scopes=["read"],
                code_challenge=challenge,
            )
            await db_c.commit()

            with pytest.raises(InvalidAuthCodeError):
                await oauth_mcp.exchange_oauth_code(
                    db_c,
                    client_id=client_id,
                    code=issued.code,
                    redirect_uri="https://app.example/cb\n",
                    code_verifier=verifier,
                )
    finally:
        await engine.dispose()


# --- 5. OAuth token non-string grant_type, blank dupes, empty ?/; resource --------


def test_oauth_token_non_string_grant_type_blank_dupes_and_empty_resource_delimiters(
    client: TestClient,
) -> None:
    """Non-string JSON ``grant_type`` and blank duplicate form params return 400 (not 500)."""
    for bad_body in (
        {"grant_type": ["refresh_token"]},
        {"grant_type": {"nested": "refresh_token"}},
        {"grant_type": 123},
        {"grant_type": True},
    ):
        resp = client.post("/api/v1/oauth/token", json=bad_body)
        assert resp.status_code == 400, resp.text
        assert resp.json()["error"] == "invalid_request"

    # Blank duplicate form parameter must be caught by RFC 6749 §5.2 duplicate check.
    blank_dup = client.post(
        "/api/v1/oauth/token",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        content="grant_type=refresh_token&refresh_token=&refresh_token=myntos_rt_x",
    )
    assert blank_dup.status_code == 400, blank_dup.text
    assert blank_dup.json()["error"] == "invalid_request"

    # Trailing empty '?' or ';' on RFC 8707 resource indicator must be rejected.
    api_base = "https://api.myntos.no"
    for bad_res in (
        "https://api.myntos.no/api/v1/mcp?",
        "https://api.myntos.no/api/v1/mcp;",
    ):
        with pytest.raises(InvalidOAuthRequestError):
            discovery._validate_resource_indicator(bad_res, api_base)


# --- 6. Sandbox delete never locks a victim's Organization row --------------------


@pytest.mark.asyncio
async def test_sandbox_delete_does_not_lock_victim_organization(
    client: TestClient,
    database_url: str,
) -> None:
    """Cross-tenant ``delete_sandbox_company`` never issues ``FOR UPDATE`` on victim org."""
    victim_cid = _setup_company(client, email="victim-sb-p2@example.no", orgnr="910000012")
    _attacker_cid = _setup_company(client, email="attacker-sb-p2@example.no", orgnr="999000029")

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            attacker_user = await db.scalar(
                select(User).where(User.email == "attacker-sb-p2@example.no")
            )
            assert attacker_user is not None

            executed_sql: list[str] = []
            orig_execute = db.execute

            async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                executed_sql.append(str(stmt))
                return await orig_execute(stmt, *args, **kwargs)

            with (
                patch.object(db, "execute", side_effect=_spy_execute),
                pytest.raises(SandboxNotFoundError),
            ):
                await oauth_mcp.delete_sandbox_company(db, attacker_user, company_id=victim_cid)

            # Must never have issued a ``FROM organization ... FOR UPDATE`` lock on victim's org.
            assert not any(
                "from organization" in sql.lower() and "for update" in sql.lower()
                for sql in executed_sql
            ), executed_sql
    finally:
        await engine.dispose()


# --- 7. mcp_idempotency stale-lock conditional delete prevents double execution ---


@pytest.mark.asyncio
async def test_mcp_idempotency_stale_lock_race_replays_concurrent_completion(
    client: TestClient,
    database_url: str,
) -> None:
    """A stale ``in_progress`` row completed concurrently is replayed, never double-executed."""
    cid = _setup_company(client, email="idem-stale-complete@example.no")
    canonical = {"lines": [{"description": "Konsulent"}]}
    req_hash = mcp_idempotency.canonical_mcp_request_hash(canonical)

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user_id = membership.user_id
            stale = IdempotencyRecord(
                actor_key=f"user:{user_id}",
                company_scope=cid,
                method="MCP",
                path="mcp:create_invoice_draft",
                idempotency_key="stale-complete-race",
                request_hash=req_hash,
                state="in_progress",
                created_at=utc_now() - timedelta(minutes=20),
                expires_at=utc_now() + timedelta(hours=23),
            )
            db.add(stale)
            await db.commit()
            stale_id = stale.id

        async with sessions() as db_a:
            completed_by_peer = False
            orig_scalar = db_a.scalar

            async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal completed_by_peer
                res = await orig_scalar(stmt, *args, **kwargs)
                if (
                    not completed_by_peer
                    and isinstance(res, IdempotencyRecord)
                    and res.id == stale_id
                ):
                    completed_by_peer = True
                    # Peer finishes and commits the original result right before db_a deletes.
                    async with sessions() as db_b:
                        await db_b.execute(
                            update(IdempotencyRecord)
                            .where(IdempotencyRecord.id == stale_id)
                            .values(
                                state="completed",
                                status_code=200,
                                content_type="application/json",
                                response_body=b'{"id": 777}',
                            )
                        )
                        await db_b.commit()
                return res

            exec_calls = 0

            async def _exec() -> dict[str, Any]:
                nonlocal exec_calls
                exec_calls += 1
                return {"id": 999}

            with patch.object(db_a, "scalar", side_effect=_spy_scalar):
                out = await mcp_idempotency.run_idempotent_mcp_tool(
                    db_a,
                    company_id=cid,
                    user_id=user_id,
                    tool_name="create_invoice_draft",
                    raw_idempotency_key="stale-complete-race",
                    canonical_request=canonical,
                    execute=_exec,
                    ok_fn=lambda p, meta=None: {"ok": True, "payload": p},
                    err_fn=lambda m, c: {"ok": False, "detail": m, "code": c},
                )
            assert exec_calls == 0
            assert out["ok"] is True
            assert out["payload"]["id"] == 777
            assert out["payload"]["idempotency_replayed"] is True
    finally:
        await engine.dispose()


# --- 8. MCP list_invoices unhashable status returns invalid_params (no ERROR log) -


def test_mcp_list_invoices_unhashable_status_returns_invalid_params_without_error_log(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Unhashable JSON ``status`` in ``list_invoices`` never logs ERROR ``TypeError``."""
    cid = _setup_company(client, email="mcp-status-list@example.no")
    _enable_agent_access(client, cid)
    _key_id, token, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    caplog.clear()
    caplog.set_level(logging.ERROR, logger="myntos.auth.oauth_mcp")
    resp = client.post(
        "/api/v1/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_invoices", "arguments": {"status": ["utkast"]}},
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["result"]["isError"] is True
    assert body["result"]["structuredContent"]["error"] == "invalid_params"
    assert [
        r
        for r in caplog.records
        if r.levelno >= logging.ERROR and r.name.startswith("myntos.auth.oauth_mcp")
    ] == []


# --- 9. MCP GET & rejected POST do not slide last_used_at -------------------------


@pytest.mark.asyncio
async def test_mcp_get_and_rejected_post_do_not_slide_last_used_at(
    client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``GET /api/v1/mcp`` (405) and rejected ``POST`` do not mutate ``last_used_at``."""
    cid = _setup_company(client, email="mcp-last-used@example.no")
    _enable_agent_access(client, cid)
    key_id, token, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    engine, sessions = _make_session_factory(database_url)
    try:
        # Clear last_used_at so any note_use() call is immediately observable.
        async with sessions() as db:
            await db.execute(
                update(AgentKey).where(AgentKey.id == key_id).values(last_used_at=None)
            )
            await db.commit()

        # 1. GET /api/v1/mcp -> 405 Method Not Allowed, must NOT touch last_used_at.
        get_resp = client.get("/api/v1/mcp", headers={"Authorization": f"Bearer {token}"})
        assert get_resp.status_code == 405, get_resp.text
        async with sessions() as db:
            key = await db.get(AgentKey, key_id)
            assert key is not None and key.last_used_at is None

        # 2. Rate-limited POST /api/v1/mcp -> -32029, must NOT touch last_used_at.
        monkeypatch.setenv("AGENT_KEY_REQUESTS_PER_MINUTE", "0")
        get_settings.cache_clear()
        agent_keys.forget_counts()
        try:
            rl_resp = client.post(
                "/api/v1/mcp",
                headers={"Authorization": f"Bearer {token}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            assert rl_resp.status_code == 200
            assert rl_resp.json()["error"]["code"] == -32029
        finally:
            monkeypatch.delenv("AGENT_KEY_REQUESTS_PER_MINUTE", raising=False)
            get_settings.cache_clear()
            agent_keys.forget_counts()

        async with sessions() as db:
            key = await db.get(AgentKey, key_id)
            assert key is not None and key.last_used_at is None

        # 3. Valid POST /api/v1/mcp -> 200 ping, DOES slide last_used_at.
        ok_resp = client.post(
            "/api/v1/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["result"] == {}
        async with sessions() as db:
            key = await db.get(AgentKey, key_id)
            assert key is not None and key.last_used_at is not None
    finally:
        await engine.dispose()
