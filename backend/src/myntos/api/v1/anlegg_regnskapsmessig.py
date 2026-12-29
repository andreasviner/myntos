"""Monthly straight-line accounting depreciation, write-downs, and temporary differences routes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.v1.anlegg_schemas import (
    _MAX_PG_INT32,
    PostedVoucherResponse,
    _SafeRequestModel,
    posted_response,
)
from myntos.domain.anlegg import regnskapsmessig
from myntos.domain.identity.access import Permission, require_permission

router = APIRouter(tags=["anlegg"])

_Year = Annotated[int, Query(ge=2000, le=2100)]
_Month = Annotated[int, Query(ge=1, le=12)]


class AccountingEventResponse(BaseModel):
    """One posted monthly straight-line depreciation or impairment write-down event."""

    id: int
    company_id: int
    asset_id: int
    asset_description: str
    event_type: str
    event_date: date
    period_year: int
    period_month: int
    amount: Decimal
    expense_account_number: str
    asset_account_number: str
    reason: str | None
    voucher_id: int
    voucher_no: str
    reversed: bool
    reversal_voucher_id: int | None
    reversal_voucher_no: str | None
    reversal_reason: str | None
    created_at: datetime


def _event_response(
    company_id: int, ev: regnskapsmessig.AccountingEventView
) -> AccountingEventResponse:
    return AccountingEventResponse(
        id=ev.id,
        company_id=company_id,
        asset_id=ev.asset_id,
        asset_description=ev.asset_description,
        event_type=ev.event_type,
        event_date=ev.event_date,
        period_year=ev.period_year,
        period_month=ev.period_month,
        amount=ev.amount,
        expense_account_number=ev.expense_account_number,
        asset_account_number=ev.asset_account_number,
        reason=ev.reason,
        voucher_id=ev.voucher_id,
        voucher_no=ev.voucher_no,
        reversed=ev.reversed,
        reversal_voucher_id=ev.reversal_voucher_id,
        reversal_voucher_no=ev.reversal_voucher_no,
        reversal_reason=ev.reversal_reason,
        created_at=ev.created_at,
    )


class MonthlyPreviewItemResponse(BaseModel):
    asset_id: int
    description: str
    saldogruppe: str
    account_number: str
    expense_account_number: str
    useful_life_months: int
    remaining_months: int
    residual_value: Decimal
    carrying_value_before: Decimal
    amount: Decimal
    carrying_value_after: Decimal
    already_posted: bool
    posted_event_id: int | None
    posted_voucher_no: str | None


class MonthlyPreviewResponse(BaseModel):
    company_id: int
    year: int
    month: int
    voucher_date: date
    items: list[MonthlyPreviewItemResponse]
    total_to_post: Decimal
    total_already_posted: Decimal
    events: list[AccountingEventResponse]


class PostMonthlyRequest(_SafeRequestModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    asset_ids: list[Annotated[int, Field(ge=1, le=_MAX_PG_INT32)]] | None = Field(
        default=None, max_length=500
    )


class MonthlyPostResponse(BaseModel):
    company_id: int
    year: int
    month: int
    already_posted: bool
    voucher_id: int
    voucher_no: str
    voucher_date: date
    total: Decimal
    events: list[AccountingEventResponse]


class ReverseMonthlyRequest(_SafeRequestModel):
    reason: str | None = Field(default=None, max_length=1000)


class MonthlyReversalResponse(BaseModel):
    company_id: int
    reversal: PostedVoucherResponse
    events: list[AccountingEventResponse]


class WritedownRequest(_SafeRequestModel):
    event_date: date
    amount: Decimal = Field(gt=0)
    reason: str = Field(min_length=1, max_length=1000)


class ReverseWritedownRequest(_SafeRequestModel):
    reason: str = Field(min_length=1, max_length=1000)


class WritedownReversalResponse(BaseModel):
    company_id: int
    reversal: PostedVoucherResponse
    event: AccountingEventResponse


class AssetTemporaryDifferenceResponse(BaseModel):
    asset_id: int | None
    description: str
    saldogruppe: str
    saldo_key: str
    account_number: str | None
    accounting_method: str
    accounting_value: Decimal
    tax_value: Decimal
    temporary_difference: Decimal
    accounting_depreciation_year: Decimal
    tax_depreciation_year: Decimal
    writedowns_year: Decimal
    cumulative_writedowns: Decimal


class TemporaryDifferencesResponse(BaseModel):
    company_id: int
    year: int
    tax_posted: bool
    items: list[AssetTemporaryDifferenceResponse]
    total_accounting_value: Decimal
    total_tax_value: Decimal
    total_temporary_difference: Decimal
    total_accounting_depreciation_year: Decimal
    total_tax_depreciation_year: Decimal
    total_writedowns_year: Decimal
    deferred_tax_rate: Decimal
    estimated_deferred_tax: Decimal
    writedowns: list[AccountingEventResponse]


@router.get("/companies/{company_id}/anlegg/regnskapsmessig/forhandsvis", openapi_extra=KEY_READ)
async def preview_monthly_depreciation(
    year: _Year,
    month: _Month,
    context: CurrentCompany,
    db: DbSession,
) -> MonthlyPreviewResponse:
    """Preview monthly straight-line accounting depreciation for ``year`` and ``month``.

    Calculates exact decimal monthly depreciation for every asset configured
    with ``accounting_depreciation_method="linear_monthly"`` that is active in
    ``(year, month)``, accounting for grants, ``residual_value``, prior monthly
    depreciation, and impairment write-downs. Assets already posted for this
    month are flagged with ``already_posted=true``. Posts nothing. Needs
    ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    preview = await regnskapsmessig.preview_monthly(
        db, company=context.company, year=year, month=month
    )
    return MonthlyPreviewResponse(
        company_id=preview.company_id,
        year=preview.year,
        month=preview.month,
        voucher_date=preview.voucher_date,
        items=[
            MonthlyPreviewItemResponse(
                asset_id=item.asset_id,
                description=item.description,
                saldogruppe=item.saldogruppe,
                account_number=item.account_number,
                expense_account_number=item.expense_account_number,
                useful_life_months=item.useful_life_months,
                remaining_months=item.remaining_months,
                residual_value=item.residual_value,
                carrying_value_before=item.carrying_value_before,
                amount=item.amount,
                carrying_value_after=item.carrying_value_after,
                already_posted=item.already_posted,
                posted_event_id=item.posted_event_id,
                posted_voucher_no=item.posted_voucher_no,
            )
            for item in preview.items
        ],
        total_to_post=preview.total_to_post,
        total_already_posted=preview.total_already_posted,
        events=[_event_response(context.company.id, ev) for ev in preview.events],
    )


