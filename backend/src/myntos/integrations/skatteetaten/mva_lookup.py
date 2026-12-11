"""Skatteetaten Maskinporten MVA lookup clients.

Three read-only information APIs on Skatteetaten's Maskinporten plane
(``docs/integrations/mva.md``):

1. ``mvaregisteravgiftssubjekt`` (scope ``skatteetaten:mvaregisteravgiftssubjekt``):
   authoritative check of whether a company (``orgnr``) is registered in
   Merverdiavgiftsregisteret, its registration/deregistration dates, reporting
   category (``alminnelig``, ``primaernaering``, etc.), and term length.
2. ``mvameldinginnsendingstatus`` (scope ``skatteetaten:mvameldinginnsendingstatus``):
   submission status per term and year for a company (``orgnr``), showing which
   terms are submitted, due, or overdue.
3. ``mvamelding`` (scope ``skatteetaten:mvamelding``):
   fetch a previously submitted VAT return (``mvaMeldingDto`` XML or JSON) with
   exact ``fastsattMerverdiavgift`` and specification lines for one company and term.

Neither raw upstream payloads nor credentials are logged.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.parsers import expat

import httpx

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.core.xml_safe import DeclarationRefusedError, local_name, parse_xml_bytes
from myntos.integrations.skatteetaten._common import (
    clean_text,
    parse_error_payload,
)
from myntos.integrations.skatteetaten._common import (
    parse_iso_date as _parse_date,
)

logger = logging.getLogger(__name__)

REGISTER_SCOPE = "skatteetaten:mvaregisteravgiftssubjekt"
STATUS_SCOPE = "skatteetaten:mvameldinginnsendingstatus"
MELDING_SCOPE = "skatteetaten:mvamelding"

_REGISTER_BASE_PATH = "/api/mva/mvaregisteravgiftssubjekt/v1"
_STATUS_BASE_PATH = "/api/mva/grensesnittstoette/mva-melding/innsendingstatus"
_MELDING_BASE_PATH = "/api/mva/mva-melding/v1"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_ORE = Decimal("0.01")
_ZERO = Decimal("0.00")

_TERMIN_RE = re.compile(r"(?:^|[^0-9])(?:t|termin\s*)?([1-9]|1[0-2])(?:$|[^0-9])", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")

_PERIOD_NAME_TO_INDEX: dict[str, int] = {
    "januar-februar": 1,
    "mars-april": 2,
    "mai-juni": 3,
    "juli-august": 4,
    "september-oktober": 5,
    "november-desember": 6,
    "januar-mars": 1,
    "april-juni": 2,
    "juli-september": 3,
    "oktober-desember": 4,
    "aarlig": 1,
    "årlig": 1,
    "januar": 1,
    "februar": 2,
    "mars": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "desember": 12,
}


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


class SkatteetatenMvaLookupError(Exception):
    """Skatteetaten refused or could not answer an MVA lookup request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.correlation_id = correlation_id


class SkatteetatenMvaLookupNotConfiguredError(SkatteetatenMvaLookupError):
    """Neither a dedicated MVA lookup base URL nor ``SKATTEETATEN_API_BASE_URL`` is set."""


@dataclass(frozen=True)
class MvaRegisterStatus:
    """Registration status for one company in Merverdiavgiftsregisteret."""

    orgnr: str
    registered: bool
    status: str
    registration_date: date | None
    deregistration_date: date | None
    category: str | None
    categories: tuple[str, ...]
    period_type: str | None
    fetched_at: datetime


@dataclass(frozen=True)
class MvaTermSubmissionStatus:
    """Submission status of one MVA term from Skatteetaten."""

    year: int
    termin: int | None
    period_name: str | None
    category: str | None
    status: str
    submitted_at: datetime | None
    deadline: date | None
    reference: str | None


@dataclass(frozen=True)
class MvaSubmissionStatusOverview:
    """Submission status across terms of one year for one company."""

    orgnr: str
    year: int
    terms: tuple[MvaTermSubmissionStatus, ...]
    fetched_at: datetime


@dataclass(frozen=True)
class FiledMvaLine:
    """One specification line (``mvaSpesifikasjonslinje``) from a filed VAT return.

    ``sats`` holds the percentage as reported in ``mvaMeldingDto`` (for example
    ``Decimal("25")`` or ``Decimal("11.11")``).
    """

    mva_kode: str
    spesifikasjon: str | None
    grunnlag: Decimal | None
    sats: Decimal | None
    merverdiavgift: Decimal
    merknad: str | None


@dataclass(frozen=True)
class FiledMvaReturn:
    """A submitted Norwegian VAT return (``mvaMeldingDto``) fetched or imported from Altinn."""

    orgnr: str | None
    year: int
    termin: int
    period_type: str
    period_label: str
    category: str
    fastsatt_merverdiavgift: Decimal
    filed_on: date | None
    reference: str | None
    lines: tuple[FiledMvaLine, ...]


