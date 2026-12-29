"""Payment-service settlements (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify) and Z-reports.

Four endpoints under ``/api/v1/companies/{company_id}/oppgjor``:

- ``POST .../oppgjor/dagsoppgjor/forhandsvis``: preview a balanced Z-report voucher
  without writing anything to the database.
- ``POST .../oppgjor/dagsoppgjor``: post an immutable Z-report voucher in journal
  ``BILAG`` (voucher_type ``dagsoppgjor``).
- ``POST .../oppgjor/betaling/les``: upload and parse a Vipps, Stripe, Klarna,
  Zettle, SumUp, or Shopify Payments CSV settlement report in NOK and preview the
  balanced voucher lines without posting.
- ``POST .../oppgjor/betaling/bokfor``: post a reviewed payment-service settlement
  into journal ``BILAG`` (voucher_type ``betalingsoppgjor``).

Every posted voucher respects financial-year locks and monthly period locks, populates
SAF-T ``TaxInformation`` on revenue lines so the MVA-melding picks up every øre, and
can be undone through normal voucher reversal (``POST .../cashflow/{voucher_id}/reversal``).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    ATTACH_TO_VOUCHER,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.files import read_upload_capped
from myntos.core.error_messages_en import localize_list
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.chart import BANK_ACCOUNT, PAYMENT_FEE_ACCOUNT
from myntos.domain.oppgjor.common import BookedOppgjorVoucher, PlannedVoucherLine
from myntos.domain.oppgjor.parsers import (
    MAX_SETTLEMENT_CSV_BYTES,
    ParsedSettlement,
    PaymentProvider,
    ProviderChoice,
    SettlementRow,
    SettlementRowKind,
    parse_settlement_csv,
)
from myntos.domain.oppgjor.settlement import (
    SettlementInput,
    SettlementPreview,
    book_settlement,
    preview_settlement,
)
from myntos.domain.oppgjor.zreport import (
    DEFAULT_VARIANCE_TOLERANCE,
    MAX_ZREPORT_LINES,
    ZReportPayload,
    ZReportPaymentLine,
    ZReportPaymentMethod,
    ZReportPreview,
    ZReportSaleLine,
    book_z_report,
    preview_z_report,
)

router = APIRouter(tags=["oppgjør"])


# --- Shared response schemas --------------------------------------------------


class OppgjorVoucherLineResponse(BaseModel):
    """One balanced double-entry line in a Z-report or payment settlement voucher."""

    account_number: str
    account_description: str
    description: str
    debit: Decimal
    credit: Decimal
    tax_code: str | None = None
    tax_rate: Decimal | None = None
    tax_base: Decimal | None = None
    debit_tax_amount: Decimal | None = None
    credit_tax_amount: Decimal | None = None


class BookedOppgjorResponse(BaseModel):
    """The immutable voucher created in journal ``BILAG`` after booking."""

    company_id: int
    voucher_id: int
    voucher_no: str
    journal_id: str
    voucher_type: str
    settlement_date: date
    description: str
    source_document_id: str | None
    total_debit: Decimal
    total_credit: Decimal
    lines: list[OppgjorVoucherLineResponse]


# --- Daily cash Z-report schemas ----------------------------------------------


class ZReportSaleLineRequest(BaseModel):
    """Gross sales total for one VAT code on the daily cash Z-report."""

    tax_code: str = Field(min_length=1, max_length=16)
    gross_amount: Decimal = Field(gt=0)
    income_account: str | None = Field(default=None, max_length=16)
    description: str | None = Field(default=None, max_length=255)


class ZReportPaymentLineRequest(BaseModel):
    """Amount received via one payment method on the daily cash Z-report."""

    method: ZReportPaymentMethod
    amount: Decimal = Field(gt=0)
    account_number: str | None = Field(default=None, max_length=16)
    description: str | None = Field(default=None, max_length=255)


class ZReportRequest(BaseModel):
    """Request body for previewing or booking a daily cash settlement (dagsoppgjør)."""

    settlement_date: date
    z_number: str | None = Field(default=None, max_length=35)
    description: str = Field(default="", max_length=255)
    sales_lines: list[ZReportSaleLineRequest] = Field(min_length=1, max_length=MAX_ZREPORT_LINES)
    payment_lines: list[ZReportPaymentLineRequest] = Field(
        min_length=1, max_length=MAX_ZREPORT_LINES
    )
    allow_variance: bool = True
    variance_tolerance: Decimal = Field(default=DEFAULT_VARIANCE_TOLERANCE, ge=0)
    variance_reason: str | None = Field(default=None, max_length=255)


class ZReportPreviewResponse(BaseModel):
    """Read-only double-entry preview of a daily Z-report."""

    company_id: int
    settlement_date: date
    z_number: str | None
    description: str
    total_sales_gross: Decimal
    total_sales_net: Decimal
    total_vat: Decimal
    total_payments: Decimal
    variance: Decimal
    variance_account: str | None
    total_debit: Decimal
    total_credit: Decimal
    is_balanced: bool
    lines: list[OppgjorVoucherLineResponse]
    warnings: list[str]
    will_create_accounts: list[str]


# --- Payment-service settlement schemas ---------------------------------------


class SettlementRowResponse(BaseModel):
    """One normalized row extracted from a payment-service settlement CSV file."""

    row_number: int
    row_date: date | None
    kind: SettlementRowKind
    raw_type: str
    reference: str
    description: str
    gross_amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    currency: str


class ParsedSettlementResponse(BaseModel):
    """Normalized totals and row breakdown extracted from a settlement CSV."""

    provider: PaymentProvider
    provider_label: str
    settlement_reference: str
    settlement_date: date
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    fees: Decimal
    net_payout: Decimal
    reported_net_payout: Decimal | None
    discrepancy: Decimal
    transaction_count: int
    rows: list[SettlementRowResponse]
    warnings: list[str]


class SettlementPreviewResponse(BaseModel):
    """Balanced voucher preview for a payment-service settlement."""

    provider: PaymentProvider
    settlement_reference: str
    settlement_date: date
    description: str
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    net_sales_gross: Decimal
    net_sales_ex_vat: Decimal
    vat_amount: Decimal
    fees: Decimal
    net_payout: Decimal
    tax_code: str
    income_account: str
    payout_account: str
    fee_account: str
    total_debit: Decimal
    total_credit: Decimal
    lines: list[OppgjorVoucherLineResponse]
    warnings: list[str]
    will_create_accounts: list[str]


class SettlementParsePreviewResponse(BaseModel):
    """Combined CSV parse output and voucher preview returned by ``POST .../betaling/les``."""

    company_id: int
    parsed: ParsedSettlementResponse
    preview: SettlementPreviewResponse


class BookSettlementRequest(BaseModel):
    """Reviewed payment-service settlement totals to post into journal ``BILAG``."""

    provider: PaymentProvider
    settlement_reference: str = Field(default="", max_length=35)
    settlement_date: date
    gross_sales: Decimal = Field(ge=0)
    refunds: Decimal = Field(default=Decimal("0.00"), ge=0)
    fees: Decimal = Field(default=Decimal("0.00"), ge=0)
    tax_code: str | None = Field(default=None, max_length=16)
    income_account: str | None = Field(default=None, max_length=16)
    payout_account: str = Field(default=BANK_ACCOUNT, max_length=16)
    fee_account: str = Field(default=PAYMENT_FEE_ACCOUNT, max_length=16)
    use_clearing_account: bool = False
    description: str | None = Field(default=None, max_length=255)


# --- Response mappers ---------------------------------------------------------


def _line_response(line: PlannedVoucherLine) -> OppgjorVoucherLineResponse:
    return OppgjorVoucherLineResponse(
        account_number=line.account_number,
        account_description=line.account_description,
        description=line.description,
        debit=line.debit,
        credit=line.credit,
        tax_code=line.tax_code,
        tax_rate=line.tax_rate,
        tax_base=line.tax_base,
        debit_tax_amount=line.debit_tax_amount,
        credit_tax_amount=line.credit_tax_amount,
    )


def _booked_response(company_id: int, booked: BookedOppgjorVoucher) -> BookedOppgjorResponse:
    return BookedOppgjorResponse(
        company_id=company_id,
        voucher_id=booked.voucher_id,
        voucher_no=booked.voucher_no,
        journal_id=booked.journal_id,
        voucher_type=booked.voucher_type,
        settlement_date=booked.settlement_date,
        description=booked.description,
        source_document_id=booked.source_document_id,
        total_debit=booked.total_debit,
        total_credit=booked.total_credit,
        lines=[_line_response(line) for line in booked.lines],
    )


def _z_payload(req: ZReportRequest) -> ZReportPayload:
    return ZReportPayload(
        settlement_date=req.settlement_date,
        z_number=req.z_number,
        description=req.description,
        sales_lines=[
            ZReportSaleLine(
                tax_code=line.tax_code,
                gross_amount=line.gross_amount,
                income_account=line.income_account,
                description=line.description,
            )
            for line in req.sales_lines
        ],
        payment_lines=[
            ZReportPaymentLine(
                method=line.method,
                amount=line.amount,
                account_number=line.account_number,
                description=line.description,
            )
            for line in req.payment_lines
        ],
        allow_variance=req.allow_variance,
        variance_tolerance=req.variance_tolerance,
        variance_reason=req.variance_reason,
    )


def _z_preview_response(company_id: int, preview: ZReportPreview) -> ZReportPreviewResponse:
    return ZReportPreviewResponse(
        company_id=company_id,
        settlement_date=preview.settlement_date,
        z_number=preview.z_number,
        description=preview.description,
        total_sales_gross=preview.total_sales_gross,
        total_sales_net=preview.total_sales_net,
        total_vat=preview.total_vat,
        total_payments=preview.total_payments,
        variance=preview.variance,
        variance_account=preview.variance_account,
        total_debit=preview.total_debit,
        total_credit=preview.total_credit,
        is_balanced=preview.is_balanced,
        lines=[_line_response(line) for line in preview.lines],
        warnings=localize_list(preview.warnings),
        will_create_accounts=list(preview.will_create_accounts),
    )


def _row_response(row: SettlementRow) -> SettlementRowResponse:
    return SettlementRowResponse(
        row_number=row.row_number,
        row_date=row.row_date,
        kind=row.kind,
        raw_type=row.raw_type,
        reference=row.reference,
        description=row.description,
        gross_amount=row.gross_amount,
        fee_amount=row.fee_amount,
        net_amount=row.net_amount,
        currency=row.currency,
    )


def _parsed_response(parsed: ParsedSettlement) -> ParsedSettlementResponse:
    return ParsedSettlementResponse(
        provider=parsed.provider,
        provider_label=parsed.provider.label,
        settlement_reference=parsed.settlement_reference,
        settlement_date=parsed.settlement_date,
        currency=parsed.currency,
        gross_sales=parsed.gross_sales,
        refunds=parsed.refunds,
        fees=parsed.fees,
        net_payout=parsed.net_payout,
        reported_net_payout=parsed.reported_net_payout,
        discrepancy=parsed.discrepancy,
        transaction_count=parsed.transaction_count,
        rows=[_row_response(r) for r in parsed.rows],
        warnings=localize_list(parsed.warnings),
    )


def _settlement_preview_response(preview: SettlementPreview) -> SettlementPreviewResponse:
    return SettlementPreviewResponse(
        provider=preview.provider,
        settlement_reference=preview.settlement_reference,
        settlement_date=preview.settlement_date,
        description=preview.description,
        currency=preview.currency,
        gross_sales=preview.gross_sales,
        refunds=preview.refunds,
        net_sales_gross=preview.net_sales_gross,
        net_sales_ex_vat=preview.net_sales_ex_vat,
        vat_amount=preview.vat_amount,
        fees=preview.fees,
        net_payout=preview.net_payout,
        tax_code=preview.tax_code,
        income_account=preview.income_account,
        payout_account=preview.payout_account,
        fee_account=preview.fee_account,
        total_debit=preview.total_debit,
        total_credit=preview.total_credit,
        lines=[_line_response(line) for line in preview.lines],
        warnings=localize_list(preview.warnings),
        will_create_accounts=list(preview.will_create_accounts),
    )


# --- Routes -------------------------------------------------------------------


@router.post(
    "/companies/{company_id}/oppgjor/dagsoppgjor/forhandsvis",
    summary="Forhåndsvis dagsoppgjør (Z-rapport)",
    openapi_extra=KEY_READ,
)
async def preview_zreport_endpoint(
    context: CurrentCompany,
    db: DbSession,
    payload: ZReportRequest,
) -> ZReportPreviewResponse:
    """Preview the balanced double-entry voucher for a daily cash Z-report (dagsoppgjør).

    A Norwegian cash register (kassasystemforskriften / bokføringsforskriften § 5-3)
    produces a numbered Z-report at the end of each trading day. Send gross sales
    by VAT rate in ``sales_lines`` (``tax_code``: ``"3"`` for 25 %, ``"31"`` for 15 %,
    ``"33"`` for 12 %, ``"5"`` for 0 % exempt, ``"6"`` for outside MVA law, or ``"0"``
    for companies not registered for MVA) and the settled totals by payment channel in
    ``payment_lines`` (``kontant`` -> ``1900``, ``bankkort``/``vipps`` -> ``1580`` or
    ``1920``, ``gavekort`` -> ``2900``). All amounts are decimal strings in NOK.

    Returns the exact Debit/Credit lines, net revenue and ``2700`` output VAT split,
    any cash variance (kassedifferanse: shortage on ``7790``, overage on ``3900``),
    period-lock warnings, and accounts that will be auto-created (such as ``1580``
    or ``2900``) upon booking. Stores nothing in the database.

    Refuses invalid tax codes or payment accounts (422 ``invalid_oppgjor``), VAT codes
    disallowed for an unregistered company (422 ``tax_code_not_allowed``), sub-øre or
    non-positive amounts (422 ``invalid_amount``), missing or inactive accounts (404
    ``account_not_found``, 409 ``inactive_account``), and unbalanced Z-reports when
    ``allow_variance`` is ``false`` or variance exceeds ``variance_tolerance`` without
    a ``variance_reason`` (422 ``unbalanced_z_report``). Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    preview = await preview_z_report(db, context.company, _z_payload(payload))
    return _z_preview_response(context.company.id, preview)


