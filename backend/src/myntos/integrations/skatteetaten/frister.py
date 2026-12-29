"""Skatteetaten Frister API HTTP client (rettighetspakke ``regnskapssystem``).

Fetches a company's own tax and VAT deadlines from Skatteetaten using
Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resource
``ske-frister``). Follows version 1.0.0 of the published spec:
``skatteetaten.github.io/api-dokumentasjon/api/frister``.

The API has its own host and two endpoints under
``/{rettighetspakke}/{virksomhet}/``: ``kommende`` (deadlines in a period) and
``forfalte`` (deadlines that have passed, without dates to ask for). Both
answer with one list per source, ``skatt`` and ``merverdiavgift``, and each
source has its own status. A source that failed is not a source without
deadlines, so it is named in :attr:`FristerSvar.mangler`.

An answer is only empty when Skatteetaten says so: a readable HTTP 200 without
deadlines, or HTTP 404 with the code :data:`NOTHING_FOUND_CODE`. Any other 404
is an error (an unknown address, for one).

A deadline holds a title, a description, a type and a date, and nothing else:
no year, no term, no delivered status and no earlier date. What Myntos makes
of the four is decided in :mod:`myntos.domain.frister.skatteetaten_overlay`.

Conditions stated by Skatteetaten for the ``regnskapssystem`` package:
- The vendor must be integrated with at least one reporting API (Myntos has
  MVA-melding, skattemelding, and RF-1086).
- The company must have filed at least once through Myntos.
- The returned data is shown solely to that company.

Neither upstream bodies nor upstream error texts are logged.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import scrub_fnr_text
from myntos.integrations.skatteetaten._common import (
    ParsedErrorPayload,
    ResponseTooLargeError,
    parse_error_payload,
    parse_json_decimal,
    resolve_dedicated_base_url,
    safe_correlation_id,
    safe_error_code,
    send_bounded_request,
)
from myntos.integrations.skatteetaten._common import clean_text as _clean_text
from myntos.integrations.skatteetaten._common import parse_iso_date as _parse_date

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:frister"
RETTIGHETSPAKKE = "regnskapssystem"
PROD_BASE_URL = "https://frister.api.skatteetaten.no/v1"
TEST_BASE_URL = "https://frister.api.skatteetaten-test.no/v1"
_HOST_MARKER = "frister."
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_MAX_FRISTER_RESPONSE_BYTES = 5 * 1024 * 1024

# The only 404 that means «no deadlines registered for this company».
NOTHING_FOUND_CODE = "FRI-007"

# The spec sets no upper limit. Myntos never asks for more than its own window.
MAX_RANGE_DAYS = 366

_ORGNR_RE = re.compile(r"^[0-9]{9}$")

Aktivitetstype = Literal[
    "betalingskrav", "rapporteringskrav", "dokumentasjonskrav", "registreringskrav", "ukjent"
]
FristOmraade = Literal["skatt", "merverdiavgift", "ukjent"]
#: What is missing from an answer: one source, or the whole list of passed deadlines.
FristMangel = Literal["skatt", "merverdiavgift", "ukjent", "forfalte"]

_AKTIVITETSTYPER: dict[str, Aktivitetstype] = {
    "betalingskrav": "betalingskrav",
    "rapporteringskrav": "rapporteringskrav",
    "dokumentasjonskrav": "dokumentasjonskrav",
    "registreringskrav": "registreringskrav",
}


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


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
    """One deadline as Skatteetaten states it."""

    omraade: FristOmraade
    aktivitetstype: Aktivitetstype
    fristdato: date
    tittel: str | None = None
    beskrivelse: str | None = None
    #: From the list of passed deadlines, which says nothing about whether it was met.
    forfalt: bool = False


@dataclass(frozen=True)
class FristerSvar:
    """The deadlines, and what is missing from them."""

    frister: tuple[SkatteetatenFrist, ...] = ()
    mangler: tuple[FristMangel, ...] = ()


def is_configured(settings: Settings | None = None) -> bool:
    """Whether a Skatteetaten Frister API base URL is configured."""
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_frister_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Frister API base URL (production or test)."""
    cfg = settings or get_settings()
    resolved = resolve_dedicated_base_url(
        explicit_override=cfg.skatteetaten_frister_api_base_url,
        general_api_url=cfg.skatteetaten_api_base_url,
        host_marker=_HOST_MARKER,
        prod_url=PROD_BASE_URL,
        test_url=TEST_BASE_URL,
    )
    if resolved is None:
        raise SkatteetatenFristerNotConfiguredError(
            "Skatteetaten Frister API er ikke konfigurert på denne installasjonen."
        )
    return resolved


