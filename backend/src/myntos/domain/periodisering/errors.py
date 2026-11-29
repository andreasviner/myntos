"""Domain errors for accruals (periodisering).

Every error subclasses :class:`LedgerError` so the API error table and agent
approval target lookup handle them with the rest of the accounting core.
"""

from myntos.domain.ledger.errors import LedgerError


class AccrualScheduleNotFoundError(LedgerError):
    """No accrual schedule with this id belongs to the company."""


class InvalidAccrualError(LedgerError):
    """The schedule input, account choice, or requested action violates accrual rules."""


class AccrualNothingToPostError(LedgerError):
    """There are no unposted installments eligible to post for the requested criteria."""


class AccrualNotCancellableError(LedgerError):
    """There are no remaining unposted installments left to cancel on this schedule."""


class AccrualNothingToReverseError(LedgerError):
    """There are no posted unreversed vouchers left to reverse on this schedule."""
