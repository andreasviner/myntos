"""Stock movements and atomic warehouse-to-warehouse transfers."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.models import SalesDocument
from myntos.domain.lager.errors import (
    InsufficientStockError,
    InvalidLagerDataError,
    PurchaseOrderNotFoundError,
)
from myntos.domain.lager.models import (
    VALID_MOVEMENT_KINDS,
    MovementKind,
    PurchaseOrder,
    StockItemSettings,
    StockMovement,
    ValuationMethod,
)
from myntos.domain.lager.service.types import (
    QTY_STEP,
    QTY_ZERO,
    _check_date,
    _check_extended_money,
    _check_money,
    _check_qty,
    _check_user_batch_number,
    _clean_text,
    _is_valid_pg_int32,
)
from myntos.domain.lager.service.valuation import fifo_popped_layers, valuation_from_movements
from myntos.domain.lager.service.warehouses import (
    _get_product,
    _get_warehouse,
    _lock_open_company,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money


async def list_movements(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int | None = None,
    product_id: int | None = None,
    movement_kind: str | None = None,
    limit: int = 200,
) -> list[StockMovement]:
    """List stock movements for ``company`` ordered newest first."""
    query = (
        select(StockMovement)
        .options(selectinload(StockMovement.warehouse), selectinload(StockMovement.product))
        .where(StockMovement.company_id == company.id)
    )
    if warehouse_id is not None:
        if not _is_valid_pg_int32(warehouse_id):
            return []
        query = query.where(StockMovement.warehouse_id == warehouse_id)
    if product_id is not None:
        if not _is_valid_pg_int32(product_id):
            return []
        query = query.where(StockMovement.product_id == product_id)
    if movement_kind is not None:
        if movement_kind not in VALID_MOVEMENT_KINDS:
            raise InvalidLagerDataError(f"ukjent bevegelsestype {movement_kind!r}")
        query = query.where(StockMovement.movement_kind == movement_kind)
    rows = await db.scalars(
        query.order_by(StockMovement.moved_on.desc(), StockMovement.id.desc()).limit(
            max(1, min(limit, 500))
        )
    )
    return list(rows)


async def record_movement(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    product_id: int,
    movement_kind: str,
    quantity_delta: Decimal,
    unit_cost: Decimal = ZERO,
    moved_on: date,
    reference: str | None = None,
    purchase_order_id: int | None = None,
    sales_document_id: int | None = None,
    batch_number: str | None = None,
    created_by_user_id: int | None = None,
) -> StockMovement:
    """Record an immutable stock movement row."""
    if movement_kind not in VALID_MOVEMENT_KINDS:
        raise InvalidLagerDataError(f"ukjent bevegelsestype {movement_kind!r}")
    _check_date(moved_on)
    await _lock_open_company(db, company)
    warehouse = await _get_warehouse(
        db, company=company, warehouse_id=warehouse_id, populate_existing=True
    )
    product = await _get_product(db, company=company, product_id=product_id)

    delta = _check_qty(
        quantity_delta, field="Antallsendring", allow_zero=False, allow_negative=True
    )
    if movement_kind == MovementKind.MOTTAK.value and delta <= QTY_ZERO:
        raise InvalidLagerDataError("varemottak må ha positiv antallsendring (> 0)")
    if movement_kind in (MovementKind.UTTAK.value, MovementKind.SALG.value) and delta >= QTY_ZERO:
        raise InvalidLagerDataError("uttak og salg må registreres med negativ antallsendring (< 0)")
    cost = _check_money(unit_cost, field="Enhetskost")
    _check_extended_money(delta, cost)
    cleaned_batch = _check_user_batch_number(batch_number)

    if purchase_order_id is not None:
        if not _is_valid_pg_int32(purchase_order_id):
            raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")
        po_exists = await db.scalar(
            select(PurchaseOrder.id).where(
                PurchaseOrder.id == purchase_order_id, PurchaseOrder.company_id == company.id
            )
        )
        if po_exists is None:
            raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")

    if sales_document_id is not None:
        if not _is_valid_pg_int32(sales_document_id):
            raise InvalidLagerDataError("finner ikke salgsdokumentet i dette selskapet")
        sd_exists = await db.scalar(
            select(SalesDocument.id).where(
                SalesDocument.id == sales_document_id, SalesDocument.company_id == company.id
            )
        )
        if sd_exists is None:
            raise InvalidLagerDataError("finner ikke salgsdokumentet i dette selskapet")

    movement = StockMovement(
        company_id=company.id,
        warehouse_id=warehouse.id,
        product_id=product.id,
        movement_kind=movement_kind,
        quantity_delta=delta,
        unit_cost=cost,
        reference=_clean_text(reference, max_len=120),
        purchase_order_id=purchase_order_id,
        sales_document_id=sales_document_id,
        batch_number=cleaned_batch,
        moved_on=moved_on,
        created_by_user_id=created_by_user_id,
    )
    db.add(movement)
    await db.flush()
    movement.warehouse = warehouse
    movement.product = product
    return movement


async def transfer_stock(
    db: AsyncSession,
    *,
    company: Company,
    from_warehouse_id: int,
    to_warehouse_id: int,
    product_id: int,
    quantity: Decimal,
    moved_on: date,
    reference: str | None = None,
    batch_number: str | None = None,
    created_by_user_id: int | None = None,
) -> tuple[StockMovement, list[StockMovement]]:
    """Transfer stock atomically between two warehouses of ``company``.

    Returns ``(outgoing_movement, incoming_movements)`` where
    ``incoming_movements`` preserves every popped FIFO layer on the destination
    warehouse (1 row for weighted average or single-layer FIFO, N rows in FIFO
    order when spanning multiple cost layers).
    """
    if from_warehouse_id == to_warehouse_id:
        raise InvalidLagerDataError("fra-lager og til-lager kan ikke være det samme lagerstedet")
    _check_date(moved_on)
    # Lock open company FOR NO KEY UPDATE (key_share=True) before reading source stock
    # balance to prevent concurrent transfers from overdrawing the source
    # warehouse or colliding with stocktakes without deadlocking child FK inserts.
    await _lock_open_company(db, company)
    src = await _get_warehouse(
        db, company=company, warehouse_id=from_warehouse_id, populate_existing=True
    )
    dst = await _get_warehouse(
        db, company=company, warehouse_id=to_warehouse_id, populate_existing=True
    )
    product = await _get_product(db, company=company, product_id=product_id)
    qty = _check_qty(quantity, field="Antall")

    # Compute source balance and cost strictly as of moved_on so backdated
    # transfers cannot borrow from future receipts or inflate historical stocktakes,
    # and verify that subsequent dates on src never dip below zero.
    all_src_movs = list(
        await db.scalars(
            select(StockMovement)
            .where(
                StockMovement.company_id == company.id,
                StockMovement.warehouse_id == src.id,
                StockMovement.product_id == product.id,
            )
            .order_by(StockMovement.moved_on.asc(), StockMovement.id.asc())
            .execution_options(populate_existing=True)
        )
    )
    src_movs = [m for m in all_src_movs if m.moved_on <= moved_on]
    later_movs = [m for m in all_src_movs if m.moved_on > moved_on]
    settings = await db.scalar(
        select(StockItemSettings)
        .where(
            StockItemSettings.company_id == company.id,
            StockItemSettings.product_id == product.id,
        )
        .execution_options(populate_existing=True)
    )
    method = settings.valuation_method if settings else ValuationMethod.VEKTET_SNITT.value
    val = valuation_from_movements(
        src_movs,
        method=method,
        fallback_unit_cost=product.cost_price or ZERO,
    )
    if val.on_hand_qty < qty:
        raise InsufficientStockError(
            f"ikke nok beholdning på {src.name} "
            f"(på lager: {val.on_hand_qty}, forsøkt overført: {qty})"
        )
    if later_movs:
        running = val.on_hand_qty
        min_after = running
        for later in later_movs:
            running += later.quantity_delta
            if running < min_after:
                min_after = running
        if min_after < qty:
            available = max(QTY_ZERO, min_after).quantize(QTY_STEP, rounding=ROUND_HALF_UP)
            raise InsufficientStockError(
                f"ikke nok beholdning på {src.name} etter {moved_on.isoformat()} "
                f"(tilgjengelig uten negativ fremtidig beholdning: {available}, "
                f"forsøkt overført: {qty})"
            )

    ref_text = _clean_text(reference, max_len=120) or f"Overføring {src.code} -> {dst.code}"
    cleaned_batch = _check_user_batch_number(batch_number)

    if method == ValuationMethod.FIFO.value:
        # Preserve exact popped FIFO layers on the destination warehouse so
        # transferring oldest layers out of src never inflates or destroys total
        # inventory value relative to GL 1460.
        popped_layers = fifo_popped_layers(
            src_movs,
            issue_qty=qty,
            fallback_unit_cost=product.cost_price or ZERO,
        )
        popped_total = sum(
            (layer_qty * layer_cost for layer_qty, layer_cost in popped_layers), ZERO
        )
        out_unit_cost = quantize_money(popped_total / qty)
        in_specs = popped_layers
    else:
        out_unit_cost = val.unit_cost
        in_specs = [(qty, val.unit_cost)]

    out_mov = StockMovement(
        company_id=company.id,
        warehouse_id=src.id,
        product_id=product.id,
        movement_kind=MovementKind.OVERFORING.value,
        quantity_delta=-qty,
        unit_cost=out_unit_cost,
        reference=ref_text,
        batch_number=cleaned_batch,
        moved_on=moved_on,
        created_by_user_id=created_by_user_id,
    )
    in_movs = [
        StockMovement(
            company_id=company.id,
            warehouse_id=dst.id,
            product_id=product.id,
            movement_kind=MovementKind.OVERFORING.value,
            quantity_delta=layer_qty,
            unit_cost=layer_cost,
            reference=ref_text,
            batch_number=cleaned_batch,
            moved_on=moved_on,
            created_by_user_id=created_by_user_id,
        )
        for layer_qty, layer_cost in in_specs
    ]
    db.add_all([out_mov, *in_movs])
    await db.flush()
    out_mov.warehouse = src
    out_mov.product = product
    for in_mov in in_movs:
        in_mov.warehouse = dst
        in_mov.product = product
    return out_mov, in_movs
