"""Domain errors for the accounting bureau workspace (byråfunksjonalitet)."""

from __future__ import annotations


class ByraaError(Exception):
    """Base error for the accounting bureau workspace."""


class AmlCheckNotFoundError(ByraaError):
    """No AML/KYC assessment with that id exists for this company."""


class EngagementLetterNotFoundError(ByraaError):
    """No oppdragsavtale with that id exists for this company."""


class ChecklistNotFoundError(ByraaError):
    """No quality-control checklist with that id exists for this company."""


class ChecklistItemNotFoundError(ByraaError):
    """No checklist item with that id exists on this checklist."""


class VoucherCommentNotFoundError(ByraaError):
    """No voucher comment with that id exists for this company."""


class InvalidByraaDataError(ByraaError):
    """Submitted bureau workspace field failed Norwegian validation rules."""
