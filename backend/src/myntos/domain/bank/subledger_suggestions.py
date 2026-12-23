"""Open sub-ledger (1500 / 2400 IB / unlinked) suggestions for unmatched bank lines (feedback #41).

When a company moves to Myntos with opening balances (``IB``) or SAF-T balances
on 1500 Kundefordringer or 2400 Leverandørgjeld, there is no Myntos
``SalesDocument`` or ``SupplierInvoice`` row to match against. This module
detects unlinked open subledger balances per customer/supplier and ranks
matches for unmatched bank lines of the corresponding direction so the user
gets a calm 1-click suggestion strip on ``/bank/``; while companies with zero
unlinked open balances see nothing extra at all.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.i18n import is_english
from myntos.domain.bank import matching
from myntos.domain.bank.models import BankStatementLine
from myntos.domain.ledger.cashflow import CashFlowDirection
from myntos.domain.ledger.chart import (
    OPENING_JOURNAL_ID,
    PAYABLES_ACCOUNT,
    RECEIVABLES_ACCOUNT,
)
from myntos.domain.ledger.models import Company, Journal, PartyType, Transaction, TransactionLine
from myntos.domain.ledger.posting import ZERO
from myntos.domain.ledger.statutory.subledger import SubledgerPartyRow, subledger

_ORE = Decimal("0.01")
_MIN_SCORE = 60
_STRONG_SCORE = 80
_MAX_SUGGESTIONS_PER_LINE = 3


@dataclass(frozen=True)
class SubledgerSuggestion:
    """One ranked open 1500 (customer) or 2400 (supplier) reskontro settlement candidate."""

    party_id: int
    party_name: str
    account_number: str
    type_code: str
    open_balance: Decimal
    unlinked_open_balance: Decimal
    score: int
    strong: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class _PartyOpenCandidate:
    party_id: int
    party_name: str
    account_number: str
    type_code: str
    total_open: Decimal
    unlinked_open: Decimal
    unlinked_amounts: tuple[Decimal, ...]
    unlinked_refs: tuple[str, ...]
    name_words: frozenset[str]


def _extract_unlinked_candidates(
    *,
    report_parties: Sequence[SubledgerPartyRow],
    linked_references: set[str],
    account_number: str,
    type_code: str,
) -> list[_PartyOpenCandidate]:
    """Build candidates for parties carrying open items not backed by a Myntos invoice/bill."""
    candidates: list[_PartyOpenCandidate] = []
    for row in report_parties:
        closing = row.closing_balance
        if closing <= ZERO:
            continue
        unlinked_amounts: list[Decimal] = []
        unlinked_refs: list[str] = []
        unlinked_sum = ZERO
        for item in row.open_items:
            amt = item.amount
            ref = (item.reference or "").strip()
            desc = (item.description or "").strip()
            if amt <= ZERO:
                continue
            # Linked Myntos SalesDocuments use their document_number; linked
            # SupplierInvoices use their invoice_number. Opening balances carry
            # voucher_no like "2026-0001" (journal IB) or free-text descriptions.
            if ref and ref in linked_references:
                continue
            unlinked_sum += amt
            unlinked_amounts.append(amt.quantize(_ORE))
            if ref:
                unlinked_refs.append(ref)
            if desc:
                unlinked_refs.append(desc)
        if unlinked_sum <= ZERO:
            continue
        name = (row.name or "").strip()
        words = frozenset(matching.words(name))
        candidates.append(
            _PartyOpenCandidate(
                party_id=int(row.party_pk),
                party_name=name,
                account_number=account_number,
                type_code=type_code,
                total_open=closing.quantize(_ORE),
                unlinked_open=unlinked_sum.quantize(_ORE),
                unlinked_amounts=tuple(unlinked_amounts),
                unlinked_refs=tuple(unlinked_refs),
                name_words=words,
            )
        )
    return candidates


def _rank_line_against_candidates(
    line: BankStatementLine,
    candidates: Sequence[_PartyOpenCandidate],
) -> list[SubledgerSuggestion]:
    en = is_english()
    bank_text = " ".join(
        part for part in (line.counterparty_name, line.remittance, line.additional_info) if part
    )
    bank_words = matching.words(bank_text)
    compact_bank = matching._compact_alnum(bank_text)
    line_amount = line.amount.quantize(_ORE)
    kid_clean = (line.kid or "").strip()

    scored: list[SubledgerSuggestion] = []
    for cand in candidates:
        if line_amount > cand.total_open:
            continue
        score = 0
        reasons: list[str] = []
        exact_item = line_amount in cand.unlinked_amounts
        exact_total = line_amount == cand.unlinked_open or line_amount == cand.total_open
        name_hit = bool(
            cand.name_words
            and matching._words_match_bank(set(cand.name_words), bank_words, compact_bank)
        )
        if exact_item or exact_total:
            score += 60
            reasons.append(
                f"Matches open balance on account {cand.account_number}"
                if en
                else f"Samme beløp som åpen saldo på konto {cand.account_number}"
            )
        elif name_hit and line_amount < cand.unlinked_open:
            score += 35
            reasons.append(
                f"Partial payment toward open balance on account {cand.account_number}"
                if en
                else f"Delbetaling mot åpen saldo på konto {cand.account_number}"
            )
        else:
            continue

        if name_hit:
            score += 40
            reasons.append(
                "Counterparty name matches open subledger party"
                if en
                else (
                    "Navnet i banken stemmer med kunden"
                    if cand.account_number == RECEIVABLES_ACCOUNT
                    else "Navnet i banken stemmer med leverandøren"
                )
            )

        if kid_clean and any(kid_clean in ref for ref in cand.unlinked_refs):
            score += 20
            reasons.append(
                "Reference matches opening balance entry"
                if en
                else "Referansen stemmer med åpen post"
            )

        if score >= _MIN_SCORE:
            scored.append(
                SubledgerSuggestion(
                    party_id=cand.party_id,
                    party_name=cand.party_name,
                    account_number=cand.account_number,
                    type_code=cand.type_code,
                    open_balance=cand.total_open,
                    unlinked_open_balance=cand.unlinked_open,
                    score=min(score, 100),
                    strong=score >= _STRONG_SCORE,
                    reasons=tuple(reasons),
                )
            )

    scored.sort(key=lambda item: (-item.score, item.party_name.casefold(), item.party_id))
    return scored[:_MAX_SUGGESTIONS_PER_LINE]


async def _has_unlinked_subledger_postings(
    db: AsyncSession,
    *,
    company: Company,
    account_number: str,
) -> bool:
    """Fast O(1) pre-check: skip full reskontro scan when no unlinked 1500/2400 line exists."""
    from myntos.domain.ledger.models import Account

    stmt = (
        select(TransactionLine.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Account.account_number == account_number,
            TransactionLine.party_id.is_not(None),
            TransactionLine.settles_document_pk.is_(None),
            TransactionLine.settles_supplier_invoice_pk.is_(None),
            Journal.journal_id == OPENING_JOURNAL_ID,
        )
        .limit(1)
    )
    found = await db.scalar(stmt)
    if found is not None:
        return True
    # Also catch SAF-T imported or manual unlinked 1500/2400 lines (non-SALG/KJOP).
    stmt_any = (
        select(TransactionLine.id)
        .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
        .join(Journal, Journal.id == Transaction.journal_id)
        .join(Account, Account.id == TransactionLine.account_id)
        .where(
            Journal.company_id == company.id,
            Transaction.posted_at.is_not(None),
            Account.account_number == account_number,
            TransactionLine.party_id.is_not(None),
            TransactionLine.settles_document_pk.is_(None),
            TransactionLine.settles_supplier_invoice_pk.is_(None),
            Journal.journal_id.not_in(("SALG", "KJOP")),
        )
        .limit(1)
    )
    return (await db.scalar(stmt_any)) is not None


async def suggest_subledger_open_items(
    db: AsyncSession,
    *,
    company: Company,
    lines: Sequence[BankStatementLine],
    invoices: Mapping[str, object] | None = None,
    supplier_suggestions: Mapping[int, Sequence[matching.SupplierInvoiceSuggestion]] | None = None,
) -> dict[int, list[SubledgerSuggestion]]:
    """Suggest 1500/2400 opening-balance settlements for unmatched bank lines."""
    open_lines = [line for line in lines if not line.is_matched]
    if not open_lines:
        return {}

    as_of = max((line.booking_date for line in open_lines), default=date.today())
    # Include the full calendar year so opening-balance / same-year payments
    # reflect the latest open subledger state accurately.
    year_end = date(as_of.year, 12, 31)
    results: dict[int, list[SubledgerSuggestion]] = {}

    inn_lines = [
        line
        for line in open_lines
        if line.direction is CashFlowDirection.INN
        and not (line.kid and invoices and line.kid in invoices)
    ]
    if inn_lines and await _has_unlinked_subledger_postings(
        db, company=company, account_number=RECEIVABLES_ACCOUNT
    ):
        from myntos.domain.faktura.models import InvoiceStatus, SalesDocument

        doc_numbers = {
            n
            for n in await db.scalars(
                select(SalesDocument.document_number).where(
                    SalesDocument.company_id == company.id,
                    SalesDocument.status == InvoiceStatus.UTSTEDT,
                    SalesDocument.document_number.is_not(None),
                )
            )
            if n
        }
        report = await subledger(db, company=company, party_type=PartyType.KUNDE, as_of=year_end)
        candidates = _extract_unlinked_candidates(
            report_parties=report.parties,
            linked_references=doc_numbers,
            account_number=RECEIVABLES_ACCOUNT,
            type_code="kundefordring_oppgjor",
        )
        if candidates:
            for line in inn_lines:
                ranked = _rank_line_against_candidates(line, candidates)
                if ranked:
                    results[line.id] = ranked

    ut_lines = [
        line
        for line in open_lines
        if line.direction is CashFlowDirection.UT
        and not any(s.strong for s in (supplier_suggestions or {}).get(line.id, ()))
    ]
    if ut_lines and await _has_unlinked_subledger_postings(
        db, company=company, account_number=PAYABLES_ACCOUNT
    ):
        from myntos.domain.leverandor.models import SupplierInvoice

        bill_numbers = {
            n
            for n in await db.scalars(
                select(SupplierInvoice.invoice_number).where(
                    SupplierInvoice.company_id == company.id,
                )
            )
            if n
        }
        report = await subledger(
            db, company=company, party_type=PartyType.LEVERANDOR, as_of=year_end
        )
        candidates = _extract_unlinked_candidates(
            report_parties=report.parties,
            linked_references=bill_numbers,
            account_number=PAYABLES_ACCOUNT,
            type_code="leverandorgjeld_oppgjor",
        )
        if candidates:
            for line in ut_lines:
                ranked = _rank_line_against_candidates(line, candidates)
                if ranked:
                    results[line.id] = ranked

    return results
