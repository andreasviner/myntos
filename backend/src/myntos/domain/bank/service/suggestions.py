"""Reconciliation suggestions, PSD2 instruction linking, and candidate ranking."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.domain.bank import matching
from myntos.domain.bank.models import (
    BankLineTransferPair,
    BankLineVoucherMatch,
    BankStatementLine,
)
from myntos.domain.bank.payment_models import (
    BankConnectedAccount,
    BankConsent,
    BankConsentStatus,
    BankPaymentInstruction,
    BankPaymentKind,
    BankVoucherSplitLine,
)
from myntos.domain.ledger import service as ledger_service
from myntos.domain.ledger import vatstatus
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import BANK_ACCOUNT, CASH_ACCOUNT, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Company,
    CompanyBankAccount,
    Journal,
    Transaction,
    TransactionLine,
)
from myntos.domain.ledger.posting import ZERO
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak import voucher_state
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentSource, MailDocumentStatus
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument

from ._common import _ORE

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


def _is_bank_gl_account(
    account_number: str,
    *,
    is_bank_account: bool,
    mapped_accounts: frozenset[str],
) -> bool:
    """True when ``account_number`` can explain a bank statement movement.

    Cash (``1900``) is always excluded even though it belongs to
    ``PAYMENT_ACCOUNTS``: a cash receipt for the same amount on the same day is
    a coincidence the register must not offer against a bank line.
    """
    if account_number == CASH_ACCOUNT:
        return False
    return account_number == BANK_ACCOUNT or is_bank_account or account_number in mapped_accounts


def _party_name_for_voucher(
    transaction: Transaction,
    view: ledger_service.CashFlowView | None,
) -> str | None:
    """Resolve the single counterparty name for ``transaction``, if unambiguous."""
    if view is not None:
        return view.party_name
    parties = [tx_line.party for tx_line in transaction.lines if tx_line.party is not None]
    distinct_ids = {party.id for party in parties}
    return parties[0].name if len(distinct_ids) == 1 else None


def _candidates_for_transaction(
    transaction: Transaction,
    *,
    mapped_accounts: frozenset[str] = frozenset(),
) -> list[tuple[str, matching.Candidate]]:
    """Build ``(ledger_account_number, Candidate)`` pairs for ``transaction``.

    Computes the signed net movement per eligible bank GL account (``1920``,
    accounts marked ``is_bank_account=True``, or any non-cash GL account mapped
    on one of the company's bank accounts). Deriving amount and direction from
    each bank account's net movement matches
    :func:`~myntos.domain.bank.service.reconciliation._assert_explains`, so
    secondary bank accounts (``1921``/``1922``/``1960``), driftskreditt
    (``2390``), manual vouchers, SAF-T imports, and inter-account transfers all
    surface on the exact GL account(s) whose balance they moved while cash
    (``1900``) and non-bank accounts stay excluded.
    """
    net_by_account: dict[str, Decimal] = {}
    for tx_line in transaction.lines:
        account = tx_line.account
        if not _is_bank_gl_account(
            account.account_number,
            is_bank_account=account.is_bank_account,
            mapped_accounts=mapped_accounts,
        ):
            continue
        net_by_account[account.account_number] = (
            net_by_account.get(account.account_number, ZERO) + tx_line.debit - tx_line.credit
        )
    if not net_by_account:
        return []

    view = ledger_service.describe(transaction)
    party_name = _party_name_for_voucher(transaction, view)
    type_code = view.type_code if view is not None else transaction.voucher_type

    found: list[tuple[str, matching.Candidate]] = []
    for account_number, net in net_by_account.items():
        if net == ZERO:
            continue
        found.append(
            (
                account_number,
                matching.Candidate(
                    voucher_id=transaction.id,
                    voucher_no=transaction.transaction_id,
                    occurred_on=transaction.transaction_date,
                    gross_amount=abs(net).quantize(_ORE),
                    direction=CashFlowDirection.INN if net > ZERO else CashFlowDirection.UT,
                    description=transaction.description,
                    party_name=party_name,
                    type_code=type_code,
                ),
            )
        )
    return found


async def _ledger_accounts_by_bank_account(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
) -> dict[int, str]:
    """Map ``company_bank_account.id`` -> ``effective_ledger_account`` for ``company``.

    Batched in one company-scoped query so :func:`suggest` never performs a
    per-line lookup or reads a bank account belonging to another company
    (docs/company-isolation.md).
    """
    bank_account_ids = sorted(
        {line.bank_account_id for line in lines if line.bank_account_id is not None}
    )
    if not bank_account_ids:
        return {}
    rows = await db.scalars(
        select(CompanyBankAccount).where(
            CompanyBankAccount.company_id == company.id,
            CompanyBankAccount.id.in_(bank_account_ids),
        )
    )
    return {row.id: row.effective_ledger_account for row in rows}


async def _candidates_by_account(
    db: AsyncSession,
    company: Company,
    *,
    earliest: date,
    latest: date,
    mapped_accounts: frozenset[str] = frozenset(),
) -> dict[str, list[matching.Candidate]]:
    """Posted bank vouchers in the window that nothing has claimed yet, by GL account.

    Three things take a voucher out of the running, each for the reason the
    register's own summary gives for leaving it out of the figures: it is a
    reversal, it has been reversed, or it already explains another bank line.
    Opening balances (``IB``) are excluded as well because they carry forward a
    starting balance rather than recording a bank movement. What is left is
    bucketed by bank GL account number so each statement line is matched only
    against vouchers on its bank account's :attr:`CompanyBankAccount.effective_ledger_account`.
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
    claimed_transfer = (
        select(BankLineTransferPair.transaction_pk)
        .where(
            BankLineTransferPair.company_id == company.id,
            BankLineTransferPair.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    rows = await db.scalars(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Journal.journal_id != OPENING_JOURNAL_ID,
            Transaction.posted_at.is_not(None),
            Transaction.transaction_date >= earliest,
            Transaction.transaction_date <= latest,
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id).where(reversal.reverses_transaction_pk == Transaction.id).exists(),
            Transaction.id.not_in(claimed),
            Transaction.id.not_in(claimed_multi),
            Transaction.id.not_in(claimed_split),
            Transaction.id.not_in(claimed_transfer),
        )
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
        )
    )
    by_account: dict[str, list[matching.Candidate]] = {}
    for transaction in rows:
        for account_number, candidate in _candidates_for_transaction(
            transaction, mapped_accounts=mapped_accounts
        ):
            by_account.setdefault(account_number, []).append(candidate)
    return by_account


