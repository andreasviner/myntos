"""Skatteetaten Maskinporten MVA lookup clients.

Two read-only information APIs on Skatteetaten's Maskinporten plane
(``docs/integrations/mva.md``):

1. ``mvaregisteravgiftssubjekt`` (scope ``skatteetaten:mvaregisteravgiftssubjekt``):
   authoritative check of whether a company (``orgnr``) is registered in
   Merverdiavgiftsregisteret, its registration/deregistration dates, reporting
   category (``alminnelig``, ``primaernaering``, etc.), and term length.
2. ``mvameldinginnsendingstatus`` (scope ``skatteetaten:mvameldinginnsendingstatus``):
   submission status per term and year for a company (``orgnr``), showing which
   terms are submitted, due, or overdue.

Neither raw upstream payloads nor credentials are logged.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

REGISTER_SCOPE = "skatteetaten:mvaregisteravgiftssubjekt"
STATUS_SCOPE = "skatteetaten:mvameldinginnsendingstatus"

_REGISTER_BASE_PATH = "/api/mva/mvaregisteravgiftssubjekt/v1"
_STATUS_BASE_PATH = "/api/mva/grensesnittstoette/mva-melding/innsendingstatus"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)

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


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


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
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned[:max_len] if cleaned else None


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
    code: str | None = None
    correlation_id: str | None = None
    try:
        payload: Any = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        raw_code = payload.get("kode") or payload.get("code")
        raw_corr = payload.get("korrelasjonsid") or payload.get("correlationId")
        if isinstance(raw_code, str) and raw_code.strip():
            code = raw_code.strip()
        if isinstance(raw_corr, str) and raw_corr.strip():
            correlation_id = raw_corr.strip()
    return SkatteetatenMvaLookupError(
        f"Skatteetaten {label} svarte HTTP {response.status_code}.",
        status_code=response.status_code,
        code=code,
        correlation_id=correlation_id,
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
