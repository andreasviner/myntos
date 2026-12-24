"""Payroll runs, ready travel claims, posting/reversal, and payslip PDF routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.files import file_response
from myntos.core.error_messages_en import localize_list
from myntos.domain.bilag.models import PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lonn import aga, service

from .lonn_helpers import (
    _MONTH_ERROR,
    _PAYDAY_DATE_ERROR,
    _YEAR_ERROR,
    _linked_claim_response,
    _parse_int_in_range,
    _parse_optional_date,
    _run_response,
    _to_draft_override_patches,
    _to_overrides,
    _to_variable_lines,
)
from .lonn_schemas import (
    PayrollPreviewLineResponse,
    PayrollPreviewResponse,
    PayrollRunBenefitLineResponse,
    PayrollRunDeductionLineResponse,
    PayrollRunInputRequest,
    PayrollRunResponse,
    PayrollVariableLineResponse,
    PlannedVoucherLineResponse,
    PostPayrollRunRequest,
    ReadyTravelClaimResponse,
    ReversePayrollRunRequest,
    UpdatePayrollRunDraftRequest,
)

router = APIRouter()


@router.get("/companies/{company_id}/lonn/reiseregninger-klare", openapi_extra=KEY_READ)
async def list_ready_travel_claims(
    context: CurrentCompany,
    db: DbSession,
) -> list[ReadyTravelClaimResponse]:
    """List approved or booked unpaid AS travel claims ready to include in a payroll run.

    Excludes drafts, ENK kjørebok entries, claims already paid out directly via
    ``/reise/{id}/utbetal``, and claims already linked to a non-reversed payroll
    run. Includes ``matched_employee_id`` (from explicit ``employee_id`` or unique
    full-name match), total km, and taxable km/diett excess. Needs
    ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    items = await service.list_ready_travel_claims(db, context.company)
    return [
        ReadyTravelClaimResponse(
            id=it.id,
            claim_number=it.claim_number,
            claim_type=it.claim_type,
            status=it.status,
            employee_id=it.employee_id,
            matched_employee_id=it.matched_employee_id,
            matched_employee_name=it.matched_employee_name,
            claimant_name=it.claimant_name,
            title=it.title,
            total_amount=it.total_amount,
            tax_free_amount=it.tax_free_amount,
            taxable_amount=it.taxable_amount,
            km_total=it.km_total,
            taxable_km_excess=it.taxable_km_excess,
            taxable_diett_excess=it.taxable_diett_excess,
            is_booked=it.is_booked,
        )
        for it in items
    ]


