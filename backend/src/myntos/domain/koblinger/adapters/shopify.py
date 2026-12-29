"""Shopify adapter: multi-VAT daily orders, Shopify Payments payouts, and webhooks.

Supports both Shopify Custom App Admin API tokens (``shpat_...``, usable immediately
with zero app-store review) and standard Shopify OAuth 2.0 when platform
``SHOPIFY_CLIENT_ID`` / ``SHOPIFY_CLIENT_SECRET`` are configured.

Two sync granularities:
- ``daily_orders`` (default): aggregates paid/refunded orders by Europe/Oslo calendar
  day with exact per-line VAT rates from ``tax_lines`` (25 %, 15 %, 12 %, 0 % / export),
  discount allocations, shipping lines, gift cards (``2900``), and payment gateway splits.
- ``payouts``: imports Shopify Payments payout settlements with gross sales, refunds,
  and VAT-exempt transaction fees (``7770``).
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import re
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import InvalidOperation
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from myntos.core.clock import oslo_today
from myntos.core.config import Settings
from myntos.domain.koblinger.adapters._shopify_parsing import (
    PAID_FINANCIAL_STATUSES,
    aggregate_orders_by_day,
    build_refund_event,
    extract_shopify_next_url,
    extract_standalone_refund_events,
    order_is_paid_sale,
)
from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorEventBatch,
    ConnectorFieldSpec,
    ConnectorManifest,
    FieldOption,
    fetch_bounded_bytes,
    fetch_bounded_response,
    money_field,
    oslo_date_range_to_utc,
    parse_decimal_json,
    require_non_empty,
    to_oslo_date,
    validate_external_https_url,
    verify_hmac_sha256_base64,
)
from myntos.domain.koblinger.canonical import (
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
    CanonicalFeeLine,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)

_SHOPIFY_API_VERSION = "2025-01"
_SHOPIFY_PAGE_LIMIT = 250
_SHOPIFY_MAX_PAGES = 40
_SHOPIFY_LATE_PAYMENT_LOOKBACK_DAYS = 30
_SHOPIFY_MAX_BACKFILL_DAYS = 14
_SHOPIFY_SUBDOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_shopify_domain(raw: str) -> str:
    """Normalize and strictly validate a Shopify ``*.myshopify.com`` shop domain."""
    cleaned = raw.strip().lower()
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        cleaned = (parsed.hostname or "").lower()
    cleaned = cleaned.split("/", 1)[0].strip()
    if cleaned and "." not in cleaned:
        cleaned = f"{cleaned}.myshopify.com"
    if not cleaned.endswith(".myshopify.com") or len(cleaned) <= len(".myshopify.com"):
        raise InvalidConnectorConfigError(
            "Shopify-domenet må være på formen «din-butikk.myshopify.com»"
        )
    sub = cleaned[: -len(".myshopify.com")]
    if not _SHOPIFY_SUBDOMAIN_RE.match(sub):
        raise InvalidConnectorConfigError("ugyldig Shopify-butikknavn")
    # Pass through SSRF validator as full HTTPS URL for defense in depth.
    validate_external_https_url(f"https://{cleaned}", label="Shopify-domene")
    return cleaned


class ShopifyAdapter(BaseConnectorAdapter):
    """Translates Shopify orders or Shopify Payments payouts into canonical events."""

    manifest = ConnectorManifest(
        slug="shopify",
        name="Shopify",
        category=ConnectorCategory.NETTBUTIKK,
        monogram="SH",
        tagline_nb="Ordrer med mva-satser og Shopify Payments-utbetalinger.",
        tagline_en="Multi-VAT daily orders and Shopify Payments payouts.",
        description_nb=(
            "Synkroniserer daglig nettbutikksalg fordelt på norske mva-satser "
            "(25 %, 15 %, 12 %, 0 % / eksport), frakt og gavekort, eller ferdige "
            "Shopify Payments-utbetalinger med gebyr."
        ),
        description_en=(
            "Syncs daily webshop sales split by Norwegian VAT rates (25%, 15%, 12%, 0%/export), "
            "shipping, and gift cards, or Shopify Payments payouts with fee splitting."
        ),
        setup_steps_nb=(
            "Åpne Settings → Apps and sales channels → Develop apps i Shopify Admin.",
            (
                "Opprett en app med lesetilgang til read_orders "
                "(og read_shopify_payments_payouts for utbetalinger)."
            ),
            "Kopier Admin API access token (shpat_...) og fyll inn ditt myshopify.com-domene her.",
        ),
        setup_steps_en=(
            "Open Settings → Apps and sales channels → Develop apps in Shopify Admin.",
            (
                "Create a custom app with read_orders "
                "(and read_shopify_payments_payouts for payouts)."
            ),
            "Copy the Admin API access token (shpat_...) and enter your myshopify.com domain.",
        ),
        auth_modes=(AuthMode.API_KEY, AuthMode.OAUTH2),
        supports_polling=True,
        supports_webhooks=True,
        default_event_kind=EventKind.DAILY_SALES,
        credential_fields=(
            ConnectorFieldSpec(
                key="access_token",
                label_nb="Shopify Admin API-token",
                label_en="Shopify Admin API access token",
                kind="secret",
                required=True,
                placeholder="shpat_...",
                help_nb="Hentes fra Custom App i Shopify Admin (kun lesetilgang trengs).",
                help_en="Created under Custom Apps in Shopify Admin (read-only scopes required).",
            ),
        ),
        config_fields=(
            ConnectorFieldSpec(
                key="shop_domain",
                label_nb="Shopify-domene",
                label_en="Shopify store domain",
                kind="text",
                required=True,
                placeholder="min-butikk.myshopify.com",
                help_nb="Butikkens faste .myshopify.com-adresse.",
                help_en="Your store's permanent .myshopify.com address.",
            ),
            ConnectorFieldSpec(
                key="sync_mode",
                label_nb="Hva skal synkroniseres",
                label_en="What to sync",
                kind="select",
                required=True,
                default="daily_orders",
                options=(
                    FieldOption(
                        "daily_orders",
                        "Daglig salg fra ordrer (med mva-satser)",
                        "Daily sales from orders (with VAT breakdown)",
                    ),
                    FieldOption(
                        "payouts",
                        "Shopify Payments-utbetalinger (med gebyr)",
                        "Shopify Payments payouts (with fees)",
                    ),
                ),
                resets_sync_cursor=True,
            ),
        ),
        day_event_prefix="shopify_day_",
        order_event_prefix="shopify_order_",
    )

    def produces_daily_aggregates(self, config: dict[str, Any]) -> bool:
        return config.get("sync_mode") != "payouts"

    def oauth_configured(self, settings: Settings) -> bool:
        return bool(
            settings.shopify_client_id.strip()
            and settings.shopify_client_secret.get_secret_value().strip()
        )

    def validate_inputs(
        self,
        *,
        auth_mode: AuthMode,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        creds, cfg = super().validate_inputs(
            auth_mode=auth_mode, credentials=credentials, config=config
        )
        cfg["shop_domain"] = normalize_shopify_domain(str(cfg.get("shop_domain") or ""))
        return creds, cfg

    def _headers(self, token: str) -> dict[str, str]:
        return {"X-Shopify-Access-Token": token, "Accept": "application/json"}

    async def _fetch_paginated_resource(
        self,
        *,
        domain: str,
        path: str,
        token: str,
        http_client: httpx.AsyncClient,
        params: dict[str, Any],
        collection_key: str,
        auth_error: str,
        sync_error_prefix: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Follow Shopify ``Link: <...>; rel="next"`` pagination up to a safe page cap."""
        items: list[dict[str, Any]] = []
        next_url: str = f"https://{domain}{path}"
        next_params: dict[str, Any] | None = dict(params)
        seen_urls: set[str] = set()
        truncated = False

        for page in range(1, _SHOPIFY_MAX_PAGES + 1):
            kwargs: dict[str, Any] = {"headers": self._headers(token)}
            if next_params is not None:
                kwargs["params"] = next_params
            status_code, raw_body, resp_headers = await fetch_bounded_response(
                http_client,
                "GET",
                next_url,
                provider_name="Shopify",
                **kwargs,
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError(auth_error)
            if status_code >= 400:
                raise ConnectorSyncError(f"{sync_error_prefix} ga HTTP {status_code}")

            payload = parse_decimal_json(raw_body, provider_name="Shopify")
            raw_batch = payload.get(collection_key) if isinstance(payload, dict) else []
            if isinstance(raw_batch, list):
                items.extend(entry for entry in raw_batch if isinstance(entry, dict))

            candidate_next = extract_shopify_next_url(
                resp_headers.get("link"),
                expected_domain=domain,
                expected_path=path,
            )
            if not candidate_next:
                break
            if candidate_next in seen_urls or page >= _SHOPIFY_MAX_PAGES:
                truncated = True
                break
            seen_urls.add(candidate_next)
            next_url = candidate_next
            # Shopify forbids filter query params when paging via page_info URL.
            next_params = None

        return items, truncated

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        token = require_non_empty(credentials, "access_token", label="Shopify Admin API-token")
        domain = normalize_shopify_domain(str(config.get("shop_domain") or ""))
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"https://{domain}/admin/api/{_SHOPIFY_API_VERSION}/shop.json",
            provider_name="Shopify",
            headers=self._headers(token),
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("Shopify avviste API-tokenet (sjekk domene og lesetilgang)")
        if status_code >= 400:
            raise ConnectorSyncError(f"Shopify svarte med HTTP {status_code}")
        payload = parse_decimal_json(raw_body, provider_name="Shopify")
        shop = payload.get("shop") if isinstance(payload, dict) else {}
        if not isinstance(shop, dict):
            shop = {}
        name = str(shop.get("name") or domain)
        currency = str(shop.get("currency") or "NOK").upper()
        return ConnectionTestResult(
            ok=True,
            message_nb=f"Tilkoblet Shopify-butikken «{name}» ({currency}).",
            message_en=f"Connected to Shopify store «{name}» ({currency}).",
            account_label=name,
            details={"shop_name": name, "currency": currency},
        )

    def _aggregate_orders_by_day(
        self,
        orders: list[dict[str, Any]],
        *,
        shop_domain: str,
        single_order_id: str | None = None,
        since: date | None = None,
        until: date | None = None,
        extra_days: set[date] | None = None,
    ) -> list[CanonicalCommerceEvent]:
        return aggregate_orders_by_day(
            orders,
            shop_domain=shop_domain,
            provider_slug=self.manifest.slug,
            single_order_id=single_order_id,
            since=since,
            until=until,
            extra_days=extra_days,
        )

    def _build_refund_event(
        self,
        *,
        shop_domain: str,
        refund: dict[str, Any],
        order: dict[str, Any] | None = None,
    ) -> CanonicalCommerceEvent | None:
        return build_refund_event(
            shop_domain=shop_domain,
            refund=refund,
            order=order,
            provider_slug=self.manifest.slug,
        )

    def _extract_standalone_refund_events(
        self,
        orders: list[dict[str, Any]],
        *,
        shop_domain: str,
        since: date | None = None,
        until: date | None = None,
    ) -> list[CanonicalCommerceEvent]:
        return extract_standalone_refund_events(
            orders,
            shop_domain=shop_domain,
            provider_slug=self.manifest.slug,
            since=since,
            until=until,
        )

    async def _fetch_payouts(
        self,
        *,
        domain: str,
        token: str,
        since: date,
        until: date,
        http_client: httpx.AsyncClient,
    ) -> ConnectorEventBatch:
        payout_path = f"/admin/api/{_SHOPIFY_API_VERSION}/shopify_payments/payouts.json"
        payouts, truncated = await self._fetch_paginated_resource(
            domain=domain,
            path=payout_path,
            token=token,
            http_client=http_client,
            params={
                "status": "paid",
                "date_min": since.isoformat(),
                "date_max": until.isoformat(),
                "limit": _SHOPIFY_PAGE_LIMIT,
            },
            collection_key="payouts",
            auth_error="Shopify avviste tilgang til Shopify Payments payouts",
            sync_error_prefix="Shopify payouts",
        )
        events: list[CanonicalCommerceEvent] = []
        seen_ids: set[str] = set()
        for payout in payouts:
            pid = str(payout.get("id") or "").strip()
            if not pid or pid in seen_ids:
                continue
            seen_ids.add(pid)
            currency = str(payout.get("currency") or "NOK").upper()
            payout_date = to_oslo_date(payout.get("date") or oslo_today().isoformat())
            raw_summary = payout.get("summary")
            summary = raw_summary if isinstance(raw_summary, dict) else {}
            charges_gross = money_field(summary, "charges_gross_amount")
            charges_fee = abs(money_field(summary, "charges_fee_amount"))
            refunds_gross = abs(money_field(summary, "refunds_gross_amount"))
            refunds_fee = money_field(summary, "refunds_fee_amount")
            fees = charges_fee + refunds_fee
            net_sales = charges_gross - refunds_gross
            net_payout = money_field(payout, "amount", default=f"{net_sales - fees:.2f}")
            warnings: list[str] = []
            if net_sales - fees != net_payout:
                warnings.append(
                    f"Beregnet netto ({net_sales - fees} {currency}) avviker fra "
                    f"utbetalingen ({net_payout} {currency})."
                )
            if truncated:
                warnings.append(
                    "Shopify nådde maks sidegrense ved henting av utbetalinger; "
                    "synkroniser på nytt eller del opp perioden for å sikre fullstendig import."
                )
            events.append(
                CanonicalCommerceEvent(
                    external_event_id=f"shopify_payout_{domain}_{pid}",
                    kind=EventKind.SETTLEMENT,
                    provider=self.manifest.slug,
                    event_date=payout_date,
                    reference=f"SHP-{pid}"[:35],
                    description=f"Shopify Payments-utbetaling {pid} ({payout_date:%d.%m.%Y})",
                    currency=currency,
                    gross_sales=charges_gross,
                    refunds=refunds_gross,
                    fees=fees,
                    net_amount=net_sales - fees,
                    transaction_count=0,
                    sales_lines=(
                        (
                            CanonicalSaleLine(
                                gross_amount=net_sales,
                                vat_rate_pct=None,
                                description=f"Salg via Shopify Payments ({pid})",
                            ),
                        )
                        if net_sales != ZERO
                        else ()
                    ),
                    fee_lines=(
                        (
                            CanonicalFeeLine(
                                amount=fees, description=f"Shopify Payments-gebyr ({pid})"
                            ),
                        )
                        if fees != ZERO
                        else ()
                    ),
                    payment_lines=(
                        (
                            CanonicalPaymentLine(
                                method="bank",
                                amount=net_sales - fees,
                                description=f"Utbetaling fra Shopify Payments ({pid})",
                            ),
                        )
                        if net_sales - fees != ZERO
                        else ()
                    ),
                    warnings=tuple(warnings),
                    needs_review=bool(warnings) or currency != "NOK",
                    raw_metadata={"shop_domain": domain, "payout_id": pid},
                )
            )
        return ConnectorEventBatch(events, truncated=truncated)

    async def fetch_events(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        since: date,
        until: date,
        http_client: httpx.AsyncClient,
    ) -> list[CanonicalCommerceEvent]:
        token = require_non_empty(credentials, "access_token", label="Shopify Admin API-token")
        domain = normalize_shopify_domain(str(config.get("shop_domain") or ""))
        sync_mode = str(config.get("sync_mode") or "daily_orders")

        if sync_mode == "payouts":
            return await self._fetch_payouts(
                domain=domain, token=token, since=since, until=until, http_client=http_client
            )

        orders_path = f"/admin/api/{_SHOPIFY_API_VERSION}/orders.json"
        start_utc, end_utc = oslo_date_range_to_utc(since, until)

        # 1. All paid/refunded orders created in [since, until] across every Link page.
        created_orders, created_truncated = await self._fetch_paginated_resource(
            domain=domain,
            path=orders_path,
            token=token,
            http_client=http_client,
            params={
                "status": "any",
                "financial_status": "paid,partially_refunded,refunded",
                "created_at_min": start_utc.isoformat(),
                "created_at_max": end_utc.isoformat(),
                "limit": _SHOPIFY_PAGE_LIMIT,
            },
            collection_key="orders",
            auth_error="Shopify avviste tilgang til ordrer (read_orders)",
            sync_error_prefix="Shopify orders",
        )

        # 2. All paid/refunded orders UPDATED in [since, until]. Captures both
        # late-paid orders (created earlier, paid during this window) and refunds
        # or cancellations on older already-booked orders.
        updated_orders, updated_truncated = await self._fetch_paginated_resource(
            domain=domain,
            path=orders_path,
            token=token,
            http_client=http_client,
            params={
                "status": "any",
                "financial_status": "paid,partially_refunded,refunded",
                "updated_at_min": start_utc.isoformat(),
                "updated_at_max": end_utc.isoformat(),
                "limit": _SHOPIFY_PAGE_LIMIT,
            },
            collection_key="orders",
            auth_error="Shopify avviste tilgang til oppdaterte ordrer (read_orders)",
            sync_error_prefix="Shopify oppdaterte ordrer",
        )

        truncated = created_truncated or updated_truncated

        # 3. For any paid order updated in this window whose original trading day
        # fell before ``since`` (within the late-payment lookback window), fetch
        # the full set of paid orders created on that prior day so the recalculated
        # daily aggregate is complete (preventing partial-day corruption while
        # letting sync.py emit exact incremental deltas for late-paid orders).
        # Skip orders that were only updated by a refund in [since, until] or
        # cancelled: their standalone refunds are already emitted below without
        # needing to re-emit already-booked prior days.
        lookback_floor = since - timedelta(days=_SHOPIFY_LATE_PAYMENT_LOOKBACK_DAYS)
        prior_days_all: set[date] = set()
        for order in updated_orders:
            if not order_is_paid_sale(order) or order.get("cancelled_at"):
                continue
            raw_refunds = order.get("refunds")
            has_window_refund = any(
                since <= to_oslo_date(ref_ts) <= until
                for r in (raw_refunds if isinstance(raw_refunds, list) else ())
                if isinstance(r, dict)
                and (ref_ts := r.get("created_at") or order.get("updated_at"))
            )
            if has_window_refund:
                continue
            created_ts = order.get("processed_at") or order.get("created_at")
            if not created_ts:
                continue
            order_day = to_oslo_date(created_ts)
            if lookback_floor <= order_day < since:
                prior_days_all.add(order_day)

        sorted_prior_days = sorted(prior_days_all, reverse=True)
        if len(sorted_prior_days) > _SHOPIFY_MAX_BACKFILL_DAYS:
            truncated = True
        backfill_days = set(sorted_prior_days[:_SHOPIFY_MAX_BACKFILL_DAYS])

        backfill_orders: list[dict[str, Any]] = []
        for prior_day in sorted(backfill_days):
            day_start_utc, day_end_utc = oslo_date_range_to_utc(prior_day, prior_day)
            day_orders, day_truncated = await self._fetch_paginated_resource(
                domain=domain,
                path=orders_path,
                token=token,
                http_client=http_client,
                params={
                    "status": "any",
                    "financial_status": "paid,partially_refunded,refunded",
                    "created_at_min": day_start_utc.isoformat(),
                    "created_at_max": day_end_utc.isoformat(),
                    "limit": _SHOPIFY_PAGE_LIMIT,
                },
                collection_key="orders",
                auth_error="Shopify avviste tilgang til ordrer (read_orders)",
                sync_error_prefix="Shopify orders",
            )
            backfill_orders.extend(day_orders)
            if day_truncated:
                truncated = True

        # Deduplicate by order ID; merge updated_orders last so latest status/refunds win.
        merged_by_id: dict[str, dict[str, Any]] = {}
        anon_orders: list[dict[str, Any]] = []
        for order in [*backfill_orders, *created_orders, *updated_orders]:
            oid = str(order.get("id") or "").strip()
            if oid:
                merged_by_id[oid] = order
            else:
                anon_orders.append(order)
        all_orders = [*merged_by_id.values(), *anon_orders]

        events = self._aggregate_orders_by_day(
            all_orders,
            shop_domain=domain,
            since=since,
            until=until,
            extra_days=backfill_days,
        )
        refund_events = self._extract_standalone_refund_events(
            all_orders, shop_domain=domain, since=since, until=until
        )
        combined: list[CanonicalCommerceEvent] = [*events, *refund_events]
        if truncated:
            trunc_warn = (
                "Shopify nådde maks sidegrense i en henting; "
                "kontroller at dagsoppgjøret er fullstendig før bokføring."
            )
            combined = [
                dataclasses.replace(ev, warnings=(*ev.warnings, trunc_warn), needs_review=True)
                for ev in combined
            ]
        return ConnectorEventBatch(combined, truncated=truncated)

    def verify_and_parse_webhook(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> list[CanonicalCommerceEvent]:
        del credentials
        sig = headers.get("x-shopify-hmac-sha256") or ""
        if not sig or not verify_hmac_sha256_base64(raw_body, webhook_secret, sig):
            raise ConnectorAuthError("ugyldig Shopify webhook-signatur")
        expected_domain = str(config.get("shop_domain") or "").strip().lower()
        header_domain = (headers.get("x-shopify-shop-domain") or "").strip().lower()
        if expected_domain and header_domain and header_domain != expected_domain:
            raise ConnectorAuthError("Shopify webhook-domenet stemmer ikke med tilkoblingen")
        if str(config.get("sync_mode") or "daily_orders") == "payouts":
            # In payout mode, orders are reconciled via Shopify Payments payouts;
            # staging per-order webhooks would double-book revenue.
            return []
        topic = (headers.get("x-shopify-topic") or "").strip().lower()
        domain = str(config.get("shop_domain") or "shopify")
        if topic == "refunds/create":
            try:
                refund_payload = parse_decimal_json(raw_body, provider_name="Shopify")
            except ConnectorSyncError as err:
                raise InvalidConnectorConfigError("ugyldig JSON i Shopify webhook") from err
            if not isinstance(refund_payload, dict) or not refund_payload.get("id"):
                return []
            try:
                ev = self._build_refund_event(shop_domain=domain, refund=refund_payload, order=None)
            except (
                ValueError,
                InvalidOperation,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                OSError,
            ) as err:
                raise InvalidConnectorConfigError(
                    "ugyldig refusjonsdata i Shopify webhook"
                ) from err
            return [ev] if ev is not None else []
        if topic and (not topic.startswith("orders/") or topic == "orders/delete"):
            return []
        try:
            order = parse_decimal_json(raw_body, provider_name="Shopify")
        except ConnectorSyncError as err:
            raise InvalidConnectorConfigError("ugyldig JSON i Shopify webhook") from err
        if not isinstance(order, dict) or not order.get("id"):
            return []
        fin_status = str(order.get("financial_status") or "").strip().lower()
        if fin_status not in PAID_FINANCIAL_STATUSES:
            return []
        if topic == "orders/cancelled":
            # Cancelled paid orders must still emit their refunds without staging a new sale.
            try:
                return self._extract_standalone_refund_events([order], shop_domain=domain)
            except (
                ValueError,
                InvalidOperation,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                OSError,
            ) as err:
                raise InvalidConnectorConfigError("ugyldig ordredata i Shopify webhook") from err
        order_id = str(order["id"]).strip()
        try:
            order_events = self._aggregate_orders_by_day(
                [order], shop_domain=domain, single_order_id=order_id
            )
            refund_events = self._extract_standalone_refund_events([order], shop_domain=domain)
            return [*order_events, *refund_events]
        except (
            ValueError,
            InvalidOperation,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
        ) as err:
            raise InvalidConnectorConfigError("ugyldig ordredata i Shopify webhook") from err

    def build_oauth_authorize_url(
        self,
        *,
        settings: Settings,
        state: str,
        redirect_uri: str,
        config: dict[str, Any],
    ) -> str:
        client_id = settings.shopify_client_id.strip()
        if not client_id:
            raise ConnectorOAuthNotConfiguredError("Shopify OAuth er ikke konfigurert")
        domain = normalize_shopify_domain(str(config.get("shop_domain") or ""))
        params = urlencode(
            {
                "client_id": client_id,
                "scope": "read_orders,read_shopify_payments_payouts",
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"https://{domain}/admin/oauth/authorize?{params}"

    def verify_oauth_callback(
        self,
        *,
        settings: Settings,
        query: Sequence[tuple[str, str]],
        config: dict[str, Any],
    ) -> None:
        """Verify Shopify's mandatory callback ``shop`` and ``hmac`` parameters (fail-closed)."""
        secret = settings.shopify_client_secret.get_secret_value().strip()
        if not secret:
            raise ConnectorAuthError("Shopify OAuth-hemmelighet er ikke konfigurert")
        for critical_key in ("code", "state", "shop", "hmac"):
            if sum(1 for k, _ in query if k == critical_key) > 1:
                raise ConnectorAuthError("ugyldig Shopify OAuth HMAC-signatur")
        params = dict(query)
        shop_param = params.get("shop", "").strip()
        if not shop_param:
            raise ConnectorAuthError("Shopify callback mangler shop-parameter")
        expected_shop = normalize_shopify_domain(str(config.get("shop_domain") or ""))
        if normalize_shopify_domain(shop_param) != expected_shop:
            raise ConnectorAuthError("Shopify callback shop-domene samsvarer ikke")
        provided_hmac = params.get("hmac", "").strip().lower()
        if not provided_hmac:
            raise ConnectorAuthError("Shopify callback mangler HMAC-signatur")
        message = urlencode(sorted((k, v) for k, v in query if k not in {"hmac", "signature"}))
        expected = (
            hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256)
            .hexdigest()
            .encode("ascii")
        )
        if not hmac.compare_digest(expected, provided_hmac.encode("utf-8")):
            raise ConnectorAuthError("ugyldig Shopify OAuth HMAC-signatur")

    async def exchange_oauth_code(
        self,
        *,
        settings: Settings,
        code: str,
        redirect_uri: str,
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        del redirect_uri
        client_id = settings.shopify_client_id.strip()
        client_secret = settings.shopify_client_secret.get_secret_value().strip()
        if not client_id or not client_secret:
            raise ConnectorOAuthNotConfiguredError("Shopify OAuth er ikke konfigurert")
        domain = normalize_shopify_domain(str(config.get("shop_domain") or ""))
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "POST",
            f"https://{domain}/admin/oauth/access_token",
            provider_name="Shopify",
            json={"client_id": client_id, "client_secret": client_secret, "code": code},
        )
        if status_code >= 400:
            raise ConnectorAuthError("Shopify avviste OAuth-utvekslingen")
        payload = parse_decimal_json(raw_body, provider_name="Shopify")
        token = str(payload.get("access_token") or "").strip() if isinstance(payload, dict) else ""
        if not token:
            raise ConnectorAuthError("Shopify returnerte ingen access_token")
        return {"access_token": token}
