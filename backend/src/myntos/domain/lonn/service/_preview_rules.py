"""Focused payroll preview, tax-card, proration, duplicate-run, and June-leaver rules."""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableKind,
    PayrollVariableLine,
)
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.domain.lonn.tax_card_models import EmployeeTaxCard

from .feriepenger import standing_feriepenger_adjustments_by_employee


@dataclass(frozen=True)
class ResolvedTaxCard:
    """Effective tax card for one employee in a specific ``(year, month)`` payroll run."""

    card_type: SkattekortType
    tabellnummer: str | None
    prosent: Decimal | None
    frikort_belop: Decimal | None
    warning: str | None
    frikort_brukt: Decimal = ZERO


def _loaded_tax_cards(emp: Employee) -> list[EmployeeTaxCard]:
    """Return loaded ``EmployeeTaxCard`` rows without triggering async lazy IO."""
    state = sa_inspect(emp, raiseerr=False)
    if state is not None and "tax_cards" in state.unloaded:
        return []
    cards = getattr(emp, "tax_cards", None)
    return list(cards) if cards else []


def _resolve_from_card_fields(
    emp_name: str,
    *,
    raw_type: SkattekortType,
    card_year: int | None,
    tabellnummer: str | None,
    prosent: Decimal | None,
    frikort_belop: Decimal | None,
    frikort_brukt: Decimal,
    year: int,
    month: int,
) -> ResolvedTaxCard:
    """Apply Norwegian statutory year/January carryover rules to one tax-card snapshot."""
    if raw_type is SkattekortType.MANGLER:
        return ResolvedTaxCard(
            card_type=SkattekortType.MANGLER,
            tabellnummer=None,
            prosent=None,
            frikort_belop=None,
            warning=(
                f"{emp_name} mangler registrert skattekort: det trekkes 50 % skatt "
                "(skattebetalingsloven § 5-5)."
            ),
        )

    if card_year is None or card_year == year:
        return ResolvedTaxCard(
            card_type=raw_type,
            tabellnummer=tabellnummer,
            prosent=prosent,
            frikort_belop=frikort_belop,
            warning=None,
            frikort_brukt=frikort_brukt,
        )

    if month == 1 and card_year == year - 1:
        if raw_type in (SkattekortType.TABELLKORT, SkattekortType.PROSENTKORT):
            return ResolvedTaxCard(
                card_type=raw_type,
                tabellnummer=tabellnummer,
                prosent=prosent,
                frikort_belop=None,
                warning=(
                    f"{emp_name} mangler skattekort for {year}: fjorårets skattekort "
                    f"({card_year}) brukes midlertidig i januar. Hent eller oppdater "
                    f"skattekort for {year} før februar."
                ),
            )
        if raw_type is SkattekortType.FRIKORT:
            return ResolvedTaxCard(
                card_type=SkattekortType.MANGLER,
                tabellnummer=None,
                prosent=None,
                frikort_belop=None,
                warning=(
                    f"{emp_name} har kun frikort fra {card_year} og mangler skattekort "
                    f"for {year}: fjorårets frikort kan ikke gjenbrukes, så det trekkes 50 % "
                    f"skatt (skattebetalingsloven § 5-5). Hent eller oppdater skattekort for "
                    f"{year}."
                ),
            )
        return ResolvedTaxCard(
            card_type=SkattekortType.MANGLER,
            tabellnummer=None,
            prosent=None,
            frikort_belop=None,
            warning=(
                f"{emp_name} har kildeskattkort fra {card_year} og mangler skattekort "
                f"for {year}: det trekkes 50 % skatt (skattebetalingsloven § 5-5). "
                f"Hent eller oppdater skattekort for {year}."
            ),
        )

    return ResolvedTaxCard(
        card_type=SkattekortType.MANGLER,
        tabellnummer=None,
        prosent=None,
        frikort_belop=None,
        warning=(
            f"{emp_name} har skattekort for {card_year}, ikke {year}: det trekkes 50 % "
            f"skatt (skattebetalingsloven § 5-5). Hent eller oppdater skattekort for {year}."
        ),
    )


