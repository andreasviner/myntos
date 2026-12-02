"""Importing bank statements and reconciling the register against them.

The register used to be typed twice: once by the bank, once by the person
reading the bank's screen into Myntos. This turns the bank's half into data. A
camt.053 file is read (:mod:`.camt`), checked to add up, archived whole, and its
lines are set beside the vouchers already posted, so that each movement of
money is either explained by an entry in the books or visibly not.

Like every service here, nothing commits: the request owns the transaction, so
an import is all of its statements or none of them, and posting a voucher from
a line and linking the line to it cannot half-happen.

Every lookup filters on ``company.id``, for the reason
docs/company-isolation.md gives: two companies in the same account both pass
the membership check, and an id in a path is only ever as safe as the WHERE
clause that reads it.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload
from sqlalchemy.sql.base import ExecutableOption
from sqlalchemy.sql.elements import ColumnElement

from myntos.core.clock import utc_now
from myntos.domain.bank import camt, matching
from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankLineNotFoundError,
    BankMatchMismatchError,
    BankStatementConflictError,
    BankStatementNotFoundError,
    InvalidBankStatementError,
    UnknownStatementAccountError,
    UnsupportedStatementCurrencyError,
    VoucherAlreadyMatchedError,
)
from myntos.domain.bank.models import (
    BankLineVoucherMatch,
    BankStatement,
    BankStatementFile,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import BankVoucherSplitLine
from myntos.domain.bilag.errors import DocumentTooLargeError
from myntos.domain.bilag.models import MAX_ATTACHMENT_BYTES
from myntos.domain.bilag.service import sanitise_filename
from myntos.domain.faktura import payments as faktura_payments
from myntos.domain.faktura.models import SalesDocument
from myntos.domain.faktura.service import get_document
from myntos.domain.ledger import cashflow, period_locks
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger.bankkonto import format_bank_account
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT, CASH_ACCOUNT
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    BankAccountNotFoundError,
    ClosedFinancialYearError,
    InactiveAccountError,
)
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    CompanyBankAccount,
    FinancialYear,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.service import CompositePart, PaymentMethod
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.leverandor.models import SupplierInvoice
from myntos.integrations import norgesbank
from myntos.storage.base import DocumentStorage

logger = logging.getLogger(__name__)

XML_CONTENT_TYPE = "application/xml"
_FALLBACK_FILENAME = "kontoutskrift.xml"

MATCH_CONFIRMED = "bekreftet"
MATCH_CREATED = "opprettet"
MATCH_MULTI_VOUCHER = "flere_bilag"
MATCH_SPLIT_VOUCHER = "splittet_bilag"
MAX_MULTI_VOUCHER_MATCHES = 100
_ORE = Decimal("0.01")


def is_line_matched_clause() -> ColumnElement[bool]:
    """SQL predicate matching lines reconciled to one, several, or a split voucher."""
    return or_(
        BankStatementLine.transaction_pk.is_not(None),
        select(BankLineVoucherMatch.id)
        .where(BankLineVoucherMatch.bank_line_id == BankStatementLine.id)
        .exists(),
        select(BankVoucherSplitLine.id)
        .where(BankVoucherSplitLine.bank_line_id == BankStatementLine.id)
        .exists(),
    )


def bank_movement(voucher: Transaction) -> Decimal | None:
    """Signed net bank-account movement of ``voucher`` (positive = inn, negative = ut).

    Counts lines booked against ``1920`` (:data:`BANK_ACCOUNT`) or any account
    marked ``is_bank_account`` in the company's chart of accounts. Returns
    ``None`` when the voucher has no bank-account lines or their net movement
    cancels to zero.
    """
    has_bank_line = False
    net = ZERO
    for tx_line in voucher.lines:
        if tx_line.account.account_number == BANK_ACCOUNT or tx_line.account.is_bank_account:
            has_bank_line = True
            net += tx_line.debit - tx_line.credit
    if not has_bank_line or net == ZERO:
        return None
    return net.quantize(_ORE)


def _line_load_options() -> tuple[ExecutableOption, ...]:
    return (
        selectinload(BankStatementLine.transaction),
        selectinload(BankStatementLine.voucher_matches)
        .selectinload(BankLineVoucherMatch.transaction)
        .selectinload(Transaction.lines)
        .selectinload(TransactionLine.account),
    )


@dataclass(frozen=True)
class UnmatchedBankVoucher:
    """An existing posted bank voucher not yet reconciled to any bank statement line."""

    voucher_id: int
    voucher_no: str
    occurred_on: date
    description: str
    amount: Decimal
    direction: CashFlowDirection
    bank_account: str
    party_name: str | None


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
                        bank_reference=_cut(entry.bank_reference, 128),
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


# --- Reading -----------------------------------------------------------------------


async def list_statements(
    db: AsyncSession, *, company: Company, limit: int = 100
) -> list[BankStatement]:
    """Imported statements, the most recent period first."""
    rows = await db.scalars(
        select(BankStatement)
        .where(BankStatement.company_id == company.id)
        .options(selectinload(BankStatement.file), selectinload(BankStatement.bank_account))
        .order_by(BankStatement.to_date.desc(), BankStatement.id.desc())
        .limit(limit)
    )
    return list(rows)


async def get_statement(db: AsyncSession, *, company: Company, statement_pk: int) -> BankStatement:
    statement = await db.scalar(
        select(BankStatement)
        .where(BankStatement.id == statement_pk, BankStatement.company_id == company.id)
        .options(selectinload(BankStatement.file), selectinload(BankStatement.bank_account))
    )
    if statement is None:
        raise BankStatementNotFoundError("finner ikke kontoutskriften")
    return statement


async def get_line(
    db: AsyncSession, *, company: Company, line_pk: int, for_update: bool = False
) -> BankStatementLine:
    """One of this company's bank lines, or :class:`BankLineNotFoundError`."""
    stmt = (
        select(BankStatementLine)
        .where(BankStatementLine.id == line_pk, BankStatementLine.company_id == company.id)
        .options(*_line_load_options())
    )
    if for_update:
        stmt = stmt.with_for_update()
    line = await db.scalar(stmt)
    if line is None:
        raise BankLineNotFoundError("finner ikke banklinjen")
    return line


