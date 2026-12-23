"""Regression tests for OAuth token refresh (Zettle, SumUp, Stripe) and Vipps Report API v2."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import Settings, get_settings
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import SumUpAdapter, VippsAdapter, get_adapter
from myntos.domain.koblinger.canonical import AuthMode
from myntos.domain.koblinger.errors import ConnectorAuthError, ConnectorSyncError
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger.models import Company
from tests.conftest import register, write

ACCOUNT_1 = "15062033158"


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _make_company(
    client: TestClient,
    *,
    email: str,
    name: str = "OAuthVipps AS",
    orgnr: str = "910000063",
) -> dict[str, Any]:
    sess = register(client, email=email)
    org_id = sess["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": date.today().year - 1,
            "address_line": "Storgata 14",
            "postal_code": "0150",
            "city": "Oslo",
            "vat_registered": True,
            "organisation_form": "AS",
            "in_foretaksregisteret": True,
            "bank_account": ACCOUNT_1,
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


# --- 1. OAuth token refresh, rotation persistence & retry on 401 ---


@pytest.mark.parametrize(
    ("provider", "token_key", "token_url_match", "api_match", "ok_payload"),
    [
        (
            "zettle",
            "access_token",
            "oauth.zettle.com",
            "purchase.izettle.com",
            {
                "purchases": [
                    {
                        "timestamp": "2026-04-15T10:00:00Z",
                        "currency": "NOK",
                        "products": [{"quantity": "1", "unitPrice": 12500, "vatPercentage": 25}],
                        "payments": [{"type": "IZETTLE_CARD", "amount": 12500}],
                    }
                ]
            },
        ),
        (
            "sumup",
            "api_key",
            "/token",
            "transactions/history",
            {
                "items": [
                    {
                        "status": "SUCCESSFUL",
                        "type": "PAYMENT",
                        "timestamp": "2026-04-15T10:00:00Z",
                        "currency": "NOK",
                        "amount": "250.00",
                        "fee_amount": "5.00",
                    }
                ]
            },
        ),
        (
            "stripe",
            "api_key",
            "connect.stripe.com",
            "/v1/payouts",
            {"data": [], "has_more": False},
        ),
    ],
)
def test_oauth_token_refresh_persists_rotated_tokens_and_retries_on_401(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    token_key: str,
    token_url_match: str,
    api_match: str,
    ok_payload: dict[str, Any],
) -> None:
    company = _make_company(
        client,
        email=f"oauth-refresh-{provider}@example.no",
        orgnr={"zettle": "910000063", "sumup": "910000071", "stripe": "910000128"}[provider],
    )
    cid = company["id"]
    day = date(2026, 4, 15)

    settings = Settings(
        stripe_connect_client_id="ca-id-01",
        stripe_connect_client_secret=SecretStr("stripe-oauth-sec-01"),
        zettle_client_id="zt-id-01",
        zettle_client_secret=SecretStr("zettle-oauth-sec-01"),
        sumup_client_id="su-id-01",
        sumup_client_secret=SecretStr("sumup-oauth-sec-01"),
    )
    monkeypatch.setattr("myntos.domain.koblinger.sync.get_settings", lambda: settings)

    refresh_calls: list[str] = []
    api_auth_headers: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if token_url_match in str(req.url):
            body_text = req.content.decode("utf-8")
            assert "grant_type=refresh_token" in body_text
            assert "refresh_token=rt-old-01" in body_text
            refresh_calls.append(str(req.url))
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-fresh-02",
                    "refresh_token": "rt-rotated-02",
                    "expires_in": 3600,
                },
            )
        if api_match in str(req.url):
            auth_hdr = req.headers.get("authorization", "")
            api_auth_headers.append(auth_hdr)
            if auth_hdr == "Bearer tok-expired-01":
                return httpx.Response(401, json={"error": "token_expired"})
            assert auth_hdr == "Bearer tok-fresh-02"
            return httpx.Response(200, json=ok_payload)
        return httpx.Response(404)

    async def _run() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id=f"pub-refresh-{provider}",
                provider=provider,
                display_name=f"OAuth {provider}",
                status="active",
                auth_mode=AuthMode.OAUTH2.value,
                credentials_encrypted=json.dumps(
                    {token_key: "tok-expired-01", "refresh_token": "rt-old-01"}
                ),
                config_json={},
            )
            db.add(conn)
            await db.commit()
            await db.refresh(conn)

            async with _mock_client(handler) as http_client:
                await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=day,
                    until=day,
                    http_client=http_client,
                )
            await db.commit()

            reloaded = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn.id)
            )
            assert reloaded is not None
            assert reloaded.status == "active"
            assert reloaded.last_sync_status == "ok"
            stored = koblinger_service.parse_stored_credentials(reloaded)
            assert stored[token_key] == "tok-fresh-02"
            assert stored["refresh_token"] == "rt-rotated-02"
            assert "expires_at" in stored

    asyncio.run(_run())
    assert len(refresh_calls) == 1
    assert api_auth_headers == ["Bearer tok-expired-01", "Bearer tok-fresh-02"]


def test_oauth_proactive_refresh_transient_503_and_revoked_token_handling(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="oauth-proactive@example.no", orgnr="910000098")
    cid = company["id"]
    day = date(2026, 4, 15)

    settings = Settings(
        sumup_client_id="su-id-01",
        sumup_client_secret=SecretStr("sumup-oauth-sec-01"),
    )
    monkeypatch.setattr("myntos.domain.koblinger.sync.get_settings", lambda: settings)

    seen_auth: list[str] = []

    def proactive_handler(req: httpx.Request) -> httpx.Response:
        if "/token" in str(req.url):
            return httpx.Response(
                200,
                json={"access_token": "tok-proactive-02", "expires_in": 3600},
            )
        if "/v0.1/me" in str(req.url):
            seen_auth.append(req.headers.get("authorization", ""))
            return httpx.Response(
                200, json={"merchant_profile": {"merchant_code": "M1", "company_name": "Demo"}}
            )
        return httpx.Response(404)

    def transient_503_handler(req: httpx.Request) -> httpx.Response:
        if "/token" in str(req.url):
            return httpx.Response(503, json={"error": "service_unavailable"})
        return httpx.Response(401)

    def revoked_handler(req: httpx.Request) -> httpx.Response:
        if "/token" in str(req.url):
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(401)

    async def _run() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="pub-proactive-su",
                provider="sumup",
                display_name="SumUp Proactive",
                status="active",
                auth_mode=AuthMode.OAUTH2.value,
                credentials_encrypted=json.dumps(
                    {
                        "api_key": "tok-old-expired",
                        "refresh_token": "rt-keep-01",
                        "expires_at": str(int(time.time()) - 60),
                    }
                ),
                config_json={},
            )
            db.add(conn)
            await db.commit()
            await db.refresh(conn)

            # 1. test_saved_connection_live proactively refreshes before calling /v0.1/me.
            async with _mock_client(proactive_handler) as http_client:
                res = await koblinger_sync.test_saved_connection_live(
                    db, connection=conn, http_client=http_client
                )
            assert res.ok is True
            assert seen_auth == ["Bearer tok-proactive-02"]
            stored = koblinger_service.parse_stored_credentials(conn)
            assert stored["api_key"] == "tok-proactive-02"
            assert stored["refresh_token"] == "rt-keep-01"

            # 2. Transient 503 during token refresh raises ConnectorSyncError without
            #    permanently flipping connection.status to "error".
            async with _mock_client(transient_503_handler) as http_client:
                with pytest.raises(ConnectorSyncError):
                    await koblinger_sync.sync_connection(
                        db,
                        company=comp,
                        connection=conn,
                        since=day,
                        until=day,
                        http_client=http_client,
                    )
            reloaded_503 = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn.id)
            )
            assert reloaded_503 is not None
            assert reloaded_503.status == "active"
            assert reloaded_503.last_error_code == "connector_sync"

            # 3. Revoked refresh_token (400 invalid_grant) marks connection in error.
            async with _mock_client(revoked_handler) as http_client:
                with pytest.raises(ConnectorAuthError):
                    await koblinger_sync.sync_connection(
                        db,
                        company=comp,
                        connection=conn,
                        since=day,
                        until=day,
                        http_client=http_client,
                    )
            reloaded = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn.id)
            )
            assert reloaded is not None
            assert reloaded.status == "error"
            assert reloaded.last_error_code == "connector_auth"

    asyncio.run(_run())
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_sumup_rejects_cross_host_pagination_link() -> None:
    adapter = SumUpAdapter()

    def hostile_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [],
                "links": [
                    {"rel": "next", "href": "https://evil.example/v0.1/me/transactions/history?x=1"}
                ],
            },
        )

    async with _mock_client(hostile_handler) as client:
        with pytest.raises(ConnectorSyncError, match="ugyldig pagineringslenke"):
            await adapter.fetch_events(
                credentials={"api_key": "sumup-dummy"},
                config={},
                since=date(2026, 4, 15),
                until=date(2026, 4, 15),
                http_client=client,
            )


# --- 2. Vipps MobilePay Report API v2 fixes ---


@pytest.mark.asyncio
async def test_vipps_settlement_ledgers_and_funds_date_pagination_and_404() -> None:
    adapter = VippsAdapter()
    seen_paths: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append((req.url.path, req.url.params.get("cursor", "")))
        if req.url.path == "/accesstoken/get":
            return httpx.Response(200, json={"access_token": "vipps-tok"})
        if req.url.path == "/settlement/v1/ledgers":
            if req.url.params.get("cursor") == "led_p2":
                return httpx.Response(
                    200, json={"items": [{"ledgerId": "L2", "currency": "NOK"}], "cursor": ""}
                )
            return httpx.Response(
                200, json={"items": [{"ledgerId": "L1", "currency": "NOK"}], "cursor": "led_p2"}
            )
        if req.url.path == "/report/v2/ledgers/L1/funds/dates/2026-04-15":
            if req.url.params.get("cursor") == "day_p2":
                return httpx.Response(
                    200,
                    json={
                        "hasMore": False,
                        "tryLater": False,
                        "items": [
                            {
                                "ledgerDate": "2026-04-15",
                                "entryType": "capture",
                                "amount": 50000,
                                "currency": "NOK",
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "cursor": "day_p2",
                    "hasMore": True,
                    "tryLater": False,
                    "items": [
                        {
                            "ledgerDate": "2026-04-15",
                            "entryType": "capture",
                            "amount": 100000,
                            "currency": "NOK",
                        },
                        {
                            "ledgerDate": "2026-04-15",
                            "entryType": "transaction_fee",
                            "amount": -2500,
                            "currency": "NOK",
                        },
                    ],
                },
            )
        if req.url.path == "/report/v2/ledgers/L2/funds/dates/2026-04-15":
            return httpx.Response(200, json={"hasMore": False, "tryLater": False, "items": []})
        return httpx.Response(404)

    creds = {"client_id": "cid", "client_secret": "csec", "subscription_key": "sub"}
    cfg = {"msn": "123456", "environment": "production"}

    async with _mock_client(handler) as client:
        test_res = await adapter.test_connection(credentials=creds, config=cfg, http_client=client)
        assert test_res.ok is True
        assert test_res.details["ledger_count"] == 2

        events = await adapter.fetch_events(
            credentials=creds,
            config=cfg,
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )

    assert len(events) == 1
    assert events[0].gross_sales == Decimal("1500.00")
    assert events[0].fees == Decimal("25.00")
    assert events[0].net_amount == Decimal("1475.00")
    assert ("/settlement/v1/ledgers", "") in seen_paths
    assert ("/settlement/v1/ledgers", "led_p2") in seen_paths
    assert ("/report/v2/ledgers/L1/funds/dates/2026-04-15", "day_p2") in seen_paths

    # HTTP 404 on daily funds endpoint must raise ConnectorSyncError (never silent "no sales").
    def handler_404(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/accesstoken/get":
            return httpx.Response(200, json={"access_token": "vipps-tok"})
        if req.url.path == "/settlement/v1/ledgers":
            return httpx.Response(200, json={"items": [{"ledgerId": "BAD"}], "cursor": ""})
        return httpx.Response(404, json={"detail": "Not found"})

    async with _mock_client(handler_404) as client:
        with pytest.raises(ConnectorSyncError, match="404"):
            await adapter.fetch_events(
                credentials=creds,
                config=cfg,
                since=date(2026, 4, 15),
                until=date(2026, 4, 15),
                http_client=client,
            )


def test_vipps_try_later_and_wide_window_preserve_sync_cursor(client: TestClient) -> None:
    company = _make_company(client, email="vipps-cursor@example.no", orgnr="910000101")
    cid = company["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "vipps",
            "display_name": "Vipps Cursor",
            "auth_mode": "api_key",
            "credentials": {
                "client_id": "cid",
                "client_secret": "csec",
                "subscription_key": "sub",
            },
            "config": {"msn": "123456", "default_tax_code": "3"},
            "auto_post": True,
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    async def _run() -> None:
        # 1. tryLater on Apr 12 stops sync_cursor at Apr 11 and prevents auto-booking Apr 12.
        def try_later_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/accesstoken/get":
                return httpx.Response(200, json={"access_token": "vipps-tok"})
            if req.url.path == "/settlement/v1/ledgers":
                return httpx.Response(200, json={"items": [{"ledgerId": "L1"}], "cursor": ""})
            if req.url.path.endswith(("/2026-04-10", "/2026-04-11")):
                day_str = req.url.path[-10:]
                return httpx.Response(
                    200,
                    json={
                        "hasMore": False,
                        "tryLater": False,
                        "items": [
                            {
                                "ledgerDate": day_str,
                                "entryType": "capture",
                                "amount": 100000,
                                "currency": "NOK",
                            }
                        ],
                    },
                )
            if req.url.path.endswith("/2026-04-12"):
                return httpx.Response(
                    200,
                    json={
                        "hasMore": False,
                        "tryLater": True,
                        "items": [
                            {
                                "ledgerDate": "2026-04-12",
                                "entryType": "capture",
                                "amount": 50000,
                                "currency": "NOK",
                            }
                        ],
                    },
                )
            return httpx.Response(404)

        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None
            async with _mock_client(try_later_handler) as http_client:
                await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=date(2026, 4, 10),
                    until=date(2026, 4, 12),
                    http_client=http_client,
                )
            assert conn.sync_cursor == "2026-04-11"
            apr12 = await db.scalar(
                select(CommerceEvent).where(
                    CommerceEvent.connection_id == conn.id,
                    CommerceEvent.event_date == date(2026, 4, 12),
                )
            )
            assert apr12 is not None
            assert apr12.needs_review is True
            assert apr12.booked_voucher_id is None
            assert any("tryLater" in w for w in (apr12.warnings_json or []))
            await db.commit()

            # 2. If the very first day (since) is tryLater, sync_cursor does not move at all.
            async with _mock_client(try_later_handler) as http_client:
                await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=date(2026, 4, 12),
                    until=date(2026, 4, 12),
                    http_client=http_client,
                )
            assert conn.sync_cursor == "2026-04-11"
            assert conn.last_sync_status == "partial"

            # 3. Wide 90-day manual sync (Jan 1 .. Mar 31) chunks forward from Jan 1 and
            #    only advances cursor to Feb 1 (never silently skips Jan 1 or claims Mar 31!).
            conn.sync_cursor = None
            await db.flush()
            fetched_dates: list[str] = []

            def wide_handler(req: httpx.Request) -> httpx.Response:
                if req.url.path == "/accesstoken/get":
                    return httpx.Response(200, json={"access_token": "vipps-tok"})
                if req.url.path == "/settlement/v1/ledgers":
                    return httpx.Response(200, json={"items": [{"ledgerId": "L1"}], "cursor": ""})
                if "/funds/dates/" in req.url.path:
                    fetched_dates.append(req.url.path.rsplit("/", 1)[-1])
                    return httpx.Response(
                        200, json={"hasMore": False, "tryLater": False, "items": []}
                    )
                return httpx.Response(404)

            start = date(2026, 1, 1)
            end = date(2026, 3, 31)
            async with _mock_client(wide_handler) as http_client:
                await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=start,
                    until=end,
                    http_client=http_client,
                )
            expected_chunk_end = start + timedelta(days=31)
            assert fetched_dates[0] == start.isoformat()
            assert fetched_dates[-1] == expected_chunk_end.isoformat()
            assert conn.sync_cursor == expected_chunk_end.isoformat()
            await db.commit()

    asyncio.run(_run())
    assert get_adapter("vipps").manifest.slug == "vipps"
