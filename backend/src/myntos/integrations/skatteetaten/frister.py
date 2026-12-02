"""Skatteetaten Frister API HTTP client (rettighetspakke ``regnskapssystem``).

Fetches a company's official tax and VAT deadlines from Skatteetaten using
Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resource
``ske-frister``).

Official documentation: ``skatteetaten.github.io/api-dokumentasjon/api/frister``
(SwaggerHub ``skatteetaten/frister-api``).

Conditions stated by Skatteetaten for the ``regnskapssystem`` package:
- The vendor must be integrated with at least one reporting API (Myntos has
  MVA-melding, skattemelding, and RF-1086).
- The company must have filed at least once through Myntos.
- The returned data is shown solely to that company.

Neither raw upstream payloads nor personal identifiers are logged.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn import systemregister

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:frister"
RESOURCE = systemregister.FRISTER_RESOURCE
RETTIGHETSPAKKE = "regnskapssystem"
_BASE_PATH = "/api/frister/v1"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)

_TERMIN_RE = re.compile(r"(?:^|[^0-9])(?:t|termin\s*)?([1-6])(?:$|[^0-9])", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


class SkatteetatenFristerError(Exception):
    """Skatteetaten refused or could not answer a Frister API request."""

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


class SkatteetatenFristerNotConfiguredError(SkatteetatenFristerError):
    """Neither ``SKATTEETATEN_FRISTER_API_BASE_URL`` nor ``SKATTEETATEN_API_BASE_URL`` is set."""


@dataclass(frozen=True)
class SkatteetatenFrist:
    """One company-specific deadline returned by Skatteetaten's Frister API."""

    fristtype: str
    fristdato: date
    opprinnelig_fristdato: date | None = None
    tittel: str | None = None
    aar: int | None = None
    termin: int | None = None
    periode_kode: str | None = None
    naering: str | None = None
    utsatt: bool = False
    status: str | None = None
    referanse: str | None = None


