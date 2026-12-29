"""Migration tools, bilag ZIP import, and plain-language spreadsheet import routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, File, Query, Response, UploadFile

from myntos.api.deps import (
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    key_post,
    key_write,
)
from myntos.api.files import file_response, read_upload_capped
from myntos.api.v1.skatt_ekstra._auth_guards import make_post_io_company_verifier
from myntos.api.v1.skatt_ekstra.schemas import (
    BilagZipImportResponse,
    BilagZipItemResponse,
    BulkCsvImportResponse,
    CsvRowOutcomeResponse,
    ExpenseSpreadsheetImportResponse,
    ImportedExpenseRowResponse,
    ImportedSalesInvoiceResponse,
    InvoiceStartNumberRequest,
    InvoiceStartNumberResponse,
    SalesInvoiceSpreadsheetImportResponse,
)
from myntos.core.clock import oslo_today as _today
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.models import PartyType
from myntos.domain.skatt_ekstra import migrering, regneark_import
from myntos.domain.skatt_ekstra.errors import InvalidMigrationDataError

router = APIRouter(tags=["utvidet"])


def _csv_import_response(
    company_id: int, result: migrering.BulkCsvImportResult
) -> BulkCsvImportResponse:
    return BulkCsvImportResponse(
        company_id=company_id,
        dry_run=result.dry_run,
        total_rows=result.total_rows,
        valid_rows=result.valid_rows,
        created_count=result.created_count,
        skipped_count=result.skipped_count,
        error_count=result.error_count,
        rows=[
            CsvRowOutcomeResponse(
                row_number=r.row_number,
                identifier=r.identifier,
                name=r.name,
                status=r.status,
                message=r.message,
                created_id=r.created_id,
            )
            for r in result.rows
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/produkter-csv",
    summary="Bulk import products from CSV",
    openapi_extra=key_write("importere produkter fra CSV"),
)
async def import_products_csv(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    db: DbSession,
    dry_run: Annotated[bool, Query()] = False,
) -> BulkCsvImportResponse:
    """Bulk import products into the company's product catalogue from CSV or Excel (``.xlsx``).

    Supports CSV (UTF-8 BOM / Windows-1252, automatic ``;`` / ``\\t`` / ``,``
    delimiter detection) and Excel ``.xlsx`` exports from Tripletex, Fiken,
    PowerOffice Go, Conta, Visma, Uni/DNB/SB1, Xero, and QuickBooks, with
    Norwegian decimal formatting (``1 250,50``) and percentage VAT aliases
    (``25%`` -> code ``3``). Pass ``dry_run=true`` to validate and preview rows
    without creating any products.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await read_upload_capped(file, max_bytes=regneark_import.MAX_SPREADSHEET_BYTES)
    if len(raw) > regneark_import.MAX_SPREADSHEET_BYTES:
        raise InvalidMigrationDataError("Filen er for stor (maks 5 MB)")
    result = await migrering.import_products_csv(
        db, company=context.company, raw_bytes=raw, dry_run=dry_run
    )
    return _csv_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/utvidet/migrering/parter-csv",
    summary="Bulk import customers and suppliers from CSV",
    openapi_extra=key_write("importere kunder og leverandører fra CSV"),
)
async def import_parties_csv(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    db: DbSession,
    default_type: Annotated[Literal["kunde", "leverandor"], Query()] = "kunde",
    dry_run: Annotated[bool, Query()] = False,
) -> BulkCsvImportResponse:
    """Bulk import customers/suppliers from CSV or Excel (``.xlsx``) with orgnr validation.

    Supports CSV (UTF-8 BOM / Windows-1252, ``;`` / ``\\t`` / ``,``) and Excel
    ``.xlsx`` contact lists from Tripletex, Fiken, PowerOffice Go, Conta,
    Visma, Uni/DNB/SB1, Xero, and QuickBooks. Automatically detects customer vs
    supplier from a ``type`` column or unambiguous ``kundenr``/``leverandornr``
    headers (falling back to ``default_type``). Pass ``dry_run=true`` to
    preview validation results without writing anything.

    Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await read_upload_capped(file, max_bytes=regneark_import.MAX_SPREADSHEET_BYTES)
    if len(raw) > regneark_import.MAX_SPREADSHEET_BYTES:
        raise InvalidMigrationDataError("Filen er for stor (maks 5 MB)")
    result = await migrering.import_parties_csv(
        db,
        company=context.company,
        raw_bytes=raw,
        default_party_type=PartyType(default_type),
        dry_run=dry_run,
    )
    return _csv_import_response(context.company.id, result)


@router.post(
    "/companies/{company_id}/utvidet/migrering/faktura-startnummer",
    summary="Advance sales invoice series start number",
    openapi_extra=key_post("sette startnummer for fakturaserien"),
)
async def set_invoice_start_number(
    payload: InvoiceStartNumberRequest,
    context: CurrentCompany,
    db: DbSession,
) -> InvoiceStartNumberResponse:
    """Advance the company's sales invoice number series to continue from another system.

    Updates ``sales_document_series.next_number`` so the next issued sales
    invoice receives ``start_number``. Enforces bokføringsforskriften § 5-1-3 by
    refusing any value that would move backwards below the current series counter
    or at/below an already-issued invoice number.

    Refusals: 409 ``invoice_start_number_conflict`` when moving backwards;
    422 ``invalid_migration_data``. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    result = await migrering.set_invoice_start_number(
        db, company=context.company, start_number=payload.start_number
    )
    return InvoiceStartNumberResponse(
        company_id=context.company.id,
        previous_next_number=result.previous_next_number,
        next_number=result.next_number,
        highest_issued_number=result.highest_issued_number,
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/bilag-zip",
    summary="Import and match voucher attachments from a ZIP archive",
    openapi_extra=key_post("importere og matche bilagsvedlegg fra ZIP"),
)
async def import_bilag_zip(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    software: Annotated[str | None, Query(max_length=120)] = None,
    dry_run: Annotated[bool, Query()] = False,
) -> BilagZipImportResponse:
    """Unpack a generic ZIP archive of PDFs, images, and EHF XML and match to posted vouchers.

    Designed for bilag exports from Fiken (including ``bilag/<year>/<nr>-...``
    paths and ``ehf/inn/*.xml``), PowerOffice Go, Conta, Visma eAccounting,
    Tripletex (including ``Bilag-240-2026.pdf`` and date-split vouchers), DNB,
    SpareBank 1, and Uni Economy. Inspects real file magic bytes (PDF, PNG,
    JPEG, WebP, GIF, HEIC, plus DTD-safe EHF/UBL XML), strips calendar dates so
    dates are never misread as voucher numbers, attaches matched PDFs/images to
    their posted vouchers in the append-only bilag archive (even if the same
    bytes were already archived without a voucher link during SAF-T import),
    and stores unmatched files and original EHF XML documents safely in the
    company's append-only imported document archive so nothing is lost or
    mis-attached. Pass ``dry_run=true`` to inspect matches first.

    Refusals: 422 ``invalid_migration_data`` for invalid ZIP archives or safety
    limit breaches. Requires ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await read_upload_capped(file, max_bytes=migrering.MAX_ZIP_TOTAL_BYTES)
    if len(raw) > migrering.MAX_ZIP_TOTAL_BYTES:
        raise InvalidMigrationDataError("ZIP-filen er for stor (maks 100 MB)")
    export_name = (file.filename or "bilag-eksport.zip").strip() or "bilag-eksport.zip"
    result = await migrering.import_bilag_zip(
        db,
        storage,
        company=context.company,
        raw_zip=raw,
        export_name=export_name,
        software=software,
        dry_run=dry_run,
        uploaded_by_user_id=user.id,
        post_io_verify=make_post_io_company_verifier(
            context, user, permission=Permission.LEDGER_WRITE
        ),
    )
    return BilagZipImportResponse(
        company_id=context.company.id,
        export_name=result.export_name,
        dry_run=result.dry_run,
        total_files=result.total_files,
        matched_count=result.matched_count,
        archived_unmatched_count=result.archived_unmatched_count,
        skipped_count=result.skipped_count,
        items=[
            BilagZipItemResponse(
                path=item.path,
                filename=item.filename,
                content_type=item.content_type,
                byte_size=item.byte_size,
                status=item.status,
                message=item.message,
                matched_voucher_id=item.matched_voucher_id,
                matched_voucher_no=item.matched_voucher_no,
                attachment_id=item.attachment_id,
                imported_document_id=item.imported_document_id,
            )
            for item in result.items
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/fakturaer-csv",
    summary="Import sales invoices from CSV or Excel (.xlsx)",
    openapi_extra=key_post("importere salgsfakturaer fra CSV eller Excel"),
)
async def import_sales_invoices_spreadsheet(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    mode: Annotated[Literal["utkast", "utstedt"], Query()] = "utkast",
    create_missing_parties: Annotated[bool, Query()] = True,
    register_payments: Annotated[bool, Query()] = False,
    dry_run: Annotated[bool, Query()] = False,
) -> SalesInvoiceSpreadsheetImportResponse:
    """Import plain-language sales invoices from CSV or Excel (``.xlsx``).

    Accepts single-row-per-invoice or multi-row-per-invoice sheets (rows with
    the same ``fakturanr`` / ``invoice_no`` / ``referanse`` are grouped onto one
    invoice). Supports UTF-8 BOM and Windows-1252 CSV (auto-detecting ``;``,
    ``\\t``, or ``,``) as well as Excel ``.xlsx`` files up to 5 MB / 500 rows.
    Accepts either net unit price (``enhetspris`` / ``netto``) or gross amount
    incl. VAT (``belop`` / ``belop_inkl_mva``), deriving exact ``Decimal`` net
    prices so net + VAT equals gross to the øre. Non-VAT-registered companies
    automatically receive SAF-T VAT code ``0``.

    - ``mode="utkast"`` (default, reversible): creates editable draft invoices
      visible under ``/faktura/``.
    - ``mode="utstedt"`` (posts immutable vouchers): creates and immediately
      issues § 5-1-compliant invoices with gapless numbering, PDF archive, and
      ledger postings (``1500`` / ``3000`` / ``2700``). When
      ``register_payments=true`` and a row has ``betalt_dato`` / ``paid_date``,
      also books the customer payment receipt.
    - ``dry_run=true`` validates every invoice, computes exact totals, and shows
      customer matching without writing anything to the database.

    Each invoice runs in its own savepoint so one invalid row does not block
    valid invoices. Refusals: 403 when lacking ``ledger:write``; 404 for foreign
    companies; 422 ``invalid_migration_data`` if the file is empty, malformed,
    or exceeds size/row limits.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await read_upload_capped(file, max_bytes=regneark_import.MAX_SPREADSHEET_BYTES)
    result = await regneark_import.import_sales_invoices_spreadsheet(
        db,
        storage,
        company=context.company,
        raw_bytes=raw,
        mode=mode,
        create_missing_parties=create_missing_parties,
        register_payments=register_payments,
        dry_run=dry_run,
        created_by_user_id=user.id,
        today=_today(),
        post_io_verify=make_post_io_company_verifier(
            context, user, permission=Permission.LEDGER_WRITE
        ),
    )
    return SalesInvoiceSpreadsheetImportResponse(
        company_id=context.company.id,
        dry_run=result.dry_run,
        mode=result.mode,
        total_rows=result.total_rows,
        total_invoices=result.total_invoices,
        valid_count=result.valid_count,
        created_count=result.created_count,
        issued_count=result.issued_count,
        payments_recorded_count=result.payments_recorded_count,
        error_count=result.error_count,
        total_net=result.total_net,
        total_vat=result.total_vat,
        total_gross=result.total_gross,
        invoices=[
            ImportedSalesInvoiceResponse(
                row_numbers=list(inv.row_numbers),
                invoice_ref=inv.invoice_ref,
                customer_name=inv.customer_name,
                customer_orgnr=inv.customer_orgnr,
                party_action=inv.party_action,
                invoice_date=inv.invoice_date,
                due_date=inv.due_date,
                currency=inv.currency,
                line_count=inv.line_count,
                net_total=inv.net_total,
                vat_total=inv.vat_total,
                gross_total=inv.gross_total,
                paid_date=inv.paid_date,
                status=inv.status,
                message=inv.message,
                document_id=inv.document_id,
                document_number=inv.document_number,
                payment_voucher_id=inv.payment_voucher_id,
                payment_voucher_no=inv.payment_voucher_no,
            )
            for inv in result.invoices
        ],
    )


