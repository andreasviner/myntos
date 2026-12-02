"""Domain errors for contracts, property leases, and control/HMS checklists."""

from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InvalidReportPeriodError,
)


class ContractNotFoundError(AccountNotFoundError):
    """No company contract with this id belongs to the company."""


class PropertyLeaseNotFoundError(AccountNotFoundError):
    """No property lease with this id belongs to the company."""


class ControlChecklistNotFoundError(AccountNotFoundError):
    """No control or HMS checklist with this id belongs to the company."""


class ControlChecklistItemNotFoundError(AccountNotFoundError):
    """No checklist item with this id belongs to the checklist."""


class InvalidAvtalerDataError(InvalidReportPeriodError):
    """Invalid contract, lease, KPI adjustment, or checklist input."""
