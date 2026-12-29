"""Pass-8 security, concurrency, sandbox & MCP validation tests for ``be-auth-agent-keys``.

Covers:
1. Canonical ``OAuthAuthCode -> AgentKey ASC`` lock ordering in
   ``sandbox.delete_sandbox_company`` and ``agent_keys.stop_keys`` (preventing
   PostgreSQL AB-BA deadlocks with OAuth exchange/revocation and agent-access off).
2. ``sandbox.reset_sandbox_company`` clearing ``PeriodLock`` / ``PeriodLockEvent``,
   reopening closed ``FinancialYear`` rows, and restoring VAT / dissolution flags
   so resetting a sandbox never fails with 409 after testing locks or closing.
3. ``mcp_mottak.call_mottak_mcp_tool`` clearing ``created_doc_ids`` on evicted-claim
   rollback and gating webhook / auto-KI dispatch so replays never fire ghost events.
4. NUL byte (``\\x00``) rejection across OAuth DCR/clients/lookups, agent/integration
   key names, sandbox names, and MCP tool string inputs (preventing PostgreSQL
   500 ``CharacterNotInRepertoireError``).
5. JSON-RPC ``mcp_server`` rejecting falsy non-object ``params`` / ``arguments``
   (``[]``, ``false``, ``0``, ``""``) with ``-32602``, ``create_invoice_draft``
   enforcing string ``due_date``, and ``mcp_idempotency`` bounding stale-lock
   deletes by ``created_at <= cutoff - STALE_LOCK_AFTER``.
"""

from __future__ import annotations

import base64
from datetime import date, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.auth import agent_keys, idempotency, oauth_mcp
from myntos.auth.oauth_mcp import (
    OAuthClientNotFoundError,
    mcp_idempotency,
)
from myntos.auth.oauth_mcp.mcp_mottak import call_mottak_mcp_tool
from myntos.core.clock import oslo_today, utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    AgentKeyStop,
    CompanyMembership,
    IdempotencyRecord,
    User,
)
from myntos.domain.ledger.models import Company, FinancialYear, PeriodLock
from myntos.domain.mottak import auto_ki as mottak_auto_ki
from myntos.domain.webhooks import service as webhook_service
from myntos.storage.base import DocumentStorage
from tests.conftest import agent_header, register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Audit Pass8")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Audit8 {email}"},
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


class _MemStorage(DocumentStorage):
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        del filename, content_type
        key = f"audit-p8-{len(self.blobs) + 1}.pdf"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        del content_type
        self.blobs[key] = content

    async def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


# --- 1. Canonical OAuthAuthCode -> AgentKey ASC lock order -----------------------


