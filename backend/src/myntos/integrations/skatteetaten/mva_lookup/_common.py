"""Shared types, configuration gates, orgnr validation, and Decimal JSON parsing for MVA lookups."""

from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import parse_iso_datetime as _parse_datetime
from myntos.integrations._http_safety import scrub_fnr_text
from myntos.integrations.skatteetaten._common import (
    clean_text,
    parse_error_payload,
    parse_json_decimal,
    safe_error_code,
    strip_control_chars,
)
from myntos.integrations.skatteetaten._common import (
    parse_iso_date as _parse_date,
)

logger = logging.getLogger("myntos.integrations.skatteetaten.mva_lookup")

REGISTER_SCOPE = "skatteetaten:mvaregisteravgiftssubjekt"
STATUS_SCOPE = "skatteetaten:mvameldinginnsendingstatus"
MELDING_SCOPE = "skatteetaten:mvamelding"

_REGISTER_BASE_PATH = "/api/mva/mvaregisteravgiftssubjekt/v1"
_STATUS_BASE_PATH = "/api/mva/grensesnittstoette/mva-melding/innsendingstatus"
_MELDING_BASE_PATH = "/api/mva/mva-melding/v1"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_ORE = Decimal("0.01")
_ZERO = Decimal("0.00")

_ORGNR_RE = re.compile(r"^[0-9]{9}$")
_TERMIN_RE = re.compile(r"(?:^|[^0-9])(?:t|termin\s*)?([1-9]|1[0-2])(?:$|[^0-9])", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20[0-9]{2})\b")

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
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


