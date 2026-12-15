"""Importing CAMT.053 and CSV bank statements with FX resolution and deduplication."""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.bank import camt, csv_import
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
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.models import Company, CompanyBankAccount
from myntos.domain.ledger.posting import ZERO
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage

from ._common import (
    _CSV_FALLBACK_FILENAME,
    _CSV_PREVIEW_SAMPLE_LIMIT,
    _FALLBACK_FILENAME,
    _ORE,
    CSV_CAMT_VERSION,
    CSV_CONTENT_TYPE,
    XML_CONTENT_TYPE,
    logger,
)

# --- Import ------------------------------------------------------------------------


@dataclass(frozen=True)
class ImportResult:
    file: BankStatementFile
    statements: list[BankStatement]
    # True when these exact bytes had been imported before, in which case
    # nothing was stored and ``statements`` are the ones the first import made.
    already_imported: bool
    # Entries the file holds that are not booked yet, and were left out.
    skipped_unbooked: int = 0


def _display_name(filename: str | None) -> str:
    """The name the file is shown and downloaded under.

    Through the bilag archive's own sanitiser, so a statement's name obeys the
    same rules as every other document's. That sanitiser falls back to
    ``bilag.pdf`` for a name with nothing left in it, which on an XML file
    would be a wrong extension on a document an auditor downloads by name, so
    the fallback is replaced here.
    """
    raw = (filename or "").strip()
    cleaned = sanitise_filename(raw, content_type=XML_CONTENT_TYPE) if raw else ""
    if not cleaned or (cleaned == "bilag.pdf" and not raw.lower().endswith(".pdf")):
        return _FALLBACK_FILENAME
    return cleaned


def _display_csv_name(filename: str | None) -> str:
    """Sanitise an uploaded CSV bank statement filename while preserving ``.csv``."""
    raw = (filename or "").strip()
    cleaned = sanitise_filename(raw, content_type=CSV_CONTENT_TYPE) if raw else ""
    if not cleaned or (cleaned == "bilag.pdf" and not raw.lower().endswith(".pdf")):
        return _CSV_FALLBACK_FILENAME
    if "." not in cleaned:
        return f"{cleaned}.csv"
    return cleaned


CsvPreviewLineStatus = Literal["ny", "finnes", "overlapp"]


@dataclass(frozen=True)
class CsvPreviewLine:
    """One parsed row shown in the CSV bank import review step."""

    booking_date: date
    value_date: date | None
    direction: CashFlowDirection
    amount: Decimal
    currency: str
    counterparty_name: str | None
    remittance: str | None
    kid: str | None
    bank_reference: str | None
    additional_info: str | None
    status: CsvPreviewLineStatus


@dataclass(frozen=True)
class CsvPreviewResult:
    """Dry-run parse and duplicate/overlap check for a bank CSV file."""

    filename: str
    detected_bank: str
    delimiter: str
    encoding: str
    headers: tuple[str, ...]
    mapping: csv_import.CsvColumnMapping
    detected_account_number: str | None
    suggested_bank_account_id: int | None
    from_date: date
    to_date: date
    currency: str
    total_rows: int
    new_rows: int
    known_rows: int
    overlap_skipped_rows: int
    existing_in_period_rows: int
    skipped_unbooked: int
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    has_verified_balance: bool
    already_imported: bool
    warnings: tuple[str, ...]
    sample_lines: tuple[CsvPreviewLine, ...]


async def _existing_file(
    db: AsyncSession, company: Company, digest: str
) -> BankStatementFile | None:
    found: BankStatementFile | None = await db.scalar(
        select(BankStatementFile)
        .where(BankStatementFile.company_id == company.id, BankStatementFile.sha256 == digest)
        .options(
            selectinload(BankStatementFile.statements).selectinload(BankStatement.bank_account),
            selectinload(BankStatementFile.statements).selectinload(BankStatement.file),
        )
    )
    return found


