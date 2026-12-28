"""Stock movements and atomic warehouse-to-warehouse transfers."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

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
from myntos.domain.lager.service.types import QTY_ZERO, _check_money, _check_qty, _clean_text
from myntos.domain.lager.service.valuation import valuation_from_movements
from myntos.domain.lager.service.warehouses import _get_product, _get_warehouse
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO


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
        query = query.where(StockMovement.warehouse_id == warehouse_id)
    if product_id is not None:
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
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
    product = await _get_product(db, company=company, product_id=product_id)

    delta = _check_qty(
        quantity_delta, field="Antallsendring", allow_zero=False, allow_negative=True
    )
    if movement_kind == MovementKind.MOTTAK.value and delta <= QTY_ZERO:
        raise InvalidLagerDataError("varemottak må ha positiv antallsendring (> 0)")
    if movement_kind in (MovementKind.UTTAK.value, MovementKind.SALG.value) and delta >= QTY_ZERO:
        raise InvalidLagerDataError("uttak og salg må registreres med negativ antallsendring (< 0)")
    cost = _check_money(unit_cost, field="Enhetskost")

    if purchase_order_id is not None:
        po_exists = await db.scalar(
            select(PurchaseOrder.id).where(
                PurchaseOrder.id == purchase_order_id, PurchaseOrder.company_id == company.id
            )
        )
        if po_exists is None:
            raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")

    if sales_document_id is not None:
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
        batch_number=_clean_text(batch_number, max_len=64),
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
) -> tuple[StockMovement, StockMovement]:
    """Transfer stock atomically between two warehouses of ``company``."""
    if from_warehouse_id == to_warehouse_id:
        raise InvalidLagerDataError("fra-lager og til-lager kan ikke være det samme lagerstedet")
    # Lock company before reading source stock balance to prevent concurrent
    # transfers from overdrawing the source warehouse or colliding with stocktakes.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    src = await _get_warehouse(db, company=company, warehouse_id=from_warehouse_id)
    dst = await _get_warehouse(db, company=company, warehouse_id=to_warehouse_id)
    product = await _get_product(db, company=company, product_id=product_id)
    qty = _check_qty(quantity, field="Antall")

    # Compute live balance and cost at source warehouse.
    src_movs = list(
        await db.scalars(
            select(StockMovement)
            .where(
                StockMovement.company_id == company.id,
                StockMovement.warehouse_id == src.id,
                StockMovement.product_id == product.id,
            )
            .order_by(StockMovement.moved_on.asc(), StockMovement.id.asc())
        )
    )
    settings = await db.scalar(
        select(StockItemSettings).where(
            StockItemSettings.company_id == company.id,
            StockItemSettings.product_id == product.id,
        )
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

    ref_text = _clean_text(reference, max_len=120) or f"Overføring {src.code} -> {dst.code}"
    cleaned_batch = _clean_text(batch_number, max_len=64)

    out_mov = StockMovement(
        company_id=company.id,
        warehouse_id=src.id,
        product_id=product.id,
        movement_kind=MovementKind.OVERFORING.value,
        quantity_delta=-qty,
        unit_cost=val.unit_cost,
        reference=ref_text,
        batch_number=cleaned_batch,
        moved_on=moved_on,
        created_by_user_id=created_by_user_id,
    )
    in_mov = StockMovement(
        company_id=company.id,
        warehouse_id=dst.id,
        product_id=product.id,
        movement_kind=MovementKind.OVERFORING.value,
        quantity_delta=qty,
        unit_cost=val.unit_cost,
        reference=ref_text,
        batch_number=cleaned_batch,
        moved_on=moved_on,
        created_by_user_id=created_by_user_id,
    )
    db.add_all([out_mov, in_mov])
    await db.flush()
    out_mov.warehouse = src
    out_mov.product = product
    in_mov.warehouse = dst
    in_mov.product = product
    return out_mov, in_mov
