"""Shared variable-line aggregation and monthly cumulative tabelltrekk helpers.

Under Norwegian *skattebetalingsforskriften* § 5-10-2 and § 5-10-3, an employer
paying regular taxable wages across multiple runs in the same calendar month to
an employee with a ``tabellkort`` must combine the month's regular taxable gross
before looking up table tax and subtract table tax already withheld that month.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.ledger.models import Company
from myntos.domain.ledger.posting import ZERO
from myntos.domain.lonn.models import (
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableKind,
)
from myntos.domain.lonn.skattetrekk import HUNDRED, SkattekortType, round_whole_kr

from ._common import _NON_OTP_VARIABLE_KINDS
from ._holiday_pay import HolidayPayBalanceState

_EXTRA_VARIABLE_EARNING_KINDS = frozenset(
    {
        PayrollVariableKind.OVERTID.value,
        PayrollVariableKind.BONUS.value,
        PayrollVariableKind.PROVISJON.value,
        PayrollVariableKind.TILLEGG.value,
        PayrollVariableKind.STYREHONORAR.value,
        PayrollVariableKind.FRILANSER.value,
        PayrollVariableKind.KAAR.value,
    }
)


class _VariableLineLike(Protocol):
    @property
    def kind(self) -> str: ...
    @property
    def amount(self) -> Decimal: ...
    @property
    def taxable(self) -> bool: ...
    @property
    def is_net_deduction(self) -> bool: ...
    @property
    def feriepenger_eligible(self) -> bool: ...
    @property
    def aga_liable(self) -> bool: ...


@dataclass(frozen=True)
class VariableLineTotals:
    """Single-source-of-truth classification of variable payroll lines for one employee."""

    timelonn: Decimal = ZERO
    taxable_timelonn: Decimal = ZERO
    extra_earnings: Decimal = ZERO
    taxable_extra: Decimal = ZERO
    gross_deductions: Decimal = ZERO
    taxable_gross_deductions: Decimal = ZERO
    net_deduction: Decimal = ZERO
    fp_earnings: Decimal = ZERO
    fp_deductions: Decimal = ZERO
    non_otp_earnings: Decimal = ZERO
    non_aga_earnings: Decimal = ZERO
    non_aga_gross_deductions: Decimal = ZERO


def summarize_variable_lines(lines: Sequence[_VariableLineLike]) -> VariableLineTotals:
    """Classify an employee's variable lines for preview, monthly tax, and posting checks."""
    timelonn = ZERO
    taxable_timelonn = ZERO
    extra_earnings = ZERO
    taxable_extra = ZERO
    gross_deductions = ZERO
    taxable_gross_deductions = ZERO
    net_deduction = ZERO
    fp_earnings = ZERO
    fp_deductions = ZERO
    non_otp_earnings = ZERO
    non_aga_earnings = ZERO
    non_aga_gross_deductions = ZERO

    for vl in lines:
        amt = vl.amount
        kind = vl.kind
        if kind == PayrollVariableKind.TIMELONN.value:
            timelonn += amt
            if vl.taxable:
                taxable_timelonn += amt
        elif kind in _EXTRA_VARIABLE_EARNING_KINDS:
            extra_earnings += amt
            if vl.taxable:
                taxable_extra += amt
        elif kind == PayrollVariableKind.TREKK.value:
            if vl.is_net_deduction:
                net_deduction += amt
            else:
                gross_deductions += amt
                if vl.taxable:
                    taxable_gross_deductions += amt
                if vl.feriepenger_eligible:
                    fp_deductions += amt
                if not vl.aga_liable:
                    non_aga_gross_deductions += amt

        if kind != PayrollVariableKind.TREKK.value:
            if vl.feriepenger_eligible:
                fp_earnings += amt
            if not vl.aga_liable:
                non_aga_earnings += amt
        if kind in _NON_OTP_VARIABLE_KINDS:
            non_otp_earnings += amt

    return VariableLineTotals(
        timelonn=timelonn,
        taxable_timelonn=taxable_timelonn,
        extra_earnings=extra_earnings,
        taxable_extra=taxable_extra,
        gross_deductions=gross_deductions,
        taxable_gross_deductions=taxable_gross_deductions,
        net_deduction=net_deduction,
        fp_earnings=fp_earnings,
        fp_deductions=fp_deductions,
        non_otp_earnings=non_otp_earnings,
        non_aga_earnings=non_aga_earnings,
        non_aga_gross_deductions=non_aga_gross_deductions,
    )


