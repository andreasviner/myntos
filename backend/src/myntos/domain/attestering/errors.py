"""Domain errors for the purchase and expense approval flow (attestering).

Every error inherits from :class:`~myntos.domain.ledger.errors.LedgerError` so
it integrates with the shared API error handler and agent approval target
lookup without adding a separate exception hierarchy.
"""

from __future__ import annotations

from myntos.domain.ledger.errors import LedgerError


class AttesteringError(LedgerError):
    """Base error for approval rules and approval requests."""


class ApprovalRuleNotFoundError(AttesteringError):
    """The requested approval rule does not exist in this company."""


class ApprovalRequestNotFoundError(AttesteringError):
    """The requested approval request does not exist in this company."""


class InvalidApprovalError(AttesteringError):
    """The approval rule or action payload is invalid."""


class ApprovalConflictError(InvalidApprovalError):
    """The approval request or target document is not in a valid state for this action."""


class ApprovalForbiddenError(AttesteringError):
    """The caller is not allowed to approve, reject, or withdraw this request."""


class AlreadyApprovedByUserError(AttesteringError):
    """The caller already approved step 1 of a two-person approval request."""


class ApprovalRequiredBeforePaymentError(AttesteringError):
    """A blocking approval rule requires approval before paying this supplier invoice."""
