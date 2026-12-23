"""Holiday-pay balance attribution (prior-year vs. same-year), catch-up notices, and net-pay checks.

Single source of truth shared across payroll preview, payroll posting, feriepenger
recalculation, payroll settings overview, and A-melding building so that:

1. **No double payout for leavers (#12):** A non-June holiday-pay payout (e.g.
   final settlement / sluttoppgjør when leaving in November) first settles any
   remaining unpaid prior-year holiday pay and attributes any remainder to the
   current earning year, so the following year's June run never pays it again.
   An ordinary June settlement (``is_june_settlement=True``) always settles
   prior-year holiday pay and never reduces current-year accrual (protecting
   migrated companies paying pre-Myntos prior-year holiday pay in June).
2. **Same-year holiday-pay taxability (#13):** Under Norwegian law
   (skattebetalingsloven § 5-7 (1) a), holiday pay paid out in the SAME calendar
   year it was earned is subject to ordinary withholding tax and reported as
   ``trekkpliktig=True`` in A-melding. Both payroll calculation and A-melding
   read the exact same split from :class:`HolidayPayBalanceState`.
3. **Age-59 (+2.3 %) catch-up notice (#4):** Detects active or former employees
   who turn 59 in the earning year (60 in the holiday year) whose posted runs
   accrued at the lower rate and have not yet been topped up via «Etterberegn
   feriepenger for året».
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import feriepenger
from myntos.domain.lonn.errors import InvalidPayrollDataError
from myntos.domain.lonn.models import (
    Employee,
    Employment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)

from .feriepenger import standing_feriepenger_adjustments_by_employee


@dataclass(frozen=True)
class HolidayPaySplitResolution:
    """Resolved split of ``holiday_pay_payout`` between prior (tax-free) and current (taxable)."""

    prior_year_part: Decimal
    same_year_part: Decimal
    requires_year_choice: bool
    warning: str | None = None


@dataclass(frozen=True)
class HolidayPayBalanceState:
    """Computed per-employee, per-earning-year holiday-pay accruals and payout splits."""

    accrued_fp: dict[tuple[int, int], Decimal]
    accrued_aga: dict[tuple[int, int], Decimal]
    paid_for_year: dict[tuple[int, int], Decimal]
    same_year_taxable_paid: dict[tuple[int, int], Decimal]
    per_run_line_split: dict[tuple[int, int], tuple[Decimal, Decimal]]
    recorded_years: frozenset[tuple[int, int]] = frozenset()

    def remaining_for_year(self, employee_id: int, earning_year: int) -> tuple[Decimal, Decimal]:
        """Return remaining unpaid ``(feriepenger, aga)`` for ``(employee_id, earning_year)``."""
        acc_fp = self.accrued_fp.get((employee_id, earning_year), ZERO)
        acc_aga = self.accrued_aga.get((employee_id, earning_year), ZERO)
        paid_fp = self.paid_for_year.get((employee_id, earning_year), ZERO)
        rem_fp = max(ZERO, quantize_money(acc_fp - paid_fp))
        if acc_fp > ZERO and paid_fp > ZERO:
            rem_aga = quantize_money(acc_aga * (rem_fp / acc_fp))
        elif rem_fp == ZERO:
            rem_aga = ZERO
        else:
            rem_aga = acc_aga
        return rem_fp, rem_aga

    def remaining_map_for_year(self, earning_year: int) -> dict[int, tuple[Decimal, Decimal]]:
        """Return ``{employee_id: (rem_fp, rem_aga)}`` for all employees accrued in year."""
        emp_ids = {eid for eid, yr in self.accrued_fp if yr == earning_year}
        return {eid: self.remaining_for_year(eid, earning_year) for eid in emp_ids}

    def paid_for_earning_year_map(self, earning_year: int) -> dict[int, Decimal]:
        """Return ``{employee_id: total_paid}`` attributed to ``earning_year`` across all runs."""
        return {
            eid: amt
            for (eid, yr), amt in self.paid_for_year.items()
            if yr == earning_year and amt > ZERO
        }


async def compute_holiday_pay_state(
    db: AsyncSession,
    company: Company,
    *,
    up_to_year: int,
    exclude_run_id: int | None = None,
) -> HolidayPayBalanceState:
    """Compute exact per-employee holiday-pay balances and payout splits through ``up_to_year``."""
    filters = [
        PayrollRun.company_id == company.id,
        PayrollRun.year <= up_to_year,
        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
    ]
    if exclude_run_id is not None:
        filters.append(PayrollRun.id != exclude_run_id)

    rows = (
        await db.execute(
            select(
                PayrollRun.id,
                PayrollRun.year,
                PayrollRun.month,
                PayrollRun.payday,
                PayrollRun.is_june_settlement,
                PayrollRunLine.employee_id,
                PayrollRunLine.feriepenger_accrued,
                PayrollRunLine.aga_feriepenger_accrued,
                PayrollRunLine.holiday_pay_payout,
                PayrollRunLine.holiday_pay_prior_year_part,
                PayrollRunLine.holiday_pay_same_year_part,
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(*filters)
            .order_by(
                PayrollRun.year.asc(),
                PayrollRun.month.asc(),
                PayrollRun.payday.asc(),
                PayrollRun.id.asc(),
                PayrollRunLine.id.asc(),
            )
        )
    ).all()

    raw_fp: dict[tuple[int, int], Decimal] = {}
    raw_aga: dict[tuple[int, int], Decimal] = {}
    years_seen: set[int] = set()
    recorded_years: set[tuple[int, int]] = set()
    payout_events: list[tuple[int, int, bool, int, Decimal, Decimal | None, Decimal | None]] = []

    for (
        run_id,
        run_yr,
        _mo,
        _pd,
        is_june,
        emp_id,
        fp_acc,
        aga_fp_acc,
        hp_payout,
        persisted_prior,
        persisted_same,
    ) in rows:
        eid = int(emp_id)
        yr = int(run_yr)
        years_seen.add(yr)
        key = (eid, yr)
        recorded_years.add(key)
        raw_fp[key] = raw_fp.get(key, ZERO) + Decimal(str(fp_acc))
        raw_aga[key] = raw_aga.get(key, ZERO) + Decimal(str(aga_fp_acc))
        payout = quantize_money(Decimal(str(hp_payout)))
        if payout > ZERO:
            payout_events.append(
                (
                    int(run_id),
                    yr,
                    bool(is_june),
                    eid,
                    payout,
                    (
                        quantize_money(Decimal(str(persisted_prior)))
                        if persisted_prior is not None
                        else None
                    ),
                    (
                        quantize_money(Decimal(str(persisted_same)))
                        if persisted_same is not None
                        else None
                    ),
                )
            )

    # Include standing non-reversed feriepenger adjustments per earning year.
    # Always include up_to_year and up_to_year - 1 in case adjustments exist alone.
    adj_years = sorted(years_seen | {up_to_year - 1, up_to_year})
    for yr in adj_years:
        if yr < 2020:
            continue
        adj_map = await standing_feriepenger_adjustments_by_employee(db, company, year=yr)
        for eid, (fp_delta, aga_delta) in adj_map.items():
            key = (eid, yr)
            recorded_years.add(key)
            raw_fp[key] = raw_fp.get(key, ZERO) + fp_delta
            raw_aga[key] = raw_aga.get(key, ZERO) + aga_delta

    accrued_fp: dict[tuple[int, int], Decimal] = {
        key: max(ZERO, quantize_money(val)) for key, val in raw_fp.items()
    }
    accrued_aga: dict[tuple[int, int], Decimal] = {
        key: max(ZERO, quantize_money(val)) for key, val in raw_aga.items()
    }

    paid_for_year: dict[tuple[int, int], Decimal] = {}
    same_year_taxable_paid: dict[tuple[int, int], Decimal] = {}
    per_run_line_split: dict[tuple[int, int], tuple[Decimal, Decimal]] = {}

    for run_id, yr, is_june, eid, payout, persisted_prior, persisted_same in payout_events:
        prior_key = (eid, yr - 1)
        curr_key = (eid, yr)
        if persisted_prior is not None or persisted_same is not None:
            prior_part = max(ZERO, quantize_money(persisted_prior or ZERO))
            same_year_part = max(ZERO, quantize_money(persisted_same or ZERO))
            if prior_part > ZERO:
                paid_for_year[prior_key] = quantize_money(
                    paid_for_year.get(prior_key, ZERO) + prior_part
                )
            if same_year_part > ZERO:
                paid_for_year[curr_key] = quantize_money(
                    paid_for_year.get(curr_key, ZERO) + same_year_part
                )
                same_year_taxable_paid[curr_key] = quantize_money(
                    same_year_taxable_paid.get(curr_key, ZERO) + same_year_part
                )
        elif is_june:
            prior_part = payout
            same_year_part = ZERO
            paid_for_year[prior_key] = quantize_money(paid_for_year.get(prior_key, ZERO) + payout)
        else:
            rem_prior = max(
                ZERO,
                quantize_money(
                    accrued_fp.get(prior_key, ZERO) - paid_for_year.get(prior_key, ZERO)
                ),
            )
            prior_part = min(payout, rem_prior)
            same_year_part = quantize_money(payout - prior_part)
            if prior_part > ZERO:
                paid_for_year[prior_key] = quantize_money(
                    paid_for_year.get(prior_key, ZERO) + prior_part
                )
            if same_year_part > ZERO:
                paid_for_year[curr_key] = quantize_money(
                    paid_for_year.get(curr_key, ZERO) + same_year_part
                )
                same_year_taxable_paid[curr_key] = quantize_money(
                    same_year_taxable_paid.get(curr_key, ZERO) + same_year_part
                )
        per_run_line_split[(run_id, eid)] = (prior_part, same_year_part)

    return HolidayPayBalanceState(
        accrued_fp=accrued_fp,
        accrued_aga=accrued_aga,
        paid_for_year=paid_for_year,
        same_year_taxable_paid=same_year_taxable_paid,
        per_run_line_split=per_run_line_split,
        recorded_years=frozenset(recorded_years),
    )


def is_employee_leaving_in_year(employments: Sequence[Employment], *, year: int) -> bool:
    """Whether every employment ends on or before 31 Dec ``year``, with the latest in ``year``."""
    if not employments:
        return False
    if any(e.end_date is None for e in employments):
        return False
    end_dates = [e.end_date for e in employments if e.end_date is not None]
    return bool(end_dates) and max(end_dates).year == year


def employee_started_in_year(employments: Sequence[Employment], *, year: int) -> bool:
    """Whether the employee's earliest employment started in ``year`` (or later)."""
    if not employments:
        return False
    return min(e.start_date for e in employments).year >= year


