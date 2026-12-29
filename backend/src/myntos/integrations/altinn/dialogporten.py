"""Altinn 3 Dialogporten end-user HTTP client (``digdir:dialogporten``).

Reads a company's digital correspondence, filing receipts (MVA, skattemelding,
RF-1086, RR-0002), and skatteoppgjør notices from Altinn Dialogporten:

- ``GET {platform}/dialogporten/api/v1/enduser/dialogs`` with
  ``party=urn:altinn:organization:identifier-no:{orgnr}``
- ``GET {platform}/dialogporten/api/v1/enduser/dialogs/{dialogId}``

Authenticates directly with a Maskinporten systembruker token carrying scope
:data:`SCOPE` (``digdir:dialogporten``), as documented at
``docs.altinn.studio/en/dialogporten/``.

Security & privacy invariants:
- ``dialog_id`` is strictly parsed as a canonical UUID before building any path,
  making path traversal impossible.
- Every returned dialog's ``party`` URN is checked against the requesting
  company's ``orgnr`` as defense in depth.
- All external URLs (``guiActions``, ``attachments``) are filtered through
  :func:`myntos.core.urls.safe_https_url`.
- All textual fields from Dialogporten are untrusted third-party data and are
  never logged.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.core.urls import safe_https_url
from myntos.integrations._http_safety import ResponseTooLargeError, send_bounded_request
from myntos.integrations._http_safety import parse_iso_datetime as _parse_datetime

logger = logging.getLogger(__name__)

SCOPE = "digdir:dialogporten"
_ENDUSER_PATH = "/dialogporten/api/v1/enduser/dialogs"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_PRODUCTION_HOST = "platform.altinn.no"

_ORG_NAMES: dict[str, str] = {
    "skd": "Skatteetaten",
    "skatteetaten": "Skatteetaten",
    "brg": "Brønnøysundregistrene",
    "brreg": "Brønnøysundregistrene",
    "nav": "NAV",
    "ssb": "Statistisk sentralbyrå",
    "tad": "Tolletaten",
    "toll": "Tolletaten",
    "tolletaten": "Tolletaten",
    "digdir": "Digitaliseringsdirektoratet",
}

_ALLOWED_STATUSES = frozenset(
    {
        "New",
        "InProgress",
        "Draft",
        "Sent",
        "RequiresAttention",
        "Completed",
        "NotApplicable",
        "Awaiting",
    }
)

_LANG_PRIORITY = ("nb", "nn", "no", "en")


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


class DialogportenError(Exception):
    """Altinn Dialogporten refused or could not complete the request."""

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
class DialogGuiAction:
    """One GUI action link provided by the service owner in Dialogporten."""

    id: str | None
    title: str
    url: str
    priority: str | None
    action: str | None


@dataclass(frozen=True)
class DialogAttachment:
    """One attachment reference on a dialog or transmission."""

    id: str | None
    display_name: str
    url: str | None
    media_type: str | None
    api_url: str | None = None


@dataclass(frozen=True)
class DialogTransmission:
    """One immutable message transmission inside a Dialogporten thread."""

    id: str | None
    type: str
    created_at: datetime | None
    sender_name: str | None
    title: str
    summary: str | None
    attachments: tuple[DialogAttachment, ...]
    related_transmission_id: str | None = None


@dataclass(frozen=True)
class DialogSummary:
    """Summary of one Dialogporten dialog for list display."""

    dialog_id: str
    org: str
    service_resource: str
    party: str
    title: str
    summary: str | None
    sender_name: str
    status: str
    extended_status: str | None
    created_at: datetime | None
    updated_at: datetime | None
    due_at: datetime | None
    has_unopened_content: bool
    is_unread: bool
    from_service_owner_transmissions_count: int
    altinn_url: str


@dataclass(frozen=True)
class DialogDetail(DialogSummary):
    """Full metadata, transmissions, attachments, and actions for one dialog."""

    additional_info: str | None
    transmissions: tuple[DialogTransmission, ...]
    attachments: tuple[DialogAttachment, ...]
    gui_actions: tuple[DialogGuiAction, ...]


@dataclass(frozen=True)
class DialogListPage:
    """Paginated response from ``GET /dialogporten/api/v1/enduser/dialogs``."""

    items: tuple[DialogSummary, ...]
    has_next_page: bool
    continuation_token: str | None


def party_urn(orgnr: str) -> str:
    """Canonical Altinn Dialogporten party URN for a Norwegian organisation."""
    return f"urn:altinn:organization:identifier-no:{orgnr.strip()}"


def party_matches_orgnr(party: str, orgnr: str) -> bool:
    """Whether ``party`` names ``orgnr`` (case-insensitive URN check)."""
    return party.strip().casefold() == party_urn(orgnr).casefold()


def parse_dialog_uuid(raw_id: str) -> str | None:
    """Validate and canonicalize a Dialogporten UUID, returning ``None`` if invalid.

    Strict UUID validation ensures user-supplied path segments can never perform
    path traversal or inject query parameters into the upstream URL.
    """
    stripped = raw_id.strip()
    if len(stripped) != 36:
        return None
    try:
        parsed = uuid.UUID(stripped)
    except ValueError:
        return None
    canonical = str(parsed)
    return canonical if canonical == stripped.lower() else None


def altinn_inbox_root_url(settings: Settings | None = None) -> str:
    """Altinn Arbeidsflate inbox origin matching the configured Altinn platform."""
    cfg = settings or get_settings()
    host = httpx.URL(cfg.altinn_platform_base_url).host
    if host == _PRODUCTION_HOST:
        return "https://af.altinn.no"
    return "https://af.tt02.altinn.no"


def altinn_dialog_url(dialog_id: str, settings: Settings | None = None) -> str:
    """Direct deep link to ``dialog_id`` inside Altinn Arbeidsflate."""
    return f"{altinn_inbox_root_url(settings)}/inbox/{dialog_id}"


def _clean_text(value: Any, *, max_len: int = 500) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _pick_localized(field: Any, *, max_len: int = 500) -> str | None:
    """Extract the best Norwegian/English string from a Dialogporten content field.

    Dialogporten REST v1 wraps dialog content fields in ``{"value": [LocalizationDto]}``
    while action titles and attachment display names are bare ``[LocalizationDto]``
    lists. Both shapes (and plain strings) are accepted cleanly.
    """
    if isinstance(field, str):
        return _clean_text(field, max_len=max_len)

    entries: Any = None
    if isinstance(field, dict):
        entries = field.get("value")
        if isinstance(entries, str):
            return _clean_text(entries, max_len=max_len)
    elif isinstance(field, list):
        entries = field

    if not isinstance(entries, list):
        return None

    by_lang: dict[str, str] = {}
    first_any: str | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        text = _clean_text(entry.get("value"), max_len=max_len)
        if text is None:
            continue
        if first_any is None:
            first_any = text
        lang = str(entry.get("languageCode") or "").strip().lower()
        if lang and lang not in by_lang:
            by_lang[lang] = text

    for preferred in _LANG_PRIORITY:
        if preferred in by_lang:
            return by_lang[preferred]
    return first_any


def _friendly_sender(org: str, content_sender: str | None) -> str:
    if content_sender:
        return content_sender
    mapped = _ORG_NAMES.get(org.strip().lower())
    return mapped or (org.strip() or "Ukjent avsender")


def _parse_attachments(raw: Any) -> tuple[DialogAttachment, ...]:
    if not isinstance(raw, list):
        return ()
    result: list[DialogAttachment] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        display_name = _pick_localized(item.get("displayName"), max_len=240) or "Vedlegg"
        chosen_url: str | None = None
        chosen_media: str | None = None
        api_url: str | None = None
        urls = item.get("urls")
        if isinstance(urls, list):
            # Prefer a GUI consumer URL for ``url``, and separately preserve any
            # ``consumerType == "Api"`` endpoint in ``api_url`` for M2M fetches.
            dict_urls = [u for u in urls if isinstance(u, dict)]
            gui_first = sorted(
                dict_urls,
                key=lambda u: 0 if str(u.get("consumerType") or "").lower() == "gui" else 1,
            )
            for candidate in gui_first:
                safe = safe_https_url(candidate.get("url"))
                if safe is not None:
                    chosen_url = safe
                    chosen_media = _clean_text(candidate.get("mediaType"), max_len=120)
                    break
            for candidate in dict_urls:
                if str(candidate.get("consumerType") or "").lower() == "api":
                    safe = safe_https_url(candidate.get("url"))
                    if safe is not None:
                        api_url = safe
                        break
        result.append(
            DialogAttachment(
                id=_clean_text(item.get("id"), max_len=128),
                display_name=display_name,
                url=chosen_url,
                media_type=chosen_media,
                api_url=api_url,
            )
        )
    return tuple(result)


def _parse_gui_actions(raw: Any) -> tuple[DialogGuiAction, ...]:
    if not isinstance(raw, list):
        return ()
    result: list[DialogGuiAction] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if item.get("isDeleteAction") is True:
            continue
        safe = safe_https_url(item.get("url"))
        if safe is None:
            continue
        title = _pick_localized(item.get("title"), max_len=160) or "Åpne i Altinn"
        result.append(
            DialogGuiAction(
                id=_clean_text(item.get("id"), max_len=128),
                title=title,
                url=safe,
                priority=_clean_text(item.get("priority"), max_len=32),
                action=_clean_text(item.get("action"), max_len=64),
            )
        )
    return tuple(result)


def _parse_transmissions(raw: Any) -> tuple[DialogTransmission, ...]:
    if not isinstance(raw, list):
        return ()
    result: list[DialogTransmission] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        raw_content = item.get("content")
        content: dict[str, Any] = raw_content if isinstance(raw_content, dict) else {}
        raw_sender = item.get("sender")
        sender: dict[str, Any] = raw_sender if isinstance(raw_sender, dict) else {}
        sender_name = _clean_text(sender.get("actorName"), max_len=160) or _clean_text(
            sender.get("actorType"), max_len=64
        )
        title = _pick_localized(content.get("title"), max_len=255) or "Melding"
        summary = _pick_localized(content.get("summary"), max_len=500)
        raw_rel = item.get("relatedTransmissionId")
        related_tx_id = (
            parse_dialog_uuid(raw_rel) if isinstance(raw_rel, str) else None
        ) or _clean_text(raw_rel, max_len=128)
        result.append(
            DialogTransmission(
                id=_clean_text(item.get("id"), max_len=128),
                type=_clean_text(item.get("type"), max_len=64) or "Information",
                created_at=_parse_datetime(item.get("createdAt")),
                sender_name=sender_name,
                title=title,
                summary=summary,
                attachments=_parse_attachments(item.get("attachments")),
                related_transmission_id=related_tx_id,
            )
        )
    return tuple(result)


def _extract_content_fields(
    raw_content: Any,
) -> tuple[str | None, str | None, str | None, str | None]:
    """Read (title, summary, sender_name, additional_info) from dict or list content."""
    if isinstance(raw_content, dict):
        return (
            _pick_localized(raw_content.get("title"), max_len=255),
            _pick_localized(raw_content.get("summary"), max_len=500),
            _pick_localized(raw_content.get("senderName"), max_len=160),
            _pick_localized(raw_content.get("additionalInfo"), max_len=1000),
        )
    # Fallback for flat list-style content payloads.
    if isinstance(raw_content, list):
        by_type: dict[str, list[dict[str, Any]]] = {}
        for item in raw_content:
            if isinstance(item, dict):
                kind = str(item.get("type") or "").strip().lower()
                if kind:
                    by_type.setdefault(kind, []).append(item)
        return (
            _pick_localized(by_type.get("title"), max_len=255),
            _pick_localized(by_type.get("summary"), max_len=500),
            _pick_localized(by_type.get("sendername"), max_len=160),
            _pick_localized(by_type.get("additionalinfo"), max_len=1000),
        )
    return None, None, None, None


def _parse_summary_fields(raw: dict[str, Any], settings: Settings) -> DialogSummary | None:
    raw_id = str(raw.get("id") or "").strip()
    dialog_id = parse_dialog_uuid(raw_id)
    if dialog_id is None:
        return None
    org = _clean_text(raw.get("org"), max_len=64) or ""
    service_resource = _clean_text(raw.get("serviceResource"), max_len=255) or ""
    party = _clean_text(raw.get("party"), max_len=128) or ""
    title, summary, content_sender, _ = _extract_content_fields(raw.get("content"))
    # Some payloads carry top-level senderName alongside content.
    if content_sender is None:
        content_sender = _pick_localized(raw.get("senderName"), max_len=160)
    status = _clean_text(raw.get("status"), max_len=64) or "NotApplicable"
    extended_status = _clean_text(raw.get("extendedStatus"), max_len=128)
    has_unopened = bool(raw.get("hasUnopenedContent"))
    seen_list = raw.get("seenSinceLastUpdate")
    unseen_by_log = isinstance(seen_list, list) and len(seen_list) == 0
    is_unread = has_unopened or (unseen_by_log and status in {"New", "RequiresAttention"})

    raw_count = raw.get("fromServiceOwnerTransmissionsCount")
    tx_count = (
        int(raw_count) if isinstance(raw_count, int) and not isinstance(raw_count, bool) else 0
    )

    return DialogSummary(
        dialog_id=dialog_id,
        org=org,
        service_resource=service_resource,
        party=party,
        title=title or "Melding i Altinn",
        summary=summary,
        sender_name=_friendly_sender(org, content_sender),
        status=status,
        extended_status=extended_status,
        created_at=_parse_datetime(raw.get("createdAt")),
        updated_at=_parse_datetime(raw.get("updatedAt") or raw.get("contentUpdatedAt")),
        due_at=_parse_datetime(raw.get("dueAt")),
        has_unopened_content=has_unopened,
        is_unread=is_unread,
        from_service_owner_transmissions_count=tx_count,
        altinn_url=altinn_dialog_url(dialog_id, settings),
    )


def parse_dialog_list(payload: Any, *, settings: Settings | None = None) -> DialogListPage:
    """Parse ``GET /dialogporten/api/v1/enduser/dialogs`` response."""
    cfg = settings or get_settings()
    if not isinstance(payload, dict):
        logger.error("Altinn Dialogporten returned non-object JSON for dialog list")
        raise DialogportenError("Uventet svar fra Altinn Dialogporten.")
    raw_items = payload.get("items")
    items: list[DialogSummary] = []
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            parsed = _parse_summary_fields(entry, cfg)
            if parsed is not None:
                items.append(parsed)
    has_next = bool(payload.get("hasNextPage"))
    token = _clean_text(payload.get("continuationToken"), max_len=512)
    return DialogListPage(items=tuple(items), has_next_page=has_next, continuation_token=token)


def parse_dialog_detail(payload: Any, *, settings: Settings | None = None) -> DialogDetail | None:
    """Parse ``GET /dialogporten/api/v1/enduser/dialogs/{dialogId}`` response."""
    cfg = settings or get_settings()
    if not isinstance(payload, dict):
        logger.error("Altinn Dialogporten returned non-object JSON for dialog detail")
        raise DialogportenError("Uventet svar fra Altinn Dialogporten.")
    summary = _parse_summary_fields(payload, cfg)
    if summary is None:
        return None
    _, _, _, additional_info = _extract_content_fields(payload.get("content"))
    transmissions = _parse_transmissions(payload.get("transmissions"))
    attachments = _parse_attachments(payload.get("attachments"))
    gui_actions = _parse_gui_actions(payload.get("guiActions"))
    tx_count = summary.from_service_owner_transmissions_count or len(transmissions)
    return DialogDetail(
        dialog_id=summary.dialog_id,
        org=summary.org,
        service_resource=summary.service_resource,
        party=summary.party,
        title=summary.title,
        summary=summary.summary,
        sender_name=summary.sender_name,
        status=summary.status,
        extended_status=summary.extended_status,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
        due_at=summary.due_at,
        has_unopened_content=summary.has_unopened_content,
        is_unread=summary.is_unread,
        from_service_owner_transmissions_count=tx_count,
        altinn_url=summary.altinn_url,
        additional_info=additional_info,
        transmissions=transmissions,
        attachments=attachments,
        gui_actions=gui_actions,
    )


async def list_dialogs(
    token: str,
    *,
    orgnr: str,
    org: str | None = None,
    status: str | None = None,
    search: str | None = None,
    limit: int = 25,
    continuation_token: str | None = None,
    settings: Settings | None = None,
) -> DialogListPage:
    """GET ``/dialogporten/api/v1/enduser/dialogs`` for one company ``orgnr``."""
    cfg = settings or get_settings()
    base = cfg.altinn_platform_base_url.rstrip("/")
    url = f"{base}{_ENDUSER_PATH}"
    params: list[tuple[str, str | int | float | bool | None]] = [
        ("party", party_urn(orgnr)),
        ("limit", str(max(1, min(limit, 100)))),
    ]
    if org and org.strip():
        params.append(("org", org.strip()))
    if status and status.strip() in _ALLOWED_STATUSES:
        params.append(("status", status.strip()))
    if search and search.strip():
        params.append(("search", search.strip()[:120]))
    if continuation_token and continuation_token.strip():
        params.append(("continuationToken", continuation_token.strip()[:512]))

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                max_bytes=_MAX_RESPONSE_BYTES,
                params=params,
                headers=headers,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Altinn Dialogporten list response exceeded %d bytes (HTTP %d)",
            err.max_bytes,
            err.status_code,
        )
        raise DialogportenError("Uventet svar fra Altinn Dialogporten.") from err
    except httpx.HTTPError as err:
        logger.error("Altinn Dialogporten list failed: %s", type(err).__name__, exc_info=err)
        raise DialogportenError("Klarte ikke å nå Altinn Dialogporten.") from err

    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403, 404):
            logger.warning("Altinn Dialogporten list answered HTTP %d", response.status_code)
        else:
            logger.error("Altinn Dialogporten list answered HTTP %d", response.status_code)
        raise DialogportenError(
            f"Altinn Dialogporten svarte HTTP {response.status_code}.",
            status_code=response.status_code,
        )

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Altinn Dialogporten list returned unreadable JSON", exc_info=err)
        raise DialogportenError(
            "Uventet svar fra Altinn Dialogporten.",
            status_code=response.status_code,
        ) from err

    return parse_dialog_list(body, settings=cfg)


async def get_dialog(
    token: str,
    *,
    dialog_id: str,
    settings: Settings | None = None,
) -> DialogDetail | None:
    """GET ``/dialogporten/api/v1/enduser/dialogs/{dialog_id}``.

    Returns ``None`` if ``dialog_id`` is not a valid UUID or Altinn answers 404.
    """
    canonical = parse_dialog_uuid(dialog_id)
    if canonical is None:
        return None
    cfg = settings or get_settings()
    base = cfg.altinn_platform_base_url.rstrip("/")
    url = f"{base}{_ENDUSER_PATH}/{canonical}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                max_bytes=_MAX_RESPONSE_BYTES,
                headers=headers,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Altinn Dialogporten detail response exceeded %d bytes (HTTP %d)",
            err.max_bytes,
            err.status_code,
        )
        raise DialogportenError("Uventet svar fra Altinn Dialogporten.") from err
    except httpx.HTTPError as err:
        logger.error("Altinn Dialogporten detail failed: %s", type(err).__name__, exc_info=err)
        raise DialogportenError("Klarte ikke å nå Altinn Dialogporten.") from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return None
    if not (200 <= response.status_code < 300):
        if response.status_code in (401, 403):
            logger.warning("Altinn Dialogporten detail answered HTTP %d", response.status_code)
        else:
            logger.error("Altinn Dialogporten detail answered HTTP %d", response.status_code)
        raise DialogportenError(
            f"Altinn Dialogporten svarte HTTP {response.status_code}.",
            status_code=response.status_code,
        )

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Altinn Dialogporten detail returned unreadable JSON", exc_info=err)
        raise DialogportenError(
            "Uventet svar fra Altinn Dialogporten.",
            status_code=response.status_code,
        ) from err

    return parse_dialog_detail(body, settings=cfg)