async def list_lines(
    db: AsyncSession,
    *,
    company: Company,
    matched: bool | None = None,
    statement_pk: int | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[BankStatementLine]:
    """Bank lines, newest booking first. ``matched`` narrows to one side."""
    query = (
        select(BankStatementLine)
        .where(BankStatementLine.company_id == company.id)
        .options(*_line_load_options())
    )
    if matched is True:
        query = query.where(is_line_matched_clause())
    elif matched is False:
        query = query.where(~is_line_matched_clause())
    if statement_pk is not None:
        query = query.where(BankStatementLine.statement_id == statement_pk)
    rows = await db.scalars(
        query.order_by(BankStatementLine.booking_date.desc(), BankStatementLine.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows)


async def reversed_vouchers(db: AsyncSession, voucher_pks: Sequence[int]) -> set[int]:
    """Which of ``voucher_pks`` have been reversed since.

    A line matched to a voucher that was later reversed is no longer explained
    by anything that stands, and the page has to be able to say so. The link is
    left in place rather than cleared behind the person's back: it was true when
    it was made, and the reversal is the event worth showing.
    """
    if not voucher_pks:
        return set()
    rows = await db.scalars(
        select(Transaction.reverses_transaction_pk).where(
            Transaction.reverses_transaction_pk.in_(list(voucher_pks))
        )
    )
    return {pk for pk in rows if pk is not None}


@dataclass(frozen=True)
class InvoiceHint:
    """An issued invoice whose KID a bank line carries, and what is left on it."""

    document_id: int
    document_number: str | None
    buyer_name: str
    # What the customer still owes, so the page offers to register the line as
    # a payment only while there is something to pay.
    outstanding: Decimal
    state: faktura_payments.PaymentState


async def invoices_by_kid(
    db: AsyncSession, *, company: Company, kids: Sequence[str]
) -> dict[str, InvoiceHint]:
    """Issued invoices this company holds, keyed by the KID they were issued with.

    A KID is the one piece of a bank line that identifies a document rather
    than resembling one, so when an incoming payment carries an invoice's KID
    the page says which invoice, and offers to register the line as its
    payment (:func:`settle_invoice_from_line`). A pointer, not a posting: the
    person presses the button, because a KID typed by hand can be on two
    invoices and a customer can pay the wrong one.
    """
    wanted = sorted({kid for kid in kids if kid})
    if not wanted:
        return {}
    documents = list(
        await db.scalars(
            select(SalesDocument)
            .where(
                SalesDocument.company_id == company.id,
                SalesDocument.payment_reference.in_(wanted),
                SalesDocument.document_number.is_not(None),
            )
            .options(selectinload(SalesDocument.lines))
        )
    )
    settled = await faktura_payments.settlements(db, company=company, documents=documents)
    hints: dict[str, InvoiceHint] = {}
    for doc in documents:
        settlement = settled.get(doc.id)
        if doc.payment_reference is None or settlement is None:
            continue
        hints[doc.payment_reference] = InvoiceHint(
            document_id=doc.id,
            document_number=doc.document_number,
            buyer_name=doc.buyer_name,
            outstanding=settlement.outstanding,
            state=settlement.state,
        )
    return hints


# --- Suggestions -------------------------------------------------------------------


def facts(line: BankStatementLine) -> matching.LineFacts:
    return matching.LineFacts(
        booking_date=line.booking_date,
        amount=line.amount,
        direction=line.direction,
        counterparty_name=line.counterparty_name,
        remittance=line.remittance,
        kid=line.kid,
        additional_info=line.additional_info,
    )


async def _candidates(
    db: AsyncSession, company: Company, *, earliest: date, latest: date
) -> list[matching.Candidate]:
    """Posted bank vouchers in the window that nothing has claimed yet.

    Three things take a voucher out of the running, each for the reason the
    register's own summary gives for leaving it out of the figures: it is a
    reversal, it has been reversed, or it already explains another bank line.
    What is left is a voucher that still stands and is still unexplained.
    """
    reversal = aliased(Transaction, name="cancelling_voucher")
    claimed = (
        select(BankStatementLine.transaction_pk)
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    claimed_multi = (
        select(BankLineVoucherMatch.transaction_pk)
        .where(BankLineVoucherMatch.company_id == company.id)
        .scalar_subquery()
    )
    claimed_split = (
        select(BankVoucherSplitLine.transaction_pk)
        .where(BankVoucherSplitLine.company_id == company.id)
        .scalar_subquery()
    )
    rows = await db.scalars(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date >= earliest,
            Transaction.transaction_date <= latest,
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id).where(reversal.reverses_transaction_pk == Transaction.id).exists(),
            Transaction.id.not_in(claimed),
            Transaction.id.not_in(claimed_multi),
            Transaction.id.not_in(claimed_split),
        )
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
        )
    )
    found: list[matching.Candidate] = []
    for transaction in rows:
        view = ledger_service.describe(transaction)
        # Only money that went through the bank can be the booking of a bank
        # line. A cash receipt for the same amount on the same day is a
        # coincidence the register must not offer. 1920 alone, not every
        # account marked as a bank account: a statement belongs to a
        # kontonummer, and nothing yet says which ledger account that
        # kontonummer's money is booked on (docs/integrations/bank.md).
        if view is None or view.payment_account != BANK_ACCOUNT:
            continue
        found.append(
            matching.Candidate(
                voucher_id=view.id,
                voucher_no=view.voucher_no,
                occurred_on=view.occurred_on,
                gross_amount=view.gross_amount,
                direction=view.direction,
                description=view.description,
                party_name=view.party_name,
                type_code=view.type_code,
            )
        )
    return found


