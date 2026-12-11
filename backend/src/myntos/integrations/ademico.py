"""Ademico — the Peppol access point that sends and receives EHF documents.

From 1 January 2027 a sale to another bokføringspliktig is documented by an
e-invoice, and an e-invoice is only delivered when it travels over Peppol.
Peppol is not something a program joins on its own: every sender and receiver
goes through an access point certified by OpenPeppol, and Ademico Software
(Belgium, EEA) is the one this deployment uses.

Myntos writes the outgoing EHF and freezes it at issue
(:mod:`myntos.domain.faktura.ehf`); this module hands that frozen XML to
Ademico unchanged as a multipart UBL submission, follows its delivery status,
manages each company's legal entity and SMP receiving flag, reads the events
Ademico reports for every company in Myntos at once, and tells Ademico where to
push them.

Four choices shape it (docs/integrations/peppol.md):

**The frozen XML, byte for byte.** ``POST /api/peppol/v2/invoices/ubl-submissions``
takes the stored ``ehf_xml`` verbatim. Nothing is rebuilt or e-mailed.

**Send-only by default; receiving is explicit opt-in.** A new company is
created with ``peppolRegistration: false`` and ``publishInPeppolDirectory: false``,
which registers the sender locally at Ademico without touching ELMA or any
existing supplier-invoice inbox. Enabling receiving sets ``peppolRegistration:
true`` on that registration, publishing the company in SML/SMP so supplier
invoices arrive in Myntos.

**Events for the whole workspace.** A delivery or a received document for
*every* legal entity under the deployment's credentials comes through one
channel: pushed to Myntos's webhook, or read from ``GET …/notifications``. Each
polled notification is consumed (``DELETE``) only after Myntos has committed the
result locally (myntos.integrations.peppol_sync); pushed notifications are
acknowledged by returning HTTP 2xx.

**A push is checked against Ademico's own record.** Ademico cannot sign a
webhook body, so :func:`find_document` reads each pushed document back with the
deployment's credentials before anything is believed.

One set of deployment credentials plus the environment token in the
``X-ADEMICO-ENVIRONMENT-TOKEN`` header for the whole deployment: OAuth2 client
credentials (preferred: ``ADEMICO_CLIENT_ID``, ``ADEMICO_CLIENT_SECRET``,
``ADEMICO_TOKEN``, exchanging for a short-lived Bearer JWT cached in memory) or
legacy Basic Auth (``ADEMICO_USER``, ``ADEMICO_PASSWORD``, ``ADEMICO_TOKEN``).
V2 rejects ``accessToken`` in the query string. Logging never carries a
document body or credentials: every request is an invoice and an error body may
quote it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from weakref import WeakKeyDictionary

import httpx
from pydantic import SecretStr

from myntos.core.config import get_settings

logger = logging.getLogger(__name__)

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


_cached_oauth2_token: _CachedOAuth2Token | None = None
_token_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = WeakKeyDictionary()


def _monotonic() -> float:
    """Monotonic clock seam so tests can expire cached OAuth2 tokens deterministically."""
    return time.monotonic()


def _token_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _token_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _token_locks[loop] = lock
    return lock


def reset_token_cache() -> None:
    """Clear the in-memory OAuth2 access token cache (for tests)."""
    global _cached_oauth2_token
    _cached_oauth2_token = None


def _secret(value: SecretStr | None) -> str | None:
    if value is None:
        return None
    text = value.get_secret_value().strip()
    return text or None


def _auth_config() -> _OAuth2Credentials | _BasicCredentials | None:
    """Resolve active Ademico credentials, preferring OAuth2 over Basic Auth.

    A blank variable in ``.env`` is how a deployment or test suite turns
    Peppol off, so half-filled credentials must never reach the live gateway.
    Half-configured OAuth2 (client id without secret, or vice versa) fails
    closed rather than silently falling back to legacy Basic Auth.
    """
    settings = get_settings()
    token = _secret(settings.ademico_token)
    if token is None:
        return None
    client_id = (settings.ademico_client_id or "").strip()
    client_secret = _secret(settings.ademico_client_secret)
    if client_id or client_secret is not None:
        token_url = (settings.ademico_oauth2_token_url or "").strip()
        if not client_id or client_secret is None or not token_url:
            return None
        scope = (settings.ademico_oauth2_scope or "").strip()
        return _OAuth2Credentials(
            client_id=client_id,
            client_secret=client_secret,
            token=token,
            token_url=token_url,
            scope=scope,
        )
    user = (settings.ademico_user or "").strip()
    password = _secret(settings.ademico_password)
    if not user or password is None:
        return None
    return _BasicCredentials(user=user, password=password, token=token)


def is_configured() -> bool:
    """Whether this deployment has Ademico credentials configured."""
    return _auth_config() is not None


def auth_mode() -> Literal["oauth2", "basic"] | None:
    """Which Ademico authentication scheme is active, or ``None`` if unconfigured."""
    active = _auth_config()
    if isinstance(active, _OAuth2Credentials):
        return "oauth2"
    if isinstance(active, _BasicCredentials):
        return "basic"
    return None


def api_base_url(auth: _OAuth2Credentials | _BasicCredentials | None = None) -> str:
    """Resolved Ademico API base URL for the active authentication mode."""
    settings = get_settings()
    explicit = (settings.ademico_api_base_url or "").strip()
    if explicit:
        return explicit.rstrip("/")
    active = auth if auth is not None else _auth_config()
    if isinstance(active, _OAuth2Credentials):
        return DEFAULT_OAUTH2_API_BASE_URL
    return DEFAULT_BASIC_API_BASE_URL


def peppol_address(orgnr: str) -> str:
    """``0192:<orgnr>``, how Peppol names a Norwegian business."""
    return f"{NORWEGIAN_SCHEME}:{orgnr}"


def parse_norwegian_orgnr(peppol_id: str | None) -> str | None:
    """Extract a 9-digit Norwegian orgnr from ``0192:<orgnr>``, or ``None``."""
    if not peppol_id:
        return None
    scheme, sep, ident = peppol_id.strip().partition(":")
    if sep and scheme == NORWEGIAN_SCHEME and len(ident) == 9 and ident.isdigit():
        return ident
    return None


def _client(timeout: httpx.Timeout = _HTTP_TIMEOUT) -> httpx.AsyncClient:
    """The HTTP client. A function so tests can hand in a mock transport."""
    return httpx.AsyncClient(timeout=timeout)


def _parse_utc(raw: object) -> datetime | None:
    """Parse an Ademico UTC timestamp (V2 ``...Z`` or legacy V1 without a zone suffix)."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _error_details(body: object) -> tuple[str | None, list[str]]:
    """Extract Ademico's error code and human-readable problem list from a response body.

    Ademico uses two shapes across its endpoints: flat ``ApplicationMessage``
    (``{"code": ..., "message": "..."}``) on entity/webhook/auth errors, and
    ``FileSubmissionResultErrorROV2`` (``{"message": {"code": ..., "message": "..."},
    "validationReport": {...}}``) on UBL submission errors.
    """
    if not isinstance(body, dict):
        return None, []
    code = body.get("code")
    code_str = str(code) if isinstance(code, str) and code else None
    problems: list[str] = []
    message = body.get("message")
    if isinstance(message, dict):
        nested_code = message.get("code")
        if code_str is None and isinstance(nested_code, str) and nested_code:
            code_str = nested_code
        nested_msg = message.get("message")
        if isinstance(nested_msg, str) and nested_msg.strip():
            problems.append(nested_msg.strip())
    elif isinstance(message, str) and message.strip():
        problems.append(message.strip())
    # Validation reports or details arrays may list individual Schematron/XSD findings.
    for key in ("details", "errors"):
        items = body.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    msg = item.get("message") or item.get("description")
                    item_code = item.get("code")
                    if isinstance(msg, str) and msg.strip():
                        text = f"{item_code}: {msg.strip()}" if item_code else msg.strip()
                        if text not in problems:
                            problems.append(text)
                elif isinstance(item, str) and item.strip() and item.strip() not in problems:
                    problems.append(item.strip())
    report = body.get("validationReport")
    if isinstance(report, dict):
        for item in report.get("validationErrors") or []:
            if isinstance(item, dict):
                msg = item.get("message")
                rule = item.get("ruleId") or item.get("code")
                if isinstance(msg, str) and msg.strip():
                    text = f"[{rule}] {msg.strip()}" if rule else msg.strip()
                    if text not in problems:
                        problems.append(text)
        # PeppolValidationReportROV2 splits XML, XSD and Schematron findings by stage.
        for stage_key, msgs_key in (
            ("xmlValidationReport", "xmlValidationMessages"),
            ("xsdValidationReport", "xsdValidationMessages"),
        ):
            stage = report.get(stage_key)
            if isinstance(stage, dict):
                for item in stage.get(msgs_key) or []:
                    if isinstance(item, dict) and item.get("errorLevel") not in ("WARNING", "INFO"):
                        desc = item.get("description") or item.get("message")
                        if isinstance(desc, str) and desc.strip() and desc.strip() not in problems:
                            problems.append(desc.strip())
        for stage in report.get("schematronValidationReport") or []:
            if not isinstance(stage, dict):
                continue
            for item in stage.get("schematronValidationMessages") or []:
                if isinstance(item, dict) and item.get("errorLevel") not in ("WARNING", "INFO"):
                    desc = item.get("description") or item.get("message")
                    rule = item.get("errorId") or item.get("ruleId") or item.get("code")
                    if isinstance(desc, str) and desc.strip():
                        text = f"[{rule}] {desc.strip()}" if rule else desc.strip()
                        if text not in problems:
                            problems.append(text)
    return code_str, problems[:20]


