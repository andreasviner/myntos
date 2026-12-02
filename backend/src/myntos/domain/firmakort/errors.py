"""Domain errors for corporate credit cards and card reconciliation (firmakort).

Every error subclasses registered :class:`LedgerError` types so
:func:`myntos.api.errors.status_for` deterministically maps 404, 409, and 422
responses with stable machine-readable error codes without requiring changes to
shared API error plumbing.
"""

from __future__ import annotations

from myntos.domain.bank.errors import (
    BankLineAlreadyMatchedError,
    BankLineNotFoundError,
    InvalidBankStatementError,
)
from myntos.domain.ledger.errors import BankAccountNotFoundError, DuplicateBankAccountError


class CorporateCardNotFoundError(BankAccountNotFoundError):
    """No corporate card with this id belongs to the company (404)."""


class CardTransactionNotFoundError(BankLineNotFoundError):
    """No corporate card transaction with this id belongs to the company (404)."""


class DuplicateCorporateCardError(DuplicateBankAccountError):
    """A corporate card with conflicting identifying attributes already exists (409)."""


class CardTransactionStateError(BankLineAlreadyMatchedError):
    """The card or card transaction is not in a state that allows the requested action (409)."""


class InvalidCorporateCardError(InvalidBankStatementError):
    """Invalid corporate card configuration, account, amount, or booking payload (422)."""


class InvalidCardStatementError(InvalidBankStatementError):
    """Uploaded corporate card CSV statement could not be parsed (422)."""
