"""Skatteetaten Aksjonærregisteroppgaven (RF-1086) HTTP client.

Implements Skatteetaten's ``Innrapportering Aksjonærregister 1086 API`` v1.3.0
(OpenAPI 3.0.3):

- ``POST /{inntektsaar}/1086H``: submit Hovedskjema XML, receive ``hovedskjemaId``.
- ``POST /{inntektsaar}/{hovedskjemareferanse}/1086U``: submit one Underskjema XML.
- ``POST /{inntektsaar}/{hovedskjemareferanse}/bekreft?antall_underskjema={n}``:
  confirm that Hovedskjema and all ``n`` Underskjemaer are submitted.
- ``GET /prefill/{inntektsaar}/{organisasjonsnummer}?page={p}``: fetch last year's
  approved filing as XML documents for prefill (404 when none exists).
- ``GET /{inntektsaar}/forsendelser/{forsendelseid}/dokumenter`` and
  ``GET /{inntektsaar}/forsendelser/{forsendelseId}/dokumenter/{dokumentId}``:
  retrieve archived submission documents.

Every endpoint requires a Maskinporten systembruker access token carrying
:data:`SCOPE`. Neither XML payloads nor personal identifiers are ever logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import (
    safe_orgnr_segment,
    safe_path_segment,
    scrub_fnr_text,
)
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    clean_scalar_text,
    parse_error_payload,
    parse_json_decimal,
    safe_error_code,
    send_bounded_request,
    strip_control_chars,
    validate_header_value,
)

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:innrapporteringaksjonaerregisteroppgave"
_BASE_PATH = "/api/aksjonaerregister/v1"
_HTTP_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
_MAX_PREFILL_PAGES = 50
_MAX_AKSJONAER_RESPONSE_BYTES = 5 * 1024 * 1024
_MAX_PREFILL_PAGE_BYTES = 10 * 1024 * 1024
_MAX_PREFILL_TOTAL_BYTES = 50 * 1024 * 1024


def _client() -> httpx.AsyncClient:
    """Seam for tests to replace with a stub transport."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


@dataclass(frozen=True)
class FeilSpesifisering:
    kode: str | None
    melding: str | None
    sti: str | None
    angitt_verdi: str | None


