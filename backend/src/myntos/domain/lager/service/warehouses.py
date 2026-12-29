"""Company-scoped lookups, warehouses CRUD, and per-product stock settings."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.lager.errors import (
    DuplicateWarehouseError,
    InvalidLagerDataError,
    PurchaseOrderNotFoundError,
    WarehouseInUseError,
    WarehouseNotFoundError,
)
from myntos.domain.lager.models import (
    VALID_VALUATION_METHODS,
    PurchaseOrder,
    PurchaseOrderLine,
    StockItemSettings,
    StockMovement,
    ValuationMethod,
    Warehouse,
)
from myntos.domain.lager.service.types import (
    LAGER_JOURNAL_DESCRIPTION,
    LAGER_JOURNAL_ID,
    LAGER_JOURNAL_TYPE,
    QTY_ZERO,
    UNSET,
    _check_qty,
    _clean_text,
    _is_valid_pg_int32,
    _UnsetType,
)
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.errors import (
    CompanyNotFoundError,
    InactiveAccountError,
    PartyNotFoundError,
)
from myntos.domain.ledger.models import Account, AccountType, Company, Journal, Party, PartyType
from myntos.domain.produkter import service as produkter_service

_get_product = produkter_service.get_product


async def _lock_open_company(db: AsyncSession, company: Company) -> int:
    """Lock an active (non-closed) ``Company`` row ``FOR NO KEY UPDATE``, or raise 404."""
    company_id = company.id
    locked = await db.scalar(
        select(Company.id)
        .where(Company.id == company_id, Company.closed_at.is_(None))
        .with_for_update(key_share=True)
    )
    if locked is None:
        raise CompanyNotFoundError("finner ikke selskapet")
    return company_id


# --- Internal company-scoped lookups -------------------------------------------------


async def _get_warehouse(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    populate_existing: bool = False,
) -> Warehouse:
    if not _is_valid_pg_int32(warehouse_id):
        raise WarehouseNotFoundError("finner ikke lagerstedet")
    stmt = select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.company_id == company.id)
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    wh = await db.scalar(stmt)
    if wh is None:
        raise WarehouseNotFoundError("finner ikke lagerstedet")
    return wh


async def _get_supplier(db: AsyncSession, *, company: Company, supplier_id: int) -> Party:
    if not _is_valid_pg_int32(supplier_id):
        raise PartyNotFoundError("finner ikke leverandøren")
    party = await db.scalar(
        select(Party).where(Party.id == supplier_id, Party.company_id == company.id)
    )
    if party is None:
        raise PartyNotFoundError("finner ikke leverandøren")
    if party.party_type is not PartyType.LEVERANDOR:
        raise InvalidLagerDataError("innkjøpsordrer må opprettes mot en leverandør, ikke en kunde")
    return party


async def _get_po_loaded(
    db: AsyncSession, *, company: Company, po_id: int, populate_existing: bool = False
) -> PurchaseOrder:
    if not _is_valid_pg_int32(po_id):
        raise PurchaseOrderNotFoundError("finner ikke innkjøpsordren")
    query = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.lines).selectinload(PurchaseOrderLine.product),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.warehouse),
        )
        .where(PurchaseOrder.id == po_id, PurchaseOrder.company_id == company.id)
    )
    if populate_existing:
        query = query.execution_options(populate_existing=True)
    po = await db.scalar(query)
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


def _is_warehouse_code_collision(error: IntegrityError) -> bool:
    raw = str(getattr(error, "orig", error)).lower()
    return "uq_lager_warehouse_company_code" in raw or (
        "lager_warehouse" in raw and ("unique" in raw or "duplicate" in raw)
    )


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

    await _lock_open_company(db, company)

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
                select(Warehouse)
                .where(Warehouse.company_id == company.id, Warehouse.is_default.is_(True))
                .execution_options(populate_existing=True)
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
    try:
        async with db.begin_nested():
            db.add(warehouse)
            await db.flush()
    except IntegrityError as error:
        if _is_warehouse_code_collision(error):
            raise DuplicateWarehouseError(
                f"selskapet har allerede et lagersted med koden {cleaned_code}"
            ) from error
        raise
    return warehouse


async def update_warehouse(
    db: AsyncSession,
    *,
    company: Company,
    warehouse_id: int,
    code: str | _UnsetType = UNSET,
    name: str | _UnsetType = UNSET,
    address: str | _UnsetType | None = UNSET,
    is_default: bool | _UnsetType = UNSET,
    active: bool | _UnsetType = UNSET,
) -> Warehouse:
    """Update fields on an existing warehouse in ``company``."""
    await _lock_open_company(db, company)
    wh = await _get_warehouse(
        db, company=company, warehouse_id=warehouse_id, populate_existing=True
    )
    if not isinstance(code, _UnsetType):
        cleaned_code = code.strip().upper()
        if not cleaned_code:
            raise InvalidLagerDataError("lagerkode må oppgis")
        if len(cleaned_code) > 32:
            raise InvalidLagerDataError("lagerkode kan være maks 32 tegn")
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
                    select(Warehouse)
                    .where(
                        Warehouse.company_id == company.id,
                        Warehouse.id != wh.id,
                        Warehouse.is_default.is_(True),
                    )
                    .execution_options(populate_existing=True)
                )
            )
            for other in others:
                other.is_default = False
        wh.is_default = is_default
    if not isinstance(active, _UnsetType):
        wh.active = active
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as error:
        if _is_warehouse_code_collision(error):
            raise DuplicateWarehouseError(
                f"selskapet har allerede et lagersted med koden {wh.code}"
            ) from error
        raise
    return wh


async def delete_warehouse(db: AsyncSession, *, company: Company, warehouse_id: int) -> None:
    """Delete an unused warehouse; refuse if movements or purchase orders reference it."""
    await _lock_open_company(db, company)
    wh = await _get_warehouse(
        db, company=company, warehouse_id=warehouse_id, populate_existing=True
    )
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
    await _lock_open_company(db, company)
    product = await _get_product(db, company=company, product_id=product_id)
    if valuation_method not in VALID_VALUATION_METHODS:
        raise InvalidLagerDataError("verdsettelsesmetode må være «vektet_snitt» eller «fifo»")
    checked_reorder = _check_qty(reorder_point, field="Bestillingspunkt", allow_zero=True)
    cleaned_barcode = _clean_text(barcode, max_len=64)
    cleaned_location = _clean_text(sku_location, max_len=64)

    existing = await db.scalar(
        select(StockItemSettings)
        .where(
            StockItemSettings.company_id == company.id,
            StockItemSettings.product_id == product.id,
        )
        .execution_options(populate_existing=True)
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