@router.post(
    "/companies/{company_id}/utvidet/migrering/utgifter-csv",
    summary="Import expenses and supplier bills from CSV or Excel (.xlsx)",
    openapi_extra=key_post("importere utgifter og leverandørfakturaer fra CSV eller Excel"),
)
async def import_expenses_spreadsheet(
    file: Annotated[UploadFile, File(...)],
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    default_status: Annotated[Literal["betalt", "ubetalt"], Query()] = "betalt",
    default_category: Annotated[str | None, Query(max_length=64)] = None,
    create_missing_parties: Annotated[bool, Query()] = True,
    dry_run: Annotated[bool, Query()] = False,
) -> ExpenseSpreadsheetImportResponse:
    """Import plain-language expenses and unpaid supplier bills from CSV or Excel (``.xlsx``).

    Designed for spreadsheets without double-entry debit/credit columns. Resolves
    Norwegian and English category names (such as «Programvare», «Kontorrekvisita»,
    «Husleie», «Reise», «Markedsføring») or 4-digit NS 4102 account numbers onto
    Myntos cash-flow categories, respecting the company's VAT registration status
    on each expense date.

    - Paid rows (``status=betalt`` / ``ja`` / ``yes`` or ``default_status="betalt"``)
      book directly via bank (``1920``) or cash (``1900`` when ``betalt_via=kontant``).
    - Unpaid rows (``status=ubetalt`` / ``nei`` / ``no`` or ``default_status="ubetalt"``)
      register an unpaid supplier invoice on ``2400`` (leverandørgjeld), ready to
      be paid and reconciled under ``/leverandorfaktura/``.
    - ``dry_run=true`` previews resolved category, account number, VAT code,
      exact net/VAT/gross split, supplier match, and any per-row errors without
      writing anything.

    Each row runs inside its own savepoint so a closed financial year or invalid
    row does not block valid rows. Refusals: 403 when lacking ``ledger:write``;
    404 for foreign companies; 422 ``invalid_migration_data`` for empty,
    malformed, oversized (> 5 MB / > 500 rows) files or invalid ``default_category``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    raw = await read_upload_capped(file, max_bytes=regneark_import.MAX_SPREADSHEET_BYTES)
    result = await regneark_import.import_expenses_spreadsheet(
        db,
        company=context.company,
        raw_bytes=raw,
        default_status=default_status,
        default_category=default_category,
        create_missing_parties=create_missing_parties,
        dry_run=dry_run,
        created_by_user_id=user.id,
        post_io_verify=make_post_io_company_verifier(
            context, user, permission=Permission.LEDGER_WRITE
        ),
    )
    return ExpenseSpreadsheetImportResponse(
        company_id=context.company.id,
        dry_run=result.dry_run,
        default_status=result.default_status,
        total_rows=result.total_rows,
        valid_count=result.valid_count,
        booked_paid_count=result.booked_paid_count,
        registered_unpaid_count=result.registered_unpaid_count,
        error_count=result.error_count,
        total_net=result.total_net,
        total_vat=result.total_vat,
        total_gross=result.total_gross,
        rows=[
            ImportedExpenseRowResponse(
                row_number=r.row_number,
                expense_date=r.expense_date,
                due_date=r.due_date,
                invoice_number=r.invoice_number,
                supplier_name=r.supplier_name,
                party_action=r.party_action,
                description=r.description,
                category_code=r.category_code,
                category_label=r.category_label,
                account_number=r.account_number,
                tax_code=r.tax_code,
                currency=r.currency,
                net_amount=r.net_amount,
                vat_amount=r.vat_amount,
                gross_amount=r.gross_amount,
                payment_mode=r.payment_mode,
                status=r.status,
                message=r.message,
                voucher_id=r.voucher_id,
                voucher_no=r.voucher_no,
                supplier_invoice_id=r.supplier_invoice_id,
            )
            for r in result.rows
        ],
    )


@router.get(
    "/companies/{company_id}/utvidet/migrering/mal/fakturaer.csv",
    summary="Download CSV template for sales invoice import",
    openapi_extra=KEY_READ,
)
async def download_sales_invoices_template_csv(
    context: CurrentCompany,
) -> Response:
    """Download a UTF-8 BOM semicolon CSV template for importing sales invoices.

    Includes Norwegian column headers and two ready-to-edit example rows using
    either ``25%`` or ``0%`` VAT depending on the company's MVA registration
    status. Open directly in Excel, Numbers, or Google Sheets.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    content = regneark_import.sales_invoices_template_csv(
        vat_registered=context.company.vat_registered,
        year=_today().year,
    )
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename="myntos-mal-salgsfakturaer.csv",
        fallback="myntos-mal-salgsfakturaer.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )


@router.get(
    "/companies/{company_id}/utvidet/migrering/mal/utgifter.csv",
    summary="Download CSV template for expenses and supplier bills import",
    openapi_extra=KEY_READ,
)
async def download_expenses_template_csv(
    context: CurrentCompany,
) -> Response:
    """Download a UTF-8 BOM semicolon CSV template for importing expenses and supplier bills.

    Includes Norwegian column headers and two example rows (one already paid
    expense and one unpaid supplier bill on ``2400``), adapted to the company's
    MVA registration status. Open directly in Excel, Numbers, or Google Sheets.

    Requires ``ledger:read``.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    content = regneark_import.expenses_template_csv(
        vat_registered=context.company.vat_registered,
        year=_today().year,
    )
    return file_response(
        content,
        media_type="text/csv; charset=utf-8",
        filename="myntos-mal-utgifter.csv",
        fallback="myntos-mal-utgifter.csv",
        extra_headers={"Cache-Control": "private, no-store"},
    )
