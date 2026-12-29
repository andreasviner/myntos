"""Bank statement upload (camt.053 and CSV), listing, and archival download routes."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile, status

from myntos.api.deps import (
    KEY_PREVIEW,
    KEY_READ,
    CurrentCompany,
    CurrentUser,
    DbSession,
    Storage,
    can_see_psd2,
    key_post,
)
from myntos.api.files import file_response, read_upload_capped
from myntos.api.v1.bank.helpers import (
    _mapping_response,
    _parse_csv_mapping_json,
    _statement_response,
)
from myntos.api.v1.bank.schemas import (
    CsvPreviewLineResponse,
    CsvPreviewResponse,
    ImportResponse,
    StatementResponse,
)
from myntos.core.error_messages_en import localize_text
from myntos.db.session import release_db_before_io
from myntos.domain.bank import service as bank_service
from myntos.domain.bank.service._common import _MAX_PG_INT32
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.identity.access import Permission, require_permission
from myntos.integrations import open_banking

router = APIRouter(tags=["bank"])

_EXTENSIONS_BY_MEDIA_TYPE = {
    "text/csv": "csv",
    "application/pdf": "pdf",
    "application/json": "json",
}


@router.post(
    "/companies/{company_id}/bank/kontoutskrifter",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("importere en kontoutskrift"),
)
async def import_statement(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
) -> ImportResponse:
    """Import a camt.053 file.

    Idempotent. The same file twice is answered with the first import; a file
    whose period overlaps one already imported adds only the lines that are new.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    result = await bank_service.import_statement_file(
        db,
        storage,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        uploaded_by_user_id=user.id,
    )
    return ImportResponse(
        statements=[_statement_response(s) for s in result.statements],
        already_imported=result.already_imported,
        skipped_unbooked=result.skipped_unbooked,
    )


@router.post(
    "/companies/{company_id}/bank/kontoutskrifter/forhandsvis-csv",
    openapi_extra=KEY_PREVIEW,
)
async def preview_csv_statement(
    context: CurrentCompany,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
    bank_account_id: Annotated[int | None, Form()] = None,
    mapping_json: Annotated[str | None, Form()] = None,
    skip_existing_matches: Annotated[bool, Form()] = True,
    exchange_rate: Annotated[Decimal | None, Form()] = None,
) -> CsvPreviewResponse:
    """Preview a bank CSV export (kontoutskrift i CSV-format) before importing it.

    Stores nothing and writes nothing to the database or archive. Auto-detects
    Norwegian and international bank CSV dialects (DNB, SpareBank 1, Nordea,
    Sbanken, Handelsbanken, Folio, Danske Bank, Bulder, Revolut, Wise, and
    generic CSV), checks for duplicate or overlapping lines already imported
    (including from ``camt.053`` or PSD2 sync), and verifies running balances
    when a ``Saldo`` column is present.

    Pass optional ``bank_account_id`` (a registered account on this company),
    ``mapping_json`` (JSON object overriding detected columns, delimiter, sign
    inversion, or header row offset), ``skip_existing_matches`` (default
    ``true`` to skip lines matching an existing line's date, direction, and
    amount across different import sources), or ``exchange_rate`` for foreign
    currencies.

    Refusals: 422 ``invalid_bank_statement`` (unreadable CSV, binary/PDF/Excel/XML
    file, invalid date or amount, missing required columns); 422
    ``unsupported_statement_currency``; 422 ``unknown_statement_account``; 409
    ``bank_statement_conflict``; 413 ``document_too_large``. Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    mapping = _parse_csv_mapping_json(mapping_json)
    preview = await bank_service.preview_statement_csv(
        db,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        bank_account_id=bank_account_id,
        mapping=mapping,
        skip_existing_matches=skip_existing_matches,
        exchange_rate=exchange_rate,
    )
    return CsvPreviewResponse(
        company_id=context.company.id,
        filename=preview.filename,
        detected_bank=preview.detected_bank,
        delimiter=preview.delimiter,
        encoding=preview.encoding,
        headers=list(preview.headers),
        mapping=_mapping_response(preview.mapping),
        detected_account_number=preview.detected_account_number,
        suggested_bank_account_id=preview.suggested_bank_account_id,
        from_date=preview.from_date,
        to_date=preview.to_date,
        currency=preview.currency,
        total_rows=preview.total_rows,
        new_rows=preview.new_rows,
        known_rows=preview.known_rows,
        overlap_skipped_rows=preview.overlap_skipped_rows,
        existing_in_period_rows=preview.existing_in_period_rows,
        skipped_unbooked=preview.skipped_unbooked,
        opening_balance=preview.opening_balance,
        closing_balance=preview.closing_balance,
        has_verified_balance=preview.has_verified_balance,
        already_imported=preview.already_imported,
        warnings=[localize_text(w) for w in preview.warnings],
        sample_lines=[
            CsvPreviewLineResponse(
                booking_date=line.booking_date,
                value_date=line.value_date,
                direction=line.direction,
                amount=line.amount,
                currency=line.currency,
                original_currency=line.original_currency,
                original_amount=line.original_amount,
                counterparty_name=line.counterparty_name,
                remittance=line.remittance,
                kid=line.kid,
                bank_reference=line.bank_reference,
                additional_info=line.additional_info,
                status=line.status,
            )
            for line in preview.sample_lines
        ],
    )


@router.post(
    "/companies/{company_id}/bank/kontoutskrifter/csv",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("importere en kontoutskrift fra CSV"),
)
async def import_csv_statement(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    bank_account_id: Annotated[int, Form()],
    filename: Annotated[str | None, Form()] = None,
    mapping_json: Annotated[str | None, Form()] = None,
    skip_existing_matches: Annotated[bool, Form()] = True,
    exchange_rate: Annotated[Decimal | None, Form()] = None,
) -> ImportResponse:
    """Import a bank CSV export (kontoutskrift i CSV-format) for one registered bank account.

    Always preview first with ``POST …/bank/kontoutskrifter/forhandsvis-csv`` and
    confirm the target ``bank_account_id`` with the user: CSV files rarely carry
    an account number, and archiving a statement is permanent under
    bokføringsloven (no delete path). Idempotent on file SHA-256 and
    deduplicated against existing bank lines (including cross-source overlap
    matching when ``skip_existing_matches`` is ``true``).

    When the CSV contains a verified running ``Saldo`` column,
    ``has_verified_balance`` is ``true`` and ``opening_balance`` /
    ``closing_balance`` participate in ``/avstemming/``. Without a verified
    balance column, ``has_verified_balance`` is ``false`` so ``/avstemming/``
    never compares ledger ``1920`` against a placeholder zero balance.

    Refusals: 422 ``invalid_bank_statement``; 422 ``unknown_statement_account``
    (``bank_account_id`` not registered on this company); 422
    ``unsupported_statement_currency``; 409 ``bank_statement_conflict``; 413
    ``document_too_large``. Needs ``ledger:write`` and ``post`` key scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    mapping = _parse_csv_mapping_json(mapping_json)
    result = await bank_service.import_statement_csv(
        db,
        storage,
        company=context.company,
        content=content,
        filename=filename or file.filename,
        bank_account_id=bank_account_id,
        uploaded_by_user_id=user.id,
        mapping=mapping,
        skip_existing_matches=skip_existing_matches,
        exchange_rate=exchange_rate,
    )
    return ImportResponse(
        statements=[_statement_response(s) for s in result.statements],
        already_imported=result.already_imported,
        skipped_unbooked=result.skipped_unbooked,
    )


