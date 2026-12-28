"""Payroll run posting, audit-trail reversal, and payslip PDF retrieval."""

from __future__ import annotations

import hashlib
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.bilag.models import PDF_CONTENT_TYPE, VoucherExplanation
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import PAYROLL_VOUCHER_TYPE
from myntos.domain.ledger.models import Company, TaxCode, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn import payslip_pdf
from myntos.domain.lonn.errors import (
    InvalidPayrollDataError,
    PayrollRunConflictError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
    PayslipNotFoundError,
)
from myntos.domain.lonn.models import (
    EmployeeDeduction,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
)
from myntos.domain.reise.models import ClaimStatus, TravelClaim
from myntos.domain.timer.models import TimeEntry, TimesheetPeriod, TimesheetStatus
from myntos.storage.base import DocumentStorage, ObjectNotFoundError

from ._common import (
    ComputedBenefitLine,
    ComputedDeductionLine,
    ComputedRunLine,
    ComputedVariableLine,
    _company_address,
    _ensure_payroll_accounts,
    _ensure_payroll_journal,
    logger,
)
from ._holiday_pay import (
    compute_accrued_aga_released,
    compute_holiday_pay_state,
    resolve_holiday_pay_split,
)
from ._posting_freshness import assert_payroll_draft_figures_fresh
from ._preview_rules import holiday_pay_paid_in_year
from .drafts import get_payroll_run
from .preview import _ytd_totals_for_year
from .voucher_plan import _build_travel_voucher_lines, _build_voucher_plan


def _to_payslip_variable_lines(
    line: PayrollRunLine,
) -> tuple[payslip_pdf.PayslipVariableLine, ...]:
    return tuple(
        payslip_pdf.PayslipVariableLine(
            kind=vl.kind,
            description=vl.description,
            hours=vl.hours,
            rate=vl.rate,
            amount=vl.amount,
            is_net_deduction=vl.is_net_deduction,
            taxable=vl.taxable,
        )
        for vl in line.variable_lines
    )


def _to_payslip_benefit_lines(
    line: PayrollRunLine,
) -> tuple[payslip_pdf.PayslipBenefitLine, ...]:
    return tuple(
        payslip_pdf.PayslipBenefitLine(
            benefit_kind=bl.benefit_kind,
            description=bl.description,
            taxable_value=bl.taxable_value,
        )
        for bl in line.benefit_lines
    )


def _to_payslip_deduction_lines(
    line: PayrollRunLine,
) -> tuple[payslip_pdf.PayslipDeductionLine, ...]:
    return tuple(
        payslip_pdf.PayslipDeductionLine(
            deduction_kind=dl.deduction_kind,
            creditor_name=dl.creditor_name,
            amount=dl.amount,
        )
        for dl in line.deduction_lines
    )


