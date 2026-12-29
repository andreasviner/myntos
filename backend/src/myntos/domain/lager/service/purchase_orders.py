"""Purchase orders (Innkjøpsordre) CRUD, status transitions, and goods receipt."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.lager.errors import (
    InvalidLagerDataError,
    PurchaseOrderNotFoundError,
    PurchaseOrderStateError,
)
from myntos.domain.lager.models import (
    VALID_PO_STATUSES,
    MovementKind,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderStatus,
    StockMovement,
)
from myntos.domain.lager.service.types import (
    QTY_STEP,
    QTY_ZERO,
    UNSET,
    GoodsReceiptLineInput,
    PurchaseOrderLineInput,
    _check_date,
    _check_extended_money,
    _check_money,
    _check_qty,
    _check_user_batch_number,
    _clean_text,
    _is_valid_pg_int32,
    _UnsetType,
)
from myntos.domain.lager.service.warehouses import (
    _get_po_loaded,
    _get_product,
    _get_supplier,
    _get_warehouse,
    _lock_open_company,
)
from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.produkter.models import Product

_MAX_PO_NUMBER_RETRIES: Final[int] = 5


def _is_po_number_collision(error: IntegrityError) -> bool:
    raw = str(getattr(error, "orig", error)).lower()
    return "uq_lager_po_company_number" in raw or (
        "po_number" in raw and ("unique" in raw or "duplicate" in raw)
    )


def _clone_po_lines(lines: Sequence[PurchaseOrderLine]) -> list[PurchaseOrderLine]:
    cloned: list[PurchaseOrderLine] = []
    for ln in lines:
        copy = PurchaseOrderLine(
            company_id=ln.company_id,
            line_no=ln.line_no,
            product_id=ln.product_id,
            description=ln.description,
            ordered_qty=ln.ordered_qty,
            received_qty=ln.received_qty,
            unit_price=ln.unit_price,
            tax_code=ln.tax_code,
        )
        copy.product = ln.product
        cloned.append(copy)
    return cloned


async def _next_po_number(db: AsyncSession, company_id: int) -> int:
    highest = await db.scalar(
        select(func.max(PurchaseOrder.po_number)).where(PurchaseOrder.company_id == company_id)
    )
    return int(highest or 0) + 1


async def list_purchase_orders(
    db: AsyncSession,
    *,
    company: Company,
    status_filter: str | None = None,
    supplier_id: int | None = None,
) -> list[PurchaseOrder]:
    """List purchase orders belonging to ``company``."""
    query = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.product),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.warehouse),
        )
        .where(PurchaseOrder.company_id == company.id)
    )
    if status_filter is not None:
        if status_filter not in VALID_PO_STATUSES:
            raise InvalidLagerDataError(f"ukjent innkjøpsordrestatus {status_filter!r}")
        query = query.where(PurchaseOrder.status == status_filter)
    if supplier_id is not None:
        if not _is_valid_pg_int32(supplier_id):
            return []
        query = query.where(PurchaseOrder.supplier_id == supplier_id)
    rows = await db.scalars(query.order_by(PurchaseOrder.po_number.desc(), PurchaseOrder.id.desc()))
    return list(rows)


async def get_purchase_order(db: AsyncSession, *, company: Company, po_id: int) -> PurchaseOrder:
    """Fetch one purchase order strictly scoped to ``company``."""
    return await _get_po_loaded(db, company=company, po_id=po_id)


async def _build_po_lines(
    db: AsyncSession,
    *,
    company: Company,
    raw_lines: Sequence[PurchaseOrderLineInput],
) -> list[PurchaseOrderLine]:
    if not raw_lines:
        raise InvalidLagerDataError("en innkjøpsordre må ha minst en varelinje")
    built: list[PurchaseOrderLine] = []
    running_total = ZERO
    for idx, item in enumerate(raw_lines, start=1):
        desc = item.description.strip()
        if not desc:
            raise InvalidLagerDataError(f"linje {idx} mangler beskrivelse")
        qty = _check_qty(item.ordered_qty, field=f"Bestilt antall på linje {idx}")
        price = _check_money(item.unit_price, field=f"Enhetspris på linje {idx}")
        line_total = _check_extended_money(qty, price)
        running_total = quantize_money(running_total + line_total)
        if running_total > _MAX_MONEY_AMOUNT:
            raise InvalidLagerDataError("beløpet er for stort")
        product: Product | None = None
        if item.product_id is not None:
            product = await _get_product(db, company=company, product_id=item.product_id)
        tax_code = item.tax_code.strip() or "1"
        line = PurchaseOrderLine(
            company_id=company.id,
            line_no=idx,
            product_id=product.id if product is not None else None,
            description=desc[:500],
            ordered_qty=qty,
            received_qty=QTY_ZERO,
            unit_price=price,
            tax_code=tax_code[:16],
        )
        line.product = product
        built.append(line)
    return built


async def create_purchase_order(
    db: AsyncSession,
    *,
    company: Company,
    supplier_id: int,
    warehouse_id: int,
    order_date: date,
    lines: Sequence[PurchaseOrderLineInput],
    expected_date: date | None = None,
    currency: str = "NOK",
    notes: str | None = None,
    created_by_user_id: int | None = None,
) -> PurchaseOrder:
    """Create a draft purchase order (innkjøpsordre)."""
    _check_date(order_date)
    if expected_date is not None:
        _check_date(expected_date)
    # Serialize against concurrent delete_warehouse / PO numbering / closure per company.
    company_id = await _lock_open_company(db, company)
    supplier = await _get_supplier(db, company=company, supplier_id=supplier_id)
    warehouse = await _get_warehouse(
        db, company=company, warehouse_id=warehouse_id, populate_existing=True
    )
    if expected_date is not None and expected_date < order_date:
        raise InvalidLagerDataError("forventet leveringsdato kan ikke være før ordredato")
    cleaned_currency = currency.strip().upper() or "NOK"
    if len(cleaned_currency) != 3 or not (
        cleaned_currency.isascii() and cleaned_currency.isalpha()
    ):
        raise InvalidLagerDataError("valuta må være en 3-bokstavers ISO-kode, for eksempel NOK")

    po_lines = await _build_po_lines(db, company=company, raw_lines=lines)
    cleaned_notes = _clean_text(notes, max_len=2000)

    for attempt in range(_MAX_PO_NUMBER_RETRIES):
        po_number = await _next_po_number(db, company_id)
        po = PurchaseOrder(
            company_id=company_id,
            po_number=po_number,
            supplier_id=supplier.id,
            warehouse_id=warehouse.id,
            status=PurchaseOrderStatus.UTKAST.value,
            order_date=order_date,
            expected_date=expected_date,
            currency=cleaned_currency,
            notes=cleaned_notes,
            created_by_user_id=created_by_user_id,
            lines=po_lines if attempt == 0 else _clone_po_lines(po_lines),
        )
        po.supplier = supplier
        po.warehouse = warehouse
        try:
            async with db.begin_nested():
                db.add(po)
                await db.flush()
            return po
        except IntegrityError as error:
            if not _is_po_number_collision(error) or attempt == _MAX_PO_NUMBER_RETRIES - 1:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


async def update_purchase_order(
    db: AsyncSession,
    *,
    company: Company,
    po_id: int,
    supplier_id: int | _UnsetType = UNSET,
    warehouse_id: int | _UnsetType = UNSET,
    order_date: date | _UnsetType = UNSET,
    expected_date: date | _UnsetType | None = UNSET,
    currency: str | _UnsetType = UNSET,
    notes: str | _UnsetType | None = UNSET,
    lines: Sequence[PurchaseOrderLineInput] | _UnsetType = UNSET,
) -> PurchaseOrder:
    """Update a purchase order while it is still in status ``utkast``."""
    if not _is_valid_pg_int32(po_id):
        raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")
    await _lock_open_company(db, company)
    await db.execute(
        select(PurchaseOrder.id)
        .where(PurchaseOrder.id == po_id, PurchaseOrder.company_id == company.id)
        .with_for_update(key_share=True)
    )
    po = await _get_po_loaded(db, company=company, po_id=po_id, populate_existing=True)
    if po.status != PurchaseOrderStatus.UTKAST.value:
        raise PurchaseOrderStateError("bare innkjøpsordrer i status «utkast» kan redigeres")
    if not isinstance(supplier_id, _UnsetType):
        supplier = await _get_supplier(db, company=company, supplier_id=supplier_id)
        po.supplier_id = supplier.id
        po.supplier = supplier
    if not isinstance(warehouse_id, _UnsetType):
        warehouse = await _get_warehouse(
            db, company=company, warehouse_id=warehouse_id, populate_existing=True
        )
        po.warehouse_id = warehouse.id
        po.warehouse = warehouse
    if not isinstance(order_date, _UnsetType):
        po.order_date = _check_date(order_date)
    if not isinstance(expected_date, _UnsetType):
        po.expected_date = _check_date(expected_date) if expected_date is not None else None
    if po.expected_date is not None and po.expected_date < po.order_date:
        raise InvalidLagerDataError("forventet leveringsdato kan ikke være før ordredato")
    if not isinstance(currency, _UnsetType):
        cleaned_currency = currency.strip().upper()
        if len(cleaned_currency) != 3 or not (
            cleaned_currency.isascii() and cleaned_currency.isalpha()
        ):
            raise InvalidLagerDataError("valuta må være en 3-bokstavers ISO-kode")
        po.currency = cleaned_currency
    if not isinstance(notes, _UnsetType):
        po.notes = _clean_text(notes, max_len=2000)
    if not isinstance(lines, _UnsetType):
        new_lines = await _build_po_lines(db, company=company, raw_lines=lines)
        po.lines.clear()
        await db.flush()
        po.lines.extend(new_lines)
    await db.flush()
    return po


async def update_purchase_order_status(
    db: AsyncSession, *, company: Company, po_id: int, new_status: str
) -> PurchaseOrder:
    """Transition purchase order status (e.g. ``utkast`` -> ``sendt``, or ``kansellert``)."""
    if not _is_valid_pg_int32(po_id):
        raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")
    await _lock_open_company(db, company)
    await db.execute(
        select(PurchaseOrder.id)
        .where(PurchaseOrder.id == po_id, PurchaseOrder.company_id == company.id)
        .with_for_update(key_share=True)
    )
    po = await _get_po_loaded(db, company=company, po_id=po_id, populate_existing=True)
    if new_status == PurchaseOrderStatus.SENDT.value:
        if po.status != PurchaseOrderStatus.UTKAST.value:
            raise PurchaseOrderStateError("bare et utkast kan markeres som sendt")
        po.status = PurchaseOrderStatus.SENDT.value
    elif new_status == PurchaseOrderStatus.KANSELLERT.value:
        if po.status in (
            PurchaseOrderStatus.DELVIS_MOTTATT.value,
            PurchaseOrderStatus.MOTTATT.value,
            PurchaseOrderStatus.KANSELLERT.value,
        ):
            raise PurchaseOrderStateError(
                "en innkjøpsordre som allerede har varemottak eller er kansellert, "
                "kan ikke kanselleres"
            )
        po.status = PurchaseOrderStatus.KANSELLERT.value
    else:
        raise InvalidLagerDataError(
            "gyldige statusendringer er «sendt» eller «kansellert» (bruk varemottak for «mottatt»)"
        )
    await db.flush()
    return po


async def receive_purchase_order(
    db: AsyncSession,
    *,
    company: Company,
    po_id: int,
    received_on: date,
    lines: Sequence[GoodsReceiptLineInput],
    reference: str | None = None,
    batch_number: str | None = None,
    created_by_user_id: int | None = None,
) -> tuple[PurchaseOrder, list[StockMovement]]:
    """Record goods receipt (varemottak) for a purchase order and create ``mottak`` movements."""
    if not _is_valid_pg_int32(po_id):
        raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")
    _check_date(received_on)
    # Serialize inventory writers per company (Company -> PurchaseOrder) using
    # FOR NO KEY UPDATE so concurrent goods receipt cannot race with
    # perform_stocktake / transfer_stock or deadlock child FK inserts.
    await _lock_open_company(db, company)
    await db.execute(
        select(PurchaseOrder.id)
        .where(PurchaseOrder.id == po_id, PurchaseOrder.company_id == company.id)
        .with_for_update(key_share=True)
    )
    po = await _get_po_loaded(db, company=company, po_id=po_id, populate_existing=True)
    if po.status in (PurchaseOrderStatus.MOTTATT.value, PurchaseOrderStatus.KANSELLERT.value):
        raise PurchaseOrderStateError(
            "kan ikke registrere varemottak på en innkjøpsordre som er mottatt eller kansellert"
        )
    if not lines:
        raise InvalidLagerDataError("oppgi minst en linje for varemottak")

    line_by_id = {ln.id: ln for ln in po.lines}
    ref_text = _clean_text(reference, max_len=120) or f"IO-{po.po_number}"
    cleaned_batch = _check_user_batch_number(batch_number)

    # Validate every receipt line up front (including cumulative qty when the
    # same PO line appears twice) before mutating any ORM row.
    planned_receipts: list[tuple[PurchaseOrderLine, Decimal, Decimal]] = []
    pending_received_by_line: dict[int, Decimal] = {ln.id: ln.received_qty for ln in po.lines}
    for item in lines:
        po_line = line_by_id.get(item.line_id)
        if po_line is None:
            raise InvalidLagerDataError(f"linje {item.line_id} tilhører ikke denne innkjøpsordren")
        qty = _check_qty(item.receive_qty, field="Mottatt antall")
        remaining = po_line.ordered_qty - pending_received_by_line[po_line.id]
        if qty > remaining:
            raise InvalidLagerDataError(
                f"mottatt antall ({qty}) overstiger gjenstående bestilt antall "
                f"({remaining}) på linje {po_line.line_no}"
            )
        if item.unit_cost is None and (po.currency or "NOK").upper() != "NOK":
            raise InvalidLagerDataError(
                f"innkjøpsordren er i {po.currency}, så enhetskost i NOK må oppgis ved varemottak"
            )
        unit_cost = (
            _check_money(item.unit_cost, field="Enhetskost")
            if item.unit_cost is not None
            else po_line.unit_price
        )
        _check_extended_money(qty, unit_cost)
        next_received = (pending_received_by_line[po_line.id] + qty).quantize(
            QTY_STEP, rounding=ROUND_HALF_UP
        )
        pending_received_by_line[po_line.id] = next_received
        planned_receipts.append((po_line, qty, unit_cost))

    created_movements: list[StockMovement] = []
    for po_line, qty, unit_cost in planned_receipts:
        po_line.received_qty = (po_line.received_qty + qty).quantize(
            QTY_STEP, rounding=ROUND_HALF_UP
        )

        if po_line.product_id is not None:
            mov = StockMovement(
                company_id=company.id,
                warehouse_id=po.warehouse_id,
                product_id=po_line.product_id,
                movement_kind=MovementKind.MOTTAK.value,
                quantity_delta=qty,
                unit_cost=unit_cost,
                reference=ref_text,
                purchase_order_id=po.id,
                batch_number=cleaned_batch,
                moved_on=received_on,
                created_by_user_id=created_by_user_id,
            )
            db.add(mov)
            mov.warehouse = po.warehouse
            if po_line.product is not None:
                mov.product = po_line.product
            created_movements.append(mov)

    all_received = all(ln.received_qty >= ln.ordered_qty for ln in po.lines)
    po.status = (
        PurchaseOrderStatus.MOTTATT.value
        if all_received
        else PurchaseOrderStatus.DELVIS_MOTTATT.value
    )
    await db.flush()
    return po, created_movements
