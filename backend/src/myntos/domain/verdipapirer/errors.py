"""Refusals from the securities and tax-wealth valuation register.

Subclasses of :class:`~myntos.domain.ledger.errors.LedgerError`, mapped to
HTTP status codes in :mod:`myntos.api.errors`.
"""

from myntos.domain.ledger.errors import LedgerError


class VerdipapirError(LedgerError):
    """Base error for owned securities and formue valuations."""


class OwnedSecurityNotFoundError(VerdipapirError):
    """No such security in this company (or belonging to another company)."""


class FormueValuationNotFoundError(VerdipapirError):
    """No such formue valuation in this company (or belonging to another company)."""


class InvalidOwnedSecurityError(VerdipapirError):
    """One or more fields of the owned security are invalid."""


class InvalidFormueValuationError(VerdipapirError):
    """One or more fields of the formue valuation are invalid."""


class SecurityTransactionNotFoundError(VerdipapirError):
    """No such security transaction or transfer in this company."""


class SecurityStateError(VerdipapirError):
    """Action conflicts with the security's or transaction's current state."""
