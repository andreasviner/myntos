"""Database service for the shareholder register (aksjeeierbok) and RF-1086 filings.

Every lookup filters on ``company.id`` (docs/company-isolation.md). Nothing here
commits: the API route owns the transaction boundary, except where partial
remote failure records a ``feilet`` filing row before returning 502.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.aksjonaer._bounds import (
    is_valid_db_int32,
    reject_nul_chars,
    require_db_money_decimal,
    require_db_per_share_decimal,
    require_db_share_count,
)
from myntos.aksjonaer._prefill_import import import_prefill as import_prefill
from myntos.aksjonaer.codes import (
    EventLineRole,
    EventType,
    ShareholderKind,
    event_requires_positive_line_shares,
    validate_country_code,
    validate_event_subtype,
    validate_event_time,
    validate_foreign_id,
    validate_isin,
    validate_national_id,
    validate_no_isin,
    validate_share_class_code,
    validate_shareholder_orgnr,
)
from myntos.aksjonaer.compute import has_opening_balance
from myntos.aksjonaer.errors import (
    DuplicateShareClassError,
    InvalidAksjonaerDataError,
    ShareClassInUseError,
    ShareClassNotFoundError,
    ShareEventNotFoundError,
    ShareholderInUseError,
    ShareholderNotFoundError,
)
from myntos.aksjonaer.filings_store import (
    create_filing as create_filing,
)
from myntos.aksjonaer.filings_store import (
    get_filing as get_filing,
)
from myntos.aksjonaer.filings_store import (
    get_filing_document as get_filing_document,
)
from myntos.aksjonaer.filings_store import (
    latest_confirmed_filing as latest_confirmed_filing,
)
from myntos.aksjonaer.filings_store import (
    latest_filing_contact as latest_filing_contact,
)
from myntos.aksjonaer.filings_store import (
    latest_inflight_filing as latest_inflight_filing,
)
from myntos.aksjonaer.filings_store import (
    list_filings as list_filings,
)
from myntos.aksjonaer.filings_store import (
    lock_share_class as lock_share_class,
)
from myntos.aksjonaer.filings_store import (
    store_filing_document as store_filing_document,
)
from myntos.aksjonaer.models import (
    AksjonaerFiling,
    ShareClass,
    ShareEvent,
    ShareEventLine,
    Shareholder,
    ShareOpeningHolding,
)
from myntos.domain.arsoppgjor._years import income_year_last_day
from myntos.domain.laan.models import DividendDecision, DividendStatus
from myntos.domain.ledger.models import Account, Company, Journal, Transaction, TransactionLine

# Account 2000 (Aksjekapital) in Norwegian NS 4102 charts.
_SHARE_CAPITAL_ACCOUNT = "2000"


@dataclass(frozen=True)
class EventLineInput:
    shareholder_id: int
    role: str = EventLineRole.MOTTAKER.value
    shares: int = 0
    amount: Decimal | None = None
    paid_in_premium: Decimal | None = None
    withholding_tax: Decimal | None = None
    withholding_tax_rate: int | None = None
    withholding_tax_country: str | None = None
    counterparty_national_id: str | None = None
    counterparty_orgnr: str | None = None


async def _lock_company(db: AsyncSession, company: Company) -> None:
    """Acquire canonical Company FOR UPDATE lock before ShareClass / Shareholder mutations."""
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())


async def list_share_classes(
    db: AsyncSession, company: Company, *, populate_existing: bool = False
) -> list[ShareClass]:
    stmt = (
        select(ShareClass)
        .where(ShareClass.company_id == company.id)
        .options(
            selectinload(ShareClass.opening_holdings),
            selectinload(ShareClass.events).selectinload(ShareEvent.lines),
        )
        .order_by(ShareClass.code, ShareClass.id)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    rows = await db.scalars(stmt)
    return list(rows)


async def get_share_class(
    db: AsyncSession,
    company: Company,
    share_class_id: int,
    *,
    for_update: bool = False,
    populate_existing: bool = False,
) -> ShareClass:
    if not is_valid_db_int32(share_class_id):
        raise ShareClassNotFoundError("finner ikke aksjeklassen")
    stmt = (
        select(ShareClass)
        .where(ShareClass.id == share_class_id, ShareClass.company_id == company.id)
        .options(
            selectinload(ShareClass.opening_holdings),
            selectinload(ShareClass.events).selectinload(ShareEvent.lines),
        )
    )
    if for_update:
        stmt = stmt.with_for_update(of=ShareClass).execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise ShareClassNotFoundError("finner ikke aksjeklassen")
    return row


async def list_shareholders(
    db: AsyncSession, company: Company, *, populate_existing: bool = False
) -> list[Shareholder]:
    stmt = (
        select(Shareholder)
        .where(Shareholder.company_id == company.id)
        .order_by(Shareholder.name, Shareholder.id)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    rows = await db.scalars(stmt)
    return list(rows)


async def get_shareholder(
    db: AsyncSession,
    company: Company,
    shareholder_id: int,
    *,
    for_update: bool = False,
    populate_existing: bool = False,
) -> Shareholder:
    if not is_valid_db_int32(shareholder_id):
        raise ShareholderNotFoundError("finner ikke aksjonæren")
    stmt = select(Shareholder).where(
        Shareholder.id == shareholder_id, Shareholder.company_id == company.id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    elif populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise ShareholderNotFoundError("finner ikke aksjonæren")
    return row


async def get_event(
    db: AsyncSession,
    company: Company,
    event_id: int,
    *,
    for_update: bool = False,
) -> ShareEvent:
    if not is_valid_db_int32(event_id):
        raise ShareEventNotFoundError("finner ikke aksjehendelsen")
    stmt = (
        select(ShareEvent)
        .where(ShareEvent.id == event_id, ShareEvent.company_id == company.id)
        .options(selectinload(ShareEvent.lines))
    )
    if for_update:
        stmt = stmt.with_for_update(of=ShareEvent).execution_options(populate_existing=True)
    row = await db.scalar(stmt)
    if row is None:
        raise ShareEventNotFoundError("finner ikke aksjehendelsen")
    return row


def _require_non_negative_decimal(value: Decimal | None, label: str) -> Decimal | None:
    return require_db_money_decimal(value, label, allow_negative=False)


def _require_finite_decimal(value: Decimal | None, label: str) -> Decimal | None:
    return require_db_money_decimal(value, label, allow_negative=True)


async def create_share_class(
    db: AsyncSession,
    *,
    company: Company,
    code: str,
    name: str,
    isin: str | None = None,
    opening_year: int | None = None,
    opening_shares: int = 0,
    opening_par_value: Decimal = Decimal("0"),
    opening_share_capital: Decimal = Decimal("0.00"),
    opening_paid_in_capital: Decimal = Decimal("0.00"),
    opening_paid_in_premium: Decimal = Decimal("0.00"),
) -> ShareClass:
    reject_nul_chars(name)
    valid_code = validate_share_class_code(code)
    valid_isin = validate_isin(isin)
    opening_paid_in_capital = require_db_money_decimal(
        opening_paid_in_capital, "inngående innbetalt aksjekapital", allow_negative=True
    )
    if (
        opening_shares < 0
        or not opening_par_value.is_finite()
        or opening_par_value < 0
        or not opening_share_capital.is_finite()
        or opening_share_capital < 0
        or not opening_paid_in_premium.is_finite()
        or opening_paid_in_premium < 0
    ):
        raise InvalidAksjonaerDataError(
            "inngående aksjer, pålydende og aksjekapital kan ikke være negative"
        )
    require_db_share_count(opening_shares, "inngående antall aksjer")
    opening_par_value = require_db_per_share_decimal(opening_par_value, "inngående pålydende")
    opening_share_capital = require_db_money_decimal(
        opening_share_capital, "inngående aksjekapital"
    )
    opening_paid_in_premium = require_db_money_decimal(
        opening_paid_in_premium, "inngående overkurs"
    )
    await _lock_company(db, company)
    existing = await db.scalar(
        select(ShareClass.id).where(
            ShareClass.company_id == company.id, ShareClass.code == valid_code
        )
    )
    if existing is not None:
        raise DuplicateShareClassError(f"aksjeklasse {valid_code} finnes allerede i selskapet")
    sc = ShareClass(
        company_id=company.id,
        code=valid_code,
        name=name.strip() or f"Aksjeklasse {valid_code}",
        isin=valid_isin,
        opening_year=opening_year,
        opening_shares=opening_shares,
        opening_par_value=opening_par_value,
        opening_share_capital=opening_share_capital,
        opening_paid_in_capital=opening_paid_in_capital,
        opening_paid_in_premium=opening_paid_in_premium,
    )
    try:
        async with db.begin_nested():
            db.add(sc)
            await db.flush()
    except IntegrityError as err:
        raise DuplicateShareClassError(
            f"aksjeklasse {valid_code} finnes allerede i selskapet"
        ) from err
    return sc


async def update_share_class(
    db: AsyncSession,
    *,
    company: Company,
    share_class_id: int,
    name: str | None = None,
    isin: str | None = None,
    clear_isin: bool = False,
    opening_year: int | None = None,
    clear_opening_year: bool = False,
    opening_shares: int | None = None,
    opening_par_value: Decimal | None = None,
    opening_share_capital: Decimal | None = None,
    opening_paid_in_capital: Decimal | None = None,
    opening_paid_in_premium: Decimal | None = None,
) -> ShareClass:
    await _lock_company(db, company)
    sc = await get_share_class(db, company, share_class_id, for_update=True)
    if name is not None:
        reject_nul_chars(name)
        cleaned = name.strip()
        if not cleaned:
            raise InvalidAksjonaerDataError("navnet på aksjeklassen kan ikke være tomt")
        sc.name = cleaned
    if clear_isin:
        sc.isin = None
    elif isin is not None:
        sc.isin = validate_isin(isin)
    if clear_opening_year:
        sc.opening_year = None
    elif opening_year is not None:
        sc.opening_year = opening_year
    if opening_shares is not None:
        if opening_shares < 0:
            raise InvalidAksjonaerDataError("inngående antall aksjer kan ikke være negativt")
        require_db_share_count(opening_shares, "inngående antall aksjer")
        sc.opening_shares = opening_shares
    if opening_par_value is not None:
        if not opening_par_value.is_finite() or opening_par_value < 0:
            raise InvalidAksjonaerDataError("pålydende kan ikke være negativt")
        sc.opening_par_value = require_db_per_share_decimal(opening_par_value, "pålydende")
    if opening_share_capital is not None:
        if not opening_share_capital.is_finite() or opening_share_capital < 0:
            raise InvalidAksjonaerDataError("inngående aksjekapital kan ikke være negativ")
        sc.opening_share_capital = require_db_money_decimal(
            opening_share_capital, "inngående aksjekapital"
        )
    if opening_paid_in_capital is not None:
        sc.opening_paid_in_capital = require_db_money_decimal(
            opening_paid_in_capital, "inngående innbetalt aksjekapital", allow_negative=True
        )
    if opening_paid_in_premium is not None:
        if not opening_paid_in_premium.is_finite() or opening_paid_in_premium < 0:
            raise InvalidAksjonaerDataError("inngående overkurs kan ikke være negativ")
        sc.opening_paid_in_premium = require_db_money_decimal(
            opening_paid_in_premium, "inngående overkurs"
        )
    await db.flush()
    return sc


async def delete_share_class(db: AsyncSession, *, company: Company, share_class_id: int) -> None:
    await _lock_company(db, company)
    sc = await get_share_class(db, company, share_class_id, for_update=True)
    has_event = await db.scalar(
        select(ShareEvent.id)
        .where(ShareEvent.company_id == company.id, ShareEvent.share_class_id == sc.id)
        .limit(1)
    )
    if has_event is not None:
        raise ShareClassInUseError(
            "aksjeklassen har registrerte hendelser og kan ikke slettes før disse er fjernet"
        )
    has_filing = await db.scalar(
        select(AksjonaerFiling.id)
        .where(
            AksjonaerFiling.company_id == company.id,
            AksjonaerFiling.share_class_id == sc.id,
        )
        .limit(1)
    )
    if has_filing is not None:
        raise ShareClassInUseError(
            "det er allerede sendt aksjonærregisteroppgave for denne aksjeklassen"
        )
    await db.delete(sc)
    await db.flush()


def _validate_shareholder_fields(
    *,
    kind: str,
    name: str,
    national_id: str | None,
    orgnr: str | None,
    foreign_id: str | None,
    country_code: str,
) -> tuple[str, str, str | None, str | None, str | None, str]:
    reject_nul_chars(name)
    reject_nul_chars(national_id)
    reject_nul_chars(orgnr)
    reject_nul_chars(foreign_id)
    reject_nul_chars(country_code)
    try:
        valid_kind = ShareholderKind(kind).value
    except ValueError as err:
        raise InvalidAksjonaerDataError(
            "aksjonærtype må være «person», «selskap» eller «utenlandsk»"
        ) from err
    cleaned_name = name.strip()
    if not cleaned_name:
        raise InvalidAksjonaerDataError("navn på aksjonæren må fylles ut")
    valid_country = validate_country_code(country_code or "NO")

    clean_fnr: str | None = None
    clean_org: str | None = None
    clean_utl: str | None = None
    if valid_kind == ShareholderKind.PERSON.value:
        if national_id and national_id.strip():
            clean_fnr = validate_national_id(national_id)
    elif valid_kind == ShareholderKind.SELSKAP.value:
        if orgnr and orgnr.strip():
            clean_org = validate_shareholder_orgnr(orgnr)
    elif foreign_id and foreign_id.strip():
        clean_utl = validate_foreign_id(foreign_id)
    return valid_kind, cleaned_name, clean_fnr, clean_org, clean_utl, valid_country


async def set_opening_holding(
    db: AsyncSession,
    *,
    company: Company,
    share_class_id: int,
    shareholder_id: int,
    shares: int,
) -> None:
    if shares < 0:
        raise InvalidAksjonaerDataError("inngående antall aksjer kan ikke være negativt")
    require_db_share_count(shares, "inngående antall aksjer")
    # Canonical Company -> ShareClass -> Shareholder lock order prevents concurrent
    # delete_share_class / delete_shareholder FK violations and AB-BA deadlocks.
    await _lock_company(db, company)
    sc = await get_share_class(db, company, share_class_id, for_update=True)
    await get_shareholder(db, company, shareholder_id, for_update=True)
    stmt = (
        select(ShareOpeningHolding)
        .where(
            ShareOpeningHolding.company_id == company.id,
            ShareOpeningHolding.share_class_id == share_class_id,
            ShareOpeningHolding.shareholder_id == shareholder_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    existing = await db.scalar(stmt)
    if shares == 0:
        if existing is not None:
            await db.delete(existing)
            await db.flush()
            # Invalidate the cached relationship loaded on ``sc`` before deletion.
            db.expire(sc, ["opening_holdings"])
        return
    if existing is not None:
        existing.shares = shares
        await db.flush()
        db.expire(sc, ["opening_holdings"])
        return
    try:
        async with db.begin_nested():
            db.add(
                ShareOpeningHolding(
                    company_id=company.id,
                    share_class_id=share_class_id,
                    shareholder_id=shareholder_id,
                    shares=shares,
                )
            )
            await db.flush()
    except IntegrityError:
        raced = await db.scalar(stmt)
        if raced is None:
            raise
        raced.shares = shares
        await db.flush()
    db.expire(sc, ["opening_holdings"])


async def create_shareholder(
    db: AsyncSession,
    *,
    company: Company,
    kind: str,
    name: str,
    national_id: str | None = None,
    orgnr: str | None = None,
    foreign_id: str | None = None,
    address: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country_code: str = "NO",
    email: str | None = None,
    is_own_shares: bool = False,
    opening_holdings: dict[int, int] | None = None,
) -> Shareholder:
    for text_val in (address, postal_code, city, email):
        reject_nul_chars(text_val)
    valid_kind, cleaned_name, clean_fnr, clean_org, clean_utl, valid_country = (
        _validate_shareholder_fields(
            kind=kind,
            name=name,
            national_id=national_id,
            orgnr=orgnr,
            foreign_id=foreign_id,
            country_code=country_code,
        )
    )
    if opening_holdings:
        for qty in opening_holdings.values():
            require_db_share_count(qty, "inngående antall aksjer")
        await _lock_company(db, company)
        for sc_id in sorted(opening_holdings):
            await get_share_class(db, company, sc_id, for_update=True)
    holder = Shareholder(
        company_id=company.id,
        kind=valid_kind,
        name=cleaned_name,
        national_id=clean_fnr,
        orgnr=clean_org,
        foreign_id=clean_utl,
        address=(address or "").strip() or None,
        postal_code=(postal_code or "").strip() or None,
        city=(city or "").strip() or None,
        country_code=valid_country,
        email=(email or "").strip() or None,
        is_own_shares=is_own_shares,
    )
    db.add(holder)
    await db.flush()

    if opening_holdings:
        for sc_id, qty in sorted(opening_holdings.items()):
            await set_opening_holding(
                db, company=company, share_class_id=sc_id, shareholder_id=holder.id, shares=qty
            )
    return holder


async def update_shareholder(
    db: AsyncSession,
    *,
    company: Company,
    shareholder_id: int,
    kind: str | None = None,
    name: str | None = None,
    national_id: str | None = None,
    orgnr: str | None = None,
    foreign_id: str | None = None,
    address: str | None = None,
    postal_code: str | None = None,
    city: str | None = None,
    country_code: str | None = None,
    email: str | None = None,
    is_own_shares: bool | None = None,
    opening_holdings: dict[int, int] | None = None,
) -> Shareholder:
    for text_val in (address, postal_code, city, email):
        reject_nul_chars(text_val)
    if opening_holdings:
        for qty in opening_holdings.values():
            require_db_share_count(qty, "inngående antall aksjer")
    await _lock_company(db, company)
    if opening_holdings:
        for sc_id in sorted(opening_holdings):
            await get_share_class(db, company, sc_id, for_update=True)
    holder = await get_shareholder(db, company, shareholder_id, for_update=True)
    target_kind = kind if kind is not None else holder.kind
    target_name = name if name is not None else holder.name
    target_fnr = national_id if national_id is not None else holder.national_id
    target_org = orgnr if orgnr is not None else holder.orgnr
    target_utl = foreign_id if foreign_id is not None else holder.foreign_id
    target_country = country_code if country_code is not None else holder.country_code

    for text_val in (address, postal_code, city, email):
        reject_nul_chars(text_val)
    valid_kind, cleaned_name, clean_fnr, clean_org, clean_utl, valid_country = (
        _validate_shareholder_fields(
            kind=target_kind,
            name=target_name,
            national_id=target_fnr,
            orgnr=target_org,
            foreign_id=target_utl,
            country_code=target_country,
        )
    )
    holder.kind = valid_kind
    holder.name = cleaned_name
    holder.national_id = clean_fnr
    holder.orgnr = clean_org
    holder.foreign_id = clean_utl
    holder.country_code = valid_country
    if address is not None:
        holder.address = address.strip() or None
    if postal_code is not None:
        holder.postal_code = postal_code.strip() or None
    if city is not None:
        holder.city = city.strip() or None
    if email is not None:
        holder.email = email.strip() or None
    if is_own_shares is not None:
        holder.is_own_shares = is_own_shares
    await db.flush()

    if opening_holdings:
        for sc_id, qty in sorted(opening_holdings.items()):
            await set_opening_holding(
                db, company=company, share_class_id=sc_id, shareholder_id=holder.id, shares=qty
            )
    return holder


async def delete_shareholder(db: AsyncSession, *, company: Company, shareholder_id: int) -> None:
    await _lock_company(db, company)
    holder = await get_shareholder(db, company, shareholder_id, for_update=True)
    has_lines = await db.scalar(
        select(ShareEventLine.id)
        .where(
            ShareEventLine.company_id == company.id,
            ShareEventLine.shareholder_id == holder.id,
        )
        .limit(1)
    )
    if has_lines is not None:
        raise ShareholderInUseError(
            "aksjonæren er knyttet til hendelser og kan ikke slettes før hendelsene er fjernet"
        )
    await db.execute(
        delete(ShareOpeningHolding).where(
            ShareOpeningHolding.company_id == company.id,
            ShareOpeningHolding.shareholder_id == holder.id,
        )
    )
    for obj in list(db.identity_map.values()):
        if isinstance(obj, ShareClass) and obj.company_id == company.id:
            db.expire(obj, ["opening_holdings"])
    await db.delete(holder)
    await db.flush()


_ALLOWED_DETAIL_KEYS = frozenset(
    {
        "counterparty_orgnr",
        "counterparty_isin",
        "counterparty_share_class",
        "counterparty_shares",
        "counterparty_par_value",
        "parent_orgnr",
        "parent_isin",
        "parent_share_class",
        "parent_shares",
        "parent_par_value",
        "paid_in_capital_change",
        "paid_in_premium_change",
        "own_shares_transferred",
        "deleted_avg_premium",
        "event_time",
    }
)


def _clean_event_details(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate and normalise optional restructuring/ordering metadata on a ShareEvent."""
    if not raw:
        return None
    cleaned: dict[str, Any] = {}
    for key, val in raw.items():
        if key not in _ALLOWED_DETAIL_KEYS or val is None or val == "":
            continue
        if key in (
            "counterparty_orgnr",
            "parent_orgnr",
            "counterparty_isin",
            "parent_isin",
            "counterparty_share_class",
            "parent_share_class",
            "event_time",
        ):
            if not isinstance(val, str) or len(val) > 64:
                raise InvalidAksjonaerDataError(f"ugyldig verdi for {key}")
            reject_nul_chars(val)
            if key in ("counterparty_orgnr", "parent_orgnr"):
                cleaned[key] = validate_shareholder_orgnr(val)
            elif key in ("counterparty_isin", "parent_isin"):
                isin = validate_no_isin(val)
                if isin:
                    cleaned[key] = isin
            elif key in ("counterparty_share_class", "parent_share_class"):
                cleaned[key] = validate_share_class_code(val)
            else:
                tval = validate_event_time(val)
                if tval:
                    cleaned[key] = tval
        elif key in ("counterparty_shares", "parent_shares", "own_shares_transferred"):
            if isinstance(val, bool) or not isinstance(val, int | str):
                raise InvalidAksjonaerDataError(f"ugyldig heltallsverdi for {key}")
            if isinstance(val, str):
                reject_nul_chars(val)
                if len(val) > 64:
                    raise InvalidAksjonaerDataError(f"ugyldig heltallsverdi for {key}")
            try:
                ival = int(val)
            except (TypeError, ValueError) as err:
                raise InvalidAksjonaerDataError(f"ugyldig heltallsverdi for {key}") from err
            if ival < 0:
                raise InvalidAksjonaerDataError(f"{key} kan ikke være negativt")
            require_db_share_count(ival, key)
            cleaned[key] = ival
        elif key in (
            "counterparty_par_value",
            "parent_par_value",
            "paid_in_capital_change",
            "paid_in_premium_change",
            "deleted_avg_premium",
        ):
            if isinstance(val, bool) or not isinstance(val, int | str | Decimal):
                raise InvalidAksjonaerDataError(f"ugyldig beløp for {key}")
            if isinstance(val, str):
                reject_nul_chars(val)
                if len(val) > 64:
                    raise InvalidAksjonaerDataError(f"ugyldig beløp for {key}")
                raw_dec_str = val.strip().replace(",", ".")
            else:
                raw_dec_str = str(val)
            try:
                dval = val if isinstance(val, Decimal) else Decimal(raw_dec_str)
            except InvalidOperation as err:
                raise InvalidAksjonaerDataError(f"ugyldig beløp for {key}") from err
            if not dval.is_finite() or dval < 0:
                raise InvalidAksjonaerDataError(f"{key} må være et ikke-negativt beløp")
            if key in ("counterparty_par_value", "parent_par_value", "deleted_avg_premium"):
                require_db_per_share_decimal(dval, key)
                quant = Decimal("0.000001")
            else:
                require_db_money_decimal(dval, key)
                quant = Decimal("0.01")
            # Always format the quantized value so scientific-notation strings with
            # huge negative exponents (e.g. "1e-999999999") cannot allocate gigabytes.
            rounded = dval.quantize(quant, rounding=ROUND_HALF_UP)
            formatted = format(rounded, "f")
            if "." in formatted:
                formatted = formatted.rstrip("0").rstrip(".") or "0"
            cleaned[key] = formatted
    return cleaned or None