def _is_participant_conflict(code: str | None, problems: list[str]) -> bool:
    """Whether an Ademico refusal means the orgnr is already registered in SML/SMP.

    Ademico V2 reports an ELMA/SML conflict on ``PUT …/peppol-registrations/{id}``
    (and legal-entity creation with ``peppolRegistration: true``) under
    ``LEGAL_ENTITY_ERROR`` — the same broad code it uses for payload validation
    errors such as a missing ``registrationDate`` — with a message like
    ``"Legal entity [0192:…] is already registered in the Peppol network(SML)"``
    (observed in production 2026-12-06). Match that specific SML/SMP conflict
    alongside ``PARTICIPANT_ERROR`` so genuine payload bugs still log at ERROR
    and reach ``/drift/``.
    """
    if code == "PARTICIPANT_ERROR":
        return True
    if code != "LEGAL_ENTITY_ERROR":
        return False
    for problem in problems:
        lower = problem.casefold()
        if "already registered" in lower and (
            "peppol network" in lower or "sml" in lower or "smp" in lower
        ):
            return True
    return False


def _safe_problem_summary(problems: list[str], *, limit: int = 400) -> str:
    """Compact one-line summary of Ademico error findings for the local journal.

    Never persisted to ``server_error`` (which keeps only the static log
    template), and capped so an upstream validation report never floods the
    journal. Credentials and raw request bodies never enter ``problems``.
    """
    cleaned = [" ".join(item.split()) for item in problems if item and item.strip()]
    if not cleaned:
        return "-"
    joined = "; ".join(cleaned)
    return joined if len(joined) <= limit else f"{joined[: limit - 1]}…"


