"""Regression tests for commerce connector hardening (HMAC, Shopify, pagination).

Covers:
1. Non-ASCII webhook/OAuth HMAC signatures returning 401/False instead of 500 TypeError.
2. Shopify late payments, cancelled+refunded orders, discount_allocations, Link pagination,
   and cursor preservation on truncated fetches across Shopify, Stripe, Zettle, SumUp, Klarna.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from myntos.api.v1.koblinger.oauth import _verify_shopify_callback_hmac
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.config import Settings
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import (
    GenericWebhookAdapter,
    KlarnaAdapter,
    ShopifyAdapter,
    StripeAdapter,
    SumUpAdapter,
    WooCommerceAdapter,
    ZettleAdapter,
)
from myntos.domain.koblinger.adapters import (
    klarna as klarna_mod,
)
from myntos.domain.koblinger.adapters import (
    shopify as shopify_mod,
)
from myntos.domain.koblinger.adapters import (
    stripe as stripe_mod,
)
from myntos.domain.koblinger.adapters import (
    sumup as sumup_mod,
)
from myntos.domain.koblinger.adapters import (
    zettle as zettle_mod,
)
from myntos.domain.koblinger.adapters.base import (
    ConnectorEventBatch,
    verify_hmac_sha256_base64,
    verify_hmac_sha256_hex,
)
from myntos.domain.koblinger.booking import plan_canonical_voucher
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
    name: str = "KoblingHardening AS",
    orgnr: str = "910000012",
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
            "address_line": "Storgata 12",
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


# --- 1. Non-ASCII signature headers return False / 401 instead of 500 TypeError ---


def test_non_ascii_hmac_signatures_fail_closed_without_type_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b'{"id": 1}'
    secret = "test-webhook-secret-01"
    non_ascii_sig = "æøå-ugyldig-signatur-💥"

    assert verify_hmac_sha256_hex(body, secret, f"sha256={non_ascii_sig}") is False
    assert verify_hmac_sha256_base64(body, secret, non_ascii_sig) is False

    ts = int(time.time())
    stripe = StripeAdapter()
    with pytest.raises(ConnectorAuthError):
        stripe.verify_and_parse_webhook(
            headers={"stripe-signature": f"t={ts},v1={non_ascii_sig}"},
            raw_body=body,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    shopify = ShopifyAdapter()
    with pytest.raises(ConnectorAuthError):
        shopify.verify_and_parse_webhook(
            headers={"x-shopify-hmac-sha256": non_ascii_sig},
            raw_body=body,
            webhook_secret=secret,
            credentials={},
            config={"shop_domain": "demo.myshopify.com"},
        )

    woo = WooCommerceAdapter()
    with pytest.raises(ConnectorAuthError):
        woo.verify_and_parse_webhook(
            headers={"x-wc-webhook-signature": non_ascii_sig},
            raw_body=body,
            webhook_secret=secret,
            credentials={},
            config={"store_url": "https://butikk.example.no"},
        )

    generic = GenericWebhookAdapter()
    with pytest.raises(ConnectorAuthError):
        generic.verify_and_parse_webhook(
            headers={"x-myntos-signature": f"sha256={non_ascii_sig}"},
            raw_body=body,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    # Shopify OAuth callback HMAC also rejects non-ASCII query parameter cleanly.
    settings = Settings(
        shopify_client_id="sh-client-01",
        shopify_client_secret=SecretStr("sh-secret-01"),
    )
    monkeypatch.setattr("myntos.api.v1.koblinger.oauth.get_settings", lambda: settings)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/koblinger/oauth/callback",
        "query_string": b"shop=demo.myshopify.com&code=abc&state=xyz&hmac=%C3%A6%C3%B8%C3%A5",
        "headers": [],
    }
    req = Request(scope)
    with pytest.raises(ConnectorAuthError):
        _verify_shopify_callback_hmac(req, expected_shop="demo.myshopify.com")


def test_webhook_endpoint_returns_401_on_non_ascii_signature_header(client: TestClient) -> None:
    company = _make_company(client, email="non-ascii-wh@example.no", orgnr="910000020")
    cid = company["id"]
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe NonASCII",
            "auth_mode": "api_key",
            "credentials": {"api_key": "rk_test_0000"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    public_id = created.json()["connection"]["public_id"]

    # ISO-8859-1 bytes 0xe6 0xf8 0xe5 are valid HTTP header bytes that decode to non-ASCII str.
    ts = int(time.time())
    resp = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=b'{"type":"payout.paid"}',
        headers=httpx.Headers(
            {
                "Content-Type": "application/json",
                "Stripe-Signature": f"t={ts},v1=\xe6\xf8\xe5",
            },
            encoding="latin-1",
        ),
    )
    assert resp.status_code == 401


# --- 2. Shopify: late payment, cancelled+refunded, discount_allocations, pagination ---


def _shopify_order(
    order_id: int,
    *,
    created_at: str,
    updated_at: str | None = None,
    price: str = "1000.00",
    total_price: str | None = None,
    financial_status: str = "paid",
    cancelled_at: str | None = None,
    refunds: list[dict[str, Any]] | None = None,
    discount_allocations: list[dict[str, Any]] | None = None,
    total_discount: str = "0.00",
    tax_price: str = "200.00",
    shipping_lines: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "price": price,
        "quantity": 1,
        "total_discount": total_discount,
        "gift_card": False,
        "tax_lines": [{"rate": 0.25, "price": tax_price}],
    }
    if discount_allocations is not None:
        item["discount_allocations"] = discount_allocations
    return {
        "id": order_id,
        "created_at": created_at,
        "processed_at": created_at,
        "updated_at": updated_at or created_at,
        "currency": "NOK",
        "financial_status": financial_status,
        "cancelled_at": cancelled_at,
        "taxes_included": True,
        "total_price": total_price or price,
        "payment_gateway_names": ["shopify_payments"],
        "shipping_address": {"country_code": "NO"},
        "line_items": [item],
        "shipping_lines": shipping_lines or [],
        "refunds": refunds or [],
    }


def test_shopify_late_payment_captured_without_double_booking(client: TestClient) -> None:
    """Order created Monday (unpaid) and paid Friday produces exact +500 kr delta."""
    company = _make_company(client, email="shopify-late-pay@example.no", orgnr="910000039")
    cid = company["id"]
    monday = date(2026, 4, 13)
    thursday = date(2026, 4, 16)
    friday = date(2026, 4, 17)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shopify LatePay",
            "auth_mode": "api_key",
            "credentials": {"access_token": "shopify-token-placeholder"},
            "config": {"shop_domain": "latepay.myshopify.com", "sync_mode": "daily_orders"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    order_101 = _shopify_order(
        101, created_at=f"{monday.isoformat()}T10:00:00+02:00", price="1000.00"
    )
    order_102_late = _shopify_order(
        102,
        created_at=f"{monday.isoformat()}T14:00:00+02:00",
        updated_at=f"{friday.isoformat()}T09:30:00+02:00",
        price="500.00",
        tax_price="100.00",
    )

    async def _run() -> tuple[int, int]:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None

            # Sync 1 (Monday): only order_101 is paid.
            def handler_mon(req: httpx.Request) -> httpx.Response:
                if "created_at_min" in req.url.params:
                    return httpx.Response(200, json={"orders": [order_101]})
                return httpx.Response(200, json={"orders": [order_101]})

            async with _mock_client(handler_mon) as http_client:
                res1 = await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=monday,
                    until=monday,
                    http_client=http_client,
                )
            assert res1.created_count == 1
            mon_event_id = res1.event_ids[0]
            await db.commit()

        # Book Monday's 1 000 kr voucher.
        booked = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/hendelser/{mon_event_id}/bokfor",
            json={},
        )
        assert booked.status_code == 201, booked.text

        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None

            # Sync 2 (Thu-Fri): order_102 was paid Friday -> updated_at returns order_102,
            # backfill for Monday returns both order_101 and order_102.
            def handler_fri(req: httpx.Request) -> httpx.Response:
                if "updated_at_min" in req.url.params:
                    assert "paid" in req.url.params.get("financial_status", "")
                    return httpx.Response(200, json={"orders": [order_102_late]})
                cmin = req.url.params.get("created_at_min", "")
                if cmin.startswith(("2026-04-12T22:00", "2026-04-13")):
                    return httpx.Response(200, json={"orders": [order_101, order_102_late]})
                return httpx.Response(200, json={"orders": []})

            async with _mock_client(handler_fri) as http_client:
                res2 = await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=thursday,
                    until=friday,
                    http_client=http_client,
                )
            assert res2.created_count == 1
            adj_id = res2.event_ids[0]
            adj_row = await db.scalar(select(CommerceEvent).where(CommerceEvent.id == adj_id))
            assert adj_row is not None
            assert adj_row.external_event_id.endswith("__adj_1")
            assert adj_row.gross_sales == Decimal("500.00")
            assert adj_row.net_amount == Decimal("500.00")
            await db.commit()

            # Sync 3 (next run where order_101 is merely fulfilled, no new payments):
            # backfill returns same [order_101, order_102_late] -> zero new events!
            order_101_fulfilled = {
                **order_101,
                "updated_at": f"{friday.isoformat()}T15:00:00+02:00",
            }

            def handler_fulfill(req: httpx.Request) -> httpx.Response:
                if "updated_at_min" in req.url.params:
                    return httpx.Response(200, json={"orders": [order_101_fulfilled]})
                cmin = req.url.params.get("created_at_min", "")
                if cmin.startswith(("2026-04-12T22:00", "2026-04-13")):
                    return httpx.Response(
                        200, json={"orders": [order_101_fulfilled, order_102_late]}
                    )
                return httpx.Response(200, json={"orders": []})

            async with _mock_client(handler_fulfill) as http_client:
                res3 = await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=thursday,
                    until=friday,
                    http_client=http_client,
                )
            assert res3.created_count == 0
            return mon_event_id, adj_id

    mon_id, adj_id = asyncio.run(_run())
    assert adj_id != mon_id


@pytest.mark.asyncio
async def test_shopify_cancelled_order_refunds_emitted_and_unpaid_cancelled_skipped() -> None:
    adapter = ShopifyAdapter()
    monday = date(2026, 4, 13)
    friday = date(2026, 4, 17)

    cancelled_refunded = _shopify_order(
        201,
        created_at=f"{monday.isoformat()}T10:00:00+02:00",
        updated_at=f"{friday.isoformat()}T11:00:00+02:00",
        financial_status="refunded",
        cancelled_at=f"{friday.isoformat()}T11:00:00+02:00",
        refunds=[
            {
                "id": 5501,
                "created_at": f"{friday.isoformat()}T11:00:00+02:00",
                "refund_line_items": [
                    {
                        "subtotal": "800.00",
                        "total_tax": "200.00",
                        "line_item": {"tax_lines": [{"rate": 0.25, "price": "200.00"}]},
                    }
                ],
            }
        ],
    )
    cancelled_unpaid = _shopify_order(
        202,
        created_at=f"{friday.isoformat()}T12:00:00+02:00",
        financial_status="voided",
        cancelled_at=f"{friday.isoformat()}T12:05:00+02:00",
        refunds=[],
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if "updated_at_min" in req.url.params:
            return httpx.Response(200, json={"orders": [cancelled_refunded, cancelled_unpaid]})
        cmin = req.url.params.get("created_at_min", "")
        if cmin.startswith(("2026-04-12T22:00", "2026-04-13")):
            return httpx.Response(200, json={"orders": [cancelled_refunded]})
        return httpx.Response(200, json={"orders": [cancelled_unpaid]})

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"access_token": "shopify-token-placeholder"},
            config={"shop_domain": "cancel.myshopify.com", "sync_mode": "daily_orders"},
            since=friday,
            until=friday,
            http_client=client,
        )

    refund_evs = [ev for ev in events if ev.external_event_id.endswith("_5501")]
    assert len(refund_evs) == 1
    assert refund_evs[0].refunds == Decimal("1000.00")
    assert refund_evs[0].net_amount == Decimal("-1000.00")
    assert refund_evs[0].event_date == friday
    # Already-booked Monday is not re-emitted on Friday's refund poll (zero spurious adjustment).
    assert not any(ev.external_event_id.endswith(monday.isoformat()) for ev in events)
    # Unpaid/voided cancelled order #202 on Friday produced no sale event.
    assert not any(ev.external_event_id.endswith(friday.isoformat()) for ev in events)

    # Same-day paid + cancelled + refunded order keeps both gross sale (+1000) and refund (-1000).
    same_day_cancelled = _shopify_order(
        203,
        created_at=f"{friday.isoformat()}T09:00:00+02:00",
        updated_at=f"{friday.isoformat()}T10:00:00+02:00",
        financial_status="refunded",
        cancelled_at=f"{friday.isoformat()}T10:00:00+02:00",
        refunds=[
            {
                "id": 5502,
                "created_at": f"{friday.isoformat()}T10:00:00+02:00",
                "refund_line_items": [
                    {
                        "subtotal": "800.00",
                        "total_tax": "200.00",
                        "line_item": {"tax_lines": [{"rate": 0.25, "price": "200.00"}]},
                    }
                ],
            }
        ],
    )
    same_day_sales = adapter._aggregate_orders_by_day(
        [same_day_cancelled], shop_domain="cancel.myshopify.com", since=friday, until=friday
    )
    same_day_refunds = adapter._extract_standalone_refund_events(
        [same_day_cancelled], shop_domain="cancel.myshopify.com", since=friday, until=friday
    )
    assert len(same_day_sales) == 1 and same_day_sales[0].gross_sales == Decimal("1000.00")
    assert len(same_day_refunds) == 1 and same_day_refunds[0].net_amount == Decimal("-1000.00")

    # Also verify orders/cancelled webhook emits the refund and ignores unpaid voided orders.
    secret = "shopify-wh-secret-01"
    raw_ref = json.dumps(cancelled_refunded).encode()
    sig_ref = base64.b64encode(hmac.new(secret.encode(), raw_ref, hashlib.sha256).digest()).decode()
    wh_evs = adapter.verify_and_parse_webhook(
        headers={"x-shopify-hmac-sha256": sig_ref, "x-shopify-topic": "orders/cancelled"},
        raw_body=raw_ref,
        webhook_secret=secret,
        credentials={},
        config={"shop_domain": "cancel.myshopify.com"},
    )
    assert len(wh_evs) == 1
    assert wh_evs[0].external_event_id == "shopify_refund_cancel.myshopify.com_5501"

    raw_void = json.dumps(cancelled_unpaid).encode()
    sig_void = base64.b64encode(
        hmac.new(secret.encode(), raw_void, hashlib.sha256).digest()
    ).decode()
    assert (
        adapter.verify_and_parse_webhook(
            headers={"x-shopify-hmac-sha256": sig_void, "x-shopify-topic": "orders/cancelled"},
            raw_body=raw_void,
            webhook_secret=secret,
            credentials={},
            config={"shop_domain": "cancel.myshopify.com"},
        )
        == []
    )


def test_shopify_discount_allocations_balance_cleanly(client: TestClient) -> None:
    """Modern Shopify discount codes in discount_allocations balance to the øre."""
    company = _make_company(client, email="shopify-discount@example.no", orgnr="910000047")
    cid = company["id"]
    adapter = ShopifyAdapter()
    day = date(2026, 4, 15)

    # Modern Shopify leaves total_discount="0.00" and puts code discount in discount_allocations.
    discounted_order = _shopify_order(
        301,
        created_at=f"{day.isoformat()}T12:00:00+02:00",
        price="1000.00",
        total_price="800.00",
        total_discount="0.00",
        discount_allocations=[{"amount": "150.00"}, {"amount": "50.00"}],
        tax_price="160.00",
        shipping_lines=[
            {
                "price": "99.00",
                "discounted_price": "0.00",
                "tax_lines": [],
            }
        ],
    )
    # Legacy order with no discount_allocations still falls back to total_discount.
    legacy_order = _shopify_order(
        302,
        created_at=f"{day.isoformat()}T13:00:00+02:00",
        price="500.00",
        total_price="450.00",
        total_discount="50.00",
        discount_allocations=[],
        tax_price="90.00",
    )

    events = adapter._aggregate_orders_by_day(
        [discounted_order, legacy_order],
        shop_domain="discount.myshopify.com",
        since=day,
        until=day,
    )
    assert len(events) == 1
    ev = events[0]
    assert ev.gross_sales == Decimal("1250.00")
    assert ev.net_amount == Decimal("1250.00")
    assert not ev.warnings

    # Confirm the staged event plans a balanced voucher with zero blocking reasons.
    async def _check_plan() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            conn = CommerceConnection(
                company_id=cid,
                public_id="pub-discount-check",
                provider="shopify",
                display_name="Discount Shop",
                auth_mode="api_key",
                config_json={"shop_domain": "discount.myshopify.com"},
            )
            db.add(conn)
            await db.flush()
            res = await koblinger_sync.ingest_canonical_events(
                db, company=comp, connection=conn, events=events
            )
            row = await db.scalar(select(CommerceEvent).where(CommerceEvent.id == res.event_ids[0]))
            assert row is not None
            preview, _, _ = await plan_canonical_voucher(
                db, comp, row, config=conn.config_json, for_booking=False
            )
            assert preview.can_book is True
            assert preview.blocking_reasons == ()
            assert preview.total_debit == preview.total_credit == Decimal("1250.00")

    asyncio.run(_check_plan())


def test_shopify_link_pagination_over_250_orders_and_truncated_cursor_preservation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="shopify-pages@example.no", orgnr="910000055")
    cid = company["id"]
    day = date(2026, 4, 15)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shopify BigStore",
            "auth_mode": "api_key",
            "credentials": {"access_token": "shopify-token-placeholder"},
            "config": {"shop_domain": "bigstore.myshopify.com", "sync_mode": "daily_orders"},
            "auto_post": True,
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    page1_orders = [
        _shopify_order(
            i, created_at=f"{day.isoformat()}T10:00:00+02:00", price="10.00", tax_price="2.00"
        )
        for i in range(1, 251)
    ]
    page2_orders = [
        _shopify_order(
            i, created_at=f"{day.isoformat()}T11:00:00+02:00", price="10.00", tax_price="2.00"
        )
        for i in range(251, 266)
    ]

    async def _run_paginated_and_truncated() -> None:
        # 1. Full 2-page (265 orders > 250) sync succeeds and advances sync_cursor.
        def multi_page_handler(req: httpx.Request) -> httpx.Response:
            if "updated_at_min" in req.url.params:
                return httpx.Response(200, json={"orders": []})
            if req.url.params.get("page_info") == "page2token":
                return httpx.Response(200, json={"orders": page2_orders})
            return httpx.Response(
                200,
                json={"orders": page1_orders},
                headers={
                    "Link": (
                        "<https://bigstore.myshopify.com/admin/api/2025-01/orders.json"
                        '?limit=250&page_info=page2token>; rel="next"'
                    )
                },
            )

        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None
            async with _mock_client(multi_page_handler) as http_client:
                res = await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=day,
                    until=day,
                    http_client=http_client,
                )
            assert res.created_count == 1
            ev_row = await db.scalar(
                select(CommerceEvent).where(CommerceEvent.id == res.event_ids[0])
            )
            assert ev_row is not None
            assert ev_row.transaction_count == 265
            assert ev_row.gross_sales == Decimal("2650.00")
            assert conn.sync_cursor == day.isoformat()
            assert conn.last_sync_status == "ok"
            await db.commit()

        # 2. Truncated fetch (hits _SHOPIFY_MAX_PAGES) MUST NOT advance sync_cursor!
        next_day = date(2026, 4, 16)
        monkeypatch.setattr(shopify_mod, "_SHOPIFY_MAX_PAGES", 1)

        def truncated_handler(req: httpx.Request) -> httpx.Response:
            if "updated_at_min" in req.url.params:
                return httpx.Response(200, json={"orders": []})
            return httpx.Response(
                200,
                json={
                    "orders": [
                        _shopify_order(
                            999,
                            created_at=f"{next_day.isoformat()}T10:00:00+02:00",
                            price="100.00",
                            tax_price="20.00",
                        )
                    ]
                },
                headers={
                    "Link": (
                        "<https://bigstore.myshopify.com/admin/api/2025-01/orders.json"
                        '?limit=250&page_info=stillmore>; rel="next"'
                    )
                },
            )

        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None
            async with _mock_client(truncated_handler) as http_client:
                res_trunc = await koblinger_sync.sync_connection(
                    db,
                    company=comp,
                    connection=conn,
                    since=next_day,
                    until=next_day,
                    http_client=http_client,
                )
            # Cursor MUST stay at 2026-04-15 (never advance to 2026-04-16 on truncated fetch).
            assert conn.sync_cursor == day.isoformat()
            assert conn.last_sync_status == "partial"
            assert res_trunc.auto_booked_count == 0
            assert res_trunc.needs_review_count == 1
            await db.commit()

    asyncio.run(_run_paginated_and_truncated())


@pytest.mark.asyncio
async def test_shopify_rejects_cross_host_pagination_link() -> None:
    adapter = ShopifyAdapter()

    def hostile_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"orders": []},
            headers={
                "Link": (
                    '<https://evil.example/admin/api/2025-01/orders.json?page_info=x>; rel="next"'
                )
            },
        )

    async with _mock_client(hostile_handler) as client:
        with pytest.raises(ConnectorSyncError, match="ugyldig pagineringslenke"):
            await adapter.fetch_events(
                credentials={"access_token": "shopify-token-placeholder"},
                config={"shop_domain": "safe.myshopify.com"},
                since=date(2026, 4, 15),
                until=date(2026, 4, 15),
                http_client=client,
            )


@pytest.mark.asyncio
async def test_stripe_zettle_sumup_klarna_full_pagination_and_truncation_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Stripe: multi-page payouts + multi-page balance_transactions
    stripe = StripeAdapter()

    def stripe_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/payouts":
            if req.url.params.get("starting_after") == "po_1":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "po_2",
                                "amount": 50000,
                                "currency": "nok",
                                "arrival_date": 1776211200,
                                "status": "paid",
                            }
                        ],
                        "has_more": False,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "po_1",
                            "amount": 100000,
                            "currency": "nok",
                            "arrival_date": 1776211200,
                            "status": "paid",
                        }
                    ],
                    "has_more": True,
                },
            )
        if req.url.path == "/v1/balance_transactions":
            payout_id = req.url.params.get("payout")
            if payout_id == "po_1" and not req.url.params.get("starting_after"):
                return httpx.Response(
                    200,
                    json={
                        "data": [{"id": "txn_1", "type": "charge", "amount": 60000, "fee": 0}],
                        "has_more": True,
                    },
                )
            if payout_id == "po_1" and req.url.params.get("starting_after") == "txn_1":
                return httpx.Response(
                    200,
                    json={
                        "data": [{"id": "txn_2", "type": "charge", "amount": 40000, "fee": 0}],
                        "has_more": False,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [{"id": "txn_3", "type": "charge", "amount": 50000, "fee": 0}],
                    "has_more": False,
                },
            )
        return httpx.Response(404)

    async with _mock_client(stripe_handler) as client:
        st_evs = await stripe.fetch_events(
            credentials={"api_key": "rk_test_0000"},
            config={},
            since=date(2026, 4, 1),
            until=date(2026, 4, 30),
            http_client=client,
        )
    assert isinstance(st_evs, ConnectorEventBatch)
    assert st_evs.truncated is False
    assert [ev.external_event_id for ev in st_evs] == ["stripe_payout_po_1", "stripe_payout_po_2"]
    assert st_evs[0].gross_sales == Decimal("1000.00")

    # Stripe cap sets truncated=True
    monkeypatch.setattr(stripe_mod, "_STRIPE_MAX_PAYOUT_PAGES", 1)
    async with _mock_client(stripe_handler) as client:
        st_trunc = await stripe.fetch_events(
            credentials={"api_key": "rk_test_0000"},
            config={},
            since=date(2026, 4, 1),
            until=date(2026, 4, 30),
            http_client=client,
        )
    assert isinstance(st_trunc, ConnectorEventBatch)
    assert st_trunc.truncated is True

    # 2. Zettle: multi-page purchases via lastPurchaseHash + linkUrls rel="next"
    zettle = ZettleAdapter()

    def zettle_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth.zettle.com":
            return httpx.Response(200, json={"access_token": "zt-tok"})
        if req.url.params.get("lastPurchaseHash") == "hash_p1":
            return httpx.Response(
                200,
                json={
                    "purchases": [
                        {
                            "purchaseUUID1": "u-2",
                            "timestamp": "2026-04-15T14:00:00Z",
                            "currency": "NOK",
                            "products": [
                                {"quantity": "1", "unitPrice": 20000, "vatPercentage": 25}
                            ],
                            "payments": [{"type": "IZETTLE_CARD", "amount": 20000}],
                        }
                    ],
                    "lastPurchaseHash": "hash_p2",
                },
            )
        return httpx.Response(
            200,
            json={
                "purchases": [
                    {
                        "purchaseUUID1": "u-1",
                        "timestamp": "2026-04-15T10:00:00Z",
                        "currency": "NOK",
                        "products": [{"quantity": "1", "unitPrice": 30000, "vatPercentage": 25}],
                        "payments": [{"type": "IZETTLE_CARD", "amount": 30000}],
                    }
                ],
                "lastPurchaseHash": "hash_p1",
                "linkUrls": [
                    'https://purchase.izettle.com/purchases/v2?lastPurchaseHash=hash_p1; rel="next"'
                ],
            },
        )

    async with _mock_client(zettle_handler) as client:
        zt_evs = await zettle.fetch_events(
            credentials={"client_id": "zt-cid", "api_key": "zt-jwt"},
            config={},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    assert isinstance(zt_evs, ConnectorEventBatch)
    assert zt_evs.truncated is False
    assert zt_evs[0].gross_sales == Decimal("500.00")
    assert zt_evs[0].transaction_count == 2

    monkeypatch.setattr(zettle_mod, "_ZETTLE_MAX_PAGES", 1)
    async with _mock_client(zettle_handler) as client:
        zt_trunc = await zettle.fetch_events(
            credentials={"client_id": "zt-cid", "api_key": "zt-jwt"},
            config={},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    assert isinstance(zt_trunc, ConnectorEventBatch)
    assert zt_trunc.truncated is True

    # 3. SumUp: multi-page transactions via links[].rel="next"
    sumup = SumUpAdapter()

    def sumup_handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("oldest_ref") == "ref_page1":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "tx-2",
                            "status": "SUCCESSFUL",
                            "type": "PAYMENT",
                            "timestamp": "2026-04-15T15:00:00Z",
                            "currency": "NOK",
                            "amount": "400.00",
                            "fee_amount": "7.00",
                        }
                    ],
                    "links": [],
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "tx-1",
                        "status": "SUCCESSFUL",
                        "type": "PAYMENT",
                        "timestamp": "2026-04-15T10:00:00Z",
                        "currency": "NOK",
                        "amount": "600.00",
                        "fee_amount": "10.00",
                    }
                ],
                "links": [{"rel": "next", "href": "oldest_ref=ref_page1&limit=500"}],
            },
        )

    async with _mock_client(sumup_handler) as client:
        su_evs = await sumup.fetch_events(
            credentials={"api_key": "sumup-dummy"},
            config={"merchant_code": "M100"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    assert isinstance(su_evs, ConnectorEventBatch)
    assert su_evs.truncated is False
    assert su_evs[0].gross_sales == Decimal("1000.00")
    assert su_evs[0].fees == Decimal("17.00")

    monkeypatch.setattr(sumup_mod, "_SUMUP_MAX_PAGES", 1)
    async with _mock_client(sumup_handler) as client:
        su_trunc = await sumup.fetch_events(
            credentials={"api_key": "sumup-dummy"},
            config={"merchant_code": "M100"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    assert isinstance(su_trunc, ConnectorEventBatch)
    assert su_trunc.truncated is True

    # 4. Klarna: multi-page payouts via offset + pagination.total/next
    klarna = KlarnaAdapter()

    def klarna_handler(req: httpx.Request) -> httpx.Response:
        offset = int(req.url.params.get("offset", "0"))
        if offset == 0:
            return httpx.Response(
                200,
                json={
                    "payouts": [
                        {
                            "payment_reference": "KLR-1",
                            "currency_code": "NOK",
                            "payout_date": "2026-04-15T10:00:00Z",
                            "transactions_count": 2,
                            "totals": {
                                "sale_amount": 200000,
                                "return_amount": 0,
                                "commission_amount": 5000,
                                "fee_amount": 0,
                                "fee_correction_amount": 0,
                                "settlement_amount": 195000,
                            },
                        }
                    ],
                    "pagination": {
                        "count": 1,
                        "total": 2,
                        "next": "https://api.klarna.com/settlements/v1/payouts?offset=1&size=100",
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "payouts": [
                    {
                        "payment_reference": "KLR-2",
                        "currency_code": "NOK",
                        "payout_date": "2026-04-16T10:00:00Z",
                        "transactions_count": 1,
                        "totals": {
                            "sale_amount": 100000,
                            "return_amount": 0,
                            "commission_amount": 2500,
                            "fee_amount": 0,
                            "fee_correction_amount": 0,
                            "settlement_amount": 97500,
                        },
                    }
                ],
                "pagination": {"count": 1, "total": 2, "next": None},
            },
        )

    async with _mock_client(klarna_handler) as client:
        kl_evs = await klarna.fetch_events(
            credentials={"api_username": "u", "api_password": "p"},
            config={"environment": "eu"},
            since=date(2026, 4, 1),
            until=date(2026, 4, 30),
            http_client=client,
        )
    assert isinstance(kl_evs, ConnectorEventBatch)
    assert kl_evs.truncated is False
    assert [ev.external_event_id for ev in kl_evs] == ["klarna_payout_KLR-1", "klarna_payout_KLR-2"]

    monkeypatch.setattr(klarna_mod, "_KLARNA_MAX_PAGES", 1)
    async with _mock_client(klarna_handler) as client:
        kl_trunc = await klarna.fetch_events(
            credentials={"api_username": "u", "api_password": "p"},
            config={"environment": "eu"},
            since=date(2026, 4, 1),
            until=date(2026, 4, 30),
            http_client=client,
        )
    assert isinstance(kl_trunc, ConnectorEventBatch)
    assert kl_trunc.truncated is True
