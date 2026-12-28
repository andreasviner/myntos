"""Writing, issuing and crediting a salgsdokument.

Everything that touches the database lives here; the API layer maps HTTP onto
these functions and their errors. Like the other services, nothing commits: the
request owns the transaction, so "assign the number, post the voucher, archive
the PDF" cannot half-happen. That matters more here than anywhere else in the
system: a number handed out without a posted voucher behind it is a gap in the
series, and a gap is what an auditor reads as a deleted invoice.

The lifecycle is deliberately short:

**Draft.** Free to edit, has no number, is not in the books, and is nobody's
document but ours. Compliance is not checked: a half-written invoice is allowed
to be half-written.

**Issue.** The one irreversible step. It checks § 5-1 in full
(:mod:`myntos.domain.faktura.compliance`), takes the next number from the
company's series, posts the double entry, freezes the EHF XML, and files the PDF
in the append-only bilag archive. After it, nothing about the document changes.

**Kreditnota.** The only correction. § 5-2-7 requires a sales document that is
being replaced to be reversed by a credit note, so this issues a mirror document
and posts the reversing voucher through the ledger's own
:func:`~myntos.domain.ledger.posting.build_reversal`, which is what keeps the
credit note visible as a reversal to the SAF-T export and to the cash-flow
listing, rather than as a second invoice that happens to have negative-looking
amounts.

Crediting is all-or-nothing. A partial credit is a different document with its
own lines, and pretending a full reversal covers it would leave the ledger and
the paper disagreeing about how much was actually credited."""

from __future__ import annotations

from ._common import (
    _MONEY_EXPONENT,
    _PRICE_EXPONENT,
    _QUANTITY_EXPONENT,
    _RATE_EXPONENT,
    CreditSummary,
    LineInput,
    _document_query,
    _normalize_note,
    credit_summaries,
    get_document,
    list_documents,
    logger,
)
from .date_checks import (
    ChangeDatePreview,
    ChangeDateResult,
    _check_date_change_eligibility,
    _fmt_date,
    _preview_two_numbers,
    _resolve_transfer_date,
    check_with_books,
    is_within_15_business_days_rule,
    previous_month_end_if_lawful,
)
from .drafts import copy_as_draft, create_draft, delete_draft, update_draft
from .issuing import (
    _accounts,
    _sales_journal,
    _voucher_number,
    credit_note,
    issue,
)
from .numbering import (
    NumberSeriesStatus,
    _highest_issued_in_mode,
    _next_document_number,
    format_document_number,
    get_number_series,
    peek_next_document_number,
    update_number_series,
)
from .redate import change_due_date, change_issue_date, preview_change_issue_date
from .validation import (
    _build_lines,
    _check_decimal,
    _rate_for,
    _snapshot_buyer,
    _snapshot_seller,
    _validate_currency,
    _validate_document_discount,
    _validate_exchange_rate,
    _validate_income_account,
    _validate_issue_date,
    _validate_language,
    check_now,
    chosen_bank_account_kid_config,
    chosen_bank_account_ocr_enabled,
    company_email_style_of,
    company_pdf_style_of,
    effective_email_style_of,
    lookup_exchange_rate,
    update_company_email_style,
    update_company_pdf_style,
)

__all__ = [
    "_MONEY_EXPONENT",
    "_PRICE_EXPONENT",
    "_QUANTITY_EXPONENT",
    "_RATE_EXPONENT",
    "ChangeDatePreview",
    "ChangeDateResult",
    "CreditSummary",
    "LineInput",
    "NumberSeriesStatus",
    "_accounts",
    "_build_lines",
    "_check_date_change_eligibility",
    "_check_decimal",
    "_document_query",
    "_fmt_date",
    "_highest_issued_in_mode",
    "_next_document_number",
    "_normalize_note",
    "_preview_two_numbers",
    "_rate_for",
    "_resolve_transfer_date",
    "_sales_journal",
    "_snapshot_buyer",
    "_snapshot_seller",
    "_validate_currency",
    "_validate_document_discount",
    "_validate_exchange_rate",
    "_validate_income_account",
    "_validate_issue_date",
    "_validate_language",
    "_voucher_number",
    "change_due_date",
    "change_issue_date",
    "check_now",
    "check_with_books",
    "chosen_bank_account_kid_config",
    "chosen_bank_account_ocr_enabled",
    "company_email_style_of",
    "company_pdf_style_of",
    "copy_as_draft",
    "create_draft",
    "credit_note",
    "credit_summaries",
    "delete_draft",
    "effective_email_style_of",
    "format_document_number",
    "get_document",
    "get_number_series",
    "is_within_15_business_days_rule",
    "issue",
    "list_documents",
    "logger",
    "lookup_exchange_rate",
    "peek_next_document_number",
    "preview_change_issue_date",
    "previous_month_end_if_lawful",
    "update_company_email_style",
    "update_company_pdf_style",
    "update_draft",
    "update_number_series",
]
