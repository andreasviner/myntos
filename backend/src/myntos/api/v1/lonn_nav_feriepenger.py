"""NAV refund claims and year-to-date feriepenger accrual adjustment routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.core.error_messages_en import localize_list
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.lonn import nav_refund, service
from myntos.domain.lonn.models import NavRefundClaim

from .lonn_helpers import (
    _AGA_RATE_ERROR,
    _AMOUNT_ERROR,
    _BOOKED_DATE_ERROR,
    _FERIEPENGER_RATE_ERROR,
    _PAYDAY_DATE_ERROR,
    _PERIOD_FROM_ERROR,
    _PERIOD_TO_ERROR,
    _YEAR_ERROR,
    _parse_employment_date,
    _parse_employment_decimal,
    _parse_int_in_range,
    _parse_optional_date,
    _parse_optional_decimal,
)
from .lonn_schemas import _BOUNDED_INPUT_STR, PlannedVoucherLineResponse, ReversePayrollRunRequest

router = APIRouter()


class CreateNavRefundRequest(BaseModel):
    employee_id: int
    kind: str = Field(max_length=24)
    period_from: date | _BOUNDED_INPUT_STR
    period_to: date | _BOUNDED_INPUT_STR
    refund_amount: Decimal | _BOUNDED_INPUT_STR
    feriepenger_refund_amount: Decimal | _BOUNDED_INPUT_STR = Decimal("0.00")
    aga_rate: Decimal | _BOUNDED_INPUT_STR | None = None
    aga_refund_amount: Decimal | _BOUNDED_INPUT_STR | None = None
    booked_date: date | _BOUNDED_INPUT_STR | None = None
    reference: str | None = Field(default=None, max_length=128)
    note: str | None = Field(default=None, max_length=500)


class MarkNavRefundPaidRequest(BaseModel):
    paid_date: date | _BOUNDED_INPUT_STR
    payment_account_code: str = Field(default="1920", max_length=16)


class ReverseNavRefundRequest(BaseModel):
    reason: str = Field(max_length=4000)


class NavRefundClaimResponse(BaseModel):
    id: int
    employee_id: int
    employee_name: str
    fnr_masked: str
    kind: str
    period_from: date
    period_to: date
    booked_date: date
    paid_date: date | None
    refund_amount: Decimal
    feriepenger_refund_amount: Decimal
    total_refund_amount: Decimal
    aga_rate: Decimal
    aga_refund_amount: Decimal
    status: str
    accrual_voucher_id: int | None
    payout_voucher_id: int | None
    reversed_by_voucher_id: int | None
    payout_reversal_voucher_id: int | None
    reference: str | None
    note: str | None
    created_at: datetime


class NavRefundListResponse(BaseModel):
    outstanding_receivable: Decimal
    received_ytd: Decimal
    total_aga_reduction: Decimal
    claims: list[NavRefundClaimResponse]


class FeriepengerAdjustmentPreviewRequest(BaseModel):
    year: int | _BOUNDED_INPUT_STR
    entry_date: date | _BOUNDED_INPUT_STR | None = None
    target_rate: Decimal | _BOUNDED_INPUT_STR | None = None
    employee_ids: list[int] | None = Field(default=None, max_length=500)


class FeriepengerAdjustmentPostRequest(FeriepengerAdjustmentPreviewRequest):
    apply_rate_to_settings: bool = False
    note: str | None = Field(default=None, max_length=500)


class FeriepengerAdjustmentEmployeeLineResponse(BaseModel):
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


class FeriepengerAdjustmentHistoryItemResponse(BaseModel):
    transaction_pk: int
    voucher_number: str
    entry_date: date
    employee_count: int
    total_feriepenger_delta: Decimal
    total_aga_feriepenger_delta: Decimal
    note: str | None
    is_reversed: bool
    created_at: datetime


class FeriepengerAdjustmentPreviewResponse(BaseModel):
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
    lines: list[FeriepengerAdjustmentEmployeeLineResponse]
    voucher_lines: list[PlannedVoucherLineResponse]
    previous_adjustments: list[FeriepengerAdjustmentHistoryItemResponse]
    warnings: list[str]
    can_post: bool


class FeriepengerAdjustmentResultResponse(BaseModel):
    year: int
    entry_date: date
    transaction_pk: int
    voucher_number: str
    total_feriepenger_delta: Decimal
    total_aga_feriepenger_delta: Decimal
    affected_employees: int
    settings_updated: bool
    lines: list[FeriepengerAdjustmentEmployeeLineResponse]
    voucher_lines: list[PlannedVoucherLineResponse]


class FeriepengerAdjustmentReversalResponse(BaseModel):
    year: int
    original_transaction_pk: int
    reversal_transaction_pk: int
    reversal_voucher_number: str


def _nav_refund_response(row: NavRefundClaim) -> NavRefundClaimResponse:
    return NavRefundClaimResponse(
        id=row.id,
        employee_id=row.employee_id,
        employee_name=row.employee.full_name if row.employee else "",
        fnr_masked=row.employee.fnr_masked if row.employee else "****** *****",
        kind=row.kind,
        period_from=row.period_from,
        period_to=row.period_to,
        booked_date=row.booked_date,
        paid_date=row.paid_date,
        refund_amount=row.refund_amount,
        feriepenger_refund_amount=row.feriepenger_refund_amount,
        total_refund_amount=row.refund_amount + row.feriepenger_refund_amount,
        aga_rate=row.aga_rate,
        aga_refund_amount=row.aga_refund_amount,
        status=row.status,
        accrual_voucher_id=row.accrual_voucher_id,
        payout_voucher_id=row.payout_voucher_id,
        reversed_by_voucher_id=row.reversed_by_voucher_id,
        payout_reversal_voucher_id=row.payout_reversal_voucher_id,
        reference=row.reference,
        note=row.note,
        created_at=row.created_at,
    )


def _fp_adj_line_response(
    ln: service.FeriepengerAdjustmentEmployeeLine,
) -> FeriepengerAdjustmentEmployeeLineResponse:
    return FeriepengerAdjustmentEmployeeLineResponse(
        employee_id=ln.employee_id,
        employee_name=ln.employee_name,
        feriepenger_basis_ytd=ln.feriepenger_basis_ytd,
        booked_feriepenger=ln.booked_feriepenger,
        booked_aga_feriepenger=ln.booked_aga_feriepenger,
        effective_rate=ln.effective_rate,
        target_feriepenger=ln.target_feriepenger,
        target_aga_feriepenger=ln.target_aga_feriepenger,
        feriepenger_delta=ln.feriepenger_delta,
        aga_feriepenger_delta=ln.aga_feriepenger_delta,
        already_paid_next_year=ln.already_paid_next_year,
    )


@router.get("/companies/{company_id}/lonn/nav-refusjon", openapi_extra=KEY_READ)
async def list_nav_refunds(
    context: CurrentCompany,
    db: DbSession,
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
) -> NavRefundListResponse:
    """List NAV refund claims (sykepenger, foreldrepenger, pleiepenger) with summary totals.

    Optionally filter by ``year`` (based on ``booked_date``). Returns
    ``outstanding_receivable`` (1579 balance on booked unpaid claims),
    ``received_ytd`` (paid claims), ``total_aga_reduction`` (2770/5400 AGA
    reductions on non-reversed claims), and all claims. Needs ``ledger:read``;
    keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    claims, summary = await nav_refund.list_nav_refunds(db, context.company, year=year)
    return NavRefundListResponse(
        outstanding_receivable=summary.outstanding_receivable,
        received_ytd=summary.received_ytd,
        total_aga_reduction=summary.total_aga_reduction,
        claims=[_nav_refund_response(c) for c in claims],
    )


