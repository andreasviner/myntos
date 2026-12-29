"""Altinn 3 Correspondence API v1 HTTP client (``altinn:correspondence.read``).

Reads a company's Altinn 3 correspondences and attachments, starting with
Tolletaten's monthly TVINN Deklarasjonsoversikt
(:data:`TOLL_DEKLARASJONSOVERSIKT_RESOURCE`, ``deklarasjonsoversikt-altinn3``):

- ``GET {platform}/correspondence/api/v1/correspondence`` with
  ``resourceId=...&role=Recipient&onBehalfOf=0192:{orgnr}``
- ``GET {platform}/correspondence/api/v1/correspondence/{correspondenceId}``
- ``GET {platform}/correspondence/api/v1/correspondence/{correspondenceId}``
  ``/attachment/{attachmentId}/download``

Authentication:
- Every call MUST carry an **exchanged Altinn JWT** (obtained via
  :func:`myntos.integrations.altinn.tokens.machine_tokens().get_token` with
  ``scopes=(SCOPE_READ,)`` and the company's approved Altinn 3 systembruker
  ``systemuser_org`` + ``external_ref``), never a raw Maskinporten token.

Security & privacy invariants:
- Both ``correspondence_id`` and ``attachment_id`` are strictly validated as
  canonical 36-character UUIDs (:func:`parse_uuid`) before constructing any URL
  path, preventing path traversal and query-parameter injection.
- ``onBehalfOf`` is always formatted as ``0192:{9-digit orgnr}`` because Altinn's
  ``OnBehalfOfAttribute`` rejects a bare 9-digit orgnr with HTTP 400.
- :func:`recipient_matches_orgnr` checks every fetched overview's ``recipient``
  against the requesting company's ``orgnr`` as defense in depth.
- Strictly read-only: never calls ``markasread`` or ``confirm``.
- Attachment downloads stream bytes and enforce :data:`MAX_ATTACHMENT_BYTES`
  (10 MB hard cap).
- Log hygiene (``docs/operator.md``): never log tokens, attachment bytes,
  message titles, filenames, or orgnrs in ``logger.error`` / ``logger.warning``
  templates; log only HTTP status codes and exception class names.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    send_bounded_request,
)
from myntos.integrations._http_safety import parse_iso_datetime as _parse_datetime
from myntos.integrations.altinn import systemregister

logger = logging.getLogger(__name__)

SCOPE_READ = "altinn:correspondence.read"
TOLL_DEKLARASJONSOVERSIKT_RESOURCE = systemregister.TOLL_DEKLARASJONSOVERSIKT_RESOURCE
_CORRESPONDENCE_PATH = "/correspondence/api/v1/correspondence"
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB hard cap per downloaded attachment
_MAX_JSON_RESPONSE_BYTES = 10 * 1024 * 1024
_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_PRODUCTION_HOST = "platform.altinn.no"

_URN_ORG_PREFIX = "urn:altinn:organization:identifier-no:"
_ISO6523_ORG_PREFIX = "0192:"


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


class CorrespondenceError(Exception):
    """Altinn 3 Correspondence API refused or could not complete the request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


@dataclass(frozen=True)
class CorrespondenceAttachment:
    """Metadata for one attachment listed on an Altinn 3 Correspondence overview."""

    id: str
    file_name: str
    display_name: str
    data_type: str
    status: str
    is_encrypted: bool
    checksum: str | None = None
    senders_reference: str | None = None


@dataclass(frozen=True)
class CorrespondenceOverview:
    """Read-only overview returned by ``GET /correspondence/api/v1/correspondence/{id}``."""

    correspondence_id: str
    resource_id: str
    recipient: str
    message_sender: str
    senders_reference: str
    created: datetime | None
    published: datetime | None
    status: str
    message_title: str
    message_summary: str
    attachments: tuple[CorrespondenceAttachment, ...]


