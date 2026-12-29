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
clause that reads it."""

from __future__ import annotations

from ._common import (
    CSV_CAMT_VERSION,
    CSV_CONTENT_TYPE,
    MATCH_CONFIRMED,
    MATCH_CREATED,
    MATCH_INTERNAL_TRANSFER,
    MATCH_MULTI_VOUCHER,
    MATCH_SPLIT_VOUCHER,
    MAX_MULTI_VOUCHER_MATCHES,
    XML_CONTENT_TYPE,
    InvoiceHint,
    UnmatchedBankVoucher,
    bank_movement,
    get_line,
    get_statement,
    invoices_by_kid,
    is_line_matched_clause,
    list_lines,
    list_statements,
    logger,
    reversed_vouchers,
)
from .auto_settle import (
    AutoSettleKidResult,
    auto_settle_exact_kid_matches,
)
from .balances import (
    BalanceCheckStatus,
    BankAccountBalanceComparison,
    SplitVoucherResult,
    compare_all_bank_account_balances,
    connected_bank_names_by_company,
    resolve_connected_bank_name,
    split_voucher_across_lines,
    update_bank_account_gl_mapping,
)
from .booking import (
    _lock_matching_psd2_instructions,
    _lock_matching_psd2_instructions_for_lines,
    _mark_matching_psd2_instruction_settled,
    _payment_account_for_line,
    book_incoming_ehf_from_line,
    book_incoming_mail_from_line,
    create_composite_from_line,
    create_entry_from_line,
    create_entry_from_line_with_attachments,
    settle_invoice_from_line,
    settle_supplier_invoice_from_line,
)
from .dedup import (
    DedupPlanResult,
    ImportSourceKind,
    PlannedBankLine,
    PlannedRowStatus,
    plan_bank_lines,
)
from .imports import (
    CsvPreviewLine,
    CsvPreviewLineStatus,
    CsvPreviewResult,
    ImportResult,
    _cut,
    import_statement_csv,
    import_statement_file,
    preview_statement_csv,
)
from .reconciliation import (
    _link,
    confirm_match,
    list_unmatched_bank_vouchers,
    match_multiple_vouchers,
    remove_match,
)
from .sources import (
    PSD2_STATEMENT_FORMAT,
    BankAccountSource,
    BankDataLevel,
    DirectBankConnection,
    bank_account_sources,
    direct_bank_names_by_company,
    direct_connections_by_account,
    has_known_balance,
)
from .suggestions import (
    connected_accounts_by_bank_account,
    facts,
    normalize_end_to_end_id,
    psd2_instruction_can_book,
    psd2_instructions_for_lines,
    resolve_psd2_instruction_links,
    suggest,
    suggest_incoming_ehf,
    suggest_incoming_mails,
    suggest_supplier_invoices,
)

__all__ = [
    "CSV_CAMT_VERSION",
    "CSV_CONTENT_TYPE",
    "MATCH_CONFIRMED",
    "MATCH_CREATED",
    "MATCH_INTERNAL_TRANSFER",
    "MATCH_MULTI_VOUCHER",
    "MATCH_SPLIT_VOUCHER",
    "MAX_MULTI_VOUCHER_MATCHES",
    "PSD2_STATEMENT_FORMAT",
    "XML_CONTENT_TYPE",
    "AutoSettleKidResult",
    "BalanceCheckStatus",
    "BankAccountBalanceComparison",
    "BankAccountSource",
    "BankDataLevel",
    "CsvPreviewLine",
    "CsvPreviewLineStatus",
    "CsvPreviewResult",
    "DedupPlanResult",
    "DirectBankConnection",
    "ImportResult",
    "ImportSourceKind",
    "InvoiceHint",
    "PlannedBankLine",
    "PlannedRowStatus",
    "SplitVoucherResult",
    "UnmatchedBankVoucher",
    "_cut",
    "_link",
    "_lock_matching_psd2_instructions",
    "_lock_matching_psd2_instructions_for_lines",
    "_mark_matching_psd2_instruction_settled",
    "_payment_account_for_line",
    "auto_settle_exact_kid_matches",
    "bank_account_sources",
    "bank_movement",
    "book_incoming_ehf_from_line",
    "book_incoming_mail_from_line",
    "compare_all_bank_account_balances",
    "confirm_match",
    "connected_accounts_by_bank_account",
    "connected_bank_names_by_company",
    "create_composite_from_line",
    "create_entry_from_line",
    "create_entry_from_line_with_attachments",
    "direct_bank_names_by_company",
    "direct_connections_by_account",
    "facts",
    "get_line",
    "get_statement",
    "has_known_balance",
    "import_statement_csv",
    "import_statement_file",
    "invoices_by_kid",
    "is_line_matched_clause",
    "list_lines",
    "list_statements",
    "list_unmatched_bank_vouchers",
    "logger",
    "match_multiple_vouchers",
    "normalize_end_to_end_id",
    "plan_bank_lines",
    "preview_statement_csv",
    "psd2_instruction_can_book",
    "psd2_instructions_for_lines",
    "remove_match",
    "resolve_connected_bank_name",
    "resolve_psd2_instruction_links",
    "reversed_vouchers",
    "settle_invoice_from_line",
    "settle_supplier_invoice_from_line",
    "split_voucher_across_lines",
    "suggest",
    "suggest_incoming_ehf",
    "suggest_incoming_mails",
    "suggest_supplier_invoices",
    "update_bank_account_gl_mapping",
]
