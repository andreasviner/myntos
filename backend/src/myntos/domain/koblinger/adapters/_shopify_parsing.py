"""Pure Shopify order, refund, discount, and pagination-header parsing helpers.

Extracted from :mod:`myntos.domain.koblinger.adapters.shopify` to keep the
adapter module concise and separate stateless payload translation from HTTP
transport and OAuth flows.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

from myntos.core.clock import oslo_today
from myntos.domain.koblinger.adapters.base import to_oslo_date
from myntos.domain.koblinger.canonical import (
    ZERO,
    CanonicalCommerceEvent,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    EventKind,
    SaleLineCategory,
    quantize_money,
)
from myntos.domain.koblinger.errors import ConnectorSyncError

PAID_FINANCIAL_STATUSES: frozenset[str] = frozenset({"paid", "partially_refunded", "refunded"})
_LINK_PART_RE = re.compile(r"<([^>]+)>\s*;\s*([^<]*)")
_REL_NEXT_RE = re.compile(r'\brel\s*=\s*"?next"?(?:\s*;|\s*,|\s*$)', re.IGNORECASE)


def shopify_gateway_method(gateway: str) -> str:
    """Map a Shopify payment gateway string to a canonical Myntos payment method."""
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


def safe_decimal(raw: Any, default: str = "0") -> Decimal:
    """Parse a finite Decimal from a Shopify payload field or raise ValueError."""
    if raw is None or isinstance(raw, bool):
        return Decimal(default)
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except InvalidOperation as err:
        raise ValueError(f"ugyldig tallverdi: {raw!r}") from err
    if not dec.is_finite():
        raise ValueError(f"ugyldig tallverdi: {raw!r}")
    return dec


def shopify_rate_pct(tax_lines: list[dict[str, Any]]) -> Decimal:
    """Sum Shopify tax_lines rates (0.25 -> 25.00 %) into a quantized percentage."""
    if not tax_lines:
        return Decimal("0")
    total_rate = sum(
        (safe_decimal(tl.get("rate"), "0") * Decimal("100") for tl in tax_lines),
        start=Decimal("0"),
    )
    return total_rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def line_item_discount(item: dict[str, Any]) -> Decimal:
    """Return total discount allocated to a Shopify line item.

    Modern Shopify REST Admin API writes discount code and automatic-discount
    distributions into ``discount_allocations`` while leaving the legacy
    ``total_discount`` field at ``"0.00"``. Sum ``discount_allocations`` when
    present and fall back to ``total_discount`` when absent or empty.
    """
    allocations = item.get("discount_allocations")
    if isinstance(allocations, list) and allocations:
        total = ZERO
        for alloc in allocations:
            if not isinstance(alloc, dict):
                continue
            raw_amt = alloc.get("amount")
            if raw_amt is None:
                amount_set = alloc.get("amount_set")
                shop_money = amount_set.get("shop_money") if isinstance(amount_set, dict) else None
                if isinstance(shop_money, dict):
                    raw_amt = shop_money.get("amount")
            if raw_amt is not None:
                total += quantize_money(str(raw_amt))
        return total
    return quantize_money(str(item.get("total_discount") or "0.00"))


def order_is_paid_sale(order: dict[str, Any]) -> bool:
    """Return True when a Shopify order represents an actual captured sale.

    Test orders and uncaptured/voided cancelled orders are skipped. Orders that
    were paid and later cancelled + refunded remain true here so their original
    gross day total stays immutable while refunds post as standalone events.
    """
    if order.get("test"):
        return False
    fin_status = str(order.get("financial_status") or "").strip().lower()
    if fin_status:
        return fin_status in PAID_FINANCIAL_STATUSES
    return not bool(order.get("cancelled_at"))


def extract_shopify_next_url(
    link_header: str | None,
    *,
    expected_domain: str,
    expected_path: str,
) -> str | None:
    """Extract and strictly validate a ``Link: <...>; rel="next"`` pagination URL.

    Enforces exact HTTPS scheme, shop domain, default port, and API path so an
    external header can never redirect outbound requests to another host or path.
    """
    if not link_header:
        return None
    for match in _LINK_PART_RE.finditer(link_header):
        raw_candidate = match.group(1)
        params_part = match.group(2)
        if not _REL_NEXT_RE.search(params_part):
            continue
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_candidate):
            raise ConnectorSyncError("Shopify returnerte en ugyldig pagineringslenke")
        url_candidate = raw_candidate.strip()
        if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url_candidate):
            raise ConnectorSyncError("Shopify returnerte en ugyldig pagineringslenke")
        parsed = urlparse(url_candidate)
        if (
            parsed.scheme != "https"
            or (parsed.hostname or "").lower() != expected_domain.lower()
            or parsed.port is not None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path != expected_path
        ):
            raise ConnectorSyncError("Shopify returnerte en ugyldig pagineringslenke")
        return url_candidate
    return None


def aggregate_orders_by_day(
    orders: list[dict[str, Any]],
    *,
    shop_domain: str,
    provider_slug: str = "shopify",
    single_order_id: str | None = None,
    since: date | None = None,
    until: date | None = None,
    extra_days: set[date] | None = None,
) -> list[CanonicalCommerceEvent]:
    """Group paid Shopify orders into canonical daily or single-order sales events."""
    allowed_extra = extra_days or set()
    by_day: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for order in orders:
        if not order_is_paid_sale(order):
            continue
        created = order.get("processed_at") or order.get("created_at")
        if not created:
            continue
        trading_day = to_oslo_date(created)
        if trading_day not in allowed_extra:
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

            for item in order.get("line_items") or []:
                qty = safe_decimal(item.get("quantity"), "1")
                price = quantize_money(str(item.get("price") or "0.00"))
                discount = line_item_discount(item)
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
                rate_pct = Decimal("0") if is_gc else shopify_rate_pct(tax_lines)
                sale_buckets[(category, rate_pct, is_export and rate_pct == ZERO)] += gross
                gross_sales += gross

            for ship in order.get("shipping_lines") or []:
                raw_ship = (
                    ship.get("discounted_price")
                    if ship.get("discounted_price") is not None
                    else ship.get("price")
                )
                ship_price = quantize_money(str(raw_ship if raw_ship is not None else "0.00"))
                ship_tax_lines = ship.get("tax_lines") or []
                ship_tax = sum(
                    (quantize_money(str(tl.get("price", "0.00"))) for tl in ship_tax_lines),
                    start=ZERO,
                )
                ship_gross = ship_price if taxes_included else (ship_price + ship_tax)
                if ship_gross == ZERO:
                    continue
                rate_pct = shopify_rate_pct(ship_tax_lines)
                sale_buckets[
                    (SaleLineCategory.SHIPPING, rate_pct, is_export and rate_pct == ZERO)
                ] += ship_gross
                gross_sales += ship_gross

            # Payments reflect gross/original order amount; every refund is emitted
            # once as its own standalone refund event keyed by refund_id so refunds
            # near order creation are never double-booked across overlapping windows.
            order_total = quantize_money(str(order.get("total_price", "0.00")))
            gateways = order.get("payment_gateway_names") or ["shopify_payments"]
            method = shopify_gateway_method(str(gateways[0]))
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
                provider=provider_slug,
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
                warnings=tuple(warnings),
                needs_review=bool(warnings) or currency != "NOK",
                raw_metadata=meta,
            )
        )
    return events


def build_refund_event(
    *,
    shop_domain: str,
    refund: dict[str, Any],
    order: dict[str, Any] | None = None,
    provider_slug: str = "shopify",
) -> CanonicalCommerceEvent | None:
    """Build a standalone balanced negative event for a Shopify refund."""
    refund_id = str(refund.get("id") or "").strip()
    if not refund_id:
        return None
    refund_ts = refund.get("created_at") or (order.get("updated_at") if order else None)
    refund_day = to_oslo_date(refund_ts) if refund_ts else oslo_today()
    ship_country = str(
        (((order or {}).get("shipping_address") or {}).get("country_code"))
        or (((order or {}).get("billing_address") or {}).get("country_code"))
        or "NO"
    ).upper()
    is_export = ship_country != "NO"
    currency = str(
        (order.get("currency") if order else None)
        or next(
            (t.get("currency") for t in (refund.get("transactions") or []) if t.get("currency")),
            None,
        )
        or "NOK"
    ).upper()

    sale_buckets: dict[tuple[SaleLineCategory, Decimal | None, bool], Decimal] = defaultdict(
        lambda: ZERO
    )
    warnings: list[str] = []
    refund_total = ZERO

    for rli in refund.get("refund_line_items") or []:
        sub = quantize_money(str(rli.get("subtotal", "0.00")))
        r_tax = quantize_money(str(rli.get("total_tax", "0.00")))
        r_gross = sub + r_tax
        if r_gross == ZERO:
            continue
        orig_item = rli.get("line_item") or {}
        is_gc = bool(orig_item.get("gift_card"))
        category = SaleLineCategory.GIFT_CARD if is_gc else SaleLineCategory.PRODUCT
        rate_pct = Decimal("0") if is_gc else shopify_rate_pct(orig_item.get("tax_lines") or [])
        sale_buckets[(category, rate_pct, is_export and rate_pct == ZERO)] -= r_gross
        refund_total += r_gross

    for adj in refund.get("order_adjustments") or []:
        kind = str(adj.get("kind") or "").lower()
        if kind != "shipping_refund":
            continue
        adj_amt = abs(quantize_money(str(adj.get("amount", "0.00"))))
        adj_tax = abs(quantize_money(str(adj.get("tax_amount", "0.00"))))
        adj_gross = adj_amt + adj_tax
        if adj_gross == ZERO:
            continue
        rate_pct = Decimal("0")
        if adj_amt > ZERO and adj_tax > ZERO:
            rate_pct = ((adj_tax / adj_amt) * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        sale_buckets[(SaleLineCategory.SHIPPING, rate_pct, is_export and rate_pct == ZERO)] -= (
            adj_gross
        )
        refund_total += adj_gross

    if refund_total == ZERO:
        tx_sum = sum(
            (
                abs(quantize_money(str(t.get("amount", "0.00"))))
                for t in (refund.get("transactions") or [])
                if str(t.get("status") or "success").lower() == "success"
            ),
            start=ZERO,
        )
        if tx_sum == ZERO:
            return None
        refund_total = tx_sum
        order_rates = (
            {shopify_rate_pct(li.get("tax_lines") or []) for li in (order.get("line_items") or [])}
            if order
            else set()
        )
        if len(order_rates) == 1:
            only_rate = next(iter(order_rates))
            sale_buckets[
                (SaleLineCategory.PRODUCT, only_rate, is_export and only_rate == ZERO)
            ] -= refund_total
        else:
            sale_buckets[(SaleLineCategory.PRODUCT, None, False)] -= refund_total
            warnings.append(
                "Refusjonen mangler linjefordeling for mva. Kontroller mva-koden før bokføring."
            )

    tx_gateways = [
        str(t.get("gateway")) for t in (refund.get("transactions") or []) if t.get("gateway")
    ]
    default_gateways = (order or {}).get("payment_gateway_names") or ["shopify_payments"]
    gateways = tx_gateways or default_gateways
    method = shopify_gateway_method(str(gateways[0]))
    order_id = str(refund.get("order_id") or (order.get("id") if order else "") or "").strip()

    sales_lines = tuple(
        CanonicalSaleLine(
            gross_amount=amt,
            vat_rate_pct=rate_pct,
            is_export=is_exp,
            category=cat,
            description=(
                f"Shopify refusjon ({rate_pct.normalize():f} % mva)"
                if rate_pct is not None
                else "Shopify refusjon (ukjent mva-sats)"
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
            amount=-refund_total,
            description=f"Shopify refusjon {method} ({refund_day:%d.%m.%Y})",
        ),
    )
    return CanonicalCommerceEvent(
        external_event_id=f"shopify_refund_{shop_domain}_{refund_id}",
        kind=EventKind.DAILY_SALES,
        provider=provider_slug,
        event_date=refund_day,
        reference=f"SHR-{refund_id}"[:35],
        description=(
            f"Shopify refusjon #{refund_id} (ordre #{order_id}, {refund_day:%d.%m.%Y})"
            if order_id
            else f"Shopify refusjon #{refund_id} ({refund_day:%d.%m.%Y})"
        )[:255],
        currency=currency,
        gross_sales=ZERO,
        refunds=refund_total,
        fees=ZERO,
        net_amount=-refund_total,
        transaction_count=1,
        sales_lines=sales_lines,
        fee_lines=(),
        payment_lines=payment_lines,
        warnings=tuple(warnings),
        needs_review=bool(warnings) or currency != "NOK",
        raw_metadata={
            "shop_domain": shop_domain,
            "refund_id": refund_id,
            "order_id": order_id or None,
            "latest_refund_date": refund_day.isoformat(),
        },
    )


def extract_standalone_refund_events(
    orders: list[dict[str, Any]],
    *,
    shop_domain: str,
    provider_slug: str = "shopify",
    since: date | None = None,
    until: date | None = None,
) -> list[CanonicalCommerceEvent]:
    """Emit standalone refund events for refunds in ``[since, until]`` on any non-test order.

    Cancelled orders are NOT skipped here: when a previously paid/booked order
    is cancelled and refunded, its refund event must still be emitted and booked.
    """
    events: list[CanonicalCommerceEvent] = []
    seen_refund_ids: set[str] = set()
    for order in orders:
        if order.get("test"):
            continue
        for refund in order.get("refunds") or []:
            rid = str(refund.get("id") or "").strip()
            if not rid or rid in seen_refund_ids:
                continue
            refund_ts = (
                refund.get("created_at")
                or order.get("updated_at")
                or order.get("processed_at")
                or order.get("created_at")
            )
            if not refund_ts:
                continue
            r_day = to_oslo_date(refund_ts)
            if since is not None and r_day < since:
                continue
            if until is not None and r_day > until:
                continue
            ev = build_refund_event(
                shop_domain=shop_domain,
                refund=refund,
                order=order,
                provider_slug=provider_slug,
            )
            if ev is not None:
                seen_refund_ids.add(rid)
                events.append(ev)
    return events
