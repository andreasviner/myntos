"""Year-to-date feriepenger accrual recalculation, adjustment posting, and reversal."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.core.clock import oslo_today, utc_now
from myntos.domain.bilag.models import VoucherExplanation
from myntos.domain.ledger import period_locks, posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import (
    AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
    AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_EXPENSE_ACCOUNT,
    HOLIDAY_PAY_PAYABLE_ACCOUNT,
    PAYROLL_VOUCHER_TYPE,
)
from myntos.domain.ledger.models import (
    Company,
    FinancialYear,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import aga, feriepenger
from myntos.domain.lonn._guards import is_valid_pg_int32, reject_nul_required, reject_nul_text
from myntos.domain.lonn.errors import (
    EmployeeNotFoundError,
    InvalidPayrollDataError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
)
from myntos.domain.lonn.models import (
    Employee,
    FeriepengerAdjustment,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollSettings,
)

from ._common import (
    PlannedVoucherLine,
    _ensure_payroll_accounts,
    _ensure_payroll_journal,
)
from .settings import get_settings_for_company


async def standing_feriepenger_adjustments_by_employee(
    db: AsyncSession,
    company: Company,
    *,
    year: int | None = None,
    up_to: date | None = None,
) -> dict[int, tuple[Decimal, Decimal]]:
    """Return ``{employee_id: (fp_delta, aga_fp_delta)}`` for non-reversed adjustments."""
    rev_tx = aliased(Transaction)
    not_reversed = ~exists(
        select(1).where(rev_tx.reverses_transaction_pk == FeriepengerAdjustment.transaction_pk)
    )
    filters = [FeriepengerAdjustment.company_id == company.id, not_reversed]
    if year is not None:
        filters.append(FeriepengerAdjustment.year == year)
    if up_to is not None:
        filters.append(FeriepengerAdjustment.entry_date <= up_to)
    rows = (
        await db.execute(
            select(
                FeriepengerAdjustment.employee_id,
                func.coalesce(func.sum(FeriepengerAdjustment.feriepenger_delta), ZERO),
                func.coalesce(func.sum(FeriepengerAdjustment.aga_feriepenger_delta), ZERO),
            )
            .where(*filters)
            .group_by(FeriepengerAdjustment.employee_id)
        )
    ).all()
    return {
        int(emp_id): (quantize_money(Decimal(str(fp_d))), quantize_money(Decimal(str(aga_d))))
        for emp_id, fp_d, aga_d in rows
    }


async def standing_feriepenger_adjustment_total(
    db: AsyncSession,
    company: Company,
    *,
    up_to: date,
) -> Decimal:
    """Return cumulative non-reversed feriepenger adjustment delta on 2940 up to ``up_to``."""
    rev_tx = aliased(Transaction)
    not_reversed = ~exists(
        select(1).where(rev_tx.reverses_transaction_pk == FeriepengerAdjustment.transaction_pk)
    )
    total = await db.scalar(
        select(func.coalesce(func.sum(FeriepengerAdjustment.feriepenger_delta), ZERO)).where(
            FeriepengerAdjustment.company_id == company.id,
            FeriepengerAdjustment.entry_date <= up_to,
            not_reversed,
        )
    )
    return quantize_money(Decimal(str(total or ZERO)))


@dataclass(frozen=True)
class FeriepengerAdjustmentEmployeeLine:
    employee_id: int
    employee_name: str
    feriepenger_basis_ytd: Decimal
    booked_feriepenger: Decimal
    booked_aga_feriepenger: Decimal
    effective_rate: Decimal
    target_feriepenger: Decimal
    target_aga_feriepenger: Decimal
    feriepenger_delta: Decimal
    aga_feriepenger_delta: Decimal
    already_paid_next_year: Decimal


@dataclass(frozen=True)
class FeriepengerAdjustmentHistoryItem:
    transaction_pk: int
    voucher_number: str
    entry_date: date
    employee_count: int
    total_feriepenger_delta: Decimal
    total_aga_feriepenger_delta: Decimal
    note: str | None
    is_reversed: bool
    created_at: datetime


@dataclass(frozen=True)
class FeriepengerAdjustmentPreview:
    year: int
    entry_date: date
    aga_zone: str
    aga_beregningsregel: str
    aga_rate: Decimal
    default_feriepenger_rate: Decimal
    target_rate: Decimal | None
    total_basis_ytd: Decimal
    total_booked_feriepenger: Decimal
    total_booked_aga_feriepenger: Decimal
    total_target_feriepenger: Decimal
    total_target_aga_feriepenger: Decimal
    total_feriepenger_delta: Decimal
    total_aga_feriepenger_delta: Decimal
    lines: list[FeriepengerAdjustmentEmployeeLine]
    voucher_lines: list[PlannedVoucherLine]
    previous_adjustments: list[FeriepengerAdjustmentHistoryItem]
    warnings: list[str]
    can_post: bool


@dataclass(frozen=True)
class FeriepengerAdjustmentResult:
    year: int
    entry_date: date
    transaction_pk: int
    voucher_number: str
    total_feriepenger_delta: Decimal
    total_aga_feriepenger_delta: Decimal
    affected_employees: int
    settings_updated: bool
    lines: list[FeriepengerAdjustmentEmployeeLine]
    voucher_lines: list[PlannedVoucherLine]


def _default_feriepenger_adjustment_date(year: int) -> date:
    today = oslo_today()
    return today if today.year == year else date(year, 12, 31)


def _build_feriepenger_adjustment_voucher_lines(
    *,
    year: int,
    lines: Sequence[FeriepengerAdjustmentEmployeeLine],
) -> list[PlannedVoucherLine]:
    """Assemble balanced NS 4102 voucher lines (5020/2940 and 5401/2780) for an adjustment."""
    total_fp_delta = quantize_money(sum((ln.feriepenger_delta for ln in lines), ZERO))
    total_aga_delta = quantize_money(sum((ln.aga_feriepenger_delta for ln in lines), ZERO))
    voucher: list[PlannedVoucherLine] = []

    if total_fp_delta > ZERO:
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Etterberegning feriepenger {year}",
                total_fp_delta,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT,
                f"Etterberegning skyldige feriepenger {year}",
                ZERO,
                total_fp_delta,
            )
        )
    elif total_fp_delta < ZERO:
        amount = -total_fp_delta
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_PAYABLE_ACCOUNT,
                f"Nedjustering skyldige feriepenger {year}",
                amount,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Nedjustering feriepenger {year}",
                ZERO,
                amount,
            )
        )

    if total_aga_delta > ZERO:
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Etterberegning AGA av feriepenger {year}",
                total_aga_delta,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Etterberegning påløpt AGA på feriepenger {year}",
                ZERO,
                total_aga_delta,
            )
        )
    elif total_aga_delta < ZERO:
        amount = -total_aga_delta
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                f"Nedjustering påløpt AGA på feriepenger {year}",
                amount,
                ZERO,
            )
        )
        voucher.append(
            PlannedVoucherLine(
                AGA_HOLIDAY_PAY_EXPENSE_ACCOUNT,
                f"Nedjustering AGA av feriepenger {year}",
                ZERO,
                amount,
            )
        )

    if not voucher and any(
        ln.feriepenger_delta != ZERO or ln.aga_feriepenger_delta != ZERO for ln in lines
    ):
        reclass_fp = quantize_money(
            sum((ln.feriepenger_delta for ln in lines if ln.feriepenger_delta > ZERO), ZERO)
        )
        if reclass_fp > ZERO:
            voucher.append(
                PlannedVoucherLine(
                    HOLIDAY_PAY_PAYABLE_ACCOUNT,
                    f"Omfordeling skyldige feriepenger {year}",
                    reclass_fp,
                    ZERO,
                )
            )
            voucher.append(
                PlannedVoucherLine(
                    HOLIDAY_PAY_PAYABLE_ACCOUNT,
                    f"Omfordeling skyldige feriepenger {year}",
                    ZERO,
                    reclass_fp,
                )
            )
        else:
            reclass_aga = quantize_money(
                sum(
                    (ln.aga_feriepenger_delta for ln in lines if ln.aga_feriepenger_delta > ZERO),
                    ZERO,
                )
            )
            if reclass_aga > ZERO:
                voucher.append(
                    PlannedVoucherLine(
                        AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                        f"Omfordeling påløpt AGA på feriepenger {year}",
                        reclass_aga,
                        ZERO,
                    )
                )
                voucher.append(
                    PlannedVoucherLine(
                        AGA_HOLIDAY_PAY_ACCRUED_ACCOUNT,
                        f"Omfordeling påløpt AGA på feriepenger {year}",
                        ZERO,
                        reclass_aga,
                    )
                )

    return voucher


async def _feriepenger_adjustment_history(
    db: AsyncSession, company: Company, *, year: int
) -> list[FeriepengerAdjustmentHistoryItem]:
    """Return posted feriepenger adjustment vouchers for ``year``, newest first."""
    rev_tx = aliased(Transaction)
    is_rev_expr = exists(
        select(1).where(rev_tx.reverses_transaction_pk == FeriepengerAdjustment.transaction_pk)
    )
    rows = (
        await db.execute(
            select(
                FeriepengerAdjustment.transaction_pk,
                Transaction.transaction_id,
                FeriepengerAdjustment.entry_date,
                func.count(FeriepengerAdjustment.id),
                func.coalesce(func.sum(FeriepengerAdjustment.feriepenger_delta), ZERO),
                func.coalesce(func.sum(FeriepengerAdjustment.aga_feriepenger_delta), ZERO),
                func.max(FeriepengerAdjustment.note),
                is_rev_expr,
                func.max(FeriepengerAdjustment.created_at),
            )
            .join(Transaction, Transaction.id == FeriepengerAdjustment.transaction_pk)
            .where(
                FeriepengerAdjustment.company_id == company.id,
                FeriepengerAdjustment.year == year,
            )
            .group_by(
                FeriepengerAdjustment.transaction_pk,
                Transaction.transaction_id,
                FeriepengerAdjustment.entry_date,
            )
            .order_by(
                FeriepengerAdjustment.entry_date.desc(),
                FeriepengerAdjustment.transaction_pk.desc(),
            )
        )
    ).all()
    return [
        FeriepengerAdjustmentHistoryItem(
            transaction_pk=int(tx_pk),
            voucher_number=str(tx_no),
            entry_date=entry_dt,
            employee_count=int(emp_cnt),
            total_feriepenger_delta=quantize_money(Decimal(str(fp_sum))),
            total_aga_feriepenger_delta=quantize_money(Decimal(str(aga_sum))),
            note=note,
            is_reversed=bool(is_rev),
            created_at=created_at,
        )
        for tx_pk, tx_no, entry_dt, emp_cnt, fp_sum, aga_sum, note, is_rev, created_at in rows
    ]


async def preview_feriepenger_adjustment(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    entry_date: date | None = None,
    target_rate: Decimal | None = None,
    employee_ids: Sequence[int] | None = None,
) -> FeriepengerAdjustmentPreview:
    """Preview a year-to-date feriepenger accrual adjustment across posted payroll runs.

    Does not mutate the database or alter posted payroll runs. When ``target_rate``
    is ``None``, recalculates each employee against their currently configured
    rate (employee override or company default, plus the automatic 60+ rule).
    """
    if isinstance(year, bool) or not 2020 <= year <= 2100:
        raise InvalidPayrollDataError(f"ugyldig inntektsår: {year}")

    effective_date = entry_date or _default_feriepenger_adjustment_date(year)
    if effective_date.year != year:
        raise InvalidPayrollDataError("bokføringsdatoen må ligge i inntektsåret som justeres.")

    norm_target: Decimal | None = (
        feriepenger.validate_feriepenger_rate(target_rate) if target_rate is not None else None
    )

    settings = await db.scalar(
        select(PayrollSettings).where(PayrollSettings.company_id == company.id)
    )
    aga_zone = settings.aga_zone if settings is not None else "1"
    aga_rule = settings.aga_beregningsregel if settings is not None else "generelleNaeringer"
    default_fp_rate = (
        settings.default_feriepenger_rate if settings is not None else feriepenger.RATE_FIVE_WEEKS
    )
    nominal_aga_rate = aga.aga_rate(aga_zone, year=year, beregningsregel=aga_rule)

    requested_emp_ids: set[int] | None = None
    if employee_ids is not None:
        if any(not is_valid_pg_int32(eid) for eid in employee_ids):
            raise EmployeeNotFoundError("finner ikke den ansatte")
        requested_emp_ids = {int(eid) for eid in employee_ids}
        if requested_emp_ids:
            found_ids = set(
                await db.scalars(
                    select(Employee.id).where(
                        Employee.company_id == company.id,
                        Employee.id.in_(sorted(requested_emp_ids)),
                    )
                )
            )
            if found_ids != requested_emp_ids:
                raise EmployeeNotFoundError("finner ikke den ansatte")

    posted_rows = (
        await db.execute(
            select(
                PayrollRunLine.employee_id,
                func.coalesce(func.sum(PayrollRunLine.feriepenger_basis), ZERO),
                func.coalesce(func.sum(PayrollRunLine.feriepenger_accrued), ZERO),
                func.coalesce(func.sum(PayrollRunLine.aga_feriepenger_accrued), ZERO),
            )
            .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.year == year,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .group_by(PayrollRunLine.employee_id)
        )
    ).all()

    standing_adj = await standing_feriepenger_adjustments_by_employee(db, company, year=year)

    # Attribute payouts accurately by earning year (prior-year payouts in year+1
    # PLUS same-year leaver payouts in year, excluding year+1's own same-year payouts).
    from ._holiday_pay import compute_holiday_pay_state

    holiday_state = await compute_holiday_pay_state(db, company, up_to_year=year + 1)
    paid_for_earning_year = holiday_state.paid_for_earning_year_map(year)

    emp_ids = sorted({int(r[0]) for r in posted_rows} | set(standing_adj.keys()))
    if requested_emp_ids is not None:
        emp_ids = [eid for eid in emp_ids if eid in requested_emp_ids]

    employees_by_id: dict[int, Employee] = {}
    if emp_ids:
        emp_objs = list(
            await db.scalars(
                select(Employee).where(
                    Employee.company_id == company.id,
                    Employee.id.in_(emp_ids),
                )
            )
        )
        employees_by_id = {e.id: e for e in emp_objs}

    posted_by_emp: dict[int, tuple[Decimal, Decimal, Decimal]] = {
        int(emp_id): (
            quantize_money(Decimal(str(basis))),
            quantize_money(Decimal(str(fp))),
            quantize_money(Decimal(str(aga_fp))),
        )
        for emp_id, basis, fp, aga_fp in posted_rows
    }

    warnings: list[str] = []
    blocks_posting = False

    if company.wound_up_on is not None and (
        year > company.wound_up_on.year or effective_date > company.wound_up_on
    ):
        warnings.append(
            f"Selskapet er oppløst per {company.wound_up_on:%d.%m.%Y}, "
            "og det kan ikke bokføres etter dette."
        )
        blocks_posting = True

    fy = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id, FinancialYear.year == year
        )
    )
    if fy is not None and fy.closed_at is not None:
        warnings.append(f"Regnskapsåret {year} er avsluttet og kan ikke bokføres i.")
        blocks_posting = True
    elif await period_locks.is_period_locked(
        db, company=company, year=effective_date.year, month=effective_date.month
    ):
        warnings.append(
            f"Perioden {effective_date.year}-{effective_date.month:02d} er låst. "
            f"Velg en åpen bokføringsdato i {year}."
        )
        blocks_posting = True

    lines: list[FeriepengerAdjustmentEmployeeLine] = []
    for emp_id in emp_ids:
        emp = employees_by_id.get(emp_id)
        if emp is None:
            continue
        basis_ytd_raw, runs_fp, runs_aga_fp = posted_by_emp.get(emp_id, (ZERO, ZERO, ZERO))
        basis_ytd = max(ZERO, basis_ytd_raw)
        adj_fp, adj_aga_fp = standing_adj.get(emp_id, (ZERO, ZERO))
        booked_fp = quantize_money(runs_fp + adj_fp)
        booked_aga_fp = quantize_money(runs_aga_fp + adj_aga_fp)
        if basis_ytd <= ZERO and booked_fp == ZERO and booked_aga_fp == ZERO:
            continue

        if norm_target is not None:
            base_rate = norm_target
        elif emp.feriepenger_rate is not None:
            base_rate = emp.feriepenger_rate
        else:
            base_rate = default_fp_rate

        eff_rate = feriepenger.effective_feriepenger_rate(
            base_rate, birth_date=emp.birth_date, year=year
        )
        fp_calc = feriepenger.compute_feriepenger_accrual(
            basis_ytd,
            rate=eff_rate,
            ytd_feriepenger_basis=ZERO,
            year=year,
        )
        target_fp = fp_calc.total_accrued
        target_aga_fp = quantize_money(target_fp * nominal_aga_rate)
        fp_delta = quantize_money(target_fp - booked_fp)
        aga_delta = quantize_money(target_aga_fp - booked_aga_fp)
        already_paid = paid_for_earning_year.get(emp_id, ZERO)
        if already_paid > ZERO and target_fp < already_paid:
            warnings.append(
                f"{emp.full_name} har allerede fått utbetalt {already_paid:.2f} kr i feriepenger "
                f"for {year} i {year + 1}, som er mer enn ny avsetning ({target_fp:.2f} kr)."
            )
            blocks_posting = True

        lines.append(
            FeriepengerAdjustmentEmployeeLine(
                employee_id=emp.id,
                employee_name=emp.full_name,
                feriepenger_basis_ytd=basis_ytd,
                booked_feriepenger=booked_fp,
                booked_aga_feriepenger=booked_aga_fp,
                effective_rate=eff_rate,
                target_feriepenger=target_fp,
                target_aga_feriepenger=target_aga_fp,
                feriepenger_delta=fp_delta,
                aga_feriepenger_delta=aga_delta,
                already_paid_next_year=already_paid,
            )
        )

    lines.sort(key=lambda ln: (ln.employee_name, ln.employee_id))
    voucher_lines = _build_feriepenger_adjustment_voucher_lines(year=year, lines=lines)
    history = await _feriepenger_adjustment_history(db, company, year=year)

    has_delta = any(
        ln.feriepenger_delta != ZERO or ln.aga_feriepenger_delta != ZERO for ln in lines
    )
    if not lines:
        warnings.append(f"Ingen bokførte lønnskjøringer med feriepengegrunnlag funnet for {year}.")
    else:
        from ._holiday_pay import age_59_feriepenger_catchup_warnings

        warnings.extend(await age_59_feriepenger_catchup_warnings(db, company, year=year))

    return FeriepengerAdjustmentPreview(
        year=year,
        entry_date=effective_date,
        aga_zone=aga_zone,
        aga_beregningsregel=aga_rule,
        aga_rate=nominal_aga_rate,
        default_feriepenger_rate=default_fp_rate,
        target_rate=norm_target,
        total_basis_ytd=quantize_money(sum((ln.feriepenger_basis_ytd for ln in lines), ZERO)),
        total_booked_feriepenger=quantize_money(sum((ln.booked_feriepenger for ln in lines), ZERO)),
        total_booked_aga_feriepenger=quantize_money(
            sum((ln.booked_aga_feriepenger for ln in lines), ZERO)
        ),
        total_target_feriepenger=quantize_money(sum((ln.target_feriepenger for ln in lines), ZERO)),
        total_target_aga_feriepenger=quantize_money(
            sum((ln.target_aga_feriepenger for ln in lines), ZERO)
        ),
        total_feriepenger_delta=quantize_money(sum((ln.feriepenger_delta for ln in lines), ZERO)),
        total_aga_feriepenger_delta=quantize_money(
            sum((ln.aga_feriepenger_delta for ln in lines), ZERO)
        ),
        lines=lines,
        voucher_lines=voucher_lines,
        previous_adjustments=history,
        warnings=warnings,
        can_post=has_delta and not blocks_posting,
    )


async def post_feriepenger_adjustment(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    entry_date: date | None = None,
    target_rate: Decimal | None = None,
    employee_ids: Sequence[int] | None = None,
    apply_rate_to_settings: bool = False,
    note: str | None = None,
    user_id: int | None,
) -> FeriepengerAdjustmentResult:
    """Post one balanced ``LONN`` voucher adjusting YTD feriepenger accruals for ``year``."""
    # Lock the company row so concurrent adjustments serialize even before PayrollSettings exists.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    settings = await get_settings_for_company(db, company)

    preview = await preview_feriepenger_adjustment(
        db,
        company=company,
        year=year,
        entry_date=entry_date,
        target_rate=target_rate,
        employee_ids=employee_ids,
    )

    # Enforce open financial year and period locks (raises 409 on closed/locked).
    financial_year = await ledger_service.ensure_financial_year(
        db, company, preview.entry_date.year, on=preview.entry_date
    )

    for ln in preview.lines:
        if ln.already_paid_next_year > ZERO and ln.target_feriepenger < ln.already_paid_next_year:
            raise InvalidPayrollDataError(
                f"{ln.employee_name} har allerede fått utbetalt feriepenger for {year} "
                f"i {year + 1} som overstiger ny avsetning."
            )

    changed_lines = [
        ln
        for ln in preview.lines
        if ln.feriepenger_delta != ZERO or ln.aga_feriepenger_delta != ZERO
    ]
    if not changed_lines or not preview.voucher_lines:
        raise InvalidPayrollDataError(
            f"Feriepengeavsetningen stemmer allerede med valgt sats for {year}."
        )

    reject_nul_text(note)
    cleaned_note = note.strip() if note else None
    if cleaned_note is not None and len(cleaned_note) > 500:
        raise InvalidPayrollDataError("notatet kan ikke være lengre enn 500 tegn.")

    journal = await _ensure_payroll_journal(db, company)
    accounts = await _ensure_payroll_accounts(
        db, company, {item.account_number for item in preview.voucher_lines}
    )
    tx_number = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    now = utc_now()

    desc = f"Justering av feriepenger {year}"
    if cleaned_note:
        desc = f"{desc} - {cleaned_note}"[:255]

    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=tx_number,
        financial_year=financial_year.year,
        period=preview.entry_date.month,
        transaction_date=preview.entry_date,
        gl_posting_date=preview.entry_date,
        description=desc,
        voucher_type=PAYROLL_VOUCHER_TYPE,
        source_document_id=f"LONN-FP-JUST-{year}-{tx_number}",
        created_by_user_id=user_id,
    )
    voucher.lines = [
        TransactionLine(
            record_id=str(idx),
            account=accounts[item.account_number],
            description=item.description,
            debit=item.debit,
            credit=item.credit,
        )
        for idx, item in enumerate(preview.voucher_lines, start=1)
    ]
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()

    for ln in changed_lines:
        db.add(
            FeriepengerAdjustment(
                company_id=company.id,
                employee_id=ln.employee_id,
                year=year,
                entry_date=preview.entry_date,
                feriepenger_basis=ln.feriepenger_basis_ytd,
                previous_accrued=ln.booked_feriepenger,
                new_rate=ln.effective_rate,
                new_accrued=ln.target_feriepenger,
                feriepenger_delta=ln.feriepenger_delta,
                aga_rate=preview.aga_rate,
                aga_feriepenger_delta=ln.aga_feriepenger_delta,
                transaction_pk=voucher.id,
                note=cleaned_note,
                created_by_user_id=user_id,
                created_at=now,
            )
        )

    settings_updated = False
    if apply_rate_to_settings and preview.target_rate is not None:
        if employee_ids is None:
            settings.default_feriepenger_rate = preview.target_rate
            settings.updated_at = now
            settings.updated_by_user_id = user_id
            if settings.id is None:
                try:
                    async with db.begin_nested():
                        db.add(settings)
                        await db.flush()
                except IntegrityError:
                    existing_settings = await db.scalar(
                        select(PayrollSettings)
                        .where(PayrollSettings.company_id == company.id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                    if existing_settings is None:
                        raise
                    existing_settings.default_feriepenger_rate = preview.target_rate
                    existing_settings.updated_at = now
                    existing_settings.updated_by_user_id = user_id
                    settings = existing_settings
            affected_ids = [ln.employee_id for ln in preview.lines]
            if affected_ids:
                emp_objs = list(
                    await db.scalars(
                        select(Employee).where(
                            Employee.company_id == company.id,
                            Employee.id.in_(affected_ids),
                        )
                    )
                )
                for emp in emp_objs:
                    if (
                        emp.feriepenger_rate is not None
                        and emp.feriepenger_rate != preview.target_rate
                    ):
                        emp.feriepenger_rate = None
                        emp.updated_at = now
            settings_updated = True
        else:
            emp_objs = list(
                await db.scalars(
                    select(Employee).where(
                        Employee.company_id == company.id,
                        Employee.id.in_(sorted({int(eid) for eid in employee_ids})),
                    )
                )
            )
            for emp in emp_objs:
                emp.feriepenger_rate = preview.target_rate
                emp.updated_at = now
            settings_updated = bool(emp_objs)

    await db.flush()

    return FeriepengerAdjustmentResult(
        year=year,
        entry_date=preview.entry_date,
        transaction_pk=voucher.id,
        voucher_number=voucher.transaction_id,
        total_feriepenger_delta=preview.total_feriepenger_delta,
        total_aga_feriepenger_delta=preview.total_aga_feriepenger_delta,
        affected_employees=len(changed_lines),
        settings_updated=settings_updated,
        lines=preview.lines,
        voucher_lines=preview.voucher_lines,
    )


@dataclass(frozen=True)
class FeriepengerAdjustmentReversalResult:
    year: int
    original_transaction_pk: int
    reversal_transaction_pk: int
    reversal_voucher_number: str


async def reverse_feriepenger_adjustment(
    db: AsyncSession,
    *,
    company: Company,
    transaction_pk: int,
    reason: str,
    user_id: int | None,
) -> FeriepengerAdjustmentReversalResult:
    """Reverse a posted feriepenger adjustment voucher via ``posting.build_reversal``."""
    reject_nul_required(reason)
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 5:
        raise InvalidPayrollDataError(
            "reversering av feriepengejustering krever en skriftlig begrunnelse (minst 5 tegn)"
        )
    if not is_valid_pg_int32(transaction_pk):
        raise PayrollRunNotFoundError("finner ikke feriepengejusteringen")

    # Canonical lock order: Company -> FeriepengerAdjustment, serializing with
    # post_feriepenger_adjustment and post_payroll_run.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())

    adj_rows = list(
        await db.scalars(
            select(FeriepengerAdjustment)
            .where(
                FeriepengerAdjustment.company_id == company.id,
                FeriepengerAdjustment.transaction_pk == transaction_pk,
            )
            .order_by(FeriepengerAdjustment.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not adj_rows:
        raise PayrollRunNotFoundError("finner ikke feriepengejusteringen")

    already_reversed = await db.scalar(
        select(Transaction.id).where(Transaction.reverses_transaction_pk == transaction_pk)
    )
    if already_reversed is not None:
        raise PayrollRunStateError("feriepengejusteringen er allerede reversert")

    original = await ledger_service.get_voucher(db, company=company, voucher_pk=transaction_pk)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )
    now = utc_now()
    tx_number = await ledger_service._next_voucher_number(
        db, original.journal_id, financial_year.year
    )
    year = adj_rows[0].year
    reversal = posting.build_reversal(
        original,
        transaction_id=tx_number,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av feriepengejustering {year} ({original.transaction_id})",
    )
    reversal.reverses_transaction_pk = original.id
    reversal.created_by_user_id = user_id
    posting.post(reversal, now=now)
    db.add(reversal)
    await db.flush()

    db.add(
        VoucherExplanation(
            company_id=company.id,
            transaction_pk=reversal.id,
            text=cleaned_reason[:4000],
        )
    )
    await db.flush()

    return FeriepengerAdjustmentReversalResult(
        year=year,
        original_transaction_pk=original.id,
        reversal_transaction_pk=reversal.id,
        reversal_voucher_number=reversal.transaction_id,
    )