_ACTIVE_CONSENT_STATUSES: frozenset[str] = frozenset(
    {BankConsentStatus.AKTIV.value, BankConsentStatus.UTLOP_SNART.value}
)
_BOOKABLE_BATCH_ITEM_KINDS: frozenset[str] = frozenset(
    {"leverandorfaktura", "mva", "nettolonn", "forskuddstrekk"}
)


def normalize_end_to_end_id(raw: str | None) -> str | None:
    """Normalize an ISO 20022 EndToEndId for deterministic PSD2 provenance lookups."""
    if not raw:
        return None
    cleaned = raw.strip().upper()
    return cleaned or None


def resolve_psd2_instruction_links(
    instruction: BankPaymentInstruction,
) -> tuple[int | None, int | None, int | None, str | None]:
    """Return ``(supplier_invoice_id, payroll_run_id, mva_filing_id, batch_item_kind)``.

    Falls back to the linked ``PaymentBatchItem`` (when eager-loaded on the same
    company) so payments initiated from a ``PaymentBatch`` expose their target
    invoice, payroll run, or MVA kind cleanly.
    """
    batch_item = instruction.payment_batch_item
    if batch_item is not None and batch_item.company_id != instruction.company_id:
        batch_item = None
    supplier_invoice_id = instruction.supplier_invoice_id or (
        batch_item.supplier_invoice_id if batch_item is not None else None
    )
    payroll_run_id = instruction.payroll_run_id or (
        batch_item.payroll_run_id if batch_item is not None else None
    )
    mva_filing_id = instruction.mva_filing_id
    batch_item_kind = batch_item.item_kind if batch_item is not None else None
    return supplier_invoice_id, payroll_run_id, mva_filing_id, batch_item_kind


