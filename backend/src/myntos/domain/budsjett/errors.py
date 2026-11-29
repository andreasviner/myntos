"""Refusals from the budget domain.

Subclasses of :class:`~myntos.domain.ledger.errors.LedgerError` so the ledger's
domain error handler renders them cleanly through :mod:`myntos.api.errors`.
"""

from __future__ import annotations

from myntos.domain.ledger.errors import LedgerError


class BudgetError(LedgerError):
    """Base error for budget operations."""


class BudgetNotFoundError(BudgetError):
    """No budget exists for this company and financial year (404)."""


class InvalidBudgetError(BudgetError):
    """Budget input failed domain validation (422)."""


class NoPriorYearDataError(BudgetError):
    """Prior financial year has no posted income or cost lines to copy from (409)."""
