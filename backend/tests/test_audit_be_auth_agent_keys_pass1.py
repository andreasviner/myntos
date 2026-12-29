"""Pass-1 security & reliability audit regression tests for ``be-auth-agent-keys``.

Covers:
1. ``POST /api/v1/mcp`` refusal handling after ``db.rollback()`` (no ``MissingGreenlet`` 500,
   atomic key suspension on refusal burst).
2. ``POST /api/v1/mcp`` pre-buffer 2 MiB body cap for keys without write upload capability.
3. ``upload_to_mottak`` idempotency retry after rollback (no expired ``access.user`` crash).
4. ``mcp_idempotency`` concurrent expired/stale claim replacement (core DELETE, no StaleDataError).
5. ``create_invoice_draft`` 500-line cap and string description validation.
6. ``exchange_connection_key`` concurrent revocation guard + closed-company refusal in
   ``_require_usable``.
7. ``PUT /companies/{id}/agent-access`` unconditional key revocation when ``enabled=False``.
8. ``GET /api/v1/agent/me`` 2FA refusal counting via ``refuse_key``.
9. ``enforce_company_access_gates`` / ``_company_subpath`` path-normalization & ``ansatt``
   structural wall blocking ``/godkjenninger/innsending``, ``/agent-keys/{id}/psd2``, and
   ``/agent-keys/{id}/mottak-epost``.
10. ``POST /api/v1/oauth/register`` pre-DB rate-limit dependency.
11. OAuth 2.1 ``validate_redirect_uri`` (empty fragment ``#``, port 0, C1 controls),
    RFC 8707 ``_validate_resource_indicator`` (fragment/query/userinfo), ``_trusted_api_base``
    (HTTPS forged port stripping & arbitrary subdomain rejection), and ``POST /api/v1/oauth/token``
    (duplicate form params & conflicting Basic Auth vs body ``client_id``).
"""

from __future__ import annotations

import base64
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from myntos.api.deps_key_admission import (
    _company_subpath,
    _is_allowed_employee_path,
)
from myntos.api.v1.oauth_mcp import discovery, oauth_routes
from myntos.auth import agent_keys, rate_limit
from myntos.auth.oauth_mcp import (
    ACCOUNTING_MCP_TOOLS,
    InvalidOAuthRequestError,
    mcp_accounting,
    mcp_idempotency,
    mcp_server,
    validate_redirect_uri,
)
from myntos.auth.oauth_mcp.mcp_mottak import call_mottak_mcp_tool
from myntos.core.clock import utc_now
from myntos.core.config import get_settings
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.identity.errors import AgentKeyStoppedError, PermissionDeniedError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    IdempotencyRecord,
    User,
)
from myntos.domain.ledger.models import Company
from myntos.storage.base import DocumentStorage
from tests.conftest import register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Audit Pass1")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Audit {email}"},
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
        json={"name": "Audit Bot", "scopes": scopes, "approval_scopes": []},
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


class _MemStorage(DocumentStorage):
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def save(self, *, content: bytes, filename: str, content_type: str) -> str:
        del filename, content_type
        key = f"audit-p1-{len(self.blobs) + 1}.pdf"
        self.blobs[key] = content
        return key

    async def load(self, key: str) -> bytes:
        return self.blobs[key]

    async def save_derived(self, key: str, *, content: bytes, content_type: str) -> None:
        del content_type
        self.blobs[key] = content

    async def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


# --- 1. MCP rollback refusal handling (no MissingGreenlet) ------------------------