def psd2_instruction_can_book(instruction: BankPaymentInstruction) -> bool:
    """True when a completed PSD2 instruction can be 1-click booked without extra input."""
    if instruction.status != "Completed" or instruction.settled_transaction_pk is not None:
        return False
    supplier_invoice_id, payroll_run_id, mva_filing_id, batch_item_kind = (
        resolve_psd2_instruction_links(instruction)
    )
    return bool(
        supplier_invoice_id is not None
        or mva_filing_id is not None
        or payroll_run_id is not None
        or instruction.kind == BankPaymentKind.PAYROLL.value
        or (batch_item_kind is not None and batch_item_kind in _BOOKABLE_BATCH_ITEM_KINDS)
    )


async def psd2_instructions_for_lines(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
) -> dict[str, BankPaymentInstruction]:
    """Map normalized ``end_to_end_id`` -> latest ``BankPaymentInstruction`` for ``company``.

    Strictly scoped to ``company.id``. Eager-loads ``payment_batch_item`` so
    callers can resolve linked supplier invoices, payroll runs, or MVA batch
    items in a single query.
    """
    e2e_keys = sorted(
        {
            norm
            for line in lines
            if (norm := normalize_end_to_end_id(line.end_to_end_id)) is not None
        }
    )
    if not e2e_keys:
        return {}
    rows = await db.scalars(
        select(BankPaymentInstruction)
        .where(
            BankPaymentInstruction.company_id == company.id,
            func.upper(func.trim(BankPaymentInstruction.end_to_end_id)).in_(e2e_keys),
        )
        .options(selectinload(BankPaymentInstruction.payment_batch_item))
        .order_by(BankPaymentInstruction.id.desc())
    )
    found: dict[str, BankPaymentInstruction] = {}
    for instr in rows:
        key = normalize_end_to_end_id(instr.end_to_end_id)
        if key is not None and key not in found:
            found[key] = instr
    return found


async def connected_accounts_by_bank_account(
    db: AsyncSession,
    *,
    company: Company,
    active_only: bool = False,
) -> dict[int, BankConnectedAccount]:
    """Map ``company_bank_account_id`` -> ``BankConnectedAccount`` on ``company``.

    Prefers accounts attached to an active consent (``aktiv`` first, then
    ``utlop_snart``), breaking ties by newest account id. When ``active_only``
    is true, only active/expiring-soon consents are included.
    """
    query = (
        select(BankConnectedAccount)
        .join(BankConsent, BankConsent.id == BankConnectedAccount.consent_id)
        .where(
            BankConnectedAccount.company_id == company.id,
            BankConsent.company_id == company.id,
            BankConnectedAccount.company_bank_account_id.is_not(None),
        )
        .options(selectinload(BankConnectedAccount.consent))
        .order_by(BankConnectedAccount.id.desc())
    )
    if active_only:
        query = query.where(BankConsent.status.in_(_ACTIVE_CONSENT_STATUSES))
    rows = list(await db.scalars(query))

    def _priority(acct: BankConnectedAccount) -> tuple[int, int]:
        consent_status = acct.consent.status if acct.consent is not None else ""
        if consent_status == BankConsentStatus.AKTIV.value:
            rank = 0
        elif consent_status == BankConsentStatus.UTLOP_SNART.value:
            rank = 1
        else:
            rank = 2
        return (rank, -acct.id)

    rows.sort(key=_priority)
    by_bank_account: dict[int, BankConnectedAccount] = {}
    for acct in rows:
        ba_id = acct.company_bank_account_id
        if ba_id is not None and ba_id not in by_bank_account:
            by_bank_account[ba_id] = acct
    return by_bank_account


