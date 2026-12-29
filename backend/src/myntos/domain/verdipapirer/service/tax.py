"""Pure tax-calculation (fritaksmetoden), formue DTO, and FIFO cost-basis helpers."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, localcontext

from myntos.domain.verdipapirer.models import (
    FormueValuation,
    OwnedSecurity,
    SecurityEventType,
    SecurityTransaction,
)

from ._common import (
    _CENT,
    _QTY_QUANT,
    _ZERO_QTY,
    FRITAKSMETODEN_THREE_PERCENT,
    ZERO,
    CostMethod,
    FormueEntry,
    FritaksmetodenSummary,
)


def _loaded_active_transactions(sec: OwnedSecurity) -> list[SecurityTransaction]:
    """Return unreversed transactions if loaded on ``sec``, never triggering lazy IO."""
    raw = sec.__dict__.get("transactions")
    if not raw:
        return []
    return [tx for tx in raw if tx.reversal_transaction_pk is None]


def summarize_fritaksmetoden(
    securities: Sequence[OwnedSecurity], *, year: int
) -> FritaksmetodenSummary:
    """Compute AS fritaksmetoden permanent differences for ``year`` (skatteloven § 2-38).

    For securities that carry dated, unreversed :class:`SecurityTransaction` rows,
    dividends and realized gains/losses are summed strictly from events dated in
    ``year`` (avoiding multi-year double-counting). For legacy manually-entered
    securities without transactions, the flat summary fields on ``OwnedSecurity``
    continue to apply unchanged.
    """
    dividends = ZERO
    gains = ZERO
    losses = ZERO
    count = 0
    for sec in securities:
        if not sec.fritaksmetoden_eligible:
            continue

        active_txs = _loaded_active_transactions(sec)
        if active_txs:
            has_in_year = False
            for tx in active_txs:
                if tx.event_date.year != year:
                    continue
                if tx.event_type == SecurityEventType.UTBYTTE.value and tx.gross_amount > ZERO:
                    dividends += tx.gross_amount
                    has_in_year = True
                elif tx.event_type == SecurityEventType.SALG.value:
                    if tx.realized_gain_loss > ZERO:
                        gains += tx.realized_gain_loss
                        has_in_year = True
                    elif tx.realized_gain_loss < ZERO:
                        losses += -tx.realized_gain_loss
                        has_in_year = True
            acquired_after_year = sec.acquired_on is not None and sec.acquired_on.year > year
            still_held_in_year = not acquired_after_year and (
                sec.disposed_on is None or sec.disposed_on.year >= year
            )
            post_year_qty_delta = sum(
                (
                    tx.quantity if tx.event_type == SecurityEventType.KJOP.value else -tx.quantity
                    for tx in active_txs
                    if tx.event_date.year > year
                    and tx.event_type
                    in (SecurityEventType.KJOP.value, SecurityEventType.SALG.value)
                ),
                _ZERO_QTY,
            )
            as_of_year_qty = sec.quantity - post_year_qty_delta
            if has_in_year or (still_held_in_year and as_of_year_qty > _ZERO_QTY):
                count += 1
            continue

        if sec.acquired_on is not None and sec.acquired_on.year > year:
            continue

        if sec.disposed_on is not None and sec.disposed_on.year < year:
            continue

        realized_in_year = (sec.disposed_on is not None and sec.disposed_on.year == year) or (
            sec.disposed_on is None and sec.realized_gain_loss != ZERO
        )
        has_legacy_activity = (
            sec.quantity > _ZERO_QTY
            or sec.dividends_received > ZERO
            or (realized_in_year and sec.realized_gain_loss != ZERO)
            or (sec.disposed_on is not None and sec.disposed_on.year == year)
        )
        if not has_legacy_activity:
            continue

        count += 1
        if sec.dividends_received > ZERO:
            dividends += sec.dividends_received
        if realized_in_year:
            if sec.realized_gain_loss > ZERO:
                gains += sec.realized_gain_loss
            elif sec.realized_gain_loss < ZERO:
                losses += -sec.realized_gain_loss

    three_pct = (dividends * FRITAKSMETODEN_THREE_PERCENT).quantize(_CENT, rounding=ROUND_HALF_UP)
    return FritaksmetodenSummary(
        exempt_dividends=dividends.quantize(_CENT),
        taxable_three_percent=three_pct,
        exempt_realized_gain=gains.quantize(_CENT),
        non_deductible_realized_loss=losses.quantize(_CENT),
        security_count=count,
    )


def to_formue_entries(valuations: Sequence[FormueValuation]) -> tuple[FormueEntry, ...]:
    """Convert ORM formue valuations into pure DTOs for skattemelding builders."""
    return tuple(
        FormueEntry(
            asset_kind=v.asset_kind,
            label=v.label,
            book_value=v.book_value,
            formue_value=v.formue_value,
            kommune_nr=v.kommune_nr,
            gnr_bnr=v.gnr_bnr,
        )
        for v in valuations
    )


def compute_sale_cost_basis(
    *,
    current_quantity: Decimal,
    current_acquisition_cost: Decimal,
    sold_quantity: Decimal,
    active_transactions: Sequence[SecurityTransaction],
    cost_method: CostMethod = "fifo",
) -> Decimal:
    """Compute exact cost basis (inngangsverdi) released by selling ``sold_quantity`` units.

    - A full disposal (``sold_quantity == current_quantity``) always releases the
      exact remaining ``current_acquisition_cost`` so zero rounding dust remains.
    - Under ``"fifo"`` (skatteloven § 10-36), reconstructs the opening lot (if any
      shares existed before the recorded buy transactions) followed by chronological
      unreversed ``kjop`` lots, consumes prior unreversed ``salg`` lots in FIFO
      order, and then consumes ``sold_quantity`` from the earliest remaining lots.
    - Under ``"snitt"`` (or if lot replay cannot account for the balance), uses
      exact proportional weighted average cost.
    """
    if sold_quantity >= current_quantity:
        return current_acquisition_cost.quantize(_CENT)
    if current_quantity <= _ZERO_QTY or current_acquisition_cost <= ZERO:
        return ZERO

    if cost_method == "fifo":
        buys = [
            tx
            for tx in active_transactions
            if tx.event_type == SecurityEventType.KJOP.value and tx.quantity > _ZERO_QTY
        ]
        sells = [
            tx
            for tx in active_transactions
            if tx.event_type == SecurityEventType.SALG.value and tx.quantity > _ZERO_QTY
        ]
        if buys:
            total_bought_qty = sum((tx.quantity for tx in buys), _ZERO_QTY)
            total_bought_cost = sum((tx.cost_basis_delta for tx in buys), ZERO)
            total_sold_qty = sum((tx.quantity for tx in sells), _ZERO_QTY)
            total_sold_cost = sum((-tx.cost_basis_delta for tx in sells), ZERO)

            opening_qty = (current_quantity + total_sold_qty - total_bought_qty).quantize(
                _QTY_QUANT
            )
            opening_cost = (
                current_acquisition_cost + total_sold_cost - total_bought_cost
            ).quantize(_CENT)
            if (
                opening_qty >= _ZERO_QTY
                and opening_cost >= ZERO
                and not (opening_qty == _ZERO_QTY and opening_cost > ZERO)
            ):
                lots: deque[list[Decimal]] = deque()
                if opening_qty > _ZERO_QTY:
                    lots.append([opening_qty, opening_cost])

                # Replay buys and prior sells chronologically so re-entry buys
                # after a full exit or out-of-order backdated buys are handled
                # faithfully, and verify the replayed lots reconcile exactly to
                # current_quantity / current_acquisition_cost (falling back to
                # weighted average when prior sales used "snitt" or diverged).
                timeline = sorted(
                    [*buys, *sells],
                    key=lambda t: (
                        t.event_date,
                        0 if t.event_type == SecurityEventType.KJOP.value else 1,
                        t.id,
                    ),
                )
                replay_ok = True
                for tx in timeline:
                    if tx.event_type == SecurityEventType.KJOP.value:
                        lots.append([tx.quantity, tx.cost_basis_delta])
                    else:
                        prior_to_consume = tx.quantity
                        while prior_to_consume > _ZERO_QTY and lots:
                            lot = lots[0]
                            take = min(lot[0], prior_to_consume)
                            if take == lot[0]:
                                lots.popleft()
                            else:
                                with localcontext() as ctx:
                                    ctx.prec = 38
                                    portion = (lot[1] * take / lot[0]).quantize(
                                        _CENT, rounding=ROUND_HALF_UP
                                    )
                                lot[0] -= take
                                lot[1] -= portion
                            prior_to_consume -= take
                        if prior_to_consume > _ZERO_QTY:
                            replay_ok = False
                            break

                replayed_qty = sum((lot[0] for lot in lots), _ZERO_QTY).quantize(_QTY_QUANT)
                replayed_cost = sum((lot[1] for lot in lots), ZERO).quantize(_CENT)
                if (
                    replay_ok
                    and replayed_qty == current_quantity.quantize(_QTY_QUANT)
                    and replayed_cost == current_acquisition_cost.quantize(_CENT)
                ):
                    # Now consume sold_quantity from the oldest remaining lots.
                    to_consume = sold_quantity
                    consumed_cost = ZERO
                    for lot in lots:
                        if to_consume <= _ZERO_QTY:
                            break
                        if lot[0] <= _ZERO_QTY:
                            continue
                        take = min(lot[0], to_consume)
                        if take == lot[0]:
                            consumed_cost += lot[1]
                        else:
                            with localcontext() as ctx:
                                ctx.prec = 38
                                consumed_cost += (lot[1] * take / lot[0]).quantize(
                                    _CENT, rounding=ROUND_HALF_UP
                                )
                        to_consume -= take
                    if to_consume <= _ZERO_QTY:
                        return min(
                            max(consumed_cost.quantize(_CENT), ZERO),
                            current_acquisition_cost.quantize(_CENT),
                        )

    with localcontext() as ctx:
        ctx.prec = 38
        avg = (current_acquisition_cost * sold_quantity / current_quantity).quantize(
            _CENT, rounding=ROUND_HALF_UP
        )
    return min(max(avg, ZERO), current_acquisition_cost.quantize(_CENT))