@router.post(
    "/companies/{company_id}/anlegg/regnskapsmessig/for",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre månedlig regnskapsmessig avskrivning"),
)
async def post_monthly_depreciation(
    payload: PostMonthlyRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> MonthlyPostResponse:
    """Post balanced monthly straight-line accounting depreciation in journal ``AVSKR``.

    Debits the asset group's depreciation expense account (``6000``/``6010``/
    ``6015``/``6020``, auto-created on demand) and credits each asset's balance
    sheet account on the last calendar day of ``(year, month)``. Idempotent
    against double-booking: calling again when all eligible assets are already
    posted for the month returns the existing standing events with
    ``already_posted=true`` and creates no duplicate voucher.

    Tax ``saldogruppe`` figures are left untouched so accounting-vs-tax
    differences surface cleanly in ``GET .../anlegg/forskjeller``. Refuses
    locked periods (409 ``period_locked``), closed years (409
    ``closed_financial_year``), months with nothing to post (409
    ``no_depreciation``), and foreign asset ids (404
    ``fixed_asset_not_found``). Needs ``ledger:write`` and the ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await regnskapsmessig.post_monthly(
        db,
        company=context.company,
        year=payload.year,
        month=payload.month,
        asset_ids=payload.asset_ids,
        created_by_user_id=user.id,
    )
    return MonthlyPostResponse(
        company_id=result.company_id,
        year=result.year,
        month=result.month,
        already_posted=result.already_posted,
        voucher_id=result.voucher_id,
        voucher_no=result.voucher_no,
        voucher_date=result.voucher_date,
        total=result.total,
        events=[_event_response(context.company.id, ev) for ev in result.events],
    )


@router.post(
    "/companies/{company_id}/anlegg/regnskapsmessig/{event_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere månedlig regnskapsmessig avskrivning"),
)
async def reverse_monthly_depreciation(
    event_id: int,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
    payload: ReverseMonthlyRequest | None = None,
) -> MonthlyReversalResponse:
    """Reverse a posted monthly straight-line accounting depreciation voucher.

    Posts an immutable reversal voucher in journal ``AVSKR`` via
    ``build_reversal`` and marks every event on that voucher as reversed so the
    month can be re-posted if needed. Refuses locked periods (409
    ``period_locked``), closed years (409 ``register_year_closed``), already
    reversed events (409 ``already_reversed``), and ids outside this company
    (404 ``accounting_event_not_found``). Needs ``ledger:write`` and ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    body = payload or ReverseMonthlyRequest()
    reversal, events = await regnskapsmessig.reverse_monthly(
        db,
        company=context.company,
        event_id=event_id,
        reason=body.reason,
        created_by_user_id=user.id,
    )
    return MonthlyReversalResponse(
        company_id=context.company.id,
        reversal=posted_response(context.company.id, reversal),
        events=[_event_response(context.company.id, ev) for ev in events],
    )


@router.get("/companies/{company_id}/anlegg/forskjeller", openapi_extra=KEY_READ)
async def get_temporary_differences(
    year: _Year,
    context: CurrentCompany,
    db: DbSession,
) -> TemporaryDifferencesResponse:
    """Compare accounting carrying values against tax saldo values for ``year``.

    Purely derived from ``saldo.specification`` and posted accounting
    depreciation and write-down events so figures never drift. Returns per-asset
    and total ``accounting_value`` (regnskapsmessig verdi), ``tax_value``
    (skattemessig verdi), ``temporary_difference`` (``accounting_value -
    tax_value``: positive = taxable temporary difference / deferred tax
    liability basis, negative = deductible temporary difference / deferred tax
    asset basis), annual accounting vs. tax depreciation, annual write-downs,
    and an estimated deferred tax figure at 22 %. Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    report = await regnskapsmessig.temporary_differences(db, company=context.company, year=year)
    return TemporaryDifferencesResponse(
        company_id=report.company_id,
        year=report.year,
        tax_posted=report.tax_posted,
        items=[
            AssetTemporaryDifferenceResponse(
                asset_id=item.asset_id,
                description=item.description,
                saldogruppe=item.saldogruppe,
                saldo_key=item.saldo_key,
                account_number=item.account_number,
                accounting_method=item.accounting_method,
                accounting_value=item.accounting_value,
                tax_value=item.tax_value,
                temporary_difference=item.temporary_difference,
                accounting_depreciation_year=item.accounting_depreciation_year,
                tax_depreciation_year=item.tax_depreciation_year,
                writedowns_year=item.writedowns_year,
                cumulative_writedowns=item.cumulative_writedowns,
            )
            for item in report.items
        ],
        total_accounting_value=report.total_accounting_value,
        total_tax_value=report.total_tax_value,
        total_temporary_difference=report.total_temporary_difference,
        total_accounting_depreciation_year=report.total_accounting_depreciation_year,
        total_tax_depreciation_year=report.total_tax_depreciation_year,
        total_writedowns_year=report.total_writedowns_year,
        deferred_tax_rate=report.deferred_tax_rate,
        estimated_deferred_tax=report.estimated_deferred_tax,
        writedowns=[_event_response(context.company.id, ev) for ev in report.writedowns],
    )


@router.post(
    "/companies/{company_id}/anlegg/{asset_id}/nedskrivning",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("føre nedskrivning på anleggsmiddel"),
)
async def post_asset_writedown(
    asset_id: int,
    payload: WritedownRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> AccountingEventResponse:
    """Post an impairment write-down (nedskrivning, regnskapsloven § 5-3) on one asset.

    Auto-creates expense account ``6050`` («Nedskrivning av varige driftsmidler
    og immaterielle eiendeler») on demand if missing from the chart, posts an
    immutable balanced voucher in journal ``AVSKR`` (debit ``6050``, credit the
    asset's balance sheet account), and records the event with its mandatory
    written ``reason``. Leaves tax ``saldogruppe`` figures untouched per
    Norwegian tax law so the write-down surfaces as a negative temporary
    difference in ``GET .../anlegg/forskjeller``.

    Refuses empty reasons, non-positive amounts, amounts exceeding current
    accounting carrying value (cannot write below 0.00), or dates before
    acquisition / after disposal (422 ``invalid_fixed_asset``), locked periods
    (409 ``period_locked``), closed years (409 ``closed_financial_year``), and
    asset ids outside this company (404 ``fixed_asset_not_found``). Needs
    ``ledger:write`` and the ``post`` scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    event = await regnskapsmessig.post_writedown(
        db,
        company=context.company,
        asset_id=asset_id,
        event_date=payload.event_date,
        amount=payload.amount,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return _event_response(context.company.id, event)


@router.post(
    "/companies/{company_id}/anlegg/{asset_id}/nedskrivning/{event_id}/reverser",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("reversere nedskrivning på anleggsmiddel"),
)
async def reverse_asset_writedown(
    asset_id: int,
    event_id: int,
    payload: ReverseWritedownRequest,
    context: CurrentCompany,
    db: DbSession,
    user: CurrentUser,
) -> WritedownReversalResponse:
    """Reverse a posted impairment write-down on ``asset_id`` with a written reason.

    Posts an immutable reversal voucher in journal ``AVSKR`` via
    ``build_reversal`` and restores the asset's accounting carrying value.
    Refuses empty reasons (422 ``invalid_fixed_asset``), already reversed
    write-downs (409 ``already_reversed``), locked periods (409
    ``period_locked``), closed years (409 ``register_year_closed``), and asset
    or event ids outside this company (404 ``fixed_asset_not_found``,
    ``accounting_event_not_found``). Needs ``ledger:write`` and ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    reversal, event = await regnskapsmessig.reverse_writedown(
        db,
        company=context.company,
        asset_id=asset_id,
        event_id=event_id,
        reason=payload.reason,
        created_by_user_id=user.id,
    )
    return WritedownReversalResponse(
        company_id=context.company.id,
        reversal=posted_response(context.company.id, reversal),
        event=_event_response(context.company.id, event),
    )