@pytest.mark.asyncio
async def test_sandbox_delete_respects_canonical_oauth_code_before_agent_key_lock_order(
    client: TestClient,
    database_url: str,
) -> None:
    """``delete_sandbox_company`` deletes ``OAuthAuthCode`` before locking ``AgentKey ASC``."""
    register(client, email="sb-lock-p8@example.no", full_name="Pass8 Sandbox")
    sb_res = write(client, "POST", "/api/v1/sandbox", json={"name": "Lock Sandbox AS"})
    assert sb_res.status_code == 201, sb_res.text
    sb_id = int(sb_res.json()["company_id"])

    # Issue a live key inside the sandbox so AgentKey rows exist during deletion.
    k_res = write(
        client,
        "POST",
        f"/api/v1/companies/{sb_id}/agent-keys",
        json={"name": "SB Key", "scopes": ["read"], "approval_scopes": []},
    )
    assert k_res.status_code == 201, k_res.text

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "sb-lock-p8@example.no"))
            assert user is not None

            sql_log: list[str] = []
            orig_execute = db.execute
            orig_scalars = db.scalars

            async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                sql_log.append(" ".join(str(stmt).lower().split()))
                return await orig_execute(stmt, *args, **kwargs)

            async def _spy_scalars(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                sql_log.append(" ".join(str(stmt).lower().split()))
                return await orig_scalars(stmt, *args, **kwargs)

            with (
                patch.object(db, "execute", side_effect=_spy_execute),
                patch.object(db, "scalars", side_effect=_spy_scalars),
            ):
                await oauth_mcp.delete_sandbox_company(db, user, company_id=sb_id)

            del_code_idx = next(
                i for i, s in enumerate(sql_log) if s.startswith("delete from oauth_auth_code")
            )
            key_lock_idx = next(
                i
                for i, s in enumerate(sql_log)
                if "from agent_key" in s and "order by agent_key.id asc" in s and "for update" in s
            )
            assert del_code_idx < key_lock_idx, sql_log
            # No premature UPDATE agent_key before DELETE FROM oauth_auth_code.
            assert not any(s.startswith("update agent_key") for s in sql_log[:del_code_idx]), (
                sql_log
            )

        async with sessions() as db_check:
            assert await db_check.get(Company, sb_id) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_agent_keys_stop_keys_locks_rows_in_ascending_id_order(
    client: TestClient,
    database_url: str,
) -> None:
    """``agent_keys.stop_keys`` locks matching ``AgentKey`` rows in ``id ASC`` order first."""
    cid = _setup_company(client, email="stop-asc-p8@example.no")
    _enable_agent_access(client, cid)
    for idx in (1, 2):
        r = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/agent-keys",
            json={"name": f"Key {idx}", "scopes": ["read"], "approval_scopes": []},
        )
        assert r.status_code == 201, r.text

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            sql_log: list[str] = []
            orig_execute = db.execute
            orig_scalars = db.scalars

            async def _spy_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                sql_log.append(" ".join(str(stmt).lower().split()))
                return await orig_execute(stmt, *args, **kwargs)

            async def _spy_scalars(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                sql_log.append(" ".join(str(stmt).lower().split()))
                return await orig_scalars(stmt, *args, **kwargs)

            with (
                patch.object(db, "execute", side_effect=_spy_execute),
                patch.object(db, "scalars", side_effect=_spy_scalars),
            ):
                stopped = await agent_keys.stop_keys(
                    db, reason=AgentKeyStop.ACCESS_OFF, company_id=cid
                )
                await db.commit()

            assert len(stopped) == 2
            lock_idx = next(
                i
                for i, s in enumerate(sql_log)
                if "from agent_key" in s and "order by agent_key.id asc" in s and "for update" in s
            )
            upd_idx = next(i for i, s in enumerate(sql_log) if s.startswith("update agent_key"))
            assert lock_idx < upd_idx, sql_log
    finally:
        await engine.dispose()


# --- 2. Sandbox reset succeeds after period locks, closed year, and VAT edits ----


def test_sandbox_reset_succeeds_after_period_lock_closed_year_and_vat_mutation(
    client: TestClient,
    database_url: str,
) -> None:
    """Resetting a sandbox clears period locks, reopens closed years, and restores VAT flags."""
    register(client, email="sb-locks-p8@example.no", full_name="Pass8 Reset")
    sb_res = write(client, "POST", "/api/v1/sandbox", json={"name": "Locked Sandbox AS"})
    assert sb_res.status_code == 201, sb_res.text
    sb_id = int(sb_res.json()["company_id"])
    this_year = oslo_today().year

    # Lock January through March of the current year (the exact months seeded on reset).
    for month in (1, 2, 3):
        lock_res = write(
            client,
            "POST",
            f"/api/v1/companies/{sb_id}/periodelas/laas",
            json={"aar": this_year, "maaned": month, "note": "Sandbox test lock"},
        )
        assert lock_res.status_code in (200, 201), lock_res.text

    # Also simulate closed financial year, disabled VAT registration, and wound_up_on.
    import asyncio

    async def _mutate_state() -> None:
        engine, sessions = _make_session_factory(database_url)
        try:
            async with sessions() as db:
                await db.execute(
                    update(FinancialYear)
                    .where(FinancialYear.company_id == sb_id, FinancialYear.year == this_year)
                    .values(closed_at=utc_now())
                )
                await db.execute(
                    update(Company)
                    .where(Company.id == sb_id)
                    .values(vat_registered=False, wound_up_on=date(this_year, 1, 1))
                )
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(_mutate_state())

    # Reset MUST succeed cleanly (200) and re-seed 5 cash-flow vouchers.
    reset_res = write(client, "POST", f"/api/v1/sandbox/{sb_id}/nullstill")
    assert reset_res.status_code == 200, reset_res.text
    assert reset_res.json()["last_reset_at"] is not None

    vouchers = client.get(f"/api/v1/companies/{sb_id}/cashflow").json()
    assert len(vouchers) == 5

    async def _verify_clean() -> None:
        engine, sessions = _make_session_factory(database_url)
        try:
            async with sessions() as db:
                locks = list(
                    await db.scalars(select(PeriodLock).where(PeriodLock.company_id == sb_id))
                )
                assert locks == []
                fy = await db.scalar(
                    select(FinancialYear).where(
                        FinancialYear.company_id == sb_id, FinancialYear.year == this_year
                    )
                )
                assert fy is not None and fy.closed_at is None
                co = await db.get(Company, sb_id)
                assert co is not None
                assert co.vat_registered is True
                assert co.wound_up_on is None
        finally:
            await engine.dispose()

    asyncio.run(_verify_clean())


# --- 3. MCP upload_to_mottak evicted-claim replay suppresses ghost webhooks/KI ---


@pytest.mark.asyncio
async def test_mcp_mottak_upload_evicted_claim_replay_does_not_fire_ghost_webhooks_or_auto_ki(
    client: TestClient,
    database_url: str,
) -> None:
    """When an evicted claim rolls back and replays a peer, no ghost webhooks/auto-KI fire."""
    cid = _setup_company(client, email="mottak-ghost-p8@example.no")
    _enable_agent_access(client, cid)
    pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    pdf_b64 = base64.b64encode(pdf_bytes).decode("ascii")
    storage = _MemStorage()

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db_a:
            company = await db_a.get(Company, cid)
            assert company is not None
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db_a.get(User, membership.user_id)
            assert user is not None
            issued = await agent_keys.issue_key(
                db_a,
                company=company,
                membership=membership,
                user=user,
                name="Ghost Check Bot",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            await db_a.commit()
            key = await db_a.get(AgentKey, issued.key.id)
            assert key is not None
            access = agent_keys.KeyAccess(
                key=key, user=user, role=membership.role, company_name=company.name
            )

            import hashlib

            canonical = {
                "note": None,
                "files": [
                    {
                        "filename": "kvittering.pdf",
                        "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
                        "byte_size": len(pdf_bytes),
                    }
                ],
            }
            req_hash = mcp_idempotency.canonical_mcp_request_hash(canonical)
            orig_upload = __import__(
                "myntos.domain.mottak.service", fromlist=["upload_mail_documents"]
            ).upload_mail_documents

            async def _upload_while_peer_evicts(*args: Any, **kwargs: Any) -> Any:
                # Evict via db_b BEFORE orig_upload begins writing on SQLite (matching
                # real Postgres concurrency where peer evicts during Phase 1 R2 upload
                # while db_a holds no transaction after release_db_before_io).
                async with sessions() as db_b:
                    await db_b.execute(
                        delete(IdempotencyRecord).where(
                            IdempotencyRecord.company_scope == cid,
                            IdempotencyRecord.idempotency_key == "ghost-evict-p8",
                        )
                    )
                    db_b.add(
                        IdempotencyRecord(
                            actor_key=f"user:{user.id}",
                            company_scope=cid,
                            method="MCP",
                            path="mcp:upload_to_mottak",
                            idempotency_key="ghost-evict-p8",
                            request_hash=req_hash,
                            state="completed",
                            status_code=200,
                            content_type="application/json",
                            response_body=(
                                b'{"company_id": 1, "uploaded_count": 1, "documents": []}'
                            ),
                            created_at=utc_now(),
                            expires_at=utc_now() + idempotency.IDEMPOTENCY_TTL,
                        )
                    )
                    await db_b.commit()
                return await orig_upload(*args, **kwargs)

            fake_request = Request(
                {"type": "http", "method": "POST", "path": "/api/v1/mcp", "headers": []}
            )
            bg = BackgroundTasks()
            webhook_spy = AsyncMock()
            ki_spy = AsyncMock()

            with (
                patch(
                    "myntos.auth.oauth_mcp.mcp_mottak.mottak_service.upload_mail_documents",
                    side_effect=_upload_while_peer_evicts,
                ),
                patch.object(webhook_service, "schedule_event", webhook_spy),
                patch.object(mottak_auto_ki, "schedule_mottak_auto_analysis", ki_spy),
            ):
                res = await call_mottak_mcp_tool(
                    db_a,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name="upload_to_mottak",
                    arguments={
                        "idempotency_key": "ghost-evict-p8",
                        "files": [{"filename": "kvittering.pdf", "content_base64": pdf_b64}],
                    },
                    ok_fn=lambda p, meta=None: {"isError": False, "structuredContent": p},
                    err_fn=lambda m, c: {"isError": True, "structuredContent": {"error": c}},
                    storage=storage,
                    request=fake_request,
                    background=bg,
                )

            assert res is not None and res["isError"] is False
            assert res["structuredContent"]["idempotency_replayed"] is True
            # Rolled-back blobs cleaned up and ZERO ghost webhooks or auto-KI scheduled!
            assert storage.blobs == {}
            assert webhook_spy.await_count == 0
            assert ki_spy.await_count == 0
    finally:
        await engine.dispose()


# --- 4. NUL byte rejection across OAuth, keys, sandbox, and MCP tools ------------


@pytest.mark.asyncio
async def test_nul_bytes_rejected_across_oauth_keys_sandbox_and_mcp_tools(
    client: TestClient,
    database_url: str,
) -> None:
    """NUL bytes (``\\x00``) are rejected cleanly before hitting PostgreSQL."""
    # Public DCR client_name with NUL byte -> 400 invalid_client_metadata.
    dcr_nul = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Evil\x00Bot", "redirect_uris": ["https://app.example/cb"]},
    )
    assert dcr_nul.status_code == 400, dcr_nul.text
    assert dcr_nul.json()["error"] == "invalid_client_metadata"

    cid = _setup_company(client, email="nul-guard-p8@example.no")
    _enable_agent_access(client, cid)

    # Signed-in OAuth client name with NUL byte -> 400.
    oc_nul = write(
        client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "Bad\x00Client", "redirect_uris": ["https://app.example/cb"]},
    )
    assert oc_nul.status_code == 400, oc_nul.text

    # OAuth client_id lookup with NUL byte fails with 404 WITHOUT executing SQL.
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            user = await db.scalar(select(User).where(User.email == "nul-guard-p8@example.no"))
            assert user is not None
            db_hit = False
            orig_scalar = db.scalar

            async def _no_db(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal db_hit
                db_hit = True
                return await orig_scalar(stmt, *args, **kwargs)

            with patch.object(db, "scalar", side_effect=_no_db):
                with pytest.raises(OAuthClientNotFoundError):
                    await oauth_mcp.get_active_oauth_client(db, "myntos_oc_\x00bad")
                with pytest.raises(OAuthClientNotFoundError):
                    await oauth_mcp.revoke_oauth_client(db, user, client_id="myntos_oc_\x00bad")
                with pytest.raises(OAuthClientNotFoundError):
                    await oauth_mcp.authorize_oauth(
                        db,
                        user,
                        client_id="myntos_oc_\x00bad",
                        company_id=cid,
                        redirect_uri="https://app.example/cb",
                        scopes=["read"],
                        code_challenge=oauth_mcp.compute_pkce_s256_challenge("v" * 48),
                    )
            assert db_hit is False
    finally:
        await engine.dispose()

    # Agent key, integration key, and sandbox names with NUL byte -> 422 / 400.
    ak_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Key\x00Name", "scopes": ["read"]},
    )
    assert ak_nul.status_code == 422, ak_nul.text

    ik_nul = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/integrasjonsnokler",
        json={"name": "IK\x00Name", "allowed_ips": ["203.0.113.5"], "purpose": "faktura"},
    )
    assert ik_nul.status_code == 422, ik_nul.text

    sb_nul = write(client, "POST", "/api/v1/sandbox", json={"name": "Sand\x00AS"})
    assert sb_nul.status_code == 422, sb_nul.text
    assert sb_nul.json()["code"] == "invalid_sandbox_request"

    # MCP accounting & employee tools reject NUL bytes cleanly with invalid_params.
    hdr = agent_header(client, cid, scopes=("read", "write"))
    mcp_cases = [
        ("list_vouchers", {"search": "test\x00nul"}),
        ("list_invoices", {"search": "inv\x00nul"}),
        ("list_purchases", {"search": "sup\x00nul"}),
        (
            "create_invoice_draft",
            {
                "buyer_name": "Kunde\x00AS",
                "lines": [{"description": "Time", "quantity": "1", "unit_price": "100"}],
            },
        ),
        (
            "create_invoice_draft",
            {
                "buyer_name": "Kunde AS",
                "lines": [{"description": "Time\x00x", "quantity": "1", "unit_price": "100"}],
            },
        ),
        (
            "log_my_hours",
            {
                "project_id": 1,
                "worked_on": "2026-04-06",
                "duration": "1:00",
                "activity": "Dev\x00x",
            },
        ),
        ("start_my_clock", {"project_id": 1, "activity": "Dev\x00x"}),
        ("stop_my_clock", {"description": "Done\x00x"}),
    ]
    for idx, (tool_name, args) in enumerate(mcp_cases, start=1):
        resp = client.post(
            "/api/v1/mcp",
            headers=hdr,
            json={
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": args},
            },
        )
        assert resp.status_code == 200, (tool_name, resp.text)
        res = resp.json()["result"]
        assert res["isError"] is True, (tool_name, res)
        assert res["structuredContent"]["error"] == "invalid_params", (tool_name, res)