async def create_event(
    db: AsyncSession,
    *,
    company: Company,
    share_class_id: int,
    event_type: str,
    event_date: date,
    subtype: str | None = None,
    description: str | None = None,
    total_shares: int | None = None,
    par_value_after: Decimal | None = None,
    total_amount: Decimal | None = None,
    premium_amount: Decimal | None = None,
    amount_per_share: Decimal | None = None,
    details: dict[str, Any] | None = None,
    lines: list[EventLineInput],
    created_by_user_id: int | None = None,
) -> ShareEvent:
    reject_nul_chars(description)
    try:
        event_enum = EventType(event_type)
        valid_type = event_enum.value
    except ValueError as err:
        raise InvalidAksjonaerDataError("ukjent hendelsestype for aksjeeierboken") from err
    valid_subtype = validate_event_subtype(event_enum, subtype)
    if total_shares is not None and total_shares < 0:
        raise InvalidAksjonaerDataError("antall aksjer på hendelsen kan ikke være negativt")
    require_db_share_count(total_shares, "antall aksjer på hendelsen")
    par_value_after = require_db_per_share_decimal(par_value_after, "pålydende etter hendelsen")
    total_amount = _require_non_negative_decimal(total_amount, "samlet beløp på hendelsen")
    premium_amount = _require_non_negative_decimal(premium_amount, "overkurs på hendelsen")
    amount_per_share = require_db_per_share_decimal(amount_per_share, "beløp per aksje")

    # Canonical Company -> ShareClass -> Shareholder (ASC) lock order prevents
    # delete_share_class / delete_shareholder from racing create_event and
    # silently ON DELETE CASCADE-removing newly inserted ShareEventLine rows.
    await _lock_company(db, company)
    sc = await get_share_class(db, company, share_class_id, for_update=True)
    cleaned_details = _clean_event_details(details)
    if (
        sc.opening_year is not None
        and event_date <= date(sc.opening_year, 12, 31)
        and not has_opening_balance(sc)
    ):
        # An all-zero opening snapshot carries no balances to anchor, so clear
        # the stale opening_year cutoff when an earlier event is recorded.
        sc.opening_year = None

    requires_positive_shares = event_requires_positive_line_shares(event_enum, valid_subtype)
    # Lock every referenced shareholder in ascending ID order and verify tenancy.
    unique_holder_ids = sorted({item.shareholder_id for item in lines})
    if any(not is_valid_db_int32(hid) for hid in unique_holder_ids):
        raise ShareholderNotFoundError("finner ikke aksjonæren")
    if unique_holder_ids:
        locked_holders = list(
            await db.scalars(
                select(Shareholder)
                .where(
                    Shareholder.company_id == company.id,
                    Shareholder.id.in_(unique_holder_ids),
                )
                .order_by(Shareholder.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        if len(locked_holders) != len(unique_holder_ids):
            raise ShareholderNotFoundError("finner ikke aksjonæren")
    normalized_lines: list[
        tuple[EventLineInput, Decimal | None, Decimal | None, Decimal | None]
    ] = []
    for item in lines:
        try:
            EventLineRole(item.role)
        except ValueError as err:
            raise InvalidAksjonaerDataError(
                "rolle på hendelseslinje må være mottaker eller avgiver"
            ) from err
        if item.shares < 0:
            raise InvalidAksjonaerDataError("antall aksjer på en linje kan ikke være negativt")
        require_db_share_count(item.shares, "antall aksjer på en linje")
        if requires_positive_shares and item.shares < 1:
            raise InvalidAksjonaerDataError("antall aksjer på en hendelseslinje må være minst 1")
        norm_amount = _require_non_negative_decimal(item.amount, "beløp på hendelseslinjen")
        norm_premium = _require_non_negative_decimal(
            item.paid_in_premium, "innbetalt overkurs på hendelseslinjen"
        )
        norm_wt = _require_non_negative_decimal(
            item.withholding_tax, "kildeskatt på hendelseslinjen"
        )
        if item.withholding_tax_country:
            validate_country_code(item.withholding_tax_country)
        if item.withholding_tax_rate is not None and not (0 <= item.withholding_tax_rate <= 100):
            raise InvalidAksjonaerDataError("kildeskatt-prosent må være mellom 0 og 100")
        if item.counterparty_national_id:
            validate_national_id(item.counterparty_national_id)
        if item.counterparty_orgnr:
            validate_shareholder_orgnr(item.counterparty_orgnr)
        normalized_lines.append((item, norm_amount, norm_premium, norm_wt))

    event = ShareEvent(
        company_id=company.id,
        share_class_id=sc.id,
        event_type=valid_type,
        subtype=valid_subtype,
        event_date=event_date,
        description=(description or "").strip() or None,
        total_shares=total_shares,
        par_value_after=par_value_after,
        total_amount=total_amount,
        premium_amount=premium_amount,
        amount_per_share=amount_per_share,
        details=cleaned_details,
        created_by_user_id=created_by_user_id,
    )
    db.add(event)
    await db.flush()

    for item, norm_amount, norm_premium, norm_wt in normalized_lines:
        db.add(
            ShareEventLine(
                company_id=company.id,
                event_id=event.id,
                shareholder_id=item.shareholder_id,
                role=item.role,
                shares=item.shares,
                amount=norm_amount,
                paid_in_premium=norm_premium,
                withholding_tax=norm_wt,
                withholding_tax_rate=item.withholding_tax_rate,
                withholding_tax_country=(item.withholding_tax_country or "").strip().upper()
                or None,
                counterparty_national_id=(
                    validate_national_id(item.counterparty_national_id)
                    if item.counterparty_national_id
                    else None
                ),
                counterparty_orgnr=(
                    validate_shareholder_orgnr(item.counterparty_orgnr)
                    if item.counterparty_orgnr
                    else None
                ),
            )
        )
    await db.flush()
    return await get_event(db, company, event.id)


async def delete_event(db: AsyncSession, *, company: Company, event_id: int) -> None:
    await _lock_company(db, company)
    event = await get_event(db, company, event_id, for_update=True)
    await db.delete(event)
    await db.flush()


async def ledger_share_capital_for_year(
    db: AsyncSession, company: Company, year: int
) -> Decimal | None:
    """Closing credit balance of account 2000 (Aksjekapital) in ``year``, or None if empty."""
    row = (
        await db.execute(
            select(
                func.count(TransactionLine.id),
                func.coalesce(func.sum(TransactionLine.credit - TransactionLine.debit), 0),
            )
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number == _SHARE_CAPITAL_ACCOUNT,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= date(year, 12, 31),
            )
        )
    ).one()
    count, balance = int(row[0] or 0), Decimal(str(row[1] or 0))
    if count == 0:
        return None
    return balance.quantize(Decimal("0.01"))


async def list_booked_dividends_for_year(
    db: AsyncSession, company: Company, year: int
) -> list[DividendDecision]:
    """Resolved AS dividends from ``/laan/`` whose decision date falls in ``year``.

    Skatteetaten requires dividends to be reported on RF-1086 in the income year
    of the general meeting decision (vedtaksåret), not the fiscal year the profit
    came from. Draft and reversed decisions are excluded.
    """
    active_statuses = (
        DividendStatus.AVSATT.value,
        DividendStatus.DELVIS_UTBETALT.value,
        DividendStatus.UTBETALT.value,
    )
    rows = await db.scalars(
        select(DividendDecision)
        .where(
            DividendDecision.company_id == company.id,
            DividendDecision.decision_date >= date(year, 1, 1),
            DividendDecision.decision_date <= date(year, 12, 31),
            DividendDecision.status.in_(active_statuses),
        )
        .order_by(DividendDecision.decision_date, DividendDecision.id)
    )
    return list(rows)


last_day = income_year_last_day


def is_year_over(company: Company, year: int, today: date) -> bool:
    """Whether ``year`` has ended so Aksjonærregisteroppgaven (RF-1086) may be submitted."""
    return today > last_day(company, year)