def compute_regular_and_extra_taxable(
    *,
    base_salary: Decimal,
    bonus: Decimal,
    other_taxable: Decimal,
    vacation_deduction: Decimal,
    taxable_benefits: Decimal,
    travel_taxable: Decimal,
    var_totals: VariableLineTotals,
) -> tuple[Decimal, Decimal]:
    """Return ``(regular_gross, extra_taxable)`` for ``skattetrekk.compute_withholding``."""
    regular_gross = max(
        ZERO,
        base_salary
        + var_totals.taxable_timelonn
        + taxable_benefits
        - vacation_deduction
        - var_totals.taxable_gross_deductions,
    )
    extra_taxable = bonus + other_taxable + var_totals.taxable_extra + travel_taxable
    return regular_gross, extra_taxable


@dataclass(frozen=True)
class PriorMonthlyTabellTax:
    """Cumulative regular taxable gross and table tax from prior posted runs in one month."""

    regular_gross: Decimal = ZERO
    actual_table_tax: Decimal = ZERO
    full_table_tax: Decimal = ZERO
    all_halv_skatt: bool = False

    def withholding_args(self, *, halv_skatt: bool) -> tuple[Decimal, Decimal, bool]:
        """Return ``(prior_reg, prior_table_tax, prior_is_halved)`` for ``compute_withholding``."""
        if self.regular_gross <= ZERO:
            return ZERO, ZERO, False
        if halv_skatt and self.all_halv_skatt:
            return self.regular_gross, self.actual_table_tax, True
        return self.regular_gross, self.full_table_tax, False


async def prior_monthly_tabelltrekk_totals(
    db: AsyncSession,
    company: Company,
    *,
    year: int,
    month: int,
    holiday_state: HolidayPayBalanceState,
    exclude_run_id: int | None = None,
) -> dict[int, PriorMonthlyTabellTax]:
    """Aggregate prior posted ``tabellkort`` regular gross and table tax for ``(year, month)``.

    Only prior posted (``bokfort``) runs whose line used ``tabellkort`` and had
    positive regular taxable gross contribute. Voluntary ``extra_forskuddstrekk``
    and biinntekt percentage withholding on ``extra_taxable`` / same-year
    taxable holiday pay are stripped so only actual table tax is credited.
    """
    filters = [
        PayrollRun.company_id == company.id,
        PayrollRunLine.company_id == company.id,
        PayrollRun.year == year,
        PayrollRun.month == month,
        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
        PayrollRunLine.skattekort_type == SkattekortType.TABELLKORT.value,
    ]
    if exclude_run_id is not None:
        filters.append(PayrollRun.id != exclude_run_id)

    rows = (
        await db.execute(
            select(PayrollRunLine, PayrollRun.halv_skatt, PayrollRun.id)
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .options(selectinload(PayrollRunLine.variable_lines))
            .where(*filters)
            .order_by(PayrollRun.payday.asc(), PayrollRun.id.asc(), PayrollRunLine.id.asc())
        )
    ).all()

    accum: dict[int, tuple[Decimal, Decimal, Decimal, bool]] = {}
    for ln, prior_halv_skatt, run_id in rows:
        var_totals = summarize_variable_lines(ln.variable_lines)
        reg, ext = compute_regular_and_extra_taxable(
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            taxable_benefits=ln.taxable_benefits,
            travel_taxable=ln.travel_taxable,
            var_totals=var_totals,
        )
        if reg <= ZERO:
            continue

        prior_taxable_hp = holiday_state.per_run_line_split.get(
            (int(run_id), ln.employee_id), (ZERO, ZERO)
        )[1]
        total_ext = ext + max(ZERO, prior_taxable_hp)
        statutory_tax = max(ZERO, ln.forskuddstrekk - ln.extra_forskuddstrekk)
        bi_pct = ln.skattekort_prosent if ln.skattekort_prosent is not None else Decimal("34.00")
        ext_tax_full = round_whole_kr(total_ext * (bi_pct / HUNDRED)) if total_ext > ZERO else ZERO
        if prior_halv_skatt:
            ext_tax_eff = round_whole_kr(ext_tax_full / Decimal("2"))
            actual_table = max(ZERO, statutory_tax - ext_tax_eff)
            full_table = max(ZERO, statutory_tax * Decimal("2") - ext_tax_full)
        else:
            actual_table = max(ZERO, statutory_tax - ext_tax_full)
            full_table = actual_table

        prev = accum.get(ln.employee_id)
        if prev is None:
            accum[ln.employee_id] = (reg, actual_table, full_table, bool(prior_halv_skatt))
        else:
            accum[ln.employee_id] = (
                prev[0] + reg,
                prev[1] + actual_table,
                prev[2] + full_table,
                prev[3] and bool(prior_halv_skatt),
            )

    return {
        emp_id: PriorMonthlyTabellTax(
            regular_gross=reg,
            actual_table_tax=actual_tbl,
            full_table_tax=full_tbl,
            all_halv_skatt=all_halv,
        )
        for emp_id, (reg, actual_tbl, full_tbl, all_halv) in accum.items()
    }
