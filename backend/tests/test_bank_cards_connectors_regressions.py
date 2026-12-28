"""Regression tests for Dec 23 review findings: Bank, ZTL Payments, Firmakort, OCR,
ZTL Sync backoff, Open Banking placeholders, and Commerce Connectors (Shopify/Woo/Stripe).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import OSLO, utc_now
from myntos.domain.bank import ocr as ocr_module
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.models import BankStatement, BankStatementFile, BankStatementLine
from myntos.domain.bank.payment_models import BankConnectedAccount, BankPaymentInstruction
from myntos.domain.firmakort import parsers as card_parsers
from myntos.domain.firmakort import service as firmakort_service
from myntos.domain.koblinger import SyncResult
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import get_adapter
from myntos.domain.koblinger.canonical import (
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
)
from myntos.domain.koblinger.errors import ConnectorAuthError, ConnectorSyncError
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.models import PayrollRunStatus
from myntos.integrations import norgesbank, open_banking, ztl_service, ztl_sync
from tests.conftest import register, write
from tests.test_bank_api import YEAR
from tests.test_cashflow_api import record
from tests.test_faktura_api import create_draft, issue
from tests.test_psd2_workflow_payments import (
    FIXED_UTC_NOW,
    SKATTEETATEN_MVA_ACCOUNT,
    _create_supplier,
    _create_supplier_invoice,
    _seed_mva_filing,
    _seed_payroll_run,
)
from tests.test_ztl_psd2 import (
    BROWSER_UA,
    CREDITOR_NO,
    ORGNR_A,
    VALID_KID,
    FakeZtlServer,
    fake_ztl,
)
from tests.test_ztl_psd2 import _create_company as _ztl_create_company
from tests.test_ztl_psd2 import _setup_ready_account as _ztl_setup_ready_account
from tests.test_ztl_sync import (
    ExtendedFakeZtlServer,
    ext_ztl,
)
from tests.test_ztl_sync import _sessions_and_storage as _sync_sessions_and_storage

# Re-export fixtures for pytest discovery.
__all__ = ["ext_ztl", "fake_ztl"]

ACCOUNT_1 = "15062033158"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app: Any = client.app
    return cast(async_sessionmaker[AsyncSession], app.dependency_overrides[get_import_sessions]())


def _make_company(
    client: TestClient,
    *,
    email: str,
    name: str = "Desember Kontroll AS",
    orgnr: str = "910000004",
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
            "first_financial_year": YEAR - 1,
            "address_line": "Storgata 10",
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


def _create_card(client: TestClient, cid: int, name: str, last_four: str) -> int:
    res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": name,
            "last_four": last_four,
            "issuer": "eurocard",
            "holder_name": "Kort",
        },
    )
    assert res.status_code == 201, res.text
    return int(res.json()["id"])


# --- 1. #19 Shopify & WooCommerce refunds booked once (never double-booked) -----


def test_shopify_and_woocommerce_refunds_booked_once_not_double_booked(
    client: TestClient,
) -> None:
    company = _make_company(client, email="dec23-refunds@example.no")
    cid = company["id"]
    day1 = date(YEAR, 4, 10)
    day2 = date(YEAR, 4, 11)
    day4 = date(YEAR, 4, 13)

    sh_conn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shopify Test",
            "auth_mode": "api_key",
            "credentials": {"access_token": "shpat_dec23_token"},
            "config": {"shop_domain": "dec23-shop.myshopify.com", "sync_mode": "daily_orders"},
            "verify_connection": False,
        },
    )
    assert sh_conn_resp.status_code == 201, sh_conn_resp.text
    sh_conn_id = sh_conn_resp.json()["connection"]["id"]
    sh_public_id = sh_conn_resp.json()["connection"]["public_id"]
    sh_secret = sh_conn_resp.json()["webhook_secret"]

    wc_conn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "woocommerce",
            "display_name": "Woo Test",
            "auth_mode": "api_key",
            "credentials": {"consumer_key": "ck_dec23", "consumer_secret": "cs_dec23"},
            "config": {"store_url": "https://dec23.example.no"},
            "verify_connection": False,
        },
    )
    assert wc_conn_resp.status_code == 201, wc_conn_resp.text
    wc_conn_id = wc_conn_resp.json()["connection"]["id"]

    sh_order_day1: dict[str, Any] = {
        "id": 41001,
        "financial_status": "paid",
        "currency": "NOK",
        "taxes_included": True,
        "processed_at": f"{day1.isoformat()}T10:00:00+02:00",
        "total_price": "1000.00",
        "payment_gateway_names": ["shopify_payments"],
        "shipping_address": {"country_code": "NO"},
        "line_items": [
            {
                "quantity": 1,
                "price": "1000.00",
                "total_discount": "0.00",
                "tax_lines": [{"rate": "0.25", "price": "200.00"}],
            }
        ],
        "shipping_lines": [],
        "refunds": [],
    }
    sh_refund_obj: dict[str, Any] = {
        "id": 91001,
        "order_id": 41001,
        "created_at": f"{day2.isoformat()}T11:00:00+02:00",
        "refund_line_items": [
            {
                "subtotal": "200.00",
                "total_tax": "50.00",
                "line_item": {"tax_lines": [{"rate": "0.25", "price": "200.00"}]},
            }
        ],
    }
    sh_order_refunded = {
        **sh_order_day1,
        "financial_status": "partially_refunded",
        "updated_at": f"{day2.isoformat()}T11:00:00+02:00",
        "refunds": [sh_refund_obj],
    }
    wc_order_day1: dict[str, Any] = {
        "id": 51001,
        "status": "completed",
        "currency": "NOK",
        "date_paid": f"{day1.isoformat()}T10:00:00+02:00",
        "date_modified": f"{day1.isoformat()}T10:00:00+02:00",
        "total": "1000.00",
        "payment_method": "vipps",
        "billing": {"country": "NO"},
        "line_items": [{"total": "800.00", "total_tax": "200.00"}],
        "shipping_lines": [],
        "refunds": [],
    }
    wc_order_refunded = {
        **wc_order_day1,
        "status": "refunded",
        "date_modified": f"{day2.isoformat()}T12:00:00+02:00",
        "refunds": [
            {"id": 81001, "total": "-250.00", "date_created": f"{day2.isoformat()}T12:00:00+02:00"}
        ],
    }

    async def _run_shopify_and_woo_polls() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            sh_conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == sh_conn_id)
            )
            wc_conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == wc_conn_id)
            )
            assert comp is not None and sh_conn is not None and wc_conn is not None

            async def _sync_with(
                conn: CommerceConnection,
                since: date,
                until: date,
                handler: Any,
            ) -> SyncResult:
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
                    return await koblinger_sync.sync_connection(
                        db, company=comp, connection=conn, since=since, until=until, http_client=hc
                    )

            # Shopify Poll 1 (Day 1 only, order paid) -> booked
            r1 = await _sync_with(
                sh_conn,
                day1,
                day1,
                lambda req: httpx.Response(
                    200,
                    json={"orders": [] if "updated_at_min" in req.url.params else [sh_order_day1]},
                ),
            )
            assert r1.created_count == 1
            day_row = await db.scalar(
                select(CommerceEvent).where(CommerceEvent.id == r1.event_ids[0])
            )
            assert day_row is not None
            day_row.status, day_row.booked_voucher_no = "booked", "BIL-1"
            await db.flush()

            # Shopify Poll 2 (Day 1..Day 2 overlap: refund happened soon after creation!)
            r2 = await _sync_with(
                sh_conn,
                day1,
                day2,
                lambda _req: httpx.Response(200, json={"orders": [sh_order_refunded]}),
            )
            assert r2.created_count == 1
            sh_events = list(
                await db.scalars(
                    select(CommerceEvent)
                    .where(CommerceEvent.connection_id == sh_conn.id)
                    .order_by(CommerceEvent.id.asc())
                )
            )
            assert [e.external_event_id for e in sh_events] == [
                f"shopify_day_dec23-shop.myshopify.com_{day1.isoformat()}",
                "shopify_refund_dec23-shop.myshopify.com_91001",
            ]
            assert (sh_events[0].gross_sales, sh_events[0].refunds) == (Decimal("1000.00"), ZERO)
            assert (sh_events[1].refunds, sh_events[1].net_amount) == (
                Decimal("250.00"),
                Decimal("-250.00"),
            )

            # Shopify Poll 3 (Day 2..Day 4: order_day < since) -> deduplicated cleanly
            r3 = await _sync_with(
                sh_conn,
                day2,
                day4,
                lambda req: httpx.Response(
                    200,
                    json={
                        "orders": [sh_order_refunded] if "updated_at_min" in req.url.params else []
                    },
                ),
            )
            assert (r3.created_count, r3.duplicate_count) == (0, 1)

            # WooCommerce Poll 1..3 (identical overlap scenario)
            wr1 = await _sync_with(
                wc_conn,
                day1,
                day1,
                lambda req: httpx.Response(
                    200, json=[] if "modified_after" in req.url.params else [wc_order_day1]
                ),
            )
            assert wr1.created_count == 1
            wc_day_row = await db.scalar(
                select(CommerceEvent).where(CommerceEvent.id == wr1.event_ids[0])
            )
            assert wc_day_row is not None
            wc_day_row.status, wc_day_row.booked_voucher_no = "booked", "BIL-2"
            await db.flush()

            wr2 = await _sync_with(
                wc_conn,
                day1,
                day2,
                lambda _req: httpx.Response(200, json=[wc_order_refunded]),
            )
            assert wr2.created_count == 1
            wc_events = list(
                await db.scalars(
                    select(CommerceEvent)
                    .where(CommerceEvent.connection_id == wc_conn.id)
                    .order_by(CommerceEvent.id.asc())
                )
            )
            assert [e.external_event_id for e in wc_events] == [
                f"woo_day_{day1.isoformat()}",
                "woo_refund_51001_81001",
            ]
            assert (wc_events[0].gross_sales, wc_events[0].refunds) == (Decimal("1000.00"), ZERO)
            assert (wc_events[1].refunds, wc_events[1].net_amount) == (
                Decimal("250.00"),
                Decimal("-250.00"),
            )

            wr3 = await _sync_with(
                wc_conn,
                day2,
                day4,
                lambda req: httpx.Response(
                    200, json=[wc_order_refunded] if "modified_after" in req.url.params else []
                ),
            )
            assert (wr3.created_count, wr3.duplicate_count) == (0, 1)
            await db.commit()

    asyncio.run(_run_shopify_and_woo_polls())

    # Inbound Shopify refunds/create webhook for the same refund_id deduplicates cleanly.
    raw_ref = json.dumps(sh_refund_obj).encode("utf-8")
    sig_ref = base64.b64encode(
        hmac.new(sh_secret.encode(), raw_ref, hashlib.sha256).digest()
    ).decode()
    wh_ref = client.post(
        f"/api/v1/webhooks/koblinger/{sh_public_id}",
        content=raw_ref,
        headers={
            "Content-Type": "application/json",
            "X-Shopify-Hmac-Sha256": sig_ref,
            "X-Shopify-Shop-Domain": "dec23-shop.myshopify.com",
            "X-Shopify-Topic": "refunds/create",
        },
    )
    assert wh_ref.status_code == 200, wh_ref.text
    assert wh_ref.json()["created_count"] == 0
    assert wh_ref.json()["duplicate_count"] == 1


# --- 2. Section 7 Shop: Refunds after ignored adjustment are never dropped -----


def test_koblinger_refund_after_ignored_adjustment_is_not_dropped(client: TestClient) -> None:
    company = _make_company(client, email="dec23-ignored-adj@example.no")
    cid = company["id"]

    conn_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Kasse Ignorer Test",
            "verify_connection": False,
        },
    )
    assert conn_res.status_code == 201, conn_res.text
    conn_id = conn_res.json()["connection"]["id"]

    async def _run() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None

            def _ev(
                gross: Decimal, refunds: Decimal, net: Decimal, ref_day: str | None = None
            ) -> CanonicalCommerceEvent:
                meta: dict[str, Any] = {}
                if ref_day:
                    meta["latest_refund_date"] = ref_day
                return CanonicalCommerceEvent(
                    external_event_id="pos_day_2026-04-10",
                    kind=EventKind.DAILY_SALES,
                    provider="generic_webhook",
                    event_date=date(YEAR, 4, 10),
                    reference="POS-20260410",
                    description="Kasse dagssalg",
                    currency="NOK",
                    gross_sales=gross,
                    refunds=refunds,
                    fees=ZERO,
                    net_amount=net,
                    transaction_count=1,
                    sales_lines=(
                        CanonicalSaleLine(
                            gross_amount=net,
                            vat_rate_pct=Decimal("25"),
                            description="Salg 25 %",
                        ),
                    ),
                    fee_lines=(),
                    payment_lines=(CanonicalPaymentLine(method="bankkort", amount=net),),
                    raw_metadata=meta,
                )

            # 1. Initial sale booked (1000 kr)
            r1 = await koblinger_sync.ingest_canonical_events(
                db,
                company=comp,
                connection=conn,
                events=[_ev(Decimal("1000.00"), ZERO, Decimal("1000.00"))],
            )
            base_row = await db.scalar(
                select(CommerceEvent).where(CommerceEvent.id == r1.event_ids[0])
            )
            assert base_row is not None
            base_row.status = "booked"
            base_row.booked_voucher_no = "BIL-10"
            await db.flush()

            # 2. Order-change adjustment (+200 kr) -> __adj_1 created -> user ignores it
            r2 = await koblinger_sync.ingest_canonical_events(
                db,
                company=comp,
                connection=conn,
                events=[_ev(Decimal("1200.00"), ZERO, Decimal("1200.00"))],
            )
            assert r2.created_count == 1
            adj1 = await db.scalar(select(CommerceEvent).where(CommerceEvent.id == r2.event_ids[0]))
            assert adj1 is not None
            assert adj1.external_event_id.endswith("__adj_1")
            adj1.status = "ignored"
            await db.flush()

            # 3. Re-ingesting the same 1200 kr snapshot must NOT respawn the ignored adjustment
            r3 = await koblinger_sync.ingest_canonical_events(
                db,
                company=comp,
                connection=conn,
                events=[_ev(Decimal("1200.00"), ZERO, Decimal("1200.00"))],
            )
            assert r3.created_count == 0
            assert r3.duplicate_count == 1

            # 4. Subsequent refund (-250 kr -> gross 1200, refunds 250, net 950)
            #    MUST surface cleanly as __adj_2 (never collide with ignored __adj_1).
            r4 = await koblinger_sync.ingest_canonical_events(
                db,
                company=comp,
                connection=conn,
                events=[
                    _ev(
                        Decimal("1200.00"),
                        Decimal("250.00"),
                        Decimal("950.00"),
                        ref_day=f"{YEAR}-04-12",
                    )
                ],
            )
            assert r4.created_count == 1
            adj2 = await db.scalar(select(CommerceEvent).where(CommerceEvent.id == r4.event_ids[0]))
            assert adj2 is not None
            assert adj2.external_event_id.endswith("__adj_2")
            assert adj2.refunds == Decimal("250.00")
            assert adj2.net_amount == Decimal("-250.00")
            assert adj2.event_date == date(YEAR, 4, 12)
            assert adj2.status in {"pending", "needs_review"}
            await db.commit()

    asyncio.run(_run())


# --- 3. Section 7 Shop: Shopify & Woo changed-orders error propagates ----------


def test_shopify_and_woocommerce_changed_orders_fetch_error_propagates(
    client: TestClient,
) -> None:
    company = _make_company(client, email="dec23-sh-err@example.no")
    cid = company["id"]
    sh_conn_resp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shopify Error Test",
            "auth_mode": "api_key",
            "credentials": {"access_token": "shpat_err"},
            "config": {"shop_domain": "err-shop.myshopify.com", "sync_mode": "daily_orders"},
            "verify_connection": False,
        },
    )
    assert sh_conn_resp.status_code == 201, sh_conn_resp.text
    sh_conn_id = sh_conn_resp.json()["connection"]["id"]

    async def _run() -> None:
        # 500 on updated_at query must raise ConnectorSyncError and NOT advance sync_cursor
        def _sh_upd_500(req: httpx.Request) -> httpx.Response:
            if "updated_at_min" in req.url.params:
                return httpx.Response(500, json={"errors": "internal error"})
            return httpx.Response(200, json={"orders": []})

        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == sh_conn_id)
            )
            assert comp is not None and conn is not None
            conn.sync_cursor = f"{YEAR}-04-01"
            await db.flush()
            async with httpx.AsyncClient(transport=httpx.MockTransport(_sh_upd_500)) as hc:
                with pytest.raises(ConnectorSyncError):
                    await koblinger_sync.sync_connection(
                        db,
                        company=comp,
                        connection=conn,
                        since=date(YEAR, 4, 2),
                        until=date(YEAR, 4, 5),
                        http_client=hc,
                    )
            assert conn.sync_cursor == f"{YEAR}-04-01"
            assert conn.last_sync_status == "error"

        # 403 on Shopify updated_at query raises ConnectorAuthError
        sh_adapter = get_adapter("shopify")

        def _sh_upd_403(req: httpx.Request) -> httpx.Response:
            if "updated_at_min" in req.url.params:
                return httpx.Response(403, json={"errors": "forbidden"})
            return httpx.Response(200, json={"orders": []})

        async with httpx.AsyncClient(transport=httpx.MockTransport(_sh_upd_403)) as hc:
            with pytest.raises(ConnectorAuthError):
                await sh_adapter.fetch_events(
                    credentials={"access_token": "shpat_err"},
                    config={"shop_domain": "err-shop.myshopify.com", "sync_mode": "daily_orders"},
                    since=date(YEAR, 4, 2),
                    until=date(YEAR, 4, 5),
                    http_client=hc,
                )

        # 503 on WooCommerce modified_after query raises ConnectorSyncError
        wc_adapter = get_adapter("woocommerce")

        def _wc_mod_503(req: httpx.Request) -> httpx.Response:
            if "modified_after" in req.url.params:
                return httpx.Response(503, json={"message": "unavailable"})
            return httpx.Response(200, json=[])

        async with httpx.AsyncClient(transport=httpx.MockTransport(_wc_mod_503)) as hc:
            with pytest.raises(ConnectorSyncError):
                await wc_adapter.fetch_events(
                    credentials={"consumer_key": "ck_1", "consumer_secret": "cs_1"},
                    config={"store_url": "https://err.example.no"},
                    since=date(YEAR, 4, 2),
                    until=date(YEAR, 4, 5),
                    http_client=hc,
                )

    asyncio.run(_run())


# --- 4. Section 7 Shop: Frequent webhooks never starve periodic polling --------


def test_frequent_webhooks_do_not_starve_periodic_polling(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    company = _make_company(client, email="dec23-stripe-poll@example.no")
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "stripe",
            "display_name": "Stripe Poll Test",
            "auth_mode": "api_key",
            "credentials": {"api_key": "sk_test_dec23_key"},
            "sync_interval_minutes": 60,
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]
    public_id = created.json()["connection"]["public_id"]
    wh_secret = created.json()["webhook_secret"]

    def _post_stripe_webhook(payout_id: str) -> None:
        raw = json.dumps(
            {
                "type": "payout.paid",
                "data": {
                    "object": {
                        "id": payout_id,
                        "amount": 50000,
                        "currency": "nok",
                        "arrival_date": int(datetime(YEAR, 4, 15, 10, 0, tzinfo=UTC).timestamp()),
                    }
                },
            }
        ).encode("utf-8")
        ts = str(int(time.time()))
        v1 = hmac.new(wh_secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
        res = client.post(
            f"/api/v1/webhooks/koblinger/{public_id}",
            content=raw,
            headers={
                "Content-Type": "application/json",
                "Stripe-Signature": f"t={ts},v1={v1}",
            },
        )
        assert res.status_code == 200, res.text

    # Send a webhook before any poll has happened.
    _post_stripe_webhook("po_wh_1")

    polled_calls: list[int] = []
    stripe_adapter = get_adapter("stripe")

    async def _fake_stripe_fetch(**kwargs: Any) -> list[CanonicalCommerceEvent]:
        del kwargs
        polled_calls.append(1)
        return []

    monkeypatch.setattr(stripe_adapter, "fetch_events", _fake_stripe_fetch)

    async def _verify_sweep() -> None:
        # 1. Webhook did NOT set last_synced_at, so sweep_due_connections polls immediately!
        async with _sessions(client)() as db:
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert conn is not None
            assert conn.last_synced_at is None

        synced = await koblinger_sync.sweep_due_connections(_sessions(client))
        assert synced == 1
        assert len(polled_calls) == 1

        # 2. Age last_synced_at past 60 min, receive another webhook right now,
        #    and verify sweep STILL polls on schedule!
        async with _sessions(client)() as db:
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert conn is not None
            conn.last_synced_at = utc_now() - timedelta(minutes=75)
            await db.commit()

    asyncio.run(_verify_sweep())
    _post_stripe_webhook("po_wh_2")
    synced2 = asyncio.run(koblinger_sync.sweep_due_connections(_sessions(client)))
    assert synced2 == 1
    assert len(polled_calls) == 2


# --- 5. Section 7 Shop: Changing base URL / host wipes or requires fresh keys --


def test_koblinger_endpoint_change_invalidates_saved_credentials(client: TestClient) -> None:
    company = _make_company(client, email="dec23-ssrf-keys@example.no")
    cid = company["id"]

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "woocommerce",
            "display_name": "Woo Secrets",
            "auth_mode": "api_key",
            "credentials": {"consumer_key": "ck_secret_old", "consumer_secret": "cs_secret_old"},
            "config": {"store_url": "https://legit.example.no"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    # 1. Changing store_url WITHOUT fresh credentials -> refused 400 invalid_connector_config
    bad_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}",
        json={"config": {"store_url": "https://attacker.example.com"}},
    )
    assert bad_patch.status_code == 400, bad_patch.text
    assert bad_patch.json()["code"] == "invalid_connector_config"

    # 2. Changing store_url with ONLY consumer_key (omitting consumer_secret) -> refused 400
    partial_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}",
        json={
            "config": {"store_url": "https://attacker.example.com"},
            "credentials": {"consumer_key": "ck_new_only"},
        },
    )
    assert partial_patch.status_code == 400, partial_patch.text

    # 3. Updating non-endpoint config (or trailing slash) keeps saved credentials cleanly
    ok_accounting = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}",
        json={"config": {"store_url": "https://legit.example.no/", "default_tax_code": "3"}},
    )
    assert ok_accounting.status_code == 200, ok_accounting.text

    # 4. Changing store_url WITH both fresh credentials succeeds and replaces old secrets
    ok_rotate = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/koblinger/{conn_id}",
        json={
            "config": {"store_url": "https://newstore.example.no"},
            "credentials": {"consumer_key": "ck_fresh", "consumer_secret": "cs_fresh"},
        },
    )
    assert ok_rotate.status_code == 200, ok_rotate.text

    # 5. OAuth2 connection changing shop_domain wipes saved OAuth token & sets pending_oauth
    async def _verify_creds_and_oauth() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            wc = await db.scalar(select(CommerceConnection).where(CommerceConnection.id == conn_id))
            assert comp is not None and wc is not None
            stored = koblinger_service.parse_stored_credentials(wc)
            assert stored == {"consumer_key": "ck_fresh", "consumer_secret": "cs_fresh"}

            oauth_conn = CommerceConnection(
                company_id=comp.id,
                public_id="pub_oauth_dec23_test",
                provider="shopify",
                display_name="Shopify OAuth",
                status="active",
                auth_mode="oauth2",
                credentials_encrypted=json.dumps({"access_token": "shpat_oauth_secret"}),
                config_json={"shop_domain": "legit.myshopify.com", "sync_mode": "daily_orders"},
                sync_cursor="2026-04-10",
            )
            db.add(oauth_conn)
            await db.flush()

            updated = await koblinger_service.update_connection(
                db,
                company=comp,
                connection_id=oauth_conn.id,
                config={"shop_domain": "other.myshopify.com"},
            )
            assert updated.credentials_encrypted is None
            assert updated.status == "pending_oauth"
            assert updated.sync_cursor is None
            await db.commit()

    asyncio.run(_verify_creds_and_oauth())


# --- 6. #23 Bill cannot be paid twice after voucher reversal & can re-book -----


def test_supplier_bill_cannot_be_paid_twice_after_voucher_reversal_and_can_rebook(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)
    comp, _ = _ztl_create_company(client, orgnr=ORGNR_A, name="Reversert Betaling AS")
    cid = comp["id"]
    _ztl_setup_ready_account(client, fake_ztl, company_id=cid)
    headers = {"User-Agent": BROWSER_UA}

    sup_id = _create_supplier(client, cid, name="Leverandør Revers AS")
    inv = _create_supplier_invoice(
        client,
        cid,
        party_id=sup_id,
        invoice_number="REV-BILL-1",
        gross_amount="2500.00",
        supplier_bank_account=CREDITOR_NO,
        payment_reference=VALID_KID,
        due_date="2026-05-20",
    )

    pay1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv["id"]]},
        headers=headers,
    )
    assert pay1.status_code == 201, pay1.text
    instr_id = pay1.json()["instructions"][0]["id"]

    async def _complete_book_reverse_and_rebook() -> None:
        async with _sessions(client)() as db:
            company_row = await db.scalar(select(Company).where(Company.id == cid))
            instr = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == instr_id)
            )
            assert company_row is not None and instr is not None
            instr.status = "Completed"
            await db.flush()

            booked1 = await ztl_service.book_completed_payment_instruction(
                db, company=company_row, instruction_id=instr_id, paid_on=date(2026, 5, 13)
            )
            tx1_id = booked1.voucher_id
            assert instr.settled_transaction_pk == tx1_id

            # Reverse the payment voucher -> bill shows open again in ledger!
            await ledger_service.reverse_cash_flow(
                db, company=company_row, voucher_pk=tx1_id, created_by_user_id=None
            )
            await db.commit()

    asyncio.run(_complete_book_reverse_and_rebook())

    # Attempting to pay the supplier bill a SECOND time via ZTL MUST be refused (409)!
    pay2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/leverandorfakturaer",
        json={"supplier_invoice_ids": [inv["id"]]},
        headers=headers,
    )
    assert pay2.status_code == 409, pay2.text
    assert pay2.json()["code"] == "open_banking_conflict"

    # Re-booking the existing Completed ZTL payment MUST succeed now that tx1 was reversed!
    async def _rebook_and_block_third() -> None:
        async with _sessions(client)() as db:
            company_row = await db.scalar(select(Company).where(Company.id == cid))
            assert company_row is not None
            booked2 = await ztl_service.book_completed_payment_instruction(
                db, company=company_row, instruction_id=instr_id, paid_on=date(2026, 5, 14)
            )
            assert booked2.booked_on == date(2026, 5, 14)

            # Booking a third time while booked2 is NOT reversed MUST fail with 409!
            with pytest.raises(Exception, match="allerede bokført"):
                await ztl_service.book_completed_payment_instruction(
                    db, company=company_row, instruction_id=instr_id, paid_on=date(2026, 5, 14)
                )
            await db.commit()

    asyncio.run(_rebook_and_block_third())


# --- 7. #24 Domestic payroll & MVA duplicate bank guards + retry after reject --


def test_domestic_payroll_and_mva_duplicate_guards_and_retry_after_reject(
    client: TestClient,
    fake_ztl: FakeZtlServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ztl_service, "utc_now", lambda: FIXED_UTC_NOW)
    comp, _ = _ztl_create_company(client, orgnr=ORGNR_A, name="Lønn MVA Vakt AS")
    cid = comp["id"]
    _ztl_setup_ready_account(client, fake_ztl, company_id=cid)
    headers = {"User-Agent": BROWSER_UA}

    # Pure domestic payroll run without forskuddstrekk -> goes through payroll.py directly
    run_id = _seed_payroll_run(
        client,
        company_id=cid,
        status=PayrollRunStatus.BOKFORT.value,
        year=2026,
        month=5,
        payday=date(2026, 5, 13),
        total_forskuddstrekk=Decimal("0.00"),
        employees=[
            {
                "name": "Ola Norsk",
                "bank_account": CREDITOR_NO,
                "country_code": "NO",
                "net_pay": Decimal("35000.00"),
                "fnr_hmac": "d" * 64,
            }
        ],
    )
    p1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"include_forskuddstrekk": False},
        headers=headers,
    )
    assert p1.status_code == 201, p1.text
    p1_id = p1.json()["payroll_instruction"]["id"]
    ztl_count_after_p1 = sum(
        1 for _, path, _ in fake_ztl.recorded_requests if path == "/api/v2/payroll"
    )

    # Second send MUST be blocked (409) with ZERO additional ZTL payroll calls
    p2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"include_forskuddstrekk": False},
        headers=headers,
    )
    assert p2.status_code == 409, p2.text
    assert sum(1 for _, path, _ in fake_ztl.recorded_requests if path == "/api/v2/payroll") == (
        ztl_count_after_p1
    )

    # After marking Rejected, retry succeeds
    async def _reject_instruction(instr_id: int, new_status: str) -> None:
        async with _sessions(client)() as db:
            row = await db.scalar(
                select(BankPaymentInstruction).where(BankPaymentInstruction.id == instr_id)
            )
            assert row is not None
            row.status = new_status
            await db.commit()

    asyncio.run(_reject_instruction(p1_id, "Rejected"))
    p3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/lonnskjoringer/{run_id}",
        json={"include_forskuddstrekk": False},
        headers=headers,
    )
    assert p3.status_code == 201, p3.text

    # MVA filing: blocked while active, allowed after Cancelled
    filing_id = _seed_mva_filing(
        client,
        company_id=cid,
        termin=1,
        payment_account=SKATTEETATEN_MVA_ACCOUNT,
        payment_kid=VALID_KID,
        payment_amount=Decimal("15000.00"),
        payment_due=date(2026, 6, 10),
    )
    m1 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_id}",
        json={},
        headers=headers,
    )
    assert m1.status_code == 201, m1.text
    m1_id = m1.json()["instructions"][0]["id"]

    m2 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_id}",
        json={},
        headers=headers,
    )
    assert m2.status_code == 409, m2.text

    asyncio.run(_reject_instruction(m1_id, "Cancelled"))
    m3 = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/betalinger/bankkobling/mva/{filing_id}",
        json={},
        headers=headers,
    )
    assert m3.status_code == 201, m3.text


# --- 8. #25 Firmakort settlement duplicate guard + clean reversal --------------


def test_firmakort_settlement_duplicate_guard_and_reversal(client: TestClient) -> None:
    company = _make_company(client, email="dec23-kort-settle@example.no")
    cid = company["id"]
    card_id = _create_card(client, cid, "Eurocard Oppgjør", "9988")
    csv_bytes = (
        f"Kjøpsdato;Brukersted;Spesifikasjon;Valuta;Beløp NOK\n"
        f"05.03.{YEAR};Elkjøp;Skjerm;NOK;2 000,00\n"
    ).encode()
    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("card.csv", csv_bytes, "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    tx_id = imp.json()["transactions"][0]["id"]
    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_id}/bokfor",
        json={"expense_account": "6800", "tax_code": "0"},
    )
    assert booked.status_code == 201, booked.text

    settle_url = f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/oppgjor"
    settle_body = {"amount": "2000.00", "settlement_date": f"{YEAR}-03-10"}
    s1 = write(client, "POST", settle_url, json=settle_body)
    assert s1.status_code == 201, s1.text
    s1_body = s1.json()
    assert s1_body["remaining_liability_balance"] == "0.00"

    # Posting the same settlement twice -> 409 card_transaction_state!
    s_dup = write(client, "POST", settle_url, json=settle_body)
    assert s_dup.status_code == 409, s_dup.text
    assert s_dup.json()["code"] == "card_transaction_state"

    # Reversing via the general voucher reversal endpoint works cleanly (no dead-end error)!
    rev_api = write(
        client, "POST", f"/api/v1/companies/{cid}/cashflow/{s1_body['voucher_id']}/reversal"
    )
    assert rev_api.status_code == 201, rev_api.text

    # After reversal, liability balance is back to 2000.00 and re-posting succeeds!
    s2 = write(client, "POST", settle_url, json=settle_body)
    assert s2.status_code == 201, s2.text
    s2_voucher_id = s2.json()["voucher_id"]

    # 5. Service-level reverse_settlement also reverses cleanly and blocks double-reversal!
    async def _reverse_via_service() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            rev_res = await firmakort_service.reverse_settlement(
                db,
                company=comp,
                voucher_id=s2_voucher_id,
                card_id=card_id,
                explanation="Feil oppgjørsdato på firmakortfaktura",
            )
            assert rev_res.remaining_liability_balance == Decimal("2000.00")
            with pytest.raises(Exception, match="allerede reversert"):
                await firmakort_service.reverse_settlement(
                    db,
                    company=comp,
                    voucher_id=s2_voucher_id,
                    card_id=card_id,
                    explanation="Forsøk på ny reversering av samme bilag",
                )
            await db.commit()

    asyncio.run(_reverse_via_service())


# --- 9. Section 7 Firmakort: NOK amount with USD/EUR label not multiplied ------


def test_firmakort_nok_amount_with_usd_label_not_multiplied_by_fx(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _fake_usd_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
        return norgesbank.Rate(
            currency_code=currency_code, quoted_on=on, kroner_per_unit=Decimal("10.00")
        )

    monkeypatch.setattr(norgesbank, "rate_for", _fake_usd_rate)

    # Pure parser checks across all 4 NOK-with-USD-label variants:
    csv_variants = [
        f"Dato;Brukersted;Beløp;Valuta\n{YEAR}-05-01;GitHub;429,00 kr;USD\n",
        f"Dato;Brukersted;Beløp;Valuta\n{YEAR}-05-02;GitHub;429,00 NOK;USD\n",
        (
            f"Date,Merchant,Billing Amount,Billing Currency,Currency\n"
            f"{YEAR}-05-03,GitHub,429.00,NOK,USD\n"
        ),
        (
            f"Transaction Date,Merchant Name,Original Currency,Billing Amount\n"
            f"{YEAR}-05-04,GitHub,USD,429.00\n"
        ),
        f"Dato;Brukersted;Beløp (NOK);Valuta\n{YEAR}-05-05;GitHub;429,00;USD\n",
    ]
    for csv_text in csv_variants:
        parsed = card_parsers.parse_card_csv(csv_text.encode("utf-8"))
        assert len(parsed.rows) == 1
        row = parsed.rows[0]
        assert row.amount == Decimal("429.00"), csv_text
        assert row.amount_is_nok is True, csv_text
        assert row.currency == "NOK", csv_text

    # Genuine foreign USD row (no NOK label) still converts 42.90 * 10 = 429.00 NOK
    genuine_usd = f"Dato;Brukersted;Beløp;Valuta\n{YEAR}-05-06;GitHub;42,90;USD\n".encode()
    parsed_fx = card_parsers.parse_card_csv(genuine_usd)
    assert parsed_fx.rows[0].amount_is_nok is False
    assert parsed_fx.rows[0].currency == "USD"

    # End-to-end import + 1-click booking of "429,00 kr" with USD label -> stays 429.00!
    company = _make_company(client, email="dec23-nok-usd@example.no")
    cid = company["id"]
    card_id = _create_card(client, cid, "Firmakort NOK/USD", "7744")

    imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("nok_usd.csv", csv_variants[0].encode("utf-8"), "text/csv")},
    )
    assert imp.status_code == 201, imp.text
    tx = imp.json()["transactions"][0]
    assert Decimal(str(tx["amount"])) == Decimal("429.00")
    assert tx["currency"] == "NOK"

    book = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx['id']}/bokfor",
        json={"expense_account": "6800", "tax_code": "0"},
    )
    assert book.status_code == 201, book.text


# --- 10. Section 7 Firmakort: Matching validates voucher amount & reversal -----


def test_firmakort_match_transaction_validates_amount_and_reversal(client: TestClient) -> None:
    company = _make_company(client, email="dec23-kort-match@example.no")
    cid = company["id"]
    card_id = _create_card(client, cid, "Match Kort", "3311")
    csv_bytes = (
        f"Kjøpsdato;Brukersted;Spesifikasjon;Valuta;Beløp NOK\n"
        f"10.03.{YEAR};Posten;Pakke;NOK;429,00\n"
    ).encode()
    tx_id = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("match.csv", csv_bytes, "text/csv")},
    ).json()["transactions"][0]["id"]
    match_url = f"/api/v1/companies/{cid}/firmakort/transaksjoner/{tx_id}/match"

    # Wrong-amount voucher (5000 kr vs 429 kr card line) -> 409 refusal
    big_v = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="5000.00",
        occurred_on=f"{YEAR}-03-10",
        description="Stort kjøp",
    )
    assert big_v.status_code == 201
    bad_match = write(client, "POST", match_url, json={"voucher_id": big_v.json()["id"]})
    assert bad_match.status_code == 409, bad_match.text
    assert bad_match.json()["code"] == "card_transaction_state"

    # Reversed voucher with matching amount (429 kr) -> 409 refusal
    rev_v = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="429.00",
        occurred_on=f"{YEAR}-03-10",
        description="Reversert kjøp",
    )
    assert rev_v.status_code == 201
    assert (
        write(
            client, "POST", f"/api/v1/companies/{cid}/cashflow/{rev_v.json()['id']}/reversal"
        ).status_code
        == 201
    )
    assert (
        write(client, "POST", match_url, json={"voucher_id": rev_v.json()["id"]}).status_code == 409
    )

    # Compatible active voucher (429 kr) -> 200 matchet
    good_v = record(
        client,
        cid,
        type_code="kontorrekvisita",
        gross_amount="429.00",
        occurred_on=f"{YEAR}-03-10",
        description="Riktig kjøp",
    )
    assert good_v.status_code == 201
    ok_match = write(client, "POST", match_url, json={"voucher_id": good_v.json()["id"]})
    assert ok_match.status_code == 200, ok_match.text
    assert ok_match.json()["status"] == "matchet"


# --- 11. Section 7 Bank/OCR: OCR payment can be re-booked after reversal -------


def test_ocr_payment_can_be_rebooked_after_voucher_reversal(client: TestClient) -> None:
    company = _make_company(client, email="dec23-ocr-rebook@example.no")
    cid = company["id"]
    ba_id = company["bank_accounts"][0]["id"]
    ocr_patch = write(
        client,
        "PATCH",
        f"/api/v1/companies/{cid}/bankkontoer/{ba_id}",
        json={"ocr_enabled": True},
    )
    assert ocr_patch.status_code == 200, ocr_patch.text

    # Create customer + issue invoice with auto-generated KID
    cust = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/parties",
        json={
            "party_type": "kunde",
            "party_id": "K-OCR-1",
            "name": "OCR Kunde AS",
            "orgnr": "910000012",
            "country": "NO",
        },
    )
    assert cust.status_code == 201, cust.text
    draft = create_draft(
        client,
        cid,
        party_id=cust.json()["id"],
        issue_date=f"{YEAR}-03-01",
        due_date=f"{YEAR}-03-15",
        lines=[
            {
                "description": "Konsulenttjenester",
                "quantity": "1",
                "unit_price": "1000.00",
                "tax_code": "3",
            }
        ],
    )
    issued = issue(client, cid, draft["id"])
    assert issued.status_code == 201, issued.text
    kid = issued.json()["payment_reference"]
    assert kid

    ocr_bytes = ocr_module.build_nets_ocr_file(
        account_number=ACCOUNT_1,
        payments=[(kid, Decimal("1250.00"), date(YEAR, 3, 10), "12000000011")],
    )

    async def _run_ocr_cycle() -> None:
        sessions, storage = _sync_sessions_and_storage(client)
        async with sessions() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None

            imp = await ocr_module.import_ocr_file(
                db,
                storage,
                company=comp,
                content=ocr_bytes,
                filename="ocr.txt",
                uploaded_by_user_id=None,
            )
            assert imp.items[0].match_status == "treff"

            settle1 = await ocr_module.settle_ocr_import(
                db, company=comp, ocr_file_id=imp.record.id, user_id=None
            )
            tx1_id = settle1.vouchers[0].voucher_id
            assert settle1.ocr_view.items[0].match_status == "bokfort"

            # Reverse the payment voucher -> OCR item must reopen as "treff"
            await ledger_service.reverse_cash_flow(
                db, company=comp, voucher_pk=tx1_id, created_by_user_id=None
            )
            listed = await ocr_module.list_ocr_imports(db, company=comp)
            assert listed[0].items[0].match_status == "treff"
            assert listed[0].items[0].settled_voucher_id is None

            # Re-settling the OCR payment MUST succeed with a fresh voucher!
            settle2 = await ocr_module.settle_ocr_import(
                db, company=comp, ocr_file_id=imp.record.id, user_id=None
            )
            assert settle2.vouchers[0].voucher_id != tx1_id
            assert settle2.ocr_view.items[0].match_status == "bokfort"
            assert settle2.ocr_view.items[0].settled_voucher_id == settle2.vouchers[0].voucher_id
            await db.commit()

    asyncio.run(_run_ocr_cycle())


# --- 12. Section 7 Bank: get_line(for_update=True) refreshes identity map ------


def test_bank_get_line_for_update_populates_existing_state(client: TestClient) -> None:
    company = _make_company(client, email="dec23-bank-lock@example.no")
    cid = company["id"]

    async def _run() -> None:
        ba_id = company["bank_accounts"][0]["id"]
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            sf = BankStatementFile(
                company_id=comp.id,
                filename="lock.xml",
                content_type="application/xml",
                byte_size=10,
                sha256="a" * 64,
                storage_key="test/lock.xml",
                camt_version="053.001.02",
            )
            db.add(sf)
            await db.flush()
            stmt = BankStatement(
                company_id=comp.id,
                file_id=sf.id,
                bank_account_id=ba_id,
                statement_ref="STMT-LOCK-1",
                from_date=date(YEAR, 3, 1),
                to_date=date(YEAR, 3, 31),
                opening_balance=ZERO,
                closing_balance=Decimal("-500.00"),
                has_verified_balance=True,
            )
            db.add(stmt)
            await db.flush()
            line = BankStatementLine(
                company_id=comp.id,
                statement_id=stmt.id,
                bank_account_id=ba_id,
                booking_date=date(YEAR, 3, 12),
                amount=Decimal("500.00"),
                direction=CashFlowDirection.UT,
                currency="NOK",
                dedup_key="lock-test-key-1",
            )
            db.add(line)
            await db.commit()
            line_id = line.id

        # Load into session identity map, simulate external DB update, then lock for update.
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            assert comp is not None
            cached = await bank_service.get_line(
                db, company=comp, line_pk=line_id, for_update=False
            )
            assert cached.match_kind is None

            async with _sessions(client)() as other_db:
                await other_db.execute(
                    update(BankStatementLine)
                    .where(BankStatementLine.id == line_id)
                    .values(match_kind=bank_service.MATCH_CONFIRMED)
                )
                await other_db.commit()

            locked = await bank_service.get_line(db, company=comp, line_pk=line_id, for_update=True)
            assert locked.match_kind == bank_service.MATCH_CONFIRMED

    asyncio.run(_run())


# --- 13. Section 7 ZTL Sync: Persistently failing bank account backs off -------


def test_ztl_sync_backs_off_persistently_failing_bank_account(
    client: TestClient, ext_ztl: ExtendedFakeZtlServer
) -> None:
    ztl_sync.reset_ais_failure_backoff()
    company, _ = _ztl_create_company(client)
    cid = company["id"]
    _, acct_id = _ztl_setup_ready_account(client, ext_ztl, company_id=cid)
    sessions, storage = _sync_sessions_and_storage(client)

    # 13. Persistently failing account backs off exponentially instead of hammering every hour
    async def _get_ext_account_id() -> str:
        async with sessions() as db:
            acct = await db.scalar(
                select(BankConnectedAccount).where(BankConnectedAccount.id == acct_id)
            )
            assert acct is not None
            return acct.external_account_id

    ext_acct_id = asyncio.run(_get_ext_account_id())
    ext_ztl.fail_entries_for_account_ids.add(ext_acct_id)
    ext_ztl.ais_entry_calls.clear()

    t0 = datetime(2026, 12, 14, 0, 15, tzinfo=OSLO).astimezone(UTC)
    s1 = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0))
    assert s1.errors == 1
    assert s1.accounts_synced == 0
    calls_after_s1 = len(ext_ztl.ais_entry_calls)
    assert calls_after_s1 >= 1

    # 1 hour later (hourly sweep): backed off -> ZERO additional ZTL calls!
    s2 = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0 + timedelta(hours=1)))
    assert s2.errors == 0
    assert s2.accounts_rate_limited == 1
    assert len(ext_ztl.ais_entry_calls) == calls_after_s1

    # Next Oslo slot (12:15 = +12h, past 2h first backoff): retries once and fails -> 4h backoff
    s3 = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0 + timedelta(hours=12)))
    assert s3.errors == 1
    calls_after_s3 = len(ext_ztl.ais_entry_calls)
    assert calls_after_s3 > calls_after_s1

    # 3 hours after 2nd failure (inside 4h exponential backoff): ZERO additional ZTL calls
    s4 = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0 + timedelta(hours=15)))
    assert s4.errors == 0
    assert s4.accounts_rate_limited == 1
    assert len(ext_ztl.ais_entry_calls) == calls_after_s3

    # Bank recovers next day at 00:15 -> sync succeeds and clears failure backoff
    ext_ztl.fail_entries_for_account_ids.discard(ext_acct_id)
    s5 = asyncio.run(ztl_sync.sync_once(sessions, storage, now=t0 + timedelta(hours=24)))
    assert s5.accounts_synced == 1
    assert s5.errors == 0
    assert (
        ztl_sync.is_ais_in_failure_backoff(acct_id, t0 + timedelta(hours=24), sessions=sessions)
        is False
    )


# --- 14. Section 8 Open Banking: Accurate Aritma/Neonomics placeholder errors --


def test_open_banking_aritma_and_neonomics_unintegrated_messages(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Even if someone sets legacy/fake env vars, Aritma and Neonomics remain unintegrated.
    monkeypatch.setenv("ARITMA_CLIENT_ID", "fake-id")
    monkeypatch.setenv("ARITMA_CLIENT_SECRET", "fake-secret")
    monkeypatch.setenv("NEONOMICS_CLIENT_ID", "fake-id")
    monkeypatch.setenv("NEONOMICS_CLIENT_SECRET", "fake-secret")

    statuses = {s.code: s for s in open_banking.list_provider_statuses()}
    for code in ("aritma", "neonomics"):
        st = statuses[code]
        assert st.configured is False
        assert st.required_env_vars == ()
        assert "ikke integrert i Myntos ennå" in st.status_message
        assert ".env" not in st.status_message
        assert "CLIENT_ID" not in st.status_message

    company = _make_company(client, email="dec23-openbank@example.no")
    cid = company["id"]
    for code in ("aritma", "neonomics"):
        resp = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/betalinger/bankkobling/samtykke",
            json={
                "provider": code,
                "redirect_uri": "https://myntos.no/betalinger/",
                "valid_days": 180,
            },
        )
        assert resp.status_code == 503, resp.text
        assert resp.json()["code"] == "open_banking_not_configured"
        assert "ikke integrert i Myntos ennå" in resp.json()["detail"]
        assert ".env" not in resp.json()["detail"]
