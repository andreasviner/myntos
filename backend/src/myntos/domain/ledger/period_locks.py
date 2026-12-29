"""Monthly period locking (periodelås) for Norwegian bookkeeping control.

Complements financial-year closing (:mod:`myntos.domain.arsoppgjor.closing`):
after filing an MVA termin or finishing monthly bank reconciliation, an admin
or owner can lock individual months (or every month up to and including a
selected month) so nobody accidentally posts a new voucher or reversal dated in
that month.

Every posting and reversal path runs through :func:`require_period_open`
(either via :func:`myntos.domain.ledger.service.ensure_financial_year` when a
posting date is passed, or directly where a fixed year-start/year-end voucher
is posted), refusing any locked month with :class:`PeriodLockedError` (HTTP 409
``period_locked``).

Unlocking always requires a non-empty written reason recorded permanently in
:class:`PeriodLockEvent`, matching bokføringsloven's traceability expectation
(sporbarhet). Nothing here commits; the request owns the transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.core.clock import as_utc, utc_now
from myntos.domain.arsoppgjor.errors import FinancialYearNotFoundError
from myntos.domain.ledger.errors import (
    ClosedFinancialYearError,
    InvalidPeriodMonthError,
    PeriodLockConflictError,
    PeriodLockedError,
    UnlockReasonRequiredError,
)
from myntos.domain.ledger.lookups import user_names_by_id as _user_names
from myntos.domain.ledger.models import (
    Company,
    FinancialYear,
    Journal,
    PeriodLock,
    PeriodLockAction,
    PeriodLockEvent,
    Transaction,
)

__all__ = [
    "MonthLockStatus",
    "PeriodLock",
    "PeriodLockAction",
    "PeriodLockEvent",
    "PeriodLockEventView",
    "PeriodLockOverview",
    "check_date_postable_readonly",
    "is_period_locked",
    "lock_month",
    "lock_up_to",
    "overview",
    "require_period_open",
    "unlock_month",
]

MAX_REASON_LENGTH = 1000


@dataclass(frozen=True)
class MonthLockStatus:
    year: int
    month: int
    period: str
    locked: bool
    locked_at: datetime | None
    locked_by_name: str | None
    unlocked_at: datetime | None
    unlocked_by_name: str | None
    last_reason: str | None
    voucher_count: int


@dataclass(frozen=True)
class PeriodLockEventView:
    id: int
    year: int
    month: int
    period: str
    action: str
    occurred_at: datetime
    actor_name: str | None
    reason: str | None


@dataclass(frozen=True)
class PeriodLockOverview:
    year: int
    year_closed: bool
    available_years: list[int]
    months: list[MonthLockStatus]
    events: list[PeriodLockEventView]


def validate_year_month(year: int, month: int) -> None:
    if not 2000 <= year <= 2100:
        raise InvalidPeriodMonthError(f"året {year} er utenfor gyldig område (2000-2100)")
    if not 1 <= month <= 12:
        raise InvalidPeriodMonthError(f"måneden må være mellom 1 og 12, ikke {month}")


def _period_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _locked_message(year: int, month: int) -> str:
    period = _period_key(year, month)
    return (
        f"perioden {period} er låst. En administrator eller eier må låse den opp med en "
        "begrunnelse under Periodelås før noe kan føres eller reverseres i denne måneden"
    )


async def is_period_locked(db: AsyncSession, *, company: Company, year: int, month: int) -> bool:
    """Return True when ``(year, month)`` is currently locked for ``company``."""
    locked_at = await db.scalar(
        select(PeriodLock.locked_at).where(
            PeriodLock.company_id == company.id,
            PeriodLock.year == year,
            PeriodLock.month == month,
        )
    )
    return locked_at is not None


async def require_period_open(db: AsyncSession, *, company: Company, on: date) -> None:
    """Raise :class:`PeriodLockedError` if the month of ``on`` is locked.

    Single posting chokepoint called by ``ensure_financial_year`` and every
    direct voucher/reversal poster so no entry can land in a locked month.
    """
    if await is_period_locked(db, company=company, year=on.year, month=on.month):
        raise PeriodLockedError(_locked_message(on.year, on.month))


async def check_date_postable_readonly(db: AsyncSession, company: Company, on: date) -> str | None:
    """Read-only posting-date guard for import ``dry_run`` previews.

    Mirrors the dissolution, closed-year, earliest-year, and monthly period-lock
    checks performed during actual booking without creating any financial year.
    """
    wound_up = company.wound_up_on
    if wound_up is not None and (on.year > wound_up.year or on > wound_up):
        return (
            f"selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
            "det går ikke an å føre etter det"
        )
    if on.year > 2100:
        return f"regnskapsåret {on.year} er utenfor gyldig område (til og med 2100)"
    existing = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == on.year,
        )
    )
    if existing is not None:
        if existing.closed_at is not None:
            return f"regnskapsåret {on.year} er avsluttet"
    else:
        earliest = await db.scalar(
            select(func.min(FinancialYear.year)).where(FinancialYear.company_id == company.id)
        )
        if earliest is not None and on.year < int(earliest):
            return (
                f"selskapets første regnskapsår i {brand_name()} er {int(earliest)}; "
                f"det går ikke an å føre på {on.year}"
            )
    if await is_period_locked(db, company=company, year=on.year, month=on.month):
        return (
            f"perioden {on.year:04d}-{on.month:02d} er låst. Lås den opp under Periodelås "
            "før du bokfører i denne måneden"
        )
    return None


async def _require_open_financial_year(
    db: AsyncSession, company: Company, year: int
) -> FinancialYear:
    # Acquire FOR UPDATE (no-op on SQLite) so locking/unlocking a month waits
    # for in-flight voucher postings (which hold FOR SHARE via
    # ensure_financial_year) to finish, and new postings wait until the lock
    # commits before checking require_period_open.
    financial_year = await db.scalar(
        select(FinancialYear)
        .where(FinancialYear.company_id == company.id, FinancialYear.year == year)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if financial_year is None:
        raise FinancialYearNotFoundError(
            f"selskapet har ikke noe regnskapsår {year} i {brand_name()}"
        )
    if financial_year.closed_at is not None:
        raise ClosedFinancialYearError(
            f"regnskapsåret {year} er avsluttet. Gjenåpne året under Årsavslutning først"
        )
    return financial_year


async def _lock_one_month(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    user_id: int | None,
    note: str | None,
    now: datetime,
) -> tuple[PeriodLock, bool]:
    """Lock ``(year, month)`` if not already locked. Returns ``(row, changed)``."""
    row = await db.scalar(
        select(PeriodLock)
        .where(
            PeriodLock.company_id == company.id,
            PeriodLock.year == year,
            PeriodLock.month == month,
        )
        .execution_options(populate_existing=True)
    )
    if row is not None and row.is_locked:
        return row, False

    cleaned_note = (note or "").replace("\x00", "").strip()[:MAX_REASON_LENGTH] or None
    if row is None:
        row = PeriodLock(
            company_id=company.id,
            year=year,
            month=month,
            locked_at=now,
            locked_by_user_id=user_id,
            unlocked_at=None,
            unlocked_by_user_id=None,
            reason=cleaned_note,
        )
        db.add(row)
    else:
        row.locked_at = now
        row.locked_by_user_id = user_id
        row.unlocked_at = None
        row.unlocked_by_user_id = None
        row.reason = cleaned_note

    db.add(
        PeriodLockEvent(
            company_id=company.id,
            year=year,
            month=month,
            action=PeriodLockAction.LAAST.value,
            occurred_at=now,
            user_id=user_id,
            reason=cleaned_note,
        )
    )
    await db.flush()
    return row, True


async def lock_month(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    user_id: int | None = None,
    note: str | None = None,
) -> PeriodLock:
    """Lock a single calendar month of an open financial year."""
    validate_year_month(year, month)
    await _require_open_financial_year(db, company, year)
    row, changed = await _lock_one_month(
        db, company=company, year=year, month=month, user_id=user_id, note=note, now=utc_now()
    )
    if not changed:
        raise PeriodLockConflictError(f"perioden {_period_key(year, month)} er allerede låst")
    return row


async def lock_up_to(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    through_month: int,
    user_id: int | None = None,
    note: str | None = None,
) -> list[PeriodLock]:
    """Lock every open month from January up to and including ``through_month``.

    Convenience for locking after MVA termin filing or quarterly reconciliation:
    months already locked are kept untouched (no duplicate lock events), and
    every open month in ``1..through_month`` is locked with one timestamp.
    """
    validate_year_month(year, through_month)
    await _require_open_financial_year(db, company, year)
    now = utc_now()
    locked_now: list[PeriodLock] = []
    for month in range(1, through_month + 1):
        row, changed = await _lock_one_month(
            db, company=company, year=year, month=month, user_id=user_id, note=note, now=now
        )
        if changed:
            locked_now.append(row)
    if not locked_now:
        raise PeriodLockConflictError(
            f"alle månedene til og med {_period_key(year, through_month)} er allerede låst"
        )
    return locked_now


async def unlock_month(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    month: int,
    reason: str,
    user_id: int | None = None,
) -> PeriodLock:
    """Unlock a locked month and record the mandatory written reason."""
    validate_year_month(year, month)
    await _require_open_financial_year(db, company, year)
    cleaned = reason.replace("\x00", "").strip()
    if not cleaned:
        raise UnlockReasonRequiredError(
            "opplåsing av en låst periode krever en skriftlig begrunnelse som lagres i loggen"
        )
    cleaned = cleaned[:MAX_REASON_LENGTH]
    row = await db.scalar(
        select(PeriodLock)
        .where(
            PeriodLock.company_id == company.id,
            PeriodLock.year == year,
            PeriodLock.month == month,
        )
        .execution_options(populate_existing=True)
    )
    if row is None or not row.is_locked:
        raise PeriodLockConflictError(f"perioden {_period_key(year, month)} er ikke låst")

    now = utc_now()
    row.locked_at = None
    row.unlocked_at = now
    row.unlocked_by_user_id = user_id
    row.reason = cleaned
    db.add(
        PeriodLockEvent(
            company_id=company.id,
            year=year,
            month=month,
            action=PeriodLockAction.LAAST_OPP.value,
            occurred_at=now,
            user_id=user_id,
            reason=cleaned,
        )
    )
    await db.flush()
    return row


async def overview(
    db: AsyncSession, *, company: Company, year: int | None = None, fallback_year: int | None = None
) -> PeriodLockOverview:
    """Return the 12-month lock grid for ``year`` and the company's lock/unlock history."""
    years = list(
        await db.scalars(
            select(FinancialYear)
            .where(FinancialYear.company_id == company.id)
            .order_by(FinancialYear.year.desc())
        )
    )
    available_years = [fy.year for fy in years]
    if year is None:
        chosen_year = available_years[0] if available_years else (fallback_year or utc_now().year)
    else:
        validate_year_month(year, 1)
        chosen_year = year

    fy_by_year = {fy.year: fy for fy in years}
    selected_fy = fy_by_year.get(chosen_year)
    year_closed = selected_fy is not None and selected_fy.closed_at is not None

    locks = list(
        await db.scalars(
            select(PeriodLock).where(
                PeriodLock.company_id == company.id,
                PeriodLock.year == chosen_year,
            )
        )
    )
    lock_by_month = {lock.month: lock for lock in locks}

    counts_rows = await db.execute(
        select(Transaction.period, func.count(Transaction.id))
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.financial_year == chosen_year,
            Transaction.posted_at.is_not(None),
        )
        .group_by(Transaction.period)
    )
    counts = {int(period): int(count) for period, count in counts_rows}

    events = list(
        await db.scalars(
            select(PeriodLockEvent)
            .where(PeriodLockEvent.company_id == company.id)
            .order_by(PeriodLockEvent.occurred_at.desc(), PeriodLockEvent.id.desc())
            .limit(200)
        )
    )

    user_ids: set[int] = set()
    for lock in locks:
        if lock.locked_by_user_id is not None:
            user_ids.add(lock.locked_by_user_id)
        if lock.unlocked_by_user_id is not None:
            user_ids.add(lock.unlocked_by_user_id)
    for event in events:
        if event.user_id is not None:
            user_ids.add(event.user_id)
    names = await _user_names(db, user_ids)

    months: list[MonthLockStatus] = []
    for month in range(1, 13):
        month_lock = lock_by_month.get(month)
        months.append(
            MonthLockStatus(
                year=chosen_year,
                month=month,
                period=_period_key(chosen_year, month),
                locked=month_lock.is_locked if month_lock is not None else False,
                locked_at=as_utc(month_lock.locked_at)
                if month_lock and month_lock.locked_at
                else None,
                locked_by_name=(
                    names.get(month_lock.locked_by_user_id)
                    if month_lock and month_lock.locked_by_user_id is not None
                    else None
                ),
                unlocked_at=as_utc(month_lock.unlocked_at)
                if month_lock and month_lock.unlocked_at
                else None,
                unlocked_by_name=(
                    names.get(month_lock.unlocked_by_user_id)
                    if month_lock and month_lock.unlocked_by_user_id is not None
                    else None
                ),
                last_reason=month_lock.reason if month_lock is not None else None,
                voucher_count=counts.get(month, 0),
            )
        )

    event_views = [
        PeriodLockEventView(
            id=event.id,
            year=event.year,
            month=event.month,
            period=_period_key(event.year, event.month),
            action=event.action,
            occurred_at=as_utc(event.occurred_at),
            actor_name=names.get(event.user_id) if event.user_id is not None else None,
            reason=event.reason,
        )
        for event in events
    ]
    return PeriodLockOverview(
        year=chosen_year,
        year_closed=year_closed,
        available_years=available_years,
        months=months,
        events=event_views,
    )