def resolve_effective_tax_card(
    emp: Employee,
    *,
    year: int,
    month: int,
) -> ResolvedTaxCard:
    """Resolve an employee's effective tax card for ``(year, month)`` per Skatteetaten rules.

    Looks up per-year ``EmployeeTaxCard`` rows first (exact ``year``, then
    ``year - 1`` for January transitional rules), so registering next year's tax
    card in December never invalidates December payroll. Falls back to the legacy
    ``employee.skattekort_*`` columns when no per-year cards exist yet.

    Norwegian statutory rules (skattebetalingsloven § 5-5 &
    skattebetalingsforskriften § 5-5-1 (2)):
    - Missing tax card (``mangler``): 50 % fallback with warning.
    - Current-year card (``skattekort_year == year`` or legacy ``None``): use as stored.
    - January carryover (``month == 1`` and ``skattekort_year == year - 1``):
      - ``tabellkort`` and ``prosentkort`` may be used temporarily in January,
        with a clear warning to fetch/update the new year's card before February.
      - ``frikort`` MUST NOT be reused as 0 kr in a new year: apply 50 % fallback
        and warn clearly.
      - ``kildeskatt`` (annual PAYE scheme) cannot be assumed valid in a new year
        without a new card: apply 50 % fallback and warn clearly.
    - Outside January (Feb-Dec), or whenever ``skattekort_year`` is more than one
      year behind or ahead of ``year``: never reuse an out-of-year card; apply
      50 % fallback and warn clearly.
    """
    cards = _loaded_tax_cards(emp)
    if cards:
        by_year = {c.year: c for c in cards}
        chosen = by_year.get(year)
        if chosen is None and month == 1:
            chosen = by_year.get(year - 1)
        if chosen is None:
            prior_years = [yr for yr in by_year if yr < year]
            fallback_year = max(prior_years) if prior_years else min(by_year)
            chosen = by_year[fallback_year]
        return _resolve_from_card_fields(
            emp.full_name,
            raw_type=SkattekortType(chosen.skattekort_type),
            card_year=chosen.year,
            tabellnummer=chosen.skattekort_tabell,
            prosent=chosen.skattekort_prosent,
            frikort_belop=chosen.skattekort_frikort_belop,
            frikort_brukt=chosen.skattekort_frikort_brukt,
            year=year,
            month=month,
        )

    return _resolve_from_card_fields(
        emp.full_name,
        raw_type=SkattekortType(emp.skattekort_type),
        card_year=emp.skattekort_year,
        tabellnummer=emp.skattekort_tabell,
        prosent=emp.skattekort_prosent,
        frikort_belop=emp.skattekort_frikort_belop,
        frikort_brukt=emp.skattekort_frikort_brukt,
        year=year,
        month=month,
    )


def resolve_default_base_salary_for_employments(
    emp: Employee,
    employments: Sequence[Employment],
    *,
    period_start: date,
    period_end: date,
) -> tuple[Decimal, list[str]]:
    """Compute default monthly base salary across ALL active employments in the period.

    Each employment with positive ``monthly_salary`` is prorated by its active
    calendar days in ``[period_start, period_end]`` and summed, so a mid-month
    salary/role change (e.g. 50 000 kr through 15 Nov + 60 000 kr from 16 Nov =
    55 000 kr) or two concurrent positions (50 000 + 20 000 = 70 000 kr) never
    loses salary.
    """
    salaried = [e for e in employments if e.monthly_salary > ZERO]
    if not salaried:
        return ZERO, []

    if len(salaried) == 1:
        amount, warning = resolve_default_base_salary(
            emp, salaried[0], period_start=period_start, period_end=period_end
        )
        return amount, ([warning] if warning is not None else [])

    days_in_month = (period_end - period_start).days + 1
    total = ZERO
    any_prorated = False
    for employment in salaried:
        eff_start = max(employment.start_date, period_start)
        eff_end = (
            min(employment.end_date, period_end) if employment.end_date is not None else period_end
        )
        if eff_start == period_start and eff_end == period_end:
            total += employment.monthly_salary
        else:
            active_days = max(0, (eff_end - eff_start).days + 1)
            total += quantize_money(
                employment.monthly_salary * Decimal(active_days) / Decimal(days_in_month)
            )
            any_prorated = True

    total = quantize_money(total)
    warnings: list[str] = []
    if any_prorated:
        warnings.append(
            f"{emp.full_name} har flere arbeidsforhold i perioden: samlet fastlønn er "
            f"beregnet forholdsmessig til {total:.2f} kr. Overstyr grunnlønnen dersom "
            "bedriften beregner delmåned etter arbeidsdager."
        )
    return total, warnings


