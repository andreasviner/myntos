"""Pass-7 security, concurrency & correctness regression tests for ``be-auth-agent-keys``.

Covers:
1. ``sandbox.create_sandbox_company`` canonical ``User -> Organization`` lock order
   (resolving the ``be-gdpr-closure-erasure`` AB-BA deadlock handoff) and
   re-verifying live user / org membership under lock.
2. Employee (``ansatt``) structural zero-books path wall blocking non-canonical
   signed/whitespace integer segments (``+1``, ``%201``) on ``PUT .../agent-keys/{id}/psd2``
   and ``/mottak-epost``, plus defense-in-depth ``LEDGER_READ`` check in ``api/v1/agent.py``.
3. Stale ``CompanyMembership`` role TOCTOU closed under ``Company FOR UPDATE`` in
   ``agent_keys.issue_key``, ``integration_keys.issue_integration_key``,
   ``oauth.authorize_oauth``, and ``oauth.exchange_oauth_code``.
4. PostgreSQL int32 overflow bounds (``1..2_147_483_647``) in ``sandbox``,
   ``agent_keys.get_key``, ``integration_keys.get_integration_key``,
   ``deps_key_admission.resolve_dynamic_key_scope``, and MCP ``project_id`` / ``party_id``.
5. ``mcp_employee`` rolling back partial DB writes on ``TimerError`` and letting
   unexpected service ``TypeError`` bubble to ``mcp_server``'s sanitized handler;
   ``mcp_accounting.get_resultat_balanse`` rejecting partial ``from_date``/``to_date``.
6. ``oauth_routes`` handling Basic Auth ``client_id`` with whitespace-only body ``client_id``,
   and ``mcp_idempotency`` aborting + cleaning up blobs instead of double-committing
   when a committed ``in_progress`` claim was concurrently evicted.
"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.deps_key_admission import _is_allowed_employee_path, resolve_dynamic_key_scope
from myntos.api.v1.oauth_mcp import oauth_routes
from myntos.auth import agent_keys, idempotency, integration_keys, oauth_mcp
from myntos.auth.oauth_mcp import (
    InvalidAuthCodeError,
    SandboxNotFoundError,
    mcp_accounting,
    mcp_employee,
    mcp_idempotency,
    mcp_server,
)
from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import (
    AgentKeyNotFoundError,
    InvalidAgentScopeError,
    PermissionDeniedError,
)
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    IdempotencyRecord,
    IntegrationPurpose,
    OrganizationMembership,
    OrganizationRole,
    User,
)
from myntos.domain.ledger.models import Company
from myntos.domain.timer import timelister as timelister_service
from myntos.domain.timer.errors import InvalidTimerDataError
from tests.conftest import agent_header, join_company, register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Audit Pass7")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Audit7 {email}"},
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


# --- 1. Sandbox create canonical User -> Organization lock order & TOCTOU --------


@pytest.mark.asyncio
async def test_sandbox_create_locks_user_before_organization_and_rechecks_live_state(
    client: TestClient,
    database_url: str,
) -> None:
    """``create_sandbox_company`` locks ``User`` before ``Organization`` (matching erasure)."""
    _setup_company(client, email="sb-lock-p7@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "sb-lock-p7@example.no"))
            assert user is not None

            sql_log: list[str] = []
            orig_execute = db.execute
            orig_scalar = db.scalar

            async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                sql_log.append(str(stmt).lower())
                return await orig_execute(stmt, *args, **kwargs)

            async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                sql_log.append(str(stmt).lower())
                return await orig_scalar(stmt, *args, **kwargs)

            with (
                patch.object(db, "execute", side_effect=_spy_execute),
                patch.object(db, "scalar", side_effect=_spy_scalar),
            ):
                created = await oauth_mcp.create_sandbox_company(db, user, name="Lock Order AS")
                await db.commit()
            assert created.company_id > 0

            user_lock_idx = next(
                i for i, s in enumerate(sql_log) if "from app_user" in s and "for update" in s
            )
            org_lock_idx = next(
                i for i, s in enumerate(sql_log) if "from organization" in s and "for update" in s
            )
            assert user_lock_idx < org_lock_idx, sql_log

        # Concurrent soft-deletion of the user must be refused cleanly under User FOR UPDATE.
        async with sessions() as db_a:
            stale_user = await db_a.scalar(
                select(User).where(User.email == "sb-lock-p7@example.no")
            )
            assert stale_user is not None
            async with sessions() as db_b:
                await db_b.execute(
                    update(User).where(User.id == stale_user.id).values(deleted_at=utc_now())
                )
                await db_b.commit()

            with pytest.raises(PermissionDeniedError):
                await oauth_mcp.create_sandbox_company(db_a, stale_user, name="After Delete AS")

        # Restore user and test concurrent org-membership demotion under Organization FOR UPDATE.
        async with sessions() as db_fix:
            u = await db_fix.scalar(select(User).where(User.email == "sb-lock-p7@example.no"))
            assert u is not None
            await db_fix.execute(
                update(User).where(User.id == u.id).values(deleted_at=None, is_active=True)
            )
            await db_fix.execute(
                update(OrganizationMembership)
                .where(OrganizationMembership.user_id == u.id)
                .values(role=OrganizationRole.VIEWER)
            )
            await db_fix.commit()
            with pytest.raises(PermissionDeniedError):
                await oauth_mcp.create_sandbox_company(db_fix, u, name="Demoted AS")
    finally:
        await engine.dispose()


# --- 2. Employee path-wall hardening against signed/padded key_id bypass ----------


def test_employee_wall_blocks_signed_and_whitespace_key_id_on_psd2_and_mottak_routes(
    client: TestClient,
) -> None:
    """``ansatt`` cannot bypass ``/agent-keys/{id}/psd2`` or ``/mottak-epost`` via ``+1``."""
    # Unit checks on the strict allowlist in _is_allowed_employee_path.
    assert _is_allowed_employee_path("PUT", "/agent-keys/+1/psd2") is False
    assert _is_allowed_employee_path("PUT", "/agent-keys/ 1/psd2") is False
    assert _is_allowed_employee_path("PUT", "/agent-keys/+1/mottak-epost") is False
    assert _is_allowed_employee_path("PUT", "/agent-keys/ 1/mottak-epost") is False
    assert _is_allowed_employee_path("PUT", "/agent-keys/1/future-books") is False
    assert _is_allowed_employee_path("DELETE", "/agent-keys/+1") is False
    assert _is_allowed_employee_path("GET", "/agent-keys/1") is False
    # Legitimate employee agent-key routes stay allowed.
    assert _is_allowed_employee_path("GET", "/agent-keys") is True
    assert _is_allowed_employee_path("POST", "/agent-keys") is True
    assert _is_allowed_employee_path("DELETE", "/agent-keys/42") is True

    # End-to-end HTTP check: ansatt creates own key, then probes signed/padded PSD2 & mottak URLs.
    cid = _setup_company(client, email="emp-wall-owner-p7@example.no")
    _enable_agent_access(client, cid)
    join_company(client, cid, email="emp-wall-staff-p7@example.no", role="ansatt")
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Ansatt Key", "scopes": ["read"], "approval_scopes": []},
    )
    assert created.status_code == 201, created.text
    key_id = int(created.json()["key"]["id"])

    for suffix in (
        f"/agent-keys/{key_id}/psd2",
        f"/agent-keys/+{key_id}/psd2",
        f"/agent-keys/%20{key_id}/psd2",
        f"/agent-keys/{key_id}/mottak-epost",
        f"/agent-keys/+{key_id}/mottak-epost",
        f"/agent-keys/%20{key_id}/mottak-epost",
    ):
        resp = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}{suffix}",
            json={"allowed": False},
        )
        assert resp.status_code == 403, (suffix, resp.status_code, resp.text)
        assert resp.json()["code"] == "permission_denied", (suffix, resp.text)


# --- 3. Stale membership TOCTOU under Company FOR UPDATE --------------------------


@pytest.mark.asyncio
async def test_key_and_oauth_issuance_recheck_live_role_under_company_lock(
    client: TestClient,
    database_url: str,
) -> None:
    """Concurrent role demotion blocks key/integration/OAuth issuance even with stale membership."""
    cid = _setup_company(client, email="role-toctou-p7@example.no")
    _enable_agent_access(client, cid)

    dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "TOCTOU Client", "redirect_uris": ["https://app.example/cb"]},
    )
    assert dcr.status_code == 201, dcr.text
    client_id = str(dcr.json()["client_id"])
    verifier = "r" * 64
    challenge = oauth_mcp.compute_pkce_s256_challenge(verifier)

    engine, sessions = _make_session_factory(database_url)
    try:
        # 3a. integration_keys.issue_integration_key rejects OWNER -> ADMIN demotion.
        async with sessions() as db_a:
            company = await db_a.get(Company, cid)
            assert company is not None
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None and membership.role is OrganizationRole.OWNER
            user = await db_a.get(User, membership.user_id)
            assert user is not None

            async with sessions() as db_b:
                await db_b.execute(
                    update(CompanyMembership)
                    .where(CompanyMembership.id == membership.id)
                    .values(role=OrganizationRole.ADMIN)
                )
                await db_b.commit()

            with pytest.raises(PermissionDeniedError):
                await integration_keys.issue_integration_key(
                    db_a,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Stale Owner IK",
                    addresses=("203.0.113.5/32",),
                    purpose=IntegrationPurpose.FAKTURA,
                )

        # 3b. agent_keys.issue_key rejects ADMIN -> VIEWER demotion for write scope.
        async with sessions() as db_a:
            company = await db_a.get(Company, cid)
            assert company is not None
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None and membership.role is OrganizationRole.ADMIN
            user = await db_a.get(User, membership.user_id)
            assert user is not None

            async with sessions() as db_b:
                await db_b.execute(
                    update(CompanyMembership)
                    .where(CompanyMembership.id == membership.id)
                    .values(role=OrganizationRole.VIEWER)
                )
                await db_b.commit()

            with pytest.raises(InvalidAgentScopeError):
                await agent_keys.issue_key(
                    db_a,
                    company=company,
                    membership=membership,
                    user=user,
                    name="Stale Write Key",
                    scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
                )

        # 3c. oauth.authorize_oauth rejects concurrent demotion to REVISOR.
        async with sessions() as db_a:
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db_a.get(User, membership.user_id)
            assert user is not None
            user_id = user.id
            # Mint an auth code while VIEWER, then remove membership before exchange.
            issued = await oauth_mcp.authorize_oauth(
                db_a,
                user,
                client_id=client_id,
                company_id=cid,
                redirect_uri="https://app.example/cb",
                scopes=["read"],
                code_challenge=challenge,
            )
            await db_a.commit()

            # Simulate concurrent user deactivation between get_company_for_user and lock.
            async with sessions() as db_b:
                await db_b.execute(
                    update(CompanyMembership)
                    .where(CompanyMembership.id == membership.id)
                    .values(role=OrganizationRole.REVISOR)
                )
                await db_b.commit()

            with pytest.raises(PermissionDeniedError):
                await oauth_mcp.authorize_oauth(
                    db_a,
                    user,
                    client_id=client_id,
                    company_id=cid,
                    redirect_uri="https://app.example/cb",
                    scopes=["read"],
                    code_challenge=challenge,
                )

            # Exchanging the earlier code must also fail now that role is REVISOR.
            with pytest.raises(PermissionDeniedError):
                await oauth_mcp.exchange_oauth_code(
                    db_a,
                    client_id=client_id,
                    code=issued.code,
                    redirect_uri="https://app.example/cb",
                    code_verifier=verifier,
                )
            await db_a.rollback()

            # Soft-deleting user before exchange returns InvalidAuthCodeError.
            async with sessions() as db_b:
                await db_b.execute(
                    update(User).where(User.id == user_id).values(deleted_at=utc_now())
                )
                await db_b.commit()
            with pytest.raises(InvalidAuthCodeError):
                await oauth_mcp.exchange_oauth_code(
                    db_a,
                    client_id=client_id,
                    code=issued.code,
                    redirect_uri="https://app.example/cb",
                    code_verifier=verifier,
                )
    finally:
        await engine.dispose()


# --- 4. PostgreSQL int32 overflow bounds across lookups and MCP args --------------


@pytest.mark.asyncio
async def test_pg_int32_overflow_ids_fail_cleanly_without_db_query(
    client: TestClient,
    database_url: str,
) -> None:
    """Out-of-range int32 IDs (> 2_147_483_647 or < 1) return 404/invalid_params cleanly."""
    cid = _setup_company(client, email="int32-bounds-p7@example.no")
    _enable_agent_access(client, cid)
    hdr = agent_header(client, cid, scopes=("read", "write"))

    overflow_id = 3_000_000_000
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "int32-bounds-p7@example.no"))
            assert user is not None

            for bad_id in (0, -5, overflow_id):
                with pytest.raises(SandboxNotFoundError):
                    await oauth_mcp.reset_sandbox_company(db, user, company_id=bad_id)
                with pytest.raises(SandboxNotFoundError):
                    await oauth_mcp.delete_sandbox_company(db, user, company_id=bad_id)
                with pytest.raises(AgentKeyNotFoundError):
                    await agent_keys.get_key(db, company_id=cid, key_id=bad_id)
                with pytest.raises(AgentKeyNotFoundError):
                    await integration_keys.get_integration_key(db, company_id=cid, key_id=bad_id)

            # resolve_dynamic_key_scope returns None without hitting DB on int32 overflow.
            scope_dict = {
                "type": "http",
                "method": "POST",
                "path": f"/api/v1/companies/{cid}/koblinger/{overflow_id}/synkroniser",
                "headers": [],
                "route": SimpleNamespace(
                    path="/api/v1/companies/{company_id}/koblinger/{connection_id}/synkroniser"
                ),
                "path_params": {"company_id": str(cid), "connection_id": str(overflow_id)},
            }
            req = Request(scope_dict)
            assert await resolve_dynamic_key_scope(req, db, cid) is None
    finally:
        await engine.dispose()

    # MCP tools reject > PG int32 IDs cleanly as invalid_params.
    for tool_name, args in (
        ("get_project_report", {"project_id": overflow_id}),
        (
            "create_invoice_draft",
            {
                "party_id": overflow_id,
                "lines": [{"description": "Test", "quantity": "1", "unit_price": "100"}],
            },
        ),
        (
            "log_my_hours",
            {"project_id": overflow_id, "worked_on": "2026-04-06", "duration": "1:00"},
        ),
        ("start_my_clock", {"project_id": overflow_id, "activity": "Utvikling"}),
    ):
        resp = client.post(
            "/api/v1/mcp",
            headers=hdr,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args},
            },
        )
        assert resp.status_code == 200, resp.text
        res = resp.json()["result"]
        assert res["isError"] is True, (tool_name, res)
        assert res["structuredContent"]["error"] == "invalid_params", (tool_name, res)


# --- 5. MCP employee rollback on TimerError & sanitized TypeError; partial dates --


@pytest.mark.asyncio
async def test_mcp_employee_rolls_back_on_timer_error_and_sanitizes_service_type_error(
    client: TestClient,
    database_url: str,
) -> None:
    """``stop_my_clock`` rolls back on ``TimerError`` and does not leak service ``TypeError``."""
    cid = _setup_company(client, email="mcp-emp-rb-p7@example.no")
    _enable_agent_access(client, cid)
    _ = agent_header(client, cid, scopes=("read", "write"))

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
            assert key is not None
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, key.user_id)
            assert user is not None
            access = agent_keys.KeyAccess(
                key=key, user=user, role=membership.role, company_name=company.name
            )

            # 5a. TimerError inside stop_clock triggers db.rollback().
            rollback_calls = 0
            orig_rollback = db.rollback

            async def _spy_rollback() -> None:
                nonlocal rollback_calls
                rollback_calls += 1
                await orig_rollback()

            async def _fail_timer(*_a: Any, **_kw: Any) -> Any:
                raise InvalidTimerDataError("simulert timerfeil")

            with (
                patch.object(db, "rollback", side_effect=_spy_rollback),
                patch.object(timelister_service, "stop_clock", side_effect=_fail_timer),
            ):
                res = await mcp_employee._call_employee_mcp_tool(
                    db,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name="stop_my_clock",
                    arguments={},
                )
            assert res is not None and res["isError"] is True
            assert res["structuredContent"]["error"] == "timer_error"
            assert rollback_calls == 1

        # 5b & 5c. Fresh session (after rollback above) for TypeError sanitization & partial dates.
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
            assert key is not None
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, key.user_id)
            assert user is not None
            access = agent_keys.KeyAccess(
                key=key, user=user, role=membership.role, company_name=company.name
            )

            # 5b. Unexpected TypeError from stop_clock bubbles to handle_mcp_jsonrpc cleanly.
            async def _fail_type(*_a: Any, **_kw: Any) -> Any:
                raise TypeError("internal_secret_arg_mismatch")

            with patch.object(timelister_service, "stop_clock", side_effect=_fail_type):
                reply = await mcp_server.handle_mcp_jsonrpc(
                    db,
                    payload={
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "tools/call",
                        "params": {"name": "stop_my_clock", "arguments": {}},
                    },
                    access=access,
                )
            assert reply is not None
            tool_res = reply["result"]
            assert tool_res["isError"] is True
            assert tool_res["structuredContent"]["error"] == "invalid_arguments"
            assert "internal_secret_arg_mismatch" not in tool_res["structuredContent"]["detail"]

        # 5c. Fresh session (after 5b rollback) for get_resultat_balanse partial-date checks.
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            key = await db.scalar(select(AgentKey).where(AgentKey.company_id == cid))
            assert key is not None
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, key.user_id)
            assert user is not None
            access = agent_keys.KeyAccess(
                key=key, user=user, role=membership.role, company_name=company.name
            )
            for bad_args in (
                {"from_date": "2025-01-01"},
                {"to_date": "2025-12-31"},
                {"from_date": 20250101, "to_date": "2025-12-31"},
            ):
                r = await mcp_accounting._call_accounting_mcp_tool(
                    db,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name="get_resultat_balanse",
                    arguments=bad_args,
                )
                assert r is not None and r["isError"] is True, (bad_args, r)
                assert r["structuredContent"]["error"] == "invalid_date", (bad_args, r)
    finally:
        await engine.dispose()


# --- 6. Basic Auth + whitespace client_id & evicted committed-claim cleanup -------


@pytest.mark.asyncio
async def test_oauth_basic_auth_with_whitespace_body_client_id_and_evicted_claim_rollback(
    client: TestClient,
    database_url: str,
) -> None:
    """Whitespace body ``client_id`` falls back to Basic Auth; evicted claims roll back cleanly."""
    # 6a. Basic Auth client_id is preserved when form body has whitespace-only client_id.
    basic = base64.b64encode(b"myntos_oc_basic123:").decode("ascii")
    raw_body = b"grant_type=refresh_token&client_id=+++&refresh_token=myntos_rt_x"
    sent = False

    async def _recv() -> dict[str, Any]:
        nonlocal sent
        chunk = b"" if sent else raw_body
        sent = True
        return {"type": "http.request", "body": chunk, "more_body": False}

    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/oauth/token",
            "headers": [
                (b"content-type", b"application/x-www-form-urlencoded"),
                (b"authorization", f"Basic {basic}".encode()),
            ],
        },
        receive=_recv,
    )
    parsed = await oauth_routes._parse_oauth_token_request(req)
    assert not isinstance(parsed, dict)
    assert getattr(parsed, "client_id", None) == "myntos_oc_basic123"

    # 6b. Evicted committed in_progress claim triggers rollback + on_rollback and replays peer.
    cid = _setup_company(client, email="evict-idem-p7@example.no")
    canonical = {"files": [{"filename": "a.pdf", "sha256": "1" * 64, "byte_size": 10}]}
    req_hash = mcp_idempotency.canonical_mcp_request_hash(canonical)
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db_a:
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user_id = membership.user_id

            cleanup_calls = 0

            async def _on_rollback() -> None:
                nonlocal cleanup_calls
                cleanup_calls += 1

            async def _exec_while_peer_evicts() -> dict[str, Any]:
                # Simulate stale-lock takeover: peer deletes our in_progress row and inserts
                # a completed row for the exact same idempotency key before _finalize runs.
                async with sessions() as db_b:
                    await db_b.execute(
                        delete(IdempotencyRecord).where(
                            IdempotencyRecord.company_scope == cid,
                            IdempotencyRecord.idempotency_key == "evicted-key-p7",
                        )
                    )
                    db_b.add(
                        IdempotencyRecord(
                            actor_key=f"user:{user_id}",
                            company_scope=cid,
                            method="MCP",
                            path="mcp:upload_to_mottak",
                            idempotency_key="evicted-key-p7",
                            request_hash=req_hash,
                            state="completed",
                            status_code=200,
                            content_type="application/json",
                            response_body=b'{"uploaded_count": 1, "from_peer": true}',
                            created_at=utc_now(),
                            expires_at=utc_now() + idempotency.IDEMPOTENCY_TTL,
                        )
                    )
                    await db_b.commit()
                return {"uploaded_count": 1, "from_peer": False}

            out = await mcp_idempotency.run_idempotent_mcp_tool(
                db_a,
                company_id=cid,
                user_id=user_id,
                tool_name="upload_to_mottak",
                raw_idempotency_key="evicted-key-p7",
                canonical_request=canonical,
                execute=_exec_while_peer_evicts,
                ok_fn=lambda p, meta=None: {"ok": True, "payload": p},
                err_fn=lambda m, c: {"ok": False, "detail": m, "code": c},
                commit_claim_before_execute=True,
                on_rollback=_on_rollback,
            )
            assert cleanup_calls == 1
            assert out["ok"] is True
            assert out["payload"]["from_peer"] is True
            assert out["payload"]["idempotency_replayed"] is True
    finally:
        await engine.dispose()
