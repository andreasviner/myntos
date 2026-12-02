"""Domain errors for group consolidation (konsern) and advanced tax schedules.

Inherits from the ledger and identity error hierarchies so
:func:`myntos.api.errors.status_for` maps 403/404/409/422 deterministically
with stable snake_case machine codes.
"""

from myntos.domain.identity.errors import PermissionDeniedError
from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    DuplicateAccountError,
    InvalidReportPeriodError,
)


class KonsernGroupNotFoundError(AccountNotFoundError):
    """No company group with this id belongs to the company."""


class KonsernMemberNotFoundError(AccountNotFoundError):
    """No group member with this id belongs to the company group."""


class KonsernEliminationNotFoundError(AccountNotFoundError):
    """No intercompany elimination with this id belongs to the company group."""


class DuplicateKonsernMemberError(DuplicateAccountError):
    """This company is already a member of the group."""


class InvalidKonsernDataError(InvalidReportPeriodError):
    """Invalid group configuration, elimination line, or advanced tax payload."""


class UnauthorizedGroupMemberError(PermissionDeniedError):
    """The caller lacks ledger:read access to one or more member companies in the group."""
