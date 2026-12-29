"""Payroll run draft CRUD, listing, and live ledger settlement status."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.ledger.chart import (
    AGA_PAYABLE_ACCOUNT,
    SALARY_PAYABLE_ACCOUNT,
    WITHHOLDING_TAX_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.orgnr import require_company_orgnr
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._decimals import MAX_PAYROLL_AMOUNT, check_payroll_decimal
from myntos.domain.lonn._guards import is_valid_pg_int32
from myntos.domain.lonn.errors import (
    PayrollRunConflictError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
)
from myntos.domain.lonn.models import (
    Employee,
    PayrollRun,
    PayrollRunBenefitLine,
    PayrollRunDeductionLine,
    PayrollRunLine,
    PayrollRunStatus,
    PayrollVariableLine,
)
from myntos.domain.reise.errors import TravelClaimNotFoundError
from myntos.domain.reise.models import TravelClaim

from ._common import (
    DraftLineOverridePatch,
    LineOverrideInput,
    VariableLineInput,
    _release_payroll_run_timesheets,
)
from ._preview_rules import existing_period_run_statuses
from .preview import _compute_payroll_preview


async def create_payroll_run_draft(
    db: AsyncSession,
    *,
    company: Company,
    user_id: int | None,
    year: int,
    month: int,
    payday: date | None = None,
    is_june_settlement: bool = False,
    halv_skatt: bool = False,
    overrides: Sequence[LineOverrideInput] = (),
    variable_lines: Sequence[VariableLineInput] = (),
    travel_claim_ids: Sequence[int] = (),
    allow_duplicate: bool = False,
) -> PayrollRun:
    """Create a mutable ``utkast`` payroll run from :func:`preview_payroll_run`."""
    require_company_orgnr(company, feature="Lønn, skattekort og A-melding")
    # Serialize draft creation per company so two concurrent requests cannot
    # both bypass the duplicate-month guard.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    if not allow_duplicate:
        has_posted, has_draft = await existing_period_run_statuses(
            db, company, year=year, month=month
        )
        period_str = f"{year:04d}-{month:02d}"
        if has_posted:
            raise PayrollRunConflictError(
                f"det finnes allerede en bokført lønnskjøring for {period_str}. "
                "Bekreft at du vil opprette en ekstra kjøring eller korreksjon for samme måned."
            )
        if has_draft:
            raise PayrollRunConflictError(
                f"det finnes allerede et utkast til lønnskjøring for {period_str}. "
                "Endre eller slett det eksisterende utkastet, eller bekreft at du vil opprette "
                "en ekstra kjøring."
            )
    if travel_claim_ids:
        if any(not is_valid_pg_int32(cid) for cid in travel_claim_ids):
            raise TravelClaimNotFoundError("finner ikke reiseregningen i dette selskapet")
        # Lock targeted travel claims up front so two concurrent draft runs
        # cannot attach the same claim to different payroll runs.
        await db.execute(
            select(TravelClaim.id)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.id.in_(sorted(set(travel_claim_ids))),
            )
            .order_by(TravelClaim.id.asc())
            .with_for_update()
        )
    preview, resolved_claims = await _compute_payroll_preview(
        db,
        company=company,
        year=year,
        month=month,
        payday=payday,
        is_june_settlement=is_june_settlement,
        halv_skatt=halv_skatt,
        overrides=overrides,
        variable_lines=variable_lines,
        travel_claim_ids=travel_claim_ids,
    )
    run = PayrollRun(
        company_id=company.id,
        year=preview.year,
        month=preview.month,
        period=preview.period,
        payday=preview.payday,
        status=PayrollRunStatus.UTKAST.value,
        is_june_settlement=preview.is_june_settlement,
        halv_skatt=preview.halv_skatt,
        aga_zone=preview.aga_zone,
        aga_beregningsregel=preview.aga_beregningsregel,
        aga_rate=preview.aga_rate,
        otp_rate=preview.otp_rate,
        total_gross=preview.total_gross,
        total_holiday_pay_payout=preview.total_holiday_pay_payout,
        total_vacation_deduction=preview.total_vacation_deduction,
        total_forskuddstrekk=preview.total_forskuddstrekk,
        total_net=preview.total_net,
        total_aga=preview.total_aga,
        total_feriepenger_accrued=preview.total_feriepenger_accrued,
        total_aga_feriepenger_accrued=preview.total_aga_feriepenger_accrued,
        total_otp=preview.total_otp,
        total_travel_tax_free=preview.total_travel_tax_free,
        total_travel_taxable=preview.total_travel_taxable,
        total_net_deduction=preview.total_net_deduction,
        total_taxable_benefits=preview.total_taxable_benefits,
        total_garnishment_deduction=preview.total_garnishment_deduction,
        created_at=utc_now(),
        created_by_user_id=user_id,
    )
    run.lines = [
        PayrollRunLine(
            company_id=company.id,
            employee_id=ln.employee_id,
            employment_id=ln.employment_id,
            employee_name=ln.employee_name,
            skattekort_type=ln.skattekort_type,
            skattekort_tabell=ln.skattekort_tabell,
            skattekort_prosent=ln.skattekort_prosent,
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            holiday_pay_payout=ln.holiday_pay_payout,
            holiday_pay_prior_year_part=ln.holiday_pay_prior_year_part,
            holiday_pay_same_year_part=ln.holiday_pay_same_year_part,
            gross_salary=ln.gross_salary,
            forskuddstrekk=ln.forskuddstrekk,
            extra_forskuddstrekk=ln.extra_forskuddstrekk,
            extra_tax_override_amount=ln.extra_tax_override_amount,
            extra_tax_override_min_percent=ln.extra_tax_override_min_percent,
            target_forskuddstrekk_override=ln.target_forskuddstrekk_override,
            net_pay=ln.net_pay,
            feriepenger_basis=ln.feriepenger_basis,
            feriepenger_rate=ln.feriepenger_rate,
            feriepenger_accrued=ln.feriepenger_accrued,
            aga_basis=ln.aga_basis,
            aga_amount=ln.aga_amount,
            aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
            otp_basis=ln.otp_basis,
            otp_amount=ln.otp_amount,
            travel_tax_free=ln.travel_tax_free,
            travel_taxable=ln.travel_taxable,
            net_deduction=ln.net_deduction,
            taxable_benefits=ln.taxable_benefits,
            garnishment_deduction=ln.garnishment_deduction,
        )
        for ln in preview.lines
    ]
    db.add(run)
    await db.flush()

    for line_row, computed in zip(run.lines, preview.lines, strict=True):
        for cvl in computed.variable_lines:
            db.add(
                PayrollVariableLine(
                    company_id=company.id,
                    payroll_run_id=run.id,
                    payroll_run_line_id=line_row.id,
                    employee_id=cvl.employee_id,
                    pay_code_id=cvl.pay_code_id,
                    kind=cvl.kind,
                    description=cvl.description,
                    hours=cvl.hours,
                    rate=cvl.rate,
                    amount=cvl.amount,
                    gl_account=cvl.gl_account,
                    aga_liable=cvl.aga_liable,
                    taxable=cvl.taxable,
                    amelding_beskrivelse=cvl.amelding_beskrivelse,
                    feriepenger_eligible=cvl.feriepenger_eligible,
                    is_net_deduction=cvl.is_net_deduction,
                )
            )
        for bl in computed.benefit_lines:
            db.add(
                PayrollRunBenefitLine(
                    company_id=company.id,
                    payroll_run_id=run.id,
                    payroll_run_line_id=line_row.id,
                    employee_id=bl.employee_id,
                    benefit_id=bl.benefit_id,
                    benefit_kind=bl.benefit_kind,
                    description=bl.description,
                    gl_account=bl.gl_account,
                    taxable_value=bl.taxable_value,
                )
            )
        for dl in computed.deduction_lines:
            db.add(
                PayrollRunDeductionLine(
                    company_id=company.id,
                    payroll_run_id=run.id,
                    payroll_run_line_id=line_row.id,
                    employee_id=dl.employee_id,
                    deduction_id=dl.deduction_id,
                    deduction_kind=dl.deduction_kind,
                    creditor_name=dl.creditor_name,
                    gl_account=dl.gl_account,
                    amount=dl.amount,
                )
            )

    for claim, emp in resolved_claims:
        claim.payroll_run_id = run.id
        if claim.employee_id is None:
            claim.employee_id = emp.id
    await db.flush()

    return await get_payroll_run(db, company, run.id)


async def list_payroll_runs(
    db: AsyncSession, company: Company, *, year: int | None = None
) -> list[PayrollRun]:
    query = (
        select(PayrollRun)
        .options(
            selectinload(PayrollRun.lines)
            .selectinload(PayrollRunLine.employee)
            .selectinload(Employee.employments),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.variable_lines),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.benefit_lines),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.deduction_lines),
        )
        .where(PayrollRun.company_id == company.id)
        .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
    )
    if year is not None:
        if isinstance(year, bool) or not 1 <= year <= 9999:
            return []
        query = query.where(PayrollRun.year == year)
    return list(await db.scalars(query))


async def get_payroll_run(db: AsyncSession, company: Company, payroll_run_id: int) -> PayrollRun:
    if not is_valid_pg_int32(payroll_run_id):
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    row = await db.scalar(
        select(PayrollRun)
        .options(
            selectinload(PayrollRun.lines)
            .selectinload(PayrollRunLine.employee)
            .selectinload(Employee.employments),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.employment),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.variable_lines),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.benefit_lines),
            selectinload(PayrollRun.lines).selectinload(PayrollRunLine.deduction_lines),
        )
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    return row


@dataclass(frozen=True)
class PayrollRunPaymentItemStatus:
    """Ledger settlement state for one payroll liability account (2930, 2600, or 2770)."""

    account_number: str
    run_amount: Decimal
    remaining_amount: Decimal
    account_balance: Decimal
    status: str  # "not_applicable" | "open" | "partial" | "paid"


@dataclass(frozen=True)
class PayrollRunPaymentStatus:
    """Settlement state of the three bank payouts belonging to one posted payroll run."""

    net_salary: PayrollRunPaymentItemStatus
    forskuddstrekk: PayrollRunPaymentItemStatus
    aga: PayrollRunPaymentItemStatus
    open_count: int
    all_settled: bool


async def payment_status_by_run(
    db: AsyncSession, company: Company, run_ids: Sequence[int]
) -> dict[int, PayrollRunPaymentStatus]:
    """Derive live paid/open status for posted payroll runs from ledger accounts 2930, 2600, 2770.

    Why account balances instead of trying to match individual cash-flow vouchers
    by description or exact amount: Norwegian employers routinely pay bimonthly
    AGA for two months in one transfer, pay multiple employees separately, or
    import bank payouts from Excel/bank statements. Walking all posted payroll
    runs newest-to-oldest against ``max(0, credit - debit)`` on 2930, 2600, and
    2770 settles prior-year opening balances and older months first (FIFO), works
    identically regardless of how payouts were booked, and handles partial
    payments and NAV AGA reductions automatically.
    """
    target_ids = set(run_ids)
    if not target_ids:
        return {}

    liability_accounts = (
        SALARY_PAYABLE_ACCOUNT,
        WITHHOLDING_TAX_ACCOUNT,
        AGA_PAYABLE_ACCOUNT,
    )
    bal_rows = await db.execute(
        select(
            Account.account_number,
            func.coalesce(func.sum(TransactionLine.credit - TransactionLine.debit), ZERO),
        )
        .join(TransactionLine, TransactionLine.account_id == Account.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Account.company_id == company.id,
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Account.account_number.in_(liability_accounts),
        )
        .group_by(Account.account_number)
    )
    balances: dict[str, Decimal] = dict.fromkeys(liability_accounts, ZERO)
    for acct_no, raw_bal in bal_rows:
        balances[str(acct_no)] = quantize_money(Decimal(raw_bal or ZERO))

    # Always walk every posted run for this company newest-to-oldest (even when the
    # caller filtered to one year) so newer unpaid runs claim the live open balance
    # before older already-paid runs.
    posted_runs = (
        await db.execute(
            select(
                PayrollRun.id,
                PayrollRun.total_net,
                PayrollRun.total_forskuddstrekk,
                PayrollRun.total_aga,
            )
            .where(
                PayrollRun.company_id == company.id,
                PayrollRun.status == PayrollRunStatus.BOKFORT.value,
            )
            .order_by(PayrollRun.year.desc(), PayrollRun.month.desc(), PayrollRun.id.desc())
        )
    ).all()

    remaining_open: dict[str, Decimal] = {acct: max(ZERO, bal) for acct, bal in balances.items()}

    def _allocate(acct: str, raw_amount: Decimal) -> PayrollRunPaymentItemStatus:
        run_amt = max(ZERO, quantize_money(raw_amount))
        acct_bal = balances[acct]
        if run_amt == ZERO:
            return PayrollRunPaymentItemStatus(
                account_number=acct,
                run_amount=ZERO,
                remaining_amount=ZERO,
                account_balance=acct_bal,
                status="not_applicable",
            )
        unpaid = min(run_amt, remaining_open[acct])
        remaining_open[acct] -= unpaid
        if unpaid == ZERO:
            item_status = "paid"
        elif unpaid < run_amt:
            item_status = "partial"
        else:
            item_status = "open"
        return PayrollRunPaymentItemStatus(
            account_number=acct,
            run_amount=run_amt,
            remaining_amount=unpaid,
            account_balance=acct_bal,
            status=item_status,
        )

    result: dict[int, PayrollRunPaymentStatus] = {}
    for run_id, total_net, total_tax, total_aga in posted_runs:
        net_item = _allocate(SALARY_PAYABLE_ACCOUNT, total_net)
        tax_item = _allocate(WITHHOLDING_TAX_ACCOUNT, total_tax)
        aga_item = _allocate(AGA_PAYABLE_ACCOUNT, total_aga)
        if run_id in target_ids:
            items = (net_item, tax_item, aga_item)
            open_count = sum(1 for item in items if item.status in ("open", "partial"))
            has_any = any(item.status != "not_applicable" for item in items)
            result[run_id] = PayrollRunPaymentStatus(
                net_salary=net_item,
                forskuddstrekk=tax_item,
                aga=aga_item,
                open_count=open_count,
                all_settled=has_any and open_count == 0,
            )
    return result


async def update_payroll_run_draft(
    db: AsyncSession,
    *,
    company: Company,
    payroll_run_id: int,
    payday: date | None = None,
    is_june_settlement: bool | None = None,
    halv_skatt: bool | None = None,
    overrides: Sequence[DraftLineOverridePatch] | None = None,
    variable_lines: Sequence[VariableLineInput] | None = None,
    travel_claim_ids: Sequence[int] | None = None,
) -> PayrollRun:
    """Update an unposted ``utkast`` payroll run and recompute all tax, AGA, and OTP figures.

    Posted and reversed runs are immutable (bokføringsloven) and refuse updates
    with :class:`PayrollRunStateError` (HTTP 409). Omitting any field preserves
    the draft's current value while recomputing withholding tax, holiday pay,
    AGA, and OTP against the company's current settings and tax cards.
    """
    # Canonical lock order: Company -> PayrollRun -> TravelClaim (id ASC),
    # matching create_payroll_run_draft, post_payroll_run, and delete_payroll_run_draft.
    if not is_valid_pg_int32(payroll_run_id):
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    locked = await db.scalar(
        select(PayrollRun)
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError(
            "en bokført eller reversert lønnskjøring kan ikke endres. Bruk reversering for "
            "bokførte lønnskjøringer."
        )

    effective_payday = payday if payday is not None else run.payday
    effective_june = (
        is_june_settlement if is_june_settlement is not None else run.is_june_settlement
    )
    effective_halv = halv_skatt if halv_skatt is not None else run.halv_skatt

    # Build baseline per-employee overrides from the existing draft lines so partial
    # updates (for example editing only one employee's base salary or changing payday)
    # preserve other previously adjusted lines in the same draft.
    baseline_overrides: dict[int, LineOverrideInput] = {}
    for ln in run.lines:
        # When toggling June settlement off, drop prior holiday_pay_payout unless explicitly passed.
        # When toggling June settlement on (False -> True), pass None so auto-accrual computes it.
        # When unchanged, preserve both June payouts and non-June offboarding payouts.
        if effective_june != run.is_june_settlement:
            existing_hp: Decimal | None = None
            existing_hp_prior: Decimal | None = None
            existing_hp_same: Decimal | None = None
        elif effective_june or ln.holiday_pay_payout > ZERO:
            existing_hp = ln.holiday_pay_payout
            existing_hp_prior = ln.holiday_pay_prior_year_part
            existing_hp_same = ln.holiday_pay_same_year_part
        else:
            existing_hp = None
            existing_hp_prior = None
            existing_hp_same = None
        baseline_overrides[ln.employee_id] = LineOverrideInput(
            employee_id=ln.employee_id,
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            holiday_pay_payout=existing_hp,
            holiday_pay_prior_year_part=existing_hp_prior,
            holiday_pay_same_year_part=existing_hp_same,
            extra_tax_amount=ln.extra_tax_override_amount,
            extra_tax_min_percent=ln.extra_tax_override_min_percent,
            target_forskuddstrekk=ln.target_forskuddstrekk_override,
        )

    if overrides is not None:
        for patch in overrides:
            prev = baseline_overrides.get(patch.employee_id)
            setting_target = patch.target_forskuddstrekk is not None
            setting_extra = (
                patch.extra_tax_amount is not None and patch.extra_tax_amount > ZERO
            ) or (patch.extra_tax_min_percent is not None and patch.extra_tax_min_percent > ZERO)
            next_extra_amt = (
                None
                if (
                    patch.clear_extra_tax_amount_override
                    or (setting_target and patch.extra_tax_amount is None)
                )
                else (
                    patch.extra_tax_amount
                    if patch.extra_tax_amount is not None
                    else (prev.extra_tax_amount if prev is not None else None)
                )
            )
            next_extra_pct = (
                None
                if (
                    patch.clear_extra_tax_min_percent_override
                    or (setting_target and patch.extra_tax_min_percent is None)
                )
                else (
                    patch.extra_tax_min_percent
                    if patch.extra_tax_min_percent is not None
                    else (prev.extra_tax_min_percent if prev is not None else None)
                )
            )
            next_target_tax = (
                None
                if (
                    patch.clear_target_forskuddstrekk_override
                    or (setting_extra and not setting_target)
                )
                else (
                    patch.target_forskuddstrekk
                    if patch.target_forskuddstrekk is not None
                    else (prev.target_forskuddstrekk if prev is not None else None)
                )
            )
            patch_hp = (
                check_payroll_decimal(patch.holiday_pay_payout, max_abs=MAX_PAYROLL_AMOUNT)
                if patch.holiday_pay_payout is not None
                else None
            )
            patch_hp_prior = (
                check_payroll_decimal(patch.holiday_pay_prior_year_part, max_abs=MAX_PAYROLL_AMOUNT)
                if patch.holiday_pay_prior_year_part is not None
                else None
            )
            patch_hp_same = (
                check_payroll_decimal(patch.holiday_pay_same_year_part, max_abs=MAX_PAYROLL_AMOUNT)
                if patch.holiday_pay_same_year_part is not None
                else None
            )
            next_hp = (
                patch_hp
                if patch_hp is not None
                else (prev.holiday_pay_payout if prev is not None else None)
            )
            hp_changed = (
                patch_hp is not None
                and prev is not None
                and prev.holiday_pay_payout is not None
                and quantize_money(patch_hp) != quantize_money(prev.holiday_pay_payout)
            )
            if patch.holiday_pay_earning_year is not None:
                next_hp_year: str | int | None = patch.holiday_pay_earning_year
                next_hp_prior: Decimal | None = None
                next_hp_same: Decimal | None = None
            elif patch_hp_prior is not None or patch_hp_same is not None:
                next_hp_year = None
                next_hp_prior = patch_hp_prior
                next_hp_same = patch_hp_same
                if patch_hp is None and next_hp_prior is not None and next_hp_same is not None:
                    next_hp = quantize_money(next_hp_prior + next_hp_same)
            elif hp_changed:
                next_hp_year = None
                next_hp_prior = None
                next_hp_same = None
            else:
                next_hp_year = prev.holiday_pay_earning_year if prev is not None else None
                next_hp_prior = prev.holiday_pay_prior_year_part if prev is not None else None
                next_hp_same = prev.holiday_pay_same_year_part if prev is not None else None
            baseline_overrides[patch.employee_id] = LineOverrideInput(
                employee_id=patch.employee_id,
                base_salary=(
                    patch.base_salary
                    if patch.base_salary is not None
                    else (prev.base_salary if prev is not None else None)
                ),
                bonus=(
                    patch.bonus
                    if patch.bonus is not None
                    else (prev.bonus if prev is not None else ZERO)
                ),
                other_taxable=(
                    patch.other_taxable
                    if patch.other_taxable is not None
                    else (prev.other_taxable if prev is not None else ZERO)
                ),
                vacation_deduction=(
                    patch.vacation_deduction
                    if patch.vacation_deduction is not None
                    else (prev.vacation_deduction if prev is not None else ZERO)
                ),
                holiday_pay_payout=next_hp,
                holiday_pay_earning_year=next_hp_year,
                holiday_pay_prior_year_part=next_hp_prior,
                holiday_pay_same_year_part=next_hp_same,
                extra_tax_amount=next_extra_amt,
                extra_tax_min_percent=next_extra_pct,
                target_forskuddstrekk=next_target_tax,
            )

    if variable_lines is not None:
        effective_var_lines = list(variable_lines)
    else:
        effective_var_lines = []
        for ln in run.lines:
            for vl in ln.variable_lines:
                uses_hours_rate = vl.hours is not None and vl.rate is not None
                effective_var_lines.append(
                    VariableLineInput(
                        employee_id=vl.employee_id,
                        kind=vl.kind,
                        description=vl.description,
                        hours=vl.hours if uses_hours_rate else None,
                        rate=vl.rate if uses_hours_rate else None,
                        amount=None if uses_hours_rate else vl.amount,
                        feriepenger_eligible=vl.feriepenger_eligible,
                        is_net_deduction=vl.is_net_deduction,
                        pay_code_id=vl.pay_code_id,
                        gl_account=vl.gl_account,
                        aga_liable=vl.aga_liable,
                        taxable=vl.taxable,
                        amelding_beskrivelse=vl.amelding_beskrivelse,
                    )
                )

    current_claim_ids = list(
        await db.scalars(
            select(TravelClaim.id)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
            .order_by(TravelClaim.id.asc())
        )
    )
    effective_claim_ids = (
        list(travel_claim_ids) if travel_claim_ids is not None else list(current_claim_ids)
    )
    if any(not is_valid_pg_int32(cid) for cid in effective_claim_ids):
        raise TravelClaimNotFoundError("finner ikke reiseregningen i dette selskapet")
    # Lock the union of currently linked claims (including any being unlinked)
    # and newly requested claims in ascending id order so claim swaps never AB-BA deadlock.
    claim_ids_to_lock = sorted(set(current_claim_ids) | set(effective_claim_ids))
    if claim_ids_to_lock:
        await db.execute(
            select(TravelClaim.id)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.id.in_(claim_ids_to_lock),
            )
            .order_by(TravelClaim.id.asc())
            .with_for_update()
        )
    current_claims = (
        list(
            await db.scalars(
                select(TravelClaim)
                .where(
                    TravelClaim.company_id == company.id,
                    TravelClaim.payroll_run_id == run.id,
                )
                .order_by(TravelClaim.id.asc())
                .execution_options(populate_existing=True)
            )
        )
        if current_claim_ids
        else []
    )

    preview, resolved_claims = await _compute_payroll_preview(
        db,
        company=company,
        year=run.year,
        month=run.month,
        payday=effective_payday,
        is_june_settlement=effective_june,
        halv_skatt=effective_halv,
        overrides=list(baseline_overrides.values()),
        variable_lines=effective_var_lines,
        travel_claim_ids=effective_claim_ids,
        allow_run_id=run.id,
        include_employee_ids={ln.employee_id for ln in run.lines},
    )

    run.payday = preview.payday
    run.is_june_settlement = preview.is_june_settlement
    run.halv_skatt = preview.halv_skatt
    run.aga_zone = preview.aga_zone
    run.aga_beregningsregel = preview.aga_beregningsregel
    run.aga_rate = preview.aga_rate
    run.otp_rate = preview.otp_rate
    run.total_gross = preview.total_gross
    run.total_holiday_pay_payout = preview.total_holiday_pay_payout
    run.total_vacation_deduction = preview.total_vacation_deduction
    run.total_forskuddstrekk = preview.total_forskuddstrekk
    run.total_net = preview.total_net
    run.total_aga = preview.total_aga
    run.total_feriepenger_accrued = preview.total_feriepenger_accrued
    run.total_aga_feriepenger_accrued = preview.total_aga_feriepenger_accrued
    run.total_otp = preview.total_otp
    run.total_travel_tax_free = preview.total_travel_tax_free
    run.total_travel_taxable = preview.total_travel_taxable
    run.total_net_deduction = preview.total_net_deduction
    run.total_taxable_benefits = preview.total_taxable_benefits
    run.total_garnishment_deduction = preview.total_garnishment_deduction

    # Flush orphan deletes before inserting replacement rows so the unique
    # (payroll_run_id, employee_id) constraint never collides on PostgreSQL.
    run.lines.clear()
    await db.flush()

    run.lines = [
        PayrollRunLine(
            company_id=company.id,
            employee_id=ln.employee_id,
            employment_id=ln.employment_id,
            employee_name=ln.employee_name,
            skattekort_type=ln.skattekort_type,
            skattekort_tabell=ln.skattekort_tabell,
            skattekort_prosent=ln.skattekort_prosent,
            base_salary=ln.base_salary,
            bonus=ln.bonus,
            other_taxable=ln.other_taxable,
            vacation_deduction=ln.vacation_deduction,
            holiday_pay_payout=ln.holiday_pay_payout,
            holiday_pay_prior_year_part=ln.holiday_pay_prior_year_part,
            holiday_pay_same_year_part=ln.holiday_pay_same_year_part,
            gross_salary=ln.gross_salary,
            forskuddstrekk=ln.forskuddstrekk,
            extra_forskuddstrekk=ln.extra_forskuddstrekk,
            extra_tax_override_amount=ln.extra_tax_override_amount,
            extra_tax_override_min_percent=ln.extra_tax_override_min_percent,
            target_forskuddstrekk_override=ln.target_forskuddstrekk_override,
            net_pay=ln.net_pay,
            feriepenger_basis=ln.feriepenger_basis,
            feriepenger_rate=ln.feriepenger_rate,
            feriepenger_accrued=ln.feriepenger_accrued,
            aga_basis=ln.aga_basis,
            aga_amount=ln.aga_amount,
            aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
            otp_basis=ln.otp_basis,
            otp_amount=ln.otp_amount,
            travel_tax_free=ln.travel_tax_free,
            travel_taxable=ln.travel_taxable,
            net_deduction=ln.net_deduction,
            taxable_benefits=ln.taxable_benefits,
            garnishment_deduction=ln.garnishment_deduction,
        )
        for ln in preview.lines
    ]
    await db.flush()

    for line_row, computed in zip(run.lines, preview.lines, strict=True):
        for cvl in computed.variable_lines:
            db.add(
                PayrollVariableLine(
                    company_id=company.id,
                    payroll_run_id=run.id,
                    payroll_run_line_id=line_row.id,
                    employee_id=cvl.employee_id,
                    pay_code_id=cvl.pay_code_id,
                    kind=cvl.kind,
                    description=cvl.description,
                    hours=cvl.hours,
                    rate=cvl.rate,
                    amount=cvl.amount,
                    gl_account=cvl.gl_account,
                    aga_liable=cvl.aga_liable,
                    taxable=cvl.taxable,
                    amelding_beskrivelse=cvl.amelding_beskrivelse,
                    feriepenger_eligible=cvl.feriepenger_eligible,
                    is_net_deduction=cvl.is_net_deduction,
                )
            )
        for bl in computed.benefit_lines:
            db.add(
                PayrollRunBenefitLine(
                    company_id=company.id,
                    payroll_run_id=run.id,
                    payroll_run_line_id=line_row.id,
                    employee_id=bl.employee_id,
                    benefit_id=bl.benefit_id,
                    benefit_kind=bl.benefit_kind,
                    description=bl.description,
                    gl_account=bl.gl_account,
                    taxable_value=bl.taxable_value,
                )
            )
        for dl in computed.deduction_lines:
            db.add(
                PayrollRunDeductionLine(
                    company_id=company.id,
                    payroll_run_id=run.id,
                    payroll_run_line_id=line_row.id,
                    employee_id=dl.employee_id,
                    deduction_id=dl.deduction_id,
                    deduction_kind=dl.deduction_kind,
                    creditor_name=dl.creditor_name,
                    gl_account=dl.gl_account,
                    amount=dl.amount,
                )
            )

    resolved_ids = {claim.id for claim, _ in resolved_claims}
    for claim in current_claims:
        if claim.id not in resolved_ids:
            claim.payroll_run_id = None
    for claim, emp in resolved_claims:
        claim.payroll_run_id = run.id
        if claim.employee_id is None:
            claim.employee_id = emp.id
    await db.flush()
    db.expire(run)

    return await get_payroll_run(db, company, payroll_run_id)


async def delete_payroll_run_draft(
    db: AsyncSession, *, company: Company, payroll_run_id: int
) -> None:
    """Delete an unposted ``utkast`` payroll run. Posted runs are immutable."""
    if not is_valid_pg_int32(payroll_run_id):
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    # Canonical lock order: Company -> PayrollRun -> TimesheetPeriod.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    await db.execute(
        select(PayrollRun.id)
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
        .with_for_update()
    )
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError(
            "en bokført eller reversert lønnskjøring kan ikke slettes. Bruk reversering for "
            "bokførte lønnskjøringer."
        )
    linked_claims = list(
        await db.scalars(
            select(TravelClaim)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
            .order_by(TravelClaim.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    for claim in linked_claims:
        claim.payroll_run_id = None

    # Release any transferred timesheet periods and entries linked to this draft
    # in canonical TimesheetPeriod (id ASC) -> TimeEntry (id ASC) lock order so
    # hours are never stranded in ``overfort_lonn`` / locked after deletion.
    await _release_payroll_run_timesheets(db, company_id=company.id, payroll_run_id=run.id)

    await db.delete(run)
    await db.flush()
