"""Domain errors for CRM and sales pipeline.

Subclasses registered ledger/product errors so :func:`myntos.api.errors.status_for`
deterministically maps every refusal to HTTP 404 or 422 with stable machine codes.
"""

from myntos.domain.ledger.errors import PartyNotFoundError
from myntos.domain.produkter.errors import InvalidProductError


class CrmContactNotFoundError(PartyNotFoundError):
    """No contact person with this id belongs to the company."""


class CrmDealNotFoundError(PartyNotFoundError):
    """No CRM deal with this id belongs to the company."""


class CrmActivityNotFoundError(PartyNotFoundError):
    """No CRM activity with this id belongs to the company."""


class InvalidCrmDataError(InvalidProductError):
    """Input validation failed for a CRM contact, deal, or activity."""
