"""Domain errors for loans, amortization schedules, and AS dividends.

Every error subclasses :class:`LedgerError` so the API error table and agent
approval target lookup handle them alongside the rest of the accounting core.
"""

from myntos.domain.ledger.errors import LedgerError


class LoanNotFoundError(LedgerError):
    """No loan with this id belongs to the company."""


class LoanEventNotFoundError(LedgerError):
    """No loan event with this id belongs to this loan and company."""


class DividendNotFoundError(LedgerError):
    """No dividend decision with this id belongs to the company."""


class DividendPayoutNotFoundError(LedgerError):
    """No dividend payout with this id belongs to this dividend and company."""


class InvalidLoanDataError(LedgerError):
    """Input validation failed for a loan, loan event, or dividend (including ENK refusal)."""


class LoanStateError(LedgerError):
    """The loan or loan event cannot perform the requested transition in its current state."""


class DividendStateError(LedgerError):
    """The dividend decision or payout cannot perform the requested transition in its state."""
