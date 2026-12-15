"""NAV Foreldrepenger & Svangerskapspenger LPS HTTP client (``nav:inntektsmelding/foreldrepenger``).

Covers NAV's Foreldrepenger Inntektsmelding LPS API (production
``https://foreldrepenger-inntektsmelding-api.nav.no``, test
``https://foreldrepenger-inntektsmelding-api.ekstern.dev.nav.no``):

- ``POST /v1/forespoersel/forespoersler``: fetch inntektsmelding requests
- ``GET /v1/inntekt/{forespoerselId}``: fetch 3-month A-inntekt comparison
- ``POST /v1/inntektsmelding/send-inn``: submit an inntektsmelding (``200 OK``)
- ``GET /v1/inntektsmelding/hent/{inntektsmeldingId}``: poll status / details

Auth: raw Maskinporten systembruker JWT in ``Authorization: Bearer <token>``.
Zero PII is ever logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn import systemregister
from myntos.integrations.nav.errors import (
    NavAinntektResponse,
    NavLpsError,
    auth_headers,
    avsender_payload,
    clean_str,
    encode_json_body,
    naturalytelse_to_pascal,
    new_correlation_id,
    parse_ainntekt_payload,
    parse_decimal,
    parse_iso_date,
    parse_iso_datetime,
    parse_json_decimal,
    raise_for_nav_error,
    redact_fnr_like,
    validate_nav_uuid,
    wire_amount,
)

logger = logging.getLogger(__name__)

SCOPE = "nav:inntektsmelding/foreldrepenger"
RESOURCE = systemregister.NAV_FORELDREPENGER_INNTEKTSMELDING_RESOURCE

_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_API_NAME = "foreldrepenger"

_YTELSE_TO_NAV: dict[str, str] = {
    "foreldrepenger": "FORELDREPENGER",
    "svangerskapspenger": "SVANGERSKAPSPENGER",
}

_NAV_TO_YTELSE: dict[str, str] = {
    "FORELDREPENGER": "foreldrepenger",
    "SVANGERSKAPSPENGER": "svangerskapspenger",
}


def _client() -> httpx.AsyncClient:
    """HTTP client seam for ``httpx.MockTransport`` unit tests."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


def base_url(settings: Settings | None = None) -> str:
    """Resolved NAV Foreldrepenger LPS base URL (production or ekstern.dev.nav.no)."""
    cfg = settings or get_settings()
    return cfg.resolved_nav_foreldrepenger_base_url


def to_nav_ytelse(myntos_ytelse: str) -> str:
    """Map Myntos ``ytelse`` slug to NAV Foreldrepenger enum value."""
    return _YTELSE_TO_NAV.get(myntos_ytelse.lower(), "FORELDREPENGER")


def from_nav_ytelse(nav_ytelse: str | None) -> str:
    """Map NAV Foreldrepenger enum value to Myntos ``InntektsmeldingYtelse`` slug."""
    if not nav_ytelse:
        return "foreldrepenger"
    return _NAV_TO_YTELSE.get(nav_ytelse.strip().upper(), "foreldrepenger")


@dataclass(frozen=True)
class ForeldrepengerForespoersel:
    """Parsed request returned by ``POST /v1/forespoersel/forespoersler``."""

    forespoersel_id: str
    loepenr: int | None
    orgnr: str
    soeker_fnr: str | None
    status: str
    ytelse_raw: str
    ytelse: str
    startdato: date | None
    nav_inntektsmelding_id: str | None
    created_at: datetime | None


@dataclass(frozen=True)
class ForeldrepengerInntektsmeldingResult:
    """Response from ``POST /v1/inntektsmelding/send-inn``."""

    inntektsmelding_id: str
    status: str
    feilkode: str | None = None
    feilmelding: str | None = None


@dataclass(frozen=True)
class ForeldrepengerInntektsmeldingStatus:
    """Status snapshot returned by ``GET /v1/inntektsmelding/hent/{inntektsmeldingId}``."""

    inntektsmelding_id: str
    status: str
    feilkode: str | None = None
    feilmelding: str | None = None


def _extract_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


