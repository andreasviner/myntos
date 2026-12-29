"""Brokerage trade-history CSV preview and atomic VERD import routes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, UploadFile, status
from pydantic import BaseModel, Field

from myntos.api.deps import (
    KEY_PREVIEW,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.files import read_upload_capped
from myntos.core.error_messages_en import localize_list, localize_text
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.verdipapirer import csv_import

router = APIRouter(tags=["verdipapirer"])
_ZERO = Decimal("0.00")
_MAX_PG_INT32 = 2_147_483_647


# --- Schemas -----------------------------------------------------------------------


class PreviewNewSecurityResponse(BaseModel):
    key: str
    name: str
    isin: str | None
    country_code: str
    suggested_security_type: str
    suggested_account_code: str
    suggested_fritaksmetoden_eligible: bool
    row_count: int
    warning: str


class BrokerCsvPreviewRowResponse(BaseModel):
    row_index: int
    source_row_numbers: list[int]
    external_id: str | None
    raw_type: str
    event_kind: csv_import.CsvEventKind
    status: csv_import.CsvRowStatus
    event_date: date | None
    security_name: str
    isin: str | None
    matched_security_id: int | None
    matched_security_name: str | None
    will_create_security: bool
    suggested_security_type: str | None
    suggested_account_code: str | None
    suggested_country_code: str | None
    suggested_fritaksmetoden_eligible: bool | None
    quantity: Decimal
    price_per_unit: Decimal | None
    gross_amount: Decimal
    fee_amount: Decimal
    withholding_tax: Decimal
    net_amount: Decimal
    currency: str
    exchange_rate: Decimal | None
    combined_withholding_tax: bool
    already_imported: bool
    note: str | None
    skip_reason: str | None
    warnings: list[str]


class BrokerCsvPreviewResponse(BaseModel):
    company_id: int
    filename: str
    detected_broker: csv_import.BrokerDialect
    broker_label: str
    encoding: str
    delimiter: str
    default_cash_account_code: str
    total_raw_rows: int
    ready_count: int
    duplicate_count: int
    skipped_count: int
    needs_review_count: int
    warnings: list[str]
    new_securities: list[PreviewNewSecurityResponse]
    rows: list[BrokerCsvPreviewRowResponse]


class BrokerCsvImportRowPayload(BaseModel):
    row_index: int = Field(ge=1, le=_MAX_PG_INT32)
    event_kind: Literal["kjop", "salg", "utbytte"]
    event_date: date
    security_id: int | None = Field(default=None, ge=1, le=_MAX_PG_INT32)
    security_name: str | None = Field(default=None, max_length=255)
    isin: str | None = Field(default=None, max_length=32)
    security_type: str | None = Field(default=None, max_length=32)
    account_code: str | None = Field(default=None, max_length=32)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    fritaksmetoden_eligible: bool | None = None
    quantity: Decimal = Field(default=Decimal("0"), ge=0)
    gross_amount: Decimal = Field(ge=0)
    fee_amount: Decimal = Field(default=_ZERO, ge=0)
    withholding_tax: Decimal = Field(default=_ZERO, ge=0)
    income_account: str | None = Field(default=None, max_length=32)
    cost_method: Literal["fifo", "snitt"] | None = None
    external_id: str | None = Field(default=None, max_length=80)
    note: str | None = Field(default=None, max_length=500)
    include: bool = True


class BrokerCsvImportPayload(BaseModel):
    rows: list[BrokerCsvImportRowPayload] = Field(min_length=1, max_length=2000)
    cash_account_code: str | None = Field(default=None, max_length=32)
    create_missing_securities: bool = False
    cost_method: Literal["fifo", "snitt"] = "fifo"
    skip_duplicates: bool = True


class CreatedSecuritySummaryResponse(BaseModel):
    id: int
    name: str
    isin: str | None
    security_type: str
    account_code: str
    country_code: str
    fritaksmetoden_eligible: bool


class BrokerCsvImportedRowResponse(BaseModel):
    row_index: int
    event_kind: Literal["kjop", "salg", "utbytte"]
    event_date: date
    security_id: int
    security_name: str
    event_id: int
    voucher_id: int
    voucher_no: str
    gross_amount: Decimal
    fee_amount: Decimal
    withholding_tax: Decimal


class BrokerCsvImportResponse(BaseModel):
    company_id: int
    journal: str
    cash_account_code: str
    created_securities: list[CreatedSecuritySummaryResponse]
    imported_rows: list[BrokerCsvImportedRowResponse]
    imported_count: int
    skipped_duplicates: int
    skipped_excluded: int


# --- Routes ------------------------------------------------------------------------


@router.post(
    "/companies/{company_id}/verdipapirer/csv/forhandsvis",
    openapi_extra=KEY_PREVIEW,
)
async def preview_broker_csv(
    context: CurrentCompany,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
) -> BrokerCsvPreviewResponse:
    """Preview a brokerage trade-history CSV/TSV export (handelshistorikk) before booking.

    Stores and posts nothing. Parses Nordnet Norwegian/English exports (UTF-16
    LE/BE with BOM or UTF-8, tab- or semicolon-delimited) and generic Norwegian
    broker CSV files into normalized buy (``kjop``), sell (``salg``), and
    dividend (``utbytte``) rows using exact ``Decimal`` arithmetic.

    Key behaviours:
    - Automatically pairs separate ``UTBYTTE`` and ``UTENLANDSK KILDESKATT``
      rows on the same date and security into one dividend event carrying
      ``withholding_tax`` (and reads inline ``Kildeskatt`` columns on generic
      CSVs).
    - Marks bank deposits/withdrawals (``INNSKUDD`` / ``UTTAK``), cancelled
      trades, and unsupported cash rows as ``status="skipped"`` with guidance
      to post ``1920 <-> 1960`` transfers separately via
      ``POST /api/v1/companies/{company_id}/verdipapirer/overforing`` so bank
      transfers are never double-booked.
    - Matches each trade against the company's existing ``OwnedSecurity`` rows
      (by ISIN first, then normalized name). Unmatched holdings are surfaced in
      ``new_securities`` with safe statutory defaults (``fritaksmetoden_eligible``
      always defaults to ``false`` until explicitly confirmed) and review warnings.
    - Detects events already posted in ``VERD`` (by broker reference tag or
      ``(event_date, event_kind, security_id, quantity, net_amount)``) and
      marks them ``already_imported=true`` / ``status="duplicate"``.

    Refusals: 413 ``document_too_large`` (> 10 MB); 422
    ``invalid_owned_security`` (empty, binary/PDF/Excel, unreadable encoding,
    missing required headers, or > 10 000 rows); 403 ``permission_denied``.
    Needs ``ledger:write``; preview runs directly for keys with ``write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=csv_import.MAX_CSV_UPLOAD_BYTES)
    preview = await csv_import.preview_broker_csv(
        db,
        company=context.company,
        content=content,
        filename=filename or file.filename,
    )
    return BrokerCsvPreviewResponse(
        company_id=preview.company_id,
        filename=preview.filename,
        detected_broker=preview.detected_broker,
        broker_label=preview.broker_label,
        encoding=preview.encoding,
        delimiter=preview.delimiter,
        default_cash_account_code=preview.default_cash_account_code,
        total_raw_rows=preview.total_raw_rows,
        ready_count=preview.ready_count,
        duplicate_count=preview.duplicate_count,
        skipped_count=preview.skipped_count,
        needs_review_count=preview.needs_review_count,
        warnings=localize_list(preview.warnings),
        new_securities=[
            PreviewNewSecurityResponse(
                key=s.key,
                name=s.name,
                isin=s.isin,
                country_code=s.country_code,
                suggested_security_type=s.suggested_security_type,
                suggested_account_code=s.suggested_account_code,
                suggested_fritaksmetoden_eligible=s.suggested_fritaksmetoden_eligible,
                row_count=s.row_count,
                warning=localize_text(s.warning),
            )
            for s in preview.new_securities
        ],
        rows=[
            BrokerCsvPreviewRowResponse(
                row_index=r.row_index,
                source_row_numbers=list(r.source_row_numbers),
                external_id=r.external_id,
                raw_type=r.raw_type,
                event_kind=r.event_kind,
                status=r.status,
                event_date=r.event_date,
                security_name=r.security_name,
                isin=r.isin,
                matched_security_id=r.matched_security_id,
                matched_security_name=r.matched_security_name,
                will_create_security=r.will_create_security,
                suggested_security_type=r.suggested_security_type,
                suggested_account_code=r.suggested_account_code,
                suggested_country_code=r.suggested_country_code,
                suggested_fritaksmetoden_eligible=r.suggested_fritaksmetoden_eligible,
                quantity=r.quantity,
                price_per_unit=r.price_per_unit,
                gross_amount=r.gross_amount,
                fee_amount=r.fee_amount,
                withholding_tax=r.withholding_tax,
                net_amount=r.net_amount,
                currency=r.currency,
                exchange_rate=r.exchange_rate,
                combined_withholding_tax=r.combined_withholding_tax,
                already_imported=r.already_imported,
                note=r.note,
                skip_reason=localize_text(r.skip_reason) if r.skip_reason is not None else None,
                warnings=localize_list(r.warnings),
            )
            for r in preview.rows
        ],
    )