@router.post(
    "/companies/{company_id}/oppgjor/dagsoppgjor",
    status_code=status.HTTP_201_CREATED,
    summary="Bokfør dagsoppgjør (Z-rapport)",
    openapi_extra=key_post("bokføre et dagsoppgjør (Z-rapport)", attachments=ATTACH_TO_VOUCHER),
)
async def book_zreport_endpoint(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: ZReportRequest,
) -> BookedOppgjorResponse:
    """Book a daily cash settlement (dagsoppgjør / Z-rapport) as an immutable voucher.

    Posts one balanced double-entry voucher in journal ``BILAG`` with
    ``voucher_type="dagsoppgjor"`` and ``source_document_id`` set to ``z_number``
    (if supplied). Automatically creates on-demand chart accounts such as ``1580``
    (Fordringer på kortselskap og betalingsformidlere) or ``2900`` (Forskudd fra
    kunder) with valid Skatteetaten SAF-T grouping codes when first used. Revenue
    lines carry full SAF-T ``TaxInformation`` so the MVA-melding picks up every øre
    of output VAT and sales basis automatically.

    Always preview with ``POST /api/v1/companies/{company_id}/oppgjor/dagsoppgjor/forhandsvis``
    and confirm the lines with the user first: posted vouchers are immutable under
    bokføringsloven and can only be undone with
    ``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``.

    Refuses already-booked duplicate Z-reports (409 ``duplicate_settlement``),
    closed financial years (409 ``closed_financial_year``), locked calendar
    months (409 ``period_locked``), dates before the company's first year in Myntos
    (422 ``period_outside_books``), unbalanced totals when variance is disallowed
    (422 ``unbalanced_z_report``), disallowed VAT codes (422 ``tax_code_not_allowed``),
    and read-only roles such as ``viewer`` or ``revisor`` (403 ``permission_denied``).
    Needs ``ledger:write`` and key scope ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    booked = await book_z_report(
        db,
        context.company,
        user,
        _z_payload(payload),
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _booked_response(context.company.id, booked)


@router.post(
    "/companies/{company_id}/oppgjor/betaling/les",
    summary="Les oppgjørsfil (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify) og forhåndsvis bilag",
    openapi_extra=KEY_READ,
)
async def parse_settlement_endpoint(
    context: CurrentCompany,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    provider: Annotated[ProviderChoice, Form()] = "auto",
    tax_code: Annotated[str | None, Form(max_length=16)] = None,
    income_account: Annotated[str | None, Form(max_length=16)] = None,
    payout_account: Annotated[str, Form(max_length=16)] = BANK_ACCOUNT,
    fee_account: Annotated[str, Form(max_length=16)] = PAYMENT_FEE_ACCOUNT,
    use_clearing_account: Annotated[bool, Form()] = False,
    description: Annotated[str | None, Form(max_length=255)] = None,
) -> SettlementParsePreviewResponse:
    """Upload a payment-service settlement CSV (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify).

    Parses the CSV deterministically in pure Python (handles UTF-8 BOM, Windows-1252,
    ``;`` and ``,`` delimiters, Norwegian ``1 234,50`` and English ``1234.50`` decimals,
    ISO and ``dd.mm.yyyy`` dates) and detects the provider automatically when
    ``provider="auto"``. Extracts gross sales, refunds, transaction fees (exempt from
    VAT on ``7770`` with tax code ``0``), and net payout, cross-checks
    ``gross_sales - refunds - fees == reported_net_payout``, and builds the balanced
    double-entry voucher preview without writing anything to the database.

    When ``tax_code`` is omitted, defaults to ``"3"`` (25 % output VAT) for VAT-registered
    companies and ``"0"`` for non-VAT companies. Set ``use_clearing_account=true`` to
    book the net receivable to ``1580`` instead of ``1920`` Bank.

    Refuses empty, malformed, unrecognised, or non-NOK CSV files (422
    ``unsupported_settlement_format``), oversized uploads over 5 MB (422
    ``invalid_oppgjor``), and disallowed VAT codes (422 ``tax_code_not_allowed``).
    Needs ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_SETTLEMENT_CSV_BYTES)
    parsed = parse_settlement_csv(content, provider=provider, filename=file.filename)
    preview = await preview_settlement(
        db,
        context.company,
        parsed,
        tax_code=tax_code,
        income_account=income_account,
        payout_account=payout_account,
        fee_account=fee_account,
        use_clearing_account=use_clearing_account,
        description=description,
    )
    return SettlementParsePreviewResponse(
        company_id=context.company.id,
        parsed=_parsed_response(parsed),
        preview=_settlement_preview_response(preview),
    )