async def suggest(
    db: AsyncSession, *, company: Company, lines: Sequence[BankStatementLine]
) -> dict[int, list[matching.Suggestion]]:
    """Ranked candidate vouchers for each unmatched line, in one query.

    One fetch over the union of the lines' windows rather than one per line:
    a page of two hundred lines must not be two hundred queries.
    """
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    earliest = min(line.booking_date for line in open_lines) - matching.WINDOW_BEFORE
    latest = max(line.booking_date for line in open_lines) + matching.WINDOW_AFTER
    candidates = await _candidates(db, company, earliest=earliest, latest=latest)
    return {line.id: matching.rank(facts(line), candidates) for line in open_lines}


async def suggest_supplier_invoices(
    db: AsyncSession, *, company: Company, lines: Sequence[BankStatementLine]
) -> dict[int, list[matching.SupplierInvoiceSuggestion]]:
    """Ranked open supplier invoices for each unmatched outgoing bank line."""
    outgoing = [
        line for line in lines if not line.is_matched and line.direction is CashFlowDirection.UT
    ]
    if not outgoing:
        return {}
    open_bills = await leverandor_service.open_supplier_invoices(db, company=company)
    if not open_bills:
        return {}
    candidates = [
        matching.SupplierInvoiceCandidate(
            supplier_invoice_id=inv.id,
            invoice_number=inv.invoice_number,
            supplier_name=inv.party.name,
            invoice_date=inv.invoice_date,
            due_date=inv.due_date,
            gross_amount=inv.gross_amount,
            outstanding=st.outstanding,
            payment_reference=inv.payment_reference,
            payment_state=st.payment_state.value,
        )
        for inv, st in open_bills
    ]
    return {line.id: matching.rank_supplier_invoices(facts(line), candidates) for line in outgoing}


# --- Reconciling -------------------------------------------------------------------


async def _assert_explains(db: AsyncSession, line: BankStatementLine, voucher: Transaction) -> None:
    """Refuse a voucher that cannot be the booking of ``line``.

    The same requirements :func:`matching.score` puts on a suggestion, checked
    again on confirm because the voucher id arrives from the browser and a
    suggestion is not a promise.
    """
    view = ledger_service.describe(voucher)
    if view is None or view.payment_account != BANK_ACCOUNT:
        raise BankMatchMismatchError(
            "bilaget er ikke ført mot bankkontoen (1920), så det kan ikke være banklinjens føring"
        )
    if view.is_reversal or await reversed_vouchers(db, [voucher.id]):
        raise BankMatchMismatchError(
            "bilaget er reversert, eller er selv en reversering, og forklarer ikke lenger "
            "noen bevegelse på kontoen"
        )
    if view.direction is not line.direction or view.gross_amount != line.amount:
        raise BankMatchMismatchError(
            f"bilaget gjelder {view.direction.value} {view.gross_amount} kroner, mens "
            f"banklinjen er {line.direction.value} {line.amount} kroner. Beløpet må være "
            "det samme"
        )


async def _link(
    db: AsyncSession,
    line: BankStatementLine,
    voucher: Transaction,
    *,
    kind: str,
    user_id: int | None,
) -> BankStatementLine:
    owner = await db.scalar(
        select(BankStatementLine.id).where(BankStatementLine.transaction_pk == voucher.id)
    )
    if owner is not None and owner != line.id:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
        )
    multi_owner = await db.scalar(
        select(BankLineVoucherMatch.bank_line_id).where(
            BankLineVoucherMatch.transaction_pk == voucher.id
        )
    )
    if multi_owner is not None:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
        )
    split_owner = await db.scalar(
        select(BankVoucherSplitLine.bank_line_id).where(
            BankVoucherSplitLine.transaction_pk == voucher.id
        )
    )
    if split_owner is not None:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot flere banklinjer"
        )
    line.transaction_pk = voucher.id
    line.transaction = voucher
    line.match_kind = kind
    line.matched_at = utc_now()
    line.matched_by_user_id = user_id
    try:
        await db.flush()
    except IntegrityError as error:
        # Two people confirming the same voucher against two lines at once.
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
        ) from error
    return line