def is_maskinporten_configured(settings: Settings | None = None) -> bool:
    """Whether Maskinporten client credentials are available."""
    cfg = settings or get_settings()
    has_key = cfg.maskinporten_key_material is not None or cfg.maskinporten_key_file is not None
    return bool((cfg.maskinporten_client_id or "").strip() and has_key)


def _has_maskinporten_scope(scope: str, settings: Settings) -> bool:
    """Whether ``scope`` is explicitly listed in ``MASKINPORTEN_SCOPES``."""
    return scope in settings.maskinporten_scopes.split()


def is_register_configured(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and ``mvaregisteravgiftssubjekt`` lookup are explicitly enabled.

    Requires Maskinporten credentials plus either the dedicated
    ``SKATTEETATEN_MVA_REGISTER_API_BASE_URL`` override or
    :data:`REGISTER_SCOPE` listed in ``MASKINPORTEN_SCOPES`` alongside
    ``SKATTEETATEN_API_BASE_URL``. The shared ``SKATTEETATEN_API_BASE_URL``
    alone must not enable this lookup, because ``mvaregisteravgiftssubjekt``
    is a restricted sharing API requiring statutory legal basis and requesting
    it without a grant triggers Maskinporten ``400 invalid_scope``.
    """
    cfg = settings or get_settings()
    if not is_maskinporten_configured(cfg):
        return False
    if (cfg.skatteetaten_mva_register_api_base_url or "").strip():
        return True
    return bool((cfg.skatteetaten_api_base_url or "").strip()) and _has_maskinporten_scope(
        REGISTER_SCOPE, cfg
    )


def is_status_configured(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and ``mvameldinginnsendingstatus`` lookup are explicitly enabled.

    Requires Maskinporten credentials plus either the dedicated
    ``SKATTEETATEN_MVA_STATUS_API_BASE_URL`` override or :data:`STATUS_SCOPE`
    listed in ``MASKINPORTEN_SCOPES`` alongside ``SKATTEETATEN_API_BASE_URL``.
    """
    cfg = settings or get_settings()
    if not is_maskinporten_configured(cfg):
        return False
    if (cfg.skatteetaten_mva_status_api_base_url or "").strip():
        return True
    return bool((cfg.skatteetaten_api_base_url or "").strip()) and _has_maskinporten_scope(
        STATUS_SCOPE, cfg
    )


def is_melding_fetch_configured(settings: Settings | None = None) -> bool:
    """Whether Maskinporten and ``skatteetaten:mvamelding`` return fetch are enabled.

    Requires Maskinporten credentials, :data:`MELDING_SCOPE` explicitly listed in
    ``MASKINPORTEN_SCOPES``, and ``SKATTEETATEN_API_BASE_URL`` configured.
    """
    cfg = settings or get_settings()
    if not is_maskinporten_configured(cfg):
        return False
    return bool((cfg.skatteetaten_api_base_url or "").strip()) and _has_maskinporten_scope(
        MELDING_SCOPE, cfg
    )


def melding_base_url(settings: Settings | None = None) -> str:
    """Resolve the ``skatteetaten:mvamelding`` base URL."""
    cfg = settings or get_settings()
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenMvaLookupNotConfiguredError(
            "Skatteetaten MVA-melding API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_MELDING_BASE_PATH}"


def register_base_url(settings: Settings | None = None) -> str:
    """Resolve the ``mvaregisteravgiftssubjekt`` base URL."""
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_mva_register_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenMvaLookupNotConfiguredError(
            "Skatteetaten MVA-register API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_REGISTER_BASE_PATH}"


def status_base_url(settings: Settings | None = None) -> str:
    """Resolve the ``mvameldinginnsendingstatus`` base URL."""
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_mva_status_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenMvaLookupNotConfiguredError(
            "Skatteetaten MVA innsendingsstatus API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_STATUS_BASE_PATH}"


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _clean_text(value: Any, *, max_len: int = 128) -> str | None:
    return clean_text(value, max_len=max_len)


def _normalize_category(value: Any) -> str | None:
    text = _clean_text(value, max_len=64)
    if text is None:
        return None
    low = text.lower()
    if "omvendt" in low:
        return "omvendtAvgiftsplikt"
    if "prim" in low or "jordbruk" in low or "skogbruk" in low or "fiske" in low:
        return "primaernaering"
    if "kompensasjon" in low:
        return "kompensasjon"
    if "ehandel" in low or "voec" in low:
        return "eHandel"
    if "alminnelig" in low or "ordin" in low:
        return "alminnelig"
    return text


def _normalize_period_type(value: Any) -> str | None:
    text = _clean_text(value, max_len=64)
    if text is None:
        return None
    low = text.lower().replace("_", "").replace("-", "").replace(" ", "")
    if "tremaaned" in low or "kvartal" in low or "3m" in low:
        return "treMaaneder"
    if "tomaaned" in low or "2m" in low:
        return "toMaaneder"
    if "maaned" in low or "måned" in low or "1m" in low:
        return "maaned"
    if "aar" in low or "år" in low:
        return "aar"
    return text


def _normalize_term_status(raw_status: Any, *, deadline: date | None, today: date) -> str:
    text = (_clean_text(raw_status, max_len=64) or "").lower()
    if any(token in text for token in ("fritatt", "unntatt", "ikke_pliktig", "ikke pliktig")):
        return "fritatt"
    if any(token in text for token in ("forfalt", "overdue", "purret", "mangler")):
        return "forfalt"
    if any(
        token in text
        for token in (
            "ikke_levert",
            "ikke levert",
            "ikke_mottatt",
            "ikke mottatt",
            "ikke_innlevert",
            "ikke innlevert",
            "not_submitted",
            "not submitted",
            "unsubmitted",
        )
    ):
        return "forfalt" if deadline is not None and deadline < today else "ikke_levert"
    if any(
        token in text
        for token in ("levert", "mottatt", "innlevert", "godkjent", "fastsatt", "submitted")
    ):
        return "levert"
    if deadline is not None and deadline < today:
        return "forfalt"
    return "ikke_levert"


def _parse_error(response: httpx.Response, label: str) -> SkatteetatenMvaLookupError:
    default = f"Skatteetaten {label} svarte HTTP {response.status_code}."
    parsed = parse_error_payload(response, default_message=default)
    return SkatteetatenMvaLookupError(
        default,
        status_code=response.status_code,
        code=parsed.code,
        correlation_id=parsed.correlation_id,
    )


def parse_register_response(orgnr: str, payload: Any) -> MvaRegisterStatus:
    """Parse a ``mvaregisteravgiftssubjekt`` JSON body into :class:`MvaRegisterStatus`."""
    now = utc_now()
    if not isinstance(payload, dict):
        logger.error("Skatteetaten MVA-register API returned non-object JSON")
        raise SkatteetatenMvaLookupError("Uventet svar fra Skatteetatens MVA-register API.")

    subject = payload.get("avgiftssubjekt")
    root = subject if isinstance(subject, dict) else payload

    raw_reg = root.get("registrertIMvaregisteret")
    if raw_reg is None:
        raw_reg = root.get("erRegistrert")

    reg_date = (
        _parse_date(root.get("registreringsdato"))
        or _parse_date(root.get("registrertDato"))
        or _parse_date(root.get("registrertFraOgMed"))
        or _parse_date(root.get("fom"))
    )
    dereg_date = (
        _parse_date(root.get("slettedato"))
        or _parse_date(root.get("avregistreringsdato"))
        or _parse_date(root.get("registrertTilOgMed"))
        or _parse_date(root.get("tom"))
    )

    categories: list[str] = []
    period_type: str | None = _normalize_period_type(
        root.get("terminlengde") or root.get("skattleggingsperiode") or root.get("oppgavetermin")
    )

    for key in ("meldingskategori", "kategori", "skatteplikt"):
        val = root.get(key)
        if isinstance(val, str):
            norm = _normalize_category(val)
            if norm and norm not in categories:
                categories.append(norm)
        elif isinstance(val, list):
            for entry in val:
                if isinstance(entry, str):
                    norm = _normalize_category(entry)
                    if norm and norm not in categories:
                        categories.append(norm)
                elif isinstance(entry, dict):
                    norm = _normalize_category(
                        entry.get("meldingskategori")
                        or entry.get("kategori")
                        or entry.get("skatteplikttype")
                        or entry.get("type")
                    )
                    if norm and norm not in categories:
                        categories.append(norm)
                    if period_type is None:
                        period_type = _normalize_period_type(
                            entry.get("terminlengde") or entry.get("skattleggingsperiode")
                        )
                    if reg_date is None:
                        reg_date = _parse_date(
                            entry.get("fom")
                            or entry.get("registreringsdato")
                            or entry.get("gyldigFraOgMed")
                        )
                    if dereg_date is None:
                        dereg_date = _parse_date(
                            entry.get("tom")
                            or entry.get("slettedato")
                            or entry.get("gyldigTilOgMed")
                        )

    # Also inspect registreringsperioder / mvaPlikt arrays if present.
    for list_key in ("registreringsperioder", "mvaPlikt", "registreringer"):
        entries = root.get(list_key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            norm = _normalize_category(
                entry.get("meldingskategori") or entry.get("kategori") or entry.get("type")
            )
            if norm and norm not in categories:
                categories.append(norm)
            if period_type is None:
                period_type = _normalize_period_type(
                    entry.get("terminlengde") or entry.get("skattleggingsperiode")
                )
            if reg_date is None:
                reg_date = _parse_date(entry.get("fom") or entry.get("registreringsdato"))
            if dereg_date is None:
                dereg_date = _parse_date(entry.get("tom") or entry.get("slettedato"))

    raw_status = (_clean_text(root.get("registreringsstatus") or root.get("status")) or "").lower()
    if isinstance(raw_reg, bool):
        registered = raw_reg
    elif raw_status in ("registrert", "aktiv", "active"):
        registered = True
    elif raw_status in ("slettet", "avregistrert", "ikke_registrert"):
        registered = False
    else:
        registered = reg_date is not None and dereg_date is None

    if registered:
        status_norm = "registrert"
    elif dereg_date is not None or "slett" in raw_status or "avregistr" in raw_status:
        status_norm = "slettet"
    else:
        status_norm = "ikke_registrert"

    return MvaRegisterStatus(
        orgnr=orgnr,
        registered=registered,
        status=status_norm,
        registration_date=reg_date,
        deregistration_date=dereg_date,
        category=categories[0] if categories else None,
        categories=tuple(categories),
        period_type=period_type,
        fetched_at=now,
    )


def _extract_term_index(
    raw: dict[str, Any], period_obj: dict[str, Any]
) -> tuple[int | None, str | None]:
    period_name: str | None = None
    candidates: list[Any] = [
        raw.get("termin"),
        period_obj.get("termin"),
        raw.get("skattleggingsperiode"),
        period_obj.get("skattleggingsperiode"),
        period_obj.get("periode"),
        raw.get("periode"),
        raw.get("periodeKode"),
    ]
    nested_periode = period_obj.get("periode")
    if isinstance(nested_periode, dict):
        candidates.extend(nested_periode.values())
    raw_periode = raw.get("periode")
    if isinstance(raw_periode, dict):
        candidates.extend(raw_periode.values())

    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            cleaned = candidate.strip()
            period_name = period_name or cleaned
            low = cleaned.lower()
            if low in _PERIOD_NAME_TO_INDEX:
                return _PERIOD_NAME_TO_INDEX[low], cleaned
        num = _parse_int(candidate)
        if num is not None and 1 <= num <= 12:
            return num, period_name or str(num)

    if period_name is not None:
        tail = _YEAR_RE.sub("", period_name)
        match = _TERMIN_RE.search(tail)
        if match is not None:
            return int(match.group(1)), period_name
    return None, period_name


def parse_submission_status_response(
    orgnr: str, year: int, payload: Any, *, today: date | None = None
) -> MvaSubmissionStatusOverview:
    """Parse a ``mvameldinginnsendingstatus`` JSON body into terms for ``year``."""
    now = utc_now()
    as_of = today or now.date()

    raw_items: Any
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        raw_items = (
            payload.get("innsendingstatus")
            or payload.get("innsendingsstatus")
            or payload.get("terminer")
            or payload.get("meldinger")
            or payload.get("items")
            or []
        )
    else:
        logger.error("Skatteetaten MVA innsendingsstatus API returned unexpected JSON shape")
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens API for MVA innsendingsstatus."
        )
    if not isinstance(raw_items, list):
        logger.error("Skatteetaten MVA innsendingsstatus API returned non-list items")
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens API for MVA innsendingsstatus."
        )

    terms: list[MvaTermSubmissionStatus] = []
    if isinstance(raw_items, list):
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            period_obj = entry.get("skattleggingsperiode")
            period_dict = period_obj if isinstance(period_obj, dict) else {}
            item_year = (
                _parse_int(entry.get("aar"))
                or _parse_int(entry.get("skattleggingsaar"))
                or _parse_int(period_dict.get("aar"))
                or year
            )
            if item_year != year:
                continue
            termin_idx, period_name = _extract_term_index(entry, period_dict)
            deadline = (
                _parse_date(entry.get("leveringsfrist"))
                or _parse_date(entry.get("fristdato"))
                or _parse_date(entry.get("frist"))
            )
            submitted_at = (
                _parse_datetime(entry.get("innsendingstidspunkt"))
                or _parse_datetime(entry.get("levertTidspunkt"))
                or _parse_datetime(entry.get("mottattTidspunkt"))
            )
            category = _normalize_category(
                entry.get("meldingskategori") or entry.get("kategori") or entry.get("naering")
            )
            status_norm = _normalize_term_status(
                entry.get("status") or entry.get("innsendingsstatus"),
                deadline=deadline,
                today=as_of,
            )
            reference = _clean_text(
                entry.get("referanse")
                or entry.get("altinnReferanse")
                or entry.get("regnskapssystemsreferanse"),
                max_len=128,
            )
            terms.append(
                MvaTermSubmissionStatus(
                    year=item_year,
                    termin=termin_idx,
                    period_name=period_name,
                    category=category,
                    status=status_norm,
                    submitted_at=submitted_at,
                    deadline=deadline,
                    reference=reference,
                )
            )

    terms.sort(key=lambda item: (item.termin or 99, item.period_name or ""))
    return MvaSubmissionStatusOverview(
        orgnr=orgnr,
        year=year,
        terms=tuple(terms),
        fetched_at=now,
    )


async def fetch_mva_register_status(
    token: str,
    *,
    orgnr: str,
    settings: Settings | None = None,
) -> MvaRegisterStatus:
    """Query Skatteetaten's ``mvaregisteravgiftssubjekt`` API for ``orgnr``.

    Returns an unregistered :class:`MvaRegisterStatus` on HTTP 404 (not in
    Merverdiavgiftsregisteret). Raises :class:`SkatteetatenMvaLookupError` on
    other 4xx/5xx, network errors, or invalid JSON.
    """
    url = f"{register_base_url(settings)}/{orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten MVA-register API request failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenMvaLookupError(
            "Klarte ikke å nå Skatteetatens MVA-register API."
        ) from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return MvaRegisterStatus(
            orgnr=orgnr,
            registered=False,
            status="ikke_registrert",
            registration_date=None,
            deregistration_date=None,
            category=None,
            categories=(),
            period_type=None,
            fetched_at=utc_now(),
        )
    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten MVA-register API answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten MVA-register API answered HTTP %d", response.status_code)
        raise _parse_error(response, "MVA-register API")

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Skatteetaten MVA-register API returned unreadable JSON", exc_info=err)
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens MVA-register API.",
            status_code=response.status_code,
        ) from err

    return parse_register_response(orgnr, body)


async def fetch_mva_submission_status(
    token: str,
    *,
    orgnr: str,
    year: int,
    settings: Settings | None = None,
) -> MvaSubmissionStatusOverview:
    """Query Skatteetaten's ``mvameldinginnsendingstatus`` API for ``orgnr`` and ``year``.

    Returns an empty term list on HTTP 404. Raises
    :class:`SkatteetatenMvaLookupError` on other 4xx/5xx, network errors, or
    invalid JSON.
    """
    url = f"{status_base_url(settings)}/{orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    params = {"aar": str(year)}
    try:
        async with _client() as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten MVA innsendingsstatus API request failed: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise SkatteetatenMvaLookupError(
            "Klarte ikke å nå Skatteetatens API for MVA innsendingsstatus."
        ) from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return MvaSubmissionStatusOverview(
            orgnr=orgnr,
            year=year,
            terms=(),
            fetched_at=utc_now(),
        )
    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning(
                "Skatteetaten MVA innsendingsstatus API answered HTTP %d", response.status_code
            )
        else:
            logger.error(
                "Skatteetaten MVA innsendingsstatus API answered HTTP %d", response.status_code
            )
        raise _parse_error(response, "MVA innsendingsstatus API")

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error(
            "Skatteetaten MVA innsendingsstatus API returned unreadable JSON", exc_info=err
        )
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens API for MVA innsendingsstatus.",
            status_code=response.status_code,
        ) from err

    return parse_submission_status_response(orgnr, year, body)