def parse_uuid(raw: str) -> str:
    """Strictly validate and canonicalize a 36-character lowercase UUID.

    Refuses any non-canonical form, whitespace injection, path segment, or
    query suffix before a value can be interpolated into an upstream URL path.
    """
    if not isinstance(raw, str):
        raise CorrespondenceError("Ugyldig Altinn-referanse (UUID).", code="invalid_uuid")
    stripped = raw.strip()
    if len(stripped) != 36:
        raise CorrespondenceError("Ugyldig Altinn-referanse (UUID).", code="invalid_uuid")
    try:
        parsed = uuid.UUID(stripped)
    except ValueError as err:
        raise CorrespondenceError("Ugyldig Altinn-referanse (UUID).", code="invalid_uuid") from err
    canonical = str(parsed)
    if canonical != stripped.lower():
        raise CorrespondenceError("Ugyldig Altinn-referanse (UUID).", code="invalid_uuid")
    return canonical


def _strip_org_prefix(raw: str) -> str:
    cleaned = raw.strip()
    low = cleaned.casefold()
    if low.startswith(_URN_ORG_PREFIX):
        cleaned = cleaned[len(_URN_ORG_PREFIX) :]
    elif low.startswith(_ISO6523_ORG_PREFIX):
        cleaned = cleaned[len(_ISO6523_ORG_PREFIX) :]
    return cleaned.strip()


def orgnr_on_behalf_of(orgnr: str) -> str:
    """Format a Norwegian 9-digit orgnr as ``0192:{digits}`` for Altinn Correspondence.

    Altinn's ``OnBehalfOfAttribute`` rejects bare 9-digit organisation numbers
    with HTTP 400, requiring the ISO 6523 ``0192:`` prefix.
    """
    if not isinstance(orgnr, str):
        raise CorrespondenceError(
            "Ugyldig organisasjonsnummer for Altinn-oppslag.", code="invalid_orgnr"
        )
    digits = "".join(_strip_org_prefix(orgnr).split())
    if len(digits) != 9 or not digits.isascii() or not digits.isdigit():
        raise CorrespondenceError(
            "Ugyldig organisasjonsnummer for Altinn-oppslag.", code="invalid_orgnr"
        )
    return f"{_ISO6523_ORG_PREFIX}{digits}"


def recipient_matches_orgnr(recipient: str, orgnr: str) -> bool:
    """Whether ``recipient`` identifies ``orgnr`` (exact 9-digit comparison).

    Accepts ``0192:{orgnr}``, ``urn:altinn:organization:identifier-no:{orgnr}``
    (case-insensitively), or a bare 9-digit orgnr. Returns ``False`` on empty
    or malformed values.
    """
    if not isinstance(recipient, str) or not isinstance(orgnr, str):
        return False
    rec_digits = _strip_org_prefix(recipient)
    org_digits = "".join(_strip_org_prefix(orgnr).split())
    if len(rec_digits) != 9 or not rec_digits.isascii() or not rec_digits.isdigit():
        return False
    if len(org_digits) != 9 or not org_digits.isascii() or not org_digits.isdigit():
        return False
    return rec_digits == org_digits


def altinn_inbox_url(settings: Settings | None = None) -> str:
    """Altinn Arbeidsflate inbox URL matching the configured Altinn platform host."""
    cfg = settings or get_settings()
    host = httpx.URL(cfg.altinn_platform_base_url).host
    if host == _PRODUCTION_HOST:
        return "https://af.altinn.no/inbox"
    return "https://af.tt02.altinn.no/inbox"


def _clean_text(value: Any, *, max_len: int = 500) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split()).strip()
    return cleaned[:max_len]


def _clean_optional_text(value: Any, *, max_len: int = 256) -> str | None:
    cleaned = _clean_text(value, max_len=max_len)
    return cleaned or None


def _format_utc_param(dt: datetime) -> str:
    aware = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return aware.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_attachments(raw: Any) -> tuple[CorrespondenceAttachment, ...]:
    if not isinstance(raw, list):
        return ()
    result: list[CorrespondenceAttachment] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str):
            continue
        try:
            att_id = parse_uuid(raw_id)
        except CorrespondenceError:
            continue
        file_name = _clean_text(item.get("fileName") or item.get("filename"), max_len=255)
        display_name = _clean_text(item.get("displayName") or item.get("name"), max_len=255)
        if not display_name:
            display_name = file_name or "Vedlegg"
        data_type = _clean_text(item.get("dataType"), max_len=128)
        raw_status = item.get("status")
        status_str = _clean_text(str(raw_status), max_len=64) if raw_status is not None else ""
        result.append(
            CorrespondenceAttachment(
                id=att_id,
                file_name=file_name,
                display_name=display_name,
                data_type=data_type,
                status=status_str,
                is_encrypted=bool(item.get("isEncrypted")),
                checksum=_clean_optional_text(item.get("checksum"), max_len=128),
                senders_reference=_clean_optional_text(item.get("sendersReference"), max_len=256),
            )
        )
    return tuple(result)