@router.post(
    "/companies/{company_id}/verdipapirer/csv/importer",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("importere verdipapirtransaksjoner fra CSV"),
)
async def import_broker_csv(
    payload: BrokerCsvImportPayload,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> BrokerCsvImportResponse:
    """Atomically book confirmed brokerage CSV trades and dividends into journal ``VERD``.

    Posts each included row in chronological order (purchases before same-day
    sales) through the company's standard ``VERD`` domain service so every
    entry honours kurtasje capitalization (regnskapsloven § 5-4 / skatteloven
    § 10-32), FIFO or weighted-average (``snitt``) cost basis (skatteloven
    § 10-36), brokerage cash account (``cash_account_code``, defaulting to the
    company's ``1960`` brokerage account or ``1920``), AS fritaksmetoden, and
    closed financial year / period locks.

    Unmatched securities are never created silently: pass
    ``create_missing_securities=true`` (with optional per-row ``security_type``,
    ``account_code``, ``country_code``, and ``fritaksmetoden_eligible``) after
    reviewing the preview, or link an existing ``security_id``. All rows are
    posted inside one savepoint: if any row fails validation, period locks, or
    insufficient holdings, no vouchers or securities are committed.

    When ``skip_duplicates=true`` (default), rows matching an already-posted
    unreversed ``VERD`` event (by ``external_id`` tag or date/type/security/
    quantity/net-amount tuple) are skipped idempotently.

    Refusals: 404 ``owned_security_not_found`` or ``account_not_found``; 409
    ``inactive_account``, ``period_locked``, or ``closed_financial_year``; 422
    ``invalid_owned_security``; 403 ``missing_scope`` / ``permission_denied``.
    Needs ``ledger:write``; a key needs ``post``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await csv_import.import_broker_csv(
        db,
        company=context.company,
        rows=[
            csv_import.BrokerCsvImportRowInput(
                row_index=row.row_index,
                event_kind=row.event_kind,
                event_date=row.event_date,
                security_id=row.security_id,
                security_name=row.security_name,
                isin=row.isin,
                security_type=row.security_type,
                account_code=row.account_code,
                country_code=row.country_code,
                fritaksmetoden_eligible=row.fritaksmetoden_eligible,
                quantity=row.quantity,
                gross_amount=row.gross_amount,
                fee_amount=row.fee_amount,
                withholding_tax=row.withholding_tax,
                income_account=row.income_account,
                cost_method=row.cost_method,
                external_id=row.external_id,
                note=row.note,
                include=row.include,
            )
            for row in payload.rows
        ],
        cash_account_code=payload.cash_account_code,
        create_missing_securities=payload.create_missing_securities,
        cost_method=payload.cost_method,
        skip_duplicates=payload.skip_duplicates,
        created_by_user_id=user.id,
    )
    return BrokerCsvImportResponse(
        company_id=result.company_id,
        journal=result.journal,
        cash_account_code=result.cash_account_code,
        created_securities=[
            CreatedSecuritySummaryResponse(
                id=sec.id,
                name=sec.name,
                isin=sec.isin,
                security_type=sec.security_type,
                account_code=sec.account_code,
                country_code=sec.country_code,
                fritaksmetoden_eligible=sec.fritaksmetoden_eligible,
            )
            for sec in result.created_securities
        ],
        imported_rows=[
            BrokerCsvImportedRowResponse(
                row_index=item.row_index,
                event_kind=item.event_kind,
                event_date=item.event_date,
                security_id=item.security_id,
                security_name=item.security_name,
                event_id=item.event_id,
                voucher_id=item.voucher_id,
                voucher_no=item.voucher_no,
                gross_amount=item.gross_amount,
                fee_amount=item.fee_amount,
                withholding_tax=item.withholding_tax,
            )
            for item in result.imported_rows
        ],
        imported_count=len(result.imported_rows),
        skipped_duplicates=result.skipped_duplicates,
        skipped_excluded=result.skipped_excluded,
    )