# --- Filed MVA return fetch (skatteetaten:mvamelding) -----------------------------


_PERIOD_NAMES_BY_TYPE: dict[str, tuple[str, ...]] = {
    "toMaaneder": (
        "januar-februar",
        "mars-april",
        "mai-juni",
        "juli-august",
        "september-oktober",
        "november-desember",
    ),
    "treMaaneder": (
        "januar-mars",
        "april-juni",
        "juli-september",
        "oktober-desember",
    ),
    "maaned": (
        "januar",
        "februar",
        "mars",
        "april",
        "mai",
        "juni",
        "juli",
        "august",
        "september",
        "oktober",
        "november",
        "desember",
    ),
    "aar": ("aarlig",),
}

_PERIOD_ELEMENT_TO_TYPE: dict[str, str] = {
    "skattleggingsperiodeToMaaneder": "toMaaneder",
    "skattleggingsperiodeTreMaaneder": "treMaaneder",
    "skattleggingsperiodeKvartal": "treMaaneder",
    "skattleggingsperiodeMaaned": "maaned",
    "skattleggingsperiodeAar": "aar",
}


def _period_name_for(period_type: str, termin: int) -> str:
    names = _PERIOD_NAMES_BY_TYPE.get(period_type)
    if names is not None and 1 <= termin <= len(names):
        return names[termin - 1]
    return str(termin)


