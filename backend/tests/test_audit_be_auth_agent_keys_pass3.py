"""Pass-3 security, concurrency & validation regression tests for ``be-auth-agent-keys``.

Covers:
1. Malformed IPv6 brackets in ``validate_redirect_uri``, ``_validate_resource_indicator``,
   and ``_trusted_api_base`` returning clean 400 OAuth errors (never 500 ``ValueError``).
2. Canonical lock order ``OAuthClient -> Company -> OAuthAuthCode -> AgentKey -> AgentToken``
   across ``exchange_oauth_code``, ``PUT /companies/{id}/agent-access {enabled: false}``,
   and ``agent_keys.refresh`` (preventing AB-BA deadlocks and concurrent access-off bypass).
3. ``PUT /agent-keys/{id}/psd2`` and ``PUT /agent-keys/{id}/mottak-epost`` acquiring
   ``FOR UPDATE`` on ``AgentKey`` so concurrent key revocation cannot be overwritten with
   ``*_read_allowed=True``.
4. MCP ``create_invoice_draft`` enforcing strict string types and PostgreSQL column/note
   length bounds (``buyer_name <= 255``, ``description <= 500``, ``project_reference <= 128``,
   ``note <= MAX_INVOICE_NOTE_LENGTH``).
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.v1.oauth_mcp import discovery
from myntos.auth import agent_keys, oauth_mcp
from myntos.auth.oauth_mcp import (
    InvalidOAuthRequestError,
    mcp_accounting,
    validate_redirect_uri,
)
from myntos.core.clock import utc_now
from myntos.db.session import install_sqlite_savepoint_support
from myntos.domain.faktura.models import MAX_INVOICE_NOTE_LENGTH
from myntos.domain.identity.errors import AgentAccessDisabledError
from myntos.domain.identity.models import (
    AgentKey,
    AgentKeyScope,
    CompanyMembership,
    User,
)
from myntos.domain.ledger.models import Company
from tests.conftest import register, write


def _setup_company(client: TestClient, *, email: str, orgnr: str = "910000012") -> int:
    session = register(client, email, full_name="Audit Pass3")
    org_id = int(session["memberships"][0]["organization_id"])
    resp = write(
        client,
        "POST",
        "/api/v1/companies",
        json={"organization_id": org_id, "orgnr": orgnr, "name": f"Audit3 {email}"},
    )
    assert resp.status_code == 201, resp.text
    return int(resp.json()["id"])


def _enable_agent_access(client: TestClient, cid: int) -> None:
    res = write(client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": True})
    assert res.status_code == 200, res.text


def _make_session_factory(database_url: str) -> tuple[Any, async_sessionmaker[Any]]:
    engine = create_async_engine(database_url)
    install_sqlite_savepoint_support(engine)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


# --- 1. Malformed IPv6 brackets in redirect_uri, resource, and trusted_api_base ---


def test_oauth_malformed_ipv6_urls_return_400_instead_of_500(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed IPv6 literals fail with 400 OAuth errors across DCR, clients, info, and token."""
    bad_uris = (
        "https://[invalid/cb",
        "https://[]/cb",
        "https://[::1/cb",
        "https://user:pass@[::1/cb",
    )
    for bad in bad_uris:
        with pytest.raises(InvalidOAuthRequestError):
            validate_redirect_uri(bad)
        with pytest.raises(InvalidOAuthRequestError):
            discovery._validate_resource_indicator(bad, "https://api.myntos.no")

    # Public RFC 7591 DCR endpoint returns 400 invalid_redirect_uri (never 500).
    dcr_bad = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Bad IPv6", "redirect_uris": ["https://[invalid/cb"]},
    )
    assert dcr_bad.status_code == 400, dcr_bad.text
    assert dcr_bad.json()["error"] == "invalid_redirect_uri"

    # Public token endpoint returns 400 invalid_target on malformed IPv6 resource indicator.
    tok_bad = client.post(
        "/api/v1/oauth/token",
        json={
            "grant_type": "refresh_token",
            "refresh_token": "myntos_rt_missing",
            "resource": "https://[invalid/api/v1/mcp",
        },
    )
    assert tok_bad.status_code == 400, tok_bad.text
    assert tok_bad.json()["error"] == "invalid_target"

    # Signed-in OAuth client creation and authorize/info reject malformed IPv6 redirect_uri.
    _setup_company(client, email="ipv6-oauth-p3@example.no")
    create_bad = write(
        client,
        "POST",
        "/api/v1/oauth/clients",
        json={"name": "Bad Client", "redirect_uris": ["https://[]/cb"]},
    )
    assert create_bad.status_code == 400, create_bad.text

    good_dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Good", "redirect_uris": ["https://app.example/cb"]},
    )
    assert good_dcr.status_code == 201, good_dcr.text
    good_cid = str(good_dcr.json()["client_id"])
    info_bad = client.get(
        "/api/v1/oauth/authorize/info",
        params={"client_id": good_cid, "redirect_uri": "https://[invalid/cb"},
    )
    assert info_bad.status_code == 400, info_bad.text

    # _trusted_api_base falls back cleanly when request.base_url holds a malformed IPv6 literal.
    monkeypatch.setattr(
        discovery,
        "get_settings",
        lambda: SimpleNamespace(
            environment="production",
            frontend_base_url="https://myntos.no",
            all_cors_origins=["https://myntos.no"],
            public_api_base_url="https://api.myntos.no",
        ),
    )
    fake_req = SimpleNamespace(base_url="https://[invalid/", headers={})
    assert discovery._trusted_api_base(fake_req) == "https://api.myntos.no"  # type: ignore[arg-type]


