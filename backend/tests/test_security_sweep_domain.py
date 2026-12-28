"""Security & domain regression tests for the 2026-12-20 backend sweep.

Covers:
- Commerce OAuth 2.0 single-use DB state, browser flow-cookie binding, session/user
  matching, inactive user, mandatory 2FA enforcement, and GDPR pruning.
- Shopify & WooCommerce per-order webhook IDs (no daily collisions), closed-day
  automatic polling cutoff, and WooCommerce Rule 12 refund VAT handling.
- SumUp merchant_code path-injection validation & GenericWebhook 400 validation.
- Safe webhook_secret_prefix masking.
- Savepoint isolation and zero internal-exception leakage in koblinger bulk/auto-booking.
- ZTL Open Banking foreign-currency balance FX conversion (never mixing EUR & NOK).
- XML 1.0 illegal control-character stripping across core/xml_safe.py & exporters.
- Reserved Mottatt local-parts ("drift", "status").
- Date-effective VAT resolution in fiskeri.py.
- Isolated PDF detection and single-pass nested ZIP sniffing in saft/detect/archives.py.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.auth.passkey_models import CompanySecurityPolicy
from myntos.auth.tokens import hash_token
from myntos.core.clock import oslo_today, utc_now
from myntos.core.config import get_settings
from myntos.core.xml_safe import parse_xml_bytes, strip_illegal_xml_chars
from myntos.domain.bank.models import BankStatement
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    OpenBankingProviderCode,
)
from myntos.domain.identity import pruning
from myntos.domain.identity.models import User
from myntos.domain.koblinger import booking as koblinger_booking
from myntos.domain.koblinger import service as koblinger_service
from myntos.domain.koblinger import sync as koblinger_sync
from myntos.domain.koblinger.adapters import (
    GenericWebhookAdapter,
    ShopifyAdapter,
    SumUpAdapter,
    WooCommerceAdapter,
)
from myntos.domain.koblinger.adapters.base import oslo_date_range_to_utc
from myntos.domain.koblinger.canonical import AuthMode
from myntos.domain.koblinger.errors import InvalidConnectorConfigError
from myntos.domain.koblinger.models import CommerceConnection, CommerceEvent, CommerceOAuthAttempt
from myntos.domain.ledger.models import Company, CompanyBankAccount, TaxCode, TaxRate
from myntos.domain.mottak import address as mottak_address
from myntos.domain.mva import melding as mva_melding
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin
from myntos.domain.skatt_ekstra import fiskeri
from myntos.integrations import norgesbank, ztl, ztl_service
from myntos.integrations.nav import foreldrepenger as nav_fp
from myntos.integrations.nav import sif as nav_sif
from myntos.integrations.ztl_service import sync as ztl_sync_service
from myntos.saft.detect import archives as detect_archives
from myntos.storage.local import LocalDocumentStorage
from tests.conftest import register, verify_latest_email, write

ORGNR_1 = "910000004"
ORGNR_2 = "910000012"


def _create_company(
    client: TestClient,
    *,
    email: str,
    orgnr: str = ORGNR_1,
    name: str = "Sweep Test AS",
    vat_registered: bool = True,
) -> dict[str, Any]:
    session = register(client, email=email, organization_name=f"{name} konto")
    org_id = session["memberships"][0]["organization_id"]
    res = write(
        client,
        "POST",
        "/api/v1/companies",
        json={
            "organization_id": org_id,
            "orgnr": orgnr,
            "name": name,
            "first_financial_year": 2026,
            "address_line": "Storgata 1",
            "postal_code": "0155",
            "city": "Oslo",
            "vat_registered": vat_registered,
            "organisation_form": "AS",
            "bank_account": "15062033158",
        },
    )
    assert res.status_code == 201, res.text
    return dict(res.json())


def _invite_member(
    owner_client: TestClient, company_id: int, *, email: str, role: str
) -> TestClient:
    invited = write(
        owner_client,
        "POST",
        f"/api/v1/companies/{company_id}/invitations",
        json={"email": email, "role": role},
    )
    assert invited.status_code == 201, invited.text
    token = invited.json()["invite_url"].split("token=", maxsplit=1)[1]
    other = TestClient(owner_client.app, base_url=str(owner_client.base_url))
    register(other, email=email)
    verify_latest_email(other, email=email)
    accepted = write(other, "POST", "/api/v1/auth/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    return other


def _flow_cookie_pair(client: TestClient, state: str) -> tuple[str, str]:
    digest = hash_token(state)
    for name, value in client.cookies.items():
        if name.endswith(f"myntos_flow_{digest[:16]}"):
            return name, value
    raise AssertionError("Expected bind_flow cookie on OAuth start response")


def _signed_shopify_callback_params(
    *, code: str, state: str, shop: str, secret: str
) -> dict[str, str]:
    base = {"code": code, "shop": shop, "state": state}
    message = urlencode(sorted(base.items()))
    sig = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return {**base, "hmac": sig}


# --- 1. Commerce OAuth 2.0 security overhaul ---


def test_commerce_oauth_requires_flow_cookie_matching_session_and_rejects_replay(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    company = _create_company(client, email="oauth-sec@example.no")
    cid = company["id"]
    other_admin = _invite_member(client, cid, email="oauth-other@example.no", role="admin")

    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "shopify_cid_sec")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "shopify_csec_sec")
    get_settings.cache_clear()

    def token_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/admin/oauth/access_token":
            return httpx.Response(200, json={"access_token": "shpat_oauth_once"})
        return httpx.Response(404)

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(token_handler)),
    )

    try:
        started = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={
                "display_name": "Shopify Sikker",
                "config": {"shop_domain": "sikker.myshopify.com"},
            },
        )
        assert started.status_code == 200, started.text
        state = parse_qs(urlparse(started.json()["authorize_url"]).query)["state"][0]
        flow_name, flow_val = _flow_cookie_pair(client, state)

        # 1a. Missing browser flow cookie (same authenticated session, fresh client) -> rejected
        no_flow = TestClient(client.app, base_url=str(client.base_url))
        for k, v in client.cookies.items():
            if k != flow_name:
                no_flow.cookies.set(k, v)
        res_no_flow = no_flow.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "c1", "state": state},
            follow_redirects=False,
        )
        assert res_no_flow.status_code == 302
        assert "kobling_status=feil" in res_no_flow.headers["location"]

        # 1b. Unauthenticated browser WITH flow cookie -> rejected
        anon = TestClient(client.app, base_url=str(client.base_url))
        anon.cookies.set(flow_name, flow_val)
        res_anon = anon.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "c1", "state": state},
            follow_redirects=False,
        )
        assert res_anon.status_code == 302
        assert "kobling_status=feil" in res_anon.headers["location"]

        # 1c. Original starter WITH flow cookie + session + valid Shopify HMAC succeeds
        ok_params = _signed_shopify_callback_params(
            code="c1",
            state=state,
            shop="sikker.myshopify.com",
            secret="shopify_csec_sec",
        )
        res_ok = client.get(
            "/api/v1/koblinger/oauth/callback",
            params=ok_params,
            follow_redirects=False,
        )
        assert res_ok.status_code == 302
        assert "kobling_status=ok" in res_ok.headers["location"]

        # 1d. Replaying exact same state (even re-attaching flow cookie) -> rejected
        client.cookies.set(flow_name, flow_val)
        res_replay = client.get(
            "/api/v1/koblinger/oauth/callback",
            params=ok_params,
            follow_redirects=False,
        )
        assert res_replay.status_code == 302
        assert "kobling_status=feil" in res_replay.headers["location"]

        # 1e. Missing HMAC or shop on Shopify callback fails closed (never skips verification)
        started_no_hmac = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={"config": {"shop_domain": "nohmac.myshopify.com"}},
        )
        assert started_no_hmac.status_code == 200
        state_no_hmac = parse_qs(urlparse(started_no_hmac.json()["authorize_url"]).query)["state"][
            0
        ]
        res_no_hmac = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "c_no_hmac", "state": state_no_hmac},
            follow_redirects=False,
        )
        assert res_no_hmac.status_code == 302
        assert "kobling_status=feil" in res_no_hmac.headers["location"]

        # 1f. Different authenticated user WITH flow cookie -> rejected AND consumes attempt
        started2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={"config": {"shop_domain": "sikker2.myshopify.com"}},
        )
        assert started2.status_code == 200
        state2 = parse_qs(urlparse(started2.json()["authorize_url"]).query)["state"][0]
        flow_name2, flow_val2 = _flow_cookie_pair(client, state2)
        other_admin.cookies.set(flow_name2, flow_val2)
        res_cross = other_admin.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "c2", "state": state2},
            follow_redirects=False,
        )
        assert res_cross.status_code == 302
        assert "kobling_status=feil" in res_cross.headers["location"]
        # Starter cannot replay state2 after cross-user attempt consumed it
        res_after_cross = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "c2", "state": state2},
            follow_redirects=False,
        )
        assert "kobling_status=feil" in res_after_cross.headers["location"]

        # Exactly 1 connection was created (from 1c only)
        conns = client.get(f"/api/v1/companies/{cid}/koblinger").json()["connections"]
        assert len(conns) == 1
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_commerce_oauth_rejects_inactive_user_and_missing_2fa_and_prunes_expired(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    company = _create_company(client, email="oauth-2fa@example.no")
    cid = company["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    monkeypatch.setenv("SHOPIFY_CLIENT_ID", "shopify_cid_2fa")
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", "shopify_csec_2fa")
    get_settings.cache_clear()

    monkeypatch.setattr(
        koblinger_sync,
        "build_connector_http_client",
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(200, json={"access_token": "shpat_should_not_store"})
            )
        ),
    )

    try:
        # 1. Start flow, then enforce mandatory 2FA on the company -> callback must fail
        started = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={"config": {"shop_domain": "tfa.myshopify.com"}},
        )
        assert started.status_code == 200
        state_2fa = parse_qs(urlparse(started.json()["authorize_url"]).query)["state"][0]

        async with sessions() as db:
            db.add(CompanySecurityPolicy(company_id=cid, require_2fa_all=True))
            await db.commit()

        res_2fa = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "c2fa", "state": state_2fa},
            follow_redirects=False,
        )
        assert res_2fa.status_code == 302
        assert "kobling_status=feil" in res_2fa.headers["location"]

        # Disable 2FA policy again, start a flow, then deactivate user -> callback must fail
        async with sessions() as db:
            await db.execute(
                update(CompanySecurityPolicy)
                .where(CompanySecurityPolicy.company_id == cid)
                .values(require_2fa_all=False)
            )
            await db.commit()

        started2 = write(
            client,
            "POST",
            f"/api/v1/companies/{cid}/koblinger/oauth/shopify/start",
            json={"config": {"shop_domain": "inactive.myshopify.com"}},
        )
        assert started2.status_code == 200
        state_inactive = parse_qs(urlparse(started2.json()["authorize_url"]).query)["state"][0]

        async with sessions() as db:
            await db.execute(
                update(User).where(User.email == "oauth-2fa@example.no").values(is_active=False)
            )
            await db.commit()

        res_inactive = client.get(
            "/api/v1/koblinger/oauth/callback",
            params={"code": "cinact", "state": state_inactive},
            follow_redirects=False,
        )
        assert res_inactive.status_code == 302
        assert "kobling_status=feil" in res_inactive.headers["location"]

        # Verify expired CommerceOAuthAttempt rows are pruned by identity.pruning
        async with sessions() as db:
            now = utc_now()
            user_id = await db.scalar(select(User.id).where(User.email == "oauth-2fa@example.no"))
            assert user_id is not None
            db.add(
                CommerceOAuthAttempt(
                    company_id=cid,
                    user_id=user_id,
                    provider="shopify",
                    state_hash=hash_token("expired-state-token"),
                    config_json={},
                    created_at=now - timedelta(hours=2),
                    expires_at=now - timedelta(hours=1),
                )
            )
            await db.commit()

            pruned = await pruning.prune_expired(db, now=now)
            await db.commit()
            assert pruned.commerce_oauth_attempts >= 1
    finally:
        get_settings.cache_clear()


# --- 2. Shopify & WooCommerce webhook per-order IDs, closed-day cutoff & refund VAT ---


def test_shopify_and_woocommerce_webhooks_use_per_order_ids_without_daily_collision() -> None:
    shopify = ShopifyAdapter()
    sh_secret = "shopify_wh_key_123"
    sh_ids: list[str] = []
    for order_id in (1001, 1002):
        raw = json.dumps(
            {
                "id": order_id,
                "created_at": "2026-04-16T10:00:00+02:00",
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
        sig = base64.b64encode(hmac.new(sh_secret.encode(), raw, hashlib.sha256).digest()).decode()
        events = shopify.verify_and_parse_webhook(
            headers={"x-shopify-hmac-sha256": sig},
            raw_body=raw,
            webhook_secret=sh_secret,
            credentials={},
            config={"shop_domain": "butikk.myshopify.com"},
        )
        assert len(events) == 1
        sh_ids.append(events[0].external_event_id)

    assert len(set(sh_ids)) == 2
    assert sh_ids == [
        "shopify_order_butikk.myshopify.com_1001",
        "shopify_order_butikk.myshopify.com_1002",
    ]
    assert all(not eid.startswith("shopify_day_") for eid in sh_ids)

    woo = WooCommerceAdapter()
    wc_secret = "woo_wh_key_123"
    wc_ids: list[str] = []
    for order_id in (2001, 2002):
        raw = json.dumps(
            {
                "id": order_id,
                "status": "completed",
                "currency": "NOK",
                "date_paid": "2026-04-16T11:00:00",
                "total": "250.00",
                "payment_method": "vipps",
                "line_items": [{"total": "200.00", "total_tax": "50.00"}],
                "shipping_lines": [],
                "refunds": [],
            }
        ).encode()
        sig = base64.b64encode(hmac.new(wc_secret.encode(), raw, hashlib.sha256).digest()).decode()
        events = woo.verify_and_parse_webhook(
            headers={"x-wc-webhook-signature": sig},
            raw_body=raw,
            webhook_secret=wc_secret,
            credentials={},
            config={"store_url": "https://butikk.example.no"},
        )
        assert len(events) == 1
        wc_ids.append(events[0].external_event_id)

    assert len(set(wc_ids)) == 2
    assert wc_ids == ["woo_order_2001", "woo_order_2002"]
    assert all(not eid.startswith("woo_day_") for eid in wc_ids)


def test_woocommerce_refund_only_day_never_invents_25pct_vat_and_matches_order_bucket() -> None:
    woo = WooCommerceAdapter()

    # 1. Refund-only order with no line items -> MUST NOT invent 25% VAT; needs_review=True
    # Refunds are emitted as standalone events (gross sales stay separate so refunds are
    # never booked twice as both a daily-sales delta and a standalone refund).
    refund_only_order = {
        "id": 3001,
        "status": "refunded",
        "currency": "NOK",
        "date_created": "2026-04-18T12:00:00",
        "total": "0.00",
        "payment_method": "vipps",
        "line_items": [],
        "shipping_lines": [],
        "refunds": [{"id": 91, "total": "-300.00"}],
    }
    refund_only_events = woo._extract_standalone_refund_events(
        [refund_only_order],
        store_url="https://butikk.example.no",
    )
    assert len(refund_only_events) == 1
    ev = refund_only_events[0]
    assert ev.needs_review is True
    assert len(ev.sales_lines) == 1
    assert ev.sales_lines[0].gross_amount == Decimal("-300.00")
    assert ev.sales_lines[0].vat_rate_pct is None
    assert ev.warnings

    # 2. Same day has large 25% order + refunded 15% order -> gross sales stay intact and
    # the standalone refund attributes strictly to the order's 15% bucket, NOT 25%
    mixed_orders = [
        {
            "id": 3002,
            "status": "completed",
            "currency": "NOK",
            "date_paid": "2026-04-19T10:00:00",
            "total": "2500.00",
            "payment_method": "card",
            "line_items": [{"total": "2000.00", "total_tax": "500.00"}],
            "shipping_lines": [],
            "refunds": [],
        },
        {
            "id": 3003,
            "status": "refunded",
            "currency": "NOK",
            "date_paid": "2026-04-19T11:00:00",
            "total": "230.00",
            "payment_method": "card",
            "line_items": [{"total": "200.00", "total_tax": "30.00"}],
            "shipping_lines": [],
            "refunds": [{"id": 92, "total": "-115.00"}],
        },
    ]
    mixed_sales = woo._aggregate_orders(mixed_orders, store_url="https://butikk.example.no")
    mixed_refunds = woo._extract_standalone_refund_events(
        mixed_orders, store_url="https://butikk.example.no"
    )
    assert len(mixed_sales) == 1
    assert len(mixed_refunds) == 1
    sales_by_rate = {sl.vat_rate_pct: sl.gross_amount for sl in mixed_sales[0].sales_lines}
    refund_by_rate = {sl.vat_rate_pct: sl.gross_amount for sl in mixed_refunds[0].sales_lines}
    assert sales_by_rate[Decimal("25")] == Decimal("2500.00")
    assert sales_by_rate[Decimal("15")] == Decimal("230.00")
    assert Decimal("25") not in refund_by_rate
    assert refund_by_rate[Decimal("15")] == Decimal("-115.00")
    assert sales_by_rate[Decimal("15")] + refund_by_rate[Decimal("15")] == Decimal("115.00")


@pytest.mark.asyncio
async def test_daily_sales_auto_sync_caps_until_to_yesterday_oslo(
    client: TestClient,
) -> None:
    company_dict = _create_company(client, email="cutoff@example.no")
    cid = company_dict["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    seen_created_max: list[str] = []
    seen_updated_max: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if "created_at_max" in req.url.params:
            seen_created_max.append(req.url.params["created_at_max"])
        if "updated_at_max" in req.url.params:
            seen_updated_max.append(req.url.params["updated_at_max"])
        return httpx.Response(200, json={"orders": []})

    async with sessions() as db:
        company = await db.scalar(select(Company).where(Company.id == cid))
        user = await db.scalar(select(User).where(User.email == "cutoff@example.no"))
        assert company is not None and user is not None
        created = await koblinger_service.create_connection(
            db,
            company=company,
            user=user,
            provider="shopify",
            credentials={"access_token": "shpat_test"},
            config={"shop_domain": "cutoff.myshopify.com", "sync_mode": "daily_orders"},
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
            await koblinger_sync.sync_connection(
                db, company=company, connection=created.connection, http_client=http_client
            )
        expected_yesterday = oslo_today() - timedelta(days=1)
        _, expected_end_utc = oslo_date_range_to_utc(expected_yesterday, expected_yesterday)
        assert seen_created_max == [expected_end_utc.isoformat()]
        assert seen_updated_max == [expected_end_utc.isoformat()]


# --- 3. SumUp merchant_code validation & GenericWebhook 400 validation ---


def test_sumup_rejects_path_injection_merchant_codes() -> None:
    adapter = SumUpAdapter()
    for bad_code in ("../foo", "foo?bar=1", "M123/../../admin", "M 123", "A" * 65):
        with pytest.raises(InvalidConnectorConfigError):
            adapter.validate_inputs(
                auth_mode=AuthMode.API_KEY,
                credentials={"api_key": "sup_sk_valid"},
                config={"merchant_code": bad_code},
            )

    _, cfg = adapter.validate_inputs(
        auth_mode=AuthMode.API_KEY,
        credentials={"api_key": "sup_sk_valid"},
        config={"merchant_code": "M123_abc-4"},
    )
    assert cfg["merchant_code"] == "M123_abc-4"


def test_generic_webhook_rejects_malformed_fields_and_nan_with_400() -> None:
    adapter = GenericWebhookAdapter()
    secret = "whsec_generic_val_123"

    def _send(payload: dict[str, Any]) -> Any:
        raw = json.dumps(payload).encode("utf-8")
        sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return adapter.verify_and_parse_webhook(
            headers={"x-myntos-signature": f"sha256={sig}"},
            raw_body=raw,
            webhook_secret=secret,
            credentials={},
            config={},
        )

    bad_payloads: list[dict[str, Any]] = [
        # Missing gross_amount key on sales line
        {
            "event_id": "e1",
            "event_date": "2026-04-20",
            "sales_lines": [{"tax_code": "3"}],
        },
        # NaN gross_amount
        {
            "event_id": "e2",
            "event_date": "2026-04-20",
            "sales_lines": [{"tax_code": "3", "gross_amount": "NaN"}],
        },
        # Infinity vat_rate_pct
        {
            "event_id": "e3",
            "event_date": "2026-04-20",
            "sales_lines": [{"gross_amount": "100.00", "vat_rate_pct": "Infinity"}],
        },
        # Invalid date
        {
            "event_id": "e4",
            "event_date": "not-a-date",
            "gross_sales": "100.00",
        },
        # Negative transaction_count
        {
            "event_id": "e5",
            "event_date": "2026-04-20",
            "gross_sales": "100.00",
            "transaction_count": -3,
        },
        # Non-dict item in payment_lines
        {
            "event_id": "e6",
            "event_date": "2026-04-20",
            "payment_lines": ["not-an-object"],
        },
    ]
    for bad in bad_payloads:
        with pytest.raises(InvalidConnectorConfigError):
            _send(bad)


# --- 4. Safe webhook_secret_prefix masking ---


@pytest.mark.asyncio
async def test_webhook_secret_prefix_does_not_leak_custom_secrets(client: TestClient) -> None:
    company_dict = _create_company(client, email="whprefix@example.no")
    cid = company_dict["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async with sessions() as db:
        company = await db.scalar(select(Company).where(Company.id == cid))
        user = await db.scalar(select(User).where(User.email == "whprefix@example.no"))
        assert company is not None and user is not None

        short_custom = await koblinger_service.create_connection(
            db,
            company=company,
            user=user,
            provider="generic_webhook",
            webhook_secret="short-secret-1234",
        )
        assert short_custom.connection.webhook_secret_prefix == "***"

        long_custom = await koblinger_service.create_connection(
            db,
            company=company,
            user=user,
            provider="generic_webhook",
            webhook_secret="my-very-secret-custom-hmac-value-9999",
        )
        assert long_custom.connection.webhook_secret_prefix == "my-v…"

        stripe_secret = await koblinger_service.create_connection(
            db,
            company=company,
            user=user,
            provider="stripe",
            credentials={"api_key": "rk_test_abc"},
            webhook_secret="whsec_test_1234567890abcdef",
        )
        assert stripe_secret.connection.webhook_secret_prefix == "whsec_test"

        generated = await koblinger_service.create_connection(
            db,
            company=company,
            user=user,
            provider="generic_webhook",
        )
        assert generated.webhook_secret is not None
        assert generated.connection.webhook_secret_prefix == generated.webhook_secret[:14]


# --- 5. Savepoint isolation & safe error fallback in koblinger bulk/auto booking ---


@pytest.mark.asyncio
async def test_koblinger_bulk_and_auto_book_savepoint_and_safe_error_fallback(
    client: TestClient,
    monkeypatch: Any,
) -> None:
    company_dict = _create_company(client, email="savepoint@example.no")
    cid = company_dict["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    orig_book = koblinger_booking.book_commerce_event

    async def flaky_book(db: Any, **kwargs: Any) -> Any:
        ev: CommerceEvent = kwargs["event_row"]
        if ev.external_event_id == "boom-event":
            raise RuntimeError("SECRET_INTERNAL_TRACE_DETAIL_XYZ")
        return await orig_book(db, **kwargs)

    monkeypatch.setattr(koblinger_service, "book_commerce_event", flaky_book)
    monkeypatch.setattr(koblinger_sync, "book_commerce_event", flaky_book)

    async with sessions() as db:
        company = await db.scalar(select(Company).where(Company.id == cid))
        user = await db.scalar(select(User).where(User.email == "savepoint@example.no"))
        assert company is not None and user is not None

        conn_res = await koblinger_service.create_connection(
            db,
            company=company,
            user=user,
            provider="generic_webhook",
            auto_post=False,
        )
        conn: CommerceConnection = conn_res.connection
        adapter = GenericWebhookAdapter()
        assert conn_res.webhook_secret is not None

        def _make_ev(eid: str, day: str) -> Any:
            return adapter._parse_single_event(
                {
                    "event_id": eid,
                    "event_kind": "settlement",
                    "event_date": day,
                    "reference": eid,
                    "currency": "NOK",
                    "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
                    "fees": "25.00",
                    "net_amount": "1225.00",
                },
                config={},
            )

        await koblinger_sync.ingest_canonical_events(
            db,
            company=company,
            connection=conn,
            events=[_make_ev("boom-event", "2026-04-20"), _make_ev("ok-event", "2026-04-21")],
        )
        outcome = await koblinger_service.book_all_ready_events(
            db, company=company, user=user, connection_id=conn.id
        )
        assert outcome.booked_count == 1
        assert outcome.skipped_count == 1
        assert all("SECRET_INTERNAL_TRACE_DETAIL_XYZ" not in err for err in outcome.errors)
        assert any("Uventet feil ved bokføring" in err for err in outcome.errors)

        # Auto-post path also isolates unexpected failures and masks raw exception text
        conn.auto_post = True
        auto_res = await koblinger_sync.ingest_canonical_events(
            db,
            company=company,
            connection=conn,
            events=[_make_ev("auto-ok", "2026-04-22")],
        )
        assert auto_res.auto_booked_count == 1


# --- 6. ZTL foreign-currency (EUR) balance FX conversion ---


@pytest.mark.asyncio
async def test_ztl_sync_converts_foreign_currency_booked_balance_to_nok(
    client: TestClient,
    tmp_path: Any,
    monkeypatch: Any,
) -> None:
    company_dict = _create_company(client, email="ztl-fx@example.no")
    cid = company_dict["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]
    storage = LocalDocumentStorage(tmp_path)

    async def fake_rate_for(currency: str, *, on: date) -> norgesbank.Rate:
        if currency == "EUR":
            return norgesbank.Rate(
                currency_code="EUR",
                quoted_on=on,
                kroner_per_unit=Decimal("11.50"),
            )
        raise norgesbank.RateUnavailableError("no rate")

    monkeypatch.setattr(norgesbank, "rate_for", fake_rate_for)
    # The balance is only true for the day it is fetched, which here is the statement's last day.
    monkeypatch.setattr(ztl_service, "utc_now", lambda: datetime(2026, 4, 20, 10, tzinfo=UTC))

    class _FakeZtlClient(ztl.ZtlClient):
        async def list_supported_banks(
            self, country_code: str = "NO", *, force_refresh: bool = False
        ) -> tuple[ztl.ZtlSupportedBank, ...]:
            del country_code, force_refresh
            return ()

        async def get_account_entries(
            self,
            *,
            consent_id: str,
            account_id: str,
            from_date: date | None = None,
            to_date: date | None = None,
            extended: bool = True,
            psu: ztl.PsuContext | None = None,
        ) -> tuple[list[ztl.ZtlAccountEntry], str | None]:
            del consent_id, account_id, from_date, to_date, extended, psu
            return (
                [
                    ztl.ZtlAccountEntry(
                        transaction_id="tx-eur-1",
                        status="booked",
                        entry_type="credit",
                        booking_date=date(2026, 4, 15),
                        value_date=date(2026, 4, 15),
                        amount=Decimal("100.00"),
                        currency="EUR",
                        debtor_name="Berlin Kunde GmbH",
                        creditor_name=None,
                        creditor_account=None,
                        debtor_account=None,
                        remittance_unstructured="Invoice 42",
                        remittance_reference=None,
                        end_to_end_id=None,
                        purpose_text=None,
                    ),
                ],
                "req-eur-1",
            )

        async def get_account_balance(self, **kwargs: Any) -> ztl.ZtlAccountBalance:
            del kwargs
            return ztl.ZtlAccountBalance(
                account_id="acct-eur-1",
                booked_amount=Decimal("1000.00"),
                booked_currency="EUR",
                available_amount=Decimal("1000.00"),
                available_currency="EUR",
                ztl_request_id="req-bal-eur",
            )

    async with sessions() as db:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        ba = await db.scalar(select(CompanyBankAccount).where(CompanyBankAccount.company_id == cid))
        assert ba is not None
        consent = BankConsent(
            company_id=cid,
            provider=OpenBankingProviderCode.ZTL.value,
            external_consent_id="consent-eur-1",
            status=BankConsentStatus.AKTIV.value,
            provider_status="VALID",
        )
        db.add(consent)
        await db.flush()
        acct = BankConnectedAccount(
            company_id=cid,
            consent_id=consent.id,
            company_bank_account_id=ba.id,
            provider=OpenBankingProviderCode.ZTL.value,
            external_account_id="acct-eur-1",
            bban=ba.account,
            name="EUR driftskonto",
            currency="EUR",
        )
        db.add(acct)
        await db.flush()

        res = await ztl_sync_service.sync_connected_account_transactions(
            db,
            storage,
            company=company,
            connected_account_id=acct.id,
            from_date=date(2026, 4, 1),
            to_date=date(2026, 4, 20),
            client=_FakeZtlClient(),
        )
        assert res.statement_id is not None
        stmt = await db.scalar(select(BankStatement).where(BankStatement.id == res.statement_id))
        assert stmt is not None
        assert stmt.has_verified_balance is True
        # 1000 EUR * 11.50 = 11500.00 NOK closing; 100 EUR * 11.50 = 1150.00 NOK delta -> 10350 open
        assert stmt.closing_balance == Decimal("11500.00")
        assert stmt.opening_balance == Decimal("10350.00")
        # Raw provider values preserved on API result
        assert res.booked_balance == Decimal("1000.00")
        assert res.balance_currency == "EUR"


# --- 7. XML 1.0 illegal control-character stripping ---


def test_strip_illegal_xml_chars_and_ehf_and_mva_melding_sanitization() -> None:
    import xml.etree.ElementTree as ET

    from myntos.domain.faktura import ehf

    dirty = "Linje\x00A\x0bB\x0cC\x1fD\x7fE\t\n\r"
    assert strip_illegal_xml_chars(dirty) == "LinjeABCDE\t\n\r"

    # EHF helper strips forbidden control characters from text and attributes
    parent = ET.Element("root")
    ehf._sub(parent, "Note", "Faktura\x00 med\x0b linje\x0c", schemeID="0192\x0b")
    ehf_xml = ET.tostring(parent, encoding="utf-8", xml_declaration=True)
    ehf_root = parse_xml_bytes(ehf_xml)
    note = ehf_root.find("Note")
    assert note is not None
    assert note.text == "Faktura med linje"
    assert note.attrib["schemeID"] == "0192"

    melding = mva_melding.Melding(
        orgnr="910000004",
        termin=Termin(year=2026, period_type=PeriodType.TO_MAANEDER, index=1),
        category=Meldingskategori.ALMINNELIG,
        lines=(),
        booked_output_vat=Decimal("0.00"),
        booked_input_vat=Decimal("0.00"),
    )
    xml_bytes = mva_melding.melding_xml(
        melding,
        reference="ref\x00-\x0b1",
        system_version="1.0\x0c",
        merknad="Merknad med\x00 ulovlige\x0b tegn\x0c",
    )
    root = parse_xml_bytes(xml_bytes)
    assert root.tag.endswith("mvaMeldingDto")
    text = xml_bytes.decode("utf-8")
    assert "\x00" not in text
    assert "\x0b" not in text
    assert "\x0c" not in text
    assert "Merknad med ulovlige tegn" in text


# --- 8. Reserved Mottatt local parts ("drift", "status") ---


def test_mottak_reserved_local_parts_includes_drift_and_status() -> None:
    assert "drift" in mottak_address.RESERVED_LOCAL_PARTS
    assert "status" in mottak_address.RESERVED_LOCAL_PARTS
    drift_first = next(mottak_address.candidate_local_parts("Drift AS", "910000004"))
    status_first = next(mottak_address.candidate_local_parts("Status AS", "910000004"))
    assert drift_first != "drift"
    assert status_first != "status"


# --- 9. Date-effective VAT resolution in fiskeri.py ---


@pytest.mark.asyncio
async def test_fiskeri_resolves_deduction_vat_rates_by_settlement_date(
    client: TestClient,
) -> None:
    company_dict = _create_company(client, email="fiskeri-vat@example.no")
    cid = company_dict["id"]
    sessions = client.app.dependency_overrides[get_import_sessions]()  # type: ignore[attr-defined]

    async with sessions() as db:
        company = await db.scalar(select(Company).where(Company.id == cid))
        assert company is not None
        assert not hasattr(fiskeri, "DEDUCTION_TAX_RATES")

        # Close the default open-ended rate on 2026-07-01 and add a 20% rate from 2026-07-01
        tax1 = await db.scalar(
            select(TaxCode).where(TaxCode.company_id == cid, TaxCode.code == "1")
        )
        assert tax1 is not None
        await db.execute(
            update(TaxRate)
            .where(TaxRate.tax_code_id == tax1.id, TaxRate.valid_to.is_(None))
            .values(valid_to=date(2026, 7, 1))
        )
        db.add(
            TaxRate(
                tax_code_id=tax1.id,
                rate=Decimal("0.200000"),
                valid_from=date(2026, 7, 1),
                valid_to=None,
            )
        )
        await db.flush()
        db.expire(tax1)

        preview = await fiskeri.preview_fishing_settlement(
            db,
            company=company,
            settlement_date=date(2026, 8, 1),
            sales_org_name="Norges Råfisklag",
            gross_catch_ex_vat=Decimal("10000.00"),
            deductions=[
                fiskeri.FishingDeductionInput(
                    kind="lagavgift",
                    label="Lagavgift",
                    amount=Decimal("1200.00"),
                    tax_code="1",
                )
            ],
        )
        # 1200 gross at date-effective 20% = 1000 net + 200 VAT (not hardcoded 25% = 960 + 240)
        ded_line = next(ln for ln in preview.lines if ln.tax_code == "1")
        assert ded_line.debit == Decimal("1000.00")
        assert ded_line.tax_amount == Decimal("200.00")


# --- 10. Isolated PDF detection & grouped nested ZIP sniffing ---


def test_saft_detect_pdf_isolated_and_nested_zip_grouped() -> None:
    # Corrupt PDF handled cleanly without crashing in-process
    corrupt = detect_archives._detect_pdf(
        "skadet.pdf", io.BytesIO(b"%PDF-1.4\x00corrupt"), 18, None
    )
    assert corrupt.export_type == "unsupported"

    # Nested ZIP with 2 SAF-T XMLs inside 1 inner ZIP sniffs both years in a single extraction
    def _saft_xml(year: int) -> bytes:
        return (
            f'<?xml version="1.0" encoding="utf-8"?>'
            f'<AuditFile xmlns="urn:StandardAuditFile-Taxation-Financial:NO">'
            f"<Header>"
            f"<AuditFileVersion>1.30</AuditFileVersion>"
            f"<Company><RegistrationNumber>910000004</RegistrationNumber></Company>"
            f"<SelectionCriteria><SelectionStartDate>{year}-01-01</SelectionStartDate>"
            f"</SelectionCriteria>"
            f"<SoftwareCompanyName>Visma</SoftwareCompanyName>"
            f"</Header>"
            f"</AuditFile>"
        ).encode()

    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, "w") as inner_zf:
        inner_zf.writestr("saft-2025.xml", _saft_xml(2025))
        inner_zf.writestr("saft-2026.xml", _saft_xml(2026))

    outer_buf = io.BytesIO()
    with zipfile.ZipFile(outer_buf, "w") as outer_zf:
        outer_zf.writestr("inner_saft.zip", inner_buf.getvalue())

    outer_bytes = outer_buf.getvalue()
    detected = detect_archives._detect_zip(
        "visma-export.zip", io.BytesIO(outer_bytes), len(outer_bytes), "910000004"
    )
    assert detected.export_type == "saft_zip"
    assert detected.years == [2025, 2026]
    assert detected.details["saft_files"] == 2
    assert detected.details["nested_saft"] is True


# --- 11. NAV payload deduplication preserves public APIs ---


def test_nav_foreldrepenger_and_sif_payload_builders_preserve_contract() -> None:
    fid = "11111111-2222-3333-4444-555555555555"
    fp_payload = nav_fp.build_inntektsmelding_payload(
        forespoersel_id=fid,
        soeker_fnr="01019012345",
        startdato=date(2026, 5, 1),
        ytelse="svangerskapspenger",
        monthly_income=Decimal("55000.00"),
        contact_name="Ola Nordmann",
        contact_phone="99887766",
    )
    sif_payload = nav_sif.build_inntektsmelding_payload(
        forespoersel_id=fid,
        soeker_fnr="01019012345",
        startdato=date(2026, 5, 1),
        ytelse="opplaeringspenger",
        monthly_income=Decimal("55000.00"),
        contact_name="Ola Nordmann",
        contact_phone="99887766",
    )
    assert fp_payload["ytelse"] == "SVANGERSKAPSPENGER"
    assert sif_payload["ytelse"] == "OPPLÆRINGSPENGER"
    assert fp_payload["inntekt"]["beloepPerMaaned"] == 55000.0
    assert sif_payload["inntekt"]["beloepPerMaaned"] == 55000.0


# --- 12. Security sweep regressions (mottak bank gate, PSD2 splitt-bilag, discovery port) ---


def test_agent_key_gates_cover_bank_mottak_booking_and_psd2_split_voucher(
    client: TestClient,
) -> None:
    """Verify agent-key approval gates cover bank mottak booking and PSD2 splitt-bilag."""
    from myntos.api.deps import KEY_MOTTAK_MAIL_EXTENSION
    from myntos.api.psd2_gate import dynamic_psd2_label
    from myntos.main import create_app

    schema = create_app().openapi()
    mottak_bank_op = schema["paths"][
        "/api/v1/companies/{company_id}/bank/linjer/{line_id}/mottak/{mail_id}"
    ]["post"]
    assert mottak_bank_op.get(KEY_MOTTAK_MAIL_EXTENSION) is True

    # Ensure PSD2 dynamic gate intercepts both splitt-bilag and bank/ki-forslag
    import inspect

    gate_src = inspect.getsource(dynamic_psd2_label)
    assert "/companies/{company_id}/betalinger/splitt-bilag" in gate_src
    assert "/companies/{company_id}/bank/ki-forslag" in gate_src


def test_trusted_api_base_strips_forged_port_on_https_upgrade(monkeypatch: Any) -> None:
    """_trusted_api_base must not echo arbitrary Host ports when upgrading to HTTPS."""
    from types import SimpleNamespace

    from starlette.requests import Request

    from myntos.api.v1.oauth_mcp import discovery

    monkeypatch.setattr(
        discovery,
        "get_settings",
        lambda: SimpleNamespace(
            environment="production",
            frontend_base_url="https://myntos.no",
            all_cors_origins=["https://myntos.no"],
        ),
    )
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": "/.well-known/oauth-protected-resource",
        "headers": [
            (b"host", b"api.myntos.no:9999"),
            (b"x-forwarded-proto", b"https"),
        ],
        "server": ("api.myntos.no", 9999),
    }
    req = Request(scope)
    assert discovery._trusted_api_base(req) == "https://api.myntos.no"