async def _preferred_voucher_candidates_by_account(
    db: AsyncSession,
    company: Company,
    voucher_pks: Sequence[int],
    *,
    mapped_accounts: frozenset[str] = frozenset(),
) -> dict[str, list[matching.Candidate]]:
    """Fetch standing unmatched bank vouchers referenced by PSD2 instructions, by GL account."""
    unique_pks = sorted(set(voucher_pks))
    if not unique_pks:
        return {}
    reversal = aliased(Transaction, name="psd2_cancelling_voucher")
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
    claimed_transfer = (
        select(BankLineTransferPair.transaction_pk)
        .where(
            BankLineTransferPair.company_id == company.id,
            BankLineTransferPair.transaction_pk.is_not(None),
        )
        .scalar_subquery()
    )
    rows = await db.scalars(
        select(Transaction)
        .join(Journal, Journal.id == Transaction.journal_id)
        .where(
            Journal.company_id == company.id,
            Transaction.id.in_(unique_pks),
            Transaction.posted_at.is_not(None),
            Transaction.reverses_transaction_pk.is_(None),
            ~select(reversal.id).where(reversal.reverses_transaction_pk == Transaction.id).exists(),
            Transaction.id.not_in(claimed),
            Transaction.id.not_in(claimed_multi),
            Transaction.id.not_in(claimed_split),
            Transaction.id.not_in(claimed_transfer),
        )
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
        )
    )
    extra_by_account: dict[str, list[matching.Candidate]] = {}
    for transaction in rows:
        for account_number, candidate in _candidates_for_transaction(
            transaction, mapped_accounts=mapped_accounts
        ):
            extra_by_account.setdefault(account_number, []).append(candidate)
    return extra_by_account


async def suggest(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    psd2_instructions: dict[str, BankPaymentInstruction] | None = None,
) -> dict[int, list[matching.Suggestion]]:
    """Ranked candidate vouchers for each unmatched line, batched across the page.

    One fetch over the union of the lines' windows rather than one per line:
    a page of two hundred lines must not be two hundred queries. Each line is
    ranked strictly against candidates on its bank account's mapped GL account
    (:attr:`CompanyBankAccount.effective_ledger_account`, defaulting to
    ``1920``), so secondary accounts (``1921``, ``1922``, ``1960``) and
    driftskreditt (``2390``) match their own vouchers without cross-matching
    other bank accounts. When a line's ``end_to_end_id`` matches a company PSD2
    payment whose ``settled_transaction_pk`` points to a standing unmatched
    voucher on the line's GL account, that voucher is boosted to score 100.
    """
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    if psd2_instructions is None:
        psd2_instructions = await psd2_instructions_for_lines(db, company=company, lines=open_lines)
    ledger_by_bank_account = await _ledger_accounts_by_bank_account(
        db, company=company, lines=open_lines
    )
    line_ledger: dict[int, str] = {
        line.id: (
            ledger_by_bank_account.get(line.bank_account_id, BANK_ACCOUNT)
            if line.bank_account_id is not None
            else BANK_ACCOUNT
        )
        for line in open_lines
    }
    mapped_accounts = frozenset(line_ledger.values())

    earliest = min(line.booking_date for line in open_lines) - matching.WINDOW_BEFORE
    latest = max(line.booking_date for line in open_lines) + matching.WINDOW_AFTER
    candidates_by_account = await _candidates_by_account(
        db,
        company,
        earliest=earliest,
        latest=latest,
        mapped_accounts=mapped_accounts,
    )

    seen_by_account: dict[str, set[int]] = {
        acc: {c.voucher_id for c in group} for acc, group in candidates_by_account.items()
    }
    fetched_voucher_ids = {voucher_id for ids in seen_by_account.values() for voucher_id in ids}
    preferred_by_line: dict[int, int] = {}
    missing_preferred: list[int] = []
    for line in open_lines:
        e2e = normalize_end_to_end_id(line.end_to_end_id)
        instr = psd2_instructions.get(e2e) if e2e is not None else None
        if instr is not None and instr.settled_transaction_pk is not None:
            preferred_by_line[line.id] = instr.settled_transaction_pk
            if instr.settled_transaction_pk not in fetched_voucher_ids:
                missing_preferred.append(instr.settled_transaction_pk)
    if missing_preferred:
        extra_by_account = await _preferred_voucher_candidates_by_account(
            db,
            company,
            missing_preferred,
            mapped_accounts=mapped_accounts,
        )
        for account_number, extra_candidates in extra_by_account.items():
            bucket = candidates_by_account.setdefault(account_number, [])
            seen = seen_by_account.setdefault(account_number, set())
            for candidate in extra_candidates:
                if candidate.voucher_id not in seen:
                    bucket.append(candidate)
                    seen.add(candidate.voucher_id)

    return {
        line.id: matching.rank(
            facts(line),
            candidates_by_account.get(line_ledger[line.id], []),
            preferred_voucher_id=preferred_by_line.get(line.id),
        )
        for line in open_lines
    }


