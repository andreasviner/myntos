"""Stock valuation engine (weighted average & FIFO) and live 1460 inventory overview."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.lager.errors import WarehouseNotFoundError
from myntos.domain.lager.models import MovementKind, StockMovement, ValuationMethod
from myntos.domain.lager.service.types import (
    QTY_STEP,
    QTY_ZERO,
    StockLevelRow,
    StockOverview,
    ValuationResult,
    _is_valid_pg_int32,
)
from myntos.domain.lager.service.warehouses import list_item_settings, list_warehouses
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.produkter.models import Product


def _compute_valuation_entries(
    entries: Sequence[tuple[Decimal, Decimal, bool]],
    *,
    method: str,
    fallback_unit_cost: Decimal = ZERO,
) -> ValuationResult:
    """Compute valuation from ``(quantity_delta, unit_cost, explicit_zero_cost)`` entries.

    When ``explicit_zero_cost`` is ``True``, a ``0.00`` unit cost is honored as
    an intentional 0 kr valuation (such as a stocktake write-down to 0 kr or a
    warehouse transfer of written-down stock) rather than falling back to a
    historical unit cost or ``product.cost_price``.
    """
    if method == ValuationMethod.FIFO.value:
        layers: deque[list[Decimal]] = deque()
        on_hand = QTY_ZERO
        last_known_cost = fallback_unit_cost
        for delta, raw_cost, explicit_zero in entries:
            if delta > QTY_ZERO:
                effective_cost = raw_cost if (raw_cost > ZERO or explicit_zero) else last_known_cost
                if effective_cost > ZERO or explicit_zero:
                    last_known_cost = effective_cost
                if on_hand < QTY_ZERO:
                    # Cover prior negative deficit before adding remaining positive layer.
                    deficit = -on_hand
                    if delta <= deficit:
                        on_hand += delta
                        continue
                    remaining_in = delta - deficit
                    on_hand = remaining_in
                    layers.append([remaining_in, effective_cost])
                else:
                    on_hand += delta
                    layers.append([delta, effective_cost])
            elif delta < QTY_ZERO:
                to_issue = -delta
                on_hand += delta
                while to_issue > QTY_ZERO and layers:
                    layer_qty, layer_cost = layers[0]
                    last_known_cost = layer_cost
                    if layer_qty <= to_issue:
                        to_issue -= layer_qty
                        layers.popleft()
                    else:
                        layers[0][0] = layer_qty - to_issue
                        to_issue = QTY_ZERO
        if on_hand <= QTY_ZERO:
            return ValuationResult(
                on_hand_qty=on_hand.quantize(QTY_STEP, rounding=ROUND_HALF_UP),
                unit_cost=quantize_money(last_known_cost),
                inventory_value_nok=ZERO,
            )
        raw_total = sum((qty * cost for qty, cost in layers), ZERO)
        value_nok = quantize_money(raw_total)
        unit_cost = quantize_money(raw_total / on_hand)
        return ValuationResult(
            on_hand_qty=on_hand.quantize(QTY_STEP, rounding=ROUND_HALF_UP),
            unit_cost=unit_cost,
            inventory_value_nok=value_nok,
        )

    # Default: weighted average (vektet_snitt).
    on_hand = QTY_ZERO
    running_value = ZERO
    avg_cost = fallback_unit_cost
    for delta, raw_cost, explicit_zero in entries:
        if delta > QTY_ZERO:
            effective_cost = raw_cost if (raw_cost > ZERO or explicit_zero) else avg_cost
            if on_hand < QTY_ZERO:
                on_hand += delta
                if on_hand > QTY_ZERO:
                    running_value = on_hand * effective_cost
                    avg_cost = effective_cost
                else:
                    running_value = ZERO
            else:
                running_value += delta * effective_cost
                on_hand += delta
                if on_hand > QTY_ZERO:
                    avg_cost = running_value / on_hand
        elif delta < QTY_ZERO:
            issued = -delta
            on_hand += delta
            if on_hand <= QTY_ZERO:
                running_value = ZERO
            else:
                running_value = max(ZERO, running_value - issued * avg_cost)
    if on_hand <= QTY_ZERO:
        return ValuationResult(
            on_hand_qty=on_hand.quantize(QTY_STEP, rounding=ROUND_HALF_UP),
            unit_cost=quantize_money(avg_cost),
            inventory_value_nok=ZERO,
        )
    value_nok = quantize_money(running_value)
    unit_cost = quantize_money(running_value / on_hand)
    return ValuationResult(
        on_hand_qty=on_hand.quantize(QTY_STEP, rounding=ROUND_HALF_UP),
        unit_cost=unit_cost,
        inventory_value_nok=value_nok,
    )


_STOCKTAKE_REV_BATCH_PREFIX = "REV-VARETELLING-"


def _explicit_zero_indices(movs: Sequence[StockMovement]) -> set[int]:
    """Identify positive movements whose ``0.00`` unit cost is an explicit zero valuation.

    Honors 0 kr valuations on:
    - warehouse transfers (``overforing``) carrying a source 0 kr layer,
    - stocktake counts/write-downs (``telling``), both paired resets and
      single-row ``0.00`` entries when book quantity was ``<= 0``, and
    - stocktake reversals (``justering`` with ``REV-VARETELLING-*`` batch).
    """
    explicit_zero: set[int] = set()
    for idx, mov in enumerate(movs):
        if mov.quantity_delta <= QTY_ZERO or mov.unit_cost != ZERO:
            continue
        if mov.movement_kind in (MovementKind.OVERFORING.value, MovementKind.TELLING.value) or (
            mov.movement_kind == MovementKind.JUSTERING.value
            and (mov.batch_number or "").startswith(_STOCKTAKE_REV_BATCH_PREFIX)
        ):
            explicit_zero.add(idx)
    return explicit_zero


def fifo_popped_layers(
    movs: Sequence[StockMovement],
    *,
    issue_qty: Decimal,
    fallback_unit_cost: Decimal = ZERO,
) -> list[tuple[Decimal, Decimal]]:
    """Return ``[(qty, unit_cost), ...]`` layers popped by issuing ``issue_qty`` under FIFO.

    Consecutive popped slices with identical ``unit_cost`` are merged so a
    single-cost issue produces one entry while multi-layer issues preserve each
    layer's exact cost without averaging or rounding drift.
    """
    if issue_qty <= QTY_ZERO:
        return []
    explicit_zero = _explicit_zero_indices(movs)
    layers: deque[list[Decimal]] = deque()
    on_hand = QTY_ZERO
    last_known_cost = fallback_unit_cost
    for idx, mov in enumerate(movs):
        delta = mov.quantity_delta
        raw_cost = mov.unit_cost
        is_explicit_zero = idx in explicit_zero
        if delta > QTY_ZERO:
            effective_cost = raw_cost if (raw_cost > ZERO or is_explicit_zero) else last_known_cost
            if effective_cost > ZERO or is_explicit_zero:
                last_known_cost = effective_cost
            if on_hand < QTY_ZERO:
                deficit = -on_hand
                if delta <= deficit:
                    on_hand += delta
                    continue
                remaining_in = delta - deficit
                on_hand = remaining_in
                layers.append([remaining_in, effective_cost])
            else:
                on_hand += delta
                layers.append([delta, effective_cost])
        elif delta < QTY_ZERO:
            to_issue = -delta
            on_hand += delta
            while to_issue > QTY_ZERO and layers:
                layer_qty, layer_cost = layers[0]
                last_known_cost = layer_cost
                if layer_qty <= to_issue:
                    to_issue -= layer_qty
                    layers.popleft()
                else:
                    layers[0][0] = layer_qty - to_issue
                    to_issue = QTY_ZERO

    popped: list[tuple[Decimal, Decimal]] = []
    remaining = issue_qty
    while remaining > QTY_ZERO and layers:
        layer_qty, layer_cost = layers[0]
        take = min(layer_qty, remaining)
        cost_q = quantize_money(layer_cost)
        if popped and popped[-1][1] == cost_q:
            popped[-1] = (
                (popped[-1][0] + take).quantize(QTY_STEP, rounding=ROUND_HALF_UP),
                cost_q,
            )
        else:
            popped.append((take.quantize(QTY_STEP, rounding=ROUND_HALF_UP), cost_q))
        if layer_qty <= remaining:
            layers.popleft()
        else:
            layers[0][0] = layer_qty - take
        remaining -= take
    if remaining > QTY_ZERO:
        cost_q = quantize_money(last_known_cost)
        if popped and popped[-1][1] == cost_q:
            popped[-1] = (
                (popped[-1][0] + remaining).quantize(QTY_STEP, rounding=ROUND_HALF_UP),
                cost_q,
            )
        else:
            popped.append((remaining.quantize(QTY_STEP, rounding=ROUND_HALF_UP), cost_q))
    return popped


def valuation_from_movements(
    movs: Sequence[StockMovement],
    *,
    method: str,
    fallback_unit_cost: Decimal = ZERO,
) -> ValuationResult:
    """Compute stock valuation from ORM movements, honoring 0 kr write-downs and transfers."""
    explicit_zero_indices = _explicit_zero_indices(movs)
    return _compute_valuation_entries(
        [
            (m.quantity_delta, m.unit_cost, idx in explicit_zero_indices)
            for idx, m in enumerate(movs)
        ],
        method=method,
        fallback_unit_cost=fallback_unit_cost,
    )


async def get_stock_overview(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int | None = None,
    low_stock_only: bool = False,
) -> StockOverview:
    """Derive live stock balances, valuation, and reorder alerts from movements."""
    if warehouse_id is not None and not _is_valid_pg_int32(warehouse_id):
        raise WarehouseNotFoundError("finner ikke lagerstedet")
    warehouses = await list_warehouses(db, company=company)
    if warehouse_id is not None:
        if not any(w.id == warehouse_id for w in warehouses):
            raise WarehouseNotFoundError("finner ikke lagerstedet")
        wh_map = {w.id: w for w in warehouses if w.id == warehouse_id}
    else:
        wh_map = {w.id: w for w in warehouses}

    products = list(
        await db.scalars(
            select(Product).where(Product.company_id == company.id).order_by(Product.product_number)
        )
    )
    prod_map = {p.id: p for p in products}

    settings_rows = await list_item_settings(db, company=company)
    settings_by_product = {s.product_id: s for s in settings_rows}

    mov_query = select(StockMovement).where(StockMovement.company_id == company.id)
    if warehouse_id is not None:
        mov_query = mov_query.where(StockMovement.warehouse_id == warehouse_id)
    movements = list(
        await db.scalars(mov_query.order_by(StockMovement.moved_on.asc(), StockMovement.id.asc()))
    )

    grouped: dict[tuple[int, int], list[StockMovement]] = defaultdict(list)
    for mov in movements:
        grouped[(mov.warehouse_id, mov.product_id)].append(mov)

    # Include tracked products with settings on default warehouse even if 0 movements so
    # low-stock reorder alerts surface immediately when on-hand is 0 <= reorder_point.
    default_wh = next((w for w in wh_map.values() if w.is_default), None) or next(
        iter(wh_map.values()), None
    )
    if default_wh is not None:
        for prod_id, item_set in settings_by_product.items():
            if (
                item_set.track_stock
                and prod_id in prod_map
                and not any(p_id == prod_id for _, p_id in grouped)
            ):
                grouped[(default_wh.id, prod_id)] = []

    rows: list[StockLevelRow] = []
    for (wh_id, prod_id), movs in grouped.items():
        wh = wh_map.get(wh_id)
        prod = prod_map.get(prod_id)
        if wh is None or prod is None:
            continue
        prod_settings = settings_by_product.get(prod_id)
        track = prod_settings.track_stock if prod_settings is not None else True
        method = (
            prod_settings.valuation_method
            if prod_settings is not None
            else ValuationMethod.VEKTET_SNITT.value
        )
        reorder = prod_settings.reorder_point if prod_settings is not None else QTY_ZERO
        val = valuation_from_movements(
            movs,
            method=method,
            fallback_unit_cost=prod.cost_price or ZERO,
        )
        below_reorder = track and reorder > QTY_ZERO and val.on_hand_qty <= reorder
        last_date = movs[-1].moved_on if movs else None
        row = StockLevelRow(
            warehouse_id=wh.id,
            warehouse_code=wh.code,
            warehouse_name=wh.name,
            product_id=prod.id,
            product_number=prod.product_number,
            product_name=prod.name,
            unit=prod.unit,
            track_stock=track,
            valuation_method=method,
            on_hand_qty=val.on_hand_qty,
            reorder_point=reorder,
            below_reorder=below_reorder,
            unit_cost=val.unit_cost,
            inventory_value_nok=val.inventory_value_nok,
            barcode=prod_settings.barcode if prod_settings else None,
            sku_location=prod_settings.sku_location if prod_settings else None,
            last_moved_on=last_date,
        )
        rows.append(row)

    rows.sort(key=lambda r: (r.warehouse_code, r.product_number, r.product_id))
    total_value = quantize_money(sum((r.inventory_value_nok for r in rows), ZERO))
    low_count = sum(1 for r in rows if r.below_reorder)
    tracked_skus = len({r.product_id for r in rows if r.track_stock})
    visible_rows = [r for r in rows if r.below_reorder] if low_stock_only else rows

    return StockOverview(
        company_id=company.id,
        warehouse_count=len(warehouses),
        tracked_sku_count=tracked_skus,
        low_stock_count=low_count,
        total_inventory_value_nok=total_value,
        rows=visible_rows,
    )
