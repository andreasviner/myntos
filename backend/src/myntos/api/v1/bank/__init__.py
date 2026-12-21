"""Bank import and reconciliation: the account's own record beside the register.

Upload a camt.053 file, see each movement of money it holds next to the voucher
that books it, and for the ones nothing books yet, either confirm the voucher
Myntos suggests, post a new one from the line, or register it as a customer's
payment of an invoice (usually the one whose KID it carries).

Nothing here edits a voucher. Confirming a match writes a link on the bank
line; posting from a line goes through the register's own
:func:`~myntos.domain.ledger.service.record_cash_flow`, and paying an invoice
from one through the invoice's own
:func:`~myntos.domain.faktura.payments.register_payment`. A posted voucher is
history, and the bank agreeing with it is not a reason to touch it.
"""

from __future__ import annotations

from fastapi import APIRouter

from myntos.api.v1.bank import booking, reconciliation, rules, statements, triage
from myntos.api.v1.bank.booking import (
    book_incoming_ehf_from_line,
    book_incoming_mail_from_line,
    create_composite_from_line,
    create_from_line,
    create_from_line_with_attachments,
    settle_invoice_from_line,
    settle_multiple_invoices_from_line,
    settle_supplier_invoice_from_line,
)
from myntos.api.v1.bank.helpers import (
    _ehf_suggestion_response,
    _line_response,
    _mail_suggestion_response,
    _mapping_response,
    _parse_csv_mapping_json,
    _parse_dimension_ids_form,
    _psd2_payment_response,
    _rule_response,
    _rule_suggestion_response,
    _statement_response,
    _suggestion_response,
    _supplier_suggestion_response,
)
from myntos.api.v1.bank.reconciliation import (
    confirm_match,
    list_lines,
    list_unmatched_bank_vouchers,
    match_multiple_vouchers,
    remove_match,
)
from myntos.api.v1.bank.rules import (
    apply_rule_to_line,
    batch_apply_rule_proposals,
    create_rule,
    delete_rule,
    install_starter_rules,
    list_rule_proposals,
    list_rules,
    update_rule,
)
from myntos.api.v1.bank.schemas import (
    ApplyBankRuleRequest,
    BankRuleLineProposalResponse,
    BankRuleResponse,
    BatchApplyBankRulesRequest,
    BatchApplyRuleItemRequest,
    BatchInternalTransfersRequest,
    BatchInternalTransfersResponse,
    BookIncomingEhfFromLineRequest,
    BookIncomingMailFromLineRequest,
    BookSmartLinesRequest,
    BookSmartLinesResponse,
    CompositeFromLineItemRequest,
    ConfirmMatchRequest,
    CreateBankRuleRequest,
    CreateCompositeFromLineRequest,
    CreateFromLineRequest,
    CsvColumnMappingPayload,
    CsvPreviewLineResponse,
    CsvPreviewResponse,
    CustomerAllocationRequest,
    ImportResponse,
    IncomingEhfSuggestionResponse,
    IncomingMailSuggestionResponse,
    InternalTransferSuggestionResponse,
    InvoiceHintResponse,
    LinePsd2PaymentResponse,
    LineResponse,
    MatchedVoucherResponse,
    MatchMultipleVouchersRequest,
    MultiMatchInvoicesRequest,
    ReconciledTransferResponse,
    ReconcileInternalTransferRequest,
    ReconcileInternalTransferResponse,
    RefundHintResponse,
    RuleSuggestionResponse,
    SmartSuggestionResponse,
    StarterRulesResultResponse,
    StatementResponse,
    SuggestionResponse,
    SupplierAllocationRequest,
    SupplierInvoiceSuggestionResponse,
    UnmatchedBankVoucherResponse,
    UpdateBankRuleRequest,
)
from myntos.api.v1.bank.statements import (
    download_statement,
    import_csv_statement,
    import_statement,
    list_statements,
    preview_csv_statement,
)
from myntos.api.v1.bank.triage import (
    book_smart_lines,
    reconcile_internal_transfer,
    reconcile_internal_transfers_batch,
)

router = APIRouter()
router.include_router(statements.router)
router.include_router(reconciliation.router)
router.include_router(booking.router)
router.include_router(rules.router)
router.include_router(triage.router)

__all__ = [
    "ApplyBankRuleRequest",
    "BankRuleLineProposalResponse",
    "BankRuleResponse",
    "BatchApplyBankRulesRequest",
    "BatchApplyRuleItemRequest",
    "BatchInternalTransfersRequest",
    "BatchInternalTransfersResponse",
    "BookIncomingEhfFromLineRequest",
    "BookIncomingMailFromLineRequest",
    "BookSmartLinesRequest",
    "BookSmartLinesResponse",
    "CompositeFromLineItemRequest",
    "ConfirmMatchRequest",
    "CreateBankRuleRequest",
    "CreateCompositeFromLineRequest",
    "CreateFromLineRequest",
    "CsvColumnMappingPayload",
    "CsvPreviewLineResponse",
    "CsvPreviewResponse",
    "CustomerAllocationRequest",
    "ImportResponse",
    "IncomingEhfSuggestionResponse",
    "IncomingMailSuggestionResponse",
    "InternalTransferSuggestionResponse",
    "InvoiceHintResponse",
    "LinePsd2PaymentResponse",
    "LineResponse",
    "MatchMultipleVouchersRequest",
    "MatchedVoucherResponse",
    "MultiMatchInvoicesRequest",
    "ReconcileInternalTransferRequest",
    "ReconcileInternalTransferResponse",
    "ReconciledTransferResponse",
    "RefundHintResponse",
    "RuleSuggestionResponse",
    "SmartSuggestionResponse",
    "StarterRulesResultResponse",
    "StatementResponse",
    "SuggestionResponse",
    "SupplierAllocationRequest",
    "SupplierInvoiceSuggestionResponse",
    "UnmatchedBankVoucherResponse",
    "UpdateBankRuleRequest",
    "_ehf_suggestion_response",
    "_line_response",
    "_mail_suggestion_response",
    "_mapping_response",
    "_parse_csv_mapping_json",
    "_parse_dimension_ids_form",
    "_psd2_payment_response",
    "_rule_response",
    "_rule_suggestion_response",
    "_statement_response",
    "_suggestion_response",
    "_supplier_suggestion_response",
    "apply_rule_to_line",
    "batch_apply_rule_proposals",
    "book_incoming_ehf_from_line",
    "book_incoming_mail_from_line",
    "book_smart_lines",
    "confirm_match",
    "create_composite_from_line",
    "create_from_line",
    "create_from_line_with_attachments",
    "create_rule",
    "delete_rule",
    "download_statement",
    "import_csv_statement",
    "import_statement",
    "install_starter_rules",
    "list_lines",
    "list_rule_proposals",
    "list_rules",
    "list_statements",
    "list_unmatched_bank_vouchers",
    "match_multiple_vouchers",
    "preview_csv_statement",
    "reconcile_internal_transfer",
    "reconcile_internal_transfers_batch",
    "remove_match",
    "router",
    "settle_invoice_from_line",
    "settle_multiple_invoices_from_line",
    "settle_supplier_invoice_from_line",
    "update_rule",
]