@router.post(
    "/companies/{company_id}/lonn/nav-refusjon",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("registrere og bokføre krav om NAV-refusjon"),
)
async def create_nav_refund(
    payload: CreateNavRefundRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> NavRefundClaimResponse:
    """Register and book a NAV refund claim in journal ``LONN``.

    Posts ``Dr 1579 Krav på refusjon fra NAV`` / ``Cr 5800`` (sykepenger) or
    ``Cr 5820`` (foreldrepenger / pleiepenger) for ``refund_amount +
    feriepenger_refund_amount``, plus ``Dr 2770`` / ``Cr 5400`` for the employer
    AGA reduction (computed automatically from the company's AGA zone when
    ``aga_refund_amount`` is omitted). Enforces open financial year and period
    locks on ``booked_date`` (defaults to ``period_to``). Refusals: 404
    ``employee_not_found``; 409 ``period_locked``, ``closed_financial_year``;
    422 ``invalid_payroll_data``, ``invalid_amount``. Needs ``ledger:write``;
    keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    period_from = _parse_employment_date(payload.period_from, error_message=_PERIOD_FROM_ERROR)
    period_to = _parse_employment_date(payload.period_to, error_message=_PERIOD_TO_ERROR)
    refund_amount = _parse_employment_decimal(payload.refund_amount, error_message=_AMOUNT_ERROR)
    fp_refund_amount = _parse_optional_decimal(
        payload.feriepenger_refund_amount, error_message=_AMOUNT_ERROR
    ) or Decimal("0.00")
    aga_rate = _parse_optional_decimal(payload.aga_rate, error_message=_AGA_RATE_ERROR)
    aga_refund_amount = _parse_optional_decimal(
        payload.aga_refund_amount, error_message=_AMOUNT_ERROR
    )
    booked_date = _parse_optional_date(payload.booked_date, error_message=_BOOKED_DATE_ERROR)
    row = await nav_refund.create_nav_refund(
        db,
        company=context.company,
        employee_id=payload.employee_id,
        kind=payload.kind,
        period_from=period_from,
        period_to=period_to,
        refund_amount=refund_amount,
        feriepenger_refund_amount=fp_refund_amount,
        aga_rate=aga_rate,
        aga_refund_amount=aga_refund_amount,
        booked_date=booked_date,
        reference=payload.reference,
        note=payload.note,
        user_id=user.id,
    )
    return _nav_refund_response(row)


@router.post(
    "/companies/{company_id}/lonn/nav-refusjon/{claim_id}/utbetalt",
    openapi_extra=key_post("bokføre mottatt NAV-refusjon"),
)
async def mark_nav_refund_paid(
    claim_id: int,
    payload: MarkNavRefundPaidRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> NavRefundClaimResponse:
    """Book a received NAV payout: ``Dr 1920`` (or chosen bank account) / ``Cr 1579``.

    Enforces open financial year and period locks on ``paid_date``. Refusals:
    404 ``nav_refund_not_found``; 409 ``nav_refund_state``, ``period_locked``,
    ``closed_financial_year``; 422 ``invalid_payroll_data``. Needs
    ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    paid_date = _parse_employment_date(payload.paid_date, error_message=_PAYDAY_DATE_ERROR)
    row = await nav_refund.mark_nav_refund_paid(
        db,
        company=context.company,
        claim_id=claim_id,
        paid_date=paid_date,
        payment_account_code=payload.payment_account_code,
        user_id=user.id,
    )
    return _nav_refund_response(row)


@router.post(
    "/companies/{company_id}/lonn/nav-refusjon/{claim_id}/reverser",
    openapi_extra=key_post("reversere NAV-refusjon"),
)
async def reverse_nav_refund(
    claim_id: int,
    payload: ReverseNavRefundRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> NavRefundClaimResponse:
    """Reverse a booked or paid NAV refund claim with counter-vouchers and a written reason.

    Reverses both the payout voucher (if paid) and the accrual/AGA voucher via
    ``posting.build_reversal`` in journal ``LONN``, enforcing period locks on
    every affected posting date and storing ``reason`` in ``VoucherExplanation``.
    Refusals: 404 ``nav_refund_not_found``; 409 ``nav_refund_state``,
    ``period_locked``, ``closed_financial_year``; 422 ``invalid_payroll_data``.
    Needs ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    row = await nav_refund.reverse_nav_refund(
        db,
        company=context.company,
        claim_id=claim_id,
        reason=payload.reason,
        user_id=user.id,
    )
    return _nav_refund_response(row)


@router.post(
    "/companies/{company_id}/lonn/feriepenger-justering/forhandsvis",
    summary="Preview year-to-date feriepenger accrual adjustment",
    openapi_extra=KEY_PREVIEW,
)
async def preview_feriepenger_adjustment(
    payload: FeriepengerAdjustmentPreviewRequest,
    context: CurrentCompany,
    db: DbSession,
) -> FeriepengerAdjustmentPreviewResponse:
    """Preview year-to-date holiday pay (feriepenger) and accrued AGA adjustments.

    Compares already-booked feriepenger accruals across posted payroll runs (plus
    any prior non-reversed adjustments) for ``year`` against the target rate
    (``target_rate``, or each employee's current configured rate when omitted),
    returning per-employee deltas, planned ``5020/2940`` and ``5401/2780``
    voucher lines, and prior adjustments for the year. Read-only. Refusals: 404
    ``employee_not_found``; 422 ``invalid_payroll_data``. Needs ``ledger:read``;
    keys need ``read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    year = _parse_int_in_range(
        payload.year, min_value=2020, max_value=2100, error_message=_YEAR_ERROR
    )
    entry_date = _parse_optional_date(payload.entry_date, error_message=_BOOKED_DATE_ERROR)
    target_rate = _parse_optional_decimal(
        payload.target_rate, error_message=_FERIEPENGER_RATE_ERROR
    )
    prev = await service.preview_feriepenger_adjustment(
        db,
        company=context.company,
        year=year,
        entry_date=entry_date,
        target_rate=target_rate,
        employee_ids=payload.employee_ids,
    )
    return FeriepengerAdjustmentPreviewResponse(
        year=prev.year,
        entry_date=prev.entry_date,
        aga_zone=prev.aga_zone,
        aga_beregningsregel=prev.aga_beregningsregel,
        aga_rate=prev.aga_rate,
        default_feriepenger_rate=prev.default_feriepenger_rate,
        target_rate=prev.target_rate,
        total_basis_ytd=prev.total_basis_ytd,
        total_booked_feriepenger=prev.total_booked_feriepenger,
        total_booked_aga_feriepenger=prev.total_booked_aga_feriepenger,
        total_target_feriepenger=prev.total_target_feriepenger,
        total_target_aga_feriepenger=prev.total_target_aga_feriepenger,
        total_feriepenger_delta=prev.total_feriepenger_delta,
        total_aga_feriepenger_delta=prev.total_aga_feriepenger_delta,
        lines=[_fp_adj_line_response(ln) for ln in prev.lines],
        voucher_lines=[
            PlannedVoucherLineResponse(
                account_number=vl.account_number,
                description=vl.description,
                debit=vl.debit,
                credit=vl.credit,
            )
            for vl in prev.voucher_lines
        ],
        previous_adjustments=[
            FeriepengerAdjustmentHistoryItemResponse(
                transaction_pk=item.transaction_pk,
                voucher_number=item.voucher_number,
                entry_date=item.entry_date,
                employee_count=item.employee_count,
                total_feriepenger_delta=item.total_feriepenger_delta,
                total_aga_feriepenger_delta=item.total_aga_feriepenger_delta,
                note=item.note,
                is_reversed=item.is_reversed,
                created_at=item.created_at,
            )
            for item in prev.previous_adjustments
        ],
        warnings=localize_list(prev.warnings),
        can_post=prev.can_post,
    )


@router.post(
    "/companies/{company_id}/lonn/feriepenger-justering",
    status_code=status.HTTP_201_CREATED,
    summary="Post year-to-date feriepenger accrual adjustment",
    openapi_extra=key_post("bokføre feriepengejustering i regnskapet"),
)
async def post_feriepenger_adjustment(
    payload: FeriepengerAdjustmentPostRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FeriepengerAdjustmentResultResponse:
    """Post one balanced ``LONN`` voucher adjusting YTD feriepenger accruals for ``year``.

    Books net differences to ``5020/2940`` (feriepenger) and ``5401/2780``
    (accrued AGA on feriepenger) without altering immutable posted payroll runs
    or creating synthetic runs. Optionally updates the company's default rate
    (or selected employees' rates) for future payroll runs when
    ``apply_rate_to_settings`` is true. Refusals: 404 ``employee_not_found``;
    409 ``closed_financial_year`` or ``period_locked``; 422
    ``invalid_payroll_data``. Needs ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    year = _parse_int_in_range(
        payload.year, min_value=2020, max_value=2100, error_message=_YEAR_ERROR
    )
    entry_date = _parse_optional_date(payload.entry_date, error_message=_BOOKED_DATE_ERROR)
    target_rate = _parse_optional_decimal(
        payload.target_rate, error_message=_FERIEPENGER_RATE_ERROR
    )
    result = await service.post_feriepenger_adjustment(
        db,
        company=context.company,
        year=year,
        entry_date=entry_date,
        target_rate=target_rate,
        employee_ids=payload.employee_ids,
        apply_rate_to_settings=payload.apply_rate_to_settings,
        note=payload.note,
        user_id=user.id,
    )
    return FeriepengerAdjustmentResultResponse(
        year=result.year,
        entry_date=result.entry_date,
        transaction_pk=result.transaction_pk,
        voucher_number=result.voucher_number,
        total_feriepenger_delta=result.total_feriepenger_delta,
        total_aga_feriepenger_delta=result.total_aga_feriepenger_delta,
        affected_employees=result.affected_employees,
        settings_updated=result.settings_updated,
        lines=[_fp_adj_line_response(ln) for ln in result.lines],
        voucher_lines=[
            PlannedVoucherLineResponse(
                account_number=vl.account_number,
                description=vl.description,
                debit=vl.debit,
                credit=vl.credit,
            )
            for vl in result.voucher_lines
        ],
    )


@router.post(
    "/companies/{company_id}/lonn/feriepenger-justering/{transaction_pk}/reverser",
    summary="Reverse a posted feriepenger accrual adjustment",
    openapi_extra=key_post("reversere en bokført feriepengejustering"),
)
async def reverse_feriepenger_adjustment(
    transaction_pk: int,
    payload: ReversePayrollRunRequest,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> FeriepengerAdjustmentReversalResponse:
    """Reverse a posted feriepenger accrual adjustment voucher with a written reason.

    Posts a mirrored ``LONN`` reversal voucher on the original posting date,
    enforces open year and period locks, records ``reason`` in
    ``VoucherExplanation``, and immediately restores YTD/June/reconciliation
    accrual totals. Refusals: 404 ``payroll_run_not_found``; 409
    ``payroll_run_state``, ``period_locked``, ``closed_financial_year``; 422
    ``invalid_payroll_data``. Needs ``ledger:write``; keys need ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    res = await service.reverse_feriepenger_adjustment(
        db,
        company=context.company,
        transaction_pk=transaction_pk,
        reason=payload.reason,
        user_id=user.id,
    )
    return FeriepengerAdjustmentReversalResponse(
        year=res.year,
        original_transaction_pk=res.original_transaction_pk,
        reversal_transaction_pk=res.reversal_transaction_pk,
        reversal_voucher_number=res.reversal_voucher_number,
    )