def parse_holiday_pay_earning_year(
    raw: str | int | None,
    *,
    year: int,
    employee_name: str,
) -> Literal["prior", "current"] | None:
    """Normalize ``holiday_pay_earning_year`` to ``"prior"`` or ``"current"``."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise InvalidPayrollDataError(
            f"ugyldig opptjeningsår for feriepenger for {employee_name}. "
            f"Velg «prior» ({year - 1}, trekkfritt) eller «current» ({year}, skattepliktig)."
        )
    if isinstance(raw, int):
        if raw == year - 1:
            return "prior"
        if raw == year:
            return "current"
        raise InvalidPayrollDataError(
            f"ugyldig opptjeningsår for feriepenger for {employee_name} ({raw}). "
            f"Velg {year - 1} («prior», trekkfritt) eller {year} («current», skattepliktig)."
        )
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned in ("prior", str(year - 1)):
        return "prior"
    if cleaned in ("current", str(year)):
        return "current"
    raise InvalidPayrollDataError(
        f"ugyldig opptjeningsår for feriepenger for {employee_name} («{raw}»). "
        f"Velg «prior» ({year - 1}, trekkfritt) eller «current» ({year}, skattepliktig)."
    )


def resolve_holiday_pay_split(
    holiday_state: HolidayPayBalanceState,
    *,
    employee: Employee,
    year: int,
    is_june_settlement: bool,
    payout: Decimal,
    current_run_fp_accrued: Decimal,
    explicit_earning_year: str | int | None = None,
    explicit_prior_part: Decimal | None = None,
    explicit_same_year_part: Decimal | None = None,
) -> HolidayPaySplitResolution:
    """Determine ``(prior_year_part, same_year_part)`` and whether caller input is required.

    Enforces two core Norwegian payroll safeguards:
    1. **Migrated companies / unknown prior-year accrual (#1):** outside June,
       if Myntos has no recorded ``year - 1`` accrual for the employee (and the
       employee did not start and leave within ``year``), Myntos refuses to
       silently guess same-year taxable vs. prior-year tax-free and asks the
       caller to specify ``holiday_pay_earning_year`` or an explicit split.
    2. **June leavers (#26):** in a June run, if the employee leaves in
       ``year``, Myntos does not blindly mark the entire payout prior-year
       tax-free: explicit caller choice wins, excess over recorded prior-year
       accrual is same-year taxable, employees who started in ``year`` are
       same-year taxable, and leavers with unknown prior-year accrual prompt
       for earning year.
    """
    clean_payout = max(ZERO, quantize_money(payout))
    parsed_year = parse_holiday_pay_earning_year(
        explicit_earning_year, year=year, employee_name=employee.full_name
    )

    if explicit_prior_part is not None and explicit_prior_part < ZERO:
        raise InvalidPayrollDataError(
            f"feriepenger fra i fjor (holiday_pay_prior_year_part) for {employee.full_name} "
            "kan ikke være negativ"
        )
    if explicit_same_year_part is not None and explicit_same_year_part < ZERO:
        raise InvalidPayrollDataError(
            f"feriepenger opptjent i år (holiday_pay_same_year_part) for {employee.full_name} "
            "kan ikke være negativ"
        )

    if clean_payout <= ZERO:
        if (explicit_prior_part is not None and explicit_prior_part > ZERO) or (
            explicit_same_year_part is not None and explicit_same_year_part > ZERO
        ):
            raise InvalidPayrollDataError(
                f"fordeling av feriepenger for {employee.full_name} stemmer ikke med "
                "feriepengeutbetaling (0.00 kr)"
            )
        return HolidayPaySplitResolution(ZERO, ZERO, False, None)

    has_explicit_parts = explicit_prior_part is not None or explicit_same_year_part is not None
    if parsed_year is not None and has_explicit_parts:
        raise InvalidPayrollDataError(
            f"kan ikke kombinere holiday_pay_earning_year og eksplisitt deling "
            f"(holiday_pay_prior_year_part / holiday_pay_same_year_part) for {employee.full_name}"
        )

    if parsed_year == "prior":
        return HolidayPaySplitResolution(clean_payout, ZERO, False, None)
    if parsed_year == "current":
        return HolidayPaySplitResolution(ZERO, clean_payout, False, None)

    if has_explicit_parts:
        if explicit_prior_part is not None and explicit_same_year_part is not None:
            p_part = quantize_money(explicit_prior_part)
            s_part = quantize_money(explicit_same_year_part)
            if quantize_money(p_part + s_part) != clean_payout:
                raise InvalidPayrollDataError(
                    f"fordeling av feriepenger for {employee.full_name} ({p_part:.2f} kr + "
                    f"{s_part:.2f} kr) må summere til feriepengeutbetalingen "
                    f"({clean_payout:.2f} kr)"
                )
            return HolidayPaySplitResolution(p_part, s_part, False, None)
        if explicit_prior_part is not None:
            p_part = quantize_money(explicit_prior_part)
            if p_part > clean_payout:
                raise InvalidPayrollDataError(
                    f"feriepenger fra i fjor ({p_part:.2f} kr) kan ikke overstige "
                    f"feriepengeutbetalingen ({clean_payout:.2f} kr) for {employee.full_name}"
                )
            return HolidayPaySplitResolution(p_part, quantize_money(clean_payout - p_part), False)
        assert explicit_same_year_part is not None  # noqa: S101
        s_part = quantize_money(explicit_same_year_part)
        if s_part > clean_payout:
            raise InvalidPayrollDataError(
                f"feriepenger opptjent i år ({s_part:.2f} kr) kan ikke overstige "
                f"feriepengeutbetalingen ({clean_payout:.2f} kr) for {employee.full_name}"
            )
        return HolidayPaySplitResolution(quantize_money(clean_payout - s_part), s_part, False)

    has_prior_record = (employee.id, year - 1) in holiday_state.recorded_years
    rem_prior_fp, _ = holiday_state.remaining_for_year(employee.id, year - 1)
    rem_curr_prev, _ = holiday_state.remaining_for_year(employee.id, year)
    avail_curr_fp = max(ZERO, quantize_money(rem_curr_prev + current_run_fp_accrued))
    leaving_in_year = is_employee_leaving_in_year(employee.employments, year=year)
    started_in_year = employee_started_in_year(employee.employments, year=year)

    if is_june_settlement:
        if not leaving_in_year:
            return HolidayPaySplitResolution(clean_payout, ZERO, False, None)
        if has_prior_record:
            prior_part = min(clean_payout, rem_prior_fp)
            same_part = quantize_money(clean_payout - prior_part)
            return HolidayPaySplitResolution(prior_part, same_part, False, None)
        if started_in_year and clean_payout <= avail_curr_fp:
            return HolidayPaySplitResolution(ZERO, clean_payout, False, None)
        warning = (
            f"{employee.full_name} slutter i {year} og får utbetalt {clean_payout:.2f} kr i "
            f"feriepenger i juni, men Myntos har ingen registrert feriepengeopptjening fra "
            f"{year - 1}. Velg om feriepengene er opptjent i {year - 1} (trekkfritt: "
            f'holiday_pay_earning_year="prior") eller i {year} (skattepliktig: '
            f'holiday_pay_earning_year="current"), eller oppgi '
            "holiday_pay_prior_year_part og holiday_pay_same_year_part før bokføring."
        )
        return HolidayPaySplitResolution(clean_payout, ZERO, True, warning)

    if has_prior_record:
        prior_part = min(clean_payout, rem_prior_fp)
        same_part = quantize_money(clean_payout - prior_part)
        return HolidayPaySplitResolution(prior_part, same_part, False, None)
    if started_in_year and leaving_in_year and clean_payout <= avail_curr_fp:
        return HolidayPaySplitResolution(ZERO, clean_payout, False, None)

    warning = (
        f"{employee.full_name} får utbetalt {clean_payout:.2f} kr i feriepenger utenfor "
        f"junioppgjøret, men Myntos har ingen registrert feriepengeopptjening fra {year - 1}. "
        f"Velg om feriepengene er opptjent i {year - 1} (trekkfritt: "
        f'holiday_pay_earning_year="prior") eller i {year} (skattepliktig: '
        f'holiday_pay_earning_year="current"), eller oppgi '
        "holiday_pay_prior_year_part og holiday_pay_same_year_part før bokføring."
    )
    return HolidayPaySplitResolution(clean_payout, ZERO, True, warning)


def compute_accrued_aga_released(
    holiday_state: HolidayPayBalanceState,
    *,
    employee_id: int,
    year: int,
    holiday_pay_payout: Decimal,
    prior_year_part: Decimal,
    same_year_part: Decimal,
    line_feriepenger_accrued: Decimal,
    line_aga_feriepenger_accrued: Decimal,
    nominal_aga_rate: Decimal,
) -> Decimal:
    """Compute accrued AGA released from account 2780 for ANY holiday-pay payout (June or not).

    Prevents double-expensing employer national insurance (5400/5401) when holiday
    pay is settled outside June (for example a leaver's final settlement in
    November), while clearing exact prior-year and current-year 2780 accruals.
    """
    clean_payout = max(ZERO, quantize_money(holiday_pay_payout))
    if clean_payout <= ZERO:
        return ZERO

    prior_clean = max(ZERO, quantize_money(prior_year_part))
    same_clean = max(ZERO, quantize_money(same_year_part))
    if prior_clean == ZERO and same_clean == ZERO:
        return quantize_money(clean_payout * nominal_aga_rate)

    released = ZERO
    if prior_clean > ZERO:
        rem_prior_fp, rem_prior_aga = holiday_state.remaining_for_year(employee_id, year - 1)
        if rem_prior_fp > ZERO and rem_prior_aga > ZERO:
            if prior_clean == rem_prior_fp:
                released += rem_prior_aga
            elif prior_clean < rem_prior_fp:
                released += quantize_money(rem_prior_aga * (prior_clean / rem_prior_fp))
            else:
                released += rem_prior_aga + quantize_money(
                    (prior_clean - rem_prior_fp) * nominal_aga_rate
                )
        else:
            released += quantize_money(prior_clean * nominal_aga_rate)

    if same_clean > ZERO:
        rem_curr_fp, rem_curr_aga = holiday_state.remaining_for_year(employee_id, year)
        avail_curr_fp = quantize_money(rem_curr_fp + line_feriepenger_accrued)
        avail_curr_aga = quantize_money(rem_curr_aga + line_aga_feriepenger_accrued)
        if avail_curr_fp > ZERO and avail_curr_aga > ZERO:
            if same_clean == avail_curr_fp:
                released += avail_curr_aga
            elif same_clean < avail_curr_fp:
                released += quantize_money(avail_curr_aga * (same_clean / avail_curr_fp))
            else:
                released += avail_curr_aga + quantize_money(
                    (same_clean - avail_curr_fp) * nominal_aga_rate
                )
        else:
            released += quantize_money(same_clean * nominal_aga_rate)

    return quantize_money(released)


@dataclass(frozen=True)
class UnderaccruedAge59Notice:
    """One employee turning 59 in ``earning_year`` whose posted accrual lacks the +2.3 % top-up."""

    employee_id: int
    employee_name: str
    earning_year: int
    booked_feriepenger: Decimal
    target_feriepenger: Decimal
    missing_feriepenger: Decimal


async def find_underaccrued_age_59_employees(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
) -> list[UnderaccruedAge59Notice]:
    """Find active/former employees turning 59 in ``year`` missing the +2.3 % accrual."""
    if year not in feriepenger.GRUNNBELOP_BY_YEAR:
        return []

    settings = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    default_fp_rate = (
        settings.default_feriepenger_rate if settings is not None else feriepenger.RATE_FIVE_WEEKS
    )

    employees = list(
        await db.scalars(
            select(Employee)
            .where(
                Employee.company_id == company.id,
                Employee.birth_date.is_not(None),
            )
            .order_by(Employee.full_name, Employee.id)
        )
    )
    age_59_emps = [
        emp
        for emp in employees
        if emp.birth_date is not None and (year - emp.birth_date.year) == 59
    ]
    if not age_59_emps:
        return []

    target_ids = [emp.id for emp in age_59_emps]
    posted_rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.feriepenger_basis), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.min(PayrollRunLine.feriepenger_rate),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                PayrollRunLine.employee_id.in_(target_ids),
                PayrollRunLine.feriepenger_basis > ZERO,
            )
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()
    if not posted_rows:
        return []

    posted_by_emp: dict[int, tuple[Decimal, Decimal, Decimal]] = {
        int(emp_id): (
            quantize_money(Decimal(str(basis))),
            quantize_money(Decimal(str(accrued))),
            Decimal(str(min_rate)),
        )
        for emp_id, basis, accrued, min_rate in posted_rows
    }
    standing_adj = await standing_feriepenger_adjustments_by_employee(db, company, year=year)

    notices: list[UnderaccruedAge59Notice] = []
    for emp in age_59_emps:
        stats = posted_by_emp.get(emp.id)
        if stats is None:
            continue
        basis_ytd, runs_fp, min_posted_rate = stats
        if basis_ytd <= ZERO:
            continue
        base_rate = emp.feriepenger_rate if emp.feriepenger_rate is not None else default_fp_rate
        if base_rate <= ZERO:
            continue
        eff_rate = feriepenger.effective_feriepenger_rate(
            base_rate, birth_date=emp.birth_date, year=year
        )
        if min_posted_rate >= eff_rate:
            continue
        target_fp = feriepenger.compute_feriepenger_accrual(
            basis_ytd,
            rate=eff_rate,
            ytd_feriepenger_basis=ZERO,
            year=year,
        ).total_accrued
        adj_fp, _ = standing_adj.get(emp.id, (ZERO, ZERO))
        booked_fp = quantize_money(runs_fp + adj_fp)
        missing_fp = quantize_money(target_fp - booked_fp)
        if missing_fp > ZERO:
            notices.append(
                UnderaccruedAge59Notice(
                    employee_id=emp.id,
                    employee_name=emp.full_name,
                    earning_year=year,
                    booked_feriepenger=booked_fp,
                    target_feriepenger=target_fp,
                    missing_feriepenger=missing_fp,
                )
            )
    return notices


async def age_59_feriepenger_catchup_warnings(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
) -> list[str]:
    """Build clear Norwegian Bokmål catch-up warnings for under-accrued 59-year-olds."""
    notices = await find_underaccrued_age_59_employees(db, company, year=year)
    return [
        (
            f"{n.employee_name} fyller 60 år i {n.earning_year + 1} og har rett på ekstra "
            f"2,3 % feriepenger i {n.earning_year}, men tidligere bokførte lønnskjøringer har "
            f"lavere avsetning (mangler {n.missing_feriepenger:.2f} kr). Kjør «Etterberegn "
            f"feriepenger for året» under Lønnsinnstillinger før regnskapsåret "
            f"{n.earning_year} avsluttes."
        )
        for n in notices
    ]


class _NetPayLine(Protocol):
    @property
    def employee_name(self) -> str: ...
    @property
    def net_pay(self) -> Decimal: ...


def negative_net_pay_warnings(lines: Sequence[_NetPayLine]) -> list[str]:
    """Emit a clear Norwegian warning for every employee line with negative net pay."""
    return [
        (
            f"{ln.employee_name} har negativ nettolønn ({ln.net_pay:.2f} kr). "
            "Kontroller ferietrekk, trekk i lønn og forskuddstrekk før bokføring."
        )
        for ln in lines
        if ln.net_pay < ZERO
    ]
