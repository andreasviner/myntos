"""Refusals from the supplier invoice (accounts payable) domain.

Same convention as :mod:`myntos.domain.faktura.errors`: domain meaning here,
HTTP status codes in :mod:`myntos.api.errors`, Norwegian messages for the user.
"""

from __future__ import annotations


class LeverandorError(Exception):
    """Base class for every refusal from the supplier invoice domain."""


class SupplierInvoiceNotFoundError(LeverandorError):
    """No such supplier invoice in this company.

    Same error whether the id does not exist or belongs to another company, so
    ids cannot be probed across tenants.
    """


class NotASupplierError(LeverandorError):
    """The party on a supplier invoice must be registered as a leverandør."""


class InvalidSupplierInvoiceError(LeverandorError):
    """The supplier invoice data cannot be posted as given (bad date, currency, or lines)."""


class DuplicateSupplierInvoiceError(LeverandorError):
    """An active supplier invoice or credit note with this number already exists."""


class SupplierInvoiceNotPayableError(LeverandorError):
    """A payment cannot be registered on a reversed or already settled supplier invoice."""


class SupplierInvoiceAlreadyReversedError(LeverandorError):
    """The supplier invoice's purchase voucher has already been reversed."""


class SupplierInvoiceHasPaymentsError(LeverandorError):
    """Cannot reverse a supplier invoice while payments still stand against it.

    Reversing the purchase voucher alone would leave orphaned 2400 payment lines
    and a negative payable balance; the payments must be reversed first.
    """


class SupplierPrepaymentNotFoundError(LeverandorError):
    """No such supplier prepayment in this company."""


class SupplierPrepaymentApplicationNotFoundError(LeverandorError):
    """No such supplier prepayment application in this company."""


class InvalidSupplierPrepaymentError(LeverandorError):
    """The prepayment input, account choice, date, or reversal reason is invalid."""


class PrepaymentSupplierMismatchError(LeverandorError):
    """A supplier prepayment can only be applied to an invoice from the same supplier."""


class PrepaymentExceedsRemainingError(LeverandorError):
    """The requested application amount exceeds the prepayment's remaining open balance."""


class PrepaymentAlreadyReversedError(LeverandorError):
    """The supplier prepayment has already been reversed."""


class PrepaymentHasApplicationsError(LeverandorError):
    """Cannot reverse a supplier prepayment while non-reversed applications still stand."""


class PrepaymentApplicationAlreadyReversedError(LeverandorError):
    """The prepayment application has already been reversed."""


class SupplierCreditNoteApplicationNotFoundError(SupplierInvoiceNotFoundError):
    """No such supplier credit-note offset application in this company."""


class InvalidCreditNoteOffsetError(InvalidSupplierInvoiceError):
    """The credit-note offset target, currency, amount, or reversal reason is invalid."""


class CreditNoteOffsetSupplierMismatchError(PrepaymentSupplierMismatchError):
    """A supplier credit note can only be offset against an invoice from the same supplier."""


class CreditNoteOffsetExceedsRemainingError(PrepaymentExceedsRemainingError):
    """The requested offset exceeds the credit note's remaining open balance."""


class CreditNoteOffsetAlreadyReversedError(PrepaymentApplicationAlreadyReversedError):
    """The supplier credit-note offset application has already been reversed."""


class CreditNoteHasOffsetApplicationsError(SupplierInvoiceHasPaymentsError):
    """Cannot reverse a credit note or invoice while non-reversed offsets still stand."""
