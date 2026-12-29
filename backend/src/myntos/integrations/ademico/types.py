"""Constants, exception hierarchy, data models, and pure parsing helpers for Ademico."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

logger = logging.getLogger("myntos.integrations.ademico")

# Ademico V2 serves OAuth2 and Basic Auth on distinct hosts.
DEFAULT_OAUTH2_API_BASE_URL = "https://peppol-api.ademico-software.com"
DEFAULT_BASIC_API_BASE_URL = "https://peppol-api1.ademico-software.com/domibus"
# Ademico issues 1-hour JWTs; refresh a minute early so no request starts with
# a token that expires mid-flight.
_OAUTH2_EXPIRY_MARGIN_SECONDS = 60.0

# Norway's Peppol participant scheme: the organisasjonsnummer. ELMA and
# OpenPeppol register Norwegian businesses under this scheme.
NORWEGIAN_SCHEME = "0192"

# Peppol BIS Billing 3.0 (EHF 3.0) invoice and credit note capabilities
# registered on Norwegian participants at Ademico.
SUPPORTED_DOCUMENTS: tuple[str, ...] = (
    "PEPPOL_BIS_BILLING_UBL_INVOICE_V3",
    "PEPPOL_BIS_BILLING_UBL_CREDIT_NOTE_V3",
)

# Ordinary calls are short: a lookup or status check that hangs costs the user
# a page that will not load. A 10-second connect ceiling tolerates slow TLS
# handshakes to Ademico's EU endpoint without timing out prematurely.
# Submitting an invoice validates the UBL/Schematron synchronously before
# queueing it, and a timeout there leaves nobody knowing whether Ademico
# accepted it.
_HTTP_TIMEOUT = httpx.Timeout(15.0, connect=10.0)
_SEND_TIMEOUT = httpx.Timeout(90.0, connect=10.0)
# Brief pause before retrying an idempotent GET that failed on a transient
# transport error or upstream reload status (never retried for POST/PUT/DELETE).
_GET_RETRY_DELAY = 1.0
_TRANSIENT_GET_STATUSES = frozenset(
    {
        httpx.codes.BAD_GATEWAY,
        httpx.codes.SERVICE_UNAVAILABLE,
        httpx.codes.GATEWAY_TIMEOUT,
    }
)

# Ademico DocumentStatusEnumRO values that mean the document left Ademico over
# AS4 and reached the receiving access point (or further along the buyer flow).
_DELIVERED_STATUSES = frozenset(
    {
        "SENT",
        "TECHNICAL_ACCEPTANCE",
        "BUYER_ACKNOWLEDGE",
        "IN_PROCESS",
        "UNDER_QUERY",
        "CONDITIONALLY_ACCEPTED",
        "ACCEPTED",
        "PARTIALLY_PAID",
        "FULLY_PAID",
    }
)
_FAILED_STATUSES = frozenset({"SEND_FAILED", "REJECTED"})

# The user name Myntos gives Ademico for calling the webhook. Fixed, because the
# secret is the password: a second setting would only be a second thing to get
# out of step between .env and Ademico.
WEBHOOK_USER = "ademico"

# Every V2 request carries the environment token in this header alongside Basic
# Auth; V2 rejects ``accessToken`` in the query string with HTTP 400.
ENVIRONMENT_TOKEN_HEADER = "X-ADEMICO-ENVIRONMENT-TOKEN"  # noqa: S105

# Explicit webhook payload version requested on V2 webhook settings updates.
# Leaving it unset defaults to V1 (which retires on 2027-05-29).
WEBHOOK_PAYLOAD_VERSION = "V2"

# V2 ``notificationType`` sent synchronously by Ademico before saving active V2
# webhook settings; carries no ``eventType`` or ``notificationId``.
WEBHOOK_VERIFICATION_TYPE = "WEBHOOK_VERIFICATION"

# The most notifications one pushed body may carry before the rest are left to
# the sweep. Ademico is told to push one at a time (``bulk: false``); this only
# bounds what a body that says otherwise can make Myntos do in one request.
_MAX_PUSHED_NOTIFICATIONS = 100


class AdemicoError(Exception):
    """Base class for every reason the access point did not do what was asked."""

    def __init__(self, message: str = "", *, logged: bool = False) -> None:
        super().__init__(message)
        self.logged = logged


class AdemicoNotConfiguredError(AdemicoError):
    """Missing credentials. The deployment neither sends nor receives EHF."""


class AdemicoUnavailableError(AdemicoError):
    """Ademico could not be reached, refused our credentials, or answered nonsense."""


class AdemicoNotFoundError(AdemicoError):
    """Ademico holds no entity or document with that id."""


class AdemicoRefusedError(AdemicoError):
    """Ademico refused the request itself, and said why.

    ``problems`` carries Ademico's own error message or validation findings so
    the caller can report what failed on a frozen EHF or registration.
    """

    def __init__(
        self,
        message: str,
        problems: list[str],
        *,
        error_code: str | None = None,
        logged: bool = False,
    ) -> None:
        super().__init__(message, logged=logged)
        self.problems = problems
        self.error_code = error_code


class RecipientUnreachableError(AdemicoError):
    """The buyer is not reachable over Peppol. Nothing was sent or stored."""

    def __init__(self, message: str, problems: list[str]) -> None:
        super().__init__(message)
        self.problems = problems


class ParticipantConflictError(AdemicoError):
    """The orgnr cannot be published to SMP/ELMA (typically registered elsewhere)."""

    def __init__(self, message: str, problems: list[str]) -> None:
        super().__init__(message)
        self.problems = problems


class SendTimedOutError(AdemicoError):
    """The send was made and no answer came, so whether it went is unknown."""


class SendUncertainError(SendTimedOutError):
    """The upload started and the outcome is uncertain (timeout, dropped socket, or 502/503/504)."""


@dataclass(frozen=True)
class RemoteEntity:
    """What Myntos needs from Ademico's record of one legal entity."""

    legal_entity_id: str
    peppol_registration_id: str | None
    orgnr: str
    receiving_enabled: bool
    publish_in_directory: bool = False
    registration_date: str | None = None


