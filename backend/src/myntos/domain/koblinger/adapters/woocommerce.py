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
    ConnectorEventBatch,
    ConnectorFieldSpec,
    ConnectorManifest,
    compute_vat_pct,
    fetch_bounded_bytes,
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
    CanonicalPaymentLine,
    CanonicalSaleLine,
    ConnectorCategory,
    EventKind,
    SaleLineCategory,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)


def _as_dict(raw: Any) -> dict[str, Any]:
    return raw if isinstance(raw, dict) else {}


def _as_dict_list(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("forventet en liste i WooCommerce-data")
    out: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("forventet et JSON-objekt i WooCommerce-liste")
        out.append(entry)
    return out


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
        day_event_prefix="woo_day_",
        order_event_prefix="woo_order_",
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
            currencies: set[str] = set()
            warnings: list[str] = []

            for order in day_orders:
                curr = str(order.get("currency") or "NOK").upper()
                currencies.add(curr)
                billing = _as_dict(order.get("billing"))
                shipping = _as_dict(order.get("shipping"))
                country = str(shipping.get("country") or billing.get("country") or "NO").upper()
                is_export = country != "NO"

                order_buckets: dict[tuple[SaleLineCategory, Decimal, bool], Decimal] = defaultdict(
                    lambda: ZERO
                )

                for item in _as_dict_list(order.get("line_items")):
                    net = money_field(item, "total")
                    tax = money_field(item, "total_tax")
                    gross = net + tax
                    if gross == ZERO:
                        continue
                    rate_pct = compute_vat_pct(net, tax)
                    key = (SaleLineCategory.PRODUCT, rate_pct, is_export and rate_pct == ZERO)
                    order_buckets[key] += gross
                    gross_sales += gross

                for ship in _as_dict_list(order.get("shipping_lines")):
                    net = money_field(ship, "total")
                    tax = money_field(ship, "total_tax")
                    gross = net + tax
                    if gross == ZERO:
                        continue
                    rate_pct = compute_vat_pct(net, tax)
                    key = (SaleLineCategory.SHIPPING, rate_pct, is_export and rate_pct == ZERO)
                    order_buckets[key] += gross
                    gross_sales += gross

                for key, amt in order_buckets.items():
                    sale_buckets[key] += amt

                # Order sales events always represent gross/original order amounts;
                # refunds are emitted once as standalone ``woo_refund_<order>_<id>`` events.
                order_total = money_field(order, "total")
                method = _woo_payment_method(str(order.get("payment_method") or "card"))
                payment_buckets[method] += order_total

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
                    refunds=ZERO,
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

    def _extract_standalone_refund_events(
        self,
        orders: list[dict[str, Any]],
        *,
        store_url: str,
        since: date | None = None,
        until: date | None = None,
    ) -> list[CanonicalCommerceEvent]:
        """Emit standalone refund events for refunds in ``[since, until]`` on any order.

        Order sales events always hold gross/original totals so refunds are
        emitted exactly once under ``woo_refund_<order_id>_<refund_id>``.
        """
        events: list[CanonicalCommerceEvent] = []
        seen_refund_keys: set[str] = set()
        for order in orders:
            status_val = str(order.get("status") or "").lower()
            if status_val not in {"completed", "processing", "refunded"}:
                continue
            dt_str = order.get("date_paid") or order.get("date_created")
            refunds_list = _as_dict_list(order.get("refunds"))
            if not refunds_list:
                continue

            order_id = str(order.get("id") or "").strip()
            curr = str(order.get("currency") or "NOK").upper()
            billing = _as_dict(order.get("billing"))
            shipping = _as_dict(order.get("shipping"))
            country = str(shipping.get("country") or billing.get("country") or "NO").upper()
            is_export = country != "NO"
            method = _woo_payment_method(str(order.get("payment_method") or "card"))

            order_buckets: dict[tuple[SaleLineCategory, Decimal, bool], Decimal] = defaultdict(
                lambda: ZERO
            )
            for item in _as_dict_list(order.get("line_items")):
                net = money_field(item, "total")
                tax = money_field(item, "total_tax")
                gross = net + tax
                if gross != ZERO:
                    rate_pct = compute_vat_pct(net, tax)
                    key = (SaleLineCategory.PRODUCT, rate_pct, is_export and rate_pct == ZERO)
                    order_buckets[key] += gross
            for ship in _as_dict_list(order.get("shipping_lines")):
                net = money_field(ship, "total")
                tax = money_field(ship, "total_tax")
                gross = net + tax
                if gross != ZERO:
                    rate_pct = compute_vat_pct(net, tax)
                    key = (SaleLineCategory.SHIPPING, rate_pct, is_export and rate_pct == ZERO)
                    order_buckets[key] += gross

            for ref_item in refunds_list:
                refund_id = str(ref_item.get("id") or "").strip()
                if not refund_id:
                    continue
                ext_id = f"woo_refund_{order_id}_{refund_id}"
                if ext_id in seen_refund_keys:
                    continue
                ref_ts = ref_item.get("date_created") or order.get("date_modified") or dt_str
                if not ref_ts:
                    continue
                refund_day = to_oslo_date(ref_ts)
                if since is not None and refund_day < since:
                    continue
                if until is not None and refund_day > until:
                    continue
                r_total = abs(money_field(ref_item, "total"))
                if r_total == ZERO:
                    continue

                sale_buckets: dict[tuple[SaleLineCategory, Decimal | None, bool], Decimal] = (
                    defaultdict(lambda: ZERO)
                )
                warnings: list[str] = []
                attributed = ZERO
                for rli in _as_dict_list(ref_item.get("line_items")):
                    r_net = abs(money_field(rli, "total"))
                    r_tax = abs(money_field(rli, "total_tax"))
                    r_gross = r_net + r_tax
                    if r_gross == ZERO:
                        continue
                    r_rate = compute_vat_pct(r_net, r_tax)
                    sale_buckets[
                        (SaleLineCategory.PRODUCT, r_rate, is_export and r_rate == ZERO)
                    ] -= r_gross
                    attributed += r_gross

                for rship in _as_dict_list(ref_item.get("shipping_lines")):
                    s_net = abs(money_field(rship, "total"))
                    s_tax = abs(money_field(rship, "total_tax"))
                    s_gross = s_net + s_tax
                    if s_gross == ZERO:
                        continue
                    s_rate = compute_vat_pct(s_net, s_tax)
                    sale_buckets[
                        (SaleLineCategory.SHIPPING, s_rate, is_export and s_rate == ZERO)
                    ] -= s_gross
                    attributed += s_gross

                unattributed = r_total - attributed
                if unattributed > ZERO:
                    order_total_gross = sum(order_buckets.values(), start=ZERO)
                    if order_buckets and unattributed == order_total_gross:
                        for key, amt in order_buckets.items():
                            sale_buckets[key] -= amt
                    elif len(order_buckets) == 1:
                        sole_key = next(iter(order_buckets))
                        sale_buckets[sole_key] -= unattributed
                    elif order_buckets:
                        sale_buckets[(SaleLineCategory.PRODUCT, None, False)] -= unattributed
                        warnings.append(
                            "Delvis refusjon på ordre med flere mva-satser mangler linjefordeling. "
                            "Bekreft riktig mva-kode før bokføring."
                        )
                    else:
                        sale_buckets[(SaleLineCategory.PRODUCT, None, False)] -= unattributed
                        warnings.append(
                            "Refusjon uten tilhørende salgsgrunnlag mangler mva-sats. "
                            "Bekreft riktig mva-kode før bokføring."
                        )
                elif unattributed < ZERO:
                    # Refunded total is smaller than summed refund lines (for
                    # example due to a restocking or handling fee). Add a
                    # balancing positive adjustment and flag for VAT review.
                    sale_buckets[(SaleLineCategory.PRODUCT, None, False)] -= unattributed
                    warnings.append(
                        "Refusjonsbeløpet er lavere enn summen av refunderte vare- og "
                        "fraktlinjer (for eksempel retur- eller håndteringsgebyr). "
                        "Kontroller mva-koden på differansen før bokføring."
                    )

                sales_lines = tuple(
                    CanonicalSaleLine(
                        gross_amount=amt,
                        vat_rate_pct=rate_pct,
                        is_export=is_exp,
                        category=cat,
                        description=(
                            f"WooCommerce refusjon ({rate_pct.normalize():f} % mva)"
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
                payment_lines = (
                    CanonicalPaymentLine(
                        method=method,
                        amount=-r_total,
                        description=f"WooCommerce refusjon {method} ({refund_day:%d.%m.%Y})",
                    ),
                )
                seen_refund_keys.add(ext_id)
                events.append(
                    CanonicalCommerceEvent(
                        external_event_id=ext_id,
                        kind=EventKind.DAILY_SALES,
                        provider=self.manifest.slug,
                        event_date=refund_day,
                        reference=f"WCR-{refund_id}"[:35],
                        description=(
                            f"WooCommerce refusjon #{refund_id} (ordre #{order_id}, "
                            f"{refund_day:%d.%m.%Y})"
                        )[:255],
                        currency=curr,
                        gross_sales=ZERO,
                        refunds=r_total,
                        fees=ZERO,
                        net_amount=-r_total,
                        transaction_count=1,
                        sales_lines=sales_lines,
                        fee_lines=(),
                        payment_lines=payment_lines,
                        warnings=tuple(warnings),
                        needs_review=bool(warnings) or curr != "NOK",
                        raw_metadata={
                            "store_url": store_url,
                            "order_id": order_id,
                            "refund_id": refund_id,
                            "latest_refund_date": refund_day.isoformat(),
                        },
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

        # Also query orders modified in [since, until] so refunds issued on older
        # already-booked orders are picked up cleanly.
        modified_orders: list[dict[str, Any]] = []
        for page in range(1, 11):
            m_status, m_body = await fetch_bounded_bytes(
                http_client,
                "GET",
                f"{base_url}/wp-json/wc/v3/orders",
                provider_name="WooCommerce",
                auth=(ck, cs),
                params={
                    "modified_after": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "modified_before": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "per_page": 100,
                    "page": page,
                    "status": "completed,processing,refunded",
                },
            )
            if m_status in {401, 403}:
                raise ConnectorAuthError("WooCommerce avviste API-nøklene")
            if m_status >= 400:
                raise ConnectorSyncError(f"WooCommerce oppdaterte ordrer ga HTTP {m_status}")
            m_batch = parse_decimal_json(m_body, provider_name="WooCommerce")
            if not isinstance(m_batch, list) or not m_batch:
                break
            modified_orders.extend(m_batch)
            if len(m_batch) < 100:
                break
            if page == 10:
                truncated = True

        merged_by_id: dict[str, dict[str, Any]] = {}
        anon_orders: list[dict[str, Any]] = []
        for order in [*all_orders, *modified_orders]:
            if not isinstance(order, dict):
                continue
            oid = str(order.get("id") or "").strip()
            if oid:
                merged_by_id[oid] = order
            else:
                anon_orders.append(order)
        combined_orders = [*merged_by_id.values(), *anon_orders]

        events = self._aggregate_orders(
            combined_orders, store_url=base_url, since=since, until=until
        )
        refund_events = self._extract_standalone_refund_events(
            combined_orders, store_url=base_url, since=since, until=until
        )
        combined = [*events, *refund_events]
        if truncated:
            trunc_warn = (
                "WooCommerce nådde grensen på 1 000 ordrer i en henting; "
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
            store_url = str(config.get("store_url") or "")
            order_events = self._aggregate_orders(
                [order],
                store_url=store_url,
                single_order_id=str(order["id"]).strip(),
            )
            refund_events = self._extract_standalone_refund_events([order], store_url=store_url)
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
            raise InvalidConnectorConfigError("ugyldig ordredata i WooCommerce webhook") from err