def _pkg_client() -> httpx.AsyncClient:
    """Resolve ``_client`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.integrations.skatteetaten.mva_lookup")
    fn = getattr(pkg, "_client", _client)
    client: httpx.AsyncClient = fn()
    return client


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


def _validate_orgnr(orgnr: str) -> str:
    """Require a strict 9-digit Norwegian orgnr before interpolating into a URL path."""
    if not _ORGNR_RE.fullmatch(orgnr):
        raise SkatteetatenMvaLookupError("MVA-oppslag krever 9-sifret organisasjonsnummer.")
    return orgnr


def _parse_json_decimal(response: httpx.Response) -> Any:
    """Parse JSON with floats decoded directly to :class:`Decimal` (no binary float hop)."""
    return parse_json_decimal(response)


def _first_present(*values: Any) -> Any:
    """Return the first value that is not ``None`` (preserving falsy ``0``/``False``)."""
    for value in values:
        if value is not None:
            return value
    return None


def _verify_response_orgnr(raw_value: Any, *, expected_orgnr: str, label: str) -> None:
    """Reject a Skatteetaten MVA lookup payload carrying a different or malformed orgnr."""
    if raw_value is None:
        return
    if isinstance(raw_value, bool) or not isinstance(raw_value, (str, int)):
        logger.error("Skatteetaten %s answered with invalid organisation identifier", label)
        raise SkatteetatenMvaLookupError(
            f"Svaret fra Skatteetatens {label} tilhører et annet organisasjonsnummer.",
            status_code=502,
        )
    raw_text = str(raw_value)
    if strip_control_chars(raw_text) != raw_text:
        logger.error("Skatteetaten %s answered with invalid organisation identifier", label)
        raise SkatteetatenMvaLookupError(
            f"Svaret fra Skatteetatens {label} tilhører et annet organisasjonsnummer.",
            status_code=502,
        )
    raw_cleaned = raw_text.strip()
    if not raw_cleaned:
        return
    if len(raw_cleaned) > 32:
        logger.error("Skatteetaten %s answered with invalid organisation identifier", label)
        raise SkatteetatenMvaLookupError(
            f"Svaret fra Skatteetatens {label} tilhører et annet organisasjonsnummer.",
            status_code=502,
        )
    digits = "".join(ch for ch in raw_cleaned if ch.isascii() and ch.isdigit())
    if not digits or digits != expected_orgnr:
        logger.error("Skatteetaten %s answered for a different organisation", label)
        raise SkatteetatenMvaLookupError(
            f"Svaret fra Skatteetatens {label} tilhører et annet organisasjonsnummer.",
            status_code=502,
        )


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if len(cleaned) <= 18 and cleaned.isascii() and cleaned.isdigit():
            return int(cleaned)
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
    low = text.lower().replace("å", "aa").replace("_", "").replace("-", "").replace(" ", "")
    if "halvaar" in low or "seksmaaned" in low or "6m" in low:
        return "seksMaaneder"
    if "halvmaaned" in low:
        return "halvMaaned"
    if "tremaaned" in low or "kvartal" in low or "3m" in low:
        return "treMaaneder"
    if "tomaaned" in low or "2m" in low:
        return "toMaaneder"
    if "maaned" in low or "1m" in low:
        return "maaned"
    if "aar" in low:
        return "aar"
    return text


def _normalize_term_status(raw_status: Any, *, deadline: date | None, today: date) -> str:
    text = (_clean_text(raw_status, max_len=64) or "").lower()
    compact = re.sub(r"[\s_-]+", "", text)
    if any(token in compact for token in ("fritatt", "unntatt", "ikkepliktig", "exempt")):
        return "fritatt"
    if any(token in compact for token in ("forfalt", "overdue", "purret", "mangler")):
        return "forfalt"
    if any(
        token in compact
        for token in (
            "ikkelevert",
            "ikkemottatt",
            "ikkeinnlevert",
            "ikkegodkjent",
            "ikkefastsatt",
            "notsubmitted",
            "notdelivered",
            "notreceived",
            "unsubmitted",
        )
    ) or compact.startswith(("ikke", "not", "un")):
        return "forfalt" if deadline is not None and deadline < today else "ikke_levert"
    if any(
        token in compact
        for token in ("levert", "mottatt", "innlevert", "godkjent", "fastsatt", "submitted")
    ):
        return "levert"
    if deadline is not None and deadline < today:
        return "forfalt"
    return "ikke_levert"


def _parse_error(response: httpx.Response, label: str) -> SkatteetatenMvaLookupError:
    default = f"Skatteetaten {label} svarte HTTP {response.status_code}."
    parsed = parse_error_payload(response, default_message=default)
    safe_corr = scrub_fnr_text(parsed.correlation_id, limit=64) if parsed.correlation_id else None
    return SkatteetatenMvaLookupError(
        default,
        status_code=response.status_code,
        code=safe_error_code(parsed.code),
        correlation_id=safe_corr,
    )


__all__ = [
    "MELDING_SCOPE",
    "REGISTER_SCOPE",
    "STATUS_SCOPE",
    "_HTTP_TIMEOUT",
    "_MELDING_BASE_PATH",
    "_ORE",
    "_ORGNR_RE",
    "_PERIOD_NAME_TO_INDEX",
    "_REGISTER_BASE_PATH",
    "_STATUS_BASE_PATH",
    "_TERMIN_RE",
    "_YEAR_RE",
    "_ZERO",
    "FiledMvaLine",
    "FiledMvaReturn",
    "MvaRegisterStatus",
    "MvaSubmissionStatusOverview",
    "MvaTermSubmissionStatus",
    "SkatteetatenMvaLookupError",
    "SkatteetatenMvaLookupNotConfiguredError",
    "_clean_text",
    "_client",
    "_first_present",
    "_has_maskinporten_scope",
    "_normalize_category",
    "_normalize_period_type",
    "_normalize_term_status",
    "_parse_date",
    "_parse_datetime",
    "_parse_error",
    "_parse_int",
    "_parse_json_decimal",
    "_pkg_client",
    "_validate_orgnr",
    "_verify_response_orgnr",
    "is_maskinporten_configured",
    "is_melding_fetch_configured",
    "is_register_configured",
    "is_status_configured",
    "logger",
    "melding_base_url",
    "register_base_url",
    "status_base_url",
]