def resolve_default_base_salary(
    emp: Employee,
    employment: Employment | None,
    *,
    period_start: date,
    period_end: date,
) -> tuple[Decimal, str | None]:
    """Compute default monthly base salary, prorating partial months by calendar days.

    When an employee starts after ``period_start`` or ends before ``period_end``
    and has a positive fixed ``monthly_salary``, prorates proportionally by
    calendar days in ``Decimal`` and returns a warning explaining the proration
    and how to override ``base_salary`` if the employer uses working-day proration.
    """
    if employment is None or employment.monthly_salary <= ZERO:
        return ZERO, None

    eff_start = max(employment.start_date, period_start)
    eff_end = (
        min(employment.end_date, period_end) if employment.end_date is not None else period_end
    )
    if eff_start == period_start and eff_end == period_end:
        return employment.monthly_salary, None

    days_in_month = (period_end - period_start).days + 1
    active_days = max(0, (eff_end - eff_start).days + 1)
    prorated = quantize_money(
        employment.monthly_salary * Decimal(active_days) / Decimal(days_in_month)
    )

    if eff_start > period_start and eff_end < period_end:
        warning = (
            f"{emp.full_name} var kun ansatt deler av måneden ({eff_start.isoformat()} til "
            f"{eff_end.isoformat()}, {active_days} av {days_in_month} kalenderdager): "
            f"fastlønnen er beregnet forholdsmessig til {prorated:.2f} kr "
            f"(av {employment.monthly_salary:.2f} kr). Overstyr grunnlønnen dersom bedriften "
            "beregner delmåned etter arbeidsdager."
        )
    elif eff_start > period_start:
        warning = (
            f"{emp.full_name} startet midt i måneden ({eff_start.isoformat()}, {active_days} av "
            f"{days_in_month} kalenderdager): fastlønnen er beregnet forholdsmessig til "
            f"{prorated:.2f} kr (av {employment.monthly_salary:.2f} kr). Overstyr grunnlønnen "
            "dersom bedriften beregner delmåned etter arbeidsdager."
        )
    else:
        warning = (
            f"{emp.full_name} sluttet midt i måneden ({eff_end.isoformat()}, {active_days} av "
            f"{days_in_month} kalenderdager): fastlønnen er beregnet forholdsmessig til "
            f"{prorated:.2f} kr (av {employment.monthly_salary:.2f} kr). Overstyr grunnlønnen "
            "dersom bedriften beregner delmåned etter arbeidsdager."
        )
    return prorated, warning


def latest_ended_employment_before(
    employments: Sequence[Employment], *, period_start: date
) -> date | None:
    """Return the latest ``end_date < period_start`` when an employee has no active employment."""
    ended = [
        e.end_date for e in employments if e.end_date is not None and e.end_date < period_start
    ]
    if not ended:
        return None
    if any(e.end_date is None or e.end_date >= period_start for e in employments):
        return None
    return max(ended)


async def existing_period_run_statuses(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    month: int,
    exclude_run_id: int | None = None,
) -> tuple[bool, bool]:
    """Return ``(has_posted_run, has_draft_run)`` for ``(company, year, month)``."""
    query = select(PayrollRun.status).where(
        PayrollRun.company_id == company.id,
        PayrollRun.year == year,
        PayrollRun.month == month,
        PayrollRun.status.in_((PayrollRunStatus.BOKFORT.value, PayrollRunStatus.UTKAST.value)),
    )
    if exclude_run_id is not None:
        query = query.where(PayrollRun.id != exclude_run_id)
    statuses = set(await db.scalars(query))
    return (
        PayrollRunStatus.BOKFORT.value in statuses,
        PayrollRunStatus.UTKAST.value in statuses,
    )


