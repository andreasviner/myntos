"""PDF bank statement preview and import routes (``/bank/pdf/forhandsvis``, ``/bank/pdf``)."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos import ext
from myntos.api.deps import KEY_PREVIEW, CurrentCompany, CurrentUser, DbSession, Storage, key_post
from myntos.api.files import read_upload_capped
from myntos.api.v1._altinn_inflight import rollback_and_delete_orphan_blobs, run_uninterruptible
from myntos.api.v1.bank.helpers import _statement_response
from myntos.api.v1.bank.schemas import CsvPreviewLineResponse, ImportResponse
from myntos.core.error_messages_en import localize_text
from myntos.db.session import release_db_before_io
from myntos.domain.bank import camt, pdf_import
from myntos.domain.bank.errors import (
    BankStatementConflictError,
    InvalidBankStatementError,
    UnknownStatementAccountError,
    UnsupportedStatementCurrencyError,
)
from myntos.domain.bank.models import (
    MAX_BANK_REFERENCE_LENGTH,
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.service.imports import (
    _cut,
    _existing_file,
    _plan_csv_rows,
    _resolve_csv_target_account,
    _resolve_fx_statement,
)
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES, PDF_CONTENT_TYPE
from myntos.domain.identity.access import Permission, require_permission
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ZERO

router = APIRouter(tags=["bank"])
_ORE = Decimal("0.01")

PdfPreviewTransactionResponse = CsvPreviewLineResponse


class PdfPeriodResponse(BaseModel):
    """Inclusive booking-date period covered by the parsed PDF bank statement."""

    from_date: date
    to_date: date


class PdfPreviewResponse(BaseModel):
    """Dry-run preview response for an uploaded Norwegian bank statement PDF."""

    company_id: int
    filename: str
    detected_bank: str
    account_number: str | None
    suggested_bank_account_id: int | None
    from_date: date
    to_date: date
    period: PdfPeriodResponse
    currency: str
    page_count: int
    total_rows: int
    new_rows: int
    known_rows: int
    overlap_skipped_rows: int
    existing_in_period_rows: int
    skipped_unbooked: int
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    has_verified_balance: bool
    extraction_method: pdf_import.ExtractionMethod
    already_imported: bool
    warnings: list[str]
    transactions: list[PdfPreviewTransactionResponse]


class PdfTransactionOverridePayload(BaseModel):
    """User-reviewed transaction row supplied when confirming a PDF import."""

    booking_date: date
    value_date: date | None = None
    direction: CashFlowDirection
    amount: Decimal = Field(gt=ZERO, le=Decimal("999999999999.99"))
    currency: str = Field(default=camt.NOK, min_length=3, max_length=3)
    original_currency: str | None = Field(default=None, min_length=3, max_length=3)
    original_amount: Decimal | None = Field(default=None, gt=ZERO, le=Decimal("999999999999.99"))
    counterparty_name: str | None = Field(default=None, max_length=255)
    remittance: str | None = Field(default=None, max_length=1000)
    kid: str | None = Field(default=None, max_length=64)
    bank_reference: str | None = Field(default=None, max_length=128)
    additional_info: str | None = Field(default=None, max_length=500)


def _build_ai_extractor(db: AsyncSession, company: Company) -> pdf_import.AiExtractFn | None:
    if not company.ki_enabled:
        return None

    async def _extract(statement_text: str) -> str | None:
        system, prompt = pdf_import.build_ai_extraction_prompts(statement_text)
        try:
            result = await ext.complete_structured_extraction(
                db, company.id, system=system, prompt=prompt, max_tokens=3200
            )
        except Exception:
            if db.in_transaction() and not db.in_nested_transaction():
                await db.rollback()
            raise
        # ``complete_structured_extraction`` records KI usage on ``db`` without
        # committing; release it now so subsequent ``release_db_before_io``
        # calls (FX lookup, R2 upload) do not remain pinned idle-in-transaction.
        await release_db_before_io(db, commit_dirty=True)
        return result

    return _extract


def _validate_exchange_rate(exchange_rate: Decimal | None) -> None:
    if exchange_rate is None:
        return
    if not exchange_rate.is_finite() or exchange_rate <= ZERO or abs(exchange_rate.adjusted()) > 15:
        raise InvalidBankStatementError("valutakurs må være større enn null")


def _validate_balance(balance: Decimal | None) -> Decimal | None:
    if balance is None:
        return None
    exponent = balance.as_tuple().exponent
    if (
        not balance.is_finite()
        or not isinstance(exponent, int)
        or exponent < -2
        or abs(balance.adjusted()) > 15
    ):
        raise InvalidBankStatementError("ugyldig saldo i PDF-importen")
    try:
        return balance.quantize(_ORE)
    except InvalidOperation as error:
        raise InvalidBankStatementError("ugyldig saldo i PDF-importen") from error


def _parse_transactions_override(raw_json: str | None) -> list[camt.ParsedEntry] | None:
    if raw_json is None or not raw_json.strip():
        return None
    try:
        loaded = json.loads(
            raw_json,
            parse_float=Decimal,
            parse_int=Decimal,
            parse_constant=pdf_import._reject_json_constant,
        )
    except (ValueError, UnicodeDecodeError, RecursionError) as err:
        raise InvalidBankStatementError(
            "ugyldig JSON i transaksjonslisten (transactions_json)"
        ) from err
    if not isinstance(loaded, list) or not loaded:
        raise InvalidBankStatementError(
            "transaksjonslisten (transactions_json) må være en ikke-tom JSON-liste"
        )
    if len(loaded) > pdf_import.MAX_PDF_ENTRIES:
        raise InvalidBankStatementError(
            f"PDF-filen har flere enn {pdf_import.MAX_PDF_ENTRIES} transaksjoner. "
            "Importer en kortere periode"
        )
    entries: list[camt.ParsedEntry] = []
    for item in loaded:
        try:
            row = PdfTransactionOverridePayload.model_validate(item)
        except ValidationError as err:
            raise InvalidBankStatementError(
                "ugyldige felt i transaksjonslisten (transactions_json)"
            ) from err
        ccy = row.currency.strip().upper()
        if ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
            raise UnsupportedStatementCurrencyError(
                f"kontoutskriften er i {ccy}, som ikke er en støttet kontoutskriftsvaluta"
            )
        orig_ccy = row.original_currency.strip().upper() if row.original_currency else None
        if orig_ccy is not None and orig_ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
            raise UnsupportedStatementCurrencyError(
                f"kontoutskriften er i {orig_ccy}, som ikke er en støttet kontoutskriftsvaluta"
            )
        if ccy != camt.NOK and (orig_ccy is not None or row.original_amount is not None):
            raise InvalidBankStatementError(
                "ugyldige felt i transaksjonslisten (transactions_json)"
            )
        if not row.amount.is_finite() or abs(row.amount.adjusted()) > 15:
            raise InvalidBankStatementError(
                "ugyldige felt i transaksjonslisten (transactions_json)"
            )
        try:
            quantized_amount = row.amount.quantize(_ORE)
        except InvalidOperation as err:
            raise InvalidBankStatementError(
                "ugyldige felt i transaksjonslisten (transactions_json)"
            ) from err
        if quantized_amount <= ZERO or quantized_amount != row.amount:
            raise InvalidBankStatementError(
                "ugyldige felt i transaksjonslisten (transactions_json)"
            )
        quantized_orig: Decimal | None = None
        if row.original_amount is not None:
            if not row.original_amount.is_finite() or abs(row.original_amount.adjusted()) > 15:
                raise InvalidBankStatementError(
                    "ugyldige felt i transaksjonslisten (transactions_json)"
                )
            try:
                quantized_orig = row.original_amount.quantize(_ORE)
            except InvalidOperation as err:
                raise InvalidBankStatementError(
                    "ugyldige felt i transaksjonslisten (transactions_json)"
                ) from err
            if quantized_orig <= ZERO or quantized_orig != row.original_amount:
                raise InvalidBankStatementError(
                    "ugyldige felt i transaksjonslisten (transactions_json)"
                )
        text_fields = (
            row.counterparty_name,
            row.remittance,
            row.kid,
            row.bank_reference,
            row.additional_info,
        )
        if any(field is not None and "\x00" in field for field in text_fields):
            raise InvalidBankStatementError(
                "ugyldige felt i transaksjonslisten (transactions_json)"
            )
        entries.append(
            camt.ParsedEntry(
                row.booking_date,
                row.value_date,
                quantized_amount,
                row.direction,
                ccy,
                _cut(row.counterparty_name, 255),
                _cut(row.remittance, 1000),
                _cut(row.kid, 64),
                None,
                _cut(row.bank_reference, 128),
                _cut(row.additional_info, 500),
                original_currency=orig_ccy if orig_ccy and orig_ccy != camt.NOK else None,
                original_amount=quantized_orig if orig_ccy and orig_ccy != camt.NOK else None,
            )
        )
    return entries


async def _resolve_pdf_fx(
    entries: tuple[camt.ParsedEntry, ...],
    currency: str,
    from_date: date,
    to_date: date,
    opening: Decimal | None,
    closing: Decimal | None,
    account_number: str,
    exchange_rate: Decimal | None,
) -> tuple[tuple[camt.ParsedEntry, ...], Decimal | None, Decimal | None]:
    if currency == camt.NOK:
        return entries, opening, closing
    res = await _resolve_fx_statement(
        camt.ParsedStatement(
            "PDF",
            account_number,
            from_date,
            to_date,
            opening or ZERO,
            closing or ZERO,
            entries,
            0,
            currency,
        ),
        exchange_rate=exchange_rate,
    )
    return (
        res.entries,
        res.opening_balance if opening is not None else None,
        res.closing_balance if closing is not None else None,
    )


def _resolve_import_account(
    company: Company, *, bank_account_id: int | None, detected_account: str | None
) -> CompanyBankAccount:
    if bank_account_id is not None:
        chosen = _resolve_csv_target_account(
            company,
            bank_account_id=bank_account_id,
            detected_account_number=None,
            require_account=True,
        )
        if chosen is not None:
            return chosen
    elif detected_account:
        for ba in company.bank_accounts:
            if ba.account == detected_account:
                return ba
        raise UnknownStatementAccountError(
            f"kontoutskriften gjelder {format_bank_account(detected_account)}, som ikke er "
            "registrert på dette selskapet. Legg kontoen til under Selskapet først, eller "
            "sjekk at du har valgt riktig selskap"
        )
    raise UnknownStatementAccountError(
        "velg hvilken registrert bankkonto PDF-filen gjelder før du importerer"
    )


@router.post("/companies/{company_id}/bank/pdf/forhandsvis", openapi_extra=KEY_PREVIEW)
async def preview_pdf_statement(
    context: CurrentCompany,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    filename: Annotated[str | None, Form()] = None,
    bank_account_id: Annotated[int | None, Form()] = None,
    skip_existing_matches: Annotated[bool, Form()] = True,
    exchange_rate: Annotated[Decimal | None, Form()] = None,
) -> PdfPreviewResponse:
    """Preview a Norwegian bank statement PDF (kontoutskrift i PDF-format) without saving anything.

    Extracts text safely in an isolated child process and runs deterministic
    Norwegian bank parsers (DNB, SpareBank 1, Nordea, Sbanken, Folio, and
    generic Norwegian date/text/amount tables). Checks whether opening balance
    plus all signed transactions equals closing balance to the exact øre;
    ``has_verified_balance`` is ``true`` only when both balances are present
    and verify arithmetically (balances are never fabricated).

    When deterministic parsing finds zero transactions or fails the balance
    check and ``company.ki_enabled`` is ``true``, falls back to structured
    extraction via the installed KI plugin and marks ``extraction_method`` as
    ``"ai_assisted"`` with a verification warning. When ``ki_enabled`` is
    ``false``, nothing is sent to any model.

    Always preview first and confirm ``account_number`` / ``bank_account_id``
    and the extracted ``transactions`` with the user before calling
    ``POST …/bank/pdf``. For foreign-currency PDFs, ``currency`` reports the
    statement's native currency while ``opening_balance``, ``closing_balance``,
    and ``transactions[].amount`` are already converted to NOK (with
    ``transactions[].currency`` set to ``"NOK"`` and ``original_currency`` /
    ``original_amount`` preserving the pre-conversion foreign figures) so
    forwarding preview rows back to ``POST …/bank/pdf`` never double-converts FX.

    Refusals: 422 ``invalid_bank_statement`` (empty, non-PDF magic bytes,
    password-protected/encrypted, scanned image with no text layer, or zero
    transactions found); 422 ``unsupported_statement_currency``; 422
    ``unknown_statement_account`` (invalid ``bank_account_id``); 413
    ``document_too_large`` (>25 MB). Needs ``ledger:write``.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    pdf_import.validate_pdf_bytes(content)
    _validate_exchange_rate(exchange_rate)

    company = context.company
    already = (await _existing_file(db, company, hashlib.sha256(content).hexdigest())) is not None
    explicit = (
        _resolve_csv_target_account(
            company,
            bank_account_id=bank_account_id,
            detected_account_number=None,
            require_account=False,
        )
        if bank_account_id is not None
        else None
    )
    def_ccy = (
        (explicit.currency if explicit else None)
        or (company.bank_accounts[0].currency if company.bank_accounts else None)
        or camt.NOK
    )
    await release_db_before_io(db)
    parsed = await pdf_import.parse_pdf_statement(
        content, default_currency=def_ccy, ai_extract_fn=_build_ai_extractor(db, company)
    )
    target = _resolve_csv_target_account(
        company,
        bank_account_id=bank_account_id,
        detected_account_number=parsed.detected_account_number,
        require_account=False,
    )
    await release_db_before_io(db)
    entries, open_bal, close_bal = await _resolve_pdf_fx(
        parsed.entries,
        parsed.currency,
        parsed.from_date,
        parsed.to_date,
        parsed.opening_balance,
        parsed.closing_balance,
        target.account if target else "00000000000",
        exchange_rate,
    )
    planned, existing_in_period = await _plan_csv_rows(
        db,
        company=company,
        account=target,
        entries=entries,
        skip_existing_matches=skip_existing_matches,
    )
    warnings = list(parsed.warnings)
    if target is None:
        warnings.insert(
            0,
            "Selskapet har ingen registrert bankkonto ennå. Legg til kontoen under Selskapet "
            "før du importerer PDF-filen.",
        )
    elif (
        parsed.detected_account_number
        and bank_account_id is None
        and parsed.detected_account_number != target.account
    ):
        warnings.append(
            f"PDF-filen nevner konto {format_bank_account(parsed.detected_account_number)}, "
            "som ikke er registrert på dette selskapet. Sjekk at riktig bankkonto er valgt "
            "før du importerer."
        )
    if already:
        warnings.insert(
            0, "Denne nøyaktige PDF-filen er importert fra før. Ingenting nytt vil bli lagret."
        )

    return PdfPreviewResponse(
        company_id=company.id,
        filename=pdf_import.display_pdf_name(filename or file.filename),
        detected_bank=parsed.detected_bank,
        account_number=parsed.detected_account_number,
        suggested_bank_account_id=target.id if target else None,
        from_date=parsed.from_date,
        to_date=parsed.to_date,
        period=PdfPeriodResponse(from_date=parsed.from_date, to_date=parsed.to_date),
        currency=parsed.currency,
        page_count=parsed.page_count,
        total_rows=len(planned),
        new_rows=sum(1 for _, _, st in planned if st == "ny"),
        known_rows=sum(1 for _, _, st in planned if st == "finnes"),
        overlap_skipped_rows=sum(1 for _, _, st in planned if st == "overlapp"),
        existing_in_period_rows=existing_in_period,
        skipped_unbooked=parsed.skipped_unbooked,
        opening_balance=open_bal,
        closing_balance=close_bal,
        has_verified_balance=parsed.has_verified_balance,
        extraction_method=parsed.extraction_method,
        already_imported=already,
        warnings=[localize_text(w) for w in warnings],
        transactions=[
            PdfPreviewTransactionResponse(
                booking_date=e.booking_date,
                value_date=e.value_date,
                direction=e.direction,
                amount=e.amount,
                currency=e.currency,
                original_currency=e.original_currency,
                original_amount=e.original_amount,
                counterparty_name=e.counterparty_name,
                remittance=e.remittance,
                kid=e.kid,
                bank_reference=e.bank_reference,
                additional_info=e.additional_info,
                status=st,
            )
            for _, e, st in planned
        ],
    )