# --- 5. JSON-RPC falsy non-dict params/arguments, strict due_date & stale lock ---


def test_mcp_server_rejects_falsy_non_object_params_and_arguments_and_strict_due_date(
    client: TestClient,
) -> None:
    """Falsy non-object JSON-RPC ``params``/``arguments`` get -32602; ``due_date`` must be str."""
    cid = _setup_company(client, email="mcp-jsonrpc-p8@example.no")
    _enable_agent_access(client, cid)
    hdr = agent_header(client, cid, scopes=("read", "write"))

    bad_falsy: tuple[Any, ...] = ([], False, 0, "")
    for bad_params in bad_falsy:
        r = client.post(
            "/api/v1/mcp",
            headers=hdr,
            json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": bad_params},
        )
        assert r.status_code == 200, r.text
        assert r.json()["error"]["code"] == -32602, (bad_params, r.json())

    for bad_args in bad_falsy:
        r = client.post(
            "/api/v1/mcp",
            headers=hdr,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "list_invoices", "arguments": bad_args},
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["error"]["code"] == -32602, (bad_args, r.json())

    # Omitted or null params/arguments still work cleanly.
    null_ok = client.post(
        "/api/v1/mcp",
        headers=hdr,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "list_deadlines", "arguments": None},
        },
    )
    assert null_ok.status_code == 200 and null_ok.json()["result"]["isError"] is False

    # Non-string due_date (integer 20260501) is rejected; whitespace-padded ISO string works.
    bad_due = client.post(
        "/api/v1/mcp",
        headers=hdr,
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "create_invoice_draft",
                "arguments": {
                    "buyer_name": "Kunde AS",
                    "due_date": 20260501,
                    "lines": [{"description": "Time", "quantity": "1", "unit_price": "100"}],
                },
            },
        },
    )
    assert bad_due.status_code == 200
    assert bad_due.json()["result"]["isError"] is True
    assert bad_due.json()["result"]["structuredContent"]["error"] == "invalid_date"

    good_due = client.post(
        "/api/v1/mcp",
        headers=hdr,
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "create_invoice_draft",
                "arguments": {
                    "buyer_name": "Kunde AS",
                    "due_date": " 2026-05-01 ",
                    "lines": [{"description": "Time", "quantity": "1", "unit_price": "100"}],
                },
            },
        },
    )
    assert good_due.status_code == 200
    assert good_due.json()["result"]["isError"] is False