async def _resolve_fx_statement(
    statement: camt.ParsedStatement, *, exchange_rate: Decimal | None
) -> camt.ParsedStatement:
    """Convert a foreign-currency camt.053 statement to NOK using caller rate or Norges Bank."""
    if statement.currency == camt.NOK:
        return statement
    if exchange_rate is not None:
        return camt.convert_statement_to_nok(statement, default_rate=exchange_rate)
    dates_needed = {statement.from_date, statement.to_date} | {
        entry.booking_date for entry in statement.entries
    }
    rates: dict[date, Decimal] = {}
    for day in sorted(dates_needed):
        try:
            quoted = await norgesbank.rate_for(statement.currency, on=day)
        except norgesbank.RateUnavailableError as error:
            raise UnsupportedStatementCurrencyError(
                f"Fant ikke valutakurs fra Norges Bank for {statement.currency} per "
                f"{day.isoformat()}. Oppgi en manuell valutakurs og prøv igjen"
            ) from error
        rates[day] = quoted.kroner_per_unit
    return camt.convert_statement_to_nok(statement, rates_by_date=rates)


async def import_statement_file(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    content: bytes,
    filename: str | None,
    uploaded_by_user_id: int | None,
    exchange_rate: Decimal | None = None,
) -> ImportResult:
    """Read, check, archive and store one camt.053 file (NOK or foreign currency).

    Everything that can refuse the file runs before anything is written: the
    parse, the arithmetic, the currency, the accounts, FX rate lookup, and the
    comparison with lines already held. Only then is the file put in storage
    and the rows added.
    """
    if not content:
        raise InvalidBankStatementError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")
    if exchange_rate is not None and exchange_rate <= ZERO:
        raise InvalidBankStatementError("valutakurs må være større enn null")

    digest = hashlib.sha256(content).hexdigest()
    existing = await _existing_file(db, company, digest)
    if existing is not None:
        # The same bytes again. Answered with the first import rather than
        # refused: pressing the button twice is not a mistake worth an error,
        # and archiving a second copy of an identical document adds nothing.
        return ImportResult(file=existing, statements=existing.statements, already_imported=True)

    parsed = camt.parse(content)

    accounts = {held.account: held for held in company.bank_accounts}
    unknown = sorted(
        {s.account_number for s in parsed.statements if s.account_number not in accounts}
    )
    if unknown:
        listed = ", ".join(format_bank_account(number) for number in unknown)
        raise UnknownStatementAccountError(
            f"kontoutskriften gjelder {listed}, som ikke er registrert på dette selskapet. "
            "Legg kontoen til under Selskapet først, eller sjekk at du har valgt riktig selskap"
        )

    # Convert any foreign-currency statements to NOK (preserving original FX on entries).
    resolved_statements = [
        await _resolve_fx_statement(stmt, exchange_rate=exchange_rate) for stmt in parsed.statements
    ]

    # Keyed per account, across every statement in the file, so a file holding
    # two overlapping days of the same account dedups against itself as well as
    # against what was imported before.
    planned: list[tuple[camt.ParsedStatement, list[tuple[str, camt.ParsedEntry, bool]]]] = []
    claimed: dict[tuple[int, str], camt.ParsedEntry] = {}
    for statement in resolved_statements:
        account = accounts[statement.account_number]
        keys = camt.dedup_keys(statement.entries)
        held = await _held_lines(db, account.id, keys)
        rows: list[tuple[str, camt.ParsedEntry, bool]] = []
        for key, entry in zip(keys, statement.entries, strict=True):
            previous = held.get(key)
            earlier = claimed.get((account.id, key))
            if previous is not None:
                _assert_same(key, entry, previous.booking_date, previous.amount, previous.direction)
            elif earlier is not None:
                _assert_same(key, entry, earlier.booking_date, earlier.amount, earlier.direction)
            known = previous is not None or earlier is not None
            if not known:
                claimed[(account.id, key)] = entry
            rows.append((key, entry, known))
        planned.append((statement, rows))

    display_name = _display_name(filename)
    key = await storage.save(content=content, filename=display_name, content_type=XML_CONTENT_TYPE)
    try:
        archived = BankStatementFile(
            company_id=company.id,
            filename=display_name,
            content_type=XML_CONTENT_TYPE,
            byte_size=len(content),
            sha256=digest,
            storage_key=key,
            camt_version=parsed.version,
            message_id=_cut(parsed.message_id, 128),
            uploaded_by_user_id=uploaded_by_user_id,
        )
        db.add(archived)
        await db.flush()

        stored: list[BankStatement] = []
        for statement, rows in planned:
            account = accounts[statement.account_number]
            row = BankStatement(
                company_id=company.id,
                file_id=archived.id,
                bank_account_id=account.id,
                statement_ref=statement.statement_id,
                from_date=statement.from_date,
                to_date=statement.to_date,
                opening_balance=statement.opening_balance,
                closing_balance=statement.closing_balance,
                has_verified_balance=True,
                lines_new=sum(1 for _, _, known in rows if not known),
                lines_known=sum(1 for _, _, known in rows if known),
            )
            # Both set through the relationship, so the response can read them off
            # the new row without a lazy load inside the request.
            row.bank_account = account
            row.file = archived
            db.add(row)
            await db.flush()
            for dedup_key, entry, known in rows:
                if known:
                    continue
                db.add(
                    BankStatementLine(
                        company_id=company.id,
                        statement_id=row.id,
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
            stored.append(row)
        await db.flush()
    except IntegrityError as error:
        try:
            await storage.delete(key)
        except Exception:
            logger.warning("Could not clean up orphaned bank statement blob %s", key, exc_info=True)
        # Two imports of overlapping files racing each other: the unique key is
        # what makes the loser lose, and the answer is to try again, which will
        # then find the lines the winner stored.
        raise BankStatementConflictError(
            "en annen import av den samme kontoen ble lagret samtidig. Prøv igjen"
        ) from error
    except Exception:
        try:
            await storage.delete(key)
        except Exception:
            logger.warning("Could not clean up orphaned bank statement blob %s", key, exc_info=True)
        raise

    return ImportResult(
        file=archived,
        statements=stored,
        already_imported=False,
        skipped_unbooked=sum(s.skipped_unbooked for s in parsed.statements),
    )


def _resolve_csv_target_account(
    company: Company,
    *,
    bank_account_id: int | None,
    detected_account_number: str | None,
    require_account: bool,
) -> CompanyBankAccount | None:
    """Resolve a CSV import's target account strictly from ``company.bank_accounts``."""
    by_id = {ba.id: ba for ba in company.bank_accounts}
    if bank_account_id is not None:
        chosen = by_id.get(bank_account_id)
        if chosen is None:
            raise UnknownStatementAccountError(
                "valgt bankkonto finnes ikke på dette selskapet. "
                "Legg kontoen til under Selskapet først, eller sjekk at du har valgt riktig selskap"
            )
        return chosen

    if require_account:
        raise UnknownStatementAccountError(
            "velg hvilken registrert bankkonto CSV-filen gjelder før du importerer"
        )

    if detected_account_number:
        for ba in company.bank_accounts:
            if ba.account == detected_account_number:
                return ba
    for ba in company.bank_accounts:
        if ba.is_primary:
            return ba
    return company.bank_accounts[0] if company.bank_accounts else None


async def _plan_csv_rows(
    db: AsyncSession,
    *,
    company: Company,
    account: CompanyBankAccount | None,
    entries: Sequence[camt.ParsedEntry],
    skip_existing_matches: bool,
) -> tuple[list[tuple[str, camt.ParsedEntry, CsvPreviewLineStatus]], int]:
    """Classify CSV entries as ``ny``, ``finnes`` (exact key), or ``overlapp`` (cross-source).

    When ``account`` already has lines in ``[min_date, max_date]`` from another
    import source (such as PSD2 or ``camt.053`` whose ``ref:`` keys differ from
    a CSV's ``fp:`` fingerprints), matching ``(booking_date, direction, amount)``
    triples by multiset prevents duplicate bank lines across the boundary while
    preserving multiple genuinely identical bookings on the same day.
    """
    keys = camt.dedup_keys(entries)
    if account is None or not entries:
        return [(key, entry, "ny") for key, entry in zip(keys, entries, strict=True)], 0

    held = await _held_lines(db, account.id, keys)
    min_date = min(e.booking_date for e in entries)
    max_date = max(e.booking_date for e in entries)

    period_lines = list(
        await db.scalars(
            select(BankStatementLine).where(
                BankStatementLine.company_id == company.id,
                BankStatementLine.bank_account_id == account.id,
                BankStatementLine.booking_date >= min_date,
                BankStatementLine.booking_date <= max_date,
            )
        )
    )
    existing_in_period = len(period_lines)

    # First pass: resolve exact dedup_key matches (and enforce bank_reference conflict checks).
    exact_keys_matched: set[str] = set()
    claimed: dict[str, camt.ParsedEntry] = {}
    preliminary: list[tuple[str, camt.ParsedEntry, bool]] = []
    for key, entry in zip(keys, entries, strict=True):
        previous = held.get(key)
        earlier = claimed.get(key)
        if previous is not None:
            _assert_same(key, entry, previous.booking_date, previous.amount, previous.direction)
            exact_keys_matched.add(key)
        elif earlier is not None:
            _assert_same(key, entry, earlier.booking_date, earlier.amount, earlier.direction)
        exact_known = previous is not None or earlier is not None
        if not exact_known:
            claimed[key] = entry
        preliminary.append((key, entry, exact_known))

    # Build a multiset of remaining DB lines in the same date range that were NOT
    # already explained by exact dedup_key matches (e.g. PSD2 or camt.053 lines).
    overlap_pool: Counter[tuple[date, CashFlowDirection, Decimal]] = Counter()
    if skip_existing_matches and period_lines:
        for line in period_lines:
            if line.dedup_key in exact_keys_matched:
                continue
            overlap_pool[
                (line.booking_date, line.direction, Decimal(str(line.amount)).quantize(_ORE))
            ] += 1

    planned: list[tuple[str, camt.ParsedEntry, CsvPreviewLineStatus]] = []
    for key, entry, exact_known in preliminary:
        if exact_known:
            planned.append((key, entry, "finnes"))
            continue
        triple = (entry.booking_date, entry.direction, entry.amount.quantize(_ORE))
        if skip_existing_matches and overlap_pool[triple] > 0:
            overlap_pool[triple] -= 1
            planned.append((key, entry, "overlapp"))
            continue
        planned.append((key, entry, "ny"))

    return planned, existing_in_period


async def _resolve_csv_statement_fx(
    parsed: csv_import.ParsedCsvStatement,
    *,
    account_number: str,
    exchange_rate: Decimal | None,
) -> tuple[tuple[camt.ParsedEntry, ...], Decimal, Decimal]:
    """Convert foreign-currency CSV entries and verified balances to NOK via Norges Bank."""
    if parsed.currency == camt.NOK:
        return parsed.entries, parsed.opening_balance, parsed.closing_balance

    wrapper = camt.ParsedStatement(
        statement_id="CSV",
        account_number=account_number,
        from_date=parsed.from_date,
        to_date=parsed.to_date,
        opening_balance=parsed.opening_balance,
        closing_balance=parsed.closing_balance,
        entries=parsed.entries,
        skipped_unbooked=parsed.skipped_unbooked,
        currency=parsed.currency,
    )
    resolved = await _resolve_fx_statement(wrapper, exchange_rate=exchange_rate)
    return resolved.entries, resolved.opening_balance, resolved.closing_balance


async def preview_statement_csv(
    db: AsyncSession,
    *,
    company: Company,
    content: bytes,
    filename: str | None,
    bank_account_id: int | None = None,
    mapping: csv_import.CsvColumnMapping | None = None,
    skip_existing_matches: bool = True,
    exchange_rate: Decimal | None = None,
) -> CsvPreviewResult:
    """Parse and inspect a bank CSV file without storing anything."""
    if not content:
        raise InvalidBankStatementError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")
    if exchange_rate is not None and exchange_rate <= ZERO:
        raise InvalidBankStatementError("valutakurs må være større enn null")

    digest = hashlib.sha256(content).hexdigest()
    already_imported = (await _existing_file(db, company, digest)) is not None

    explicit_account = (
        _resolve_csv_target_account(
            company,
            bank_account_id=bank_account_id,
            detected_account_number=None,
            require_account=False,
        )
        if bank_account_id is not None
        else None
    )
    default_ccy = (
        (explicit_account.currency if explicit_account is not None else None)
        or (company.bank_accounts[0].currency if company.bank_accounts else None)
        or camt.NOK
    )
    parsed = csv_import.parse_csv(content, default_currency=default_ccy, mapping=mapping)
    target_account = _resolve_csv_target_account(
        company,
        bank_account_id=bank_account_id,
        detected_account_number=parsed.detected_account_number,
        require_account=False,
    )

    entries, opening_bal, closing_bal = await _resolve_csv_statement_fx(
        parsed,
        account_number=target_account.account if target_account is not None else "00000000000",
        exchange_rate=exchange_rate,
    )
    planned, existing_in_period = await _plan_csv_rows(
        db,
        company=company,
        account=target_account,
        entries=entries,
        skip_existing_matches=skip_existing_matches,
    )

    new_rows = sum(1 for _, _, st in planned if st == "ny")
    known_rows = sum(1 for _, _, st in planned if st == "finnes")
    overlap_rows = sum(1 for _, _, st in planned if st == "overlapp")

    warnings = list(parsed.warnings)
    if target_account is None:
        warnings.insert(
            0,
            "Selskapet har ingen registrert bankkonto ennå. Legg til kontoen under Selskapet "
            "før du importerer CSV-filen.",
        )
    elif (
        parsed.detected_account_number
        and bank_account_id is None
        and parsed.detected_account_number != target_account.account
    ):
        warnings.append(
            f"CSV-filen nevner konto {format_bank_account(parsed.detected_account_number)}, "
            "som ikke er registrert på dette selskapet. Sjekk at riktig bankkonto er valgt "
            "før du importerer."
        )

    if already_imported:
        warnings.insert(
            0,
            "Denne nøyaktige CSV-filen er importert fra før. Ingenting nytt vil bli lagret.",
        )
    elif existing_in_period > 0:
        if overlap_rows > 0:
            warnings.append(
                f"Kontoen har allerede {existing_in_period} bevegelser i perioden "
                f"{parsed.from_date:%d.%m.%Y}\u2013{parsed.to_date:%d.%m.%Y}. "
                f"{overlap_rows} linje(r) med samme dato, retning og beløp hoppes over for å "
                "unngå duplikater."
            )
        elif not skip_existing_matches and known_rows < len(planned):
            warnings.append(
                f"Kontoen har allerede {existing_in_period} bevegelser fra tidligere import "
                f"eller PSD2 i perioden "
                f"{parsed.from_date:%d.%m.%Y}\u2013{parsed.to_date:%d.%m.%Y}. "
                "Kontroller at du ikke importerer duplikater."
            )

    samples = tuple(
        CsvPreviewLine(
            booking_date=entry.booking_date,
            value_date=entry.value_date,
            direction=entry.direction,
            amount=entry.amount,
            currency=entry.original_currency or entry.currency,
            counterparty_name=entry.counterparty_name,
            remittance=entry.remittance,
            kid=entry.kid,
            bank_reference=entry.bank_reference,
            additional_info=entry.additional_info,
            status=row_status,
        )
        for _, entry, row_status in planned[:_CSV_PREVIEW_SAMPLE_LIMIT]
    )

    return CsvPreviewResult(
        filename=_display_csv_name(filename),
        detected_bank=parsed.detected_bank,
        delimiter=parsed.delimiter,
        encoding=parsed.encoding,
        headers=parsed.headers,
        mapping=parsed.mapping,
        detected_account_number=parsed.detected_account_number,
        suggested_bank_account_id=target_account.id if target_account is not None else None,
        from_date=parsed.from_date,
        to_date=parsed.to_date,
        currency=parsed.currency,
        total_rows=len(planned),
        new_rows=new_rows,
        known_rows=known_rows,
        overlap_skipped_rows=overlap_rows,
        existing_in_period_rows=existing_in_period,
        skipped_unbooked=parsed.skipped_unbooked,
        opening_balance=opening_bal if parsed.has_verified_balance else None,
        closing_balance=closing_bal if parsed.has_verified_balance else None,
        has_verified_balance=parsed.has_verified_balance,
        already_imported=already_imported,
        warnings=tuple(warnings),
        sample_lines=samples,
    )


async def import_statement_csv(
    db: AsyncSession,
    storage: DocumentStorage,
    *,
    company: Company,
    content: bytes,
    filename: str | None,
    bank_account_id: int,
    uploaded_by_user_id: int | None,
    mapping: csv_import.CsvColumnMapping | None = None,
    skip_existing_matches: bool = True,
    exchange_rate: Decimal | None = None,
) -> ImportResult:
    """Parse, check, archive, and store one bank CSV export against a registered account."""
    if not content:
        raise InvalidBankStatementError("filen er tom")
    if len(content) > MAX_ATTACHMENT_BYTES:
        megabytes = MAX_ATTACHMENT_BYTES // (1024 * 1024)
        raise DocumentTooLargeError(f"filen er større enn {megabytes} MB")
    if exchange_rate is not None and exchange_rate <= ZERO:
        raise InvalidBankStatementError("valutakurs må være større enn null")

    account = _resolve_csv_target_account(
        company,
        bank_account_id=bank_account_id,
        detected_account_number=None,
        require_account=True,
    )
    if account is None:
        raise UnknownStatementAccountError(
            "velg hvilken registrert bankkonto CSV-filen gjelder før du importerer"
        )

    digest = hashlib.sha256(content).hexdigest()
    existing = await _existing_file(db, company, digest)
    if existing is not None:
        return ImportResult(file=existing, statements=existing.statements, already_imported=True)

    parsed = csv_import.parse_csv(
        content,
        default_currency=account.currency or camt.NOK,
        mapping=mapping,
    )
    entries, opening_bal, closing_bal = await _resolve_csv_statement_fx(
        parsed,
        account_number=account.account,
        exchange_rate=exchange_rate,
    )
    planned, _ = await _plan_csv_rows(
        db,
        company=company,
        account=account,
        entries=entries,
        skip_existing_matches=skip_existing_matches,
    )

    display_name = _display_csv_name(filename)
    key = await storage.save(content=content, filename=display_name, content_type=CSV_CONTENT_TYPE)
    try:
        archived = BankStatementFile(
            company_id=company.id,
            filename=display_name,
            content_type=CSV_CONTENT_TYPE,
            byte_size=len(content),
            sha256=digest,
            storage_key=key,
            camt_version=CSV_CAMT_VERSION,
            message_id=_cut(f"CSV-{parsed.detected_bank}", 128),
            uploaded_by_user_id=uploaded_by_user_id,
        )
        db.add(archived)
        await db.flush()

        lines_new = sum(1 for _, _, st in planned if st == "ny")
        lines_known = len(planned) - lines_new
        stmt_ref = (
            _cut(
                f"CSV-{parsed.from_date.isoformat()}-{parsed.to_date.isoformat()}",
                128,
            )
            or "CSV"
        )
        row = BankStatement(
            company_id=company.id,
            file_id=archived.id,
            bank_account_id=account.id,
            statement_ref=stmt_ref,
            from_date=parsed.from_date,
            to_date=parsed.to_date,
            opening_balance=opening_bal if parsed.has_verified_balance else ZERO,
            closing_balance=closing_bal if parsed.has_verified_balance else ZERO,
            has_verified_balance=parsed.has_verified_balance,
            lines_new=lines_new,
            lines_known=lines_known,
        )
        row.bank_account = account
        row.file = archived
        db.add(row)
        await db.flush()

        for dedup_key, entry, row_status in planned:
            if row_status != "ny":
                continue
            db.add(
                BankStatementLine(
                    company_id=company.id,
                    statement_id=row.id,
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
        await db.flush()
    except IntegrityError as error:
        try:
            await storage.delete(key)
        except Exception:
            logger.warning(
                "Could not clean up orphaned CSV bank statement blob %s", key, exc_info=True
            )
        raise BankStatementConflictError(
            "en annen import av den samme kontoen ble lagret samtidig. Prøv igjen"
        ) from error
    except Exception:
        try:
            await storage.delete(key)
        except Exception:
            logger.warning(
                "Could not clean up orphaned CSV bank statement blob %s", key, exc_info=True
            )
        raise

    return ImportResult(
        file=archived,
        statements=[row],
        already_imported=False,
        skipped_unbooked=parsed.skipped_unbooked,
    )


def _cut(value: str | None, length: int) -> str | None:
    return value[:length] if value else None


async def _held_lines(
    db: AsyncSession, bank_account_pk: int, keys: Sequence[str]
) -> dict[str, BankStatementLine]:
    if not keys:
        return {}
    rows = await db.scalars(
        select(BankStatementLine).where(
            BankStatementLine.bank_account_id == bank_account_pk,
            BankStatementLine.dedup_key.in_(list(set(keys))),
        )
    )
    return {line.dedup_key: line for line in rows}


def _assert_same(
    key: str,
    entry: camt.ParsedEntry,
    booking_date: date,
    amount: Decimal,
    direction: CashFlowDirection,
) -> None:
    """A line we already hold must say what it said the first time.

    Only reachable for a bank reference: a fingerprint *is* those fields, so a
    changed one is a different fingerprint and simply a new line.
    """
    if (entry.booking_date, entry.amount, entry.direction) == (booking_date, amount, direction):
        return
    reference = key.removeprefix("ref:")
    raise BankStatementConflictError(
        f"bankreferansen {reference} er allerede importert med {direction.value} {amount} "
        f"kroner bokført {booking_date.isoformat()}, men denne filen sier "
        f"{entry.direction.value} {entry.amount} kroner bokført {entry.booking_date.isoformat()}. "
        "Filen er ikke importert. Kontakt banken om utskriften er rettet"
    )
