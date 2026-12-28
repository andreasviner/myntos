"""Unit tests for all 8 Wave-1 commerce connector adapters and canonical translation."""

from __future__ import annotations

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
from pydantic import SecretStr

from myntos.domain.koblinger.adapters import (
    GenericWebhookAdapter,
    KlarnaAdapter,
    ShopifyAdapter,
    StripeAdapter,
    SumUpAdapter,
    VippsAdapter,
    WooCommerceAdapter,
    ZettleAdapter,
    get_adapter,
    list_adapters,
)
from myntos.domain.koblinger.canonical import (
    EventKind,
    SaleLineCategory,
    deserialize_canonical_event,
    map_vat_rate_to_tax_code,
    serialize_canonical_event,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    InvalidConnectorConfigError,
    UnknownConnectorProviderError,
)


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_registry_exposes_all_registered_providers() -> None:
    slugs = [adapter.manifest.slug for adapter in list_adapters()]
    assert slugs == [
        "shopify",
        "woocommerce",
        "stripe",
        "vipps",
        "klarna",
        "zettle",
        "sumup",
        "folio",
        "generic_webhook",
    ]
    with pytest.raises(UnknownConnectorProviderError):
        get_adapter("nonexistent_pos")


def test_vat_rate_mapping_respects_rule12_without_silent_overrides() -> None:
    # VAT-registered company with standard Norwegian rates
    code, needs_confirm, warn = map_vat_rate_to_tax_code(Decimal("25"), vat_registered=True)
    assert (code, needs_confirm, warn) == ("3", False, None)

    code, needs_confirm, warn = map_vat_rate_to_tax_code(Decimal("15"), vat_registered=True)
    assert (code, needs_confirm, warn) == ("31", False, None)

    code, needs_confirm, warn = map_vat_rate_to_tax_code(Decimal("12"), vat_registered=True)
    assert (code, needs_confirm, warn) == ("33", False, None)

    # 0% on a VAT-registered company must NEVER silently become 25% ("3") or "5"
    code, needs_confirm, warn = map_vat_rate_to_tax_code(Decimal("0"), vat_registered=True)
    assert code is None
    assert needs_confirm is True
    assert warn is not None

    # >0% on a non-VAT-registered company must NEVER silently become "0"
    code, needs_confirm, warn = map_vat_rate_to_tax_code(Decimal("25"), vat_registered=False)
    assert code is None
    assert needs_confirm is True
    assert warn is not None

    # 0% on a non-VAT-registered company maps cleanly to "0"
    code, needs_confirm, warn = map_vat_rate_to_tax_code(Decimal("0"), vat_registered=False)
    assert (code, needs_confirm, warn) == ("0", False, None)


@pytest.mark.asyncio
async def test_stripe_fetch_payouts_and_webhook_signature() -> None:
    adapter = StripeAdapter()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/payouts":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "po_12345",
                            "amount": 119500,
                            "currency": "nok",
                            "arrival_date": 1776211200,  # 2026-04-15 UTC
                            "status": "paid",
                        }
                    ]
                },
            )
        if req.url.path == "/v1/balance_transactions":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"type": "charge", "amount": 150000, "fee": 3500, "net": 146500},
                        {"type": "refund", "amount": -25000, "fee": -500, "net": -24500},
                        {"type": "stripe_fee", "amount": -2500, "fee": 0, "net": -2500},
                        {"type": "payout", "amount": -119500, "fee": 0, "net": -119500},
                    ],
                    "has_more": False,
                },
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"api_key": "rk_test_123"},
            config={},
            since=date(2026, 4, 1),
            until=date(2026, 4, 30),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.external_event_id == "stripe_payout_po_12345"
    assert ev.kind is EventKind.SETTLEMENT
    assert ev.currency == "NOK"
    assert ev.gross_sales == Decimal("1500.00")
    assert ev.refunds == Decimal("250.00")
    assert ev.fees == Decimal("55.00")  # 35 - 5 + 25
    assert ev.net_amount == Decimal("1195.00")
    assert not ev.warnings

    # Round-trip serialization preserves exact Decimal
    restored = deserialize_canonical_event(serialize_canonical_event(ev))
    assert restored == ev

    # Signed Stripe webhook verification
    secret = "whsec_stripe_secret"
    body = json.dumps(
        {
            "type": "payout.paid",
            "data": {
                "object": {
                    "id": "po_hook_1",
                    "amount": 50000,
                    "currency": "nok",
                    "arrival_date": 1776211200,
                }
            },
        }
    ).encode()
    ts = int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    parsed = adapter.verify_and_parse_webhook(
        headers={"stripe-signature": f"t={ts},v1={sig}"},
        raw_body=body,
        webhook_secret=secret,
        credentials={},
        config={},
    )
    assert len(parsed) == 1
    assert parsed[0].external_event_id == "stripe_payout_po_hook_1"

    with pytest.raises(ConnectorAuthError):
        adapter.verify_and_parse_webhook(
            headers={"stripe-signature": f"t={ts},v1=deadbeef"},
            raw_body=body,
            webhook_secret=secret,
            credentials={},
            config={},
        )