@router.post(
    "/companies/{company_id}/oppgjor/betaling/bokfor",
    status_code=status.HTTP_201_CREATED,
    response_model=BookedOppgjorResponse,
    summary="Bokfør betalingsoppgjør (Vipps, Stripe, Klarna, Zettle, SumUp, Shopify)",
    openapi_extra=key_post("bokføre et betalingsoppgjør", attachments=ATTACH_TO_VOUCHER),
)
async def book_settlement_endpoint(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    payload: BookSettlementRequest,
) -> BookedOppgjorResponse:
    """Book a reviewed payment-service settlement in journal ``BILAG``.

    Supports Vipps MobilePay, Stripe, Klarna, Zettle, SumUp, and Shopify Payments.

    Posts one immutable balanced double-entry voucher (``voucher_type="betalingsoppgjor"``):
    debits ``payout_account`` (``1920`` Bank, or ``1580`` when ``use_clearing_account=true``)
    for ``net_payout``, debits ``fee_account`` (``7770``, VAT code ``0``) for ``fees``,
    and credits ``income_account`` (net of VAT, carrying SAF-T ``TaxInformation``) plus
    ``2700`` output VAT for ``gross_sales - refunds``. When refunds exceed sales, debit
    and credit sides flip cleanly while keeping exact øre balance and accurate MVA-melding
    netting.

    Always read and verify the CSV with
    ``POST /api/v1/companies/{company_id}/oppgjor/betaling/les`` and confirm the voucher
    lines with the user first. A posted voucher is immutable and can only be reversed via
    ``POST /api/v1/companies/{company_id}/cashflow/{voucher_id}/reversal``.

    Refuses already-booked settlements with the same provider and reference (409
    ``duplicate_settlement``), closed financial years (409 ``closed_financial_year``),
    locked calendar months (409 ``period_locked``), dates before the first financial year
    (422 ``period_outside_books``), zero-net settlements with no lines (422
    ``invalid_oppgjor``), disallowed VAT codes (422 ``tax_code_not_allowed``), and
    read-only roles such as ``viewer`` or ``revisor`` (403 ``permission_denied``). Needs
    ``ledger:write`` and key scope ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    settlement_input = SettlementInput(
        provider=payload.provider,
        settlement_reference=payload.settlement_reference,
        settlement_date=payload.settlement_date,
        gross_sales=payload.gross_sales,
        refunds=payload.refunds,
        fees=payload.fees,
        tax_code=payload.tax_code,
        income_account=payload.income_account,
        payout_account=payload.payout_account,
        fee_account=payload.fee_account,
        use_clearing_account=payload.use_clearing_account,
        description=payload.description,
    )
    booked = await book_settlement(
        db,
        context.company,
        user,
        settlement_input,
        agent_key_id=context.agent_key.id if context.agent_key is not None else None,
    )
    return _booked_response(context.company.id, booked)