def _period_label_for(period_type: str, year: int, termin: int) -> str:
    name = _period_name_for(period_type, termin)
    if period_type == "aar":
        return f"Hele {year}"
    if period_type == "maaned":
        return f"{name.capitalize()} {year}"
    return f"{termin}. termin {year} ({name})"


def _parse_decimal(value: Any, *, quantize_money: bool = False) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, float):
        dec = Decimal(str(value))
    elif isinstance(value, str):
        cleaned = value.strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
        if not cleaned:
            return None
        try:
            dec = Decimal(cleaned)
        except InvalidOperation:
            return None
    else:
        return None
    if not dec.is_finite():
        return None
    return dec.quantize(_ORE) if quantize_money else dec


def _normalize_orgnr(value: Any) -> str | None:
    text = _clean_text(value, max_len=32)
    if text is None:
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    return digits or None


def _xml_find(element: ET.Element | None, name: str) -> ET.Element | None:
    if element is None:
        return None
    for child in element:
        if local_name(child.tag) == name:
            return child
    return None


def _xml_text(element: ET.Element | None, name: str) -> str | None:
    found = _xml_find(element, name)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


def _xml_children(element: ET.Element | None, name: str) -> list[ET.Element]:
    if element is None:
        return []
    return [child for child in element if local_name(child.tag) == name]