async def fetch_forespoersler(
    token: str,
    *,
    orgnr: str,
    soeker_fnr: str | None = None,
    forespoersel_id: str | None = None,
    status: str | None = None,
    ytelse_type: str | None = None,
    fom: date | None = None,
    tom: date | None = None,
    fra_loepenr: int | None = None,
    settings: Settings | None = None,
) -> tuple[ForeldrepengerForespoersel, ...]:
    """POST ``/v1/forespoersel/forespoersler`` for foreldrepenger / svangerskapspenger."""
    correlation_id = new_correlation_id()
    url = f"{base_url(settings)}/v1/forespoersel/forespoersler"
    body: dict[str, Any] = {"orgnr": orgnr}
    if soeker_fnr:
        body["soekerFnr"] = soeker_fnr
    if forespoersel_id:
        body["forespoerselId"] = validate_nav_uuid(forespoersel_id, label="forespoerselId")
    if status:
        body["status"] = status
    if ytelse_type:
        body["ytelseType"] = ytelse_type
    if fom is not None:
        body["fom"] = fom.isoformat()
    if tom is not None:
        body["tom"] = tom.isoformat()
    if fra_loepenr is not None:
        body["fraLoepenr"] = fra_loepenr

    try:
        async with _client() as http:
            response = await http.post(
                url,
                content=encode_json_body(body),
                headers=auth_headers(
                    token, correlation_id=correlation_id, content_type="application/json"
                ),
            )
    except httpx.HTTPError as err:
        logger.error(
            "NAV %s fetch_forespoersler network error: %s (correlation_id=%s)",
            _API_NAME,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (foreldrepenger).",
            correlation_id=correlation_id,
        ) from err

    if response.status_code >= 400:
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="fetch_forespoersler",
            correlation_id=correlation_id,
        )

    payload = parse_json_decimal(response, api_name=_API_NAME, correlation_id=correlation_id)
    if not isinstance(payload, list):
        logger.error(
            "NAV %s fetch_forespoersler returned non-list JSON (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved henting av forespørsler (foreldrepenger).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        )

    results: list[ForeldrepengerForespoersel] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        f_id = clean_str(raw.get("forespoerselId") or raw.get("id"), max_len=64)
        if not f_id:
            continue
        raw_fnr = raw.get("soekerFnr") or raw.get("fnr") or raw.get("brukerFnr")
        fnr_val = (
            raw_fnr.strip()
            if isinstance(raw_fnr, str) and len(raw_fnr.strip()) == 11 and raw_fnr.strip().isdigit()
            else None
        )
        ytelse_raw = clean_str(raw.get("ytelseType") or raw.get("ytelse"), max_len=48) or (
            "FORELDREPENGER"
        )
        startdato = parse_iso_date(
            raw.get("startdato") or raw.get("foersteUttaksdato") or raw.get("fom")
        )
        results.append(
            ForeldrepengerForespoersel(
                forespoersel_id=f_id,
                loepenr=_extract_int(raw.get("loepenr")),
                orgnr=clean_str(raw.get("orgnr"), max_len=9) or orgnr,
                soeker_fnr=fnr_val,
                status=clean_str(raw.get("status"), max_len=32) or "UNDER_BEHANDLING",
                ytelse_raw=ytelse_raw,
                ytelse=from_nav_ytelse(ytelse_raw),
                startdato=startdato,
                nav_inntektsmelding_id=clean_str(raw.get("inntektsmeldingId"), max_len=64),
                created_at=parse_iso_datetime(
                    raw.get("opprettetTidspunkt") or raw.get("opprettet")
                ),
            )
        )
    return tuple(results)


async def fetch_inntekt(
    token: str,
    *,
    forespoersel_id: str,
    settings: Settings | None = None,
) -> NavAinntektResponse:
    """GET ``/v1/inntekt/{forespoerselId}`` for foreldrepenger / svangerskapspenger."""
    safe_uuid = validate_nav_uuid(forespoersel_id, label="forespoerselId")
    correlation_id = new_correlation_id()
    url = f"{base_url(settings)}/v1/inntekt/{safe_uuid}"

    try:
        async with _client() as http:
            response = await http.get(
                url,
                headers=auth_headers(token, correlation_id=correlation_id),
            )
    except httpx.HTTPError as err:
        logger.error(
            "NAV %s fetch_inntekt network error: %s (correlation_id=%s)",
            _API_NAME,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Klarte ikke å hente A-inntekt-grunnlag fra NAV (foreldrepenger).",
            correlation_id=correlation_id,
        ) from err

    if response.status_code >= 400:
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="fetch_inntekt",
            correlation_id=correlation_id,
        )

    payload = parse_json_decimal(response, api_name=_API_NAME, correlation_id=correlation_id)
    return parse_ainntekt_payload(payload, api_name=_API_NAME, correlation_id=correlation_id)