def _safe_response_hint(response: httpx.Response, body: object, problems: list[str]) -> str:
    """Diagnostic summary of an Ademico error response without secrets or raw bodies."""
    if problems:
        return _safe_problem_summary(problems)
    if isinstance(body, dict) and body:
        keys = ",".join(sorted(str(key) for key in body)[:20])
        return f"keys={keys}"
    content_type = (response.headers.get("content-type") or "unknown").split(";", 1)[0].strip()
    return f"content_type={content_type} bytes={len(response.content)}"


def _oauth2_error_summary(response: httpx.Response) -> str:
    """Standard RFC 6749 error fields from an OAuth2 failure without logging tokens or secrets."""
    try:
        payload: object = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        parts: list[str] = []
        for field in ("error", "error_description", "code", "message"):
            value = payload.get(field)
            if isinstance(value, str) and value.strip():
                parts.append(f"{field}={' '.join(value.split())}")
        if parts:
            joined = "; ".join(parts)
            return joined if len(joined) <= 300 else f"{joined[:299]}…"
        if payload:
            keys = ",".join(sorted(str(key) for key in payload)[:20])
            return f"keys={keys}"
    content_type = (response.headers.get("content-type") or "unknown").split(";", 1)[0].strip()
    return f"content_type={content_type} bytes={len(response.content)}"


