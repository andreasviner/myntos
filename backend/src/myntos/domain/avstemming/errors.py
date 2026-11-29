"""Domain errors for the reconciliation center and guided tax bookings."""

from myntos.domain.ledger.errors import LedgerError


class InvalidReconciliationPeriodError(LedgerError):
    """The requested reconciliation year or cutoff date is invalid."""


class InvalidTaxBookingError(LedgerError):
    """The requested forskuddsskatt or skatteoppgjør entry cannot be posted as given."""