async def holiday_pay_paid_in_year(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    exclude_run_id: int | None = None,
) -> dict[int, Decimal]:
    """Return ``{employee_id: total_holiday_pay_payout}`` across posted runs in ``year``."""
    filters = [
        PayrollRun.company_id == company.id,
        PayrollRun.year == year,
        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
        PayrollRunLine.holiday_pay_payout > ZERO,
    ]
    if exclude_run_id is not None:
        filters.append(PayrollRun.id != exclude_run_id)
    rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.holiday_pay_payout), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(*filters)
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()
    return {int(emp_id): quantize_money(Decimal(str(paid))) for emp_id, paid in rows}


async def _ytd_totals_for_year(
    db: AsyncSession, company: Company, year: int, *, max_month: int | None = None
) -> tuple[dict[int, dict[str, Decimal]], Decimal]:
    """Return per-employee YTD figures and company-wide YTD AGA basis for posted runs."""
    run_filters = [
        PayrollRun.company_id == company.id,
        PayrollRun.year == year,
        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
    ]
    if max_month is not None:
        run_filters.append(PayrollRun.month <= max_month)
    rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.gross_salary), ZERO),
                func.coalesce(func.sum(PayrollRunLine.taxable_benefits), ZERO),
                func.coalesce(func.sum(PayrollRunLine.travel_taxable), ZERO),
                func.coalesce(func.sum(PayrollRunLine.forskuddstrekk), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_basis), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRunLine.aga_basis), ZERO),
                func.coalesce(func.sum(PayrollRunLine.otp_basis), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(*run_filters)
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()

    by_emp: dict[int, dict[str, Decimal]] = {}
    company_aga_basis = ZERO
    for (
        emp_id,
        gross,
        benefits_tax,
        travel_tax,
        tax,
        fp_basis,
        fp_accrued,
        aga_basis,
        otp_basis_ytd,
    ) in rows:
        by_emp[int(emp_id)] = {
            "gross": Decimal(str(gross)),
            "taxable_gross": Decimal(str(gross)),
            "taxable_benefits": Decimal(str(benefits_tax)),
            "travel_taxable": Decimal(str(travel_tax)),
            "forskuddstrekk": Decimal(str(tax)),
            "feriepenger_basis": Decimal(str(fp_basis)),
            "feriepenger_accrued": Decimal(str(fp_accrued)),
            "aga_basis": Decimal(str(aga_basis)),
            "otp_basis": Decimal(str(otp_basis_ytd)),
        }
        company_aga_basis += Decimal(str(aga_basis))

    # Exclude non-taxable variable earnings (taxable=False, kind != 'trekk') and
    # add back non-taxable gross deductions so frikort ceilings only count
    # skattepliktig income.
    non_tax_rows = (
        await db.execute(
            select(
                PayrollVariableLine.employee_id,
                PayrollVariableLine.kind,
                PayrollVariableLine.is_net_deduction,
                func.coalesce(func.sum(PayrollVariableLine.amount), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollVariableLine.payroll_run_id)
            .where(
                *run_filters,
                PayrollVariableLine.company_id == company.id,
                PayrollVariableLine.taxable.is_(False),
            )
            .group_by(
                PayrollVariableLine.employee_id,
                PayrollVariableLine.kind,
                PayrollVariableLine.is_net_deduction,
            )
        )
    ).all()
    for emp_id, kind, is_net_ded, amt in non_tax_rows:
        emp_entry = by_emp.get(int(emp_id))
        if emp_entry is None:
            continue
        val = Decimal(str(amt))
        if kind != PayrollVariableKind.TREKK.value:
            emp_entry["taxable_gross"] = quantize_money(emp_entry["taxable_gross"] - val)
        elif not is_net_ded:
            emp_entry["taxable_gross"] = quantize_money(emp_entry["taxable_gross"] + val)

    adj_up_to = (
        date(year, max_month, calendar.monthrange(year, max_month)[1])
        if max_month is not None
        else None
    )
    fp_adjustments = await standing_feriepenger_adjustments_by_employee(
        db, company, year=year, up_to=adj_up_to
    )
    for emp_id, (fp_delta, _aga_delta) in fp_adjustments.items():
        if emp_id in by_emp:
            by_emp[emp_id]["feriepenger_accrued"] = quantize_money(
                by_emp[emp_id]["feriepenger_accrued"] + fp_delta
            )
    return by_emp, company_aga_basis
