"""CRUD and validation for the company-scoped products register."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.domain._sql import ilike_pattern
from myntos.domain.faktura.catalogue import SALES_TAX_OPTIONS_BY_CODE, UNIT_CODES
from myntos.domain.faktura.models import DEFAULT_UNIT_CODE
from myntos.domain.faktura.service._common import _MAX_MONEY_AMOUNT
from myntos.domain.ledger import kontoplan
from myntos.domain.ledger.chart import EXEMPT_SALES_ACCOUNT
from myntos.domain.ledger.errors import CompanyNotFoundError
from myntos.domain.ledger.models import Account, AccountType, Company
from myntos.domain.ledger.parties import _clean_optional_text as _clean_text
from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.produkter.errors import (
    DuplicateProductError,
    InvalidProductError,
    ProductHasStockMovementsError,
    ProductNotFoundError,
)
from myntos.domain.produkter.models import Product

_FIRST_PRODUCT_NUMBER: Final[int] = 1001
_MAX_NUMBER_RETRIES: Final[int] = 5
_MAX_AUTO_SEQUENCE_DIGITS: Final[int] = 18
_MAX_PG_INT32: Final[int] = 2_147_483_647


def _is_valid_pg_int32(value: int) -> bool:
    return 1 <= value <= _MAX_PG_INT32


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


# Maps common Norwegian unit labels to UN/ECE Recommendation 20 codes used by
# EN 16931 / EHF invoices. Unknown custom labels fall back to "EA" (each).
PRODUCT_UNIT_TO_ECE: Final[dict[str, str]] = {
    "stk": "EA",
    "time": "HUR",
    "timer": "HUR",
    "dag": "DAY",
    "dager": "DAY",
    "uke": "WEE",
    "uker": "WEE",
    "mnd": "MON",
    "måned": "MON",
    "måneder": "MON",
    "aar": "ANN",
    "år": "ANN",
    "kg": "KGM",
    "tonn": "TNE",
    "l": "LTR",
    "liter": "LTR",
    "m": "MTR",
    "meter": "MTR",
    "m2": "MTK",
    "kvm": "MTK",
    "m3": "MTQ",
    "km": "KMT",
    "kilometer": "KMT",
    "sett": "SET",
    "par": "PR",
}


class _UnsetType:
    pass


UNSET: Final[_UnsetType] = _UnsetType()


def unit_code_for_product_unit(unit: str) -> str:
    """Resolve a human-readable product unit to its UN/ECE Rec 20 code."""
    cleaned = unit.strip()
    if cleaned.upper() in UNIT_CODES:
        return cleaned.upper()
    return PRODUCT_UNIT_TO_ECE.get(cleaned.lower(), DEFAULT_UNIT_CODE)


def _check_money(value: Decimal, *, field: str) -> Decimal:
    if not isinstance(value, Decimal):  # pragma: no cover - pydantic coerces first
        raise InvalidProductError(f"{field} må være et tall")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or not value.is_finite():
        raise InvalidProductError(f"{field} er ikke et gyldig tall")
    if abs(value.adjusted()) > MAX_DECIMAL_EXPONENT:
        raise InvalidProductError("beløpet er for stort")
    if exponent < -2:
        raise InvalidProductError(f"{field} kan ha maks to desimaler (øre)")
    if value < ZERO:
        raise InvalidProductError(f"{field} kan ikke være negativ")
    if value > _MAX_MONEY_AMOUNT:
        raise InvalidProductError("beløpet er for stort")
    return quantize_money(value)


def _is_product_number_collision(error: IntegrityError) -> bool:
    raw = str(getattr(error, "orig", error)).lower()
    return "uq_product_company_id" in raw or (
        "product_number" in raw and ("unique" in raw or "duplicate" in raw)
    )


async def _next_product_number(db: AsyncSession, company_id: int) -> str:
    """Return the next sequential numeric product number for ``company_id``.

    Ignores oversized numeric product numbers (> 18 digits) so an imported
    64-digit numeric string can never overflow ``VARCHAR(64)`` on increment.
    """
    existing = set(
        await db.scalars(select(Product.product_number).where(Product.company_id == company_id))
    )
    highest = _FIRST_PRODUCT_NUMBER - 1
    for value in existing:
        if value.isascii() and value.isdigit() and len(value) <= _MAX_AUTO_SEQUENCE_DIGITS:
            highest = max(highest, int(value))
    candidate = highest + 1
    while str(candidate) in existing:
        candidate += 1
    return str(candidate)


async def _validate_sales_account(db: AsyncSession, company: Company, account_number: str) -> str:
    cleaned = account_number.strip()
    if not cleaned:
        raise InvalidProductError("salgskonto mangler")
    account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == cleaned,
        )
    )
    if account is None and cleaned == EXEMPT_SALES_ACCOUNT:
        account = await kontoplan.ensure_seeded_account(
            db, company=company, number=EXEMPT_SALES_ACCOUNT
        )
    if account is None:
        raise InvalidProductError(f"konto {cleaned} finnes ikke i selskapets kontoplan")
    if account.account_type is not AccountType.INNTEKT:
        raise InvalidProductError(f"konto {cleaned} er ikke en inntektskonto (klasse 3)")
    return cleaned


def _validate_tax_code(tax_code: str) -> str:
    cleaned = tax_code.strip()
    if cleaned not in SALES_TAX_OPTIONS_BY_CODE:
        raise InvalidProductError(f"mva-koden {cleaned!r} kan ikke brukes på salgsprodukter")
    return cleaned


async def list_products(
    db: AsyncSession,
    *,
    company: Company,
    active_only: bool = False,
    search: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[Product]:
    """List products belonging to ``company``, ordered by product number."""
    query = select(Product).where(Product.company_id == company.id)
    if active_only:
        query = query.where(Product.active.is_(True))
    term = _clean_text(search.replace("\x00", "") if search is not None else None)
    if term is not None:
        pattern = ilike_pattern(term)
        query = query.where(
            or_(
                Product.product_number.ilike(pattern, escape="\\"),
                Product.name.ilike(pattern, escape="\\"),
                Product.description.ilike(pattern, escape="\\"),
            )
        )
    ordered = query.order_by(Product.active.desc(), Product.product_number, Product.id)
    if offset > 0:
        ordered = ordered.offset(offset)
    if limit is not None:
        ordered = ordered.limit(limit)
    result = await db.scalars(ordered)
    return list(result)


async def get_product(
    db: AsyncSession,
    *,
    company: Company,
    product_id: int,
    for_update: bool = False,
    populate_existing: bool = False,
) -> Product:
    """Fetch one product strictly scoped to ``company``."""
    if not _is_valid_pg_int32(product_id):
        raise ProductNotFoundError("finner ikke produktet")
    stmt = select(Product).where(Product.id == product_id, Product.company_id == company.id)
    if for_update:
        stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    product = await db.scalar(stmt)
    if product is None:
        raise ProductNotFoundError("finner ikke produktet")
    return product


async def create_product(
    db: AsyncSession,
    *,
    company: Company,
    name: str,
    unit_price: Decimal,
    product_number: str | None = None,
    description: str | None = None,
    unit: str = "stk",
    cost_price: Decimal | None = None,
    tax_code: str = "3",
    sales_account_number: str | None = None,
    active: bool = True,
) -> Product:
    """Create a product in ``company``'s register."""
    cleaned_name = name.strip()
    if not cleaned_name:
        raise InvalidProductError("produktnavnet kan ikke være tomt")
    cleaned_unit = unit.strip()
    if not cleaned_unit:
        raise InvalidProductError("enheten kan ikke være tom")

    checked_price = _check_money(unit_price, field="enhetspris")
    checked_cost = None if cost_price is None else _check_money(cost_price, field="kostpris")
    checked_tax = _validate_tax_code(tax_code)
    chosen_account = (
        sales_account_number
        if sales_account_number is not None and sales_account_number.strip()
        else SALES_TAX_OPTIONS_BY_CODE[checked_tax].income_account
    )
    checked_account = await _validate_sales_account(db, company, chosen_account)

    cleaned_number = _clean_text(product_number)
    cleaned_description = _clean_text(description)
    now = utc_now()
    company_id = await _lock_open_company(db, company)

    if cleaned_number is not None:
        product = Product(
            company_id=company_id,
            product_number=cleaned_number,
            name=cleaned_name,
            description=cleaned_description,
            unit=cleaned_unit,
            unit_price=checked_price,
            cost_price=checked_cost,
            tax_code=checked_tax,
            sales_account_number=checked_account,
            active=active,
            created_at=now,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(product)
                await db.flush()
        except IntegrityError as error:
            if _is_product_number_collision(error):
                raise DuplicateProductError(
                    f"produktnummeret {cleaned_number!r} er allerede i bruk"
                ) from error
            raise
        return product

    # Auto-assigned numbers serialize on the open Company row FOR NO KEY UPDATE
    # (PostgreSQL) with a savepoint retry loop as a SQLite/concurrency backstop.
    for attempt in range(_MAX_NUMBER_RETRIES):
        resolved_number = await _next_product_number(db, company_id)
        product = Product(
            company_id=company_id,
            product_number=resolved_number,
            name=cleaned_name,
            description=cleaned_description,
            unit=cleaned_unit,
            unit_price=checked_price,
            cost_price=checked_cost,
            tax_code=checked_tax,
            sales_account_number=checked_account,
            active=active,
            created_at=now,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(product)
                await db.flush()
            return product
        except IntegrityError as error:
            if not _is_product_number_collision(error):
                raise
            if attempt == _MAX_NUMBER_RETRIES - 1:
                raise DuplicateProductError(
                    f"produktnummeret {resolved_number!r} er allerede i bruk"
                ) from error
    raise AssertionError("unreachable")  # pragma: no cover


async def update_product(
    db: AsyncSession,
    *,
    company: Company,
    product_id: int,
    product_number: str | _UnsetType = UNSET,
    name: str | _UnsetType = UNSET,
    description: str | _UnsetType | None = UNSET,
    unit: str | _UnsetType = UNSET,
    unit_price: Decimal | _UnsetType = UNSET,
    cost_price: Decimal | _UnsetType | None = UNSET,
    tax_code: str | _UnsetType = UNSET,
    sales_account_number: str | _UnsetType = UNSET,
    active: bool | _UnsetType = UNSET,
) -> Product:
    """Update fields on an existing product."""
    await _lock_open_company(db, company)
    product = await get_product(db, company=company, product_id=product_id, for_update=True)

    if not isinstance(product_number, _UnsetType):
        cleaned_number = _clean_text(product_number)
        if cleaned_number is None:
            raise InvalidProductError("produktnummeret kan ikke være tomt")
        product.product_number = cleaned_number
    if not isinstance(name, _UnsetType):
        cleaned_name = name.strip()
        if not cleaned_name:
            raise InvalidProductError("produktnavnet kan ikke være tomt")
        product.name = cleaned_name
    if not isinstance(description, _UnsetType):
        product.description = _clean_text(description)
    if not isinstance(unit, _UnsetType):
        cleaned_unit = unit.strip()
        if not cleaned_unit:
            raise InvalidProductError("enheten kan ikke være tom")
        product.unit = cleaned_unit
    if not isinstance(unit_price, _UnsetType):
        product.unit_price = _check_money(unit_price, field="enhetspris")
    if not isinstance(cost_price, _UnsetType):
        product.cost_price = (
            None if cost_price is None else _check_money(cost_price, field="kostpris")
        )
    if not isinstance(tax_code, _UnsetType):
        product.tax_code = _validate_tax_code(tax_code)
    if not isinstance(sales_account_number, _UnsetType):
        product.sales_account_number = await _validate_sales_account(
            db, company, sales_account_number
        )
    if not isinstance(active, _UnsetType):
        product.active = active

    product.updated_at = utc_now()
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as error:
        if _is_product_number_collision(error):
            raise DuplicateProductError(
                f"produktnummeret {product.product_number!r} er allerede i bruk"
            ) from error
        raise
    return product


async def delete_product(db: AsyncSession, *, company: Company, product_id: int) -> None:
    """Delete a product from ``company``'s register.

    Issued invoices copy product fields onto ``sales_document_line`` rather than
    holding a foreign key to ``product``, so deleting an unused product never
    alters historical invoicing. Products that have recorded inventory
    movements (:class:`~myntos.domain.lager.models.StockMovement`) are refused
    with :class:`ProductHasStockMovementsError` (HTTP 409) because those
    movements underpin stock valuation in the accounts; deactivate the product
    (``active = False``) instead.
    """
    from myntos.domain.lager.models import StockMovement

    await _lock_open_company(db, company)
    product = await get_product(db, company=company, product_id=product_id, populate_existing=True)
    has_movements = await db.scalar(
        select(StockMovement.id)
        .where(
            StockMovement.company_id == company.id,
            StockMovement.product_id == product.id,
        )
        .limit(1)
    )
    if has_movements is not None:
        raise ProductHasStockMovementsError(
            "produktet har lagerbevegelser og kan ikke slettes fordi lagerhistorikken er "
            "grunnlag for varelagerverdien i regnskapet. Deaktiver produktet i stedet."
        )
    try:
        async with db.begin_nested():
            await db.delete(product)
            await db.flush()
    except IntegrityError as error:
        raise ProductHasStockMovementsError(
            "produktet har lagerbevegelser og kan ikke slettes fordi lagerhistorikken er "
            "grunnlag for varelagerverdien i regnskapet. Deaktiver produktet i stedet."
        ) from error
