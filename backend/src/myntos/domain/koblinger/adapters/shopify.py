"""Shopify adapter: multi-VAT daily orders, Shopify Payments payouts, and webhooks.

Supports both Shopify Custom App Admin API tokens (``shpat_...``, usable immediately
with zero app-store review) and standard Shopify OAuth 2.0 when platform
``SHOPIFY_CLIENT_ID`` / ``SHOPIFY_CLIENT_SECRET`` are configured.

Two sync granularities:
- ``daily_orders`` (default): aggregates paid/refunded orders by Europe/Oslo calendar
  day with exact per-line VAT rates from ``tax_lines`` (25 %, 15 %, 12 %, 0 % / export),
  shipping lines, gift cards (``2900``), and payment gateway splits.
- ``payouts``: imports Shopify Payments payout settlements with gross sales, refunds,
  and VAT-exempt transaction fees (``7770``).
"""

from __future__ import annotations

import dataclasses
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

import httpx

from myntos.core.clock import oslo_today
from myntos.core.config import Settings
from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
    ConnectorManifest,
    FieldOption,
    fetch_bounded_bytes,
    normalize_shopify_domain,
    oslo_date_range_to_utc,
    parse_decimal_json,
    require_non_empty,
    to_oslo_date,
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
    SaleLineCategory,
    quantize_money,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)

_SHOPIFY_API_VERSION = "2025-01"


def _shopify_gateway_method(gateway: str) -> str:
    g = gateway.lower()
    if "vipps" in g:
        return "vipps"
    if "klarna" in g:
        return "klarna"
    if "gift" in g or "gavekort" in g:
        return "gavekort"
    if "cash" in g or "kontant" in g:
        return "kontant"
    return "bankkort"


def _safe_decimal(raw: Any, default: str = "0") -> Decimal:
    if raw is None or isinstance(raw, bool):
        return Decimal(default)
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except InvalidOperation as err:
        raise ValueError(f"ugyldig tallverdi: {raw!r}") from err
    if not dec.is_finite():
        raise ValueError(f"ugyldig tallverdi: {raw!r}")
    return dec