def test_mcp_post_rollback_refusal_does_not_crash_missing_greenlet_and_stops_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Domain error causing ``db.rollback()`` inside MCP tools/call never triggers 500."""
    cid = _setup_company(client, email="mcp-rollback-p1@example.no")
    _enable_agent_access(client, cid)
    _key_id, token, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    monkeypatch.setenv("AGENT_KEY_REFUSALS_BEFORE_SUSPENSION", "2")
    get_settings.cache_clear()
    agent_keys.forget_counts()
    try:

        async def _raise_perm(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise PermissionDeniedError("denied inside tool")

        with patch.object(mcp_server, "_call_mcp_tool", side_effect=_raise_perm):
            for req_id in (1, 2):
                resp = client.post(
                    "/api/v1/mcp",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "method": "tools/call",
                        "params": {"name": "get_company_overview", "arguments": {}},
                    },
                )
                assert resp.status_code == 200, resp.text
                body = resp.json()
                assert body["result"]["isError"] is True
                assert body["result"]["structuredContent"]["error"] == "permission_denied"

        # After hitting threshold=2, the key must now be stopped (401 invalid_agent_token).
        after = client.post(
            "/api/v1/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 3, "method": "ping"},
        )
        assert after.status_code == 401, after.text
    finally:
        monkeypatch.delenv("AGENT_KEY_REFUSALS_BEFORE_SUSPENSION", raising=False)
        get_settings.cache_clear()
        agent_keys.forget_counts()


# --- 2. MCP pre-buffer 2 MiB cap for non-upload keys ------------------------------


def test_mcp_read_only_key_refused_over_2mb_before_35mb_buffer(client: TestClient) -> None:
    """Read-only key cannot use the 35 MiB upload_to_mottak envelope."""
    cid = _setup_company(client, email="mcp-2mb-p1@example.no")
    _enable_agent_access(client, cid)
    _key_id, token, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    prefix = (
        b'{"jsonrpc":"2.0","id":1,"method":"tools/call",'
        b'"params":{"name":"upload_to_mottak","arguments":{"pad":"'
    )
    oversized = prefix + (b"A" * (2 * 1024 * 1024 + 2048)) + b'"}}}'
    resp = client.post(
        "/api/v1/mcp",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        content=oversized,
    )
    assert resp.status_code == 413, resp.text
    assert resp.json()["code"] == "request_too_large"


# --- 3. MCP mottak upload idempotency retry after rollback ------------------------


@pytest.mark.asyncio
async def test_mcp_mottak_upload_idempotency_retry_after_rollback_preserves_uploader(
    client: TestClient,
    database_url: str,
) -> None:
    """IntegrityError rollback during claim retry never expires ``access.user`` before upload."""
    cid = _setup_company(client, email="mcp-mottak-retry@example.no")
    engine, sessions = _make_session_factory(database_url)
    pdf_b64 = base64.b64encode(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n").decode("ascii")
    storage = _MemStorage()

    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None
            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Retry Bot",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            await db.commit()
            key = await db.get(AgentKey, issued.key.id)
            assert key is not None
            access = agent_keys.KeyAccess(
                key=key,
                user=user,
                role=membership.role,
                company_name=company.name,
            )

            real_commit = db.commit
            failed_once = False

            async def _flaky_first_claim_commit() -> None:
                nonlocal failed_once
                if not failed_once:
                    failed_once = True
                    raise IntegrityError("INSERT", {}, Exception("unique violation"))
                await real_commit()

            with patch.object(db, "commit", side_effect=_flaky_first_claim_commit):
                res = await call_mottak_mcp_tool(
                    db,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name="upload_to_mottak",
                    arguments={
                        "idempotency_key": "p1-retry-key-1",
                        "files": [{"filename": "kvittering.pdf", "content_base64": pdf_b64}],
                    },
                    ok_fn=lambda payload, meta=None: {"ok": True, "payload": payload},
                    err_fn=lambda msg, code: {"ok": False, "detail": msg, "code": code},
                    storage=storage,
                )
            assert res is not None and res["ok"] is True, res
            assert res["payload"]["uploaded_count"] == 1
    finally:
        await engine.dispose()


# --- 4. MCP idempotency stale replacement without StaleDataError ------------------


@pytest.mark.asyncio
async def test_mcp_idempotency_expired_replacement_survives_concurrent_delete(
    client: TestClient,
    database_url: str,
) -> None:
    """Deleting an expired claim via core DELETE does not fail if already deleted concurrently."""
    cid = _setup_company(client, email="mcp-idem-stale@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user_id = membership.user_id
            old = IdempotencyRecord(
                actor_key=f"user:{user_id}",
                company_scope=cid,
                method="MCP",
                path="mcp:create_invoice_draft",
                idempotency_key="stale-race-key",
                request_hash="a" * 64,
                state="completed",
                status_code=200,
                content_type="application/json",
                response_body=b'{"id": 1}',
                created_at=utc_now() - timedelta(days=2),
                expires_at=utc_now() - timedelta(days=1),
            )
            db.add(old)
            await db.commit()
            old_id = old.id

        async with sessions() as db_a:
            # Intercept execute so another session deletes ``old`` right after db_a reads it.
            deleted_by_peer = False
            orig_scalar = db_a.scalar

            async def _spy_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                nonlocal deleted_by_peer
                res = await orig_scalar(stmt, *args, **kwargs)
                if not deleted_by_peer and isinstance(res, IdempotencyRecord) and res.id == old_id:
                    deleted_by_peer = True
                    async with sessions() as db_b:
                        await db_b.execute(
                            delete(IdempotencyRecord).where(IdempotencyRecord.id == old_id)
                        )
                        await db_b.commit()
                return res

            async def _exec() -> dict[str, Any]:
                return {"id": 99}

            with patch.object(db_a, "scalar", side_effect=_spy_scalar):
                out = await mcp_idempotency.run_idempotent_mcp_tool(
                    db_a,
                    company_id=cid,
                    user_id=user_id,
                    tool_name="create_invoice_draft",
                    raw_idempotency_key="stale-race-key",
                    canonical_request={"lines": [{"description": "Test"}]},
                    execute=_exec,
                    ok_fn=lambda p, meta=None: {"ok": True, "payload": p},
                    err_fn=lambda m, c: {"ok": False, "detail": m, "code": c},
                )
            assert out["ok"] is True
            assert out["payload"]["id"] == 99
    finally:
        await engine.dispose()


# --- 5. MCP create_invoice_draft 500-line cap & string description ----------------


@pytest.mark.asyncio
async def test_mcp_create_invoice_draft_caps_lines_at_500_and_requires_string_desc(
    client: TestClient,
    database_url: str,
) -> None:
    """MCP ``create_invoice_draft`` enforces the 500-line ceiling and string descriptions."""
    draft_tool = next(t for t in ACCOUNTING_MCP_TOOLS if t["name"] == "create_invoice_draft")
    assert draft_tool["inputSchema"]["properties"]["lines"]["maxItems"] == 500

    cid = _setup_company(client, email="mcp-lines-cap@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None
            issued = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Draft Cap Bot",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            await db.commit()
            access = agent_keys.KeyAccess(
                key=issued.key,
                user=user,
                role=membership.role,
                company_name=company.name,
            )

            too_many = await mcp_accounting._call_accounting_mcp_tool(
                db,
                access=access,
                company=company,
                membership=membership,
                tool_name="create_invoice_draft",
                arguments={
                    "buyer_name": "Kunde AS",
                    "lines": [
                        {"description": f"Linje {i}", "quantity": "1", "unit_price": "10"}
                        for i in range(501)
                    ],
                },
            )
            assert too_many is not None and too_many["isError"] is True
            assert too_many["structuredContent"]["error"] == "invalid_params"

            non_str_desc = await mcp_accounting._call_accounting_mcp_tool(
                db,
                access=access,
                company=company,
                membership=membership,
                tool_name="create_invoice_draft",
                arguments={
                    "buyer_name": "Kunde AS",
                    "lines": [
                        {"description": {"bad": 1}, "quantity": "1", "unit_price": "10"},
                    ],
                },
            )
            assert non_str_desc is not None and non_str_desc["isError"] is True
            assert non_str_desc["structuredContent"]["error"] == "invalid_params"
    finally:
        await engine.dispose()


# --- 6. Connection key exchange TOCTOU & closed-company guard ---------------------


@pytest.mark.asyncio
async def test_exchange_connection_key_rejects_concurrent_revocation_and_closed_company(
    client: TestClient,
    database_url: str,
) -> None:
    """``exchange_connection_key`` refuses concurrently revoked keys and closed companies."""
    cid = _setup_company(client, email="ck-toctou-p1@example.no")
    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db:
            company = await db.get(Company, cid)
            assert company is not None
            company.agent_access_enabled = True
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None

            # Case 1: Key hydrated in session, then revoked concurrently in another session.
            issued1 = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Race Key 1",
                scopes=frozenset({AgentKeyScope.READ}),
            )
            issued2 = await agent_keys.issue_key(
                db,
                company=company,
                membership=membership,
                user=user,
                name="Closed Co Key",
                scopes=frozenset({AgentKeyScope.READ}),
            )
            await db.commit()
            ck1 = issued1.connection_key
            ck1_id = issued1.key.id
            ck2 = issued2.connection_key

        async with sessions() as db_a:
            # Hydrate stale key in identity map before concurrent revocation.
            stale = await db_a.get(AgentKey, ck1_id)
            assert stale is not None and stale.revoked_at is None

            async with sessions() as db_b:
                await db_b.execute(
                    update(AgentKey).where(AgentKey.id == ck1_id).values(revoked_at=utc_now())
                )
                await db_b.commit()

            with pytest.raises(AgentKeyStoppedError):
                await agent_keys.exchange_connection_key(db_a, ck1, client="test")

        # Case 2: Company closed_at set without revoking key -> _require_usable refuses.
        async with sessions() as db_c:
            await db_c.execute(update(Company).where(Company.id == cid).values(closed_at=utc_now()))
            await db_c.commit()
            with pytest.raises(AgentKeyStoppedError):
                await agent_keys.exchange_connection_key(db_c, ck2, client="test")
    finally:
        await engine.dispose()


# --- 7. agent-access OFF stops keys unconditionally -------------------------------


@pytest.mark.asyncio
async def test_set_agent_access_false_stops_live_keys_unconditionally(
    client: TestClient,
    database_url: str,
) -> None:
    """``PUT /agent-access {enabled: false}`` stops live keys even if flag was already False."""
    cid = _setup_company(client, email="access-off-p1@example.no")
    _enable_agent_access(client, cid)
    key_id, token, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    engine, sessions = _make_session_factory(database_url)
    try:
        # Simulate a stale flag flip leaving an unrevoked key behind.
        async with sessions() as db:
            await db.execute(
                update(Company).where(Company.id == cid).values(agent_access_enabled=False)
            )
            await db.commit()

        res = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-access",
            json={"enabled": False},
        )
        assert res.status_code == 200, res.text

        async with sessions() as db:
            row = await db.get(AgentKey, key_id)
            assert row is not None and row.revoked_at is not None

        # Turning access back on must NOT revive the key.
        _enable_agent_access(client, cid)
        me = client.get("/api/v1/agent/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 401
    finally:
        await engine.dispose()


# --- 8. GET /api/v1/agent/me counts 2FA refusals ----------------------------------


def test_agent_me_counts_2fa_refusal_and_suspends_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mandatory 2FA refusals on ``GET /api/v1/agent/me`` count toward key suspension."""
    cid = _setup_company(client, email="me-2fa-refusal@example.no")
    _enable_agent_access(client, cid)
    _key_id, token, _refresh = _issue_and_exchange(client, cid, scopes=["read"])

    monkeypatch.setenv("AGENT_KEY_REFUSALS_BEFORE_SUSPENSION", "2")
    get_settings.cache_clear()
    agent_keys.forget_counts()
    try:
        from myntos.auth import passkeys as passkey_auth
        from myntos.domain.identity.errors import TwoFactorRequiredError

        async def _require_2fa(*_args: Any, **_kwargs: Any) -> None:
            raise TwoFactorRequiredError("2fa required")

        with patch.object(passkey_auth, "assert_company_2fa_satisfied", side_effect=_require_2fa):
            for _ in range(2):
                r = client.get("/api/v1/agent/me", headers={"Authorization": f"Bearer {token}"})
                assert r.status_code == 403, r.text
                assert r.json()["code"] == "two_factor_required"

        # Key is now stopped even once 2FA check stops raising.
        r_after = client.get("/api/v1/agent/me", headers={"Authorization": f"Bearer {token}"})
        assert r_after.status_code == 401, r_after.text
    finally:
        monkeypatch.delenv("AGENT_KEY_REFUSALS_BEFORE_SUSPENSION", raising=False)
        get_settings.cache_clear()
        agent_keys.forget_counts()