@router.post(
    "/companies/{company_id}/bank/pdf",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=key_post("importere kontoutskrift fra PDF"),
)
async def import_pdf_statement(
    context: CurrentCompany,
    user: CurrentUser,
    db: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File()],
    bank_account_id: Annotated[int | None, Form()] = None,
    filename: Annotated[str | None, Form()] = None,
    transactions_json: Annotated[str | None, Form()] = None,
    opening_balance: Annotated[Decimal | None, Form()] = None,
    closing_balance: Annotated[Decimal | None, Form()] = None,
    skip_existing_matches: Annotated[bool, Form()] = True,
    exchange_rate: Annotated[Decimal | None, Form()] = None,
) -> ImportResponse:
    """Import a Norwegian bank statement PDF (kontoutskrift i PDF-format) into the books.

    Always preview first with ``POST …/bank/pdf/forhandsvis`` and confirm the
    extracted movements and target account with the user: archiving a bank
    statement is append-only under bokføringsloven (no delete path). Pass the
    original PDF in ``file``, plus ``bank_account_id`` (optional only when the
    PDF itself contains an 11-digit account number already registered on this
    company). To import user-reviewed or edited preview rows, pass them in
    ``transactions_json`` alongside optional ``opening_balance`` and
    ``closing_balance``; ``has_verified_balance`` is always recomputed strictly
    server-side from exact ``Decimal`` arithmetic.

    Idempotent on ``(company_id, sha256)``: re-uploading the exact same PDF
    returns the original import with ``already_imported: true``. Overlapping
    periods deduplicate against existing ``camt.053``, PSD2, CSV, and PDF lines
    via ``plan_bank_lines`` when ``skip_existing_matches`` is ``true``. The
    original PDF is archived byte-for-byte with ``camt_version="pdf-v1"`` and
    can be downloaded from ``GET …/bank/kontoutskrifter/{statement_id}/fil``.

    Refusals: 422 ``invalid_bank_statement``; 422 ``unknown_statement_account``;
    422 ``unsupported_statement_currency``; 409 ``bank_statement_conflict``;
    413 ``document_too_large``. Needs ``ledger:write`` and ``post`` key scope.
    """
    require_permission(context.membership.role, Permission.LEDGER_WRITE)
    await release_db_before_io(db)
    content = await read_upload_capped(file, max_bytes=MAX_ATTACHMENT_BYTES)
    pdf_import.validate_pdf_bytes(content)
    _validate_exchange_rate(exchange_rate)
    opening_balance = _validate_balance(opening_balance)
    closing_balance = _validate_balance(closing_balance)

    company = context.company
    override_entries = _parse_transactions_override(transactions_json)
    digest = hashlib.sha256(content).hexdigest()
    if (existing := await _existing_file(db, company, digest)) is not None:
        return ImportResponse(
            statements=[_statement_response(s) for s in existing.statements],
            already_imported=True,
            skipped_unbooked=0,
        )

    detected_bank, skipped_unbooked = "PDF", 0
    if override_entries is not None:
        account = _resolve_import_account(
            company, bank_account_id=bank_account_id, detected_account=None
        )
        ccys = {e.currency.upper() for e in override_entries}
        if len(ccys) > 1:
            raise UnsupportedStatementCurrencyError(
                f"PDF-importen blander flere valutaer ({', '.join(sorted(ccys))})"
            )
        ccy, raw_entries = next(iter(ccys)), tuple(override_entries)
        from_d = min(e.booking_date for e in raw_entries)
        to_d = max(e.booking_date for e in raw_entries)
        has_verified = pdf_import.verify_balances(opening_balance, closing_balance, raw_entries)
        await release_db_before_io(db)
        entries, op_bal, cl_bal = await _resolve_pdf_fx(
            raw_entries,
            ccy,
            from_d,
            to_d,
            opening_balance,
            closing_balance,
            account.account,
            exchange_rate,
        )
    else:
        pre_acct = (
            _resolve_import_account(company, bank_account_id=bank_account_id, detected_account=None)
            if bank_account_id is not None
            else None
        )
        await release_db_before_io(db)
        parsed = await pdf_import.parse_pdf_statement(
            content,
            default_currency=(pre_acct.currency if pre_acct else None) or camt.NOK,
            ai_extract_fn=_build_ai_extractor(db, company),
        )
        account = pre_acct or _resolve_import_account(
            company, bank_account_id=None, detected_account=parsed.detected_account_number
        )
        detected_bank, skipped_unbooked = parsed.detected_bank, parsed.skipped_unbooked
        from_d, to_d = parsed.from_date, parsed.to_date
        if parsed.currency == camt.NOK:
            open_raw = opening_balance if opening_balance is not None else parsed.opening_balance
            close_raw = closing_balance if closing_balance is not None else parsed.closing_balance
            has_verified = pdf_import.verify_balances(open_raw, close_raw, parsed.entries)
            entries, op_bal, cl_bal = parsed.entries, open_raw, close_raw
        else:
            # Convert the foreign-currency statement to NOK once before applying
            # any caller-supplied NOK balances (such as balances echoed back from
            # /bank/pdf/forhandsvis) so FX is never applied twice.
            native_verified = pdf_import.verify_balances(
                parsed.opening_balance, parsed.closing_balance, parsed.entries
            )
            await release_db_before_io(db)
            entries, parsed_op_nok, parsed_cl_nok = await _resolve_pdf_fx(
                parsed.entries,
                parsed.currency,
                from_d,
                to_d,
                parsed.opening_balance,
                parsed.closing_balance,
                account.account,
                exchange_rate,
            )
            if opening_balance is None and closing_balance is None:
                op_bal, cl_bal = parsed_op_nok, parsed_cl_nok
                has_verified = native_verified
            else:
                op_bal = opening_balance if opening_balance is not None else parsed_op_nok
                cl_bal = closing_balance if closing_balance is not None else parsed_cl_nok
                if op_bal == parsed_op_nok and cl_bal == parsed_cl_nok:
                    has_verified = native_verified
                else:
                    has_verified = pdf_import.verify_balances(op_bal, cl_bal, entries)
    planned, _ = await _plan_csv_rows(
        db,
        company=company,
        account=account,
        entries=entries,
        skip_existing_matches=skip_existing_matches,
    )
    display_name = pdf_import.display_pdf_name(filename or file.filename)
    await release_db_before_io(db)
    key = await storage.save(content=content, filename=display_name, content_type=PDF_CONTENT_TYPE)
    committed = False

    async def _commit_statement() -> BankStatement:
        nonlocal committed
        archived = BankStatementFile(
            company_id=company.id,
            filename=display_name,
            content_type=PDF_CONTENT_TYPE,
            byte_size=len(content),
            sha256=digest,
            storage_key=key,
            camt_version=pdf_import.PDF_CAMT_VERSION,
            message_id=_cut(f"PDF-{detected_bank}", 128),
            uploaded_by_user_id=user.id,
        )
        db.add(archived)
        await db.flush()
        lines_new = sum(1 for _, _, st in planned if st == "ny")
        created_stmt = BankStatement(
            company_id=company.id,
            file_id=archived.id,
            bank_account_id=account.id,
            statement_ref=_cut(f"PDF-{from_d.isoformat()}-{to_d.isoformat()}", 128) or "PDF",
            from_date=from_d,
            to_date=to_d,
            opening_balance=op_bal if (has_verified and op_bal is not None) else ZERO,
            closing_balance=cl_bal if (has_verified and cl_bal is not None) else ZERO,
            has_verified_balance=has_verified,
            lines_new=lines_new,
            lines_known=len(planned) - lines_new,
        )
        created_stmt.bank_account, created_stmt.file = account, archived
        db.add(created_stmt)
        await db.flush()
        for dedup_key, entry, st in planned:
            if st != "ny":
                continue
            db.add(
                BankStatementLine(
                    company_id=company.id,
                    statement_id=created_stmt.id,
                    bank_account_id=account.id,
                    dedup_key=dedup_key,
                    booking_date=entry.booking_date,
                    value_date=entry.value_date,
                    amount=entry.amount,
                    direction=entry.direction,
                    currency=entry.original_currency or entry.currency,
                    counterparty_name=_cut(entry.counterparty_name, 255),
                    remittance=_cut(entry.remittance, 1000),
                    kid=_cut(entry.kid, 64),
                    end_to_end_id=_cut(entry.end_to_end_id, 64),
                    bank_reference=_cut(entry.bank_reference, MAX_BANK_REFERENCE_LENGTH),
                    additional_info=_cut(entry.additional_info, 500),
                )
            )
        await db.commit()
        committed = True
        return created_stmt

    try:
        stmt = await run_uninterruptible(_commit_statement())
    except BaseException as error:
        if not committed:
            await rollback_and_delete_orphan_blobs(db, storage, [key], context="pdf bank statement")
        if isinstance(error, IntegrityError):
            raise BankStatementConflictError(
                "en annen import av den samme kontoen ble lagret samtidig. Prøv igjen"
            ) from error
        raise

    return ImportResponse(
        statements=[_statement_response(stmt)],
        already_imported=False,
        skipped_unbooked=skipped_unbooked,
    )