async def suggest_supplier_invoices(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    psd2_instructions: dict[str, BankPaymentInstruction] | None = None,
) -> dict[int, list[matching.SupplierInvoiceSuggestion]]:
    """Ranked open supplier invoices for each unmatched outgoing bank line.

    When an outgoing line matches an unbooked PSD2 instruction linked to an open
    supplier invoice, that invoice is prioritized with score 100.
    """
    outgoing = [
        line for line in lines if not line.is_matched and line.direction is CashFlowDirection.UT
    ]
    if not outgoing:
        return {}
    if psd2_instructions is None:
        psd2_instructions = await psd2_instructions_for_lines(db, company=company, lines=outgoing)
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
    preferred_by_line: dict[int, int] = {}
    for line in outgoing:
        e2e = normalize_end_to_end_id(line.end_to_end_id)
        instr = psd2_instructions.get(e2e) if e2e is not None else None
        if instr is not None and instr.settled_transaction_pk is None:
            supp_id, _, _, _ = resolve_psd2_instruction_links(instr)
            if supp_id is not None:
                preferred_by_line[line.id] = supp_id
    return {
        line.id: matching.rank_supplier_invoices(
            facts(line),
            candidates,
            preferred_supplier_invoice_id=preferred_by_line.get(line.id),
        )
        for line in outgoing
    }


async def suggest_incoming_ehf(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
) -> dict[int, list[matching.IncomingEhfSuggestion]]:
    """Ranked unhandled incoming EHF documents (``status=ny``) for each unmatched bank line."""
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    reopened_ehf = await voucher_state.reversed_booked_peppol_vouchers(db, company_id=company.id)
    ehf_stmt = voucher_state.apply_status_filter(
        select(PeppolIncomingDocument).where(PeppolIncomingDocument.company_id == company.id),
        PeppolIncomingDocument,
        status=IncomingStatus.NY,
        ny_status=IncomingStatus.NY,
        bokfort_status=IncomingStatus.BOKFORT,
        reopened_vids=reopened_ehf,
    )
    unbooked = list(
        await db.scalars(
            ehf_stmt.order_by(
                PeppolIncomingDocument.received_at.desc(), PeppolIncomingDocument.id.desc()
            ).limit(500)
        )
    )
    if not unbooked:
        return {}
    suppliers = await peppol_service.match_supplier_parties(
        db,
        company=company,
        orgnrs=[doc.seller_orgnr for doc in unbooked if doc.seller_orgnr],
    )
    has_orgnr = bool(company.orgnr)
    candidates = [
        matching.IncomingEhfCandidate(
            incoming_id=doc.id,
            document_type=doc.document_type.value,
            invoice_number=doc.invoice_number,
            seller_name=doc.seller_name,
            seller_orgnr=doc.seller_orgnr,
            issue_date=doc.issue_date,
            due_date=doc.due_date,
            currency=doc.currency,
            gross_amount=doc.gross_amount,
            payment_reference=doc.payment_reference,
            suggested_tax_code=ubl_reader.suggest_input_tax_code(
                doc.tax_subtotals_json,
                vat_registered=vatstatus.registered_on(
                    company, doc.issue_date or doc.received_at.date()
                ),
                has_orgnr=has_orgnr,
            ),
            suggested_party_id=(suppliers.get(doc.seller_orgnr) if doc.seller_orgnr else None),
            received_on=doc.received_at.date(),
        )
        for doc in unbooked
    ]
    return {line.id: matching.rank_incoming_ehf(facts(line), candidates) for line in open_lines}