@pytest.mark.asyncio
async def test_mcp_idempotency_stale_lock_delete_preserves_refreshed_in_progress_row(
    client: TestClient,
    database_url: str,
) -> None:
    """Stale-lock cleanup refuses to delete a row whose ``created_at`` was just refreshed."""
    cid = _setup_company(client, email="idem-refresh-p8@example.no")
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
                idempotency_key="refreshed-lock-p8",
                request_hash=req_hash,
                state="in_progress",
                created_at=utc_now() - timedelta(minutes=20),
                expires_at=utc_now() + timedelta(hours=23),
            )
            db.add(stale)
            await db.commit()
            stale_id = stale.id

        async with sessions() as db_a:
            refreshed_once = False
            orig_scalar = db_a.scalar

            async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal refreshed_once
                res = await orig_scalar(stmt, *args, **kwargs)
                if not refreshed_once and isinstance(res, IdempotencyRecord) and res.id == stale_id:
                    refreshed_once = True
                    # Simulate peer refreshing created_at (active heartbeat) before delete runs.
                    async with sessions() as db_b:
                        await db_b.execute(
                            update(IdempotencyRecord)
                            .where(IdempotencyRecord.id == stale_id)
                            .values(created_at=utc_now())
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
                    raw_idempotency_key="refreshed-lock-p8",
                    canonical_request=canonical,
                    execute=_exec,
                    ok_fn=lambda p, meta=None: {"ok": True, "payload": p},
                    err_fn=lambda m, c: {"ok": False, "detail": m, "code": c},
                )
            assert exec_calls == 0
            assert out["ok"] is False
            assert out["code"] == "idempotency_in_progress"
    finally:
        await engine.dispose()
