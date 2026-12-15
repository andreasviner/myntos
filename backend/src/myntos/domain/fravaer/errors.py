"""Domain errors for vacation, absence management, and NAV Inntektsmelding (ferie og fravær).

Every error subclasses :class:`LedgerError` so the central API error handler
renders consistent ``{"detail", "code"}`` JSON payloads alongside the rest of
the accounting core.
"""

from myntos.domain.ledger.errors import LedgerError


class FravaerError(LedgerError):
    """Base error for vacation, sick leave, and Inntektsmelding operations."""


class AbsenceNotFoundError(FravaerError):
    """No absence record with this id belongs to the company."""


class InntektsmeldingNotFoundError(FravaerError):
    """No NAV Inntektsmelding draft with this id belongs to the company."""


class AbsenceOverlapError(FravaerError):
    """Another active absence record already overlaps this date range for the employee."""


class AbsenceStateError(FravaerError):
    """The absence record is not in a state that permits the requested action."""


class InvalidAbsenceDataError(FravaerError):
    """Invalid absence dates, vacation carryover, degree percentage, or Inntektsmelding input."""


class NavForespoerselNotFoundError(FravaerError):
    """No synced NAV Inntektsmelding request (forespørsel) with this id belongs to the company."""


class NavSykmeldingNotFoundError(FravaerError):
    """No synced NAV sykmelding with this id belongs to the company."""


class NavInntektsmeldingStateError(FravaerError):
    """The Inntektsmelding draft or NAV request is not in a state that permits this action."""


class NavInntektsmeldingNotAvailableError(FravaerError):
    """NAV LPS integration or required Altinn 3 systembruker right is not configured."""


class NavInntektsmeldingRemoteError(FravaerError):
    """NAV LPS API or Maskinporten refused or could not complete the request."""