class SkatteetatenAksjonaerError(Exception):
    """Skatteetaten refused or failed an RF-1086 API request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
        details: tuple[FeilSpesifisering, ...] = (),
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.correlation_id = correlation_id
        self.details = details

    def user_message(self) -> str:
        """Safe Norwegian summary suitable for storing on a failed filing row."""
        parts: list[str] = []
        if self.code:
            parts.append(f"[{self.code}]")
        parts.append(self.message)
        if self.details:
            detail_texts = [
                f"{item.sti}: {item.melding}" if item.sti else (item.melding or item.kode or "")
                for item in self.details[:3]
                if item.melding or item.kode
            ]
            if detail_texts:
                parts.append(" (" + "; ".join(detail_texts) + ")")
        return scrub_fnr_text(strip_control_chars(" ".join(parts)), limit=1000)


class SkatteetatenAksjonaerNotConfiguredError(SkatteetatenAksjonaerError):
    """``SKATTEETATEN_API_BASE_URL`` is not configured on this deployment."""


@dataclass(frozen=True)
class Leveransebekreftelse:
    leveranse_referanse: str | None
    dialog_id: str | None
    forsendelse_id: str | None


@dataclass(frozen=True)
class PrefillDocument:
    aksjeklasse: str | None
    namespace: str | None
    dokument: str


@dataclass(frozen=True)
class PrefillPage:
    total_items: int
    total_pages: int
    current_page: int
    oppgave_status: str | None
    dokumenter: tuple[PrefillDocument, ...]


def base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's RF-1086 base URL from ``SKATTEETATEN_API_BASE_URL``."""
    cfg = settings or get_settings()
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenAksjonaerNotConfiguredError(
            "Skatteetaten API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_BASE_PATH}"


def _parse_error(response: httpx.Response) -> SkatteetatenAksjonaerError:
    """Parse Skatteetaten's ``Feil`` JSON body into a structured error."""
    parsed = parse_error_payload(
        response, default_message=f"Skatteetaten svarte HTTP {response.status_code}."
    )
    details: list[FeilSpesifisering] = []
    if parsed.payload is not None:
        raw_specs = parsed.payload.get("spesifisering")
        if isinstance(raw_specs, list):
            for spec in raw_specs[:50]:
                if not isinstance(spec, dict):
                    continue
                raw_kode = clean_scalar_text(spec.get("kode"), max_len=64)
                raw_melding = clean_scalar_text(spec.get("melding"), max_len=432)
                raw_sti = clean_scalar_text(spec.get("sti"), max_len=232)
                raw_angitt = clean_scalar_text(spec.get("angittVerdi"), max_len=232)
                details.append(
                    FeilSpesifisering(
                        kode=safe_error_code(raw_kode) if raw_kode else None,
                        melding=scrub_fnr_text(raw_melding, limit=400) if raw_melding else None,
                        sti=scrub_fnr_text(raw_sti, limit=200) if raw_sti else None,
                        angitt_verdi=scrub_fnr_text(raw_angitt, limit=200) if raw_angitt else None,
                    )
                )

    safe_corr = (
        scrub_fnr_text(strip_control_chars(parsed.correlation_id), limit=64)
        if parsed.correlation_id
        else None
    )
    return SkatteetatenAksjonaerError(
        scrub_fnr_text(strip_control_chars(parsed.message), limit=1000),
        status_code=response.status_code,
        code=safe_error_code(parsed.code),
        correlation_id=safe_corr,
        details=tuple(details),
    )


async def submit_hovedskjema(
    token: str,
    *,
    year: int,
    xml: str,
    idempotency_key: str,
    settings: Settings | None = None,
) -> str:
    """POST ``/{year}/1086H`` and return the created ``hovedskjemaId`` UUID."""
    safe_idem = validate_header_value(
        idempotency_key, label="idempotency_key", error_cls=SkatteetatenAksjonaerError
    )
    url = f"{base_url(settings)}/{year}/1086H"
    headers = {
        "Authorization": f"Bearer {token}",
        "idempotencyKey": safe_idem,
        "Content-Type": "application/xml",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "POST",
                url,
                content=xml.encode("utf-8"),
                headers=headers,
                max_bytes=_MAX_AKSJONAER_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error("Skatteetaten RF-1086 hovedskjema response exceeded %d bytes", err.max_bytes)
        raise SkatteetatenAksjonaerError(
            "Svaret fra Skatteetatens tjeneste for aksjonærregisteroppgaven var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten RF-1086 hovedskjema POST failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenAksjonaerError(
            "Klarte ikke å nå Skatteetatens tjeneste for aksjonærregisteroppgaven."
        ) from err

    if not (200 <= response.status_code < 300):
        if response.status_code >= 500 or 300 <= response.status_code < 400:
            logger.error("Skatteetaten RF-1086 hovedskjema answered HTTP %d", response.status_code)
        raise _parse_error(response)

    try:
        body: Any = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten RF-1086 hovedskjema returned unreadable JSON", exc_info=err)
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved innsending av hovedskjema.",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict):
        logger.error("Skatteetaten RF-1086 hovedskjema returned non-object JSON")
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved innsending av hovedskjema.",
            status_code=response.status_code,
        )

    # OpenAPI schema spells ``hovedskjemaId``; Skatteetaten's prose example uses
    # lowercase ``hovedskjemaid``. Accept both, rejecting control/path chars before DB persist.
    hoved_id = body.get("hovedskjemaId") or body.get("hovedskjemaid")
    if not isinstance(hoved_id, str) or not hoved_id.strip() or len(hoved_id.strip()) > 128:
        logger.error("Skatteetaten RF-1086 hovedskjema returned no hovedskjemaId")
        raise SkatteetatenAksjonaerError(
            "Skatteetaten returnerte ingen hovedskjemaId etter innsending av hovedskjema.",
            status_code=response.status_code,
        )
    try:
        safe_path_segment(hoved_id, label="hovedskjema_id", error_cls=SkatteetatenAksjonaerError)
    except SkatteetatenAksjonaerError as err:
        logger.error("Skatteetaten RF-1086 hovedskjema returned invalid hovedskjemaId")
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved innsending av hovedskjema.",
            status_code=response.status_code,
        ) from err
    return hoved_id.strip()


