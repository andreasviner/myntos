"""Reconciliation suggestions, PSD2 instruction linking, and candidate ranking."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from myntos.domain.bank import matching
from myntos.domain.bank.models import BankLineVoucherMatch, BankStatementLine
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
from myntos.domain.ledger.chart import BANK_ACCOUNT
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.domain.leverandor import service as leverandor_service
from myntos.domain.mottak import service as mottak_service
from myntos.domain.mottak.models import IncomingMailDocument, MailDocumentSource, MailDocumentStatus
from myntos.domain.peppol import service as peppol_service
from myntos.domain.peppol import ubl_reader
from myntos.domain.peppol.models import IncomingStatus, PeppolIncomingDocument

from ._common import bank_movement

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


async def _preferred_voucher_candidates(
    db: AsyncSession,
    company: Company,
    voucher_pks: Sequence[int],
) -> list[matching.Candidate]:
    """Fetch standing unmatched bank vouchers referenced by PSD2 instructions."""
    unique_pks = sorted(set(voucher_pks))
    if not unique_pks:
        return []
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
        )
        .options(
            selectinload(Transaction.lines).selectinload(TransactionLine.account),
            selectinload(Transaction.lines).selectinload(TransactionLine.party),
            selectinload(Transaction.lines).selectinload(TransactionLine.tax_code),
        )
    )
    extra: list[matching.Candidate] = []
    for transaction in rows:
        view = ledger_service.describe(transaction)
        if view is None or bank_movement(transaction) is None:
            continue
        extra.append(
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
    return extra


async def suggest(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    psd2_instructions: dict[str, BankPaymentInstruction] | None = None,
) -> dict[int, list[matching.Suggestion]]:
    """Ranked candidate vouchers for each unmatched line, in one query.

    One fetch over the union of the lines' windows rather than one per line:
    a page of two hundred lines must not be two hundred queries. When a line's
    ``end_to_end_id`` matches a company PSD2 payment whose ``settled_transaction_pk``
    points to a standing unmatched voucher, that voucher is boosted to score 100.
    """
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    if psd2_instructions is None:
        psd2_instructions = await psd2_instructions_for_lines(db, company=company, lines=open_lines)
    earliest = min(line.booking_date for line in open_lines) - matching.WINDOW_BEFORE
    latest = max(line.booking_date for line in open_lines) + matching.WINDOW_AFTER
    candidates = await _candidates(db, company, earliest=earliest, latest=latest)

    existing_ids = {c.voucher_id for c in candidates}
    preferred_by_line: dict[int, int] = {}
    missing_preferred: list[int] = []
    for line in open_lines:
        e2e = normalize_end_to_end_id(line.end_to_end_id)
        instr = psd2_instructions.get(e2e) if e2e is not None else None
        if instr is not None and instr.settled_transaction_pk is not None:
            preferred_by_line[line.id] = instr.settled_transaction_pk
            if instr.settled_transaction_pk not in existing_ids:
                missing_preferred.append(instr.settled_transaction_pk)
    if missing_preferred:
        candidates.extend(await _preferred_voucher_candidates(db, company, missing_preferred))

    return {
        line.id: matching.rank(
            facts(line),
            candidates,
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
    unbooked = list(
        await db.scalars(
            select(PeppolIncomingDocument)
            .where(
                PeppolIncomingDocument.company_id == company.id,
                PeppolIncomingDocument.status == IncomingStatus.NY,
            )
            .order_by(PeppolIncomingDocument.received_at.desc(), PeppolIncomingDocument.id.desc())
            .limit(500)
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


async def suggest_incoming_mails(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
) -> dict[int, list[matching.IncomingMailSuggestion]]:
    """Ranked unhandled Mottatt e-mail/uploaded documents (``status=ny``) per unmatched line."""
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}
    unbooked = list(
        await db.scalars(
            select(IncomingMailDocument)
            .where(
                IncomingMailDocument.company_id == company.id,
                IncomingMailDocument.status == MailDocumentStatus.NY,
            )
            .order_by(IncomingMailDocument.received_at.desc(), IncomingMailDocument.id.desc())
            .limit(500)
        )
    )
    if not unbooked:
        return {}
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
            )
        )
    return {line.id: matching.rank_incoming_mails(facts(line), candidates) for line in open_lines}