def is_configured(settings: Settings | None = None) -> bool:
    """Whether a Skatteetaten Frister API base URL is configured."""
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_frister_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Frister API base URL."""
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_frister_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenFristerNotConfiguredError(
            "Skatteetaten Frister API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_BASE_PATH}"


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
    return None


def _extract_year(raw: dict[str, Any], period: dict[str, Any]) -> int | None:
    for candidate in (
        raw.get("inntektsaar"),
        raw.get("skattleggingsaar"),
        raw.get("aar"),
        period.get("aar"),
        period.get("inntektsaar"),
        period.get("skattleggingsaar"),
    ):
        year = _parse_int(candidate)
        if year is not None and 2000 <= year <= 2100:
            return year
    for text_candidate in (
        raw.get("periode"),
        period.get("periode"),
        period.get("fom"),
        raw.get("periodeFom"),
        raw.get("tittel"),
        raw.get("beskrivelse"),
    ):
        if isinstance(text_candidate, str):
            match = _YEAR_RE.search(text_candidate)
            if match is not None:
                return int(match.group(1))
    return None


def _extract_termin(raw: dict[str, Any], period: dict[str, Any]) -> tuple[int | None, str | None]:
    periode_kode: str | None = None
    for candidate in (
        raw.get("termin"),
        period.get("termin"),
        period.get("skattleggingsperiode"),
        period.get("kode"),
        raw.get("periodeKode"),
        raw.get("skattleggingsperiode"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            periode_kode = periode_kode or candidate.strip()
        num = _parse_int(candidate)
        if num is not None and 1 <= num <= 6:
            return num, periode_kode or str(num)

    if periode_kode is not None:
        upper = periode_kode.upper()
        if "AAR" in upper or "ÅR" in upper:
            return 1, periode_kode
        # Strip leading 4-digit year (e.g. "2026-T5") so we match the termin digit.
        tail = _YEAR_RE.sub("", periode_kode)
        match = _TERMIN_RE.search(tail)
        if match is not None:
            return int(match.group(1)), periode_kode
    return None, periode_kode


def _extract_naering(raw: dict[str, Any], period: dict[str, Any]) -> str | None:
    for candidate in (
        raw.get("naering"),
        raw.get("meldingskategori"),
        raw.get("kategori"),
        period.get("naering"),
    ):
        if not isinstance(candidate, str):
            continue
        low = candidate.strip().lower()
        if "prim" in low or "jordbruk" in low or "skogbruk" in low or "fiske" in low:
            return "primaernaering"
        if "alminnelig" in low or "ordin" in low:
            return "alminnelig"
    return None


def _parse_error(response: httpx.Response) -> SkatteetatenFristerError:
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
    return SkatteetatenFristerError(
        f"Skatteetaten Frister API svarte HTTP {response.status_code}.",
        status_code=response.status_code,
        code=code,
        correlation_id=correlation_id,
    )


def _clean_text(value: Any, *, max_len: int = 240) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _parse_item(raw: Any) -> SkatteetatenFrist | None:
    if not isinstance(raw, dict):
        return None
    fristdato = (
        _parse_date(raw.get("fristdato"))
        or _parse_date(raw.get("gjeldendeFristdato"))
        or _parse_date(raw.get("frist"))
        or _parse_date(raw.get("dato"))
    )
    if fristdato is None:
        return None

    opprinnelig = _parse_date(raw.get("opprinneligFristdato")) or _parse_date(
        raw.get("ordinaerFristdato")
    )
    raw_type = (
        raw.get("fristtype")
        or raw.get("oppgavetype")
        or raw.get("type")
        or raw.get("ordning")
        or "ukjent"
    )
    fristtype = str(raw_type).strip() or "ukjent"

    period_obj = raw.get("skattleggingsperiode")
    period = period_obj if isinstance(period_obj, dict) else {}
    if not period and isinstance(raw.get("periode"), dict):
        period = raw["periode"]

    aar = _extract_year(raw, period)
    termin, periode_kode = _extract_termin(raw, period)
    naering = _extract_naering(raw, period)

    tittel = (
        _clean_text(raw.get("tittel"))
        or _clean_text(raw.get("navn"))
        or _clean_text(raw.get("beskrivelse"))
    )
    status_text = _clean_text(raw.get("status"), max_len=64)
    referanse = _clean_text(raw.get("referanse") or raw.get("id"), max_len=128)
    utsatt = bool(
        raw.get("utsatt")
        or raw.get("erUtsatt")
        or raw.get("utsettelse")
        or (opprinnelig is not None and opprinnelig != fristdato)
    )
    return SkatteetatenFrist(
        fristtype=fristtype,
        fristdato=fristdato,
        opprinnelig_fristdato=opprinnelig,
        tittel=tittel,
        aar=aar,
        termin=termin,
        periode_kode=periode_kode,
        naering=naering,
        utsatt=utsatt,
        status=status_text,
        referanse=referanse,
    )


def parse_frister_response(payload: Any) -> tuple[SkatteetatenFrist, ...]:
    """Parse a Frister API JSON body into :class:`SkatteetatenFrist` items."""
    raw_items: Any
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        raw_items = (
            payload.get("frister")
            or payload.get("frist")
            or payload.get("items")
            or payload.get("data")
            or []
        )
    else:
        logger.error("Skatteetaten Frister API returned unexpected JSON shape")
        raise SkatteetatenFristerError("Uventet svar fra Skatteetatens Frister API.")

    if not isinstance(raw_items, list):
        logger.error("Skatteetaten Frister API returned non-list items")
        raise SkatteetatenFristerError("Uventet svar fra Skatteetatens Frister API.")

    parsed: list[SkatteetatenFrist] = []
    for entry in raw_items:
        item = _parse_item(entry)
        if item is not None:
            parsed.append(item)
    return tuple(parsed)


async def fetch_frister(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> tuple[SkatteetatenFrist, ...]:
    """GET ``/regnskapssystem/{orgnr}?fraDato=...&tilDato=...``.

    Returns an empty tuple on HTTP 404 (no registered deadlines for this
    company in the window). Raises :class:`SkatteetatenFristerError` on 403,
    other 4xx/5xx, malformed JSON, or network failure.
    """
    url = f"{base_url(settings)}/{RETTIGHETSPAKKE}/{orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    params = {
        "fraDato": from_date.isoformat(),
        "tilDato": to_date.isoformat(),
    }
    try:
        async with _client() as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten Frister API request failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenFristerError("Klarte ikke å nå Skatteetatens Frister API.") from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return ()
    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten Frister API answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten Frister API answered HTTP %d", response.status_code)
        raise _parse_error(response)

    try:
        body: Any = response.json()
    except ValueError as err:
        logger.error("Skatteetaten Frister API returned unreadable JSON", exc_info=err)
        raise SkatteetatenFristerError(
            "Uventet svar fra Skatteetatens Frister API.",
            status_code=response.status_code,
        ) from err

    return parse_frister_response(body)
