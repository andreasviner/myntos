"""WooCommerce REST API v3 adapter: multi-VAT daily sales and signed webhooks.

Validates every user-supplied WordPress/WooCommerce store URL strictly through
Myntos's SSRF validator (HTTPS only, zero private/loopback/metadata IPs, and
executed over ``build_ssrf_transport()`` with redirects disabled).
"""

from __future__ import annotations

import dataclasses
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from myntos.domain.koblinger.adapters.base import (
    BaseConnectorAdapter,
    ConnectionTestResult,
    ConnectorFieldSpec,
    ConnectorManifest,
    compute_vat_pct,
    fetch_bounded_bytes,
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
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
    SaleLineCategory,
    quantize_money,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)


def _woo_payment_method(method_id: str) -> str:
    m = method_id.lower()
    if "vipps" in m:
        return "vipps"
    if "klarna" in m:
        return "klarna"
    if "cod" in m or "cash" in m or "kontant" in m:
        return "kontant"
    if "bacs" in m or "bank" in m:
        return "bank"
    return "bankkort"


class WooCommerceAdapter(BaseConnectorAdapter):
    """Translates WooCommerce orders into daily multi-VAT canonical sales summaries."""

    manifest = ConnectorManifest(
        slug="woocommerce",
        name="WooCommerce",
        category=ConnectorCategory.NETTBUTIKK,
        monogram="WC",
        tagline_nb="Ordrer med mva-satser, frakt og refusjoner fra WooCommerce.",
        tagline_en="Orders with VAT rates, shipping, and refunds from WooCommerce.",
        description_nb=(
            "Henter fullførte ordrer via WooCommerce REST API v3 og samler dagssalget per "
            "norsk mva-sats (25 %, 15 %, 12 %, 0 % / eksport) og betalingsmåte "
            "(Vipps, Klarna, kort)."
        ),
        description_en=(
            "Fetches completed orders via WooCommerce REST API v3 and groups daily sales by "
            "Norwegian VAT rate (25%, 15%, 12%, 0%/export) and payment method "
            "(Vipps, Klarna, card)."
        ),
        setup_steps_nb=(
            "Gå til WooCommerce → Innstillinger → Avansert → REST API i WordPress.",
            "Opprett en nøkkel med kun «Les»-tilgang (Read).",
            (
                "Lim inn nettbutikkens HTTPS-adresse, Consumer key (ck_...) og "
                "Consumer secret (cs_...) her."
            ),
        ),
        setup_steps_en=(
            "Open WooCommerce → Settings → Advanced → REST API in WordPress.",
            "Create a key with Read-only permissions.",
            (
                "Paste your store's HTTPS URL, Consumer key (ck_...), and "
                "Consumer secret (cs_...) below."
            ),
        ),
        auth_modes=(AuthMode.API_KEY,),
        supports_polling=True,
        supports_webhooks=True,
        default_event_kind=EventKind.DAILY_SALES,
        credential_fields=(
            ConnectorFieldSpec(
                key="consumer_key",
                label_nb="Consumer key",
                label_en="Consumer key",
                kind="text",
                required=True,
                placeholder="ck_...",
            ),
            ConnectorFieldSpec(
                key="consumer_secret",
                label_nb="Consumer secret",
                label_en="Consumer secret",
                kind="secret",
                required=True,
                placeholder="cs_...",
            ),
        ),
        config_fields=(
            ConnectorFieldSpec(
                key="store_url",
                label_nb="Nettbutikkens adresse (HTTPS)",
                label_en="Store URL (HTTPS)",
                kind="url",
                required=True,
                placeholder="https://minbutikk.no",
                help_nb="Må bruke https:// og peke direkte på WordPress/WooCommerce-siden.",
                help_en="Must use https:// and point directly to your WordPress/WooCommerce site.",
            ),
        ),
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
        cfg["store_url"] = validate_external_https_url(
            str(cfg.get("store_url") or ""), label="Nettbutikkens adresse"
        )
        return creds, cfg

    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        ck = require_non_empty(credentials, "consumer_key", label="Consumer key")
        cs = require_non_empty(credentials, "consumer_secret", label="Consumer secret")
        base_url = validate_external_https_url(
            str(config.get("store_url") or ""), label="Nettbutikkens adresse"
        )
        status_code, raw_body = await fetch_bounded_bytes(
            http_client,
            "GET",
            f"{base_url}/wp-json/wc/v3/orders",
            provider_name="WooCommerce",
            auth=(ck, cs),
            params={"per_page": 1},
        )
        if status_code in {401, 403}:
            raise ConnectorAuthError("WooCommerce avviste API-nøklene (sjekk Consumer key/secret)")
        if status_code >= 400:
            raise ConnectorSyncError(f"WooCommerce svarte med HTTP {status_code}")
        parsed = parse_decimal_json(raw_body, provider_name="WooCommerce")
        if not isinstance(parsed, list):
            raise ConnectorSyncError("WooCommerce returnerte et uventet svar (ikke ordreliste)")
        return ConnectionTestResult(
            ok=True,
            message_nb=f"Tilkoblet WooCommerce på {base_url}.",
            message_en=f"Connected to WooCommerce at {base_url}.",
            account_label=base_url,
        )

    def _aggregate_orders(
        self,
        orders: list[dict[str, Any]],
        *,
        store_url: str,
        single_order_id: str | None = None,
        since: date | None = None,
        until: date | None = None,
    ) -> list[CanonicalCommerceEvent]:
        by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
        for order in orders:
            status_val = str(order.get("status") or "").lower()
            if status_val not in {"completed", "processing", "refunded"}:
                continue
            dt_str = order.get("date_paid") or order.get("date_created")
            if not dt_str:
                continue
            trading_day = to_oslo_date(dt_str)
            if since is not None and trading_day < since:
                continue
            if until is not None and trading_day > until:
                continue
            by_day[trading_day].append(order)

        events: list[CanonicalCommerceEvent] = []
        for trading_day in sorted(by_day):
            day_orders = by_day[trading_day]
            sale_buckets: dict[tuple[SaleLineCategory, Decimal | None, bool], Decimal] = (
                defaultdict(lambda: ZERO)
            )
            payment_buckets: dict[str, Decimal] = defaultdict(lambda: ZERO)
            gross_sales = ZERO
            refunds = ZERO
            currencies: set[str] = set()
            warnings: list[str] = []

            for order in day_orders:
                curr = str(order.get("currency") or "NOK").upper()
                currencies.add(curr)
                billing = order.get("billing") or {}
                shipping = order.get("shipping") or {}
                country = str(shipping.get("country") or billing.get("country") or "NO").upper()
                is_export = country != "NO"

                order_buckets: dict[tuple[SaleLineCategory, Decimal, bool], Decimal] = defaultdict(
                    lambda: ZERO
                )

                for item in order.get("line_items") or []:
                    net = quantize_money(str(item.get("total", "0.00")))
                    tax = quantize_money(str(item.get("total_tax", "0.00")))
                    gross = net + tax
                    if gross == ZERO:
                        continue
                    rate_pct = compute_vat_pct(net, tax)
                    key = (SaleLineCategory.PRODUCT, rate_pct, is_export and rate_pct == ZERO)
                    order_buckets[key] += gross
                    gross_sales += gross

                for ship in order.get("shipping_lines") or []:
                    net = quantize_money(str(ship.get("total", "0.00")))
                    tax = quantize_money(str(ship.get("total_tax", "0.00")))
                    gross = net + tax
                    if gross == ZERO:
                        continue
                    rate_pct = compute_vat_pct(net, tax)
                    key = (SaleLineCategory.SHIPPING, rate_pct, is_export and rate_pct == ZERO)
                    order_buckets[key] += gross
                    gross_sales += gross

                for key, amt in order_buckets.items():
                    sale_buckets[key] += amt

                order_refund = ZERO
                attributed_refund = ZERO
                for ref_item in order.get("refunds") or []:
                    r_total = abs(quantize_money(str(ref_item.get("total", "0.00"))))
                    order_refund += r_total
                    for rli in ref_item.get("line_items") or []:
                        r_net = abs(quantize_money(str(rli.get("total", "0.00"))))
                        r_tax = abs(quantize_money(str(rli.get("total_tax", "0.00"))))
                        r_gross = r_net + r_tax
                        if r_gross == ZERO:
                            continue
                        r_rate = compute_vat_pct(r_net, r_tax)
                        sale_buckets[
                            (SaleLineCategory.PRODUCT, r_rate, is_export and r_rate == ZERO)
                        ] -= r_gross
                        attributed_refund += r_gross

                unattributed_refund = order_refund - attributed_refund
                if order_refund > ZERO:
                    refunds += order_refund
                if unattributed_refund > ZERO:
                    order_total_gross = sum(order_buckets.values(), start=ZERO)
                    if order_buckets and unattributed_refund == order_total_gross:
                        # Full refund of the order: reverse every bucket cleanly by exact rate.
                        for key, amt in order_buckets.items():
                            sale_buckets[key] -= amt
                    elif len(order_buckets) == 1:
                        sole_key = next(iter(order_buckets))
                        sale_buckets[sole_key] -= unattributed_refund
                    elif order_buckets:
                        top_key = max(order_buckets, key=lambda k: order_buckets[k])
                        sale_buckets[top_key] -= unattributed_refund
                        warnings.append(
                            "Delvis refusjon på ordre med flere mva-satser mangler linjefordeling. "
                            "Kontroller mva-fordelingen før bokføring."
                        )
                    else:
                        # Rule 12: never invent 25 % VAT for a refund without sale buckets.
                        sale_buckets[(SaleLineCategory.PRODUCT, None, False)] -= unattributed_refund
                        warnings.append(
                            "Refusjon uten tilhørende salgsgrunnlag mangler mva-sats. "
                            "Bekreft riktig mva-kode før bokføring."
                        )

                order_total = quantize_money(str(order.get("total", "0.00")))
                method = _woo_payment_method(str(order.get("payment_method") or "card"))
                payment_buckets[method] += order_total - order_refund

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
                        f"WooCommerce {'frakt' if cat is SaleLineCategory.SHIPPING else 'salg'} "
                        f"({rate_pct.normalize():f} % mva)"
                        if rate_pct is not None
                        else "WooCommerce refusjon (ukjent mva-sats)"
                    ),
                )
                for (cat, rate_pct, is_exp), amt in sorted(
                    sale_buckets.items(),
                    key=lambda x: (
                        x[0][0].value,
                        -(x[0][1] if x[0][1] is not None else Decimal("-1")),
                    ),
                )
                if amt != ZERO
            )
            payment_lines = tuple(
                CanonicalPaymentLine(
                    method=method,
                    amount=amt,
                    description=f"WooCommerce {method} ({trading_day:%d.%m.%Y})",
                )
                for method, amt in sorted(payment_buckets.items())
                if amt != ZERO
            )
            net_amount = sum((p.amount for p in payment_lines), start=ZERO)
            if single_order_id is not None:
                ext_id = f"woo_order_{single_order_id}"
                ref = f"WC-{single_order_id}"[:35]
                desc = f"WooCommerce ordre #{single_order_id} ({trading_day:%d.%m.%Y})"
                meta: dict[str, Any] = {
                    "store_url": store_url,
                    "order_id": single_order_id,
                    "order_count": len(day_orders),
                }
            else:
                ext_id = f"woo_day_{trading_day.isoformat()}"
                ref = f"WC-{trading_day:%Y%m%d}"
                desc = f"WooCommerce dagssalg {trading_day:%d.%m.%Y} ({len(day_orders)} ordrer)"
                meta = {"store_url": store_url, "order_count": len(day_orders)}
            unique_warnings = tuple(dict.fromkeys(warnings))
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
                    warnings=unique_warnings,
                    needs_review=bool(unique_warnings) or currency != "NOK",
                    raw_metadata=meta,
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
        ck = require_non_empty(credentials, "consumer_key", label="Consumer key")
        cs = require_non_empty(credentials, "consumer_secret", label="Consumer secret")
        base_url = validate_external_https_url(
            str(config.get("store_url") or ""), label="Nettbutikkens adresse"
        )
        start_utc, end_utc = oslo_date_range_to_utc(since, until)
        all_orders: list[dict[str, Any]] = []
        truncated = False
        for page in range(1, 11):
            status_code, raw_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                f"{base_url}/wp-json/wc/v3/orders",
                provider_name="WooCommerce",
                auth=(ck, cs),
                params={
                    "after": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "before": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "per_page": 100,
                    "page": page,
                    "status": "completed,processing,refunded",
                },
            )
            if status_code in {401, 403}:
                raise ConnectorAuthError("WooCommerce avviste API-nøklene")
            if status_code >= 400:
                raise ConnectorSyncError(f"WooCommerce orders ga HTTP {status_code}")
            batch = parse_decimal_json(raw_body, provider_name="WooCommerce")
            if not isinstance(batch, list) or not batch:
                break
            all_orders.extend(batch)
            if len(batch) < 100:
                break
            if page == 10:
                truncated = True
        events = self._aggregate_orders(all_orders, store_url=base_url, since=since, until=until)
        if truncated:
            trunc_warn = (
                "WooCommerce nådde grensen på 1 000 ordrer i én henting; "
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
        sig = headers.get("x-wc-webhook-signature") or ""
        if not sig or not verify_hmac_sha256_base64(raw_body, webhook_secret, sig):
            raise ConnectorAuthError("ugyldig WooCommerce webhook-signatur")
        try:
            order = parse_decimal_json(raw_body, provider_name="WooCommerce")
        except ConnectorSyncError as err:
            raise InvalidConnectorConfigError("ugyldig JSON i WooCommerce webhook") from err
        if not isinstance(order, dict) or not order.get("id"):
            return []
        try:
            return self._aggregate_orders(
                [order],
                store_url=str(config.get("store_url") or ""),
                single_order_id=str(order["id"]).strip(),
            )
        except (ValueError, InvalidOperation, KeyError, TypeError) as err:
            raise InvalidConnectorConfigError("ugyldig ordredata i WooCommerce webhook") from err
