"""Domain errors for quotes and order confirmations (tilbud og ordrebekreftelse)."""

from __future__ import annotations


class TilbudError(Exception):
    """Base class for every quote and order confirmation refusal."""


class QuoteNotFoundError(TilbudError):
    """No quote or order confirmation with that id exists in this company."""


class QuoteNotEditableError(TilbudError):
    """The quote has already been converted to an invoice and can no longer be edited."""


class QuoteNotDeletableError(TilbudError):
    """Only draft quotes (status 'utkast') can be deleted."""


class QuoteAlreadyInvoicedError(TilbudError):
    """The quote has already been converted into a draft invoice."""


class InvalidQuoteTransitionError(TilbudError):
    """The requested lifecycle transition is not allowed from the quote's current status."""


class InvalidQuoteError(TilbudError):
    """Quote fields or lines failed validation."""