def _parse_overview(payload: Any, *, requested_id: str) -> CorrespondenceOverview:
    if not isinstance(payload, dict):
        logger.error("Altinn Correspondence overview returned non-object JSON")
        raise CorrespondenceError("Uventet svar fra Altinn Correspondence API.")

    raw_corr_id = payload.get("correspondenceId")
    corr_id = requested_id
    if isinstance(raw_corr_id, str) and raw_corr_id.strip():
        corr_id = parse_uuid(raw_corr_id)

    raw_content = payload.get("content")
    content: dict[str, Any] = raw_content if isinstance(raw_content, dict) else {}

    title = (
        _clean_text(content.get("messageTitle") or payload.get("messageTitle"), max_len=255)
        or "Melding fra Altinn"
    )
    summary = _clean_text(
        content.get("messageSummary") or payload.get("messageSummary"), max_len=500
    )
    raw_attachments = content.get("attachments")
    if raw_attachments is None:
        raw_attachments = payload.get("attachments")

    raw_status = payload.get("status")
    status_str = _clean_text(str(raw_status), max_len=64) if raw_status is not None else ""

    return CorrespondenceOverview(
        correspondence_id=corr_id,
        resource_id=_clean_text(payload.get("resourceId"), max_len=255),
        recipient=_clean_text(payload.get("recipient"), max_len=128),
        message_sender=_clean_text(payload.get("messageSender"), max_len=255),
        senders_reference=_clean_text(payload.get("sendersReference"), max_len=255),
        created=_parse_datetime(payload.get("created")),
        published=_parse_datetime(payload.get("published")),
        status=status_str,
        message_title=title,
        message_summary=summary,
        attachments=_parse_attachments(raw_attachments),
    )


async def list_correspondences(
    altinn_token: str,
    *,
    orgnr: str,
    resource_id: str = TOLL_DEKLARASJONSOVERSIKT_RESOURCE,
    from_dt: datetime | None = None,
    to_dt: datetime | None = None,
    settings: Settings | None = None,
) -> tuple[str, ...]:
    """GET ``/correspondence/api/v1/correspondence`` returning canonical UUIDs.

    Omits the ``status`` query filter so published, read, and previously fetched
    correspondences are all returned for idempotent retrieval.
    """
    cfg = settings or get_settings()
    base = cfg.altinn_platform_base_url.rstrip("/")
    url = f"{base}{_CORRESPONDENCE_PATH}"

    params: list[tuple[str, str | int | float | bool | None]] = [
        ("resourceId", resource_id.strip()),
        ("role", "Recipient"),
        ("onBehalfOf", orgnr_on_behalf_of(orgnr)),
    ]
    if from_dt is not None:
        params.append(("from", _format_utc_param(from_dt)))
    if to_dt is not None:
        params.append(("to", _format_utc_param(to_dt)))

    headers = {
        "Authorization": f"Bearer {altinn_token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                max_bytes=_MAX_JSON_RESPONSE_BYTES,
                params=params,
                headers=headers,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Altinn Correspondence list response exceeded %d bytes (HTTP %d)",
            err.max_bytes,
            err.status_code,
        )
        raise CorrespondenceError("Uventet svar fra Altinn Correspondence API.") from err
    except httpx.HTTPError as err:
        logger.error("Altinn Correspondence list failed: %s", type(err).__name__, exc_info=err)
        raise CorrespondenceError("Klarte ikke å nå Altinn Correspondence API.") from err

    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403, 404):
            logger.warning("Altinn Correspondence list answered HTTP %d", response.status_code)
        else:
            logger.error("Altinn Correspondence list answered HTTP %d", response.status_code)
        raise CorrespondenceError(
            f"Altinn Correspondence API svarte HTTP {response.status_code}.",
            status_code=response.status_code,
        )

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Altinn Correspondence list returned unreadable JSON", exc_info=err)
        raise CorrespondenceError(
            "Uventet svar fra Altinn Correspondence API.",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict) or not isinstance(body.get("ids"), list):
        logger.error("Altinn Correspondence list returned unexpected JSON shape")
        raise CorrespondenceError(
            "Uventet svar fra Altinn Correspondence API.",
            status_code=response.status_code,
        )

    seen: set[str] = set()
    validated: list[str] = []
    for raw_id in body["ids"]:
        if not isinstance(raw_id, str):
            continue
        canonical = parse_uuid(raw_id)
        if canonical not in seen:
            seen.add(canonical)
            validated.append(canonical)
    return tuple(validated)