# --- 2. Canonical lock hierarchy across OAuth exchange, agent-access, and refresh -


@pytest.mark.asyncio
async def test_canonical_lock_order_in_oauth_exchange_agent_access_and_refresh(
    client: TestClient,
    database_url: str,
) -> None:
    """Lock ordering follows OAuthClient -> Company -> OAuthAuthCode -> AgentKey -> AgentToken."""
    cid = _setup_company(client, email="lock-order-p3@example.no")
    _enable_agent_access(client, cid)

    dcr = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Order Test", "redirect_uris": ["https://app.example/cb"]},
    )
    assert dcr.status_code == 201, dcr.text
    client_id = str(dcr.json()["client_id"])
    verifier = "v" * 64
    challenge = oauth_mcp.compute_pkce_s256_challenge(verifier)

    engine, sessions = _make_session_factory(database_url)
    try:
        # 2a. exchange_oauth_code locks OAuthClient -> Company BEFORE updating OAuthAuthCode.
        async with sessions() as db:
            membership = await db.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db.get(User, membership.user_id)
            assert user is not None
            issued = await oauth_mcp.authorize_oauth(
                db,
                user,
                client_id=client_id,
                company_id=cid,
                redirect_uri="https://app.example/cb",
                scopes=["read"],
                code_challenge=challenge,
            )
            await db.commit()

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
                pair = await oauth_mcp.exchange_oauth_code(
                    db,
                    client_id=client_id,
                    code=issued.code,
                    redirect_uri="https://app.example/cb",
                    code_verifier=verifier,
                )
                await db.commit()

            oc_lock_idx = next(
                i for i, s in enumerate(sql_log) if "from oauth_client" in s and "for update" in s
            )
            co_lock_idx = next(
                i for i, s in enumerate(sql_log) if "from company" in s and "for update" in s
            )
            code_upd_idx = next(
                i for i, s in enumerate(sql_log) if s.startswith("update oauth_auth_code")
            )
            assert oc_lock_idx < co_lock_idx < code_upd_idx, sql_log

        # 2b. agent_keys.refresh locks OAuthClient -> AgentKey BEFORE locking AgentToken.
        async with sessions() as db:
            ref_sql: list[str] = []
            orig_execute = db.execute
            orig_scalar = db.scalar

            async def _spy_ref_execute(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                ref_sql.append(str(stmt).lower())
                return await orig_execute(stmt, *args, **kwargs)

            async def _spy_ref_scalar(stmt: Any, *args: Any, **kwargs: Any) -> Any:
                ref_sql.append(str(stmt).lower())
                return await orig_scalar(stmt, *args, **kwargs)

            with (
                patch.object(db, "execute", side_effect=_spy_ref_execute),
                patch.object(db, "scalar", side_effect=_spy_ref_scalar),
            ):
                refreshed = await agent_keys.refresh(db, pair.refresh_token, client="test")
                assert isinstance(refreshed, agent_keys.TokenPair)
                await db.commit()

            ref_oc_idx = next(
                i for i, s in enumerate(ref_sql) if "from oauth_client" in s and "for update" in s
            )
            ref_key_idx = next(
                i
                for i, s in enumerate(ref_sql)
                if "from agent_key" in s and "agent_token" not in s and "for update" in s
            )
            ref_tok_idx = next(
                i for i, s in enumerate(ref_sql) if "from agent_token" in s and "for update" in s
            )
            assert ref_oc_idx < ref_key_idx < ref_tok_idx, ref_sql

        # 2c. Concurrent agent_access_enabled=False blocks exchange_oauth_code even with stale ORM.
        async with sessions() as db_a:
            membership = await db_a.scalar(
                select(CompanyMembership).where(CompanyMembership.company_id == cid)
            )
            assert membership is not None
            user = await db_a.get(User, membership.user_id)
            assert user is not None
            issued2 = await oauth_mcp.authorize_oauth(
                db_a,
                user,
                client_id=client_id,
                company_id=cid,
                redirect_uri="https://app.example/cb",
                scopes=["read"],
                code_challenge=challenge,
            )
            await db_a.commit()

            # Hydrate stale Company(agent_access_enabled=True) in db_a, disable in db_b.
            stale_co = await db_a.get(Company, cid)
            assert stale_co is not None and stale_co.agent_access_enabled is True
            async with sessions() as db_b:
                await db_b.execute(
                    update(Company).where(Company.id == cid).values(agent_access_enabled=False)
                )
                await db_b.commit()

            with pytest.raises(AgentAccessDisabledError):
                await oauth_mcp.exchange_oauth_code(
                    db_a,
                    client_id=client_id,
                    code=issued2.code,
                    redirect_uri="https://app.example/cb",
                    code_verifier=verifier,
                )

        # 2d. PUT /agent-access {enabled: false} deletes OAuthAuthCode BEFORE stopping AgentKeys.
        _enable_agent_access(client, cid)
        off_sql: list[str] = []
        orig_as_execute = AsyncSession.execute
        orig_as_scalars = AsyncSession.scalars

        async def _spy_as_execute(self: Any, stmt: Any, *args: Any, **kwargs: Any) -> Any:
            off_sql.append(str(stmt).lower())
            return await orig_as_execute(self, stmt, *args, **kwargs)

        async def _spy_as_scalars(self: Any, stmt: Any, *args: Any, **kwargs: Any) -> Any:
            off_sql.append(str(stmt).lower())
            return await orig_as_scalars(self, stmt, *args, **kwargs)

        with (
            patch.object(AsyncSession, "execute", _spy_as_execute),
            patch.object(AsyncSession, "scalars", _spy_as_scalars),
        ):
            off_resp = write(
                client, "PUT", f"/api/v1/companies/{cid}/agent-access", json={"enabled": False}
            )
        assert off_resp.status_code == 200, off_resp.text
        del_code_idx = next(
            i for i, s in enumerate(off_sql) if s.startswith("delete from oauth_auth_code")
        )
        upd_key_idx = next(i for i, s in enumerate(off_sql) if s.startswith("update agent_key"))
        assert del_code_idx < upd_key_idx, off_sql
    finally:
        await engine.dispose()


# --- 3. PSD2 and Mottatt-mail toggles serialize with key revocation ---------------


@pytest.mark.asyncio
async def test_psd2_and_mottak_toggles_reject_concurrently_revoked_key(
    client: TestClient,
    database_url: str,
) -> None:
    """``get_key(..., for_update=True)`` re-reads fresh revocation state before setting flags."""
    cid = _setup_company(client, email="toggle-race-p3@example.no")
    _enable_agent_access(client, cid)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/agent-keys",
        json={"name": "Toggle Key", "scopes": ["read"], "approval_scopes": []},
    )
    assert created.status_code == 201, created.text
    key_id = int(created.json()["key"]["id"])

    engine, sessions = _make_session_factory(database_url)
    try:
        async with sessions() as db_a:
            # Hydrate stale active key in db_a identity map.
            stale = await db_a.get(AgentKey, key_id)
            assert stale is not None and stale.revoked_at is None

            # Revoke the key concurrently in db_b.
            async with sessions() as db_b:
                await db_b.execute(
                    update(AgentKey).where(AgentKey.id == key_id).values(revoked_at=utc_now())
                )
                await db_b.commit()

            # get_key(for_update=True) must refresh populated state so key_state is "stopped".
            refreshed = await agent_keys.get_key(
                db_a, company_id=cid, key_id=key_id, for_update=True
            )
            assert refreshed.revoked_at is not None
            assert agent_keys.key_state(refreshed, now=utc_now()) == "stopped"

        # HTTP endpoints must refuse enabling PSD2 or Mottatt mail on the revoked key.
        psd2_resp = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/psd2",
            json={"allowed": True},
        )
        assert psd2_resp.status_code == 400, psd2_resp.text
        assert psd2_resp.json()["code"] == "agent_key_stopped"

        mottak_resp = write(
            client,
            "PUT",
            f"/api/v1/companies/{cid}/agent-keys/{key_id}/mottak-epost",
            json={"allowed": True},
        )
        assert mottak_resp.status_code == 400, mottak_resp.text
        assert mottak_resp.json()["code"] == "agent_key_stopped"

        async with sessions() as db_check:
            row = await db_check.get(AgentKey, key_id)
            assert row is not None
            assert row.psd2_read_allowed is False
            assert row.mottak_mail_read_allowed is False
    finally:
        await engine.dispose()