@router.get("/companies/{company_id}/lonn/kjoringer", openapi_extra=KEY_READ)
async def list_payroll_runs(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
) -> list[PayrollRunResponse]:
    """List the company's payroll runs (draft, posted, and reversed), newest first.

    Optionally filter by ``year``. Each run includes per-employee line totals,
    hourly/variable wage lines, linked travel claims, statutory forskuddstrekk
    next-business-day due date, bimonthly AGA due date, and Skatteetaten's
    payment account (``76940524802``). Needs ``ledger:read``; keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    rows = await service.list_payroll_runs(db, context.company, year=year)
    run_ids = [r.id for r in rows]
    claims_map = await service.travel_claims_by_run(db, context.company, run_ids)
    payout_map = await service.payment_status_by_run(db, context.company, run_ids)
    return [
        _run_response(
            r,
            travel_claims=claims_map.get(r.id, []),
            payment_status=payout_map.get(r.id),
        )
        for r in rows
    ]


@router.post(
    "/companies/{company_id}/lonn/kjoringer/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_payroll_run(
    payload: PayrollRunInputRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PayrollPreviewResponse:
    """Compute a complete payroll run and balanced NS 4102 voucher without saving.

    Calculates 2026 forskuddstrekk (tabellkort/prosentkort/frikort/kildeskatt/50 %
    fallback, with optional ``halv_skatt`` in November/December and voluntary
    extra withholding per skattebetalingsloven § 5-5 andre ledd via standing
    employee settings or per-run ``overrides.extra_tax_amount`` /
    ``overrides.extra_tax_min_percent`` / ``overrides.target_forskuddstrekk``), 2026 zone-based
    AGA (including zone 1a 850 000 kr fribeløp tracking), feriepenger accrual
    (including 60+ 6G cap), OTP pension, hourly/variable lines (``variable_lines``),
    approved AS travel claims (``travel_claim_ids``), optional June holiday-pay
    settlement (``is_june_settlement=true``), optional ``draft_run_id`` when
    previewing edits to an existing ``utkast`` draft (also allows previewing
    travel claims already linked to an unposted draft in the same period), and
    the exact debit/credit lines that would hit journal ``LONN``. Stores
    nothing. Needs ``ledger:write``; agent keys run this immediately with
    ``write`` scope (preview).
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    year = _parse_int_in_range(
        payload.year, min_value=2020, max_value=2100, error_message=_YEAR_ERROR
    )
    month = _parse_int_in_range(
        payload.month, min_value=1, max_value=12, error_message=_MONTH_ERROR
    )
    payday = _parse_optional_date(payload.payday, error_message=_PAYDAY_DATE_ERROR)
    prev = await service.preview_payroll_run(
        db,
        company=context.company,
        year=year,
        month=month,
        payday=payday,
        is_june_settlement=payload.is_june_settlement,
        halv_skatt=payload.halv_skatt,
        overrides=_to_overrides(payload.overrides),
        variable_lines=_to_variable_lines(payload.variable_lines),
        travel_claim_ids=payload.travel_claim_ids,
        draft_run_id=payload.draft_run_id,
    )
    return PayrollPreviewResponse(
        year=prev.year,
        month=prev.month,
        period=prev.period,
        payday=prev.payday,
        is_june_settlement=prev.is_june_settlement,
        halv_skatt=prev.halv_skatt,
        aga_zone=prev.aga_zone,
        aga_beregningsregel=prev.aga_beregningsregel,
        aga_rate=prev.aga_rate,
        otp_rate=prev.otp_rate,
        forskuddstrekk_due_date=prev.forskuddstrekk_due_date,
        aga_due_date=prev.aga_due_date,
        skatteetaten_payment_account=aga.SKATTEETATEN_PAYMENT_ACCOUNT,
        total_gross=prev.total_gross,
        total_holiday_pay_payout=prev.total_holiday_pay_payout,
        total_vacation_deduction=prev.total_vacation_deduction,
        total_forskuddstrekk=prev.total_forskuddstrekk,
        total_net=prev.total_net,
        total_aga=prev.total_aga,
        total_feriepenger_accrued=prev.total_feriepenger_accrued,
        total_aga_feriepenger_accrued=prev.total_aga_feriepenger_accrued,
        total_otp=prev.total_otp,
        total_travel_tax_free=prev.total_travel_tax_free,
        total_travel_taxable=prev.total_travel_taxable,
        total_net_deduction=prev.total_net_deduction,
        total_taxable_benefits=prev.total_taxable_benefits,
        total_garnishment_deduction=prev.total_garnishment_deduction,
        lines=[
            PayrollPreviewLineResponse(
                employee_id=ln.employee_id,
                employment_id=ln.employment_id,
                employee_name=ln.employee_name,
                fnr_masked=ln.fnr_masked,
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
                requires_holiday_pay_year_choice=ln.requires_holiday_pay_year_choice,
                travel_tax_free=ln.travel_tax_free,
                travel_taxable=ln.travel_taxable,
                net_deduction=ln.net_deduction,
                taxable_benefits=ln.taxable_benefits,
                garnishment_deduction=ln.garnishment_deduction,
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
                variable_lines=[
                    PayrollVariableLineResponse(
                        id=None,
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
                ],
                benefit_lines=[
                    PayrollRunBenefitLineResponse(
                        id=None,
                        benefit_id=bl.benefit_id,
                        benefit_kind=bl.benefit_kind,
                        description=bl.description,
                        gl_account=bl.gl_account,
                        taxable_value=bl.taxable_value,
                    )
                    for bl in ln.benefit_lines
                ],
                deduction_lines=[
                    PayrollRunDeductionLineResponse(
                        id=None,
                        deduction_id=dl.deduction_id,
                        deduction_kind=dl.deduction_kind,
                        creditor_name=dl.creditor_name,
                        gl_account=dl.gl_account,
                        amount=dl.amount,
                    )
                    for dl in ln.deduction_lines
                ],
            )
            for ln in prev.lines
        ],
        voucher_lines=[
            PlannedVoucherLineResponse(
                account_number=vl.account_number,
                description=vl.description,
                debit=vl.debit,
                credit=vl.credit,
            )
            for vl in prev.voucher_lines
        ],
        travel_claims=[_linked_claim_response(c) for c in prev.travel_claims],
        warnings=localize_list(prev.warnings),
        holiday_pay_year_required=prev.holiday_pay_year_required,
    )


@router.post(
    "/companies/{company_id}/lonn/kjoringer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_write("opprette utkast til lønnskjøring"),
)
async def create_payroll_run(
    payload: PayrollRunInputRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PayrollRunResponse:
    """Create a draft (``utkast``) payroll run without touching the general ledger.

    Persists optional hourly/variable wage lines (``variable_lines``) and links
    any selected approved AS travel claims (``travel_claim_ids``) so they cannot
    be paid twice. Refuses with 409 ``payroll_run_conflict`` if a draft or
    posted run already exists for ``(year, month)`` unless
    ``allow_duplicate=true`` is set explicitly for an extra or correction run.
    Review the draft figures and then call ``POST …/bokfor`` to post the
    immutable ``LONN`` voucher and archive employee payslip PDFs. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    year = _parse_int_in_range(
        payload.year, min_value=2020, max_value=2100, error_message=_YEAR_ERROR
    )
    month = _parse_int_in_range(
        payload.month, min_value=1, max_value=12, error_message=_MONTH_ERROR
    )
    payday = _parse_optional_date(payload.payday, error_message=_PAYDAY_DATE_ERROR)
    run = await service.create_payroll_run_draft(
        db,
        company=context.company,
        user_id=user.id,
        year=year,
        month=month,
        payday=payday,
        is_june_settlement=payload.is_june_settlement,
        halv_skatt=payload.halv_skatt,
        overrides=_to_overrides(payload.overrides),
        variable_lines=_to_variable_lines(payload.variable_lines),
        travel_claim_ids=payload.travel_claim_ids,
        allow_duplicate=payload.allow_duplicate,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    payout_map = await service.payment_status_by_run(db, context.company, [run.id])
    return _run_response(
        run,
        travel_claims=claims_map.get(run.id, []),
        payment_status=payout_map.get(run.id),
    )


@router.get("/companies/{company_id}/lonn/kjoringer/{payroll_run_id}", openapi_extra=KEY_READ)
async def get_payroll_run(
    payroll_run_id: int, context: CurrentCompany, db: DbSession
) -> PayrollRunResponse:
    """Read one payroll run, its per-employee lines, variable lines, and linked travel claims.

    Refusals: 404 ``payroll_run_not_found``. Needs ``ledger:read``; keys need
    ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    run = await service.get_payroll_run(db, context.company, payroll_run_id)
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    payout_map = await service.payment_status_by_run(db, context.company, [run.id])
    return _run_response(
        run,
        travel_claims=claims_map.get(run.id, []),
        payment_status=payout_map.get(run.id),
    )


@router.patch(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}",
    openapi_extra=key_write("endre utkast til lønnskjøring"),
)
async def update_payroll_run(
    payroll_run_id: int,
    payload: UpdatePayrollRunDraftRequest,
    context: CurrentCompany,
    db: DbSession,
) -> PayrollRunResponse:
    """Update an unposted ``utkast`` payroll run and recalculate tax, AGA, holiday pay, and OTP.

    Allows adjusting ``payday``, ``is_june_settlement``, ``halv_skatt``,
    per-employee ``overrides`` (``base_salary``, ``bonus``, ``other_taxable``,
    ``vacation_deduction``, ``holiday_pay_payout``, ``extra_tax_amount``,
    ``extra_tax_min_percent``, ``target_forskuddstrekk``), ``variable_lines``, and
    ``travel_claim_ids`` before posting. Omitted fields preserve the draft's
    existing values while recomputing all totals against the company's current
    payroll settings (such as OTP rate or AGA zone) and employee tax cards.
    Posted and reversed payroll runs are immutable and refuse edits with 409
    ``payroll_run_state`` (use ``POST …/reverser`` instead). Refusals: 404
    ``payroll_run_not_found`` / ``employee_not_found``; 409 ``payroll_run_state`` /
    ``payroll_run_conflict``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    payday = _parse_optional_date(payload.payday, error_message=_PAYDAY_DATE_ERROR)
    overrides = (
        _to_draft_override_patches(payload.overrides) if payload.overrides is not None else None
    )
    variable_lines = (
        _to_variable_lines(payload.variable_lines) if payload.variable_lines is not None else None
    )
    run = await service.update_payroll_run_draft(
        db,
        company=context.company,
        payroll_run_id=payroll_run_id,
        payday=payday,
        is_june_settlement=payload.is_june_settlement,
        halv_skatt=payload.halv_skatt,
        overrides=overrides,
        variable_lines=variable_lines,
        travel_claim_ids=payload.travel_claim_ids,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    payout_map = await service.payment_status_by_run(db, context.company, [run.id])
    return _run_response(
        run,
        travel_claims=claims_map.get(run.id, []),
        payment_status=payout_map.get(run.id),
    )


@router.delete(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    openapi_extra=key_write("slette utkast til lønnskjøring"),
)
async def delete_payroll_run(
    payroll_run_id: int, context: CurrentCompany, db: DbSession
) -> Response:
    """Delete an unposted ``utkast`` payroll run and unlink any attached travel claims.

    Posted and reversed payroll runs are immutable and refuse deletion with 409
    ``payroll_run_state``; use ``POST …/reverser`` instead. Needs
    ``ledger:write``; keys need ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await service.delete_payroll_run_draft(
        db, company=context.company, payroll_run_id=payroll_run_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}/bokfor",
    openapi_extra=key_post("bokføre en lønnskjøring"),
)
async def post_payroll_run(
    payroll_run_id: int,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    payload: PostPayrollRunRequest | None = None,
) -> PayrollRunResponse:
    """Post a draft payroll run to journal ``LONN`` and archive employee payslip PDFs.

    Posts one balanced NS 4102 voucher dated on ``payday`` across accounts
    ``5000``, ``5020``, ``5400``, ``5401``, ``5940``, ``2600``, ``2770``,
    ``2780``, ``2930``, ``2940``, ``2950``, plus ``2910`` or travel expense
    accounts (``7100/7140/7150/7160`` + ``2710``) when travel claims are
    included (never ``1950``). Checks financial-year openness and monthly period
    locks on ``payday``. Refuses with 409 ``payroll_run_conflict`` if holiday pay
    for an employee was already paid out (never bypassed), or if ordinary base
    salary for the same employee and month was already posted unless
    ``{"allow_duplicate": true}`` is passed explicitly. Marks linked travel
    claims as ``utbetalt``. Once posted, the run is immutable and can only be
    undone via ``POST …/reverser``. Needs ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    run = await service.post_payroll_run(
        db,
        storage,
        company=context.company,
        payroll_run_id=payroll_run_id,
        user_id=user.id,
        allow_duplicate=bool(payload.allow_duplicate) if payload is not None else False,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    payout_map = await service.payment_status_by_run(db, context.company, [run.id])
    return _run_response(
        run,
        travel_claims=claims_map.get(run.id, []),
        payment_status=payout_map.get(run.id),
    )


@router.post(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}/reverser",
    openapi_extra=key_post("reversere en bokført lønnskjøring"),
)
async def reverse_payroll_run(
    payroll_run_id: int,
    payload: ReversePayrollRunRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> PayrollRunResponse:
    """Reverse a posted payroll run with a counter-voucher and written reason.

    Uses ``posting.build_reversal`` in journal ``LONN`` on the original posting
    date, checks period locks, records ``reason`` in ``VoucherExplanation``, and
    unlinks any attached travel claims so they can be included in a corrected
    run. Never edits or deletes the original voucher. Refusals: 409
    ``payroll_run_state``, ``period_locked``, ``closed_financial_year``; 422
    ``invalid_payroll_data`` if ``reason`` is too short. Needs ``ledger:write``;
    keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    run = await service.reverse_payroll_run(
        db,
        company=context.company,
        payroll_run_id=payroll_run_id,
        reason=payload.reason,
        user_id=user.id,
    )
    claims_map = await service.travel_claims_by_run(db, context.company, [run.id])
    payout_map = await service.payment_status_by_run(db, context.company, [run.id])
    return _run_response(
        run,
        travel_claims=claims_map.get(run.id, []),
        payment_status=payout_map.get(run.id),
    )


