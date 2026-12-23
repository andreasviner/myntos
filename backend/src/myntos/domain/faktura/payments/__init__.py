"""Customer payments, foreign-currency settlement (agio/disagio), overpayments,
and credit-note refunds on 1500 Kundefordringer.

An issued invoice is revenue and a debit on 1500 (kundefordringer) the day it
is issued (:func:`myntos.domain.faktura.service.issue`). The money arriving is
a second event, booked as its own voucher in the cash journal: bank/cash
debited, 1500 credited with the customer and ``settles_document_pk``.

**The link lives on the ledger line.** Every payment, write-off, reminder, and
credit-note refund reads its state straight off ``TransactionLine.settles_document_pk``
and nets reversals automatically, so nothing can drift out of sync with the GL.
"""

from __future__ import annotations

from .refunds import (
    refund_settlement_of,
    refund_settlements,
    register_credit_note_refund,
)
from .reversals import (
    reverse_all_payments,
    reverse_cashflow_voucher,
    reverse_payment,
)
from .settlements import (
    _NON_PAYMENT_VOUCHER_TYPES,
    register_payment,
    settlement_of,
    settlements,
)
from .transfer import transfer_payments_between_invoices
from .types import (
    CreditNoteRefund,
    InvoicePayment,
    PaymentState,
    RefundSettlement,
    Settlement,
    _format_money,
    _is_payable_kind,
    _is_refundable_kind,
    _signed_doc_amount,
    _voucher_breakdowns,
    _VoucherBreakdown,
    today_in_norway,
)

__all__ = [
    "_NON_PAYMENT_VOUCHER_TYPES",
    "CreditNoteRefund",
    "InvoicePayment",
    "PaymentState",
    "RefundSettlement",
    "Settlement",
    "_VoucherBreakdown",
    "_format_money",
    "_is_payable_kind",
    "_is_refundable_kind",
    "_signed_doc_amount",
    "_voucher_breakdowns",
    "refund_settlement_of",
    "refund_settlements",
    "register_credit_note_refund",
    "register_payment",
    "reverse_all_payments",
    "reverse_cashflow_voucher",
    "reverse_payment",
    "settlement_of",
    "settlements",
    "today_in_norway",
    "transfer_payments_between_invoices",
]