def _safe_int(value: Any, default: int) -> int:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite() or value.adjusted() > 9:
            return default
        as_int = int(value)
        return as_int if value == as_int else default
    if isinstance(value, str):
        cleaned = value.strip()
        if len(cleaned) <= 18 and cleaned.isascii() and cleaned.isdigit():
            return int(cleaned)
    return default


async def submit_underskjema(
    token: str,
    *,
    year: int,
    hovedskjema_id: str,
    xml: str,
    idempotency_key: str,
    settings: Settings | None = None,
) -> None:
    """POST ``/{year}/{hovedskjema_id}/1086U`` for one shareholder."""
    safe_id = safe_path_segment(
        hovedskjema_id, label="hovedskjema_id", error_cls=SkatteetatenAksjonaerError
    )
    safe_idem = validate_header_value(
        idempotency_key, label="idempotency_key", error_cls=SkatteetatenAksjonaerError
    )
    url = f"{base_url(settings)}/{year}/{safe_id}/1086U"
    headers = {
        "Authorization": f"Bearer {token}",
        "idempotencyKey": safe_idem,
        "Content-Type": "application/xml",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "POST",
                url,
                content=xml.encode("utf-8"),
                headers=headers,
                max_bytes=_MAX_AKSJONAER_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error("Skatteetaten RF-1086 underskjema response exceeded %d bytes", err.max_bytes)
        raise SkatteetatenAksjonaerError(
            "Svaret fra Skatteetatens tjeneste for aksjonærregisteroppgaven var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten RF-1086 underskjema POST failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenAksjonaerError(
            "Klarte ikke å sende underskjema til Skatteetaten."
        ) from err

    if not (200 <= response.status_code < 300):
        if response.status_code >= 500 or 300 <= response.status_code < 400:
            logger.error("Skatteetaten RF-1086 underskjema answered HTTP %d", response.status_code)
        raise _parse_error(response)


async def confirm_submission(
    token: str,
    *,
    year: int,
    hovedskjema_id: str,
    antall_underskjema: int,
    settings: Settings | None = None,
) -> Leveransebekreftelse:
    """POST ``/{year}/{hovedskjema_id}/bekreft?antall_underskjema={n}``."""
    safe_id = safe_path_segment(
        hovedskjema_id, label="hovedskjema_id", error_cls=SkatteetatenAksjonaerError
    )
    url = f"{base_url(settings)}/{year}/{safe_id}/bekreft"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "POST",
                url,
                params={"antall_underskjema": antall_underskjema},
                headers=headers,
                max_bytes=_MAX_AKSJONAER_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error("Skatteetaten RF-1086 confirm response exceeded %d bytes", err.max_bytes)
        raise SkatteetatenAksjonaerError(
            "Svaret fra Skatteetatens tjeneste for aksjonærregisteroppgaven var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten RF-1086 confirm POST failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenAksjonaerError(
            "Klarte ikke å bekrefte innsendingen hos Skatteetaten."
        ) from err

    if not (200 <= response.status_code < 300):
        if response.status_code >= 500 or 300 <= response.status_code < 400:
            logger.error("Skatteetaten RF-1086 confirm answered HTTP %d", response.status_code)
        raise _parse_error(response)

    try:
        body: Any = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten RF-1086 confirm returned unreadable JSON", exc_info=err)
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved bekreftelse av innsendingen.",
            status_code=response.status_code,
        ) from err
    if not isinstance(body, dict):
        logger.error("Skatteetaten RF-1086 confirm returned non-object JSON")
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved bekreftelse av innsendingen.",
            status_code=response.status_code,
        )

    return Leveransebekreftelse(
        leveranse_referanse=clean_scalar_text(
            body.get("oppgavegiversLeveranseReferanse"), max_len=128
        ),
        dialog_id=clean_scalar_text(body.get("dialogId"), max_len=128),
        forsendelse_id=clean_scalar_text(body.get("forsendelseId"), max_len=128),
    )


