"""Domain service for company loans, repayments, and AS dividends.

Nothing here commits; the HTTP request owns the database transaction so every
event record, voucher, and written explanation persists atomically.

**Accounting rules:**

- Loans are posted in the dedicated ``LAAN`` journal with zero VAT (loan
  drawdowns, expansions, principal repayments, interest, and bank fees are
  outside VAT per merverdiavgiftsloven § 3-6):
  - Drawdown / expansion: ``Dr 1920 Bankinnskudd`` / ``Cr liability_account``
    (e.g. ``2220``, ``2240``, ``2255``, ``2290``, ``2380``, ``2915``).
  - Instalment / extra repayment: ``Dr liability_account`` (principal) +
    ``Dr interest_account`` (default ``8150``, configurable e.g. ``8159``,
    ``8130``) + ``Dr 7770 Bank- og kortgebyr`` (fee) / ``Cr 1920 Bankinnskudd``
    (total).
  - Standalone interest / fee: ``Dr interest_account`` + ``Dr 7770`` /
    ``Cr 1920`` (bank), ``Cr liability_account`` (capitalized onto the loan,
    increasing remaining principal), or ``Cr 2960 Påløpte renter`` (accrued
    unpaid interest, fee must be zero).
- AS dividends (``utbytte``) are refused for sole proprietors (ENK), which use
  private drawings on ``2060 Privatkonto`` instead:
  - Provision: ``Dr 8920 Avsatt utbytte`` / ``Cr 2800 Avsatt utbytte``.
  - Payout (full or partial, capped at remaining unpaid amount):
    ``Dr 2800 Avsatt utbytte`` / ``Cr 1920 Bankinnskudd``.
- Corrections are immutable reversals via :func:`myntos.domain.ledger.posting.build_reversal`
  carrying a mandatory written reason (>= 10 characters, bokføringsforskriften
  § 5-12). Every posting and reversal runs through
  :func:`myntos.domain.ledger.service.ensure_financial_year` with ``on=`` so
  closed financial years and monthly period locks are strictly enforced.
"""

from __future__ import annotations

from ._common import (
    _DIVIDEND_ALLOWED_FORMS,
    _FORBIDDEN_LOAN_ACCOUNTS,
    _KNOWN_INTEREST_ACCOUNTS,
    DEFAULT_LIABILITY_ACCOUNT,
    MAX_EXPLANATION,
    MAX_NAME,
    MAX_NOTES,
    MIN_EXPLANATION,
    ORE,
    ZERO,
    DividendCreateInput,
    DividendPayoutView,
    DividendView,
    LoanCreateInput,
    LoanEventView,
    LoanUpdateInput,
    LoanView,
    _check_explanation,
    _check_money,
    _ensure_known_active_account,
    _laan_journal,
    _party_names,
    _require_as_for_dividend,
    _resolve_interest_account_for_posting,
    _resolve_liability_account_for_posting,
    _resolve_payment_account,
    _validate_interest_account,
    _validate_liability_account,
    is_enk,
)
from .dividends import (
    _build_dividend_view,
    _dividend_paid_amount,
    book_dividend_payout,
    book_dividend_provision,
    create_dividend,
    delete_dividend,
    get_dividend,
    get_dividend_payout_row,
    get_dividend_row,
    list_dividends,
    reverse_dividend_payout,
    reverse_dividend_provision,
)
from .loan_posting import (
    book_drawdown,
    book_expansion,
    book_instalment,
    book_interest,
    reverse_loan_event,
)
from .loans import (
    _build_loan_view,
    _loan_metrics,
    _sync_loan_status,
    _validate_loan_terms,
    create_loan,
    delete_loan,
    get_loan,
    get_loan_event_row,
    get_loan_row,
    get_loan_schedule,
    list_loans,
    reverse_and_delete_loan,
    update_loan,
)

__all__ = [
    "DEFAULT_LIABILITY_ACCOUNT",
    "MAX_EXPLANATION",
    "MAX_NAME",
    "MAX_NOTES",
    "MIN_EXPLANATION",
    "ORE",
    "ZERO",
    "_DIVIDEND_ALLOWED_FORMS",
    "_FORBIDDEN_LOAN_ACCOUNTS",
    "_KNOWN_INTEREST_ACCOUNTS",
    "DividendCreateInput",
    "DividendPayoutView",
    "DividendView",
    "LoanCreateInput",
    "LoanEventView",
    "LoanUpdateInput",
    "LoanView",
    "_build_dividend_view",
    "_build_loan_view",
    "_check_explanation",
    "_check_money",
    "_dividend_paid_amount",
    "_ensure_known_active_account",
    "_laan_journal",
    "_loan_metrics",
    "_party_names",
    "_require_as_for_dividend",
    "_resolve_interest_account_for_posting",
    "_resolve_liability_account_for_posting",
    "_resolve_payment_account",
    "_sync_loan_status",
    "_validate_interest_account",
    "_validate_liability_account",
    "_validate_loan_terms",
    "book_dividend_payout",
    "book_dividend_provision",
    "book_drawdown",
    "book_expansion",
    "book_instalment",
    "book_interest",
    "create_dividend",
    "create_loan",
    "delete_dividend",
    "delete_loan",
    "get_dividend",
    "get_dividend_payout_row",
    "get_dividend_row",
    "get_loan",
    "get_loan_event_row",
    "get_loan_row",
    "get_loan_schedule",
    "is_enk",
    "list_dividends",
    "list_loans",
    "reverse_and_delete_loan",
    "reverse_dividend_payout",
    "reverse_dividend_provision",
    "reverse_loan_event",
    "update_loan",
]