@dataclass(frozen=True)
class Delivery:
    """Where a sent document stands, mapped to Myntos's three states."""

    status: str
    failure_category: str | None = None
    failure_message: str | None = None


@dataclass(frozen=True)
class Sent:
    """The answer to a UBL submission: Ademico's transmissionId and initial status."""

    id: str
    delivery: Delivery


@dataclass(frozen=True)
class Notification:
    """One event across the workspace, from the pull queue or a webhook body.

    ``notification_type`` is V2's discriminator (e.g. ``INVOICE_RECEIVING``,
    ``INVOICE_SENDING``) and ``None`` on V1 webhook payloads still in flight
    during migration. ``sbdh_transmission_id`` holds V2's
    ``sbdhInstanceIdentifier`` (or V1's ``sbdhTransmissionId``).
    """

    notification_id: int | None
    event_type: str
    transmission_id: str | None
    sbdh_transmission_id: str | None
    document_id: str | None
    document_type: str | None
    document_status: str | None
    sender: str | None
    receiver: str | None
    received_at: datetime | None
    notification_at: datetime | None
    details: tuple[str, ...] = ()
    notification_type: str | None = None


@dataclass(frozen=True)
class DocumentRecord:
    """Ademico's own record of one exchanged document, from ``GET …/documents``.

    What a webhook is checked against: receiver, sender, type and status here
    come from Ademico over the deployment's credentials, never from a push.
    """

    transmission_id: str
    direction: str
    document_type: str | None
    document_status: str | None
    sender: str | None
    receiver: str | None
    sbdh_transmission_id: str | None
    created_at: datetime | None


@dataclass(frozen=True)
class WebhookSettings:
    """Where Ademico pushes this deployment's events. The password never comes back."""

    active: bool
    bulk: bool
    url: str | None
    authentication: str
    user: str | None
    payload_version: str | None = None


@dataclass(frozen=True)
class _OAuth2Credentials:
    client_id: str
    client_secret: str
    token: str
    token_url: str
    scope: str


@dataclass(frozen=True)
class _BasicCredentials:
    user: str
    password: str
    token: str


@dataclass(frozen=True)
class _CachedOAuth2Token:
    cache_key: tuple[str, str, str, str]
    access_token: str
    usable_until: float


def peppol_address(orgnr: str) -> str:
    """``0192:<orgnr>``, how Peppol names a Norwegian business."""
    return f"{NORWEGIAN_SCHEME}:{orgnr}"


def parse_norwegian_orgnr(peppol_id: str | None) -> str | None:
    """Extract a 9-digit Norwegian orgnr from ``0192:<orgnr>``, or ``None``."""
    if not peppol_id:
        return None
    scheme, sep, ident = peppol_id.strip().partition(":")
    if (
        sep
        and scheme == NORWEGIAN_SCHEME
        and len(ident) == 9
        and ident.isascii()
        and ident.isdigit()
    ):
        return ident
    return None


def _parse_utc(raw: object) -> datetime | None:
    """Parse an Ademico UTC timestamp (V2 ``...Z`` or legacy V1 without a zone suffix)."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        return None
    cleaned = value.replace("\x00", "")
    return cleaned or None


def _ademico_timestamp(when: datetime | None = None) -> str:
    """Format a UTC instant as Ademico V2's ``yyyy-MM-dd'T'HH:mm:ss.SSSZ``."""
    dt = (when or datetime.now(UTC)).astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _normalize_v2_timestamp(raw: str | None) -> str:
    """Ensure a writable Ademico V2 timestamp carries ``Z`` or an explicit offset.

    V2 rejects offset-less timestamps on writes (such as ``registrationDate``).
    An existing value that already carries an offset is preserved verbatim; a
    legacy V1 UTC string without a zone gets an explicit ``Z``.
    """
    if not raw or not raw.strip():
        return _ademico_timestamp()
    text = raw.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return _ademico_timestamp()
    if parsed.tzinfo is not None:
        return text
    return parsed.replace(tzinfo=UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