async def fetch_prefill(
    token: str,
    *,
    year: int,
    orgnr: str,
    page: int = 0,
    settings: Settings | None = None,
) -> PrefillPage | None:
    """GET ``/prefill/{year}/{orgnr}?page={page}``, returning ``None`` on 404."""
    safe_orgnr = safe_orgnr_segment(orgnr, error_cls=SkatteetatenAksjonaerError)
    url = f"{base_url(settings)}/prefill/{year}/{safe_orgnr}"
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
                params={"page": page},
                headers=headers,
                max_bytes=_MAX_PREFILL_PAGE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error("Skatteetaten RF-1086 prefill response exceeded %d bytes", err.max_bytes)
        raise SkatteetatenAksjonaerError(
            "Prefill-svaret fra Skatteetaten var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten RF-1086 prefill GET failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenAksjonaerError("Klarte ikke å hente prefill fra Skatteetaten.") from err

    if response.status_code == 404:
        return None
    if not (200 <= response.status_code < 300):
        if response.status_code >= 500 or 300 <= response.status_code < 400:
            logger.error("Skatteetaten RF-1086 prefill answered HTTP %d", response.status_code)
        raise _parse_error(response)

    try:
        body: Any = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten RF-1086 prefill returned unreadable JSON", exc_info=err)
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved henting av prefill.",
            status_code=response.status_code,
        ) from err
    if not isinstance(body, dict):
        logger.error("Skatteetaten RF-1086 prefill returned non-object JSON")
        raise SkatteetatenAksjonaerError(
            "Uventet svar fra Skatteetaten ved henting av prefill.",
            status_code=response.status_code,
        )

    docs: list[PrefillDocument] = []
    raw_docs = body.get("dokumenter")
    if isinstance(raw_docs, list):
        for item in raw_docs:
            if not isinstance(item, dict):
                continue
            xml_str = item.get("dokument")
            if not isinstance(xml_str, str) or not xml_str.strip():
                continue
            docs.append(
                PrefillDocument(
                    aksjeklasse=clean_scalar_text(item.get("aksjeklasse"), max_len=64),
                    namespace=clean_scalar_text(item.get("namespace"), max_len=256),
                    dokument=xml_str,
                )
            )

    return PrefillPage(
        total_items=_safe_int(body.get("totalItems"), len(docs)),
        total_pages=max(1, _safe_int(body.get("totalPages"), 1)),
        current_page=_safe_int(body.get("currentPage"), page),
        oppgave_status=clean_scalar_text(body.get("oppgaveStatus"), max_len=64),
        dokumenter=tuple(docs),
    )


async def fetch_all_prefill(
    token: str,
    *,
    year: int,
    orgnr: str,
    settings: Settings | None = None,
) -> tuple[str | None, list[PrefillDocument]]:
    """Fetch every prefill page for ``year`` and ``orgnr`` within a cumulative byte cap."""
    first = await fetch_prefill(token, year=year, orgnr=orgnr, page=0, settings=settings)
    if first is None:
        return None, []
    all_docs: list[PrefillDocument] = []
    total_bytes = 0

    def _append_bounded(docs: tuple[PrefillDocument, ...]) -> None:
        nonlocal total_bytes
        for doc in docs:
            total_bytes += len(doc.dokument.encode("utf-8"))
            if total_bytes > _MAX_PREFILL_TOTAL_BYTES:
                logger.error(
                    "Skatteetaten RF-1086 prefill cumulative size exceeded %d bytes",
                    _MAX_PREFILL_TOTAL_BYTES,
                )
                raise SkatteetatenAksjonaerError(
                    "Prefill-svaret fra Skatteetaten var for stort.",
                    status_code=502,
                )
            all_docs.append(doc)

    if first.total_pages > _MAX_PREFILL_PAGES:
        logger.error(
            "Skatteetaten RF-1086 prefill page count %d exceeded cap %d",
            first.total_pages,
            _MAX_PREFILL_PAGES,
        )
        raise SkatteetatenAksjonaerError(
            "Prefill-svaret fra Skatteetaten var for stort.",
            status_code=502,
        )

    _append_bounded(first.dokumenter)
    for page_num in range(1, first.total_pages):
        next_page = await fetch_prefill(
            token, year=year, orgnr=orgnr, page=page_num, settings=settings
        )
        if next_page is None:
            break
        _append_bounded(next_page.dokumenter)
    return first.oppgave_status, all_docs