async def confirm_match(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    voucher_pk: int,
    user_id: int | None,
) -> BankStatementLine:
    """Record that ``voucher_pk`` is the booking of the bank line.

    A link and nothing else: the voucher is read, never written. The voucher is
    looked up through the company like every other sub-resource, so a voucher id
    from the company next door is not found rather than linked.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    await _assert_explains(db, line, voucher)
    return await _link(db, line, voucher, kind=MATCH_CONFIRMED, user_id=user_id)


async def list_unmatched_bank_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    direction: CashFlowDirection | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    limit: int = 200,
) -> list[UnmatchedBankVoucher]:
    """Standing posted bank vouchers in ``company`` not yet linked to any bank line.

    Counts vouchers with a non-zero net movement on ``1920`` or any account
    marked ``is_bank_account`` in the chart of accounts. Excludes reversals,
    reversed vouchers, and vouchers already matched via either 1:1 or
    multi-voucher reconciliation.
    """
    reversal = aliased(Transaction, name="cancelling_voucher")
    claimed = (
        select(BankStatementLine.transaction_pk)
        .where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    claimed_multi = (
        select(BankLineVoucherMatch.transaction_pk)
        .where(BankLineVoucherMatch.company_id == company.id)
        .scalar_subquery()
    )
    claimed_split = (
        select(BankVoucherSplitLine.transaction_pk)
        .where(BankVoucherSplitLine.company_id == company.id)
        .scalar_subquery()
    )
    query = (
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id).where(reversal.reverses_transaction_pk == Transaction.id).exists(),
            Transaction.id.not_in(claimed),
            Transaction.id.not_in(claimed_multi),
            Transaction.id.not_in(claimed_split),
        )
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
        )
        .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
    )
    if from_date is not None:
        query = query.where(Transaction.transaction_date >= from_date)
    if to_date is not None:
        query = query.where(Transaction.transaction_date <= to_date)

    rows = await db.scalars(query)
    found: list[UnmatchedBankVoucher] = []
    for voucher in rows:
        movement = bank_movement(voucher)
        if movement is None:
            continue
        voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT
        if direction is not None and voucher_dir is not direction:
            continue
        bank_acc = next(
            (
                tx_line.account.account_number
                for tx_line in voucher.lines
                if tx_line.account.account_number == BANK_ACCOUNT or tx_line.account.is_bank_account
            ),
            BANK_ACCOUNT,
        )
        party_name = next(
            (tx_line.party.name for tx_line in voucher.lines if tx_line.party is not None),
            None,
        )
        found.append(
            UnmatchedBankVoucher(
                voucher_id=voucher.id,
                voucher_no=voucher.transaction_id,
                occurred_on=voucher.transaction_date,
                description=voucher.description,
                amount=abs(movement).quantize(_ORE),
                direction=voucher_dir,
                bank_account=bank_acc,
                party_name=party_name,
            )
        )
        if len(found) >= limit:
            break
    return found


async def match_multiple_vouchers(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    voucher_pks: Sequence[int],
    user_id: int | None,
) -> BankStatementLine:
    """Reconcile one bank statement line against two or more existing posted vouchers.

    Every voucher is looked up inside ``company`` before judging line state or
    period locks so a sibling company's voucher id always answers 404.
    Validates period locks and open financial year on ``line.booking_date``,
    that every voucher is posted, standing (neither a reversal nor reversed),
    not already matched to any bank line, moves money in ``line.direction`` on
    ``1920`` or a bank-marked account, and that the exact ``Decimal`` sum of
    the selected vouchers' bank movements equals ``line.amount``.
    """
    if len(voucher_pks) > MAX_MULTI_VOUCHER_MATCHES:
        raise BankMatchMismatchError(
            f"en banklinje kan kobles mot høyst {MAX_MULTI_VOUCHER_MATCHES} bilag samtidig"
        )
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)

    # Resolve every unique voucher inside ``company`` first so foreign ids
    # always answer 404 regardless of line state or duplicate/count errors.
    unique_pks = list(dict.fromkeys(voucher_pks))
    vouchers: list[Transaction] = []
    for voucher_pk in unique_pks:
        vouchers.append(
            await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
        )

    if len(unique_pks) != len(voucher_pks):
        raise BankMatchMismatchError(
            "samme bilag kan ikke velges to ganger for den samme banklinjen"
        )
    if len(vouchers) < 2:
        raise BankMatchMismatchError("velg minst to bilag for å koble en banklinje til flere bilag")
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")

    await period_locks.require_period_open(db, company=company, on=line.booking_date)
    financial_year = await db.scalar(
        select(FinancialYear).where(
            FinancialYear.company_id == company.id,
            FinancialYear.year == line.booking_date.year,
        )
    )
    if financial_year is not None and financial_year.closed_at is not None:
        raise ClosedFinancialYearError(
            f"regnskapsåret {line.booking_date.year} er avsluttet. "
            "Gjenåpne året under Årsavslutning før banklinjen kan avstemmes"
        )

    rev_ids = await reversed_vouchers(db, unique_pks)
    for voucher in vouchers:
        if voucher.posted_at is None:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} er ikke bokført og kan ikke avstemmes mot banken"
            )
        if voucher.reverses_transaction_pk is not None or voucher.id in rev_ids:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} er reversert, eller er selv en reversering, "
                "og forklarer ikke lenger noen bevegelse på kontoen"
            )

    already_single = set(
        await db.scalars(
            select(BankStatementLine.transaction_pk).where(
                BankStatementLine.transaction_pk.in_(unique_pks)
            )
        )
    )
    already_multi = set(
        await db.scalars(
            select(BankLineVoucherMatch.transaction_pk).where(
                BankLineVoucherMatch.transaction_pk.in_(unique_pks)
            )
        )
    )
    already_split = set(
        await db.scalars(
            select(BankVoucherSplitLine.transaction_pk).where(
                BankVoucherSplitLine.transaction_pk.in_(unique_pks)
            )
        )
    )
    already_matched = already_single | already_multi | already_split
    for voucher in vouchers:
        if voucher.id in already_matched:
            raise VoucherAlreadyMatchedError(
                f"bilag {voucher.transaction_id} er allerede avstemt mot en annen banklinje"
            )

    expected_signed = (
        line.amount if line.direction is CashFlowDirection.INN else -line.amount
    ).quantize(_ORE)
    total_signed = ZERO
    for voucher in vouchers:
        movement = bank_movement(voucher)
        if movement is None:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} har ingen bevegelse på bankkonto (1920 eller "
                "bankmerket konto), så det kan ikke kobles mot banklinjen"
            )
        voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT
        if voucher_dir is not line.direction:
            raise BankMatchMismatchError(
                f"bilag {voucher.transaction_id} gjelder {voucher_dir.value} "
                f"{_kroner(abs(movement))} kr, mens banklinjen er {line.direction.value} "
                f"{_kroner(line.amount)} kr. Alle bilag må ha samme retning som banklinjen"
            )
        total_signed += movement

    total_signed = total_signed.quantize(_ORE)
    if total_signed != expected_signed:
        chosen_kr = _kroner(abs(total_signed))
        raise BankMatchMismatchError(
            f"summen av de valgte bilagene ({line.direction.value} {chosen_kr} kr) "
            f"stemmer ikke med banklinjen ({line.direction.value} {_kroner(line.amount)} kr). "
            "Beløpet må gå opp på øret"
        )

    now = utc_now()
    for voucher in vouchers:
        link = BankLineVoucherMatch(
            company_id=company.id,
            bank_line_id=line.id,
            transaction_pk=voucher.id,
            matched_at=now,
            matched_by_user_id=user_id,
        )
        link.transaction = voucher
        line.voucher_matches.append(link)
    line.match_kind = MATCH_MULTI_VOUCHER
    line.matched_at = now
    line.matched_by_user_id = user_id
    try:
        await db.flush()
    except IntegrityError as error:
        raise VoucherAlreadyMatchedError(
            "ett av bilagene ble avstemt mot en annen banklinje samtidig"
        ) from error
    return line


async def remove_match(db: AsyncSession, *, company: Company, line_pk: int) -> BankStatementLine:
    """Undo a reconciliation. The voucher(s) stay exactly as they were.

    Allowed because the link is our claim and not the ledger's: a match
    confirmed against the wrong one of two identical payments is a mistake in
    the reconciliation, and it is corrected by moving the link. A voucher that
    was *posted* from the line stays posted; if that is what was wrong, the
    register's reversal is the way to undo it.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.match_kind == MATCH_SPLIT_VOUCHER:
        split_row = await db.scalar(
            select(BankVoucherSplitLine).where(
                BankVoucherSplitLine.company_id == company.id,
                BankVoucherSplitLine.bank_line_id == line.id,
            )
        )
        if split_row is not None:
            sibling_line_ids = list(
                await db.scalars(
                    select(BankVoucherSplitLine.bank_line_id).where(
                        BankVoucherSplitLine.company_id == company.id,
                        BankVoucherSplitLine.transaction_pk == split_row.transaction_pk,
                    )
                )
            )
            await db.execute(
                delete(BankVoucherSplitLine).where(
                    BankVoucherSplitLine.company_id == company.id,
                    BankVoucherSplitLine.transaction_pk == split_row.transaction_pk,
                )
            )
            siblings = list(
                await db.scalars(
                    select(BankStatementLine).where(
                        BankStatementLine.company_id == company.id,
                        BankStatementLine.id.in_(sibling_line_ids),
                    )
                )
            )
            for sibling in siblings:
                sibling.match_kind = None
                sibling.matched_at = None
                sibling.matched_by_user_id = None
    line.transaction_pk = None
    line.transaction = None
    line.voucher_matches.clear()
    line.match_kind = None
    line.matched_at = None
    line.matched_by_user_id = None
    await db.flush()
    return line


