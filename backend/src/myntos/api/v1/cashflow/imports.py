"""Bulk Excel (.xlsx) and CSV cash-flow template, preview, and import routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, File, Query, Request, Response, UploadFile

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    key_post,
)
from myntos.api.files import file_response, read_upload_capped
from myntos.core.i18n import current_language
from myntos.db.session import release_db_before_io
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger import cashflow_import
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.notifications import mva_threshold as mva_threshold_notifications
from myntos.domain.webhooks import service as webhook_service

from .helpers import _cashflow_import_response, _oslo_today, _row_inputs
from .schemas import CashFlowImportResponse, CashFlowImportRowsRequest

router = APIRouter(tags=["kontantstrøm"])


@router.get(
    "/companies/{company_id}/cashflow/import/mal.xlsx",
    summary="Download Excel (.xlsx) import template for In and out",
    openapi_extra=KEY_READ,
)
async def download_import_template_xlsx(
    context: CurrentCompany,
    db: DbSession,
    lang: Annotated[Literal["nb", "en"] | None, Query()] = None,
) -> Response:
    """Download a company-tailored Excel (``.xlsx``) template for bulk In-and-out import.

    Builds a three-sheet workbook adapted to this company's active cash-flow
    categories (including farming add-on categories when enabled), VAT
    registration status, and requested language (``nb`` Norwegian Bokmål or
    ``en`` English; defaults to the request's active language from
    ``Accept-Language`` / ``X-Myntos-Language`` / user preferences):

    - Sheet 1 (**Inn og ut** / **In and out**): frozen styled headers in row 3,
      instructions warning not to rename or reorder columns, two ready-to-edit
      example rows, and Excel dropdown lists for direction, category, VAT code,
      and payment method.
    - Sheet 2 (**Kategorier** / **Categories**): every active category available
      in these books with its code, NS 4102 account, default VAT code, and note.
    - Sheet 3 (**MVA-koder** / **VAT codes**): every SAF-T VAT code this company
      may use today.

    Requires ``ledger:read``. Refusals: 403 ``permission_denied`` for roles
    without books access (such as ``ansatt``); 404 for foreign companies.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    resolved_lang = lang or current_language()
    content = await cashflow_import.build_cashflow_template_xlsx(
        db,
        company=context.company,
        lang=resolved_lang,
        today=_oslo_today(),
    )
    filename = cashflow_import.template_filename(resolved_lang)
    return file_response(
        content,
        media_type=cashflow_import.XLSX_MEDIA_TYPE,
        filename=filename,
        fallback=filename,
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.post(
    "/companies/{company_id}/cashflow/import/kontroll",
    summary="Preview bulk In-and-out Excel or CSV import without posting",
    openapi_extra=KEY_PREVIEW,
)
async def preview_cashflow_import(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    db: DbSession,
    create_missing_parties: Annotated[bool, Query()] = True,
) -> CashFlowImportResponse:
    """Validate and preview an uploaded Excel (``.xlsx``) or CSV file of payments.

    Stores and posts nothing. Parses both money in (``inn``) and money out
    (``ut``) rows using the downloadable template columns (or compatible
    Norwegian/English headers), resolves each row's category, NS 4102 account,
    SAF-T VAT code, exact ``Decimal`` net/VAT/gross split, counterparty match,
    period locks, closed years, and possible duplicates against already-booked
    vouchers. Always call this before ``POST /api/v1/companies/{company_id}/cashflow/import``
    and show the person the summary and any row errors or duplicate warnings.

    Requires ``ledger:write`` (role Medlem or above). Refusals: 403
    ``permission_denied`` for Leser; 404 for foreign companies; 422
    ``invalid_cash_flow_import`` if the file is empty, unreadable, missing
    column headers, over 5 MB, or over 500 rows.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    raw = await read_upload_capped(file, max_bytes=cashflow_import.MAX_IMPORT_BYTES)
    result = await cashflow_import.import_cashflow_spreadsheet(
        db,
        company=context.company,
        raw_bytes=raw,
        create_missing_parties=create_missing_parties,
        dry_run=True,
        today=_oslo_today(),
    )
    return _cashflow_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/cashflow/import",
    summary="Post payments in and out in bulk from Excel (.xlsx) or CSV",
    openapi_extra=key_post("importere betalinger fra Excel eller CSV"),
)
async def import_cashflow_entries(
    file: Annotated[UploadFile, File(...)],
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    create_missing_parties: Annotated[bool, Query()] = True,
) -> CashFlowImportResponse:
    """Post validated payments in and out from an uploaded Excel (``.xlsx``) or CSV file.

    Every valid row is posted immediately as an immutable voucher via the same
    double-entry rules as ``POST /api/v1/companies/{company_id}/cashflow``
    (exact ``Decimal`` amounts, per-date VAT registration checks, period locks,
    gapless voucher numbering). Each row runs inside its own savepoint so an
    invalid row never rolls back valid rows. Preview first with
    ``POST /api/v1/companies/{company_id}/cashflow/import/kontroll`` and wait
    for the person's confirmation: posted vouchers cannot be deleted under
    bokføringsloven (only reversed or corrected), and receipts (bilag) should be
    attached afterwards for rows where ``requires_bilag`` is true.

    Requires ``ledger:write`` (role Medlem or above) and, for an API key, the
    ``post`` scope (may answer 202 ``approval_pending``). Refusals: 403
    ``permission_denied`` or ``missing_scope``; 404 for foreign companies; 422
    ``invalid_cash_flow_import`` if the file is empty, unreadable, missing
    column headers, over 5 MB, or over 500 rows.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    raw = await read_upload_capped(file, max_bytes=cashflow_import.MAX_IMPORT_BYTES)
    result = await cashflow_import.import_cashflow_spreadsheet(
        db,
        company=context.company,
        raw_bytes=raw,
        create_missing_parties=create_missing_parties,
        dry_run=False,
        created_by_user_id=user.id,
        today=_oslo_today(),
    )
    has_incoming_booking = False
    for row in result.rows:
        if row.voucher_id is not None:
            if row.direction is CashFlowDirection.INN:
                has_incoming_booking = True
            await webhook_service.schedule_event(
                db,
                request,
                background,
                company_id=context.company.id,
                event_type="bilag.bokfort",
                resource_type="voucher",
                resource_id=row.voucher_id,
            )
    if has_incoming_booking:
        await mva_threshold_notifications.schedule_mva_threshold_push(
            db, request, background, company=context.company
        )
    return _cashflow_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/cashflow/import/rader/kontroll",
    summary="Validate and preview reviewed or adjusted bulk payment rows",
    openapi_extra=KEY_PREVIEW,
)
async def preview_cashflow_import_rows(
    payload: CashFlowImportRowsRequest,
    context: CurrentCompany,
    db: DbSession,
) -> CashFlowImportResponse:
    """Validate and preview a structured JSON list of reviewed/adjusted payment rows.

    Used after ``POST /api/v1/companies/{company_id}/cashflow/import/kontroll``
    when the user adjusts dates, categories, amounts, VAT codes, explicit
    partial VAT amounts (for mixed-VAT bills such as mobile phone invoices),
    counterparties, or payment methods (``bank``, ``kredittkort``, ``kontant``)
    before booking. Stores and posts nothing (``KEY_PREVIEW``).

    Requires ``ledger:write`` (role Medlem or above). Refusals: 403
    ``permission_denied`` for Leser; 404 for foreign companies; 422
    ``invalid_cash_flow_import`` if the row list is empty or exceeds 500 rows.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await cashflow_import.import_cashflow_rows(
        db,
        company=context.company,
        rows=_row_inputs(payload),
        create_missing_parties=payload.create_missing_parties,
        dry_run=True,
        today=_oslo_today(),
    )
    return _cashflow_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/cashflow/import/rader",
    summary="Post reviewed or adjusted bulk payment rows",
    openapi_extra=key_post("importere gjennomgåtte betalinger"),
)
async def import_cashflow_reviewed_rows(
    payload: CashFlowImportRowsRequest,
    request: Request,
    background: BackgroundTasks,
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
) -> CashFlowImportResponse:
    """Post a reviewed/adjusted JSON batch of payments in and out.

    Runs the exact same Norwegian bookkeeping rules, exact ``Decimal`` VAT
    splitting (when ``explicit_vat_amount`` differs from calculated full VAT
    due to mixed VAT, invoice rounding, or VAT-free deductions), credit
    card liability posting (``kredittkort`` -> ``2385``), period locks, and
    per-row savepoints as ``POST /api/v1/companies/{company_id}/cashflow/import``.
    Always preview first with
    ``POST /api/v1/companies/{company_id}/cashflow/import/rader/kontroll`` and
    wait for confirmation before posting.

    Requires ``ledger:write`` (role Medlem or above) and, for an API key, the
    ``post`` scope (may answer 202 ``approval_pending``). Refusals: 403
    ``permission_denied`` or ``missing_scope``; 404 for foreign companies; 422
    ``invalid_cash_flow_import`` if the row list is empty or exceeds 500 rows.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await cashflow_import.import_cashflow_rows(
        db,
        company=context.company,
        rows=_row_inputs(payload),
        create_missing_parties=payload.create_missing_parties,
        dry_run=False,
        created_by_user_id=user.id,
        today=_oslo_today(),
    )
    has_incoming_booking = False
    for row in result.rows:
        if row.voucher_id is not None:
            if row.direction is CashFlowDirection.INN:
                has_incoming_booking = True
            await webhook_service.schedule_event(
                db,
                request,
                background,
                company_id=context.company.id,
                event_type="bilag.bokfort",
                resource_type="voucher",
                resource_id=row.voucher_id,
            )
    if has_incoming_booking:
        await mva_threshold_notifications.schedule_mva_threshold_push(
            db, request, background, company=context.company
        )
    return _cashflow_import_response(context.company.id, result)
