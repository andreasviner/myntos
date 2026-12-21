"""Refusals for third-party webshop, payment-provider, and POS connectors.

Subclasses :class:`~myntos.domain.ledger.errors.LedgerError` so every refusal flows
through :mod:`myntos.api.errors` as structured JSON (``{"detail", "code"}``) with
Norwegian Bokmål prose (auto-localized for English clients) and a stable machine code.
"""

from __future__ import annotations

from myntos.domain.ledger.errors import LedgerError


class KoblingerError(LedgerError):
    """Base refusal for third-party commerce connectors and synced events."""


class ConnectionNotFoundError(KoblingerError):
    """Requested connector connection does not exist for this company."""


class ConnectorEventNotFoundError(KoblingerError):
    """Requested synced commerce event does not exist for this company."""


class UnknownConnectorProviderError(KoblingerError):
    """Requested connector provider slug is not registered."""


class InvalidConnectorConfigError(KoblingerError):
    """Invalid connector credentials, store URL, mapping account, or sync setting."""


class ConnectorAuthError(KoblingerError):
    """Provider rejected the supplied credentials, token, or webhook signature."""


class ConnectorSyncError(KoblingerError):
    """External provider API failed or returned an unusable payload during sync."""


class ConnectorEventAlreadyBookedError(KoblingerError):
    """Synced event has already been booked as an immutable voucher in journal BILAG."""


class ConnectorEventNeedsReviewError(KoblingerError):
    """Synced event has ambiguous VAT, FX, or balance warnings requiring confirmation."""


class ConnectorOAuthNotConfiguredError(KoblingerError):
    """Platform OAuth app credentials are not configured for this provider in this deployment."""


class ConnectorLimitReachedError(KoblingerError):
    """Company has reached the maximum number of active commerce connections."""


class ConnectorEncryptionUnavailableError(KoblingerError):
    """Production deployment lacks a field-encryption key for third-party credentials."""


GENERIC_BOOKING_ERROR = "Uventet feil ved bokføring. Prøv igjen eller bokfør manuelt."


def is_safe_domain_error(err: Exception) -> bool:
    """True when ``err`` is a handled 4xx domain error safe to store in event error_message."""
    from myntos.api.errors.registry import is_handled_error, status_for

    return is_handled_error(err) and status_for(err) < 500