async def create_entry_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    type_code: str,
    description: str,
    tax_code: str | None,
    party_pk: int | None,
    dimension_value_ids: Sequence[int] = (),
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, Transaction]:
    """Post a voucher for an unexplained bank line, and link the two.

    Through :func:`myntos.domain.ledger.service.record_cash_flow`, the same
    function the register's own form uses, so the type catalogue decides the
    account and the VAT treatment exactly as it does there. A second posting
    path for bank lines would be a second place for the VAT rules to drift.

    What the bank states is not the person's to change: the amount, the date
    and the direction come from the line. The type has to agree with the
    direction, because a money-in category on a payment out would post the
    double entry backwards.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    entry_type = cashflow.get_type(type_code)
    if entry_type.direction is not line.direction:
        wanted = "en innbetaling" if line.direction is CashFlowDirection.INN else "en utbetaling"
        raise BankMatchMismatchError(
            f"«{entry_type.label}» går feil vei: banklinjen er {wanted}. Velg en type for "
            f"{'penger inn' if line.direction is CashFlowDirection.INN else 'penger ut'}"
        )
    transaction = await ledger_service.record_cash_flow(
        db,
        company=company,
        type_code=type_code,
        occurred_on=line.booking_date,
        gross_amount=line.amount,
        description=description,
        tax_code=tax_code,
        payment_method=PaymentMethod.BANK,
        party_pk=party_pk,
        dimension_value_ids=dimension_value_ids,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, transaction


def _kroner(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):,.2f}".replace(",", " ").replace(".", ",")


async def create_composite_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    description: str,
    parts: Sequence[tuple[CompositePart, CashFlowDirection | None]],
    party_pk: int | None,
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, Transaction]:
    """Split a bank statement line straight into a composite voucher and reconcile it.

    Covers farm settlements (Tine, Fatland, Felleskjøpet) and payment-service
    payouts (Vipps, Stripe) where several sales, fees, levies, or set-offs net
    into one bank movement. Validates that the net signed cash effect of the
    lines equals the bank line's signed amount to the exact øre, posts through
    :func:`myntos.domain.ledger.service.record_composite` dated on
    ``line.booking_date``, and links the bank line atomically as ``opprettet``.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")

    net_signed = ZERO
    built_parts: list[CompositePart] = []
    for part, declared_direction in parts:
        entry_type = cashflow.get_type(part.type_code)
        if declared_direction is not None and declared_direction is not entry_type.direction:
            raise BankMatchMismatchError(
                f"retningen på linjen for «{entry_type.label}» stemmer ikke med kategorien "
                f"({entry_type.direction.value})"
            )
        gross = ledger_service._check_gross(part.gross_amount)
        net_signed += gross if entry_type.direction is CashFlowDirection.INN else -gross
        built_parts.append(part)

    expected_signed = line.amount if line.direction is CashFlowDirection.INN else -line.amount
    if net_signed != expected_signed:
        actual_dir = "inn" if net_signed >= ZERO else "ut"
        raise BankMatchMismatchError(
            f"nettobeløpet av linjene ({actual_dir} {_kroner(abs(net_signed))} kr) stemmer ikke "
            f"med banklinjen ({line.direction.value} {_kroner(line.amount)} kr). Summen må gå opp "
            "på øret"
        )

    transaction = await ledger_service.record_composite(
        db,
        company=company,
        occurred_on=line.booking_date,
        description=description,
        parts=built_parts,
        payment_method=PaymentMethod.BANK,
        party_pk=party_pk,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, transaction


async def settle_invoice_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    document_pk: int,
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, SalesDocument, Transaction]:
    """Register a customer's payment of an invoice from the bank line that shows it.

    Through :func:`myntos.domain.faktura.payments.register_payment`, the same
    function the invoice's own «Registrer innbetaling» uses, so the same
    refusals hold: an invoice not issued, credited or already paid, and more
    than is left on it. The line gives the date and the amount, as it does for
    :func:`create_entry_from_line`: what the bank states is not the person's
    to change. The person gives only which invoice. The line's KID usually says
    that already (:func:`invoices_by_kid`), but a customer who left the KID out
    still paid, so any incoming line may pay any open invoice.

    The line is linked to the voucher as ``opprettet``, as a voucher posted
    from it always is.
    """
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    # Both ids are looked up before either is judged, so another company's
    # invoice is "not found" whatever state this company's line is in, rather
    # than refused as a mismatch that says nothing about whose invoice it was.
    document = await get_document(db, company=company, document_pk=document_pk)
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    if line.direction is not CashFlowDirection.INN:
        raise BankMatchMismatchError(
            "banklinjen er en utbetaling, og en kunde som betaler en faktura, gir penger inn"
        )
    if document.currency_code != "NOK":
        raise BankMatchMismatchError(
            f"faktura {document.document_number} er utstedt i {document.currency_code}. "
            "Registrer innbetalingen direkte på fakturaen slik at både NOK-beløp og oppgjort "
            "valutabeløp blir ført med riktig agio/disagio"
        )
    document, transaction = await faktura_payments.register_payment(
        db,
        company=company,
        document_pk=document_pk,
        paid_on=line.booking_date,
        amount=line.amount,
        payment_method=PaymentMethod.BANK,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, document, transaction


async def settle_supplier_invoice_from_line(
    db: AsyncSession,
    *,
    company: Company,
    line_pk: int,
    supplier_invoice_pk: int,
    created_by_user_id: int | None,
) -> tuple[BankStatementLine, SupplierInvoice, Transaction]:
    """Register a bank line as payment of an open supplier invoice or refund of a credit note."""
    line = await get_line(db, company=company, line_pk=line_pk, for_update=True)
    # Look up both ids inside company before checking state or direction, so a
    # sibling company's id always answers 404.
    invoice = await leverandor_service.get_supplier_invoice(
        db, company=company, supplier_invoice_id=supplier_invoice_pk
    )
    if line.is_matched:
        raise BankLineAlreadyMatchedError("banklinjen er allerede avstemt")
    expected_direction = CashFlowDirection.INN if invoice.is_credit_note else CashFlowDirection.UT
    if line.direction is not expected_direction:
        if invoice.is_credit_note:
            raise BankMatchMismatchError(
                "banklinjen er en utbetaling, mens en tilbakebetaling av leverandørkreditnota "
                "gir penger inn"
            )
        raise BankMatchMismatchError(
            "banklinjen er en innbetaling, og betaling av en leverandørfaktura gir penger ut"
        )
    if invoice.currency != "NOK":
        raise BankMatchMismatchError(
            f"leverandørfaktura {invoice.invoice_number} er i {invoice.currency}. "
            "Registrer betalingen direkte på leverandørfakturaen slik at både NOK-beløp og "
            "oppgjort valutabeløp blir ført med riktig agio/disagio"
        )
    invoice, transaction, _ = await leverandor_service.register_payment(
        db,
        company=company,
        supplier_invoice_id=supplier_invoice_pk,
        paid_on=line.booking_date,
        amount=line.amount,
        payment_method=PaymentMethod.BANK,
        created_by_user_id=created_by_user_id,
    )
    await _link(db, line, transaction, kind=MATCH_CREATED, user_id=created_by_user_id)
    return line, invoice, transaction


# --- Multi-bank-account GL mapping & balance comparison (#73) ---------------------

BalanceCheckStatus = Literal["avstemt", "avvik", "mangler_utskrift"]


@dataclass(frozen=True)
class BankAccountBalanceComparison:
    """Comparison between a company bank account's latest statement and its mapped GL account."""

    company_id: int
    bank_account_id: int
    account: str
    label: str | None
    currency: str
    ledger_account_number: str
    ledger_account_description: str | None
    as_of: date
    gl_balance: Decimal
    statement_closing_balance: Decimal | None
    statement_date: date | None
    statement_id: int | None
    difference: Decimal | None
    unmatched_line_count: int
    status: BalanceCheckStatus


@dataclass(frozen=True)
class SplitVoucherResult:
    """One posted bank voucher reconciled across two or more bank statement lines."""

    voucher: Transaction
    direction: CashFlowDirection
    total_amount: Decimal
    lines: tuple[BankStatementLine, ...]
    splits: tuple[BankVoucherSplitLine, ...]


async def update_bank_account_gl_mapping(
    db: AsyncSession,
    *,
    company: Company,
    bank_account_pk: int,
    ledger_account_number: str | None,
    currency: str | None = None,
) -> CompanyBankAccount:
    """Map a company's physical bank account to a GL account (default 1920) and currency.

    Validates that the bank account belongs to ``company`` (404 otherwise),
    that any named GL account exists in the company's chart of accounts, is
    active, and is a balance-sheet asset or liability account (e.g. ``1920``,
    ``1921``, ``1925``, or ``2390`` driftskreditt). Non-default mapped accounts
    are also flagged ``is_bank_account = True`` so bank matching and cash-flow
    summaries count their movements consistently.
    """
    bank_account = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == bank_account_pk,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if bank_account is None:
        raise BankAccountNotFoundError("finner ikke bankkontoen")

    cleaned_gl = ledger_account_number.strip() if ledger_account_number is not None else None
    if cleaned_gl == "":
        cleaned_gl = None

    if cleaned_gl is not None:
        gl_account = await db.scalar(
            select(Account).where(
                Account.company_id == company.id,
                Account.account_number == cleaned_gl,
            )
        )
        if gl_account is None:
            raise AccountNotFoundError(f"finner ikke hovedbokskonto {cleaned_gl} i kontoplanen")
        if not gl_account.is_active:
            raise InactiveAccountError(
                f"hovedbokskonto {cleaned_gl} er deaktivert. Aktiver den i kontoplanen først"
            )
        if gl_account.account_type not in {AccountType.EIENDEL, AccountType.GJELD}:
            raise InvalidBankStatementError(
                f"konto {cleaned_gl} ({gl_account.description}) er ikke en balansekonto for bank "
                "eller driftskreditt. Velg en eiendels- eller gjeldskonto (for eksempel 1920, "
                "1921, 1925 eller 2390)"
            )
        if gl_account.account_number not in {BANK_ACCOUNT, CASH_ACCOUNT}:
            gl_account.is_bank_account = True

    if currency is not None:
        norm_ccy = currency.strip().upper()
        if norm_ccy not in camt.SUPPORTED_STATEMENT_CURRENCIES:
            raise UnsupportedStatementCurrencyError(
                f"valutaen {norm_ccy or '(tom)'} støttes ikke for bankkonto"
            )
        bank_account.currency = norm_ccy

    bank_account.ledger_account_number = cleaned_gl
    await db.flush()
    return bank_account


async def compare_bank_account_balance(
    db: AsyncSession,
    *,
    company: Company,
    bank_account_pk: int,
    as_of: date | None = None,
) -> BankAccountBalanceComparison:
    """Compare one bank account's latest statement closing balance against its mapped GL account."""
    bank_account = await db.scalar(
        select(CompanyBankAccount).where(
            CompanyBankAccount.id == bank_account_pk,
            CompanyBankAccount.company_id == company.id,
        )
    )
    if bank_account is None:
        raise BankAccountNotFoundError("finner ikke bankkontoen")
    return await _compare_single_account(
        db, company=company, bank_account=bank_account, as_of=as_of
    )


async def compare_all_bank_account_balances(
    db: AsyncSession,
    *,
    company: Company,
    as_of: date | None = None,
) -> list[BankAccountBalanceComparison]:
    """Compare every registered bank account on ``company`` against its mapped GL account."""
    accounts = list(
        await db.scalars(
            select(CompanyBankAccount)
            .where(CompanyBankAccount.company_id == company.id)
            .order_by(CompanyBankAccount.is_primary.desc(), CompanyBankAccount.id)
        )
    )
    results: list[BankAccountBalanceComparison] = []
    for bank_account in accounts:
        results.append(
            await _compare_single_account(
                db, company=company, bank_account=bank_account, as_of=as_of
            )
        )
    return results


async def _compare_single_account(
    db: AsyncSession,
    *,
    company: Company,
    bank_account: CompanyBankAccount,
    as_of: date | None,
) -> BankAccountBalanceComparison:
    stmt_query = select(BankStatement).where(
        BankStatement.company_id == company.id,
        BankStatement.bank_account_id == bank_account.id,
    )
    if as_of is not None:
        stmt_query = stmt_query.where(BankStatement.to_date <= as_of)
    latest_stmt = await db.scalar(
        stmt_query.order_by(BankStatement.to_date.desc(), BankStatement.id.desc()).limit(1)
    )

    cutoff = as_of or (
        latest_stmt.to_date if latest_stmt is not None else faktura_payments.today_in_norway()
    )
    gl_number = bank_account.effective_ledger_account
    gl_account = await db.scalar(
        select(Account).where(
            Account.company_id == company.id,
            Account.account_number == gl_number,
        )
    )

    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(TransactionLine.debit), ZERO),
                func.coalesce(func.sum(TransactionLine.credit), ZERO),
            )
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number == gl_number,
                Transaction.posted_at.is_not(None),
                Transaction.transaction_date <= cutoff,
            )
        )
    ).one()
    gl_balance = (Decimal(str(row[0])) - Decimal(str(row[1]))).quantize(_ORE)

    unmatched_count_raw = await db.scalar(
        select(func.count(BankStatementLine.id)).where(
            BankStatementLine.company_id == company.id,
            BankStatementLine.bank_account_id == bank_account.id,
            BankStatementLine.booking_date <= cutoff,
            ~is_line_matched_clause(),
        )
    )
    unmatched_count = int(unmatched_count_raw or 0)

    if latest_stmt is None:
        stmt_balance: Decimal | None = None
        stmt_date: date | None = None
        stmt_id: int | None = None
        difference: Decimal | None = None
        check_status: BalanceCheckStatus = "mangler_utskrift"
    else:
        stmt_balance = latest_stmt.closing_balance.quantize(_ORE)
        stmt_date = latest_stmt.to_date
        stmt_id = latest_stmt.id
        difference = (gl_balance - stmt_balance).quantize(_ORE)
        check_status = "avstemt" if difference == ZERO else "avvik"

    return BankAccountBalanceComparison(
        company_id=company.id,
        bank_account_id=bank_account.id,
        account=bank_account.account,
        label=bank_account.label,
        currency=bank_account.currency or camt.NOK,
        ledger_account_number=gl_number,
        ledger_account_description=gl_account.description if gl_account is not None else None,
        as_of=cutoff,
        gl_balance=gl_balance,
        statement_closing_balance=stmt_balance,
        statement_date=stmt_date,
        statement_id=stmt_id,
        difference=difference,
        unmatched_line_count=unmatched_count,
        status=check_status,
    )


