"""Domain errors for travel claims, outlays, and ENK kjørebok.

Every error subclasses :class:`LedgerError` so the API error table and agent
approval target lookup handle them alongside the rest of the accounting core.
"""

from myntos.domain.ledger.errors import LedgerError


class TravelClaimNotFoundError(LedgerError):
    """No travel claim with this id belongs to the company."""


class InvalidTravelClaimError(LedgerError):
    """The claim input, item shape, account choice, or reason violates travel rules."""


class UnsupportedRateYearError(LedgerError):
    """Myntos does not carry confirmed statutory travel rates for the requested year."""


class EnkDiettNotAllowedError(LedgerError):
    """Sole traders (ENK) cannot claim flat-rate diett or unsubstantiated nattillegg."""


class EnkKmCapExceededError(LedgerError):
    """Cumulative ENK business driving for the vehicle would reach or exceed 6 000 km/year."""


class ClaimNotEditableError(LedgerError):
    """Only draft claims (utkast) can be modified."""


class ClaimNotDeletableError(LedgerError):
    """Posted, paid, or reversed claims cannot be deleted (bokføringsloven)."""


class ClaimNotApprovableError(LedgerError):
    """The claim is not in a state that can be approved."""


class ClaimNotBookableError(LedgerError):
    """The claim cannot be booked in its current status."""


class ClaimNotPayableError(LedgerError):
    """The claim cannot be marked paid (wrong status or ENK kjørebok settled via 2060)."""


class ClaimNotReversibleError(LedgerError):
    """The claim has no posted unreversed vouchers to reverse."""