# --- Reading answers ----------------------------------------------------------------


def _unreadable() -> SkatteetatenFristerError:
    return SkatteetatenFristerError("Uventet svar fra Skatteetatens Frister API.")


def _omraade(value: Any) -> FristOmraade:
    name = value.strip().lower() if isinstance(value, str) else ""
    if name == "skatt":
        return "skatt"
    return "merverdiavgift" if name == "merverdiavgift" else "ukjent"


def _read_frist(raw: Any, *, omraade: FristOmraade, forfalt: bool) -> SkatteetatenFrist | None:
    if not isinstance(raw, dict):
        return None
    fristdato = _parse_date(raw.get("frist"))
    if fristdato is None:
        return None
    raw_type = raw.get("aktivitetstype")
    return SkatteetatenFrist(
        omraade=omraade,
        aktivitetstype=_AKTIVITETSTYPER.get(raw_type.strip().lower(), "ukjent")
        if isinstance(raw_type, str)
        else "ukjent",
        fristdato=fristdato,
        tittel=_clean_text(raw.get("tittel")),
        beskrivelse=_clean_text(raw.get("aktivitetsbeskrivelse"), max_len=400),
        forfalt=forfalt,
    )


def _unique(items: Iterable[FristMangel]) -> tuple[FristMangel, ...]:
    return tuple(dict.fromkeys(items))


def parse_frister_response(payload: Any, *, orgnr: str, forfalt: bool = False) -> FristerSvar:
    """Read a ``Frister`` body from either endpoint.

    ``kilder`` is required by the spec. JSON without it is not an answer about
    deadlines, and must not be read as «no deadlines».
    """
    sources = payload.get("kilder") if isinstance(payload, dict) else None
    if not isinstance(sources, list):
        logger.error("Skatteetaten Frister API returned an unexpected JSON shape")
        raise _unreadable()
    company = payload.get("virksomhet")
    if company is not None and str(company).strip() != orgnr:
        logger.error("Skatteetaten Frister API answered for another organisation")
        raise _unreadable()

    frister: list[SkatteetatenFrist] = []
    missing: list[FristMangel] = []
    for source in sources:
        if not isinstance(source, dict):
            missing.append("ukjent")
            continue
        omraade = _omraade(source.get("kilde"))
        status = source.get("status")
        rows = source.get("frister")
        # The status is OK or Feilet. Only OK is taken as a complete list.
        if not isinstance(status, str) or status.strip().upper() != "OK":
            missing.append(omraade)
        if not isinstance(rows, list):
            missing.append(omraade)
            continue
        for raw in rows:
            frist = _read_frist(raw, omraade=omraade, forfalt=forfalt)
            if frist is None:
                missing.append(omraade)
            else:
                frister.append(frist)
    return FristerSvar(frister=tuple(frister), mangler=_unique(missing))


# --- HTTP ---------------------------------------------------------------------------


def _error_from(
    response: httpx.Response,
    *,
    endpoint: str,
    parsed: ParsedErrorPayload | None = None,
    code: str | None = None,
) -> SkatteetatenFristerError:
    message = f"Skatteetaten Frister API svarte HTTP {response.status_code}."
    err_payload = parsed or parse_error_payload(response, default_message=message)
    err_code = code if parsed is not None else safe_error_code(err_payload.code)
    corr_id = safe_correlation_id(err_payload.correlation_id)
    detail_keys = ",".join(err_payload.detail_keys) if err_payload.detail_keys else "-"
    logger.log(
        logging.WARNING if response.status_code in (401, 403) else logging.ERROR,
        "Skatteetaten Frister API (%s) answered HTTP %d, code %s "
        "(correlation_id=%s, detail_keys=%s)",
        endpoint,
        response.status_code,
        err_code,
        corr_id or "-",
        detail_keys,
    )
    safe_corr = (
        scrub_fnr_text(err_payload.correlation_id, limit=64) if err_payload.correlation_id else None
    )
    return SkatteetatenFristerError(
        message,
        status_code=response.status_code,
        code=err_code,
        correlation_id=safe_corr,
    )


