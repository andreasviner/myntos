"""Financial-year, period-lock, and reversibility guards for manual vouchers."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.brand import brand_name
from myntos.domain.arsoppgjor.findings import Finding, feil, merknad
from myntos.domain.ledger import period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.errors import (
    AlreadyReversedError,
    CannotReverseHereError,
    ClosedFinancialYearError,
    PeriodLockedError,
)
from myntos.domain.ledger.models import Company, FinancialYear, Transaction


async def _year_findings(db: AsyncSession, company: Company, day: date) -> list[Finding]:
    """Whether ``day`` falls in a year and month that take vouchers, read without opening one.

    The same rules :func:`~myntos.domain.ledger.service.ensure_financial_year`
    enforces when the voucher is posted (dissolution, closed year, earliest
    year, and monthly period lock), asked here without side effects because the
    review stores nothing.
    """
    wound_up = company.wound_up_on
    if wound_up is not None and (day.year > wound_up.year or day > wound_up):
        return [
            feil(
                "selskap_opplost",
                f"Selskapet er oppløst, og regnskapet sluttet {wound_up:%d.%m.%Y}; "
                "det går ikke an å føre etter det.",
            )
        ]
    if day.year > ledger_service.FIRST_FINANCIAL_YEAR_MAX:
        return [
            feil(
                "ugyldig_aar",
                f"Regnskapsåret {day.year} er utenfor gyldig område "
                f"(til og med {ledger_service.FIRST_FINANCIAL_YEAR_MAX}).",
            )
        ]
    years = {
        row.year: row
        for row in await db.scalars(
            select(FinancialYear).where(FinancialYear.company_id == company.id)
        )
    }
    found = years.get(day.year)
    findings: list[Finding] = []
    if found is not None:
        if found.closed_at is not None:
            return [
                feil(
                    "aar_avsluttet",
                    f"Regnskapsåret {day.year} er avsluttet, og et avsluttet år tar ikke imot "
                    "bilag. Hører justeringen til det året, gjenåpne det under Årsavslutning "
                    "først. Er årsregnskapet fastsatt, føres rettingen i inneværende år.",
                )
            ]
    elif years and day.year < min(years):
        return [
            feil(
                "foer_forste_aar",
                f"Selskapets første regnskapsår i {brand_name()} er {min(years)}, så det går ikke "
                f"an å føre på {day.year}. Det som skjedde før, hører hjemme i inngående balanse.",
            )
        ]
    else:
        findings.append(
            merknad(
                "aar_ikke_aapnet",
                f"Regnskapsåret {day.year} er ikke åpnet i {brand_name()} ennå. Det åpnes når "
                "bilaget føres.",
            )
        )

    if await period_locks.is_period_locked(db, company=company, year=day.year, month=day.month):
        findings.append(
            feil(
                "periode_laast",
                f"Perioden {day.year:04d}-{day.month:02d} er låst (periodelås). "
                "Lås opp perioden under Periodelås før du bokfører i denne måneden.",
            )
        )
    return findings


async def _why_not_reversible(
    db: AsyncSession, company: Company, original: Transaction
) -> tuple[str, str, type[Exception]] | None:
    """``(finding code, message, error)`` when ``original`` cannot be reversed now."""
    if original.reverses_transaction_pk is not None:
        return (
            "reversering_kan_ikke_rettes",
            f"Bilag {original.transaction_id} er selv en reversering. Den reverseres ikke; før "
            "det som skal stå, som et nytt manuelt bilag.",
            CannotReverseHereError,
        )
    already = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == original.id)
    )
    if already is not None:
        return (
            "allerede_reversert",
            f"Bilag {original.transaction_id} er allerede reversert eller rettet. Rett det "
            "nyeste bilaget i stedet.",
            AlreadyReversedError,
        )
    orig_years = sorted(
        {original.financial_year, original.gl_posting_date.year, original.transaction_date.year}
    )
    closed_year = await db.scalar(
        select(FinancialYear.year)
        .where(
            FinancialYear.company_id == company.id,
            FinancialYear.year.in_(orig_years),
            FinancialYear.closed_at.is_not(None),
        )
        .order_by(FinancialYear.year.asc())
        .limit(1)
    )
    if closed_year is not None:
        return (
            "originalens_aar_avsluttet",
            f"Bilag {original.transaction_id} er i regnskapsåret {int(closed_year)}, som "
            "er avsluttet, og reverseringen skal stå i samme periode. Før rettingen som et nytt "
            "manuelt bilag i inneværende år, eller gjenåpne året under Årsavslutning.",
            ClosedFinancialYearError,
        )
    for check_day in sorted({original.gl_posting_date, original.transaction_date}):
        if await period_locks.is_period_locked(
            db, company=company, year=check_day.year, month=check_day.month
        ):
            period = f"{check_day.year:04d}-{check_day.month:02d}"
            return (
                "periode_laast",
                f"Perioden {period} er låst. En administrator eller eier må låse den opp med en "
                "begrunnelse under Periodelås før bilaget kan reverseres i denne måneden.",
                PeriodLockedError,
            )
    return None


async def _lock_voucher_years(
    db: AsyncSession,
    company: Company,
    dates: set[date],
    extra_years: set[int] | None = None,
) -> dict[int, FinancialYear]:
    """Lock all touched financial years FOR SHARE in ascending year order before Journal locks."""
    all_years = sorted({*(d.year for d in dates), *(extra_years or ())})
    years_by_num: dict[int, FinancialYear] = {}
    for yr in all_years:
        days_in_yr = sorted(d for d in dates if d.year == yr)
        if days_in_yr:
            for guard_day in days_in_yr:
                years_by_num[yr] = await ledger_service.ensure_financial_year(
                    db, company, yr, on=guard_day
                )
        else:
            years_by_num[yr] = await ledger_service.ensure_financial_year(
                db, company, yr, lock=True
            )
    return years_by_num
