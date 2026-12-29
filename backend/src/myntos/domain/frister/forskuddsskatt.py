"""Detect posted, non-reversed forskuddsskatt payments in the ledger.

Statutory forskuddsskatt payment deadlines (skattebetalingsloven § 10-20) are
otherwise ``done=None`` because Myntos cannot know whether Skatteetaten
assessed advance tax or whether an owner paid privately. Whenever the company
*has* booked and posted an unreversed forskuddsskatt payment in Myntos for a
termin window, we mark that termin ``done=True`` (``done_by="myntos"``) so
both ``/frister/`` and proactive push/email reminders suppress it immediately:

- **AS / ASA**: any posted, non-reversed debit (``debit > 0``) to account
  ``2540`` (Forskuddsskatt) inside the termin window.
- **ENK**: any posted, non-reversed debit to account ``2070`` (personal tax)
  inside the termin window, OR a posted, non-reversed debit to account ``2060``
  (Privatkonto) that is explicitly marked as forskuddsskatt (via
  ``voucher_type == "forskuddsskatt"``, ``entry_type == "forskuddsskatt"``, or
  ``forskuddsskatt`` / ``forskudds skatt`` / ``advance tax`` in the transaction
  or line description) so ordinary private withdrawals on ``2060`` never
  falsely suppress tax reminders.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import exists, not_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from myntos.domain.frister.rules import AKSJESELSKAP_FORMS, Kind
from myntos.domain.frister.types import DoneBy, Frist
from myntos.domain.ledger.chart.constants import (
    ADVANCE_TAX_ACCOUNT,
    ADVANCE_TAX_VOUCHER_TYPE,
    CLOSING_JOURNAL_ID,
    OPENING_JOURNAL_ID,
    PRIVATE_ACCOUNT,
)
from myntos.domain.ledger.models import (
    Account,
    Company,
    Journal,
    Transaction,
    TransactionLine,
)

_ENK_TAX_ACCOUNT = "2070"
_FORSKUDD_ACCOUNTS: tuple[str, ...] = (ADVANCE_TAX_ACCOUNT, PRIVATE_ACCOUNT, _ENK_TAX_ACCOUNT)
_ZERO = Decimal("0")

_LABEL_TERMIN_RE = re.compile(r"(\d+)\.\s*termin", re.IGNORECASE)
_TEXT_TERMIN_RE = re.compile(r"(?:(\d+)\.\s*termin|termin\s*(\d+))", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")


@dataclass(frozen=True, slots=True)
class ForskuddsskattPaymentRow:
    """One posted, non-reversed debit line on 2540 / 2060 / 2070."""

    posting_date: date
    transaction_date: date
    account_number: str
    voucher_type: str | None
    entry_type: str | None
    tx_description: str
    line_description: str


def _is_forskuddsskatt_text(text: str) -> bool:
    low = text.lower()
    return "forskuddsskatt" in low or "forskudds skatt" in low or "advance tax" in low


def _qualifies_for_form(row: ForskuddsskattPaymentRow, organisation_form: str | None) -> bool:
    form = (organisation_form or "").strip().upper()
    if form in AKSJESELSKAP_FORMS:
        return row.account_number == ADVANCE_TAX_ACCOUNT
    if form == "ENK":
        if row.account_number == _ENK_TAX_ACCOUNT:
            return True
        if row.account_number == PRIVATE_ACCOUNT:
            if (row.voucher_type or "").strip().lower() == ADVANCE_TAX_VOUCHER_TYPE:
                return True
            if (row.entry_type or "").strip().lower() == ADVANCE_TAX_VOUCHER_TYPE:
                return True
            return _is_forskuddsskatt_text(row.tx_description) or _is_forskuddsskatt_text(
                row.line_description
            )
    return False


def _termin_window(
    organisation_form: str | None,
    income_year: int,
    termin_no: int | None,
    deadline: date,
) -> tuple[date, date]:
    """Non-overlapping statutory payment window for one forskuddsskatt termin."""
    form = (organisation_form or "").strip().upper()
    if form in AKSJESELSKAP_FORMS:
        after = income_year + 1
        if termin_no == 1:
            return date(after, 1, 1), date(after, 3, 15)
        if termin_no == 2:
            return date(after, 3, 16), date(after, 5, 31)
    elif form == "ENK":
        if termin_no == 1:
            return date(income_year, 2, 1), date(income_year, 4, 30)
        if termin_no == 2:
            return date(income_year, 5, 1), date(income_year, 7, 31)
        if termin_no == 3:
            return date(income_year, 8, 1), date(income_year, 10, 31)
        if termin_no == 4:
            return date(income_year, 11, 1), date(income_year + 1, 1, 31)
    return deadline - timedelta(days=45), deadline + timedelta(days=45)


def _extract_explicit_termin(text: str) -> int | None:
    match = _TEXT_TERMIN_RE.search(text)
    if match is None:
        return None
    raw = match.group(1) or match.group(2)
    return int(raw) if raw is not None else None


def _matches_frist(
    row: ForskuddsskattPaymentRow,
    frist: Frist,
    organisation_form: str | None,
) -> bool:
    if not _qualifies_for_form(row, organisation_form):
        return False

    label_match = _LABEL_TERMIN_RE.search(frist.label)
    termin_no = int(label_match.group(1)) if label_match is not None else frist.termin

    combined_text = f"{row.tx_description} {row.line_description}"
    explicit_termin = _extract_explicit_termin(combined_text)

    if explicit_termin is not None and termin_no is not None:
        if explicit_termin != termin_no:
            return False
        year_matches = {int(m) for m in _YEAR_RE.findall(combined_text)}
        form = (organisation_form or "").strip().upper()
        accepted_years = (
            {frist.year, frist.year + 1} if form in AKSJESELSKAP_FORMS else {frist.year}
        )
        if year_matches and not (year_matches & accepted_years):
            return False
        near_start = frist.deadline - timedelta(days=90)
        near_end = frist.deadline + timedelta(days=90)
        return (
            near_start <= row.posting_date <= near_end
            or near_start <= row.transaction_date <= near_end
        )

    win_start, win_end = _termin_window(organisation_form, frist.year, termin_no, frist.deadline)
    return win_start <= row.posting_date <= win_end or win_start <= row.transaction_date <= win_end


async def load_paid_forskuddsskatt_payments(
    db: AsyncSession,
    company_ids: Sequence[int],
    years: Sequence[int],
) -> dict[int, list[ForskuddsskattPaymentRow]]:
    """Batch-load posted, non-reversed 2540 / 2060 / 2070 debit lines for ``company_ids``."""
    if not company_ids or not years:
        return {}

    min_date = date(min(years), 1, 1)
    max_date = date(max(years) + 1, 6, 30)

    rev = aliased(Transaction)
    rev_journal = aliased(Journal)
    not_reversed = not_(
        exists(
            select(rev.id)
            .join(rev_journal, rev_journal.id == rev.journal_id)
            .where(
                rev_journal.company_id == Journal.company_id,
                rev.reverses_transaction_pk == Transaction.id,
                rev.posted_at.is_not(None),
            )
        )
    )

    rows = (
        await db.execute(
            select(
                Journal.company_id,
                Transaction.gl_posting_date,
                Transaction.transaction_date,
                Account.account_number,
                Transaction.voucher_type,
                TransactionLine.entry_type,
                Transaction.description,
                TransactionLine.description,
            )
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .where(
                Journal.company_id.in_(list(company_ids)),
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Account.company_id == Journal.company_id,
                Transaction.posted_at.is_not(None),
                Transaction.reverses_transaction_pk.is_(None),
                not_reversed,
                Account.account_number.in_(_FORSKUDD_ACCOUNTS),
                TransactionLine.debit > _ZERO,
                Transaction.gl_posting_date >= min_date,
                Transaction.gl_posting_date <= max_date,
            )
        )
    ).all()

    by_company: dict[int, list[ForskuddsskattPaymentRow]] = {}
    for (
        cid,
        posting_date,
        tx_date,
        acc_no,
        voucher_type,
        entry_type,
        tx_desc,
        line_desc,
    ) in rows:
        by_company.setdefault(int(cid), []).append(
            ForskuddsskattPaymentRow(
                posting_date=posting_date,
                transaction_date=tx_date,
                account_number=str(acc_no),
                voucher_type=voucher_type,
                entry_type=entry_type,
                tx_description=tx_desc or "",
                line_description=line_desc or "",
            )
        )
    return by_company


def apply_paid_forskuddsskatt(
    company: Company,
    frister: Sequence[Frist],
    payments: Sequence[ForskuddsskattPaymentRow],
) -> list[Frist]:
    """Mark any ``FORSKUDDSSKATT`` deadline in ``frister`` as done when paid in ``payments``."""
    if not payments:
        return list(frister)
    updated: list[Frist] = []
    for frist in frister:
        if (
            frist.kind is Kind.FORSKUDDSSKATT
            and frist.done is not True
            and any(_matches_frist(row, frist, company.organisation_form) for row in payments)
        ):
            updated.append(replace(frist, done=True, done_by=DoneBy.MYNTOS))
            continue
        updated.append(frist)
    return updated