async def _get(
    token: str,
    *,
    orgnr: str,
    endpoint: str,
    params: dict[str, str] | None = None,
    settings: Settings | None = None,
) -> FristerSvar:
    if not _ORGNR_RE.fullmatch(orgnr):
        raise SkatteetatenFristerError("Frister krever 9-sifret organisasjonsnummer.")
    url = f"{base_url(settings)}/{RETTIGHETSPAKKE}/{orgnr}/{endpoint}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        async with _client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                params=params,
                headers=headers,
                max_bytes=_MAX_FRISTER_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.error(
            "Skatteetaten Frister API (%s) response exceeded %d bytes", endpoint, err.max_bytes
        )
        raise SkatteetatenFristerError(
            "Svaret fra Skatteetatens Frister API var for stort.", status_code=502
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten Frister API (%s) request failed: %s", endpoint, type(err).__name__
        )
        raise SkatteetatenFristerError("Klarte ikke å nå Skatteetatens Frister API.") from err

    if response.status_code != httpx.codes.OK:
        parsed = parse_error_payload(
            response,
            default_message=f"Skatteetaten Frister API svarte HTTP {response.status_code}.",
        )
        code = safe_error_code(parsed.code)
        # HTTP 404 FRI-007 is Skatteetaten's normal "no deadlines" answer, not an error.
        if response.status_code == httpx.codes.NOT_FOUND and code == NOTHING_FOUND_CODE:
            return FristerSvar()
        raise _error_from(response, endpoint=endpoint, parsed=parsed, code=code)
    try:
        body: Any = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        logger.error("Skatteetaten Frister API (%s) returned unreadable JSON", endpoint)
        raise _unreadable() from err
    return parse_frister_response(body, orgnr=orgnr, forfalt=endpoint == "forfalte")


async def fetch_kommende(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> FristerSvar:
    """GET ``/regnskapssystem/{orgnr}/kommende``: deadlines from ``from_date`` to ``to_date``."""
    if from_date > to_date or (to_date - from_date).days > MAX_RANGE_DAYS:
        raise ValueError("deadlines are fetched for at most one year per lookup")
    return await _get(
        token,
        orgnr=orgnr,
        endpoint="kommende",
        params={"fraOgMed": from_date.isoformat(), "tilOgMed": to_date.isoformat()},
        settings=settings,
    )


async def fetch_forfalte(
    token: str, *, orgnr: str, settings: Settings | None = None
) -> FristerSvar:
    """GET ``/regnskapssystem/{orgnr}/forfalte``: deadlines that have passed."""
    return await _get(token, orgnr=orgnr, endpoint="forfalte", settings=settings)


async def fetch_frister(
    token: str,
    *,
    orgnr: str,
    from_date: date,
    to_date: date,
    settings: Settings | None = None,
) -> FristerSvar:
    """Coming and passed deadlines together.

    The coming ones are what the page is for, so a failure there raises
    :class:`SkatteetatenFristerError`. When only the passed ones fail, the
    answer says that ``forfalte`` is missing.
    """
    kommende = await fetch_kommende(
        token, orgnr=orgnr, from_date=from_date, to_date=to_date, settings=settings
    )
    try:
        forfalte = await fetch_forfalte(token, orgnr=orgnr, settings=settings)
    except SkatteetatenFristerError:
        return FristerSvar(
            frister=kommende.frister, mangler=_unique((*kommende.mangler, "forfalte"))
        )
    return FristerSvar(
        frister=(*kommende.frister, *forfalte.frister),
        mangler=_unique((*kommende.mangler, *forfalte.mangler)),
    )