async def split_voucher_across_lines(
    db: AsyncSession,
    *,
    company: Company,
    voucher_pk: int,
    line_pks: Sequence[int],
    user_id: int | None,
) -> SplitVoucherResult:
    """Reconcile ONE posted bank voucher across two or more bank statement lines.

    Validates company ownership on the voucher and every bank line first (so any
    sibling-company id answers 404), enforces period locks and open financial
    years on every line's ``booking_date``, checks that neither the voucher nor
    any line is already reconciled, and verifies that every line matches the
    voucher's direction and sums to the voucher's bank movement to the exact øre.
    """
    if len(line_pks) > MAX_MULTI_VOUCHER_MATCHES:
        raise BankMatchMismatchError(
            f"ett bilag kan fordeles på høyst {MAX_MULTI_VOUCHER_MATCHES} banklinjer samtidig"
        )

    # Resolve voucher and every line scoped to company first so foreign IDs always 404.
    voucher = await ledger_service.get_voucher(db, company=company, voucher_pk=voucher_pk)
    unique_line_pks = list(dict.fromkeys(line_pks))
    lines: list[BankStatementLine] = []
    for line_pk in unique_line_pks:
        lines.append(await get_line(db, company=company, line_pk=line_pk))

    if len(unique_line_pks) != len(line_pks):
        raise BankMatchMismatchError("samme banklinje kan ikke velges to ganger for ett bilag")
    if len(lines) < 2:
        raise BankMatchMismatchError(
            "velg minst to banklinjer for å fordele ett bilag på flere banklinjer"
        )

    if voucher.posted_at is None:
        raise BankMatchMismatchError(
            f"bilag {voucher.transaction_id} er ikke bokført og kan ikke avstemmes mot banken"
        )
    rev_ids = await reversed_vouchers(db, [voucher.id])
    if voucher.reverses_transaction_pk is not None or voucher.id in rev_ids:
        raise BankMatchMismatchError(
            f"bilag {voucher.transaction_id} er reversert, eller er selv en reversering, "
            "og forklarer ikke lenger noen bevegelse på kontoen"
        )

    movement = bank_movement(voucher)
    if movement is None:
        raise BankMatchMismatchError(
            f"bilag {voucher.transaction_id} har ingen bevegelse på bankkonto (1920 eller "
            "bankmerket konto), så det kan ikke fordeles på banklinjer"
        )
    voucher_dir = CashFlowDirection.INN if movement > ZERO else CashFlowDirection.UT

    # Check voucher is not already matched anywhere (1:1, 1:N, or N:1).
    already_single = await db.scalar(
        select(BankStatementLine.id).where(BankStatementLine.transaction_pk == voucher.id)
    )
    already_multi = await db.scalar(
        select(BankLineVoucherMatch.id).where(BankLineVoucherMatch.transaction_pk == voucher.id)
    )
    already_split = await db.scalar(
        select(BankVoucherSplitLine.id).where(BankVoucherSplitLine.transaction_pk == voucher.id)
    )
    if already_single is not None or already_multi is not None or already_split is not None:
        raise VoucherAlreadyMatchedError(
            f"bilag {voucher.transaction_id} er allerede avstemt mot banken"
        )

    # Check every selected bank line is unmatched and in an open period/year.
    already_split_lines = set(
        await db.scalars(
            select(BankVoucherSplitLine.bank_line_id).where(
                BankVoucherSplitLine.bank_line_id.in_(unique_line_pks)
            )
        )
    )
    for line in lines:
        if line.is_matched or line.id in already_split_lines:
            raise BankLineAlreadyMatchedError(f"banklinje {line.id} er allerede avstemt")
        await period_locks.require_period_open(db, company=company, on=line.booking_date)
        fy = await db.scalar(
            select(FinancialYear).where(
                FinancialYear.company_id == company.id,
                FinancialYear.year == line.booking_date.year,
            )
        )
        if fy is not None and fy.closed_at is not None:
            raise ClosedFinancialYearError(
                f"regnskapsåret {line.booking_date.year} er avsluttet. "
                "Gjenåpne året under Årsavslutning før banklinjene kan avstemmes"
            )
        if line.direction is not voucher_dir:
            raise BankMatchMismatchError(
                f"banklinje {line.id} går {line.direction.value}, men bilag "
                f"{voucher.transaction_id} gjelder {voucher_dir.value}. Alle linjer må ha samme "
                "retning som bilaget"
            )

    lines_sum = sum((line.amount for line in lines), ZERO).quantize(_ORE)
    expected_abs = abs(movement).quantize(_ORE)
    if lines_sum != expected_abs:
        raise BankMatchMismatchError(
            f"summen av de valgte banklinjene ({voucher_dir.value} {_kroner(lines_sum)} kr) "
            f"stemmer ikke med bilag {voucher.transaction_id} ({voucher_dir.value} "
            f"{_kroner(expected_abs)} kr). Beløpet må gå opp på øret"
        )

    now = utc_now()
    created_splits: list[BankVoucherSplitLine] = []
    for line in lines:
        split_row = BankVoucherSplitLine(
            company_id=company.id,
            transaction_pk=voucher.id,
            bank_line_id=line.id,
            allocated_amount=line.amount.quantize(_ORE),
            matched_at=now,
            matched_by_user_id=user_id,
        )
        db.add(split_row)
        created_splits.append(split_row)
        line.match_kind = MATCH_SPLIT_VOUCHER
        line.matched_at = now
        line.matched_by_user_id = user_id

    try:
        await db.flush()
    except IntegrityError as error:
        raise BankLineAlreadyMatchedError(
            "en av banklinjene ble avstemt samtidig. Prøv igjen"
        ) from error

    return SplitVoucherResult(
        voucher=voucher,
        direction=voucher_dir,
        total_amount=expected_abs,
        lines=tuple(lines),
        splits=tuple(created_splits),
    )