@router.get(
    "/companies/{company_id}/lonn/kjoringer/{payroll_run_id}/lonnsslipp/{payroll_line_id}/pdf",
    openapi_extra=KEY_READ,
)
async def download_payslip_pdf(
    payroll_run_id: int,
    payroll_line_id: int,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
    lang: str | None = Query(default=None, description="Optional PDF language (`nb` or `en`)."),
) -> Response:
    """Download one employee's payslip PDF (lønnsslipp) for a posted payroll run.

    Meets arbeidsmiljøloven § 14-15 (5) (employer, employee, period, payday,
    itemized earnings/variable lines/travel reimbursements/deductions,
    feriepengegrunnlag, and YTD summary). Per Norwegian GDPR rules, the PDF
    NEVER contains the employee's fødselsnummer and is NEVER password-protected
    with fødselsnummer. Needs ``ledger:read``; keys need ``read``.
    """
    from myntos.core.i18n import parse_language_tag

    require_permission(context.membership.role, Permission.LEDGER_READ)
    pdf_bytes, filename = await service.get_payslip_pdf(
        db,
        storage,
        company=context.company,
        payroll_run_id=payroll_run_id,
        payroll_line_id=payroll_line_id,
        language=parse_language_tag(lang),
    )
    return file_response(
        pdf_bytes,
        media_type=PDF_CONTENT_TYPE,
        filename=filename,
        fallback="lonnsslipp.pdf",
        extra_headers={"Cache-Control": "private, no-store"},
    )
