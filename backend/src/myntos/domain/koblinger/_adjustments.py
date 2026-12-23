"""Incremental delta computation for already-booked commerce events.

Extracted from :mod:`myntos.domain.koblinger.sync` to keep sync orchestration
concise while preserving deterministic adjustment numbering when earlier
adjustments were booked, ignored, or left in review.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

from myntos.domain.koblinger.canonical import (
    ZERO,
    CanonicalCommerceEvent,
    CanonicalFeeLine,
    CanonicalPaymentLine,
    CanonicalSaleLine,
    SaleLineCategory,
    deserialize_canonical_event,
)
from myntos.domain.koblinger.models import CommerceEvent

_ADJ_SEQ_RE = re.compile(r"__adj_(\d+)$")


def event_totals_differ(existing_row: CommerceEvent, canonical: CanonicalCommerceEvent) -> bool:
    """Return True when aggregate financial figures differ between stored and incoming events."""
    return (
        canonical.transaction_count != existing_row.transaction_count
        or canonical.gross_sales != existing_row.gross_sales
        or canonical.refunds != existing_row.refunds
        or canonical.fees != existing_row.fees
        or canonical.net_amount != existing_row.net_amount
    )


def _next_adjustment_seq(prior_adj_rows: list[CommerceEvent]) -> int:
    """Return a strictly fresh ``__adj_<N>`` sequence number across all prior statuses.

    Includes ``ignored`` and ``error`` rows so a subsequent refund after an ignored
    order-change adjustment never collides on ``uq_commerce_event_dedupe``.
    """
    max_seq = 0
    for row in prior_adj_rows:
        match = _ADJ_SEQ_RE.search(row.external_event_id)
        if match is not None:
            max_seq = max(max_seq, int(match.group(1)))
    return max(max_seq, len(prior_adj_rows)) + 1


def build_booked_event_adjustment(
    *,
    ext_id: str,
    existing_row: CommerceEvent,
    prior_adj_rows: list[CommerceEvent],
    canonical: CanonicalCommerceEvent,
) -> tuple[CanonicalCommerceEvent, CommerceEvent | None] | None:
    """Compute the unbooked delta when an already-booked event changes (e.g. a later refund).

    Both booked and explicitly ignored prior adjustments count toward the already
    accounted baseline so ignoring an earlier order change neither respawns that
    ignored delta on the next sync nor suppresses a subsequent refund (which gets
    a fresh ``__adj_<N>`` id and surfaces cleanly).

    Returns ``(adjustment_canonical, existing_unbooked_adj_row_or_None)``, or ``None``
    when the incoming payload adds no new financial change beyond accounted rows
    (or matches the latest unbooked adjustment row identically).
    """
    accounted_rows = [existing_row] + [
        adj
        for adj in prior_adj_rows
        if adj.status in {"booked", "ignored"} or adj.booked_voucher_id is not None
    ]
    unbooked_adjs = [
        adj
        for adj in prior_adj_rows
        if adj.booked_voucher_id is None and adj.status in {"pending", "needs_review"}
    ]

    booked_sales: dict[
        tuple[SaleLineCategory, Decimal | None, bool, str | None, str | None], Decimal
    ] = defaultdict(lambda: ZERO)
    booked_fees: dict[str | None, Decimal] = defaultdict(lambda: ZERO)
    booked_payments: dict[tuple[str, str | None], Decimal] = defaultdict(lambda: ZERO)
    booked_gross = ZERO
    booked_refunds = ZERO
    booked_fees_total = ZERO
    booked_net = ZERO
    booked_tx_count = 0

    for row in accounted_rows:
        ev = deserialize_canonical_event(row.canonical_payload)
        for sl in ev.sales_lines:
            s_key = (
                sl.category,
                sl.vat_rate_pct,
                sl.is_export,
                sl.suggested_tax_code,
                sl.income_account,
            )
            booked_sales[s_key] += sl.gross_amount
        for fl in ev.fee_lines:
            booked_fees[fl.fee_account] += fl.amount
        for pl in ev.payment_lines:
            booked_payments[(pl.method, pl.account_number)] += pl.amount
        booked_gross += ev.gross_sales
        booked_refunds += ev.refunds
        booked_fees_total += ev.fees
        booked_net += ev.net_amount
        booked_tx_count += ev.transaction_count

    incoming_sales: dict[
        tuple[SaleLineCategory, Decimal | None, bool, str | None, str | None], Decimal
    ] = defaultdict(lambda: ZERO)
    incoming_sales_desc: dict[
        tuple[SaleLineCategory, Decimal | None, bool, str | None, str | None], str
    ] = {}
    incoming_sales_review: dict[
        tuple[SaleLineCategory, Decimal | None, bool, str | None, str | None], bool
    ] = {}
    for sl in canonical.sales_lines:
        s_key = (
            sl.category,
            sl.vat_rate_pct,
            sl.is_export,
            sl.suggested_tax_code,
            sl.income_account,
        )
        incoming_sales[s_key] += sl.gross_amount
        incoming_sales_desc[s_key] = sl.description
        incoming_sales_review[s_key] = sl.tax_code_needs_review

    incoming_fees: dict[str | None, Decimal] = defaultdict(lambda: ZERO)
    incoming_fee_desc: dict[str | None, str] = {}
    for fl in canonical.fee_lines:
        incoming_fees[fl.fee_account] += fl.amount
        incoming_fee_desc[fl.fee_account] = fl.description

    incoming_payments: dict[tuple[str, str | None], Decimal] = defaultdict(lambda: ZERO)
    incoming_pay_desc: dict[tuple[str, str | None], str] = {}
    for pl in canonical.payment_lines:
        p_key = (pl.method, pl.account_number)
        incoming_payments[p_key] += pl.amount
        incoming_pay_desc[p_key] = pl.description

    delta_sales_lines: list[CanonicalSaleLine] = []
    for s_key in sorted(
        set(incoming_sales) | set(booked_sales),
        key=lambda k: (k[0].value, -(k[1] if k[1] is not None else Decimal("-1"))),
    ):
        diff = incoming_sales.get(s_key, ZERO) - booked_sales.get(s_key, ZERO)
        if diff == ZERO:
            continue
        cat, vat_pct, is_exp, sug_code, inc_acct = s_key
        desc = incoming_sales_desc.get(s_key) or (
            f"Justering {canonical.provider} ({vat_pct.normalize():f} % mva)"
            if vat_pct is not None
            else f"Justering {canonical.provider}"
        )
        delta_sales_lines.append(
            CanonicalSaleLine(
                gross_amount=diff,
                vat_rate_pct=vat_pct,
                suggested_tax_code=sug_code,
                tax_code_needs_review=incoming_sales_review.get(s_key, False),
                is_export=is_exp,
                income_account=inc_acct,
                description=desc,
                category=cat,
            )
        )

    delta_fee_lines: list[CanonicalFeeLine] = []
    for fee_acct in sorted(set(incoming_fees) | set(booked_fees), key=lambda x: x or ""):
        diff = incoming_fees.get(fee_acct, ZERO) - booked_fees.get(fee_acct, ZERO)
        if diff == ZERO:
            continue
        delta_fee_lines.append(
            CanonicalFeeLine(
                amount=diff,
                fee_account=fee_acct,
                description=(
                    incoming_fee_desc.get(fee_acct) or f"Gebyrjustering {canonical.provider}"
                ),
            )
        )

    delta_payment_lines: list[CanonicalPaymentLine] = []
    for p_key in sorted(
        set(incoming_payments) | set(booked_payments), key=lambda k: (k[0], k[1] or "")
    ):
        diff = incoming_payments.get(p_key, ZERO) - booked_payments.get(p_key, ZERO)
        if diff == ZERO:
            continue
        method, acct_num = p_key
        delta_payment_lines.append(
            CanonicalPaymentLine(
                method=method,
                amount=diff,
                account_number=acct_num,
                description=incoming_pay_desc.get(p_key) or f"Justering {method}",
            )
        )

    delta_gross = max(ZERO, canonical.gross_sales - booked_gross)
    delta_refunds = max(ZERO, canonical.refunds - booked_refunds)
    delta_fees_total = canonical.fees - booked_fees_total
    delta_net = canonical.net_amount - booked_net
    delta_tx_count = max(0, canonical.transaction_count - booked_tx_count)

    if (
        not delta_sales_lines
        and not delta_fee_lines
        and not delta_payment_lines
        and delta_gross == ZERO
        and delta_refunds == ZERO
        and delta_fees_total == ZERO
        and delta_net == ZERO
    ):
        return None

    adj_date = canonical.event_date
    raw_refund_date = canonical.raw_metadata.get("latest_refund_date")
    if delta_refunds > ZERO and isinstance(raw_refund_date, str):
        try:
            adj_date = date.fromisoformat(raw_refund_date[:10])
        except ValueError:
            adj_date = canonical.event_date

    target_row: CommerceEvent | None = unbooked_adjs[-1] if unbooked_adjs else None
    if target_row is not None:
        match = _ADJ_SEQ_RE.search(target_row.external_event_id)
        seq = int(match.group(1)) if match is not None else len(prior_adj_rows)
        adj_ext_id = target_row.external_event_id
    else:
        seq = _next_adjustment_seq(prior_adj_rows)
        adj_ext_id = f"{ext_id[:148]}__adj_{seq}"
    ref_base = (canonical.reference or ext_id)[:28]
    adj_ref = f"{ref_base}-K{seq}"[:35]
    if delta_refunds > ZERO and delta_gross == ZERO:
        adj_desc = f"Refusjon på bokført salg ({canonical.reference or ext_id})"[:255]
    else:
        adj_desc = f"Etterregistrert justering ({canonical.reference or ext_id})"[:255]

    adj_canonical = CanonicalCommerceEvent(
        external_event_id=adj_ext_id,
        kind=canonical.kind,
        provider=canonical.provider,
        event_date=adj_date,
        reference=adj_ref,
        description=adj_desc,
        currency=canonical.currency,
        gross_sales=delta_gross,
        refunds=delta_refunds,
        fees=delta_fees_total,
        net_amount=delta_net,
        transaction_count=delta_tx_count,
        sales_lines=tuple(delta_sales_lines),
        fee_lines=tuple(delta_fee_lines),
        payment_lines=tuple(delta_payment_lines),
        warnings=canonical.warnings,
        needs_review=canonical.needs_review,
        raw_metadata={
            **dict(canonical.raw_metadata),
            "adjustment_for": ext_id,
            "adjustment_seq": seq,
        },
    )
    if target_row is not None and not event_totals_differ(target_row, adj_canonical):
        return None
    return adj_canonical, target_row
