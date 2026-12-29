"""Payroll run posting, audit-trail reversal, and payslip PDF retrieval."""

from __future__ import annotations

import hashlib
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.db.session import run_uninterruptible
from myntos.domain.bilag import service as bilag_service
from myntos.domain.bilag.models import PDF_CONTENT_TYPE, VoucherExplanation
from myntos.domain.ledger import posting
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.chart import PAYROLL_VOUCHER_TYPE
from myntos.domain.ledger.models import Company, TaxCode, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._guards import is_valid_pg_int32, reject_nul_required
from myntos.domain.lonn.errors import (
    InvalidPayrollDataError,
    PayrollRunConflictError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
)
from myntos.domain.lonn.models import (
    EmployeeDeduction,
    PayrollRun,
    PayrollRunLine,
    PayrollRunStatus,
)
from myntos.domain.reise.models import ClaimStatus, TravelClaim
from myntos.storage.base import DocumentStorage

from ._common import (
    ComputedBenefitLine,
    ComputedDeductionLine,
    ComputedRunLine,
    ComputedVariableLine,
    _allocate_planned_line_project,
    _ensure_payroll_accounts,
    _ensure_payroll_journal,
    _release_payroll_run_timesheets,
    logger,
)
from ._common import company_address_line as _company_address
from ._holiday_pay import (
    compute_accrued_aga_released,
    compute_holiday_pay_state,
    resolve_holiday_pay_split,
)
from ._posting_freshness import assert_payroll_draft_figures_fresh
from ._preview_rules import holiday_pay_paid_in_year
from .drafts import get_payroll_run
from .payslips import (
    get_payslip_pdf as get_payslip_pdf,
)
from .payslips import (
    render_line_payslip_pdf as _render_line_payslip_pdf,
)
from .preview import _ytd_totals_for_year
from .voucher_plan import (
    _build_travel_voucher_lines,
    _build_voucher_plan,
    _match_claim_to_employee,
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
    if not is_valid_pg_int32(payroll_run_id):
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
    # Serialize posting per company first, then lock the draft payroll run so
    # concurrent posts of two drafts cannot double-post ordinary salary or
    # pay out the same holiday pay balance twice.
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

    # Lock linked TravelClaim rows in ascending id order (matching update/delete/reverse)
    # so concurrent claim edits or direct payouts cannot race with payroll posting.
    linked_claims = list(
        await db.scalars(
            select(TravelClaim)
            .options(selectinload(TravelClaim.items))
            .where(
                TravelClaim.company_id == company.id,
                TravelClaim.payroll_run_id == run.id,
            )
            .order_by(TravelClaim.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    from myntos.domain.attestering import service as attestering_service

    linked_claims.sort(key=lambda c: (c.claim_number, c.id))
    for claim in linked_claims:
        if claim.payout_transaction_pk is not None or claim.status in (
            ClaimStatus.UTBETALT.value,
            ClaimStatus.REVERSERT.value,
        ):
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} er allerede utbetalt eller reversert og "
                "kan ikke bokføres i lønn"
            )
        if claim.status not in (ClaimStatus.GODKJENT.value, ClaimStatus.BOKFORT.value):
            raise PayrollRunConflictError(
                f"reiseregning nr. {claim.claim_number} må godkjennes før den kan tas med i lønn"
            )
        await attestering_service.assert_travel_claim_approved_for_booking_or_payout(
            db, company, claim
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
    run_employees = [ln.employee for ln in run.lines if ln.employee is not None]
    live_travel_by_emp: dict[int, tuple[Decimal, Decimal]] = {}
    travel_drifted = quantize_money(live_travel_total) != quantize_money(snapshotted_travel_total)
    if not travel_drifted:
        for claim in linked_claims:
            matched_emp = _match_claim_to_employee(claim, run_employees)
            if matched_emp is None:
                travel_drifted = True
                break
            prev_tf, prev_tx = live_travel_by_emp.get(matched_emp.id, (ZERO, ZERO))
            live_travel_by_emp[matched_emp.id] = (
                quantize_money(prev_tf + claim.tax_free_amount),
                quantize_money(prev_tx + claim.taxable_amount),
            )
    if not travel_drifted:
        for ln in run.lines:
            live_tf, live_tx = live_travel_by_emp.get(ln.employee_id, (ZERO, ZERO))
            if live_tf != quantize_money(ln.travel_tax_free) or live_tx != quantize_money(
                ln.travel_taxable
            ):
                travel_drifted = True
                break
    if travel_drifted:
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
                .execution_options(populate_existing=True)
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
            if ded_obj is None or (
                not ded_obj.active
                or (
                    ded_obj.total_debt_amount is not None
                    and quantize_money(ded_obj.deducted_so_far + planned_amt)
                    > ded_obj.total_debt_amount
                )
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
    project_dim_cache: dict[int, list[int]] = {}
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
        await _allocate_planned_line_project(
            db,
            company=company,
            tx_line=tx_line,
            project_id=item.project_id,
            project_dim_cache=project_dim_cache,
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

    # Render payslip PDFs in memory while all YTD/holiday-pay figures are ready,
    # then commit the immutable LONN voucher (when outside an outer savepoint)
    # BEFORE uploading PDFs to R2 so Company/PayrollRun/Journal locks never span
    # storage I/O. Missing payslip blobs regenerate deterministically on demand.
    ytd_after, _ = await _ytd_totals_for_year(db, company, run.year, max_month=run.month)
    hp_state_after = (
        await compute_holiday_pay_state(db, company, up_to_year=run.year) if holiday_lines else None
    )
    address = _company_address(company)
    payslip_payloads: list[tuple[int, str, bytes, str]] = []
    for ln in run.lines:
        emp_ytd = ytd_after.get(ln.employee_id, {})
        ln_taxable_hp = (
            hp_state_after.per_run_line_split.get((run.id, ln.employee_id), (ZERO, ZERO))[1]
            if hp_state_after is not None
            else ZERO
        )
        pdf_bytes = _render_line_payslip_pdf(
            company=company,
            company_address=address,
            run=run,
            line=ln,
            voucher_number=voucher.transaction_id,
            emp_ytd=emp_ytd,
            taxable_holiday_pay=ln_taxable_hp,
        )
        payslip_payloads.append(
            (
                ln.id,
                f"lonnsslipp-{run.period}-{ln.employee_id}.pdf",
                pdf_bytes,
                hashlib.sha256(pdf_bytes).hexdigest(),
            )
        )

    run_id = run.id
    company_id = company.id
    committed_voucher = False
    if not db.in_nested_transaction():

        async def _commit_voucher() -> None:
            nonlocal committed_voucher
            await db.commit()
            committed_voucher = True

        await run_uninterruptible(_commit_voucher())

    saved_keys: list[str] = []
    uploaded_by_line_id: dict[int, tuple[str, str]] = {}
    payslips_committed = False
    try:
        for line_id, filename, pdf_bytes, sha256 in payslip_payloads:
            key = await storage.save(
                content=pdf_bytes,
                filename=filename,
                content_type=PDF_CONTENT_TYPE,
            )
            saved_keys.append(key)
            uploaded_by_line_id[line_id] = (key, sha256)

        if committed_voucher:
            line_rows = list(
                await db.scalars(
                    select(PayrollRunLine).where(
                        PayrollRunLine.company_id == company_id,
                        PayrollRunLine.payroll_run_id == run_id,
                    )
                )
            )
            for row in line_rows:
                pair = uploaded_by_line_id.get(row.id)
                if pair is not None:
                    row.payslip_storage_key, row.payslip_sha256 = pair

            async def _commit_payslips() -> None:
                nonlocal payslips_committed
                await db.commit()
                payslips_committed = True
                saved_keys.clear()

            await run_uninterruptible(_commit_payslips())
        else:
            for ln in run.lines:
                pair = uploaded_by_line_id.get(ln.id)
                if pair is not None:
                    ln.payslip_storage_key, ln.payslip_sha256 = pair
            await db.flush()
    except BaseException as exc:
        if not payslips_committed:
            await bilag_service.cleanup_orphan_blobs(db, storage, saved_keys)
        if committed_voucher and isinstance(exc, Exception):
            logger.exception(
                "Could not archive payslip PDFs after committing payroll run %s; "
                "payslips will regenerate deterministically on download",
                run_id,
            )
            if db.in_transaction() and not db.in_nested_transaction():
                await db.rollback()
            await db.refresh(company)
            return await get_payroll_run(db, company, run_id)
        raise

    return await get_payroll_run(db, company, run_id)


async def reverse_payroll_run(
    db: AsyncSession,
    *,
    company: Company,
    payroll_run_id: int,
    reason: str,
    user_id: int | None,
) -> PayrollRun:
    """Reverse a posted payroll run via ``posting.build_reversal`` with a written reason."""
    reject_nul_required(reason)
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 5:
        raise InvalidPayrollDataError(
            "reversering av en bokført lønnskjøring krever en skriftlig begrunnelse (minst 5 tegn)"
        )
    if not is_valid_pg_int32(payroll_run_id):
        raise PayrollRunNotFoundError("finner ikke lønnskjøringen")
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
            .execution_options(populate_existing=True)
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
                .execution_options(populate_existing=True)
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

    # Release transferred timesheet periods and entries in canonical
    # TimesheetPeriod (id ASC) -> TimeEntry (id ASC) lock order so approved
    # hours can be transferred into a corrected payroll run without AB-BA races.
    await _release_payroll_run_timesheets(db, company_id=company.id, payroll_run_id=run.id)

    # Restore deducted_so_far on any EmployeeDeduction rows touched by this run.
    # Only re-activate debt-capped deductions that had reached their debt ceiling
    # (auto-closed by posting) so manually deactivated deductions stay inactive.
    if rev_ded_by_id:
        for ln in run.lines:
            for dl in ln.deduction_lines:
                if dl.deduction_id is None or dl.amount <= ZERO:
                    continue
                ded_obj = rev_ded_by_id.get(dl.deduction_id)
                if ded_obj is None:
                    continue
                prev_deducted = ded_obj.deducted_so_far
                ded_obj.deducted_so_far = max(
                    ZERO, quantize_money(ded_obj.deducted_so_far - dl.amount)
                )
                if (
                    ded_obj.total_debt_amount is not None
                    and prev_deducted >= ded_obj.total_debt_amount
                    and ded_obj.deducted_so_far < ded_obj.total_debt_amount
                ):
                    ded_obj.active = True
                ded_obj.updated_at = now

    await db.flush()
    return await get_payroll_run(db, company, run.id)
