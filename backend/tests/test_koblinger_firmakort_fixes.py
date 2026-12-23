"""Regression tests for ecommerce sync (#21) and EUR corporate card statements (#45)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.firmakort.models import CardTransaction, CardTxStatus
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import get_adapter
from myntos.domain.koblinger.canonical import (
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
)
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent
from myntos.domain.ledger.models import Company
from myntos.integrations import norgesbank
from tests.conftest import register, write

ACCOUNT_1 = "15062033158"


def _sessions(client: TestClient) -> async_sessionmaker[AsyncSession]:
    app = client.app
    assert isinstance(app, FastAPI)
    factory: async_sessionmaker[AsyncSession] = app.dependency_overrides[get_import_sessions]()
    return factory


def _today() -> date:
    return date.today()


def _recent_weekday(days_back: int = 5) -> date:
    d = _today() - timedelta(days=days_back)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _make_company(
    client: TestClient,
    *,
    email: str,
    name: str = "SyncFix AS",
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
            "first_financial_year": _today().year - 1,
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


def _trial_balance_map(client: TestClient, company_id: int, year: int) -> dict[str, Decimal]:
    res = client.get(
        f"/api/v1/companies/{company_id}/regnskap/saldobalanse",
        params={"fra": f"{year}-01-01", "til": f"{year}-12-31"},
    )
    assert res.status_code == 200, res.text
    return {
        row["account_number"]: Decimal(str(row["closing_balance"])) for row in res.json()["rows"]
    }


# --- Bug #21(a): SumUp & Vipps late same-day sales not dropped -----------------


def test_sumup_and_vipps_late_same_day_sales_not_dropped(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="sumup-vipps@example.no")
    cid = company["id"]
    today = _today()
    yesterday = today - timedelta(days=1)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "sumup",
            "display_name": "SumUp Kasse",
            "auth_mode": "api_key",
            "credentials": {"api_key": "test-sumup-token-01"},
            "config": {"merchant_code": "M123456"},
            "auto_post": True,
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    # 1. Default automatic sync for SumUp stops at yesterday (never freezes today).
    seen_ranges: list[tuple[date, date]] = []

    async def _run_sync_window_check() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None
            adapter = get_adapter("sumup")

            async def _fake_fetch(
                *,
                credentials: dict[str, Any],
                config: dict[str, Any],
                since: date,
                until: date,
                http_client: httpx.AsyncClient,
            ) -> list[CanonicalCommerceEvent]:
                del credentials, config, http_client
                seen_ranges.append((since, until))
                return []

            monkeypatch.setattr(adapter, "fetch_events", _fake_fetch)
            await koblinger_sync.sync_connection(db, company=comp, connection=conn)
            await db.commit()

    asyncio.run(_run_sync_window_check())
    assert seen_ranges and seen_ranges[0][1] == yesterday

    # 2. Mid-day SumUp settlement for TODAY is never auto-posted, and when late sales
    #    arrive later the same day, the unbooked row refreshes cleanly in place.
    async def _run_late_sales() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None
            conn.config_json = {**(conn.config_json or {}), "default_tax_code": "3"}
            await db.flush()

            morning_ev = CanonicalCommerceEvent(
                external_event_id=f"sumup_day_M123456_{today.isoformat()}",
                kind=EventKind.SETTLEMENT,
                provider="sumup",
                event_date=today,
                reference=f"SU-{today:%Y%m%d}",
                description="SumUp dagssalg (morgen)",
                currency="NOK",
                gross_sales=Decimal("500.00"),
                refunds=Decimal("0.00"),
                fees=Decimal("10.00"),
                net_amount=Decimal("490.00"),
                transaction_count=1,
                sales_lines=(
                    CanonicalSaleLine(
                        gross_amount=Decimal("500.00"),
                        vat_rate_pct=Decimal("25"),
                        description="SumUp salg",
                    ),
                ),
                fee_lines=(),
                payment_lines=(CanonicalPaymentLine(method="bankkort", amount=Decimal("500.00")),),
            )
            res1 = await koblinger_sync.ingest_canonical_events(
                db, company=comp, connection=conn, events=[morning_ev], update_unbooked_daily=True
            )
            assert res1.auto_booked_count == 0
            assert res1.created_count == 1

            evening_ev = CanonicalCommerceEvent(
                external_event_id=f"sumup_day_M123456_{today.isoformat()}",
                kind=EventKind.SETTLEMENT,
                provider="sumup",
                event_date=today,
                reference=f"SU-{today:%Y%m%d}",
                description="SumUp dagssalg (kveld)",
                currency="NOK",
                gross_sales=Decimal("1250.00"),
                refunds=Decimal("0.00"),
                fees=Decimal("25.00"),
                net_amount=Decimal("1225.00"),
                transaction_count=3,
                sales_lines=(
                    CanonicalSaleLine(
                        gross_amount=Decimal("1250.00"),
                        vat_rate_pct=Decimal("25"),
                        description="SumUp salg",
                    ),
                ),
                fee_lines=(),
                payment_lines=(CanonicalPaymentLine(method="bankkort", amount=Decimal("1250.00")),),
            )
            res2 = await koblinger_sync.ingest_canonical_events(
                db, company=comp, connection=conn, events=[evening_ev], update_unbooked_daily=True
            )
            assert res2.duplicate_count == 0
            row = await db.scalar(
                select(CommerceEvent).where(
                    CommerceEvent.connection_id == conn.id,
                    CommerceEvent.external_event_id == evening_ev.external_event_id,
                )
            )
            assert row is not None
            assert row.gross_sales == Decimal("1250.00")
            assert row.transaction_count == 3
            await db.commit()

    asyncio.run(_run_late_sales())


# --- Bug #21(b): Refunds on already-booked Shopify & WooCommerce orders --------


def test_shopify_and_woocommerce_refunds_on_booked_orders_captured(
    client: TestClient,
) -> None:
    company = _make_company(client, email="refunds-sync@example.no")
    cid = company["id"]
    sale_day = _recent_weekday(5)
    refund_day = _recent_weekday(2)

    sh_conn = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "shopify",
            "display_name": "Shopify Butikk",
            "auth_mode": "api_key",
            "credentials": {"access_token": "test-shopify-token-01"},
            "config": {"shop_domain": "testbutikk.myshopify.com", "sync_mode": "daily_orders"},
            "verify_connection": False,
        },
    )
    assert sh_conn.status_code == 201, sh_conn.text
    sh_data = sh_conn.json()
    public_id = sh_data["connection"]["public_id"]
    secret = sh_data["webhook_secret"]

    order_payload: dict[str, Any] = {
        "id": 9001,
        "financial_status": "paid",
        "currency": "NOK",
        "taxes_included": True,
        "processed_at": f"{sale_day.isoformat()}T10:00:00+01:00",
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
    raw_1 = json.dumps(order_payload).encode("utf-8")
    sig_1 = base64.b64encode(hmac.new(secret.encode(), raw_1, hashlib.sha256).digest()).decode()
    wh1 = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=raw_1,
        headers={
            "Content-Type": "application/json",
            "X-Shopify-Hmac-Sha256": sig_1,
            "X-Shopify-Shop-Domain": "testbutikk.myshopify.com",
            "X-Shopify-Topic": "orders/paid",
        },
    )
    assert wh1.status_code == 200, wh1.text
    assert wh1.json()["created_count"] == 1
    orig_event_id = wh1.json()["event_ids"][0]

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{orig_event_id}/bokfor",
        json={},
    )
    assert booked.status_code == 201, booked.text

    refunded_payload = {
        **order_payload,
        "financial_status": "partially_refunded",
        "updated_at": f"{refund_day.isoformat()}T14:00:00+01:00",
        "refunds": [
            {
                "id": 7701,
                "created_at": f"{refund_day.isoformat()}T14:00:00+01:00",
                "refund_line_items": [
                    {
                        "subtotal": "200.00",
                        "total_tax": "50.00",
                        "line_item": {"tax_lines": [{"rate": "0.25", "price": "200.00"}]},
                    }
                ],
            }
        ],
    }
    raw_2 = json.dumps(refunded_payload).encode("utf-8")
    sig_2 = base64.b64encode(hmac.new(secret.encode(), raw_2, hashlib.sha256).digest()).decode()
    wh2 = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=raw_2,
        headers={
            "Content-Type": "application/json",
            "X-Shopify-Hmac-Sha256": sig_2,
            "X-Shopify-Shop-Domain": "testbutikk.myshopify.com",
            "X-Shopify-Topic": "orders/updated",
        },
    )
    assert wh2.status_code == 200, wh2.text
    assert wh2.json()["created_count"] == 1
    adj_event_id = wh2.json()["event_ids"][0]
    assert adj_event_id != orig_event_id

    wh2_dup = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=raw_2,
        headers={
            "Content-Type": "application/json",
            "X-Shopify-Hmac-Sha256": sig_2,
            "X-Shopify-Shop-Domain": "testbutikk.myshopify.com",
            "X-Shopify-Topic": "orders/updated",
        },
    )
    assert wh2_dup.status_code == 200
    assert wh2_dup.json()["created_count"] == 0
    # Both the unchanged gross order event and the standalone refund event deduplicate cleanly.
    assert wh2_dup.json()["duplicate_count"] == 2

    booked_adj = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger/hendelser/{adj_event_id}/bokfor",
        json={},
    )
    assert booked_adj.status_code == 201, booked_adj.text
    assert booked_adj.json()["settlement_date"] == refund_day.isoformat()

    # Polling refunds on OLDER orders (created < since, refunded inside [since, until]).
    old_order_day = sale_day - timedelta(days=10)
    shopify_adapter = get_adapter("shopify")
    woo_adapter = get_adapter("woocommerce")

    async def _poll_old_refunds() -> tuple[
        list[CanonicalCommerceEvent], list[CanonicalCommerceEvent]
    ]:
        def _sh_handler(req: httpx.Request) -> httpx.Response:
            if "updated_at_min" in req.url.params:
                return httpx.Response(
                    200,
                    json={
                        "orders": [
                            {
                                **refunded_payload,
                                "id": 9002,
                                "processed_at": f"{old_order_day.isoformat()}T09:00:00+01:00",
                                "refunds": [
                                    {
                                        "id": 8801,
                                        "created_at": f"{refund_day.isoformat()}T12:00:00+01:00",
                                        "refund_line_items": [
                                            {
                                                "subtotal": "200.00",
                                                "total_tax": "50.00",
                                                "line_item": {
                                                    "tax_lines": [
                                                        {"rate": "0.25", "price": "200.00"}
                                                    ]
                                                },
                                            }
                                        ],
                                    }
                                ],
                            }
                        ]
                    },
                )
            return httpx.Response(200, json={"orders": []})

        def _wc_handler(req: httpx.Request) -> httpx.Response:
            if "modified_after" in req.url.params:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 5002,
                            "status": "refunded",
                            "currency": "NOK",
                            "date_created": f"{old_order_day.isoformat()}T09:00:00+01:00",
                            "date_modified": f"{refund_day.isoformat()}T15:00:00+01:00",
                            "total": "1000.00",
                            "payment_method": "vipps",
                            "billing": {"country": "NO"},
                            "line_items": [{"total": "800.00", "total_tax": "200.00"}],
                            "shipping_lines": [],
                            "refunds": [
                                {
                                    "id": 6601,
                                    "total": "-250.00",
                                    "date_created": f"{refund_day.isoformat()}T15:00:00+01:00",
                                }
                            ],
                        }
                    ],
                )
            return httpx.Response(200, json=[])

        async with httpx.AsyncClient(transport=httpx.MockTransport(_sh_handler)) as sh_client:
            sh_evs = await shopify_adapter.fetch_events(
                credentials={"access_token": "shpat_test"},
                config={"shop_domain": "testbutikk.myshopify.com", "sync_mode": "daily_orders"},
                since=refund_day - timedelta(days=1),
                until=refund_day,
                http_client=sh_client,
            )
        async with httpx.AsyncClient(transport=httpx.MockTransport(_wc_handler)) as wc_client:
            wc_evs = await woo_adapter.fetch_events(
                credentials={"consumer_key": "ck_test", "consumer_secret": "cs_test"},
                config={"store_url": "https://minbutikk.no"},
                since=refund_day - timedelta(days=1),
                until=refund_day,
                http_client=wc_client,
            )
        return sh_evs, wc_evs

    sh_evs, wc_evs = asyncio.run(_poll_old_refunds())
    assert any(
        ev.external_event_id.endswith("_8801") and ev.refunds == Decimal("250.00") for ev in sh_evs
    )
    assert any(
        ev.external_event_id == "woo_refund_5002_6601" and ev.refunds == Decimal("250.00")
        for ev in wc_evs
    )


# --- Bug #21(c): Outages > 2 days resume from sync_cursor without dropping days


def test_koblinger_multi_day_outage_resumes_from_sync_cursor(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="outage-resume@example.no")
    cid = company["id"]
    today = _today()
    yesterday = today - timedelta(days=1)

    created = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/koblinger",
        json={
            "provider": "vipps",
            "display_name": "Vipps Butikk",
            "auth_mode": "api_key",
            "credentials": {
                "client_id": "cid",
                "client_secret": "csec",
                "subscription_key": "sub",
            },
            "config": {"msn": "123456"},
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = created.json()["connection"]["id"]

    cursor_before_outage = today - timedelta(days=10)
    pulled_windows: list[tuple[date, date]] = []

    async def _run_outage_recovery() -> None:
        async with _sessions(client)() as db:
            comp = await db.scalar(select(Company).where(Company.id == cid))
            conn = await db.scalar(
                select(CommerceConnection).where(CommerceConnection.id == conn_id)
            )
            assert comp is not None and conn is not None
            conn.sync_cursor = cursor_before_outage.isoformat()
            conn.last_synced_at = utc_now() - timedelta(hours=2)
            conn.last_sync_status = "error"
            await db.flush()

            adapter = get_adapter("vipps")

            async def _fake_vipps_fetch(
                *,
                credentials: dict[str, Any],
                config: dict[str, Any],
                since: date,
                until: date,
                http_client: httpx.AsyncClient,
            ) -> list[CanonicalCommerceEvent]:
                del credentials, config, http_client
                pulled_windows.append((since, until))
                return []

            monkeypatch.setattr(adapter, "fetch_events", _fake_vipps_fetch)
            await koblinger_sync.sync_connection(db, company=comp, connection=conn)
            assert conn.sync_cursor == yesterday.isoformat()

            conn.sync_cursor = (today - timedelta(days=45)).isoformat()
            await db.flush()
            await koblinger_sync.sync_connection(db, company=comp, connection=conn)
            await db.commit()

    asyncio.run(_run_outage_recovery())
    assert pulled_windows[0] == (cursor_before_outage - timedelta(days=2), yesterday)
    assert pulled_windows[1][0] == today - timedelta(days=47)
    assert (pulled_windows[1][1] - pulled_windows[1][0]).days == 31


# --- Bug #45: EUR corporate card statements are not booked 1:1 as NOK ----------


def test_eur_card_statement_not_booked_as_nok(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    company = _make_company(client, email="eur-card@example.no")
    cid = company["id"]
    tx_day = _recent_weekday(4)

    card_res = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort",
        json={
            "card_name": "Eurocard EUR",
            "last_four": "4242",
            "issuer": "eurocard",
            "holder_name": "Ola Nordmann",
        },
    )
    assert card_res.status_code == 201, card_res.text
    card_id = card_res.json()["id"]

    eur_csv = (
        "Dato;Brukersted;Beskrivelse;Beløp;Valuta\n"
        f"{tx_day.isoformat()};Figma;Figma Pro;100,00;EUR\n"
    ).encode()

    # 1. With Norges Bank unreachable (offline test default) and no valutakurs -> 422 refusal!
    refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("eur.csv", eur_csv, "text/csv")},
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "invalid_card_statement"
    assert "EUR" in refused.json()["detail"]

    # 2. Providing explicit valutakurs converts EUR -> NOK and preserves foreign_amount!
    imported = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        data={"valutakurs": "11.50"},
        files={"file": ("eur.csv", eur_csv, "text/csv")},
    )
    assert imported.status_code == 201, imported.text
    tx = imported.json()["transactions"][0]
    assert Decimal(str(tx["amount"])) == Decimal("1150.00")
    assert tx["currency"] == "EUR"
    assert Decimal(str(tx["foreign_amount"])) == Decimal("100.00")
    assert any("1150.00 NOK" in w for w in imported.json()["warnings"])

    # 3. Inline € symbol converts via Norges Bank midkurs when available and books NOK.
    async def _fake_rate(currency_code: str, *, on: date) -> norgesbank.Rate:
        assert currency_code == "EUR"
        return norgesbank.Rate(currency_code="EUR", quoted_on=on, kroner_per_unit=Decimal("11.80"))

    monkeypatch.setattr(norgesbank, "rate_for", _fake_rate)
    inline_csv = (f"Date,Merchant,Amount\n{tx_day.isoformat()},Linear,€ 50.00\n").encode()
    nb_imp = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/kort/{card_id}/importer",
        files={"file": ("inline_eur.csv", inline_csv, "text/csv")},
    )
    assert nb_imp.status_code == 201, nb_imp.text
    nb_tx = nb_imp.json()["transactions"][0]
    assert Decimal(str(nb_tx["amount"])) == Decimal("590.00")
    assert Decimal(str(nb_tx["foreign_amount"])) == Decimal("50.00")
    assert nb_tx["currency"] == "EUR"

    booked = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{nb_tx['id']}/bokfor",
        json={"expense_account": "6800", "tax_code": "0"},
    )
    assert booked.status_code == 201, booked.text
    tb = _trial_balance_map(client, cid, tx_day.year)
    assert tb["2385"] == Decimal("-590.00")

    # 4. Defense-in-depth: unconverted legacy EUR row refuses 1:1 NOK booking.
    async def _insert_legacy_eur_row() -> int:
        async with _sessions(client)() as db:
            row = CardTransaction(
                company_id=cid,
                card_id=card_id,
                tx_date=tx_day,
                merchant="Legacy EUR",
                description="Legacy EUR row",
                amount=Decimal("80.00"),
                currency="EUR",
                foreign_amount=None,
                dedup_hash="f" * 64,
                status=CardTxStatus.UAVSTEMT.value,
                receipt_missing=True,
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return int(row.id)

    legacy_id = asyncio.run(_insert_legacy_eur_row())
    legacy_refused = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{legacy_id}/bokfor",
        json={"expense_account": "6800", "tax_code": "0"},
    )
    assert legacy_refused.status_code == 422, legacy_refused.text
    assert "EUR" in legacy_refused.json()["detail"]

    legacy_ok = write(
        client,
        "POST",
        f"/api/v1/companies/{cid}/firmakort/transaksjoner/{legacy_id}/bokfor",
        json={"expense_account": "6800", "tax_code": "0", "nok_amount": "920.00"},
    )
    assert legacy_ok.status_code == 201, legacy_ok.text
    assert Decimal(str(legacy_ok.json()["transaction"]["amount"])) == Decimal("920.00")
    assert Decimal(str(legacy_ok.json()["transaction"]["foreign_amount"])) == Decimal("80.00")