@router.get("/companies/{company_id}/bank/kontoutskrifter", openapi_extra=KEY_READ)
async def list_statements(
    context: CurrentCompany,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=_MAX_PG_INT32),
) -> list[StatementResponse]:
    """The bank statements (kontoutskrifter) imported into these books, latest period first.

    A bank statement is the bank's own record of what moved on one account over
    a period. Each camt.053 file imported with ``POST …/bank/kontoutskrifter``
    holds one or more of them, and each is listed here: which of the company's
    registered accounts it covers (``account``, eleven digits; ``account_label``,
    the company's own name for it), the period (``from_date`` to ``to_date``),
    the opening and closing balance the bank stated (decimal strings, kroner),
    and how many of its movements were new (``lines_new``) against how many
    were already held from an earlier statement that overlapped it
    (``lines_known``). ``filename``, ``camt_version`` and ``sha256`` describe
    the archived file, which ``…/kontoutskrifter/{statement_id}/fil`` returns
    byte for byte.

    Use it to say which periods the reconciliation (bankavstemming) covers and
    to spot a gap between two statements. The movements themselves, and
    whether each is explained by a voucher, are ``GET …/bank/linjer``.

    ``limit`` (1 to 500, default 100) and ``offset`` (default 0) paginate the
    list. Needs ``ledger:read``, which every role has. Nothing here can be
    deleted: a statement is primary documentation under bokføringsloven, kept
    like a receipt.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    statements = await bank_service.list_statements(
        db, company=context.company, limit=limit, offset=offset
    )
    return [_statement_response(s) for s in statements]


@router.get(
    "/companies/{company_id}/bank/kontoutskrifter/{statement_id}/fil", openapi_extra=KEY_READ
)
async def download_statement(
    statement_id: int,
    request: Request,
    context: CurrentCompany,
    db: DbSession,
    storage: Storage,
) -> Response:
    """The file as it was uploaded, byte for byte.

    ``attachment`` rather than ``inline`` for the reason the bilag download
    gives: the bytes came from a user's computer, and the site's own origin is
    no place to render them.
    """
    require_permission(context.membership.role, Permission.LEDGER_READ)
    statement = await bank_service.get_statement(
        db, company=context.company, statement_pk=statement_id
    )
    if open_banking.is_psd2_statement_format(statement.file.camt_version) and not can_see_psd2(
        request, context
    ):
        from myntos.domain.identity.errors import PermissionDeniedError

        raise PermissionDeniedError("Nøkkelen har ikke tilgang til kontoutskrifter fra PSD2.")
    await release_db_before_io(db)
    content = await storage.load(statement.file.storage_key)
    media_type = statement.file.content_type
    extension = _EXTENSIONS_BY_MEDIA_TYPE.get(media_type, "xml")
    return file_response(
        content,
        media_type=media_type,
        filename=statement.file.filename,
        disposition="attachment",
        fallback=f"kontoutskrift.{extension}",
    )