def _shopify_rate_pct(tax_lines: list[dict[str, Any]]) -> Decimal:
    if not tax_lines:
        return Decimal("0")
    total_rate = sum(
        (_safe_decimal(tl.get("rate"), "0") * Decimal("100") for tl in tax_lines),
        start=Decimal("0"),
    )
    return total_rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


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
            ),
        ),
    )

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
    ) -> list[CanonicalCommerceEvent]:
        by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for order in orders:
            if order.get("cancelled_at") or order.get("test"):
                continue
            created = order.get("processed_at") or order.get("created_at")
            if not created:
                continue
            trading_day = to_oslo_date(created)
            if since is not None and trading_day < since:
                continue
            if until is not None and trading_day > until:
                continue
            by_day[trading_day].append(order)

        events: list[CanonicalCommerceEvent] = []
        for trading_day in sorted(by_day):
            day_orders = by_day[trading_day]
            # Bucket sales by (category, vat_rate_pct, is_export) -> gross amount
            sale_buckets: dict[tuple[SaleLineCategory, Decimal, bool], Decimal] = defaultdict(
                lambda: ZERO
            )
            payment_buckets: dict[str, Decimal] = defaultdict(lambda: ZERO)
            gross_sales = ZERO
            refunds = ZERO
            currencies: set[str] = set()
            warnings: list[str] = []

            for order in day_orders:
                curr = str(order.get("currency") or "NOK").upper()
                currencies.add(curr)
                ship_country = str(
                    ((order.get("shipping_address") or {}).get("country_code"))
                    or ((order.get("billing_address") or {}).get("country_code"))
                    or "NO"
                ).upper()
                is_export = ship_country != "NO"
                taxes_included = bool(order.get("taxes_included", True))

                # Line items
                for item in order.get("line_items") or []:
                    qty = _safe_decimal(item.get("quantity"), "1")
                    price = quantize_money(str(item.get("price") or "0.00"))
                    discount = quantize_money(str(item.get("total_discount") or "0.00"))
                    line_base = ((price * qty) - discount).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                    tax_lines = item.get("tax_lines") or []
                    line_tax = sum(
                        (quantize_money(str(tl.get("price", "0.00"))) for tl in tax_lines),
                        start=ZERO,
                    )
                    gross = line_base if taxes_included else (line_base + line_tax)
                    if gross == ZERO:
                        continue
                    is_gc = bool(item.get("gift_card"))
                    category = SaleLineCategory.GIFT_CARD if is_gc else SaleLineCategory.PRODUCT
                    rate_pct = Decimal("0") if is_gc else _shopify_rate_pct(tax_lines)
                    sale_buckets[(category, rate_pct, is_export and rate_pct == ZERO)] += gross
                    gross_sales += gross

                # Shipping lines
                for ship in order.get("shipping_lines") or []:
                    ship_price = quantize_money(
                        str(ship.get("discounted_price") or ship.get("price") or "0.00")
                    )
                    ship_tax_lines = ship.get("tax_lines") or []
                    ship_tax = sum(
                        (quantize_money(str(tl.get("price", "0.00"))) for tl in ship_tax_lines),
                        start=ZERO,
                    )
                    ship_gross = ship_price if taxes_included else (ship_price + ship_tax)
                    if ship_gross == ZERO:
                        continue
                    rate_pct = _shopify_rate_pct(ship_tax_lines)
                    sale_buckets[
                        (SaleLineCategory.SHIPPING, rate_pct, is_export and rate_pct == ZERO)
                    ] += ship_gross
                    gross_sales += ship_gross

                # Refunds attached to order
                order_refund_total = ZERO
                for refund in order.get("refunds") or []:
                    for rli in refund.get("refund_line_items") or []:
                        sub = quantize_money(str(rli.get("subtotal", "0.00")))
                        r_tax = quantize_money(str(rli.get("total_tax", "0.00")))
                        # Shopify refund_line_items.subtotal is net of tax; add total_tax for gross.
                        r_gross = sub + r_tax
                        if r_gross == ZERO:
                            continue
                        orig_item = rli.get("line_item") or {}
                        rate_pct = _shopify_rate_pct(orig_item.get("tax_lines") or [])
                        sale_buckets[
                            (SaleLineCategory.PRODUCT, rate_pct, is_export and rate_pct == ZERO)
                        ] -= r_gross
                        order_refund_total += r_gross
                        refunds += r_gross

                # Payments (order total minus refunded total)
                order_total = quantize_money(str(order.get("total_price", "0.00")))
                net_order_payment = order_total - order_refund_total
                gateways = order.get("payment_gateway_names") or ["shopify_payments"]
                method = _shopify_gateway_method(str(gateways[0]))
                payment_buckets[method] += net_order_payment

            if len(currencies) > 1:
                warnings.append(
                    f"Dagssalget inneholder flere valutaer ({', '.join(sorted(currencies))})."
                )
            currency = next(iter(currencies)) if len(currencies) == 1 else "MIXED"

            sales_lines = tuple(
                CanonicalSaleLine(
                    gross_amount=amt,
                    vat_rate_pct=rate_pct,
                    is_export=is_exp,
                    category=cat,
                    description=(
                        "Shopify gavekort"
                        if cat is SaleLineCategory.GIFT_CARD
                        else f"Shopify {'frakt' if cat is SaleLineCategory.SHIPPING else 'salg'} "
                        f"({rate_pct.normalize():f} % mva)"
                    ),
                )
                for (cat, rate_pct, is_exp), amt in sorted(
                    sale_buckets.items(), key=lambda x: (x[0][0].value, -x[0][1])
                )
                if amt != ZERO
            )
            payment_lines = tuple(
                CanonicalPaymentLine(
                    method=method,
                    amount=amt,
                    description=f"Shopify {method} ({trading_day:%d.%m.%Y})",
                )
                for method, amt in sorted(payment_buckets.items())
                if amt != ZERO
            )
            net_amount = sum((p.amount for p in payment_lines), start=ZERO)
            if single_order_id is not None:
                ext_id = f"shopify_order_{shop_domain}_{single_order_id}"
                ref = f"SH-{single_order_id}"[:35]
                desc = f"Shopify ordre #{single_order_id} ({trading_day:%d.%m.%Y})"
                meta: dict[str, Any] = {
                    "shop_domain": shop_domain,
                    "order_id": single_order_id,
                    "order_count": len(day_orders),
                }
            else:
                ext_id = f"shopify_day_{shop_domain}_{trading_day.isoformat()}"
                ref = f"SH-{trading_day:%Y%m%d}"
                desc = f"Shopify dagssalg {trading_day:%d.%m.%Y} ({len(day_orders)} ordrer)"
                meta = {"shop_domain": shop_domain, "order_count": len(day_orders)}
            events.append(
                CanonicalCommerceEvent(
                    external_event_id=ext_id,
                    kind=EventKind.DAILY_SALES,
                    provider=self.manifest.slug,
                    event_date=trading_day,
                    reference=ref,
                    description=desc,
                    currency=currency,
                    gross_sales=gross_sales,
                    refunds=refunds,
                    fees=ZERO,
                    net_amount=net_amount,
                    transaction_count=len(day_orders),
                    sales_lines=sales_lines,
                    fee_lines=(),
                    payment_lines=payment_lines,
                    warnings=tuple(warnings),
                    needs_review=bool(warnings) or currency != "NOK",
                    raw_metadata=meta,
                )
            )
        return events

    async def _fetch_payouts(
        self,
        *,
        domain: str,
        token: str,
        since: date,
        until: date,
        http_client: httpx.AsyncClient,
    ) -> list[CanonicalCommerceEvent]:
        status_code, body = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"https://{domain}/admin/api/{_SHOPIFY_API_VERSION}/shopify_payments/payouts.json",
            provider_name="Shopify",
            headers=self._headers(token),
            params={
                "status": "paid",
                "date_min": since.isoformat(),
                "date_max": until.isoformat(),
            },
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("Shopify avviste tilgang til Shopify Payments payouts")
        if status_code >= 400:
            raise ConnectorSyncError(f"Shopify payouts ga HTTP {status_code}")

        parsed = parse_decimal_json(body, provider_name="Shopify")
        events: list[CanonicalCommerceEvent] = []
        for payout in (parsed.get("payouts") if isinstance(parsed, dict) else None) or []:
            pid = str(payout["id"])
            currency = str(payout.get("currency") or "NOK").upper()
            payout_date = to_oslo_date(payout.get("date") or oslo_today().isoformat())
            summary = payout.get("summary") or {}
            charges_gross = quantize_money(str(summary.get("charges_gross_amount", "0.00")))
            charges_fee = abs(quantize_money(str(summary.get("charges_fee_amount", "0.00"))))
            refunds_gross = abs(quantize_money(str(summary.get("refunds_gross_amount", "0.00"))))
            refunds_fee = quantize_money(str(summary.get("refunds_fee_amount", "0.00")))
            fees = charges_fee + refunds_fee
            net_sales = charges_gross - refunds_gross
            net_payout = quantize_money(str(payout.get("amount", f"{net_sales - fees:.2f}")))
            warnings: list[str] = []
            if net_sales - fees != net_payout:
                warnings.append(
                    f"Beregnet netto ({net_sales - fees} {currency}) avviker fra "
                    f"utbetalingen ({net_payout} {currency})."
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
        return events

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

        start_utc, end_utc = oslo_date_range_to_utc(since, until)
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"https://{domain}/admin/api/{_SHOPIFY_API_VERSION}/orders.json",
            provider_name="Shopify",
            headers=self._headers(token),
            params={
                "status": "any",
                "financial_status": "paid,partially_refunded,refunded",
                "created_at_min": start_utc.isoformat(),
                "created_at_max": end_utc.isoformat(),
                "limit": 250,
            },
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("Shopify avviste tilgang til ordrer (read_orders)")
        if status_code >= 400:
            raise ConnectorSyncError(f"Shopify orders ga HTTP {status_code}")
        payload = parse_decimal_json(raw_body, provider_name="Shopify")
        orders = payload.get("orders") if isinstance(payload, dict) else []
        if not isinstance(orders, list):
            orders = []
        events = self._aggregate_orders_by_day(orders, shop_domain=domain, since=since, until=until)
        if len(orders) >= 250:
            trunc_warn = (
                "Shopify returnerte maks antall ordrer (250) i én henting; "
                "kontroller at dagsoppgjøret er fullstendig før bokføring."
            )
            events = [
                dataclasses.replace(ev, warnings=(*ev.warnings, trunc_warn), needs_review=True)
                for ev in events
            ]
        return events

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
        if topic and (
            not topic.startswith("orders/") or topic in {"orders/cancelled", "orders/delete"}
        ):
            return []
        try:
            order = parse_decimal_json(raw_body, provider_name="Shopify")
        except ConnectorSyncError as err:
            raise InvalidConnectorConfigError("ugyldig JSON i Shopify webhook") from err
        if not isinstance(order, dict) or not order.get("id"):
            return []
        fin_status = str(order.get("financial_status") or "").strip().lower()
        if fin_status not in {"paid", "partially_refunded", "refunded"}:
            return []
        domain = str(config.get("shop_domain") or "shopify")
        order_id = str(order["id"]).strip()
        try:
            return self._aggregate_orders_by_day(
                [order], shop_domain=domain, single_order_id=order_id
            )
        except (ValueError, InvalidOperation, KeyError, TypeError) as err:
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
