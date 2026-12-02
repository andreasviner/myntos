"""Domain errors for climate and ESG accounting (klimaregnskap)."""

from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    InvalidReportPeriodError,
)


class ClimateOverrideNotFoundError(AccountNotFoundError):
    """No climate activity override with this id belongs to the company."""


class InvalidClimateDataError(InvalidReportPeriodError):
    """Invalid climate scope, unit, quantity, or CO2e value."""
