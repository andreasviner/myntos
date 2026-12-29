"""Financial-year lookup and opening helpers for the ledger service."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.brand import brand_name
from myntos.domain.ledger import kontoplan, period_locks
from myntos.domain.ledger.chart import TAX_CODES_BY_CODE
from myntos.domain.ledger.errors import ClosedFinancialYearError, PeriodOutsideBooksError
from myntos.domain.ledger.models import (
    Account,
    AccountGrouping,
    Company,
    FinancialYear,
    TaxCode,
)
from myntos.saft import codes as saft_codes

from ._common import FIRST_FINANCIAL_YEAR_MAX, _seeded_tax_rate_valid_from

# --- Financial years ------------------------------------------------------------


async def first_financial_year_for(db: AsyncSession, company_id: int) -> int | None:
    """Earliest financial year open for ``company_id``, or ``None`` if none exist."""
    earliest = await db.scalar(
        select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company_id)
    )
    return None if earliest is None else int(earliest)


async def first_financial_years_by_company(
    db: AsyncSession, company_ids: Sequence[int]
) -> dict[int, int]:
    """Earliest financial year per company, in one query for ``GET /companies``."""
    if not company_ids:
        return {}
    rows = await db.execute(
        select(FinancialYear.company_id, func.min(FinancialYear.year))
        .where(FinancialYear.company_id.in_(list(company_ids)))
        .group_by(FinancialYear.company_id)
    )
    return {
        int(company_id): int(earliest)
        for company_id, earliest in rows.tuples()
        if earliest is not None
    }


async def _open_financial_year(db: AsyncSession, company: Company, year: int) -> FinancialYear:
    """Create a financial year and this year's grouping for every account.

    The grouping rows are the reason this is not a one-liner: the
    næringsspesifikasjon mapping is *per financial year* with history retained,
    so a year opened without them would export without a mapping and fail
    SAF-T validation at the worst possible moment.
    """
    financial_year = FinancialYear(
        company_id=company.id,
        year=year,
        start_date=date(year, 1, 1),
        end_date=date(year, 12, 31),
    )
    db.add(financial_year)

    accounts = list(await db.scalars(select(Account).where(Account.company_id == company.id)))
    # The latest earlier year's row per account, which is what carries a
    # person's choice forward. This used to look every account up in the seed
    # chart, which was right only while the seed was the whole kontoplan; the
    # first account somebody added would have made opening the next year raise.
    previous: dict[int, AccountGrouping] = {}
    for grouping in await db.scalars(
        select(AccountGrouping)
        .join(Account, Account.id == AccountGrouping.account_id)
        .where(Account.company_id == company.id, AccountGrouping.financial_year < year)
        .order_by(AccountGrouping.financial_year)
    ):
        previous[grouping.account_id] = grouping
    # When opening a year *earlier* than the existing books, there is no earlier
    # row to inherit from. Fall back to the earliest later year's row when its
    # pair is valid for ``year`` so user-chosen groupings on custom accounts
    # carry backwards too.
    for grouping in await db.scalars(
        select(AccountGrouping)
        .join(Account, Account.id == AccountGrouping.account_id)
        .where(Account.company_id == company.id, AccountGrouping.financial_year > year)
        .order_by(AccountGrouping.financial_year)
    ):
        if grouping.account_id not in previous and saft_codes.is_choosable_grouping(
            year, grouping.grouping_category, grouping.grouping_code
        ):
            previous[grouping.account_id] = grouping
    for account in accounts:
        db.add(kontoplan.grouping_for_new_year(account, previous.get(account.id), year))
    await db.flush()
    return financial_year


async def ensure_financial_year(
    db: AsyncSession,
    company: Company,
    year: int,
    *,
    on: date | None = None,
    lock: bool = False,
) -> FinancialYear:
    """The company's financial year, opening it on demand.

    Refuses a year before the company's first one: the seeded VAT rates are
    only claimed to be valid from then, and posting into a period whose rates
    we never knew would snapshot an invented rate onto the entry.

    Refuses anything after a wound-up company's last day
    (``company.wound_up_on``): a year after it, and, when the caller passes the
    voucher's date as ``on``, a day after it in the last year. That year ends
    on the last day, not on 31 December, and a voucher dated past its end would
    be in no period the SAF-T file or the næringsspesifikasjon can report.
    """
    wound_up = company.wound_up_on
    if wound_up is not None and (year > wound_up.year or (on is not None and on > wound_up)):
        raise PeriodOutsideBooksError(
            f"selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
            "det går ikke an å føre etter det"
        )
    if year > FIRST_FINANCIAL_YEAR_MAX:
        raise PeriodOutsideBooksError(
            f"regnskapsåret {year} er utenfor gyldig område (til og med {FIRST_FINANCIAL_YEAR_MAX})"
        )
    stmt = select(FinancialYear).where(
        FinancialYear.company_id == company.id, FinancialYear.year == year
    )
    if on is not None or lock:
        # Acquire FOR SHARE (no-op on SQLite) whenever a voucher is about to be
        # posted into this year so concurrent close_year (FOR UPDATE) waits for
        # in-flight voucher postings to commit before computing the closing plan,
        # and new postings wait until close_year commits and see closed_at set.
        stmt = stmt.with_for_update(read=True).execution_options(populate_existing=True)
    existing = await db.scalar(stmt)
    if existing is not None:
        if existing.closed_at is not None:
            raise ClosedFinancialYearError(f"regnskapsåret {year} er avsluttet")
        if on is not None:
            await period_locks.require_period_open(db, company=company, on=on)
        return existing

    earliest = await db.scalar(
        select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
    )
    if earliest is not None and year < int(earliest):
        raise PeriodOutsideBooksError(
            f"selskapets første regnskapsår i {brand_name()} er {int(earliest)}; "
            f"det går ikke an å føre på {year}"
        )
    if on is not None:
        await period_locks.require_period_open(db, company=company, on=on)
    try:
        async with db.begin_nested():
            return await _open_financial_year(db, company, year)
    except IntegrityError:
        concurrent = await db.scalar(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if concurrent is None:
            raise
        if concurrent.closed_at is not None:
            raise ClosedFinancialYearError(f"regnskapsåret {year} er avsluttet") from None
        if on is not None:
            await period_locks.require_period_open(db, company=company, on=on)
        return concurrent


async def extend_observed_tax_rates(
    db: AsyncSession,
    company: Company,
    *,
    first: int,
    old_first: int,
    observed_rates: Mapping[str, set[Decimal]],
) -> None:
    """Carry seeded/initial VAT rates back to ``first`` when streamed files proved them.

    Called by :mod:`myntos.saft.move` after streaming years before ``old_first``
    one at a time: :func:`open_earlier_years` already moved 0 % codes to
    ``first`` and positive seeded codes back to 2022-01-01 upfront, and this
    finishes the pre-2022 (or custom-code) extension once every earlier year's
    lines have been seen without needing a second pass over the files.
    """
    if not observed_rates or first >= old_first:
        return
    old_start = date(old_first, 1, 1)
    new_start = date(first, 1, 1)
    tax_codes = list(
        await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    )
    for tax_code in tax_codes:
        seed = TAX_CODES_BY_CODE.get(tax_code.code)
        eligible_starts = {old_start}
        if seed is not None:
            eligible_starts.add(_seeded_tax_rate_valid_from(old_first, seed.rate))
            eligible_starts.add(_seeded_tax_rate_valid_from(first, seed.rate))
        candidates = [
            rate
            for rate in tax_code.rates
            if rate.valid_to is None and rate.valid_from in eligible_starts
        ]
        if len(candidates) != 1:
            continue
        rate = candidates[0]
        if observed_rates.get(tax_code.code) != {rate.rate}:
            continue
        if new_start >= rate.valid_from:
            continue
        conflicts = any(
            other.id != rate.id and (other.valid_to is None or other.valid_to >= new_start)
            for other in tax_code.rates
        )
        if conflicts:
            continue
        rate.valid_from = new_start


async def open_earlier_years(
    db: AsyncSession,
    company: Company,
    first: int,
    *,
    observed_rates: Mapping[str, set[Decimal]] | None = None,
) -> list[int]:
    """Open every year from ``first`` up to the company's first one, for the books brought over.

    Only for :mod:`myntos.saft.move`, which brings earlier years over from the
    previous program's SAF-T files: everything else is refused a year before
    the first (:func:`ensure_financial_year`). Two things that rule protects are
    taken care of here instead:

    - **The VAT rates.** Norway's current standard VAT rates (25 / 15 / 12 /
      11.11 %) have been continuously in force since 2022-01-01 (and 0 % codes
      have always been 0 %), so seeded standard rates always move back to
      :func:`_seeded_tax_rate_valid_from` (``date(first, 1, 1)`` for 0 % codes
      and ``max(date(first, 1, 1), date(2022, 1, 1))`` for positive codes).
      Claiming today's positive rates before 2022 would still be a fabrication
      (the low rate was 8 % and then 6 % for most of 2020 and 2021), so pre-2022
      positive coverage is carried back to ``first`` only when the imported
      files prove that exact rate on every line carrying the code
      (``observed_rates``, by code, as fractions). A pre-2022 positive code the
      files did not use, or used at another rate, keeps its 2022-01-01 floor,
      and a new entry with it before 2022 is refused rather than given an
      invented rate. The imported lines carry the rate the file reported
      whatever happens here. Only a code's open-ended seeded row moves (never
      overlapping or colliding with custom historical intervals).
    - **The seeded accounts**, dated the first year's 1 January as the seed is,
      move back with it, so the chart says they were there for the years they
      are used in.

    No floor on how far back: the years are the person's books, and what they
    can bring is what their old program can export.

    Returns the years opened, oldest first. Nothing is opened when ``first`` is
    not before the first year.
    """
    earliest = await db.scalar(
        select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
    )
    if earliest is None or first >= int(earliest):
        return []
    old_first_year = int(earliest)
    old_start = date(old_first_year, 1, 1)
    new_start = date(first, 1, 1)
    seen = observed_rates or {}
    tax_codes = list(
        await db.scalars(
            select(TaxCode)
            .where(TaxCode.company_id == company.id)
            .options(selectinload(TaxCode.rates))
        )
    )
    for tax_code in tax_codes:
        seed = TAX_CODES_BY_CODE.get(tax_code.code)
        old_starts = {old_start}
        if seed is not None:
            old_starts.add(_seeded_tax_rate_valid_from(old_first_year, seed.rate))
        candidates = [
            rate
            for rate in tax_code.rates
            if rate.valid_to is None and rate.valid_from in old_starts
        ]
        if len(candidates) != 1:
            continue
        rate = candidates[0]
        if seen.get(tax_code.code) == {rate.rate}:
            target_start = new_start
        elif seed is not None and rate.rate == seed.rate:
            target_start = _seeded_tax_rate_valid_from(first, seed.rate)
        else:
            continue
        if target_start >= rate.valid_from:
            continue
        # Leave custom intervals alone rather than overlapping or colliding with
        # the unique (tax_code_id, valid_from) constraint.
        conflicts = any(
            other.id != rate.id and (other.valid_to is None or other.valid_to >= target_start)
            for other in tax_code.rates
        )
        if conflicts:
            continue
        rate.valid_from = target_start
    for account in await db.scalars(
        select(Account).where(Account.company_id == company.id, Account.created_date == old_start)
    ):
        account.created_date = new_start
    opened: list[int] = []
    for year in range(first, int(earliest)):
        await _open_financial_year(db, company, year)
        opened.append(year)
    return opened