# --- 9. Zero-books path-wall normalization & employee forbidden subpaths ----------


def test_company_subpath_and_employee_wall_block_traversal_and_books_subpaths() -> None:
    """Path normalization rejects dot segments, ``//``, prefix collisions, and books subpaths."""
    assert _company_subpath("/api/v1/companies/1", 1) == ""
    assert _company_subpath("/api/v1/companies/1/", 1) == ""
    assert _company_subpath("/api/v1/companies/1/faktura", 1) == "/faktura"
    assert _company_subpath("/api/v1/companies/1/faktura/", 1) == "/faktura"

    # Non-canonical / traversal / prefix-collision paths must fail closed (None).
    assert _company_subpath("/api/v1/companies/01/faktura", 1) is None
    assert _company_subpath("/api/v1/companies/+1/faktura", 1) is None
    assert _company_subpath("/api/v1/companies/10/faktura", 1) is None
    assert _company_subpath("/api/v1/companies/1//ansatt", 1) is None
    assert _company_subpath("/api/v1/companies/1/ansatt/../cashflow", 1) is None
    assert _company_subpath("/api/v1/companies/1/./ansatt", 1) is None

    # Books-only subpaths under /godkjenninger and /agent-keys are denied for ansatt.
    assert _is_allowed_employee_path("POST", "/godkjenninger/innsending") is False
    assert _is_allowed_employee_path("PUT", "/agent-keys/42/psd2") is False
    assert _is_allowed_employee_path("PUT", "/agent-keys/42/mottak-epost") is False
    # Normal employee self-service paths remain permitted (case-insensitive verb).
    assert _is_allowed_employee_path("get", "") is True
    assert _is_allowed_employee_path("get", "/sikkerhet/2fa-policy") is True
    assert _is_allowed_employee_path("GET", "/agent-keys") is True
    assert _is_allowed_employee_path("POST", "/agent-keys") is True
    assert _is_allowed_employee_path("DELETE", "/agent-keys/42") is True
    assert _is_allowed_employee_path("GET", "/godkjenninger") is True
    assert _is_allowed_employee_path("GET", "/godkjenninger/7") is True
    assert _is_allowed_employee_path("POST", "/timelister/meg/registreringer") is True