# --- 4. MCP create_invoice_draft strict string types & PostgreSQL column lengths --


@pytest.mark.asyncio
async def test_mcp_create_invoice_draft_enforces_string_types_and_column_lengths(
    client: TestClient,
    database_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """MCP ``create_invoice_draft`` rejects oversized strings and non-string JSON values cleanly."""
    cid = _setup_company(client, email="mcp-bounds-p3@example.no")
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
                name="Bounds Bot",
                scopes=frozenset({AgentKeyScope.READ, AgentKeyScope.WRITE}),
            )
            await db.commit()
            access = agent_keys.KeyAccess(
                key=issued.key,
                user=user,
                role=membership.role,
                company_name=company.name,
            )

            base_line = {"description": "Konsulenttime", "quantity": "1", "unit_price": "1000"}
            bad_payloads: list[dict[str, Any]] = [
                # Oversized line description (> 500)
                {
                    "buyer_name": "Kunde AS",
                    "lines": [{"description": "x" * 501, "quantity": "1", "unit_price": "10"}],
                },
                # Non-string tax_code
                {
                    "buyer_name": "Kunde AS",
                    "lines": [{**base_line, "tax_code": 3}],
                },
                # Oversized buyer_name (> 255)
                {"buyer_name": "K" * 256, "lines": [base_line]},
                # Non-string buyer_name
                {"buyer_name": ["Kunde AS"], "lines": [base_line]},
                # Non-string currency_code
                {"buyer_name": "Kunde AS", "currency_code": ["NOK"], "lines": [base_line]},
                # Non-string buyer_country
                {"buyer_name": "Kunde AS", "buyer_country": {"cc": "NO"}, "lines": [base_line]},
                # Non-string language
                {"buyer_name": "Kunde AS", "language": 123, "lines": [base_line]},
                # Oversized project_reference (> 128)
                {"buyer_name": "Kunde AS", "project_reference": "P" * 129, "lines": [base_line]},
                # Oversized note (> MAX_INVOICE_NOTE_LENGTH)
                {
                    "buyer_name": "Kunde AS",
                    "note": "N" * (MAX_INVOICE_NOTE_LENGTH + 1),
                    "lines": [base_line],
                },
                # Non-string note
                {"buyer_name": "Kunde AS", "note": {"text": "hi"}, "lines": [base_line]},
            ]

            caplog.clear()
            caplog.set_level(logging.ERROR, logger="myntos.auth.oauth_mcp")
            for args in bad_payloads:
                res = await mcp_accounting._call_accounting_mcp_tool(
                    db,
                    access=access,
                    company=company,
                    membership=membership,
                    tool_name="create_invoice_draft",
                    arguments=args,
                )
                assert res is not None and res["isError"] is True, args
                assert res["structuredContent"]["error"] == "invalid_params", (args, res)

            # Valid max-boundary draft still succeeds.
            ok_res = await mcp_accounting._call_accounting_mcp_tool(
                db,
                access=access,
                company=company,
                membership=membership,
                tool_name="create_invoice_draft",
                arguments={
                    "buyer_name": "K" * 255,
                    "project_reference": "P" * 128,
                    "note": "N" * 1000,
                    "lines": [{"description": "D" * 500, "quantity": "1", "unit_price": "100"}],
                },
            )
            assert ok_res is not None and ok_res["isError"] is False, ok_res
            assert [
                r
                for r in caplog.records
                if r.levelno >= logging.ERROR and r.name.startswith("myntos.auth.oauth_mcp")
            ] == []
    finally:
        await engine.dispose()