def _parse_cached_mail_ai_hints(
    raw_json: str | None,
) -> tuple[str | None, Decimal | None, str | None, str | None, str | None]:
    """Read optional foreign-amount and category hints from cached ``ai_suggestion_json``."""
    if not raw_json or not raw_json.strip():
        return (None, None, None, None, None)
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return (None, None, None, None, None)
    if not isinstance(parsed, dict):
        return (None, None, None, None, None)

    raw_ccy = parsed.get("currency_code")
    currency = raw_ccy.strip().upper()[:3] if isinstance(raw_ccy, str) and raw_ccy.strip() else None

    foreign_amount: Decimal | None = None
    raw_foreign = parsed.get("foreign_amount")
    if raw_foreign is not None:
        try:
            dec = Decimal(str(raw_foreign)).quantize(_ORE)
            if dec.is_finite() and dec > ZERO:
                foreign_amount = dec
        except InvalidOperation:
            foreign_amount = None

    raw_type = parsed.get("type_code")
    type_code = raw_type.strip() if isinstance(raw_type, str) and raw_type.strip() else None
    raw_tax = parsed.get("tax_code")
    tax_code = raw_tax.strip() if isinstance(raw_tax, str) and raw_tax.strip() else None
    raw_desc = parsed.get("description")
    description = raw_desc.strip()[:255] if isinstance(raw_desc, str) and raw_desc.strip() else None
    return (currency, foreign_amount, type_code, tax_code, description)


async def suggest_incoming_mails(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    include_email: bool = True,
) -> dict[int, list[matching.IncomingMailSuggestion]]:
    """Ranked unhandled Mottatt e-mail/uploaded documents (``status=ny``) per unmatched line."""
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    reopened_mail = await voucher_state.reversed_booked_mail_vouchers(db, company_id=company.id)
    stmt = voucher_state.apply_status_filter(
        select(IncomingMailDocument).where(IncomingMailDocument.company_id == company.id),
        IncomingMailDocument,
        status=MailDocumentStatus.NY,
        ny_status=MailDocumentStatus.NY,
        bokfort_status=MailDocumentStatus.BOKFORT,
        reopened_vids=reopened_mail,
    )
    if not include_email:
        # Agent keys without mottak_mail_read_allowed may only see direct
        # uploads, never untrusted external e-mail metadata/subjects/senders.
        stmt = stmt.where(IncomingMailDocument.source_kind == MailDocumentSource.OPPLASTING.value)
    unbooked = list(
        await db.scalars(
            stmt.order_by(
                IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc()
            ).limit(500)
        )
    )
    if not unbooked:
        return {}
    if getattr(company, "is_test", False):
        allowed: list[str] = []
    else:
        inbox = await mottak_service.ensure_inbox_address(db, company=company)
        allowed = mottak_service.parse_allowed_senders(inbox.allowed_senders_json)
    members = await mottak_service.verified_member_emails(db, company_id=company.id)
    candidates: list[matching.IncomingMailCandidate] = []
    for doc in unbooked:
        source_kind = (
            MailDocumentSource.OPPLASTING.value
            if doc.source_kind == MailDocumentSource.OPPLASTING.value
            else MailDocumentSource.EPOST.value
        )
        assessment = mottak_service.evaluate_sender_trust(
            sender_email=doc.sender_email,
            envelope_from=doc.envelope_from,
            reply_to=doc.reply_to,
            spf_result=doc.spf_result,
            dkim_result=doc.dkim_result,
            dmarc_result=doc.dmarc_result,
            member_emails=members,
            allowed_senders=allowed,
            source_kind=source_kind,
        )
        (
            hint_currency,
            hint_foreign_amount,
            hint_type_code,
            hint_tax_code,
            hint_description,
        ) = _parse_cached_mail_ai_hints(doc.ai_suggestion_json)
        candidates.append(
            matching.IncomingMailCandidate(
                mail_id=doc.id,
                source_kind=source_kind,
                filename=doc.filename,
                content_type=doc.content_type,
                subject=doc.subject,
                sender_name=doc.sender_name,
                sender_email=doc.sender_email,
                sender_trust=assessment.trust.value,
                security_warnings=assessment.warnings,
                received_at=doc.received_at,
                hint_gross_amount=doc.hint_gross_amount,
                hint_date=doc.hint_date,
                hint_vendor=doc.hint_vendor,
                hint_invoice_number=doc.hint_invoice_number,
                hint_kid=doc.hint_kid,
                hint_is_credit_note=bool(doc.hint_is_credit_note),
                hint_currency=hint_currency,
                hint_foreign_amount=hint_foreign_amount,
                hint_type_code=hint_type_code,
                hint_tax_code=hint_tax_code,
                hint_description=hint_description,
            )
        )
    return {line.id: matching.rank_incoming_mails(facts(line), candidates) for line in open_lines}
