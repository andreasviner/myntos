"""Domain service for inventory, purchasing, and logistics (lager og logistikk).

Nothing here commits; the HTTP request owns the database transaction so
warehouses, goods receipts, movements, and stocktaking vouchers persist
atomically.

**Accounting rules:**

- Live stock quantities per ``(warehouse, product)`` are strictly derived from
  :class:`StockMovement` rows, never stored as a drift-prone balance column.
- Inventory valuation supports both **weighted average** (``vektet_snitt``)
  and **FIFO** (``fifo``) per regnskapsloven § 5-5, computing exact ``Decimal``
  balances corresponding to NS 4102 ``1460 Varelager``.
- Stocktaking (``varetelling``) computes variance against book stock, records
  ``telling`` stock movements for every non-zero quantity difference, and
  optionally posts a balanced VAT-free voucher between ``1460 Varelager`` and
  ``4300 Innkjøp av varer for videresalg`` in the ``LAGER`` journal after
  enforcing financial year and monthly period locks via
  :func:`myntos.domain.ledger.service.ensure_financial_year`.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.lager import po_pdf
from myntos.domain.lager.errors import (
    DuplicateWarehouseError,
    InsufficientStockError,
    InvalidLagerDataError,
    PurchaseOrderNotFoundError,
    PurchaseOrderStateError,
    WarehouseInUseError,
    WarehouseNotFoundError,
)
from myntos.domain.lager.models import (
    VALID_MOVEMENT_KINDS,
    VALID_PO_STATUSES,
    VALID_VALUATION_METHODS,
    MovementKind,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseOrderStatus,
    StockItemSettings,
    StockMovement,
    ValuationMethod,
    Warehouse,
)
from myntos.domain.ledger import kontoplan, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import InactiveAccountError, PartyNotFoundError
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    Journal,
    Party,
    PartyType,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.produkter.errors import ProductNotFoundError
from myntos.domain.produkter.models import Product

QTY_STEP = Decimal("0.001")
QTY_ZERO = Decimal("0.000")

INVENTORY_ASSET_ACCOUNT: Final[str] = "1460"
INVENTORY_ASSET_DESCRIPTION: Final[str] = "Varelager"
INVENTORY_CHANGE_ACCOUNT: Final[str] = "4300"
INVENTORY_CHANGE_DESCRIPTION: Final[str] = "Innkjøp av varer for videresalg"

LAGER_JOURNAL_ID: Final[str] = "LAGER"
LAGER_JOURNAL_DESCRIPTION: Final[str] = "Lager og varetelling"
LAGER_JOURNAL_TYPE: Final[str] = "lager"
STOCKTAKE_VOUCHER_TYPE: Final[str] = "varetelling"


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()


# --- Value objects -------------------------------------------------------------------


@dataclass(frozen=True)
class ValuationResult:
    """Computed live stock quantity, average unit cost, and total NOK valuation."""

    on_hand_qty: Decimal
    unit_cost: Decimal
    inventory_value_nok: Decimal


@dataclass(frozen=True)
class StockLevelRow:
    """One live stock position for a ``(warehouse, product)`` pair."""

    warehouse_id: int
    warehouse_code: str
    warehouse_name: str
    product_id: int
    product_number: str
    product_name: str
    unit: str
    track_stock: bool
    valuation_method: str
    on_hand_qty: Decimal
    reorder_point: Decimal
    below_reorder: bool
    unit_cost: Decimal
    inventory_value_nok: Decimal
    barcode: str | None
    sku_location: str | None
    last_moved_on: date | None


@dataclass(frozen=True)
class StockOverview:
    """Company-wide (or single-warehouse) live inventory and 1460 valuation summary."""

    company_id: int
    warehouse_count: int
    tracked_sku_count: int
    low_stock_count: int
    total_inventory_value_nok: Decimal
    rows: list[StockLevelRow]


@dataclass(frozen=True)
class PurchaseOrderLineInput:
    """Input for creating or updating one purchase order line."""

    description: str
    ordered_qty: Decimal
    unit_price: Decimal
    product_id: int | None = None
    tax_code: str = "1"


@dataclass(frozen=True)
class GoodsReceiptLineInput:
    """Input for receiving goods against one purchase order line."""

    line_id: int
    receive_qty: Decimal
    unit_cost: Decimal | None = None


@dataclass(frozen=True)
class StocktakeItemInput:
    """One physically counted item in a stocktake (varetelling)."""

    product_id: int
    counted_qty: Decimal
    unit_cost_override: Decimal | None = None


@dataclass(frozen=True)
class StocktakeLineResult:
    """Variance and valuation result for one counted product."""

    product_id: int
    product_number: str
    product_name: str
    unit: str
    book_qty: Decimal
    counted_qty: Decimal
    variance_qty: Decimal
    unit_cost: Decimal
    book_value_nok: Decimal
    counted_value_nok: Decimal
    variance_value_nok: Decimal
    movement_id: int | None


@dataclass(frozen=True)
class StocktakeResult:
    """Full result of a stocktake (varetelling), including optional 1460/4300 voucher."""

    company_id: int
    warehouse_id: int
    warehouse_name: str
    counted_on: date
    reference: str
    lines: list[StocktakeLineResult]
    total_book_value_nok: Decimal
    total_counted_value_nok: Decimal
    total_variance_value_nok: Decimal
    posted_to_ledger: bool
    voucher_id: int | None
    voucher_no: str | None
    journal_id: str | None


# --- Pure decimal validation & valuation engine --------------------------------------


def _check_qty(
    value: Decimal, *, field: str, allow_zero: bool = False, allow_negative: bool = False
) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidLagerDataError(f"{field} må være et gyldig tall")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -3:
        raise InvalidLagerDataError(f"{field} kan ha maks tre desimaler")
    quantized = value.quantize(QTY_STEP, rounding=ROUND_HALF_UP)
    if not allow_negative and quantized < QTY_ZERO:
        raise InvalidLagerDataError(f"{field} kan ikke være negativt")
    if not allow_zero and quantized == QTY_ZERO:
        raise InvalidLagerDataError(f"{field} kan ikke være 0")
    return quantized


def _check_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidLagerDataError(f"{field} må være et gyldig beløp")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise InvalidLagerDataError(f"{field} kan ha maks to desimaler (øre)")
    quantized = quantize_money(value)
    if quantized < ZERO:
        raise InvalidLagerDataError(f"{field} kan ikke være negativt")
    return quantized


def _clean_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise InvalidLagerDataError(f"teksten kan være maks {max_len} tegn")
    return cleaned


def compute_stock_valuation(
    movements: Sequence[tuple[Decimal, Decimal]],
    *,
    method: str,
    fallback_unit_cost: Decimal = ZERO,
) -> ValuationResult:
    """Compute exact Decimal stock qty, unit cost, and NOK value from ordered movements.

    ``movements`` must be ordered chronologically as ``(quantity_delta, unit_cost)``
    pairs. Supports Norwegian regnskapsloven § 5-5 methods ``vektet_snitt`` and
    ``fifo``.
    """
    if method == ValuationMethod.FIFO.value:
        layers: deque[list[Decimal]] = deque()
        on_hand = QTY_ZERO
        last_known_cost = fallback_unit_cost
        for delta, raw_cost in movements:
            if delta > QTY_ZERO:
                effective_cost = raw_cost if raw_cost > ZERO else last_known_cost
                if effective_cost > ZERO:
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
                    last_known_cost = layer_cost if layer_cost > ZERO else last_known_cost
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
    for delta, raw_cost in movements:
        if delta > QTY_ZERO:
            effective_cost = raw_cost if raw_cost > ZERO else avg_cost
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


# --- Internal company-scoped lookups -------------------------------------------------


async def _get_warehouse(db: AsyncSession, *, company: Company, warehouse_id: int) -> Warehouse:
    wh = await db.scalar(
        select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.company_id == company.id)
    )
    if wh is None:
        raise WarehouseNotFoundError("finner ikke lagerstedet")
    return wh


async def _get_product(db: AsyncSession, *, company: Company, product_id: int) -> Product:
    product = await db.scalar(
        select(Product).where(Product.id == product_id, Product.company_id == company.id)
    )
    if product is None:
        raise ProductNotFoundError("finner ikke produktet")
    return product


async def _get_supplier(db: AsyncSession, *, company: Company, supplier_id: int) -> Party:
    party = await db.scalar(
        select(Party).where(Party.id == supplier_id, Party.company_id == company.id)
    )
    if party is None:
        raise PartyNotFoundError("finner ikke leverandøren")
    if party.party_type is not PartyType.LEVERANDOR:
        raise InvalidLagerDataError("innkjøpsordrer må opprettes mot en leverandør, ikke en kunde")
    return party


async def _get_po_loaded(db: AsyncSession, *, company: Company, po_id: int) -> PurchaseOrder:
    po = await db.scalar(
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.product),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.warehouse),
        )
        .where(PurchaseOrder.id == po_id, PurchaseOrder.company_id == company.id)
    )
    if po is None:
        raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")
    return po


async def _ensure_lager_journal(db: AsyncSession, company: Company) -> Journal:
    journal = await db.scalar(
        select(Journal).where(
            Journal.company_id == company.id, Journal.journal_id == LAGER_JOURNAL_ID
        )
    )
    if journal is None:
        journal = Journal(
            company_id=company.id,
            journal_id=LAGER_JOURNAL_ID,
            description=LAGER_JOURNAL_DESCRIPTION,
            journal_type=LAGER_JOURNAL_TYPE,
        )
        db.add(journal)
        await db.flush()
    return journal


async def _ensure_inventory_account(
    db: AsyncSession,
    *,
    company: Company,
    number: str,
    description: str,
    account_type: AccountType,
    created_by_user_id: int | None,
) -> Account:
    account = await db.scalar(
        select(Account).where(Account.company_id == company.id, Account.account_number == number)
    )
    if account is None:
        account = await kontoplan.create_account(
            db,
            company=company,
            number=number,
            description=description,
            account_type=account_type,
            created_by_user_id=created_by_user_id,
        )
    elif not account.is_active:
        raise InactiveAccountError(
            f"konto {number} ({account.description}) er deaktivert. "
            "Aktiver den i kontoplanen før bokføring."
        )
    return account


# --- Warehouses CRUD -----------------------------------------------------------------


async def list_warehouses(
    db: AsyncSession, *, company: Company, active_only: bool = False
) -> list[Warehouse]:
    """List warehouses belonging to ``company``."""
    query = select(Warehouse).where(Warehouse.company_id == company.id)
    if active_only:
        query = query.where(Warehouse.active.is_(True))
    rows = await db.scalars(
        query.order_by(Warehouse.is_default.desc(), Warehouse.active.desc(), Warehouse.code)
    )
    return list(rows)


async def create_warehouse(
    db: AsyncSession,
    *,
    company: Company,
    code: str,
    name: str,
    address: str | None = None,
    is_default: bool = False,
    active: bool = True,
) -> Warehouse:
    """Create a warehouse strictly scoped to ``company``."""
    cleaned_code = code.strip().upper()
    cleaned_name = name.strip()
    if not cleaned_code:
        raise InvalidLagerDataError("lagerkode må oppgis")
    if len(cleaned_code) > 32:
        raise InvalidLagerDataError("lagerkode kan være maks 32 tegn")
    if not cleaned_name:
        raise InvalidLagerDataError("lagernavn må oppgis")

    existing_count = int(
        await db.scalar(
            select(func.count()).select_from(Warehouse).where(Warehouse.company_id == company.id)
        )
        or 0
    )
    make_default = is_default or existing_count == 0
    if make_default:
        others = list(
            await db.scalars(
                select(Warehouse).where(
                    Warehouse.company_id == company.id, Warehouse.is_default.is_(True)
                )
            )
        )
        for other in others:
            other.is_default = False

    warehouse = Warehouse(
        company_id=company.id,
        code=cleaned_code,
        name=cleaned_name,
        address=_clean_text(address, max_len=255),
        is_default=make_default,
        active=active,
    )
    db.add(warehouse)
    try:
        await db.flush()
    except IntegrityError as error:
        raise DuplicateWarehouseError(
            f"selskapet har allerede et lagersted med koden {cleaned_code}"
        ) from error
    return warehouse


async def update_warehouse(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    code: str | _UnsetType = UNSET,
    name: str | _UnsetType = UNSET,
    address: str | None | _UnsetType = UNSET,
    is_default: bool | _UnsetType = UNSET,
    active: bool | _UnsetType = UNSET,
) -> Warehouse:
    """Update fields on an existing warehouse in ``company``."""
    wh = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
    if not isinstance(code, _UnsetType):
        cleaned_code = code.strip().upper()
        if not cleaned_code:
            raise InvalidLagerDataError("lagerkode må oppgis")
        wh.code = cleaned_code
    if not isinstance(name, _UnsetType):
        cleaned_name = name.strip()
        if not cleaned_name:
            raise InvalidLagerDataError("lagernavn må oppgis")
        wh.name = cleaned_name
    if not isinstance(address, _UnsetType):
        wh.address = _clean_text(address, max_len=255)
    if not isinstance(is_default, _UnsetType):
        if is_default:
            others = list(
                await db.scalars(
                    select(Warehouse).where(
                        Warehouse.company_id == company.id,
                        Warehouse.id != wh.id,
                        Warehouse.is_default.is_(True),
                    )
                )
            )
            for other in others:
                other.is_default = False
        wh.is_default = is_default
    if not isinstance(active, _UnsetType):
        wh.active = active
    try:
        await db.flush()
    except IntegrityError as error:
        raise DuplicateWarehouseError(
            f"selskapet har allerede et lagersted med koden {wh.code}"
        ) from error
    return wh


async def delete_warehouse(db: AsyncSession, *, company: Company, warehouse_id: int) -> None:
    """Delete an unused warehouse; refuse if movements or purchase orders reference it."""
    wh = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
    has_mov = await db.scalar(
        select(func.count())
        .select_from(StockMovement)
        .where(StockMovement.company_id == company.id, StockMovement.warehouse_id == wh.id)
    )
    if has_mov:
        raise WarehouseInUseError(
            "lagerstedet har registrerte lagerbevegelser og kan ikke slettes; "
            "deaktiver det i stedet"
        )
    has_po = await db.scalar(
        select(func.count())
        .select_from(PurchaseOrder)
        .where(PurchaseOrder.company_id == company.id, PurchaseOrder.warehouse_id == wh.id)
    )
    if has_po:
        raise WarehouseInUseError(
            "lagerstedet brukes på innkjøpsordrer og kan ikke slettes; deaktiver det i stedet"
        )
    await db.delete(wh)
    await db.flush()


# --- Per-product stock settings ------------------------------------------------------


async def list_item_settings(db: AsyncSession, *, company: Company) -> list[StockItemSettings]:
    """List per-product inventory settings for ``company``."""
    rows = await db.scalars(
        select(StockItemSettings)
        .options(selectinload(StockItemSettings.product))
        .where(StockItemSettings.company_id == company.id)
        .order_by(StockItemSettings.product_id)
    )
    return list(rows)


async def upsert_item_settings(
    db: AsyncSession,
    *,
    company: Company,
    product_id: int,
    track_stock: bool = True,
    valuation_method: str = ValuationMethod.VEKTET_SNITT.value,
    reorder_point: Decimal = QTY_ZERO,
    barcode: str | None = None,
    sku_location: str | None = None,
) -> StockItemSettings:
    """Create or update inventory settings for a company product."""
    product = await _get_product(db, company=company, product_id=product_id)
    if valuation_method not in VALID_VALUATION_METHODS:
        raise InvalidLagerDataError("verdsettelsesmetode må være «vektet_snitt» eller «fifo»")
    checked_reorder = _check_qty(reorder_point, field="Bestillingspunkt", allow_zero=True)
    cleaned_barcode = _clean_text(barcode, max_len=64)
    cleaned_location = _clean_text(sku_location, max_len=64)

    existing = await db.scalar(
        select(StockItemSettings).where(
            StockItemSettings.company_id == company.id,
            StockItemSettings.product_id == product.id,
        )
    )
    if existing is None:
        existing = StockItemSettings(
            company_id=company.id,
            product_id=product.id,
            track_stock=track_stock,
            valuation_method=valuation_method,
            reorder_point=checked_reorder,
            barcode=cleaned_barcode,
            sku_location=cleaned_location,
        )
        db.add(existing)
    else:
        existing.track_stock = track_stock
        existing.valuation_method = valuation_method
        existing.reorder_point = checked_reorder
        existing.barcode = cleaned_barcode
        existing.sku_location = cleaned_location
        existing.updated_at = utc_now()
    await db.flush()
    existing.product = product
    return existing


# --- Stock movements & transfers -----------------------------------------------------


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
    val = compute_stock_valuation(
        [(m.quantity_delta, m.unit_cost) for m in src_movs],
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


# --- Live stock overview & valuation (1460 Varelager) --------------------------------


async def get_stock_overview(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int | None = None,
    low_stock_only: bool = False,
) -> StockOverview:
    """Derive live stock balances, valuation, and reorder alerts from movements."""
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
        val = compute_stock_valuation(
            [(m.quantity_delta, m.unit_cost) for m in movs],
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


# --- Purchase Orders (Innkjøpsordre) & Goods Receipt (Varemottak) --------------------


async def _next_po_number(db: AsyncSession, company: Company) -> int:
    highest = await db.scalar(
        select(func.max(PurchaseOrder.po_number)).where(PurchaseOrder.company_id == company.id)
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
    for idx, item in enumerate(raw_lines, start=1):
        desc = item.description.strip()
        if not desc:
            raise InvalidLagerDataError(f"linje {idx} mangler beskrivelse")
        qty = _check_qty(item.ordered_qty, field=f"Bestilt antall på linje {idx}")
        price = _check_money(item.unit_price, field=f"Enhetspris på linje {idx}")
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
    supplier = await _get_supplier(db, company=company, supplier_id=supplier_id)
    warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
    if expected_date is not None and expected_date < order_date:
        raise InvalidLagerDataError("forventet leveringsdato kan ikke være før ordredato")
    cleaned_currency = currency.strip().upper() or "NOK"
    if len(cleaned_currency) != 3 or not cleaned_currency.isalpha():
        raise InvalidLagerDataError("valuta må være en 3-bokstavers ISO-kode, for eksempel NOK")

    po_lines = await _build_po_lines(db, company=company, raw_lines=lines)
    po_number = await _next_po_number(db, company)

    po = PurchaseOrder(
        company_id=company.id,
        po_number=po_number,
        supplier_id=supplier.id,
        warehouse_id=warehouse.id,
        status=PurchaseOrderStatus.UTKAST.value,
        order_date=order_date,
        expected_date=expected_date,
        currency=cleaned_currency,
        notes=_clean_text(notes, max_len=2000),
        created_by_user_id=created_by_user_id,
        lines=po_lines,
    )
    po.supplier = supplier
    po.warehouse = warehouse
    db.add(po)
    await db.flush()
    return po


async def update_purchase_order(
    db: AsyncSession,
    *,
    company: Company,
    po_id: int,
    supplier_id: int | _UnsetType = UNSET,
    warehouse_id: int | _UnsetType = UNSET,
    order_date: date | _UnsetType = UNSET,
    expected_date: date | None | _UnsetType = UNSET,
    currency: str | _UnsetType = UNSET,
    notes: str | None | _UnsetType = UNSET,
    lines: Sequence[PurchaseOrderLineInput] | _UnsetType = UNSET,
) -> PurchaseOrder:
    """Update a purchase order while it is still in status ``utkast``."""
    po = await _get_po_loaded(db, company=company, po_id=po_id)
    if po.status != PurchaseOrderStatus.UTKAST.value:
        raise PurchaseOrderStateError("bare innkjøpsordrer i status «utkast» kan redigeres")
    if not isinstance(supplier_id, _UnsetType):
        supplier = await _get_supplier(db, company=company, supplier_id=supplier_id)
        po.supplier_id = supplier.id
        po.supplier = supplier
    if not isinstance(warehouse_id, _UnsetType):
        warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
        po.warehouse_id = warehouse.id
        po.warehouse = warehouse
    if not isinstance(order_date, _UnsetType):
        po.order_date = order_date
    if not isinstance(expected_date, _UnsetType):
        po.expected_date = expected_date
    if po.expected_date is not None and po.expected_date < po.order_date:
        raise InvalidLagerDataError("forventet leveringsdato kan ikke være før ordredato")
    if not isinstance(currency, _UnsetType):
        cleaned_currency = currency.strip().upper()
        if len(cleaned_currency) != 3 or not cleaned_currency.isalpha():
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
    po = await _get_po_loaded(db, company=company, po_id=po_id)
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
    await db.execute(
        select(PurchaseOrder.id)
        .where(PurchaseOrder.id == po_id, PurchaseOrder.company_id == company.id)
        .with_for_update()
    )
    po = await _get_po_loaded(db, company=company, po_id=po_id)
    if po.status in (PurchaseOrderStatus.MOTTATT.value, PurchaseOrderStatus.KANSELLERT.value):
        raise PurchaseOrderStateError(
            "kan ikke registrere varemottak på en innkjøpsordre som er mottatt eller kansellert"
        )
    if not lines:
        raise InvalidLagerDataError("oppgi minst en linje for varemottak")

    line_by_id = {ln.id: ln for ln in po.lines}
    created_movements: list[StockMovement] = []
    ref_text = _clean_text(reference, max_len=120) or f"IO-{po.po_number}"
    cleaned_batch = _clean_text(batch_number, max_len=64)

    for item in lines:
        po_line = line_by_id.get(item.line_id)
        if po_line is None:
            raise InvalidLagerDataError(f"linje {item.line_id} tilhører ikke denne innkjøpsordren")
        qty = _check_qty(item.receive_qty, field="Mottatt antall")
        remaining = po_line.ordered_qty - po_line.received_qty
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


# --- Stocktaking (Varetelling) with optional 1460/4300 voucher -----------------------


async def perform_stocktake(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    counted_on: date,
    items: Sequence[StocktakeItemInput],
    reference: str | None = None,
    post_to_ledger: bool = False,
    created_by_user_id: int | None = None,
) -> StocktakeResult:
    """Count stock against book balance, record ``telling`` rows, and optionally post 1460/4300."""
    if not items:
        raise InvalidLagerDataError("varetellingen må inneholde minst ett produkt")
    warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)

    seen_products: set[int] = set()
    for item in items:
        if item.product_id in seen_products:
            raise InvalidLagerDataError(
                f"produkt {item.product_id} kan bare telles en gang per varetelling"
            )
        seen_products.add(item.product_id)

    ref_text = _clean_text(reference, max_len=120) or f"Varetelling {counted_on.isoformat()}"

    # Validate period lock & financial year up front if ledger posting is requested so
    # locked months refuse cleanly before writing stock movements.
    financial_year = None
    if post_to_ledger:
        financial_year = await ledger_service.ensure_financial_year(
            db, company, counted_on.year, on=counted_on
        )

    settings_by_prod = {
        s.product_id: s
        for s in await db.scalars(
            select(StockItemSettings).where(
                StockItemSettings.company_id == company.id,
                StockItemSettings.product_id.in_(seen_products),
            )
        )
    }

    line_results: list[StocktakeLineResult] = []
    total_book_value = ZERO
    total_counted_value = ZERO
    total_variance_value = ZERO

    for item in items:
        product = await _get_product(db, company=company, product_id=item.product_id)
        counted_qty = _check_qty(item.counted_qty, field="Talt antall", allow_zero=True)
        existing_movs = list(
            await db.scalars(
                select(StockMovement)
                .where(
                    StockMovement.company_id == company.id,
                    StockMovement.warehouse_id == warehouse.id,
                    StockMovement.product_id == product.id,
                    # Only include movements on or before counted_on so backdated
                    # year-end stocktakes do not compare against later receipts/issues.
                    StockMovement.moved_on <= counted_on,
                )
                .order_by(StockMovement.moved_on.asc(), StockMovement.id.asc())
            )
        )
        item_set = settings_by_prod.get(product.id)
        method = (
            item_set.valuation_method
            if item_set is not None
            else ValuationMethod.VEKTET_SNITT.value
        )
        book_val = compute_stock_valuation(
            [(m.quantity_delta, m.unit_cost) for m in existing_movs],
            method=method,
            fallback_unit_cost=product.cost_price or ZERO,
        )
        unit_cost = (
            _check_money(item.unit_cost_override, field="Enhetskost")
            if item.unit_cost_override is not None
            else (book_val.unit_cost if book_val.unit_cost > ZERO else (product.cost_price or ZERO))
        )
        variance_qty = (counted_qty - book_val.on_hand_qty).quantize(
            QTY_STEP, rounding=ROUND_HALF_UP
        )
        book_value_nok = book_val.inventory_value_nok
        counted_value_nok = quantize_money(counted_qty * unit_cost)
        variance_value_nok = quantize_money(counted_value_nok - book_value_nok)

        movement_id: int | None = None
        if variance_qty != QTY_ZERO:
            mov = StockMovement(
                company_id=company.id,
                warehouse_id=warehouse.id,
                product_id=product.id,
                movement_kind=MovementKind.TELLING.value,
                quantity_delta=variance_qty,
                unit_cost=unit_cost,
                reference=ref_text,
                moved_on=counted_on,
                created_by_user_id=created_by_user_id,
            )
            db.add(mov)
            await db.flush()
            movement_id = mov.id

        total_book_value = quantize_money(total_book_value + book_value_nok)
        total_counted_value = quantize_money(total_counted_value + counted_value_nok)
        total_variance_value = quantize_money(total_variance_value + variance_value_nok)
        line_results.append(
            StocktakeLineResult(
                product_id=product.id,
                product_number=product.product_number,
                product_name=product.name,
                unit=product.unit,
                book_qty=book_val.on_hand_qty,
                counted_qty=counted_qty,
                variance_qty=variance_qty,
                unit_cost=unit_cost,
                book_value_nok=book_value_nok,
                counted_value_nok=counted_value_nok,
                variance_value_nok=variance_value_nok,
                movement_id=movement_id,
            )
        )

    voucher_id: int | None = None
    voucher_no: str | None = None
    journal_id: str | None = None
    posted = False

    if post_to_ledger and total_variance_value != ZERO:
        assert financial_year is not None  # noqa: S101
        acct_1460 = await _ensure_inventory_account(
            db,
            company=company,
            number=INVENTORY_ASSET_ACCOUNT,
            description=INVENTORY_ASSET_DESCRIPTION,
            account_type=AccountType.EIENDEL,
            created_by_user_id=created_by_user_id,
        )
        acct_4300 = await _ensure_inventory_account(
            db,
            company=company,
            number=INVENTORY_CHANGE_ACCOUNT,
            description=INVENTORY_CHANGE_DESCRIPTION,
            account_type=AccountType.KOSTNAD,
            created_by_user_id=created_by_user_id,
        )
        journal = await _ensure_lager_journal(db, company)
        abs_var = abs(total_variance_value)
        voucher_desc = f"Varetelling {warehouse.name}: {ref_text}"[:255]

        if total_variance_value > ZERO:
            tx_lines = [
                TransactionLine(
                    record_id="1",
                    account=acct_1460,
                    description=f"Lagerøkning ved varetelling ({warehouse.code})"[:255],
                    debit=abs_var,
                    credit=ZERO,
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_4300,
                    description=f"Beholdningsendring ved varetelling ({warehouse.code})"[:255],
                    debit=ZERO,
                    credit=abs_var,
                ),
            ]
        else:
            tx_lines = [
                TransactionLine(
                    record_id="1",
                    account=acct_4300,
                    description=f"Lagersvinn / nedgang ved varetelling ({warehouse.code})"[:255],
                    debit=abs_var,
                    credit=ZERO,
                ),
                TransactionLine(
                    record_id="2",
                    account=acct_1460,
                    description=f"Reduksjon varelager ved varetelling ({warehouse.code})"[:255],
                    debit=ZERO,
                    credit=abs_var,
                ),
            ]

        tx = Transaction(
            journal_id=journal.id,
            transaction_id=await ledger_service._next_voucher_number(
                db, journal.id, financial_year.year
            ),
            financial_year=financial_year.year,
            period=counted_on.month,
            transaction_date=counted_on,
            gl_posting_date=counted_on,
            description=voucher_desc,
            voucher_type=STOCKTAKE_VOUCHER_TYPE,
            created_by_user_id=created_by_user_id,
            lines=tx_lines,
        )
        posting.post(tx)
        db.add(tx)
        await db.flush()
        db.add(
            VoucherExplanation(
                company_id=company.id,
                transaction_pk=tx.id,
                text=(
                    f"Automatisk beholdningsendring fra varetelling på lager {warehouse.name} "
                    f"({warehouse.code}) per {counted_on.isoformat()}: bokført verdi "
                    f"{total_book_value} kr, talt verdi {total_counted_value} kr, "
                    f"avvik {total_variance_value} kr."
                ),
            )
        )
        await db.flush()
        voucher_id = tx.id
        voucher_no = tx.transaction_id
        journal_id = journal.journal_id
        posted = True

    return StocktakeResult(
        company_id=company.id,
        warehouse_id=warehouse.id,
        warehouse_name=warehouse.name,
        counted_on=counted_on,
        reference=ref_text,
        lines=line_results,
        total_book_value_nok=total_book_value,
        total_counted_value_nok=total_counted_value,
        total_variance_value_nok=total_variance_value,
        posted_to_ledger=posted,
        voucher_id=voucher_id,
        voucher_no=voucher_no,
        journal_id=journal_id,
    )


# --- PDF Builders --------------------------------------------------------------------


def _format_address(
    address_line: str | None, postal_code: str | None, city: str | None
) -> str | None:
    parts = [p for p in (address_line, " ".join(filter(None, (postal_code, city)))) if p]
    return ", ".join(parts) if parts else None


async def build_purchase_order_pdf(
    db: AsyncSession, *, company: Company, po_id: int
) -> tuple[bytes, str]:
    """Build A4 Norwegian Innkjøpsordre PDF bytes and filename."""
    po = await _get_po_loaded(db, company=company, po_id=po_id)
    pdf_lines: list[po_pdf.PurchaseOrderPdfLine] = []
    net_total = ZERO
    for ln in po.lines:
        line_total = quantize_money(ln.ordered_qty * ln.unit_price)
        net_total = quantize_money(net_total + line_total)
        pdf_lines.append(
            po_pdf.PurchaseOrderPdfLine(
                line_no=ln.line_no,
                product_number=ln.product.product_number if ln.product else None,
                description=ln.description,
                ordered_qty=ln.ordered_qty,
                received_qty=ln.received_qty,
                unit_price=ln.unit_price,
                tax_code=ln.tax_code,
                line_total=line_total,
            )
        )
    data = po_pdf.PurchaseOrderPdfData(
        po_number=po.po_number,
        status=po.status,
        order_date=po.order_date,
        expected_date=po.expected_date,
        currency=po.currency,
        notes=po.notes,
        company_name=company.name,
        company_orgnr=company.orgnr,
        company_address=_format_address(company.address_line, company.postal_code, company.city),
        company_email=company.email,
        company_phone=company.phone,
        supplier_name=po.supplier.name,
        supplier_orgnr=po.supplier.orgnr,
        supplier_address=_format_address(
            po.supplier.address_line, po.supplier.postal_code, po.supplier.city
        ),
        warehouse_code=po.warehouse.code,
        warehouse_name=po.warehouse.name,
        warehouse_address=po.warehouse.address,
        lines=tuple(pdf_lines),
        net_total=net_total,
    )
    return po_pdf.render_purchase_order_pdf(data), po_pdf.po_filename(po.po_number)


async def build_pick_list_pdf(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    reference: str | None = None,
    product_ids: Sequence[int] | None = None,
) -> tuple[bytes, str]:
    """Build A4 Norwegian Plukkliste PDF bytes and filename for one warehouse."""
    warehouse = await _get_warehouse(db, company=company, warehouse_id=warehouse_id)
    overview = await get_stock_overview(db, company=company, warehouse_id=warehouse.id)
    allowed = set(product_ids) if product_ids else None
    pick_lines: list[po_pdf.PickListPdfLine] = []
    for row in overview.rows:
        if allowed is not None and row.product_id not in allowed:
            continue
        if allowed is None and row.on_hand_qty <= QTY_ZERO:
            continue
        pick_lines.append(
            po_pdf.PickListPdfLine(
                sku_location=row.sku_location,
                barcode=row.barcode,
                product_number=row.product_number,
                product_name=row.product_name,
                unit=row.unit,
                on_hand_qty=row.on_hand_qty,
                pick_qty=None,
            )
        )
    pick_lines.sort(key=lambda ln: (ln.sku_location or "ZZZ", ln.product_number))
    data = po_pdf.PickListPdfData(
        company_name=company.name,
        company_orgnr=company.orgnr,
        warehouse_code=warehouse.code,
        warehouse_name=warehouse.name,
        warehouse_address=warehouse.address,
        generated_on=utc_now().date(),
        reference=_clean_text(reference, max_len=120),
        lines=tuple(pick_lines),
    )
    return po_pdf.render_pick_list_pdf(data), po_pdf.pick_list_filename(warehouse.code)