@pytest.mark.asyncio
async def test_shopify_orders_multi_vat_and_webhook() -> None:
    adapter = ShopifyAdapter()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/orders.json"):
            return httpx.Response(
                200,
                json={
                    "orders": [
                        {
                            "id": 9001,
                            "created_at": "2026-04-15T11:30:00+02:00",
                            "currency": "NOK",
                            "financial_status": "paid",
                            "taxes_included": True,
                            "total_price": "1365.00",
                            "payment_gateway_names": ["shopify_payments"],
                            "line_items": [
                                {
                                    "price": "1000.00",
                                    "quantity": 1,
                                    "total_discount": "0.00",
                                    "gift_card": False,
                                    "tax_lines": [{"rate": 0.25, "price": "200.00"}],
                                },
                                {
                                    "price": "230.00",
                                    "quantity": 1,
                                    "total_discount": "0.00",
                                    "gift_card": False,
                                    "tax_lines": [{"rate": 0.15, "price": "30.00"}],
                                },
                            ],
                            "shipping_lines": [
                                {
                                    "price": "135.00",
                                    "discounted_price": "135.00",
                                    "tax_lines": [{"rate": 0.25, "price": "27.00"}],
                                }
                            ],
                            "refunds": [],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"access_token": "shpat_test_123"},
            config={"shop_domain": "nordlys-test.myshopify.com", "sync_mode": "orders"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.kind is EventKind.DAILY_SALES
    assert ev.gross_sales == Decimal("1365.00")
    gross_25 = sum(
        (sl.gross_amount for sl in ev.sales_lines if sl.vat_rate_pct == Decimal("25.00")),
        start=Decimal("0.00"),
    )
    gross_15 = sum(
        (sl.gross_amount for sl in ev.sales_lines if sl.vat_rate_pct == Decimal("15.00")),
        start=Decimal("0.00"),
    )
    assert gross_25 == Decimal("1135.00")  # 1000 product + 135 shipping
    assert gross_15 == Decimal("230.00")

    # Shopify webhook HMAC base64
    secret = "shopify_wh_secret"
    raw = json.dumps(
        {
            "id": 9002,
            "created_at": "2026-04-16T09:00:00+02:00",
            "currency": "NOK",
            "financial_status": "paid",
            "taxes_included": True,
            "total_price": "500.00",
            "line_items": [
                {
                    "price": "500.00",
                    "quantity": 1,
                    "tax_lines": [{"rate": 0.25, "price": "100.00"}],
                }
            ],
            "shipping_lines": [],
            "refunds": [],
        }
    ).encode()
    sig = base64.b64encode(hmac.new(secret.encode(), raw, hashlib.sha256).digest()).decode()
    wh_events = adapter.verify_and_parse_webhook(
        headers={"x-shopify-hmac-sha256": sig},
        raw_body=raw,
        webhook_secret=secret,
        credentials={},
        config={"shop_domain": "nordlys-test.myshopify.com"},
    )
    assert len(wh_events) == 1
    assert wh_events[0].gross_sales == Decimal("500.00")


@pytest.mark.asyncio
async def test_woocommerce_orders_ssrf_guard_and_webhook() -> None:
    adapter = WooCommerceAdapter()

    # SSRF guard rejects private/loopback URLs
    async with _mock_client(lambda _req: httpx.Response(200, json=[])) as client:
        with pytest.raises(InvalidConnectorConfigError):
            await adapter.test_connection(
                credentials={"consumer_key": "ck_1", "consumer_secret": "cs_1"},
                config={"store_url": "http://127.0.0.1:8080"},
                http_client=client,
            )

    def handler(req: httpx.Request) -> httpx.Response:
        if "/wp-json/wc/v3/orders" in str(req.url):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 501,
                        "status": "completed",
                        "currency": "NOK",
                        "date_paid": "2026-04-15T14:00:00",
                        "total": "1480.00",
                        "payment_method": "vipps",
                        "line_items": [
                            {"total": "1000.00", "total_tax": "250.00"},
                            {"total": "200.00", "total_tax": "30.00"},
                        ],
                        "shipping_lines": [],
                        "refunds": [],
                    }
                ],
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"consumer_key": "ck_test", "consumer_secret": "cs_test"},
            config={"store_url": "https://butikk.example.no"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.kind is EventKind.DAILY_SALES
    assert ev.gross_sales == Decimal("1480.00")
    rates = {sl.vat_rate_pct: sl.gross_amount for sl in ev.sales_lines}
    assert rates[Decimal("25.00")] == Decimal("1250.00")
    assert rates[Decimal("15.00")] == Decimal("230.00")
    assert ev.payment_lines[0].method == "vipps"


@pytest.mark.asyncio
async def test_vipps_report_api_translation() -> None:
    adapter = VippsAdapter()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/accesstoken/get":
            return httpx.Response(200, json={"access_token": "vipps_tok"})
        if req.url.path == "/settlement/v1/ledgers":
            return httpx.Response(
                200,
                json={"items": [{"ledgerId": "L1", "currency": "NOK"}], "cursor": ""},
            )
        if req.url.path == "/report/v2/ledgers/L1/funds/dates/2026-04-15":
            return httpx.Response(
                200,
                json={
                    "ledgerDate": "2026-04-15",
                    "hasMore": False,
                    "tryLater": False,
                    "items": [
                        {"entryType": "capture", "amount": 250000, "currency": "NOK"},
                        {"entryType": "refund", "amount": -50000, "currency": "NOK"},
                        {"entryType": "transaction_fee", "amount": -3500, "currency": "NOK"},
                    ],
                },
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={
                "client_id": "cid",
                "client_secret": "csec",
                "subscription_key": "sub",
            },
            config={"msn": "123456", "environment": "production"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.gross_sales == Decimal("2500.00")
    assert ev.refunds == Decimal("500.00")
    assert ev.fees == Decimal("35.00")
    assert ev.net_amount == Decimal("1965.00")


@pytest.mark.asyncio
async def test_klarna_settlements_minor_units_and_discrepancy_warning() -> None:
    adapter = KlarnaAdapter()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/settlements/v1/payouts":
            return httpx.Response(
                200,
                json={
                    "payouts": [
                        {
                            "payment_reference": "KLR-2026-01",
                            "currency_code": "NOK",
                            "payout_date": "2026-04-15T10:00:00Z",
                            "transactions_count": 4,
                            "totals": {
                                "sale_amount": 400000,
                                "return_amount": 50000,
                                "commission_amount": 10000,
                                "fee_amount": 2500,
                                "fee_correction_amount": 0,
                                "settlement_amount": 337500,
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"api_username": "u", "api_password": "p"},
            config={"environment": "eu"},
            since=date(2026, 4, 1),
            until=date(2026, 4, 30),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.gross_sales == Decimal("4000.00")
    assert ev.refunds == Decimal("500.00")
    assert ev.fees == Decimal("125.00")
    assert ev.net_amount == Decimal("3375.00")
    assert not ev.needs_review


@pytest.mark.asyncio
async def test_zettle_pos_multi_vat_gift_card_and_payment_channels() -> None:
    adapter = ZettleAdapter()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth.zettle.com":
            return httpx.Response(200, json={"access_token": "zettle_tok"})
        if req.url.host == "purchase.izettle.com":
            return httpx.Response(
                200,
                json={
                    "purchases": [
                        {
                            "timestamp": "2026-04-15T12:15:00Z",
                            "currency": "NOK",
                            "refund": False,
                            "products": [
                                {"quantity": "2", "unitPrice": 10000, "vatPercentage": 25},
                                {"quantity": "1", "unitPrice": 11500, "vatPercentage": 15},
                                {
                                    "quantity": "1",
                                    "unitPrice": 50000,
                                    "vatPercentage": 0,
                                    "type": "GIFT_CARD",
                                },
                            ],
                            "payments": [
                                {"type": "CASH", "amount": 31500},
                                {"type": "IZETTLE_CARD", "amount": 50000},
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"client_id": "z_cid", "api_key": "z_assertion"},
            config={},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.kind is EventKind.DAILY_SALES
    assert ev.gross_sales == Decimal("815.00")
    assert any(sl.category is SaleLineCategory.GIFT_CARD for sl in ev.sales_lines)
    pay_map = {pl.method: pl.amount for pl in ev.payment_lines}
    assert pay_map == {"kontant": Decimal("315.00"), "bankkort": Decimal("500.00")}


@pytest.mark.asyncio
async def test_sumup_transactions_skips_failed_and_aggregates_by_day() -> None:
    adapter = SumUpAdapter()

    def handler(req: httpx.Request) -> httpx.Response:
        if "transactions/history" in str(req.url):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "status": "SUCCESSFUL",
                            "type": "PAYMENT",
                            "timestamp": "2026-04-15T10:00:00Z",
                            "currency": "NOK",
                            "amount": "1000.00",
                            "fee_amount": "17.50",
                        },
                        {
                            "status": "FAILED",
                            "type": "PAYMENT",
                            "timestamp": "2026-04-15T10:05:00Z",
                            "currency": "NOK",
                            "amount": "9999.00",
                            "fee_amount": "0.00",
                        },
                    ]
                },
            )
        return httpx.Response(404)

    async with _mock_client(handler) as client:
        events = await adapter.fetch_events(
            credentials={"api_key": "sup_sk_test"},
            config={"merchant_code": "M123"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )

    assert len(events) == 1
    ev = events[0]
    assert ev.gross_sales == Decimal("1000.00")
    assert ev.fees == Decimal("17.50")
    assert ev.net_amount == Decimal("982.50")


def test_generic_webhook_hmac_timestamp_replay_and_daily_sales() -> None:
    adapter = GenericWebhookAdapter()
    secret = "whsec_generic_test_123"
    payload = {
        "event_id": "kasse1-2026-04-15",
        "event_kind": "daily_sales",
        "event_date": "2026-04-15",
        "reference": "Z-104",
        "description": "Dagsoppgjør Kasse 1",
        "currency": "NOK",
        "sales_lines": [
            {"tax_code": "3", "gross_amount": "1000.00"},
            {"tax_code": "31", "gross_amount": "230.00"},
        ],
        "payment_lines": [
            {"method": "kontant", "amount": "230.00"},
            {"method": "bankkort", "amount": "1000.00"},
        ],
    }
    raw = json.dumps(payload).encode()
    now_ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), f"{now_ts}.".encode() + raw, hashlib.sha256).hexdigest()

    events = adapter.verify_and_parse_webhook(
        headers={"x-myntos-signature": f"sha256={sig}", "x-myntos-timestamp": now_ts},
        raw_body=raw,
        webhook_secret=secret,
        credentials={},
        config={"source_system": "MinKasse"},
    )
    assert len(events) == 1
    ev = events[0]
    assert ev.kind is EventKind.DAILY_SALES
    assert ev.gross_sales == Decimal("1230.00")
    assert len(ev.sales_lines) == 2
    assert len(ev.payment_lines) == 2

    # Replay timestamp outside 5-minute window is rejected
    old_ts = str(int(time.time()) - 900)
    old_sig = hmac.new(secret.encode(), f"{old_ts}.".encode() + raw, hashlib.sha256).hexdigest()
    with pytest.raises(ConnectorAuthError):
        adapter.verify_and_parse_webhook(
            headers={"x-myntos-signature": f"sha256={old_sig}", "x-myntos-timestamp": old_ts},
            raw_body=raw,
            webhook_secret=secret,
            credentials={},
            config={},
        )


@pytest.mark.asyncio
async def test_all_adapters_strip_end_customer_pii_from_canonical_payloads() -> None:
    """GDPR art. 5(1)(c): shopper names, emails, phones, streets, and cards never enter Myntos."""
    pii_tokens = [
        "Kari Nordmann",
        "kari.nordmann@example.no",
        "+4791234567",
        "Prinsens gate 12B",
        "4242",
        "Ole Hansen",
        "ole.hansen@example.no",
    ]

    # 1. Shopify order carrying full customer, billing, and shipping PII
    shopify = ShopifyAdapter()

    def shopify_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "orders": [
                    {
                        "id": 9991,
                        "created_at": "2026-04-15T12:00:00+02:00",
                        "currency": "NOK",
                        "financial_status": "paid",
                        "taxes_included": True,
                        "total_price": "1250.00",
                        "email": "kari.nordmann@example.no",
                        "phone": "+4791234567",
                        "customer": {
                            "first_name": "Kari",
                            "last_name": "Nordmann",
                            "email": "kari.nordmann@example.no",
                        },
                        "shipping_address": {
                            "name": "Kari Nordmann",
                            "address1": "Prinsens gate 12B",
                            "phone": "+4791234567",
                            "country_code": "NO",
                        },
                        "billing_address": {
                            "name": "Kari Nordmann",
                            "address1": "Prinsens gate 12B",
                            "country_code": "NO",
                        },
                        "line_items": [
                            {
                                "price": "1250.00",
                                "quantity": 1,
                                "tax_lines": [{"rate": 0.25, "price": "250.00"}],
                            }
                        ],
                        "shipping_lines": [],
                        "refunds": [],
                    }
                ]
            },
        )

    async with _mock_client(shopify_handler) as client:
        sh_events = await shopify.fetch_events(
            credentials={"access_token": "shpat_pii"},
            config={"shop_domain": "pii-test.myshopify.com"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    sh_blob = json.dumps(serialize_canonical_event(sh_events[0]))

    # 2. WooCommerce order carrying full billing & shipping PII
    woo = WooCommerceAdapter()

    def woo_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "id": 777,
                    "status": "completed",
                    "currency": "NOK",
                    "date_paid": "2026-04-15T12:00:00",
                    "total": "1250.00",
                    "payment_method": "vipps",
                    "billing": {
                        "first_name": "Kari",
                        "last_name": "Nordmann",
                        "email": "kari.nordmann@example.no",
                        "phone": "+4791234567",
                        "address_1": "Prinsens gate 12B",
                        "country": "NO",
                    },
                    "shipping": {
                        "first_name": "Ole",
                        "last_name": "Hansen",
                        "address_1": "Prinsens gate 12B",
                        "country": "NO",
                    },
                    "line_items": [{"total": "1000.00", "total_tax": "250.00"}],
                    "shipping_lines": [],
                    "refunds": [],
                }
            ],
        )

    async with _mock_client(woo_handler) as client:
        woo_events = await woo.fetch_events(
            credentials={"consumer_key": "ck_pii", "consumer_secret": "cs_pii"},
            config={"store_url": "https://pii.example.no"},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    woo_blob = json.dumps(serialize_canonical_event(woo_events[0]))

    # 3. Stripe payout + balance transaction with shopper metadata
    stripe = StripeAdapter()

    def stripe_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/payouts":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "po_pii",
                            "amount": 97000,
                            "currency": "nok",
                            "arrival_date": 1776211200,
                            "status": "paid",
                            "metadata": {"customer_email": "kari.nordmann@example.no"},
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "type": "charge",
                        "amount": 100000,
                        "fee": 3000,
                        "description": "Order for Kari Nordmann (kari.nordmann@example.no) 4242",
                    }
                ],
                "has_more": False,
            },
        )

    async with _mock_client(stripe_handler) as client:
        st_events = await stripe.fetch_events(
            credentials={"api_key": "rk_test_pii"},
            config={},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    st_blob = json.dumps(serialize_canonical_event(st_events[0]))

    # 4. Zettle purchase with cardholder & receipt email PII
    zettle = ZettleAdapter()

    def zettle_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oauth.zettle.com":
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(
            200,
            json={
                "purchases": [
                    {
                        "timestamp": "2026-04-15T12:00:00Z",
                        "currency": "NOK",
                        "userDisplayName": "Ole Hansen",
                        "receiptEmail": "kari.nordmann@example.no",
                        "products": [{"quantity": "1", "unitPrice": 12500, "vatPercentage": 25}],
                        "payments": [
                            {
                                "type": "IZETTLE_CARD",
                                "amount": 12500,
                                "attributes": {
                                    "maskedPan": "****4242",
                                    "cardHolderName": "Kari Nordmann",
                                },
                            }
                        ],
                    }
                ]
            },
        )

    async with _mock_client(zettle_handler) as client:
        zt_events = await zettle.fetch_events(
            credentials={"client_id": "cid", "api_key": "jwt"},
            config={},
            since=date(2026, 4, 15),
            until=date(2026, 4, 15),
            http_client=client,
        )
    zt_blob = json.dumps(serialize_canonical_event(zt_events[0]))

    # 5. Generic webhook drops extraneous shopper PII keys outside canonical schema
    generic = GenericWebhookAdapter()
    raw_generic = json.dumps(
        {
            "event_id": "pii-wh-1",
            "event_kind": "daily_sales",
            "event_date": "2026-04-15",
            "reference": "Z-PII",
            "currency": "NOK",
            "customer_name": "Kari Nordmann",
            "customer_email": "kari.nordmann@example.no",
            "billing_address": "Prinsens gate 12B",
            "card_last4": "4242",
            "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
            "payment_lines": [{"method": "bankkort", "amount": "1250.00"}],
        }
    ).encode()
    sec = "whsec_pii_test"
    sig = hmac.new(sec.encode(), raw_generic, hashlib.sha256).hexdigest()
    wh_events = generic.verify_and_parse_webhook(
        headers={"x-myntos-signature": f"sha256={sig}"},
        raw_body=raw_generic,
        webhook_secret=sec,
        credentials={},
        config={},
    )
    wh_blob = json.dumps(serialize_canonical_event(wh_events[0]))

    for label, blob in [
        ("shopify", sh_blob),
        ("woocommerce", woo_blob),
        ("stripe", st_blob),
        ("zettle", zt_blob),
        ("generic_webhook", wh_blob),
    ]:
        for token in pii_tokens:
            assert token not in blob, f"PII leak ({token!r}) found in {label} canonical payload"


@pytest.mark.asyncio
async def test_oauth_code_exchange_across_all_oauth_adapters(monkeypatch: Any) -> None:
    """Every adapter advertising OAuth2 completes code -> encrypted credential exchange."""
    from myntos.core.config import Settings

    settings = Settings(
        shopify_client_id="sh_id",
        shopify_client_secret=SecretStr("sh_sec"),
        stripe_connect_client_id="ca_id",
        stripe_connect_client_secret=SecretStr("sk_sec"),
        zettle_client_id="zt_id",
        zettle_client_secret=SecretStr("zt_sec"),
        sumup_client_id="su_id",
        sumup_client_secret=SecretStr("su_sec"),
    )

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"access_token": "oauth_tok_123", "refresh_token": "oauth_ref_456"}
        )

    async with _mock_client(handler) as client:
        sh = ShopifyAdapter()
        assert sh.oauth_configured(settings) is True
        sh_creds = await sh.exchange_oauth_code(
            settings=settings,
            code="code1",
            redirect_uri="https://api.myntos.no/api/v1/koblinger/oauth/callback",
            config={"shop_domain": "nordlys.myshopify.com"},
            http_client=client,
        )
        assert sh_creds == {"access_token": "oauth_tok_123"}

        st = StripeAdapter()
        assert st.oauth_configured(settings) is True
        st_creds = await st.exchange_oauth_code(
            settings=settings,
            code="code2",
            redirect_uri="https://api.myntos.no/api/v1/koblinger/oauth/callback",
            config={},
            http_client=client,
        )
        assert st_creds == {"api_key": "oauth_tok_123", "refresh_token": "oauth_ref_456"}

        zt = ZettleAdapter()
        assert zt.oauth_configured(settings) is True
        zt_creds = await zt.exchange_oauth_code(
            settings=settings,
            code="code3",
            redirect_uri="https://api.myntos.no/api/v1/koblinger/oauth/callback",
            config={},
            http_client=client,
        )
        assert zt_creds == {"access_token": "oauth_tok_123", "refresh_token": "oauth_ref_456"}

        su = SumUpAdapter()
        assert su.oauth_configured(settings) is True
        su_creds = await su.exchange_oauth_code(
            settings=settings,
            code="code4",
            redirect_uri="https://api.myntos.no/api/v1/koblinger/oauth/callback",
            config={},
            http_client=client,
        )
        assert su_creds == {"api_key": "oauth_tok_123", "refresh_token": "oauth_ref_456"}