def _extract_xml_merknad(parent: ET.Element) -> str | None:
    node = _xml_find(parent, "merknad")
    if node is None:
        return None
    parts: list[str] = []
    for key in ("utvalgtMerknad", "beskrivelse", "merknadstekst"):
        text = _xml_text(node, key)
        if text:
            parts.append(text)
    if not parts and node.text and node.text.strip():
        parts.append(node.text.strip())
    return _clean_text("; ".join(parts), max_len=500) if parts else None


def _parse_filed_return_xml(
    content: bytes,
    *,
    fallback_orgnr: str,
    fallback_year: int,
    fallback_termin: int,
    fallback_period_type: str,
    fallback_category: str,
) -> FiledMvaReturn:
    try:
        root = parse_xml_bytes(content)
    except (DeclarationRefusedError, expat.ExpatError, ET.ParseError) as err:
        logger.error("Skatteetaten MVA-melding API returned unreadable XML")
        raise SkatteetatenMvaLookupError(
            "Uventet XML-svar fra Skatteetatens MVA-melding API."
        ) from err

    dto = root if local_name(root.tag) == "mvaMeldingDto" else _xml_find(root, "mvaMeldingDto")
    if dto is None:
        raise SkatteetatenMvaLookupError(
            "Uventet XML-svar fra Skatteetatens MVA-melding API (mangler mvaMeldingDto)."
        )

    skattepliktig = _xml_find(dto, "skattepliktig")
    innsender = _xml_find(dto, "innsender")
    parsed_orgnr = (
        _normalize_orgnr(_xml_text(skattepliktig, "organisasjonsnummer"))
        or _normalize_orgnr(
            _xml_text(_xml_find(innsender, "norskIdentifikator"), "organisasjonsnummer")
        )
        or _normalize_orgnr(_xml_text(innsender, "norskIdentifikator"))
        or fallback_orgnr
    )

    grunnlag_node = _xml_find(dto, "skattegrunnlagOgBeregnetSkatt")
    periode_node = _xml_find(grunnlag_node, "skattleggingsperiode")
    if periode_node is None:
        periode_node = _xml_find(dto, "skattleggingsperiode")
    parsed_year = _parse_int(_xml_text(periode_node, "aar")) or fallback_year
    parsed_period_type = fallback_period_type
    parsed_termin = fallback_termin

    inner_periode = _xml_find(periode_node, "periode")
    if inner_periode is not None:
        for child in inner_periode:
            tag = local_name(child.tag)
            mapped_type = _PERIOD_ELEMENT_TO_TYPE.get(tag)
            if mapped_type is not None:
                parsed_period_type = mapped_type
                val = (child.text or "").strip().lower()
                if val in _PERIOD_NAME_TO_INDEX:
                    parsed_termin = _PERIOD_NAME_TO_INDEX[val]
                else:
                    num = _parse_int(val)
                    if num is not None:
                        parsed_termin = num
                break

    category = _normalize_category(_xml_text(dto, "meldingskategori")) or fallback_category
    innsending_node = _xml_find(dto, "innsending")
    reference = (
        _clean_text(_xml_text(innsending_node, "regnskapssystemsreferanse"), max_len=128)
        or _clean_text(_xml_text(dto, "altinnReferanse"), max_len=128)
        or _clean_text(_xml_text(dto, "referanse"), max_len=128)
    )
    filed_dt = (
        _parse_datetime(_xml_text(innsending_node, "innsendingstidspunkt"))
        or _parse_datetime(_xml_text(dto, "innsendingstidspunkt"))
        or _parse_datetime(_xml_text(dto, "fastsettingstidspunkt"))
    )
    filed_on = (
        filed_dt.date()
        if filed_dt is not None
        else (
            _parse_date(_xml_text(innsending_node, "innsendingstidspunkt"))
            or _parse_date(_xml_text(dto, "innsendingstidspunkt"))
            or _parse_date(_xml_text(dto, "fastsettingstidspunkt"))
        )
    )

    lines: list[FiledMvaLine] = []
    for line_el in _xml_children(grunnlag_node, "mvaSpesifikasjonslinje"):
        code = _clean_text(_xml_text(line_el, "mvaKode"), max_len=16)
        mva_amount = _parse_decimal(_xml_text(line_el, "merverdiavgift"), quantize_money=True)
        if code is None or mva_amount is None:
            continue
        lines.append(
            FiledMvaLine(
                mva_kode=code,
                spesifikasjon=_clean_text(_xml_text(line_el, "spesifikasjon"), max_len=64),
                grunnlag=_parse_decimal(_xml_text(line_el, "grunnlag"), quantize_money=True),
                sats=_parse_decimal(_xml_text(line_el, "sats"), quantize_money=False),
                merverdiavgift=mva_amount,
                merknad=_extract_xml_merknad(line_el),
            )
        )

    fastsatt = _parse_decimal(
        _xml_text(grunnlag_node, "fastsattMerverdiavgift"), quantize_money=True
    )
    if fastsatt is None:
        fastsatt = sum((line.merverdiavgift for line in lines), start=_ZERO).quantize(_ORE)

    return FiledMvaReturn(
        orgnr=parsed_orgnr,
        year=parsed_year,
        termin=parsed_termin,
        period_type=parsed_period_type,
        period_label=_period_label_for(parsed_period_type, parsed_year, parsed_termin),
        category=category,
        fastsatt_merverdiavgift=fastsatt,
        filed_on=filed_on,
        reference=reference,
        lines=tuple(lines),
    )