async def post_payroll_run(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    payroll_run_id: int,
    user_id: int | None,
    allow_duplicate: bool = False,
) -> PayrollRun:
    """Post a draft payroll run as one immutable ``LONN`` voucher and archive payslip PDFs."""
    # Serialize posting per company first, then lock the draft payroll run so
    # concurrent posts of two drafts cannot double-post ordinary salary or
    # pay out the same holiday pay balance twice.
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    locked = await db.scalar(
        select(PayrollRun)
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
        .with_for_update()
    )
    if locked is None:
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError("lønnskjøringen er allerede bokført eller reversert")
    if not run.lines:
        raise InvalidPayrollDataError("lønnskjøringen har ingen linjer å bokføre")

    # Guard against accidental duplicate ordinary base salary in the same month
    # (for instance two drafts created before either was posted).
    if not allow_duplicate:
        base_emp_ids = [ln.employee_id for ln in run.lines if ln.base_salary > ZERO]
        if base_emp_ids:
            already_paid_base_ids = set(
                await db.scalars(
                    select(PayrollRunLine.employee_id)
                    .join(PayrollRun, PayrollRun.id == PayrollRunLine.payroll_run_id)
                    .where(
                        PayrollRun.company_id == company.id,
                        PayrollRun.year == run.year,
                        PayrollRun.month == run.month,
                        PayrollRun.status == PayrollRunStatus.BOKFORT.value,
                        PayrollRun.id != run.id,
                        PayrollRunLine.employee_id.in_(base_emp_ids),
                        PayrollRunLine.base_salary > ZERO,
                    )
                )
            )
            if already_paid_base_ids:
                dup_names = [
                    ln.employee_name for ln in run.lines if ln.employee_id in already_paid_base_ids
                ]
                raise PayrollRunConflictError(
                    f"det finnes allerede en bokført ordinær lønnskjøring for {run.period} for "
                    f"{', '.join(dup_names)}. Bekreft at du vil bokføre fastlønn på nytt i "
                    "samme måned."
                )

    # Resolve and persist explicit prior-year vs. same-year holiday pay splits,
    # refusing ambiguous payouts where Myntos has no prior-year accrual record
    # (#1 / #26), and guard against double-paying holiday pay across drafts or
    # after an earlier final settlement. Never bypassed by allow_duplicate.
    holiday_lines = [ln for ln in run.lines if ln.holiday_pay_payout > ZERO]
    holiday_state = (
        await compute_holiday_pay_state(db, company, up_to_year=run.year, exclude_run_id=run.id)
        if (run.is_june_settlement or holiday_lines)
        else None
    )
    prior_fp_map = (
        holiday_state.remaining_map_for_year(run.year - 1) if holiday_state is not None else {}
    )
    resolved_hp_splits: dict[int, tuple[Decimal, Decimal]] = {}
    if holiday_lines and holiday_state is not None:
        already_paid_hp = await holiday_pay_paid_in_year(
            db, company, year=run.year, exclude_run_id=run.id
        )
        paid_for_prior_year = holiday_state.paid_for_earning_year_map(run.year - 1)
        for ln in holiday_lines:
            if (
                ln.holiday_pay_prior_year_part is not None
                or ln.holiday_pay_same_year_part is not None
            ):
                prior_part = max(ZERO, quantize_money(ln.holiday_pay_prior_year_part or ZERO))
                same_year_part = max(ZERO, quantize_money(ln.holiday_pay_same_year_part or ZERO))
                ln.holiday_pay_prior_year_part = prior_part
                ln.holiday_pay_same_year_part = same_year_part
            else:
                split_res = resolve_holiday_pay_split(
                    holiday_state,
                    employee=ln.employee,
                    year=run.year,
                    is_june_settlement=run.is_june_settlement,
                    payout=ln.holiday_pay_payout,
                    current_run_fp_accrued=ln.feriepenger_accrued,
                )
                if split_res.requires_year_choice:
                    raise InvalidPayrollDataError(
                        f"kan ikke bokføre feriepengeutbetaling ({ln.holiday_pay_payout:.2f} kr) "
                        f"for {ln.employee_name} uten å vite hvilket år feriepengene ble opptjent. "
                        f"Oppdater utkastet og oppgi om feriepengene er opptjent i {run.year - 1} "
                        f"(trekkfritt) eller i {run.year} (skattepliktig), eller fordel beløpet "
                        "mellom årene."
                    )
                prior_part = split_res.prior_year_part
                same_year_part = split_res.same_year_part
                ln.holiday_pay_prior_year_part = prior_part
                ln.holiday_pay_same_year_part = same_year_part
            resolved_hp_splits[ln.employee_id] = (prior_part, same_year_part)

            already_paid_in_year = already_paid_hp.get(ln.employee_id, ZERO)
            already_paid_for_prior = paid_for_prior_year.get(ln.employee_id, ZERO)
            already_paid_for_curr = holiday_state.paid_for_year.get(
                (ln.employee_id, run.year), ZERO
            )
            if already_paid_in_year <= ZERO and already_paid_for_prior <= ZERO:
                continue
            rem_prior_fp = prior_fp_map.get(ln.employee_id, (ZERO, ZERO))[0]
            curr_accrued = holiday_state.accrued_fp.get((ln.employee_id, run.year), ZERO)
            rem_curr_fp = max(
                ZERO,
                quantize_money(curr_accrued + ln.feriepenger_accrued - already_paid_for_curr),
            )
            prior_exceeds = (
                prior_part > ZERO and already_paid_for_prior > ZERO and prior_part > rem_prior_fp
            )
            curr_exceeds = (
                same_year_part > ZERO
                and (already_paid_for_curr > ZERO or already_paid_in_year > ZERO)
                and same_year_part > rem_curr_fp
            )
            if prior_exceeds or curr_exceeds:
                available_fp = (
                    rem_prior_fp
                    if prior_exceeds and not curr_exceeds
                    else (
                        rem_curr_fp
                        if curr_exceeds and not prior_exceeds
                        else quantize_money(rem_prior_fp + rem_curr_fp)
                    )
                )
                paid_display = (
                    already_paid_in_year if already_paid_in_year > ZERO else already_paid_for_prior
                )
                if available_fp <= ZERO:
                    if already_paid_in_year > ZERO:
                        raise PayrollRunConflictError(
                            f"feriepenger for {ln.employee_name} er allerede utbetalt i "
                            f"{run.year} ({already_paid_in_year:.2f} kr) og kan ikke utbetales "
                            "på nytt."
                        )
                    raise PayrollRunConflictError(
                        f"feriepenger for {ln.employee_name} for {run.year - 1} er allerede "
                        f"utbetalt ved sluttoppgjør ({already_paid_for_prior:.2f} kr) og kan "
                        "ikke utbetales på nytt."
                    )
                raise PayrollRunConflictError(
                    f"feriepenger for {ln.employee_name} overstiger gjenstående utestående "
                    f"feriepenger ({available_fp:.2f} kr etter {paid_display:.2f} kr allerede "
                    f"utbetalt i {run.year}). Oppdater utkastet før bokføring."
                )

    # Enforce open financial year AND monthly period locks on payday!
    financial_year = await ledger_service.ensure_financial_year(
        db, company, run.payday.year, on=run.payday
    )
    journal = await _ensure_payroll_journal(db, company)

    linked_claims = list(
        await db.scalars(
            select(TravelClaim)
            .options(selectinload(TravelClaim.items))
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
            .order_by(TravelClaim.claim_number.asc(), TravelClaim.id.asc())
        )
    )
    for claim in linked_claims:
        if claim.payout_transaction_pk is not None or claim.status in (
            ClaimStatus.UTBETALT.value,
            ClaimStatus.REVERSERT.value,
        ):
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} er allerede utbetalt eller reversert og "
                "kan ikke bokføres i lønn"
            )

    # Reconstruct voucher lines directly from the persisted run lines so what was
    # reviewed in the draft is byte-for-byte what hits the general ledger.
    computed_for_voucher: list[ComputedRunLine] = []
    for ln in run.lines:
        if ln.holiday_pay_payout > ZERO and holiday_state is not None:
            prior_part, same_year_part = resolved_hp_splits.get(
                ln.employee_id,
                (
                    quantize_money(ln.holiday_pay_prior_year_part or ZERO),
                    quantize_money(ln.holiday_pay_same_year_part or ZERO),
                ),
            )
            prior_aga_rel = compute_accrued_aga_released(
                holiday_state,
                employee_id=ln.employee_id,
                year=run.year,
                holiday_pay_payout=ln.holiday_pay_payout,
                prior_year_part=prior_part,
                same_year_part=same_year_part,
                line_feriepenger_accrued=ln.feriepenger_accrued,
                line_aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
                nominal_aga_rate=run.aga_rate,
            )
        else:
            prior_aga_rel = ZERO
        computed_for_voucher.append(
            ComputedRunLine(
                employee_id=ln.employee_id,
                employment_id=ln.employment_id,
                employee_name=ln.employee_name,
                fnr_masked=ln.employee.fnr_masked if ln.employee else "****** *****",
                skattekort_type=ln.skattekort_type,
                skattekort_tabell=ln.skattekort_tabell,
                skattekort_prosent=ln.skattekort_prosent,
                base_salary=ln.base_salary,
                bonus=ln.bonus,
                other_taxable=ln.other_taxable,
                vacation_deduction=ln.vacation_deduction,
                holiday_pay_payout=ln.holiday_pay_payout,
                gross_salary=ln.gross_salary,
                forskuddstrekk=ln.forskuddstrekk,
                extra_forskuddstrekk=ln.extra_forskuddstrekk,
                extra_tax_override_amount=ln.extra_tax_override_amount,
                extra_tax_override_min_percent=ln.extra_tax_override_min_percent,
                net_pay=ln.net_pay,
                feriepenger_basis=ln.feriepenger_basis,
                feriepenger_rate=ln.feriepenger_rate,
                feriepenger_accrued=ln.feriepenger_accrued,
                aga_basis=ln.aga_basis,
                aga_amount=ln.aga_amount,
                aga_feriepenger_accrued=ln.aga_feriepenger_accrued,
                otp_basis=ln.otp_basis,
                otp_amount=ln.otp_amount,
                prior_year_accrued_aga_released=prior_aga_rel,
                travel_tax_free=ln.travel_tax_free,
                travel_taxable=ln.travel_taxable,
                net_deduction=ln.net_deduction,
                taxable_benefits=ln.taxable_benefits,
                garnishment_deduction=ln.garnishment_deduction,
                variable_lines=tuple(
                    ComputedVariableLine(
                        employee_id=vl.employee_id,
                        kind=vl.kind,
                        description=vl.description,
                        hours=vl.hours,
                        rate=vl.rate,
                        amount=vl.amount,
                        feriepenger_eligible=vl.feriepenger_eligible,
                        is_net_deduction=vl.is_net_deduction,
                        pay_code_id=vl.pay_code_id,
                        gl_account=vl.gl_account,
                        aga_liable=vl.aga_liable,
                        taxable=vl.taxable,
                        amelding_beskrivelse=vl.amelding_beskrivelse,
                    )
                    for vl in ln.variable_lines
                ),
                benefit_lines=tuple(
                    ComputedBenefitLine(
                        benefit_id=bl.benefit_id,
                        employee_id=bl.employee_id,
                        benefit_kind=bl.benefit_kind,
                        description=bl.description,
                        gl_account=bl.gl_account,
                        taxable_value=bl.taxable_value,
                    )
                    for bl in ln.benefit_lines
                ),
                deduction_lines=tuple(
                    ComputedDeductionLine(
                        deduction_id=dl.deduction_id,
                        employee_id=dl.employee_id,
                        deduction_kind=dl.deduction_kind,
                        creditor_name=dl.creditor_name,
                        gl_account=dl.gl_account,
                        amount=dl.amount,
                    )
                    for dl in ln.deduction_lines
                ),
            )
        )

    travel_voucher_lines = await _build_travel_voucher_lines(
        db, company=company, claims=linked_claims, payday=run.payday
    )
    snapshotted_travel_total = sum(
        (ln.travel_tax_free + ln.travel_taxable for ln in run.lines), ZERO
    )
    live_travel_total = sum((vl.debit - vl.credit for vl in travel_voucher_lines), ZERO)
    if quantize_money(live_travel_total) != quantize_money(snapshotted_travel_total):
        raise PayrollRunConflictError(
            "en tilknyttet reiseregning har blitt endret etter at lønnsutkastet ble opprettet. "
            "Oppdater utkastet før bokføring."
        )

    # Recalculate withholding, frikort usage, cumulative monthly tabelltrekk,
    # zone 1a AGA allowance, 12G OTP cap, and 6G senior feriepenger cap against
    # current posted state and current tax cards so stale drafts never book old
    # statutory figures into the immutable ledger.
    await assert_payroll_draft_figures_fresh(
        db,
        company=company,
        run=run,
        holiday_state=holiday_state,
        resolved_hp_splits=resolved_hp_splits,
    )

    # Lock linked EmployeeDeduction rows BEFORE posting the voucher and guard against
    # stale drafts over-deducting beyond total_debt_amount or posting inactive deductions.
    ded_ids = sorted(
        {
            dl.deduction_id
            for ln in run.lines
            for dl in ln.deduction_lines
            if dl.deduction_id is not None and dl.amount > ZERO
        }
    )
    ded_by_id: dict[int, EmployeeDeduction] = {}
    if ded_ids:
        ded_rows = list(
            await db.scalars(
                select(EmployeeDeduction)
                .where(
                    EmployeeDeduction.company_id == company.id,
                    EmployeeDeduction.id.in_(ded_ids),
                )
                .order_by(EmployeeDeduction.id.asc())
                .with_for_update()
            )
        )
        ded_by_id = {d.id: d for d in ded_rows}
        planned_by_ded: dict[int, Decimal] = {}
        for ln in run.lines:
            for dl in ln.deduction_lines:
                if dl.deduction_id is None or dl.amount <= ZERO:
                    continue
                planned_by_ded[dl.deduction_id] = (
                    planned_by_ded.get(dl.deduction_id, ZERO) + dl.amount
                )
        for ded_id, planned_amt in planned_by_ded.items():
            ded_obj = ded_by_id.get(ded_id)
            if ded_obj is None:
                continue
            if not ded_obj.active or (
                ded_obj.total_debt_amount is not None
                and quantize_money(ded_obj.deducted_so_far + planned_amt)
                > ded_obj.total_debt_amount
            ):
                raise PayrollRunConflictError(
                    "utleggstrekk eller fast trekk for en ansatt har endret seg siden utkastet "
                    "ble opprettet. Oppdater utkastet før bokføring."
                )

    plan = _build_voucher_plan(
        period=run.period,
        lines=computed_for_voucher,
        is_june_settlement=run.is_june_settlement,
        travel_voucher_lines=travel_voucher_lines,
    )
    accounts = await _ensure_payroll_accounts(db, company, {item.account_number for item in plan})

    tax_code_map: dict[str, TaxCode] = {}
    needed_tax_codes = sorted({item.tax_code for item in plan if item.tax_code is not None})
    if needed_tax_codes:
        tax_rows = list(
            await db.scalars(
                select(TaxCode)
                .options(selectinload(TaxCode.rates))
                .where(TaxCode.company_id == company.id, TaxCode.code.in_(needed_tax_codes))
            )
        )
        tax_code_map = {t.code: t for t in tax_rows}

    tx_number = await ledger_service._next_voucher_number(db, journal.id, financial_year.year)
    now = utc_now()
    voucher = Transaction(
        journal_id=journal.id,
        transaction_id=tx_number,
        financial_year=financial_year.year,
        period=run.payday.month,
        transaction_date=run.payday,
        gl_posting_date=run.payday,
        description=f"Lønnskjøring {run.period}",
        voucher_type=PAYROLL_VOUCHER_TYPE,
        source_document_id=f"LONN-{run.period}-{run.id}",
        created_by_user_id=user_id,
    )
    tx_lines: list[TransactionLine] = []
    for idx, item in enumerate(plan, start=1):
        tx_line = TransactionLine(
            record_id=str(idx),
            account=accounts[item.account_number],
            description=item.description,
            debit=item.debit,
            credit=item.credit,
        )
        if (
            item.tax_code is not None
            and item.tax_rate is not None
            and item.tax_basis is not None
            and item.tax_amount is not None
        ):
            tax_obj = tax_code_map.get(item.tax_code)
            if tax_obj is None:
                raise InvalidPayrollDataError(f"selskapet har ingen mva-kode {item.tax_code}")
            posting.set_tax_information(
                tx_line,
                tax_code=tax_obj,
                rate=item.tax_rate,
                basis=item.tax_basis,
                amount=item.tax_amount,
            )
        tx_lines.append(tx_line)
    voucher.lines = tx_lines
    posting.post(voucher, now=now)
    db.add(voucher)
    await db.flush()

    run.status = PayrollRunStatus.BOKFORT.value
    run.transaction_pk = voucher.id
    run.posted_at = now
    run.posted_by_user_id = user_id
    for claim in linked_claims:
        claim.status = ClaimStatus.UTBETALT.value

    # Track cumulative deducted amount on locked EmployeeDeduction rows (and auto-close paid debts).
    if ded_by_id:
        for ln in run.lines:
            for dl in ln.deduction_lines:
                if dl.deduction_id is None or dl.amount <= ZERO:
                    continue
                ded_obj = ded_by_id.get(dl.deduction_id)
                if ded_obj is None:
                    continue
                ded_obj.deducted_so_far = quantize_money(ded_obj.deducted_so_far + dl.amount)
                if (
                    ded_obj.total_debt_amount is not None
                    and ded_obj.deducted_so_far >= ded_obj.total_debt_amount
                ):
                    ded_obj.active = False
                ded_obj.updated_at = now

    await db.flush()

    neg_net_count = sum(1 for ln in run.lines if ln.net_pay < ZERO)
    if neg_net_count > 0:
        logger.warning(
            "Posted payroll run %s for company %s with %d negative net-pay line(s)",
            run.id,
            company.id,
            neg_net_count,
        )

    # Generate and archive payslip PDFs per employee (YTD through this run's month).
    ytd_after, _ = await _ytd_totals_for_year(db, company, run.year, max_month=run.month)
    hp_state_after = (
        await compute_holiday_pay_state(db, company, up_to_year=run.year) if holiday_lines else None
    )
    address = _company_address(company)
    for ln in run.lines:
        emp_ytd = ytd_after.get(ln.employee_id, {})
        ln_taxable_hp = (
            hp_state_after.per_run_line_split.get((run.id, ln.employee_id), (ZERO, ZERO))[1]
            if hp_state_after is not None
            else ZERO
        )
        pdf_bytes = payslip_pdf.render_payslip_pdf(
            payslip_pdf.PayslipData(
                company_name=company.name,
                company_orgnr=company.orgnr,
                company_address=address,
                employee_name=ln.employee_name,
                employee_number=ln.employee.employee_number if ln.employee else None,
                employee_bank_account=ln.employee.bank_account if ln.employee else None,
                fte_percent=ln.employment.fte_percent if ln.employment else None,
                period=run.period,
                payday=run.payday,
                voucher_number=voucher.transaction_id,
                is_june_settlement=run.is_june_settlement,
                halv_skatt=run.halv_skatt,
                skattekort_type=ln.skattekort_type,
                skattekort_tabell=ln.skattekort_tabell,
                skattekort_prosent=ln.skattekort_prosent,
                base_salary=ln.base_salary,
                bonus=ln.bonus,
                other_taxable=ln.other_taxable,
                vacation_deduction=ln.vacation_deduction,
                holiday_pay_payout=ln.holiday_pay_payout,
                taxable_holiday_pay=ln_taxable_hp,
                gross_salary=ln.gross_salary,
                forskuddstrekk=ln.forskuddstrekk,
                extra_forskuddstrekk=ln.extra_forskuddstrekk,
                net_pay=ln.net_pay,
                feriepenger_basis=ln.feriepenger_basis,
                feriepenger_rate=ln.feriepenger_rate,
                feriepenger_accrued=ln.feriepenger_accrued,
                otp_amount=ln.otp_amount,
                ytd_gross=emp_ytd.get("gross", ln.gross_salary),
                ytd_forskuddstrekk=emp_ytd.get("forskuddstrekk", ln.forskuddstrekk),
                ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", ln.feriepenger_basis),
                ytd_feriepenger_accrued=emp_ytd.get("feriepenger_accrued", ln.feriepenger_accrued),
                variable_lines=_to_payslip_variable_lines(ln),
                travel_tax_free=ln.travel_tax_free,
                travel_taxable=ln.travel_taxable,
                net_deduction=ln.net_deduction,
                taxable_benefits=ln.taxable_benefits,
                garnishment_deduction=ln.garnishment_deduction,
                benefit_lines=_to_payslip_benefit_lines(ln),
                deduction_lines=_to_payslip_deduction_lines(ln),
            )
        )
        key = await storage.save(
            content=pdf_bytes,
            filename=f"lonnsslipp-{run.period}-{ln.employee_id}.pdf",
            content_type=PDF_CONTENT_TYPE,
        )
        ln.payslip_storage_key = key
        ln.payslip_sha256 = hashlib.sha256(pdf_bytes).hexdigest()

    await db.flush()
    return await get_payroll_run(db, company, run.id)