async def get_correspondence_overview(
    altinn_token: str,
    *,
    correspondence_id: str,
    settings: Settings | None = None,
) -> CorrespondenceOverview | None:
    """GET ``/correspondence/api/v1/correspondence/{correspondence_id}``.

    Strictly read-only (never calls ``markasread`` or ``confirm``). Returns
    ``None`` when Altinn answers HTTP 404.
    """
    canonical = parse_uuid(correspondence_id)
    cfg = settings or get_settings()
    base = cfg.altinn_platform_base_url.rstrip("/")
    url = f"{base}{_CORRESPONDENCE_PATH}/{canonical}"

    headers = {
        "Authorization": f"Bearer {altinn_token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                max_bytes=_MAX_JSON_RESPONSE_BYTES,
                headers=headers,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Altinn Correspondence overview response exceeded %d bytes (HTTP %d)",
            err.max_bytes,
            err.status_code,
        )
        raise CorrespondenceError("Uventet svar fra Altinn Correspondence API.") from err
    except httpx.HTTPError as err:
        logger.error("Altinn Correspondence overview failed: %s", type(err).__name__, exc_info=err)
        raise CorrespondenceError("Klarte ikke å nå Altinn Correspondence API.") from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return None
    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403):
            logger.warning("Altinn Correspondence overview answered HTTP %d", response.status_code)
        else:
            logger.error("Altinn Correspondence overview answered HTTP %d", response.status_code)
        raise CorrespondenceError(
            f"Altinn Correspondence API svarte HTTP {response.status_code}.",
            status_code=response.status_code,
        )

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Altinn Correspondence overview returned unreadable JSON", exc_info=err)
        raise CorrespondenceError(
            "Uventet svar fra Altinn Correspondence API.",
            status_code=response.status_code,
        ) from err

    return _parse_overview(body, requested_id=canonical)


async def download_attachment(
    altinn_token: str,
    *,
    correspondence_id: str,
    attachment_id: str,
    settings: Settings | None = None,
    max_bytes: int = MAX_ATTACHMENT_BYTES,
) -> bytes:
    """GET ``/correspondence/api/v1/correspondence/{cid}/attachment/{aid}/download``.

    Streams the response and aborts if the attachment exceeds ``max_bytes``
    (default 10 MB) so a hostile or oversized payload cannot exhaust memory.
    """
    canonical_corr = parse_uuid(correspondence_id)
    canonical_att = parse_uuid(attachment_id)
    cfg = settings or get_settings()
    base = cfg.altinn_platform_base_url.rstrip("/")
    url = f"{base}{_CORRESPONDENCE_PATH}/{canonical_corr}/attachment/{canonical_att}/download"

    headers = {
        "Authorization": f"Bearer {altinn_token}",
        "Accept": "*/*",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                max_bytes=max_bytes,
                headers=headers,
            )
    except ResponseTooLargeError as err:
        if 200 <= err.status_code < 300:
            raise CorrespondenceError(
                "Vedlegget fra Altinn er for stort (maks 10 MB).",
                code="attachment_too_large",
            ) from err
        logger.error(
            "Altinn Correspondence attachment download error body exceeded %d bytes (HTTP %d)",
            err.max_bytes,
            err.status_code,
        )
        raise CorrespondenceError(
            f"Altinn Correspondence API svarte HTTP {err.status_code}.",
            status_code=err.status_code,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Altinn Correspondence attachment download failed: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise CorrespondenceError("Klarte ikke å nå Altinn Correspondence API.") from err

    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403, 404):
            logger.warning(
                "Altinn Correspondence attachment download answered HTTP %d",
                response.status_code,
            )
        else:
            logger.error(
                "Altinn Correspondence attachment download answered HTTP %d",
                response.status_code,
            )
        raise CorrespondenceError(
            f"Altinn Correspondence API svarte HTTP {response.status_code}.",
            status_code=response.status_code,
        )

    return response.content