def _extract_json_merknad(value: Any) -> str | None:
    if isinstance(value, str):
        return _clean_text(value, max_len=500)
    if isinstance(value, dict):
        parts = [
            text
            for key in ("utvalgtMerknad", "beskrivelse", "merknadstekst")
            if (text := _clean_text(value.get(key), max_len=250)) is not None
        ]
        return _clean_text("; ".join(parts), max_len=500) if parts else None
    return None


def _parse_filed_return_json(
    payload: Any,
    *,
    fallback_orgnr: str,
    fallback_year: int,
    fallback_termin: int,
    fallback_period_type: str,
    fallback_category: str,
) -> FiledMvaReturn:
    if not isinstance(payload, dict):
        raise SkatteetatenMvaLookupError("Uventet JSON-svar fra Skatteetatens MVA-melding API.")
    root = payload.get("mvaMeldingDto")
    dto: dict[str, Any] = root if isinstance(root, dict) else payload

    skattepliktig = dto.get("skattepliktig")
    skattepliktig_dict = skattepliktig if isinstance(skattepliktig, dict) else {}
    innsender = dto.get("innsender")
    innsender_dict = innsender if isinstance(innsender, dict) else {}
    parsed_orgnr = (
        _normalize_orgnr(skattepliktig_dict.get("organisasjonsnummer"))
        or _normalize_orgnr(dto.get("organisasjonsnummer"))
        or _normalize_orgnr(innsender_dict.get("norskIdentifikator"))
        or fallback_orgnr
    )

    grunnlag_raw = dto.get("skattegrunnlagOgBeregnetSkatt")
    grunnlag_dict = grunnlag_raw if isinstance(grunnlag_raw, dict) else dto
    periode_raw = grunnlag_dict.get("skattleggingsperiode") or dto.get("skattleggingsperiode")
    periode_dict = periode_raw if isinstance(periode_raw, dict) else {}

    parsed_year = _parse_int(periode_dict.get("aar")) or _parse_int(dto.get("aar")) or fallback_year
    parsed_period_type = fallback_period_type
    termin_idx, _ = _extract_term_index(dto, periode_dict)
    parsed_termin = termin_idx or fallback_termin

    nested_periode = periode_dict.get("periode")
    if isinstance(nested_periode, dict):
        for key in nested_periode:
            mapped_type = _PERIOD_ELEMENT_TO_TYPE.get(key)
            if mapped_type is not None:
                parsed_period_type = mapped_type
                break
    elif (
        norm_pt := _normalize_period_type(dto.get("terminlengde") or dto.get("periodType"))
    ) is not None:
        parsed_period_type = norm_pt

    category = (
        _normalize_category(dto.get("meldingskategori") or dto.get("kategori")) or fallback_category
    )
    innsending_raw = dto.get("innsending")
    innsending_dict = innsending_raw if isinstance(innsending_raw, dict) else {}
    reference = _clean_text(
        innsending_dict.get("regnskapssystemsreferanse")
        or dto.get("altinnReferanse")
        or dto.get("referanse"),
        max_len=128,
    )
    filed_dt = (
        _parse_datetime(innsending_dict.get("innsendingstidspunkt"))
        or _parse_datetime(dto.get("innsendingstidspunkt"))
        or _parse_datetime(dto.get("fastsettingstidspunkt"))
        or _parse_datetime(dto.get("levertTidspunkt"))
    )
    filed_on = (
        filed_dt.date()
        if filed_dt is not None
        else (
            _parse_date(innsending_dict.get("innsendingstidspunkt"))
            or _parse_date(dto.get("innsendingstidspunkt"))
            or _parse_date(dto.get("fastsettingstidspunkt"))
            or _parse_date(dto.get("leveringsdato"))
        )
    )

    raw_lines = (
        grunnlag_dict.get("mvaSpesifikasjonslinje")
        or grunnlag_dict.get("mvaSpesifikasjonslinjer")
        or dto.get("linjer")
        or dto.get("lines")
        or []
    )
    lines: list[FiledMvaLine] = []
    if isinstance(raw_lines, list):
        for item in raw_lines:
            if not isinstance(item, dict):
                continue
            code = _clean_text(item.get("mvaKode") or item.get("mva_kode"), max_len=16)
            mva_amount = _parse_decimal(item.get("merverdiavgift"), quantize_money=True)
            if code is None or mva_amount is None:
                continue
            lines.append(
                FiledMvaLine(
                    mva_kode=code,
                    spesifikasjon=_clean_text(item.get("spesifikasjon"), max_len=64),
                    grunnlag=_parse_decimal(item.get("grunnlag"), quantize_money=True),
                    sats=_parse_decimal(item.get("sats"), quantize_money=False),
                    merverdiavgift=mva_amount,
                    merknad=_extract_json_merknad(item.get("merknad")),
                )
            )

    fastsatt = _parse_decimal(
        grunnlag_dict.get("fastsattMerverdiavgift")
        if "fastsattMerverdiavgift" in grunnlag_dict
        else dto.get("fastsattMerverdiavgift"),
        quantize_money=True,
    )
    if fastsatt is None:
        fastsatt = sum((line.merverdiavgift for line in lines), start=_ZERO).quantize(_ORE)

    return FiledMvaReturn(
        orgnr=parsed_orgnr,
        year=parsed_year,
        termin=parsed_termin,
        period_type=parsed_period_type,
        period_label=_period_label_for(parsed_period_type, parsed_year, parsed_termin),
        category=category,
        fastsatt_merverdiavgift=fastsatt,
        filed_on=filed_on,
        reference=reference,
        lines=tuple(lines),
    )


