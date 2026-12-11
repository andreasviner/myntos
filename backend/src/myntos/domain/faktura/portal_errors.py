"""Domain refusal classes for customer portal links, customer groups,
mass invoicing, invoice extra attachments, and scheduled auto-purring plans.

Each class subclasses an existing :class:`~myntos.domain.faktura.errors.FakturaError`
or :class:`~myntos.domain.identity.errors.IdentityError` base mapped in
:mod:`myntos.api.errors` so MRO status resolution maps every refusal to its exact
HTTP status code while preserving its own machine-readable ``code``.
"""

from __future__ import annotations

from myntos.domain.faktura.errors import (
    AlreadyCreditedError,
    InvalidLineError,
    InvalidLogoError,
    InvalidReminderError,
    InvoiceNotDraftError,
    InvoiceNotFoundError,
    NotPayableError,
)
from myntos.domain.identity.errors import InvalidEmailTokenError


class ShareLinkNotFoundError(InvoiceNotFoundError):
    """No share link matches this id or token (404)."""


class ShareLinkInactiveError(InvalidEmailTokenError):
    """The document share link has expired or been revoked by the sender (400)."""


class QuoteResponseNotAllowedError(NotPayableError):
    """This link does not accept a quote decision in its current state (409)."""


class InvalidPortalRequestError(InvalidLineError):
    """The document portal or email request failed validation (422)."""


class CustomerGroupNotFoundError(InvoiceNotFoundError):
    """No customer group with that id exists in this company (404)."""


class DuplicateCustomerGroupError(AlreadyCreditedError):
    """A customer group with this name already exists in this company (409)."""


class InvalidCustomerGroupError(InvalidLineError):
    """The customer group or mass invoicing request failed validation (422)."""


class InvalidAutoPurringPlanError(InvalidReminderError):
    """The automatic purring plan violates Norwegian statutory reminder rules (422)."""


class InvoiceExtraAttachmentNotFoundError(InvoiceNotFoundError):
    """No extra invoice attachment with that id exists on this invoice (404)."""


class InvalidInvoiceAttachmentError(InvalidLogoError):
    """The uploaded extra invoice attachment is empty, too large, or unsupported (422)."""


class LockedEhfAttachmentError(InvoiceNotDraftError):
    """Attachment is embedded in an issued EHF XML and cannot be deleted (409)."""