def build_inntektsmelding_payload(
    *,
    forespoersel_id: str,
    soeker_fnr: str,
    startdato: date,
    ytelse: str,
    monthly_income: Decimal,
    contact_name: str,
    contact_phone: str,
    endring_aarsaker: list[dict[str, Any]] | None = None,
    employer_requests_refund: bool = True,
    refund_amount_monthly: Decimal | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the exact ``POST /v1/inntektsmelding/send-inn`` JSON body for Foreldrepenger."""
    cleaned_aarsaker: list[dict[str, Any]] = []
    for item in endring_aarsaker or []:
        entry: dict[str, Any] = {"aarsak": str(item["aarsak"])}
        for src_key, dst_key in (
            ("fom", "fom"),
            ("tom", "tom"),
            ("gjelderFra", "gjelderFra"),
            ("gjelder_fra", "gjelderFra"),
        ):
            if item.get(src_key) and dst_key not in entry:
                entry[dst_key] = str(item[src_key])
        cleaned_aarsaker.append(entry)

    refusjon_block: dict[str, Any] | None = None
    if employer_requests_refund and refund_amount_monthly is not None:
        cleaned_ref_changes: list[dict[str, Any]] = []
        for ch in refusjon_endringer or []:
            amt = parse_decimal(
                ch.get("beloepPerMaaned") or ch.get("beloep_per_maaned") or ch.get("beloep")
            )
            start_str = ch.get("startdato") or ch.get("fom")
            if amt is not None and start_str:
                cleaned_ref_changes.append(
                    {
                        "beloepPerMaaned": wire_amount(amt),
                        "startdato": str(start_str),
                    }
                )
        refusjon_block = {
            "beloepPerMaaned": wire_amount(refund_amount_monthly),
            "endringer": cleaned_ref_changes,
        }

    nat_list: list[dict[str, Any]] = []
    for nat in naturalytelser or []:
        nat_type = naturalytelse_to_pascal(str(nat.get("naturalytelse") or "Annet"))
        amt = parse_decimal(
            nat.get("beloepPerMaaned") or nat.get("beloep_per_maaned") or nat.get("verdiBeloep")
        )
        bortfaller_fra = (
            nat.get("bortfallerFra") or nat.get("bortfaller_fra") or nat.get("sluttdato")
        )
        bortfaller_til = nat.get("bortfallerTil") or nat.get("bortfaller_til")
        if amt is not None and bortfaller_fra:
            nat_entry: dict[str, Any] = {
                "naturalytelse": nat_type,
                "beloepPerMaaned": wire_amount(amt),
                "bortfallerFra": str(bortfaller_fra),
            }
            if bortfaller_til:
                nat_entry["bortfallerTil"] = str(bortfaller_til)
            nat_list.append(nat_entry)

    return {
        "forespoerselId": validate_nav_uuid(forespoersel_id, label="forespoerselId"),
        "soekerFnr": soeker_fnr,
        "startdato": startdato.isoformat(),
        "ytelse": to_nav_ytelse(ytelse),
        "inntekt": {
            "beloepPerMaaned": wire_amount(monthly_income),
            "endringAarsaker": cleaned_aarsaker,
        },
        "refusjon": refusjon_block,
        "naturalytelser": nat_list,
        "kontaktinformasjon": {
            "arbeidsgiverNavn": contact_name,
            "arbeidsgiverTlf": contact_phone,
        },
        "avsender": avsender_payload(),
    }


async def submit_inntektsmelding(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> ForeldrepengerInntektsmeldingResult:
    """POST ``/v1/inntektsmelding/send-inn`` for foreldrepenger / svangerskapspenger."""
    correlation_id = new_correlation_id()
    url = f"{base_url(settings)}/v1/inntektsmelding/send-inn"

    try:
        async with _client() as http:
            response = await http.post(
                url,
                content=encode_json_body(payload),
                headers=auth_headers(
                    token, correlation_id=correlation_id, content_type="application/json"
                ),
            )
    except httpx.HTTPError as err:
        logger.error(
            "NAV %s submit_inntektsmelding network error: %s (correlation_id=%s)",
            _API_NAME,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Klarte ikke å sende inntektsmelding til NAV (foreldrepenger).",
            correlation_id=correlation_id,
        ) from err

    if response.status_code >= 400:
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="submit_inntektsmelding",
            correlation_id=correlation_id,
        )

    data = parse_json_decimal(response, api_name=_API_NAME, correlation_id=correlation_id)
    if isinstance(data, str) and data.strip():
        return ForeldrepengerInntektsmeldingResult(
            inntektsmelding_id=data.strip()[:64],
            status="MOTTATT",
        )
    if not isinstance(data, dict):
        logger.error(
            "NAV %s submit_inntektsmelding returned unexpected JSON shape (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved innsending av inntektsmelding (foreldrepenger).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        )

    im_id = clean_str(data.get("inntektsmeldingId") or data.get("id"), max_len=64)
    if not im_id:
        logger.error(
            "NAV %s submit_inntektsmelding missing inntektsmeldingId (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "NAV returnerte ingen inntektsmeldings-ID (foreldrepenger).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        )

    nav_status = clean_str(data.get("status"), max_len=32) or "MOTTATT"
    feilkode = clean_str(data.get("feilkode"), max_len=64)
    raw_msg = clean_str(data.get("feilmelding") or data.get("melding"), max_len=400)
    return ForeldrepengerInntektsmeldingResult(
        inntektsmelding_id=im_id,
        status=nav_status,
        feilkode=feilkode,
        feilmelding=redact_fnr_like(raw_msg) if raw_msg else None,
    )


async def get_inntektsmelding(
    token: str,
    *,
    inntektsmelding_id: str,
    settings: Settings | None = None,
) -> ForeldrepengerInntektsmeldingStatus:
    """GET ``/v1/inntektsmelding/hent/{inntektsmeldingId}``."""
    safe_uuid = validate_nav_uuid(inntektsmelding_id, label="inntektsmeldingId")
    correlation_id = new_correlation_id()
    url = f"{base_url(settings)}/v1/inntektsmelding/hent/{safe_uuid}"

    try:
        async with _client() as http:
            response = await http.get(
                url,
                headers=auth_headers(token, correlation_id=correlation_id),
            )
    except httpx.HTTPError as err:
        logger.error(
            "NAV %s get_inntektsmelding network error: %s (correlation_id=%s)",
            _API_NAME,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Klarte ikke å hente status for inntektsmelding fra NAV (foreldrepenger).",
            correlation_id=correlation_id,
        ) from err

    if response.status_code >= 400:
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="get_inntektsmelding",
            correlation_id=correlation_id,
        )

    data = parse_json_decimal(response, api_name=_API_NAME, correlation_id=correlation_id)
    if not isinstance(data, dict):
        logger.error(
            "NAV %s get_inntektsmelding returned non-object JSON (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved statussjekk (foreldrepenger).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        )

    status_val = clean_str(data.get("status"), max_len=32) or "GODKJENT"
    feilkode = clean_str(data.get("feilkode"), max_len=64)
    raw_msg = clean_str(data.get("feilmelding") or data.get("melding"), max_len=400)
    return ForeldrepengerInntektsmeldingStatus(
        inntektsmelding_id=clean_str(data.get("inntektsmeldingId"), max_len=64) or safe_uuid,
        status=status_val,
        feilkode=feilkode,
        feilmelding=redact_fnr_like(raw_msg) if raw_msg else None,
    )