async def fetch_filed_mva_melding(
    token: str,
    *,
    orgnr: str,
    year: int,
    termin: int,
    period_type: str,
    category: str = "alminnelig",
    settings: Settings | None = None,
) -> FiledMvaReturn | None:
    """Fetch a previously submitted MVA return via ``skatteetaten:mvamelding``.

    Accepts either XML (``mvaMeldingDto``) or JSON from Skatteetaten. Returns
    ``None`` on HTTP 404 (term not filed). Raises :class:`SkatteetatenMvaLookupError`
    on upstream HTTP/network/parse errors, and never logs raw payloads or tokens.
    """
    period_name = _period_name_for(period_type, termin)
    url = f"{melding_base_url(settings)}/{orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/xml, application/json",
    }
    params = {
        "aar": str(year),
        "termin": str(termin),
        "periode": period_name,
        "periodetype": period_type,
        "meldingskategori": category,
    }
    try:
        async with _client() as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten MVA-melding API request failed: %s",
            type(err).__name__,
            exc_info=err,
        )
        raise SkatteetatenMvaLookupError("Klarte ikke å nå Skatteetatens MVA-melding API.") from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return None
    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten MVA-melding API answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten MVA-melding API answered HTTP %d", response.status_code)
        raise _parse_error(response, "MVA-melding API")

    content_type = (response.headers.get("content-type") or "").lower()
    raw_bytes = response.content
    stripped = raw_bytes.lstrip()
    if "xml" in content_type or stripped.startswith(b"<"):
        return _parse_filed_return_xml(
            raw_bytes,
            fallback_orgnr=orgnr,
            fallback_year=year,
            fallback_termin=termin,
            fallback_period_type=period_type,
            fallback_category=category,
        )

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Skatteetaten MVA-melding API returned unreadable JSON", exc_info=err)
        raise SkatteetatenMvaLookupError(
            "Uventet svar fra Skatteetatens MVA-melding API.",
            status_code=response.status_code,
        ) from err

    return _parse_filed_return_json(
        body,
        fallback_orgnr=orgnr,
        fallback_year=year,
        fallback_termin=termin,
        fallback_period_type=period_type,
        fallback_category=category,
    )
