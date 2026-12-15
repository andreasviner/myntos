"""Domain errors for A-melding (A02/A03/A07) and Sammenstillingsoppgave.

Subclasses :class:`LedgerError` so :mod:`myntos.api.errors` and
:mod:`myntos.auth.approval_targets` handle them with the accounting core.
"""

from myntos.domain.ledger.errors import LedgerError


class AmeldingError(LedgerError):
    """Base error for A-melding operations."""


class AmeldingNotFoundError(AmeldingError):
    """No A-melding submission with this id belongs to the company."""


class InvalidAmeldingDataError(AmeldingError):
    """Invalid period, range, or missing mandatory employer/employee reporting fields."""


class AmeldingNotReadyError(AmeldingError):
    """The period has blocking pre-flight findings preventing submission."""


class AmeldingNotAvailableError(AmeldingError):
    """Skatteetaten A-melding API or approved Altinn 3 systembruker is unavailable."""


class AmeldingRemoteError(AmeldingError):
    """Skatteetaten rejected or failed an A-melding submission, A03, or A07 call."""


class AmeldingAlreadyClosedError(AmeldingError):
    """The month already has an accepted or filed-elsewhere A-melding."""


class AmeldingNotFiledElsewhereError(AmeldingError):
    """Only an A-melding marked as filed from another program can be withdrawn."""