async def reverse_payroll_run(
    db: AsyncSession,
    *,
    company: Company,
    payroll_run_id: int,
    reason: str,
    user_id: int | None,
) -> PayrollRun:
    """Reverse a posted payroll run via ``posting.build_reversal`` with a written reason."""
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 5:
        raise InvalidPayrollDataError(
            "reversering av en bokført lønnskjøring krever en skriftlig begrunnelse (minst 5 tegn)"
        )
    # Match post_payroll_run lock order:
    # Company -> PayrollRun -> TravelClaim (ASC) -> EmployeeDeduction (ASC) -> Journal(LONN).
    await db.execute(select(Company.id).where(Company.id == company.id).with_for_update())
    await db.execute(
        select(PayrollRun.id)
        .where(PayrollRun.id == payroll_run_id, PayrollRun.company_id == company.id)
        .with_for_update()
    )
    run = await get_payroll_run(db, company, payroll_run_id)
    if run.status != PayrollRunStatus.BOKFORT.value or run.transaction_pk is None:
        raise PayrollRunStateError(
            "bare en bokført lønnskjøring som ikke er reversert kan reverseres"
        )

    original = await ledger_service.get_voucher(db, company=company, voucher_pk=run.transaction_pk)
    financial_year = await ledger_service.ensure_financial_year(
        db, company, original.financial_year, on=original.gl_posting_date
    )

    # Lock linked TravelClaim and EmployeeDeduction rows in ascending ID order
    # BEFORE acquiring Journal(LONN) via _next_voucher_number.
    linked_claims = list(
        await db.scalars(
            select(TravelClaim)
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
            .order_by(TravelClaim.id.asc())
            .with_for_update()
        )
    )
    rev_ded_ids = sorted(
        {
            dl.deduction_id
            for ln in run.lines
            for dl in ln.deduction_lines
            if dl.deduction_id is not None and dl.amount > ZERO
        }
    )
    rev_ded_by_id: dict[int, EmployeeDeduction] = {}
    if rev_ded_ids:
        rev_ded_rows = list(
            await db.scalars(
                select(EmployeeDeduction)
                .where(
                    EmployeeDeduction.company_id == company.id,
                    EmployeeDeduction.id.in_(rev_ded_ids),
                )
                .order_by(EmployeeDeduction.id.asc())
                .with_for_update()
            )
        )
        rev_ded_by_id = {d.id: d for d in rev_ded_rows}

    now = utc_now()
    tx_number = await ledger_service._next_voucher_number(
        db, original.journal_id, financial_year.year
    )
    reversal = posting.build_reversal(
        original,
        transaction_id=tx_number,
        gl_posting_date=original.gl_posting_date,
        period=original.period,
        financial_year=financial_year.year,
        description=f"Reversering av lønnskjøring {run.period} ({original.transaction_id})",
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
    run.status = PayrollRunStatus.REVERSERT.value
    run.reversal_transaction_pk = reversal.id
    run.reversal_reason = cleaned_reason[:1000]
    run.reversed_at = now
    run.reversed_by_user_id = user_id

    # Unlink any travel claims so they can be re-included in a corrected payroll run.
    for claim in linked_claims:
        claim.payroll_run_id = None
        claim.status = (
            ClaimStatus.BOKFORT.value
            if claim.transaction_pk is not None
            else ClaimStatus.GODKJENT.value
        )

    # Release transferred timesheet periods and entries so approved hours can be
    # transferred into a corrected payroll run (or rejected for edits).
    await db.execute(
        update(TimeEntry)
        .where(TimeEntry.company_id == company.id, TimeEntry.payroll_run_id == run.id)
        .values(payroll_run_id=None)
        .execution_options(synchronize_session="fetch")
    )
    await db.execute(
        update(TimesheetPeriod)
        .where(
            TimesheetPeriod.company_id == company.id,
            TimesheetPeriod.payroll_run_id == run.id,
        )
        .values(payroll_run_id=None, status=TimesheetStatus.GODKJENT.value)
        .execution_options(synchronize_session="fetch")
    )

    # Restore deducted_so_far on any EmployeeDeduction rows touched by this run.
    if rev_ded_by_id:
        for ln in run.lines:
            for dl in ln.deduction_lines:
                if dl.deduction_id is None or dl.amount <= ZERO:
                    continue
                ded_obj = rev_ded_by_id.get(dl.deduction_id)
                if ded_obj is None:
                    continue
                ded_obj.deducted_so_far = max(
                    ZERO, quantize_money(ded_obj.deducted_so_far - dl.amount)
                )
                if (
                    ded_obj.total_debt_amount is not None
                    and ded_obj.deducted_so_far < ded_obj.total_debt_amount
                ):
                    ded_obj.active = True
                ded_obj.updated_at = now

    await db.flush()
    return await get_payroll_run(db, company, run.id)


async def get_payslip_pdf(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    payroll_run_id: int,
    payroll_line_id: int,
    language: str | None = None,
) -> tuple[bytes, str]:
    """Return ``(pdf_bytes, filename)`` for one employee's payslip in a posted run."""
    from myntos.core.i18n import pick_language

    lang = pick_language(language)
    run = await get_payroll_run(db, company, payroll_run_id)
    line = next((ln for ln in run.lines if ln.id == payroll_line_id), None)
    if line is None:
        raise PayslipNotFoundError("finner ikke lønnsslippen")
    if run.status == PayrollRunStatus.UTKAST.value:
        raise PayrollRunStateError("lønnsslippen genereres når lønnskjøringen er bokført")

    prefix = "payslip" if lang == "en" else "lonnsslipp"
    filename = f"{prefix}-{run.period}-{line.employee_id}.pdf"
    if lang != "en" and line.payslip_storage_key:
        try:
            return await storage.load(line.payslip_storage_key), filename
        except ObjectNotFoundError:
            logger.exception(
                "Missing archived payslip PDF for company %s line %s; regenerating",
                company.id,
                line.id,
            )

    # Fallback: regenerate deterministically with YTD through run.month (never prints fnr).
    ytd_map, _ = await _ytd_totals_for_year(db, company, run.year, max_month=run.month)
    emp_ytd = ytd_map.get(line.employee_id, {})
    line_taxable_hp = ZERO
    if line.holiday_pay_payout > ZERO:
        if (
            line.holiday_pay_prior_year_part is not None
            or line.holiday_pay_same_year_part is not None
        ):
            line_taxable_hp = quantize_money(line.holiday_pay_same_year_part or ZERO)
        else:
            hp_state = await compute_holiday_pay_state(db, company, up_to_year=run.year)
            line_taxable_hp = hp_state.per_run_line_split.get(
                (run.id, line.employee_id), (ZERO, ZERO)
            )[1]
    voucher_no: str | None = None
    if run.transaction_pk is not None:
        voucher_no = await db.scalar(
            select(Transaction.transaction_id).where(Transaction.id == run.transaction_pk)
        )
    pdf_bytes = payslip_pdf.render_payslip_pdf(
        payslip_pdf.PayslipData(
            company_name=company.name,
            company_orgnr=company.orgnr,
            company_address=_company_address(company),
            employee_name=line.employee_name,
            employee_number=line.employee.employee_number if line.employee else None,
            employee_bank_account=line.employee.bank_account if line.employee else None,
            fte_percent=line.employment.fte_percent if line.employment else None,
            period=run.period,
            payday=run.payday,
            voucher_number=voucher_no,
            is_june_settlement=run.is_june_settlement,
            halv_skatt=run.halv_skatt,
            skattekort_type=line.skattekort_type,
            skattekort_tabell=line.skattekort_tabell,
            skattekort_prosent=line.skattekort_prosent,
            base_salary=line.base_salary,
            bonus=line.bonus,
            other_taxable=line.other_taxable,
            vacation_deduction=line.vacation_deduction,
            holiday_pay_payout=line.holiday_pay_payout,
            taxable_holiday_pay=line_taxable_hp,
            gross_salary=line.gross_salary,
            forskuddstrekk=line.forskuddstrekk,
            extra_forskuddstrekk=line.extra_forskuddstrekk,
            net_pay=line.net_pay,
            feriepenger_basis=line.feriepenger_basis,
            feriepenger_rate=line.feriepenger_rate,
            feriepenger_accrued=line.feriepenger_accrued,
            otp_amount=line.otp_amount,
            ytd_gross=emp_ytd.get("gross", line.gross_salary),
            ytd_forskuddstrekk=emp_ytd.get("forskuddstrekk", line.forskuddstrekk),
            ytd_feriepenger_basis=emp_ytd.get("feriepenger_basis", line.feriepenger_basis),
            ytd_feriepenger_accrued=emp_ytd.get("feriepenger_accrued", line.feriepenger_accrued),
            variable_lines=_to_payslip_variable_lines(line),
            travel_tax_free=line.travel_tax_free,
            travel_taxable=line.travel_taxable,
            net_deduction=line.net_deduction,
            taxable_benefits=line.taxable_benefits,
            garnishment_deduction=line.garnishment_deduction,
            benefit_lines=_to_payslip_benefit_lines(line),
            deduction_lines=_to_payslip_deduction_lines(line),
        ),
        language=lang,
    )
    return pdf_bytes, filename