async def _fetch_oauth2_token(creds: _OAuth2Credentials) -> tuple[str, float]:
    """Request a fresh OAuth2 JWT access token via the client_credentials grant."""
    form: dict[str, str] = {"grant_type": "client_credentials"}
    if creds.scope:
        form["scope"] = creds.scope
    max_attempts = 2
    transient_error: str | None = None
    response: httpx.Response | None = None
    for attempt in range(max_attempts):
        try:
            async with _client(_HTTP_TIMEOUT) as client:
                response = await client.post(
                    creds.token_url,
                    data=form,
                    headers={"Accept": "application/json"},
                    auth=httpx.BasicAuth(creds.client_id, creds.client_secret),
                )
            if response.status_code in _TRANSIENT_GET_STATUSES and attempt + 1 < max_attempts:
                transient_error = f"HTTP {response.status_code}"
                logger.warning(
                    "Ademico OAuth2 token endpoint answered transient %s (attempt %d/%d), retrying",
                    transient_error,
                    attempt + 1,
                    max_attempts,
                )
                if _GET_RETRY_DELAY > 0:
                    await asyncio.sleep(_GET_RETRY_DELAY)
                continue
            if transient_error is not None and not response.is_error:
                logger.info(
                    "Ademico OAuth2 token fetch recovered on retry after transient %s",
                    transient_error,
                )
            break
        except (httpx.ConnectTimeout, httpx.ConnectError, httpx.RemoteProtocolError) as error:
            if attempt + 1 < max_attempts:
                transient_error = type(error).__name__
                logger.warning(
                    "Ademico OAuth2 token endpoint hit transient %s (attempt %d/%d), retrying",
                    transient_error,
                    attempt + 1,
                    max_attempts,
                )
                if _GET_RETRY_DELAY > 0:
                    await asyncio.sleep(_GET_RETRY_DELAY)
                continue
            logger.error(
                "Ademico OAuth2 token endpoint could not be reached: %s",
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.HTTPError as error:
            logger.error(
                "Ademico OAuth2 token endpoint could not be reached: %s",
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error

    if response is None:
        raise AdemicoUnavailableError("fikk ikke kontakt med tilgangspunktet", logged=True)

    if response.status_code in (
        httpx.codes.BAD_REQUEST,
        httpx.codes.UNAUTHORIZED,
        httpx.codes.FORBIDDEN,
    ):
        logger.error(
            "Ademico OAuth2 token endpoint refused credentials with HTTP %d (%s)",
            response.status_code,
            _oauth2_error_summary(response),
        )
        raise AdemicoUnavailableError(
            "tilgangspunktet godtok ikke nøkkelen til Myntos", logged=True
        )
    if response.is_error:
        logger.error(
            "Ademico OAuth2 token endpoint answered HTTP %d (%s)",
            response.status_code,
            _oauth2_error_summary(response),
        )
        raise AdemicoUnavailableError("uventet svar fra tilgangspunktet", logged=True)

    try:
        payload: object = response.json()
    except ValueError as error:
        logger.error("Ademico OAuth2 token endpoint returned unreadable JSON", exc_info=error)
        raise AdemicoUnavailableError(
            "uventet svarformat fra tilgangspunktet", logged=True
        ) from error
    if not isinstance(payload, dict):
        logger.error(
            "Ademico OAuth2 token endpoint returned unexpected JSON shape (%s)",
            type(payload).__name__,
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        logger.error(
            "Ademico OAuth2 token endpoint returned no access_token (keys=%s)",
            ",".join(sorted(str(key) for key in payload)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    raw_expires = payload.get("expires_in")
    try:
        expires_in = float(raw_expires) if raw_expires is not None else 0.0
    except (TypeError, ValueError):
        expires_in = 0.0
    if isinstance(raw_expires, bool) or expires_in <= 0.0:
        expires_in = 0.0
    usable_seconds = max(expires_in - _OAUTH2_EXPIRY_MARGIN_SECONDS, 0.0)
    return access_token.strip(), usable_seconds


async def _get_oauth2_token(
    creds: _OAuth2Credentials, *, invalidated_token: str | None = None
) -> str:
    """Return a valid OAuth2 access token, fetching and caching one when needed."""
    global _cached_oauth2_token
    cache_key = (creds.token_url, creds.client_id, creds.client_secret, creds.scope)
    cached = _cached_oauth2_token
    if (
        cached is not None
        and cached.cache_key == cache_key
        and cached.access_token != invalidated_token
        and _monotonic() < cached.usable_until
    ):
        return cached.access_token

    async with _token_lock():
        cached = _cached_oauth2_token
        if (
            cached is not None
            and cached.cache_key == cache_key
            and cached.access_token != invalidated_token
            and _monotonic() < cached.usable_until
        ):
            return cached.access_token
        if (
            invalidated_token is not None
            and cached is not None
            and cached.access_token == invalidated_token
        ):
            _cached_oauth2_token = None
        access_token, usable_seconds = await _fetch_oauth2_token(creds)
        if usable_seconds > 0.0:
            _cached_oauth2_token = _CachedOAuth2Token(
                cache_key=cache_key,
                access_token=access_token,
                usable_until=_monotonic() + usable_seconds,
            )
        return access_token


async def _raw_request(
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    accept: str = "application/json",
    timeout: httpx.Timeout = _HTTP_TIMEOUT,
    allow_not_found: bool = True,
) -> httpx.Response:
    auth_cfg = _auth_config()
    if auth_cfg is None:
        raise AdemicoNotConfiguredError("e-faktura er ikke satt opp i denne installasjonen")
    url = f"{api_base_url(auth_cfg)}{path}"
    query: dict[str, str | int] = dict(params or {})
    # V2 requires the environment token in X-ADEMICO-ENVIRONMENT-TOKEN and
    # rejects requests that carry accessToken in the URL query string.
    base_headers = {"Accept": accept, ENVIRONMENT_TOKEN_HEADER: auth_cfg.token}
    max_attempts = 2 if method == "GET" else 1
    refreshed_token = False
    next_bearer: str | None = None
    transient_error: str | None = None
    response: httpx.Response | None = None
    attempt = 0
    while attempt < max_attempts:
        headers = dict(base_headers)
        request_auth: httpx.BasicAuth | None = None
        bearer_token: str | None = None
        if isinstance(auth_cfg, _OAuth2Credentials):
            bearer_token = (
                next_bearer if next_bearer is not None else await _get_oauth2_token(auth_cfg)
            )
            next_bearer = None
            headers["Authorization"] = f"Bearer {bearer_token}"
        else:
            request_auth = httpx.BasicAuth(auth_cfg.user, auth_cfg.password)

        try:
            async with _client(timeout) as client:
                response = await client.request(
                    method,
                    url,
                    json=json,
                    params=query,
                    files=files,
                    headers=headers,
                    auth=request_auth,
                )
        except (httpx.ConnectTimeout, httpx.ConnectError, httpx.RemoteProtocolError) as error:
            attempt += 1
            if attempt < max_attempts:
                transient_error = type(error).__name__
                logger.warning(
                    "Ademico %s %s hit transient %s (attempt %d/%d), retrying",
                    method,
                    path,
                    transient_error,
                    attempt,
                    max_attempts,
                )
                if _GET_RETRY_DELAY > 0:
                    await asyncio.sleep(_GET_RETRY_DELAY)
                continue
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.TimeoutException as error:
            if method == "POST" and path.endswith("/ubl-submissions"):
                # The XML was on its way and no answer came: it may well have gone.
                # At ERROR so the operator's page and mail catch it (docs/operator.md).
                logger.error("Ademico did not answer a send in time", exc_info=error)
                raise SendTimedOutError(
                    "tilgangspunktet svarte ikke i tide", logged=True
                ) from error
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error
        except httpx.HTTPError as error:
            logger.error(
                "Ademico could not be reached on %s %s: %s",
                method,
                path,
                type(error).__name__,
                exc_info=error,
            )
            raise AdemicoUnavailableError(
                "fikk ikke kontakt med tilgangspunktet", logged=True
            ) from error

        # A cached OAuth2 JWT may be rejected early (revocation, key rotation,
        # clock skew). Because HTTP 401 happens at auth before any business
        # mutation executes, refresh the token once and retry — even for POST.
        if (
            response.status_code == httpx.codes.UNAUTHORIZED
            and isinstance(auth_cfg, _OAuth2Credentials)
            and bearer_token is not None
            and not refreshed_token
        ):
            refreshed_token = True
            logger.warning(
                "Ademico answered HTTP 401 on %s %s; refreshing OAuth2 token and retrying once",
                method,
                path,
            )
            next_bearer = await _get_oauth2_token(auth_cfg, invalidated_token=bearer_token)
            continue

        # Fixed collection/settings routes never return 404 when empty (they
        # return 200 with an empty list), so a 404 there — like 502/503/504 —
        # happens when Ademico's Domibus servlet is mid-reload (seen in prod
        # 2026-11-29 on GET …/notifications). Retry once on idempotent GETs.
        retryable_status = response.status_code in _TRANSIENT_GET_STATUSES or (
            not allow_not_found and response.status_code == httpx.codes.NOT_FOUND
        )
        attempt += 1
        if method == "GET" and retryable_status and attempt < max_attempts:
            transient_error = f"HTTP {response.status_code}"
            logger.warning(
                "Ademico %s %s answered transient %s (attempt %d/%d), retrying",
                method,
                path,
                transient_error,
                attempt,
                max_attempts,
            )
            if _GET_RETRY_DELAY > 0:
                await asyncio.sleep(_GET_RETRY_DELAY)
            continue
        if transient_error is not None and not response.is_error:
            logger.info(
                "Ademico GET %s recovered on retry after transient %s",
                path,
                transient_error,
            )
        break
    if response is None:
        raise AdemicoUnavailableError("fikk ikke kontakt med tilgangspunktet", logged=True)

    if response.status_code == httpx.codes.UNAUTHORIZED:
        # Ours to fix, not the user's: wrong or revoked deployment credentials.
        try:
            unauth_body: object = response.json()
        except ValueError:
            unauth_body = None
        unauth_code, unauth_problems = _error_details(unauth_body)
        logger.error(
            "Ademico refused the deployment's credentials on %s %s (code=%s, details=%s)",
            method,
            path,
            unauth_code or "unknown",
            _safe_response_hint(response, unauth_body, unauth_problems),
        )
        raise AdemicoUnavailableError(
            "tilgangspunktet godtok ikke nøkkelen til Myntos", logged=True
        )
    if response.status_code == httpx.codes.NOT_FOUND and allow_not_found:
        raise AdemicoNotFoundError("tilgangspunktet kjenner ikke denne")

    if response.is_error:
        try:
            body: object = response.json()
        except ValueError:
            body = None
        code, problems = _error_details(body)
        hint = _safe_response_hint(response, body, problems)
        if code in ("PARTICIPANT_LOOKUP_ERROR", "PARTICIPANT_NOT_REGISTERED_IN_SML"):
            logger.warning(
                "Ademico reported recipient unreachable on %s %s (HTTP %d, code=%s): %s",
                method,
                path,
                response.status_code,
                code,
                hint,
            )
            raise RecipientUnreachableError("kunden kan ikke nås over Peppol", problems)
        if _is_participant_conflict(code, problems):
            logger.warning(
                "Ademico reported participant conflict on %s %s (HTTP %d, code=%s): %s",
                method,
                path,
                response.status_code,
                code or "unknown",
                hint,
            )
            raise ParticipantConflictError("tilgangspunktet avviste registreringen", problems)
        if response.status_code == httpx.codes.BAD_REQUEST:
            logger.error(
                "Ademico refused %s %s with HTTP %d code=%s (%d problems): %s",
                method,
                path,
                response.status_code,
                code or "unknown",
                len(problems),
                hint,
            )
            raise AdemicoRefusedError(
                "tilgangspunktet avviste forespørselen", problems, error_code=code, logged=True
            )
        logger.error(
            "Ademico answered %s %s with HTTP %d code=%s (%d problems): %s",
            method,
            path,
            response.status_code,
            code or "unknown",
            len(problems),
            hint,
        )
        raise AdemicoUnavailableError("uventet svar fra tilgangspunktet", logged=True)
    return response


async def _json_request(
    method: str,
    path: str,
    *,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
    files: dict[str, tuple[str, bytes, str]] | None = None,
    timeout: httpx.Timeout = _HTTP_TIMEOUT,
    allow_not_found: bool = True,
) -> dict[str, Any]:
    response = await _raw_request(
        method,
        path,
        json=json,
        params=params,
        files=files,
        timeout=timeout,
        allow_not_found=allow_not_found,
    )
    if not response.content:
        return {}
    try:
        body: object = response.json()
    except ValueError as error:
        logger.error("Ademico returned unreadable JSON for %s %s", method, path, exc_info=error)
        raise AdemicoUnavailableError(
            "uventet svarformat fra tilgangspunktet", logged=True
        ) from error
    if not isinstance(body, dict):
        logger.error(
            "Ademico returned unexpected JSON shape (%s) for %s %s",
            type(body).__name__,
            method,
            path,
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    return body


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


def _entity_from_registration(
    legal_entity_id: str,
    raw_regs: object,
    orgnr: str,
    *,
    legal_entity_details: object = None,
) -> RemoteEntity | None:
    if not isinstance(raw_regs, list):
        return None
    publish_in_directory = False
    registration_date: str | None = None
    if isinstance(legal_entity_details, dict):
        publish_in_directory = bool(legal_entity_details.get("publishInPeppolDirectory"))
        raw_reg_date = legal_entity_details.get("registrationDate")
        if isinstance(raw_reg_date, str) and raw_reg_date.strip():
            registration_date = raw_reg_date.strip()
    for reg in raw_regs:
        if not isinstance(reg, dict):
            continue
        details = reg.get("peppolRegistrationDetails")
        if not isinstance(details, dict):
            continue
        ident = details.get("peppolIdentifier")
        if not isinstance(ident, dict):
            continue
        if ident.get("scheme") == NORWEGIAN_SCHEME and str(ident.get("identifier") or "") == orgnr:
            reg_id = reg.get("peppolRegistrationId")
            return RemoteEntity(
                legal_entity_id=legal_entity_id,
                peppol_registration_id=str(reg_id) if reg_id is not None else None,
                orgnr=orgnr,
                receiving_enabled=bool(details.get("peppolRegistration")),
                publish_in_directory=publish_in_directory,
                registration_date=registration_date,
            )
    return None


async def find_legal_entity(orgnr: str) -> RemoteEntity | None:
    """Find the existing Ademico legal entity for ``0192:<orgnr>``, if any."""
    page = 0
    page_size = 100
    max_pages = 100
    for _ in range(max_pages):
        body = await _json_request(
            "GET",
            "/api/peppol/v2/legal-entities",
            params={"page": page, "pageSize": page_size},
            allow_not_found=False,
        )
        entities = body.get("legalEntities")
        if not isinstance(entities, list):
            logger.error(
                "Ademico returned unexpected legalEntities shape (keys=%s)",
                ",".join(sorted(str(key) for key in body)[:20]),
            )
            raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
        for raw in entities:
            if not isinstance(raw, dict) or raw.get("legalEntityId") is None:
                continue
            found = _entity_from_registration(
                str(raw["legalEntityId"]),
                raw.get("peppolRegistrations"),
                orgnr,
                legal_entity_details=raw.get("legalEntityDetails"),
            )
            if found is not None:
                return found
        pagination = body.get("pagination")
        raw_count = pagination.get("count") if isinstance(pagination, dict) else 0
        count = raw_count if isinstance(raw_count, int) and not isinstance(raw_count, bool) else 0
        if not entities or (page + 1) * page_size >= count:
            return None
        page += 1
    logger.error("Ademico legal-entities pagination exceeded %d pages", max_pages)
    return None


def _legal_entity_details(
    *,
    name: str,
    address: str,
    postal_code: str,
    city: str,
    publish: bool,
    registration_date: str | None = None,
) -> dict[str, Any]:
    """Legal entity metadata for Ademico. No email or phone is ever sent.

    Ademico requires ``registrationDate`` on legal-entity updates (especially
    when ``publishInPeppolDirectory`` is enabled), and V2 requires an explicit
    UTC ``Z`` or offset. Preserve the existing value from Ademico whenever
    present, falling back to the current UTC timestamp.
    """
    return {
        "publishInPeppolDirectory": publish,
        "name": name,
        "countryCode": "NO",
        "geographicalInformation": f"{address}, {postal_code} {city}",
        "registrationDate": _normalize_v2_timestamp(registration_date),
    }


def _registration_details(*, orgnr: str, receiving: bool) -> dict[str, Any]:
    return {
        "peppolIdentifier": {"scheme": NORWEGIAN_SCHEME, "identifier": orgnr},
        "supportedDocuments": list(SUPPORTED_DOCUMENTS),
        "peppolRegistration": receiving,
    }


async def _find_registration_id(legal_entity_id: str, orgnr: str) -> str | None:
    from urllib.parse import quote

    safe_entity = quote(legal_entity_id, safe="")
    body = await _json_request(
        "GET", f"/api/peppol/v2/legal-entities/{safe_entity}/peppol-registrations"
    )
    found = _entity_from_registration(legal_entity_id, body.get("peppolRegistrations"), orgnr)
    return found.peppol_registration_id if found is not None else None


async def create_legal_entity(
    *,
    orgnr: str,
    name: str,
    address: str,
    postal_code: str,
    city: str,
    receiving: bool = False,
) -> RemoteEntity:
    """Create a legal entity in Ademico (send-only by default; receiving on opt-in)."""
    reg_date = _ademico_timestamp()
    body = await _json_request(
        "POST",
        "/api/peppol/v2/legal-entities",
        json={
            "legalEntityDetails": _legal_entity_details(
                name=name,
                address=address,
                postal_code=postal_code,
                city=city,
                publish=receiving,
                registration_date=reg_date,
            ),
            "peppolRegistrations": [_registration_details(orgnr=orgnr, receiving=receiving)],
        },
    )
    raw_id = body.get("legalEntityId")
    if raw_id is None:
        logger.error(
            "Ademico legal-entity creation returned no legalEntityId (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    legal_entity_id = str(raw_id)
    registration_id = await _find_registration_id(legal_entity_id, orgnr)
    return RemoteEntity(
        legal_entity_id=legal_entity_id,
        peppol_registration_id=registration_id,
        orgnr=orgnr,
        receiving_enabled=receiving,
        publish_in_directory=receiving,
        registration_date=reg_date,
    )


async def set_receiving(
    legal_entity_id: str,
    registration_id: str,
    *,
    orgnr: str,
    name: str,
    address: str,
    postal_code: str,
    city: str,
    enabled: bool,
    registration_date: str | None = None,
    update_registration: bool = True,
) -> None:
    """Publish (``enabled=True``) or unpublish (``enabled=False``) receiving in SML/SMP.

    Updates the Peppol registration first so an ELMA conflict fails before
    touching the directory flag, then keeps ``publishInPeppolDirectory`` in
    step with ``enabled``.
    """
    from urllib.parse import quote

    safe_entity = quote(legal_entity_id, safe="")
    safe_reg = quote(registration_id, safe="")
    if update_registration:
        await _json_request(
            "PUT",
            f"/api/peppol/v2/legal-entities/{safe_entity}/peppol-registrations/{safe_reg}",
            json={
                "peppolRegistrationDetails": _registration_details(orgnr=orgnr, receiving=enabled)
            },
        )
    await _json_request(
        "PUT",
        f"/api/peppol/v2/legal-entities/{safe_entity}",
        json={
            "legalEntityDetails": _legal_entity_details(
                name=name,
                address=address,
                postal_code=postal_code,
                city=city,
                publish=enabled,
                registration_date=registration_date,
            )
        },
    )


async def send(*, xml: str, filename: str) -> Sent:
    """Submit the frozen EHF XML verbatim to Ademico's UBL submission endpoint."""
    body = await _json_request(
        "POST",
        "/api/peppol/v2/invoices/ubl-submissions",
        files={"file": (filename, xml.encode("utf-8"), "application/xml")},
        timeout=_SEND_TIMEOUT,
    )
    transmission_id = body.get("transmissionId")
    if not isinstance(transmission_id, str) or not transmission_id:
        logger.error(
            "Ademico UBL submission returned no transmissionId (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    # Submissions are queued asynchronously; delivery arrives as a pushed or
    # queued notification, or by asking GET /api/peppol/v2/documents.
    return Sent(id=transmission_id, delivery=Delivery(status="pending"))


def delivery_from_status(document_status: str | None, *, details: tuple[str, ...] = ()) -> Delivery:
    """Map Ademico's ``DocumentStatusEnumRO`` to Myntos's ``pending``/``delivered``/``failed``."""
    if document_status in _DELIVERED_STATUSES:
        return Delivery(status="delivered")
    if document_status in _FAILED_STATUSES:
        category = "recipient_rejected" if document_status == "REJECTED" else "transport"
        message = "; ".join(details)[:1000] if details else None
        return Delivery(status="failed", failure_category=category, failure_message=message)
    return Delivery(status="pending")


def _text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    return value if isinstance(value, str) and value else None


def _document_record(raw: object) -> DocumentRecord | None:
    if not isinstance(raw, dict):
        return None
    transmission_id = _text(raw, "transmissionId")
    direction = _text(raw, "direction")
    if transmission_id is None or direction is None:
        return None
    return DocumentRecord(
        transmission_id=transmission_id,
        direction=direction,
        document_type=_text(raw, "peppolDocumentType"),
        document_status=_text(raw, "documentStatus"),
        sender=_text(raw, "sender"),
        receiver=_text(raw, "receiver"),
        # V2 renamed sbdhTransmissionId to sbdhInstanceIdentifier and omits the old name.
        sbdh_transmission_id=_text(raw, "sbdhInstanceIdentifier"),
        created_at=_parse_utc(raw.get("creationTime")),
    )


def _documents(body: dict[str, Any]) -> list[DocumentRecord]:
    raw_items = body.get("documents")
    if not isinstance(raw_items, list):
        logger.error(
            "Ademico returned unexpected documents list shape (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    return [record for raw in raw_items if (record := _document_record(raw)) is not None]


async def find_document(transmission_id: str, *, direction: str) -> DocumentRecord | None:
    """Ademico's record of one transmission in one direction, or ``None``.

    The direction is checked on the answer as well as asked for: a document
    sent between two companies under this deployment is two records, and the
    receiving one must never be taken for the sending one.
    """
    body = await _json_request(
        "GET",
        "/api/peppol/v2/documents",
        params={"transmissionId": transmission_id, "direction": direction, "pageSize": 5},
        allow_not_found=False,
    )
    for record in _documents(body):
        if record.transmission_id == transmission_id and record.direction == direction:
            return record
    return None


async def list_documents(
    *, direction: str, since: datetime, page: int = 0, page_size: int = 100
) -> tuple[list[DocumentRecord], int]:
    """One page of the documents exchanged in ``direction`` since ``since``, all companies."""
    body = await _json_request(
        "GET",
        "/api/peppol/v2/documents",
        params={
            "direction": direction,
            "startDateTime": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "page": page,
            "pageSize": page_size,
        },
        allow_not_found=False,
    )
    records = _documents(body)
    pagination = body.get("pagination")
    count = pagination.get("count", len(records)) if isinstance(pagination, dict) else len(records)
    return records, int(count)


async def delivery(transmission_id: str) -> Delivery:
    """Ask Ademico where an outgoing transmission stands now."""
    record = await find_document(transmission_id, direction="SENDING")
    if record is None:
        return Delivery(status="pending")
    return delivery_from_status(record.document_status)


def _notification(raw: object, *, require_id: bool = True) -> Notification | None:
    if not isinstance(raw, dict):
        return None
    nid = raw.get("notificationId")
    event_type = raw.get("eventType")
    if not isinstance(event_type, str) or not event_type:
        return None
    if not isinstance(nid, int) or isinstance(nid, bool):
        if require_id:
            return None
        nid = None
    details: list[str] = []
    for item in raw.get("details") or []:
        if isinstance(item, dict):
            msg = item.get("message")
            code = item.get("code")
            if isinstance(msg, str) and msg.strip():
                details.append(f"{code}: {msg.strip()}" if code else msg.strip())
    invoice_response = raw.get("invoiceResponse")
    if isinstance(invoice_response, dict):
        note = invoice_response.get("note")
        if isinstance(note, str) and note.strip():
            details.append(note.strip())
    transmission_id = raw.get("transmissionId")
    if not transmission_id and isinstance(invoice_response, dict):
        transmission_id = invoice_response.get("invoiceTransmissionId")
    return Notification(
        notification_id=nid,
        event_type=event_type,
        transmission_id=str(transmission_id) if isinstance(transmission_id, str) else None,
        # Accept V2's sbdhInstanceIdentifier first, falling back to V1's
        # sbdhTransmissionId so webhooks decode both formats during transition.
        sbdh_transmission_id=(
            _text(raw, "sbdhInstanceIdentifier") or _text(raw, "sbdhTransmissionId")
        ),
        document_id=str(raw["documentId"]) if isinstance(raw.get("documentId"), str) else None,
        document_type=(
            str(raw["peppolDocumentType"])
            if isinstance(raw.get("peppolDocumentType"), str)
            else None
        ),
        document_status=(
            str(raw["documentStatus"]) if isinstance(raw.get("documentStatus"), str) else None
        ),
        sender=str(raw["sender"]) if isinstance(raw.get("sender"), str) else None,
        receiver=str(raw["receiver"]) if isinstance(raw.get("receiver"), str) else None,
        # V2 removed receivedDate in favour of notificationDate; kept here for
        # V1 webhook payloads still arriving before/during payloadVersion switch.
        received_at=_parse_utc(raw.get("receivedDate")),
        notification_at=_parse_utc(raw.get("notificationDate")),
        details=tuple(details),
        notification_type=_text(raw, "notificationType"),
    )


def delivery_from_notification(notification: Notification) -> Delivery | None:
    """Turn a sending-side notification into a :class:`Delivery`, or ``None``."""
    event = notification.event_type
    if event == "DOCUMENT_SENT":
        return Delivery(status="delivered")
    if event == "DOCUMENT_SEND_FAILED":
        message = "; ".join(notification.details)[:1000] if notification.details else None
        return Delivery(status="failed", failure_category="transport", failure_message=message)
    if event in ("INVOICE_RESPONSE_RECEIVED", "MLR_RECEIVED"):
        return delivery_from_status(notification.document_status, details=notification.details)
    return None


async def list_notifications(
    *, page: int = 0, page_size: int = 100
) -> tuple[list[Notification], int]:
    """Fetch one page of unconsumed notifications for all companies in the workspace."""
    body = await _json_request(
        "GET",
        "/api/peppol/v2/notifications",
        params={"page": page, "pageSize": page_size},
        allow_not_found=False,
    )
    raw_items = body.get("notifications")
    if not isinstance(raw_items, list):
        logger.error(
            "Ademico returned unexpected notifications list shape (keys=%s)",
            ",".join(sorted(str(key) for key in body)[:20]),
        )
        raise AdemicoUnavailableError("uventet svarformat fra tilgangspunktet", logged=True)
    items = [parsed for raw in raw_items if (parsed := _notification(raw)) is not None]
    pagination = body.get("pagination")
    count = pagination.get("count", len(items)) if isinstance(pagination, dict) else len(items)
    return items, int(count)


def _push_items(body: object) -> list[object]:
    if isinstance(body, dict):
        nested = body.get("notifications")
        if isinstance(nested, list):
            return list(nested)
    if isinstance(body, list):
        return list(body)
    return [body]


def is_webhook_verification(body: object) -> bool:
    """Whether a webhook body is Ademico's V2 ``WEBHOOK_VERIFICATION`` probe.

    Ademico posts this synchronously before saving active V2 webhook settings
    (single bare object when ``bulk: false``, or wrapped in ``notifications``
    when ``bulk: true``). It carries no ``eventType`` or ``notificationId``
    and expects HTTP 2xx without business processing.
    """
    items = _push_items(body)
    return bool(items) and all(
        isinstance(item, dict) and item.get("notificationType") == WEBHOOK_VERIFICATION_TYPE
        for item in items
    )


def notifications_from_push(body: object) -> list[Notification]:
    """The notifications in a webhook body, in V1 or V2 shape.

    Ademico V2 documents single delivery (``bulk: false``) as a bare
    notification object and bulk delivery (``bulk: true``) as
    ``{"pagination": ..., "notifications": [...]}``; bare JSON arrays are also
    accepted defensively. Both V1 and V2 notification payloads are decoded so
    in-flight V1 retries keep working while switching ``payloadVersion`` to V2.
    Nothing read here is believed (myntos.integrations.peppol_sync).
    """
    items = _push_items(body)
    return [
        notification
        for raw in items[:_MAX_PUSHED_NOTIFICATIONS]
        if (notification := _notification(raw, require_id=False)) is not None
    ]


async def consume_notification(notification_id: int) -> None:
    """Remove a processed notification from Ademico's queue."""
    await _raw_request("DELETE", f"/api/peppol/v2/notifications/{notification_id}")


def _webhook_settings(body: dict[str, Any]) -> WebhookSettings:
    auth = body.get("authentication")
    auth = auth if isinstance(auth, dict) else {}
    return WebhookSettings(
        active=bool(body.get("active")),
        bulk=bool(body.get("bulk")),
        url=_text(body, "webhookUrl"),
        authentication=_text(auth, "type") or "NONE",
        user=_text(auth, "user"),
        payload_version=_text(body, "payloadVersion"),
    )


async def webhook_settings() -> WebhookSettings:
    """Where Ademico pushes this deployment's events now."""
    return _webhook_settings(
        await _json_request("GET", "/api/peppol/v2/settings/webhooks", allow_not_found=False)
    )


async def set_webhook(
    *,
    url: str,
    secret: str,
    payload_version: str = WEBHOOK_PAYLOAD_VERSION,
    skip_verification: bool = False,
) -> None:
    """Tell Ademico to push every event to ``url``, one per request, with Basic Auth.

    ``PUT`` rather than ``PATCH``, so nothing set by hand in Ademico's portal
    (an OAuth2 block, extra headers) survives beside it. One event per request
    (``bulk: false``) so a 503 asks Ademico to push again only the event that
    could not be confirmed, and so each request stays well inside Ademico's
    timeout: a received invoice costs Myntos two calls back to Ademico.

    Explicitly selects ``payloadVersion`` (``V2`` by default): with
    ``active: true`` and ``payloadVersion: V2``, Ademico synchronously sends a
    ``WEBHOOK_VERIFICATION`` probe to ``url`` before saving unless
    ``skip_verification=True``.
    """
    params: dict[str, str | int] | None = (
        {"skipVerification": "true"} if skip_verification else None
    )
    await _json_request(
        "PUT",
        "/api/peppol/v2/settings/webhooks",
        params=params,
        json={
            "active": True,
            "bulk": False,
            "payloadVersion": payload_version,
            "webhookUrl": url,
            "authentication": {"type": "BASIC_AUTH", "user": WEBHOOK_USER, "password": secret},
            "additionalHeaders": {},
        },
    )


async def disable_webhook() -> None:
    """Stop Ademico pushing. Everything is then left to the sweep."""
    await _json_request("PATCH", "/api/peppol/v2/settings/webhooks", json={"active": False})


async def check_connectivity() -> None:
    """Verify credentials and environment token against Ademico's V2 connectivity probe."""
    await _raw_request("GET", "/api/peppol/v2/tools/connectivity", allow_not_found=False)


async def get_invoice_ubl(transmission_id: str) -> bytes:
    """Download the raw UBL XML of a received (or sent) invoice or credit note."""
    from urllib.parse import quote

    from myntos.domain.peppol.ubl_reader import MAX_UBL_XML_BYTES

    safe_tx = quote(transmission_id, safe="")
    response = await _raw_request(
        "GET",
        f"/api/peppol/v2/invoices/{safe_tx}/ubl",
        accept="application/xml",
    )
    if not response.content:
        logger.error("Ademico returned empty UBL XML body for transmission %s", transmission_id)
        raise AdemicoUnavailableError("tomt svar fra tilgangspunktet", logged=True)
    if len(response.content) > MAX_UBL_XML_BYTES:
        logger.error(
            "Ademico returned oversized UBL XML body for transmission %s (%d bytes)",
            transmission_id,
            len(response.content),
        )
        raise AdemicoUnavailableError("EHF-filen fra tilgangspunktet er for stor", logged=True)
    return response.content
