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


class SupplierInvoiceNotPayableError(LeverandorError):
    """A payment cannot be registered on a reversed or already settled supplier invoice."""


class SupplierInvoiceAlreadyReversedError(LeverandorError):
    """The supplier invoice's purchase voucher has already been reversed."""


class SupplierInvoiceHasPaymentsError(LeverandorError):
    """Cannot reverse a supplier invoice while payments still stand against it.

    Reversing the purchase voucher alone would leave orphaned 2400 payment lines
    and a negative payable balance; the payments must be reversed first.
    """