# --- 10. OAuth DCR pre-DB rate limit dependency -----------------------------------


def test_oauth_register_rate_limit_is_route_dependency_before_db(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``POST /api/v1/oauth/register`` enforces per-IP rate limit ahead of DbSession."""
    dcr_route = next(
        r for r in oauth_routes.router.routes if getattr(r, "path", None) == "/oauth/register"
    )
    dep_calls = [d.dependency for d in getattr(dcr_route, "dependencies", [])]
    assert rate_limit.check_oauth_dcr_rate_limit in dep_calls

    monkeypatch.setenv("OAUTH_DCR_MAX_PER_IP_PER_HOUR", "1")
    get_settings.cache_clear()
    rate_limit.reset_auth_rate_limits()
    try:
        r1 = client.post(
            "/api/v1/oauth/register",
            json={"client_name": "First", "redirect_uris": ["https://app.example/cb"]},
        )
        assert r1.status_code == 201, r1.text
        r2 = client.post(
            "/api/v1/oauth/register",
            json={"client_name": "Second", "redirect_uris": ["https://app.example/cb"]},
        )
        assert r2.status_code == 429, r2.text
    finally:
        monkeypatch.delenv("OAUTH_DCR_MAX_PER_IP_PER_HOUR", raising=False)
        get_settings.cache_clear()
        rate_limit.reset_auth_rate_limits()


# --- 11. OAuth redirect_uri, RFC 8707 resource, _trusted_api_base, token params ---


def test_oauth_redirect_uri_and_resource_indicator_and_trusted_base_hardening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redirect URI, RFC 8707 resource, and production API origin validation fail closed."""
    # Empty fragment, port 0, and C1 control characters must be rejected.
    for bad_uri in (
        "https://app.example/cb#",
        "https://app.example/cb#frag",
        "http://127.0.0.1:0/cb",
        "https://app.example:0/cb",
        "https://app.example/cb\x85",
    ):
        with pytest.raises(InvalidOAuthRequestError):
            validate_redirect_uri(bad_uri)

    assert validate_redirect_uri("https://app.example/cb") == "https://app.example/cb"
    assert validate_redirect_uri("http://127.0.0.1:8765/cb") == "http://127.0.0.1:8765/cb"

    # RFC 8707 resource indicator forbids fragments, queries, params, and userinfo.
    api_base = "https://api.myntos.no"
    discovery._validate_resource_indicator("https://api.myntos.no", api_base)
    discovery._validate_resource_indicator("https://api.myntos.no/api/v1/mcp", api_base)
    discovery._validate_resource_indicator("https://api.myntos.no/api/v1/mcp/", api_base)
    for bad_res in (
        "https://api.myntos.no/api/v1/mcp#",
        "https://api.myntos.no/api/v1/mcp#frag",
        "https://api.myntos.no/api/v1/mcp?foo=bar",
        "https://api.myntos.no/api/v1/mcp;param=1",
        "https://user@api.myntos.no/api/v1/mcp",
    ):
        with pytest.raises(InvalidOAuthRequestError):
            discovery._validate_resource_indicator(bad_res, api_base)

    # _trusted_api_base strips forged ports even on https:// and rejects arbitrary subdomains.
    monkeypatch.setattr(
        discovery,
        "get_settings",
        lambda: SimpleNamespace(
            environment="production",
            frontend_base_url="https://myntos.no",
            all_cors_origins=["https://myntos.no"],
            public_api_base_url=None,
        ),
    )

    def _req(scheme: str, host: str, port: int) -> Request:
        scope = {
            "type": "http",
            "method": "GET",
            "scheme": scheme,
            "path": "/.well-known/oauth-authorization-server",
            "headers": [(b"host", f"{host}:{port}".encode())],
            "server": (host, port),
        }
        return Request(scope)

    assert (
        discovery._trusted_api_base(_req("https", "api.myntos.no", 9999)) == "https://api.myntos.no"
    )
    assert (
        discovery._trusted_api_base(_req("https", "evil.sub.myntos.no", 443)) == "https://myntos.no"
    )
    assert (
        discovery._trusted_api_base(_req("https", "attacker.myntos.no", 443)) == "https://myntos.no"
    )


def test_oauth_token_rejects_duplicate_form_params_and_conflicting_basic_auth(
    client: TestClient,
) -> None:
    """RFC 6749 §5.2: duplicate form params and Basic-vs-body client_id mismatches return 400."""
    # Duplicate form-urlencoded parameter
    dup = client.post(
        "/api/v1/oauth/token",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        content=("grant_type=refresh_token&refresh_token=myntos_rt_a&refresh_token=myntos_rt_b"),
    )
    assert dup.status_code == 400, dup.text
    assert dup.json()["error"] == "invalid_request"

    # Conflicting HTTP Basic Auth client_id vs form body client_id
    basic = base64.b64encode(b"myntos_oc_first:").decode("ascii")
    conflict = client.post(
        "/api/v1/oauth/token",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {basic}",
        },
        content="grant_type=refresh_token&client_id=myntos_oc_second&refresh_token=myntos_rt_x",
    )
    assert conflict.status_code == 400, conflict.text
    assert conflict.json()["error"] == "invalid_request"
