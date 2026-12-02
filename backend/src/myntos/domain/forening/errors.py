"""Domain errors for associations and nonprofits (forening)."""

from myntos.domain.ledger.errors import (
    AccountNotFoundError,
    DuplicateAccountError,
    InvalidReportPeriodError,
)


class AssociationMemberNotFoundError(AccountNotFoundError):
    """No association member with this id belongs to the company."""


class DonorGiftNotFoundError(AccountNotFoundError):
    """No donor gift with this id belongs to the company."""


class DuplicateMemberNumberError(DuplicateAccountError):
    """A member with this member number already exists in the company."""


class InvalidForeningDataError(InvalidReportPeriodError):
    """Invalid member, gift, dues invoicing, or momskompensasjon input."""
