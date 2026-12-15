"""NAV Sykdom i familien (K9) LPS HTTP client (``nav:inntektsmelding/sif``).

Covers NAV's K9 Inntektsmelding LPS API (production
``https://k9-inntektsmelding-api.nav.no``, test
``https://k9-inntektsmelding-api.ekstern.dev.nav.no``):

- ``POST /v1/forespoersel/forespoersler``: fetch inntektsmelding requests for
  ``PLEIEPENGER_SYKT_BARN``, ``PLEIEPENGER_I_LIVETS_SLUTTFASE``,
  ``OPPLÆRINGSPENGER`` (literal Norwegian ``Æ``), and ``OMSORGSPENGER``.
- ``GET /v1/inntekt/{forespoerselId}``: fetch 3-month A-inntekt comparison.
- ``POST /v1/inntektsmelding/send-inn``: submit an inntektsmelding answering a
  forespørsel (accepts either a bare JSON UUID string or an object defensively).
- ``POST /v1/inntektsmelding/refusjonskrav-omsorgspenger/send``: self-initiated
  omsorgspenger refund claim without a prior forespørsel (preserves literal
  Norwegian ``æ`` in ``fraværHeleDagenPerioder`` and ``fraværDelerAvDager``).
- ``GET /v1/inntektsmelding/hent/{inntektsmeldingId}``: poll status / details.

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

SCOPE = "nav:inntektsmelding/sif"
RESOURCE = systemregister.NAV_SIF_INNTEKTSMELDING_RESOURCE

_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_API_NAME = "sif"

_YTELSE_TO_NAV: dict[str, str] = {
    "pleiepenger": "PLEIEPENGER_SYKT_BARN",
    "pleiepenger_livets_sluttfase": "PLEIEPENGER_I_LIVETS_SLUTTFASE",
    "opplaeringspenger": "OPPLÆRINGSPENGER",
    "omsorgspenger": "OMSORGSPENGER",
}

_NAV_TO_YTELSE: dict[str, str] = {
    "PLEIEPENGER_SYKT_BARN": "pleiepenger",
    "PLEIEPENGER_I_LIVETS_SLUTTFASE": "pleiepenger_livets_sluttfase",
    "OPPLÆRINGSPENGER": "opplaeringspenger",
    "OPPLAERINGSPENGER": "opplaeringspenger",
    "OMSORGSPENGER": "omsorgspenger",
}


def _client() -> httpx.AsyncClient:
    """HTTP client seam for ``httpx.MockTransport`` unit tests."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


def base_url(settings: Settings | None = None) -> str:
    """Resolved NAV K9 / Sykdom i familien LPS base URL (prod or test)."""
    cfg = settings or get_settings()
    return cfg.resolved_nav_sif_base_url


def to_nav_ytelse(myntos_ytelse: str) -> str:
    """Map Myntos ``ytelse`` slug to NAV K9 enum (note literal ``Æ`` in ``OPPLÆRINGSPENGER``)."""
    return _YTELSE_TO_NAV.get(myntos_ytelse.lower(), "PLEIEPENGER_SYKT_BARN")


def from_nav_ytelse(nav_ytelse: str | None) -> str:
    """Map NAV K9 enum value to Myntos ``InntektsmeldingYtelse`` slug."""
    if not nav_ytelse:
        return "pleiepenger"
    return _NAV_TO_YTELSE.get(nav_ytelse.strip().upper(), "pleiepenger")


@dataclass(frozen=True)
class SifForespoersel:
    """Parsed K9 inntektsmelding request returned by ``POST /v1/forespoersel/forespoersler``."""

    forespoersel_id: str
    loepenr: int | None
    orgnr: str
    soeker_fnr: str | None
    status: str
    ytelse_raw: str
    ytelse: str
    startdato: date | None
    etterspurte_perioder: tuple[dict[str, str], ...]
    nav_inntektsmelding_id: str | None
    created_at: datetime | None


@dataclass(frozen=True)
class SifInntektsmeldingResult:
    """Response from K9 ``send-inn`` or ``refusjonskrav-omsorgspenger/send``."""

    inntektsmelding_id: str
    status: str = "MOTTATT"
    feilkode: str | None = None
    feilmelding: str | None = None


@dataclass(frozen=True)
class SifInntektsmeldingStatus:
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


def _parse_periods(raw: Any) -> tuple[dict[str, str], ...]:
    if not isinstance(raw, list):
        return ()
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        fom = parse_iso_date(item.get("fom") or item.get("fraOgMed"))
        tom = parse_iso_date(item.get("tom") or item.get("tilOgMed"))
        if fom is not None and tom is not None:
            out.append({"fom": fom.isoformat(), "tom": tom.isoformat()})
    return tuple(out)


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
) -> tuple[SifForespoersel, ...]:
    """POST ``/v1/forespoersel/forespoersler`` on NAV K9 (sykdom i familien)."""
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
            "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (sykdom i familien).",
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
            "Uventet svar fra NAV ved henting av forespørsler (sykdom i familien).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        )

    results: list[SifForespoersel] = []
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
            "PLEIEPENGER_SYKT_BARN"
        )
        periods = _parse_periods(raw.get("etterspurtePerioder"))
        startdato = parse_iso_date(
            raw.get("startdato") or raw.get("fom") or (periods[0]["fom"] if periods else None)
        )
        results.append(
            SifForespoersel(
                forespoersel_id=f_id,
                loepenr=_extract_int(raw.get("loepenr")),
                orgnr=clean_str(raw.get("orgnr"), max_len=9) or orgnr,
                soeker_fnr=fnr_val,
                status=clean_str(raw.get("status"), max_len=32) or "UNDER_BEHANDLING",
                ytelse_raw=ytelse_raw,
                ytelse=from_nav_ytelse(ytelse_raw),
                startdato=startdato,
                etterspurte_perioder=periods,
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
    """GET ``/v1/inntekt/{forespoerselId}`` on NAV K9 (sykdom i familien)."""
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
            "Klarte ikke å hente A-inntekt-grunnlag fra NAV (sykdom i familien).",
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
    """Build the ``POST /v1/inntektsmelding/send-inn`` JSON body for NAV K9."""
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


def build_omsorgspenger_refusjon_payload(
    *,
    soeker_fnr: str,
    orgnr: str,
    startdato: date,
    refund_amount_monthly: Decimal,
    contact_name: str,
    contact_phone: str,
    har_utbetalt_pliktige_dager: bool,
    fravaer_hele_dagen_perioder: list[dict[str, Any]],
    fravaer_deler_av_dager: list[dict[str, Any]] | None = None,
    trukket_perioder: list[dict[str, Any]] | None = None,
    endring_aarsaker: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build ``POST /v1/inntektsmelding/refusjonskrav-omsorgspenger/send`` payload.

    Preserves NAV's literal Norwegian ``æ`` property names
    (``fraværHeleDagenPerioder`` and ``fraværDelerAvDager``).
    """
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

    hele_dager = [
        {"fom": str(p["fom"]), "tom": str(p["tom"])}
        for p in fravaer_hele_dagen_perioder
        if p.get("fom") and p.get("tom")
    ]
    deler_av_dager: list[dict[str, Any]] = []
    for d in fravaer_deler_av_dager or []:
        timer = parse_decimal(d.get("timer"))
        if d.get("dato") and timer is not None:
            deler_av_dager.append({"dato": str(d["dato"]), "timer": wire_amount(timer)})
    trukket = [
        {"fom": str(p["fom"]), "tom": str(p["tom"])}
        for p in (trukket_perioder or [])
        if p.get("fom") and p.get("tom")
    ]

    return {
        "soekerFnr": soeker_fnr,
        "orgnr": orgnr,
        "startdato": startdato.isoformat(),
        "refusjon": {
            "beloepPerMaaned": wire_amount(refund_amount_monthly),
            "endringAarsaker": cleaned_aarsaker,
        },
        "kontaktinformasjon": {
            "arbeidsgiverNavn": contact_name,
            "arbeidsgiverTlf": contact_phone,
        },
        "avsender": avsender_payload(),
        "omsorgspengerInfo": {
            "harUtbetaltPliktigeDager": bool(har_utbetalt_pliktige_dager),
            "fraværHeleDagenPerioder": hele_dager,
            "fraværDelerAvDager": deler_av_dager,
            "trukketPerioder": trukket,
        },
    }


def _parse_send_response(
    response: httpx.Response, *, correlation_id: str
) -> SifInntektsmeldingResult:
    """Parse K9 send response: accepts either bare JSON UUID string or JSON object."""
    data = parse_json_decimal(response, api_name=_API_NAME, correlation_id=correlation_id)
    if isinstance(data, str) and data.strip():
        return SifInntektsmeldingResult(
            inntektsmelding_id=data.strip()[:64],
            status="MOTTATT",
        )
    if isinstance(data, dict):
        im_id = clean_str(
            data.get("inntektsmeldingId") or data.get("innsendingId") or data.get("id"),
            max_len=64,
        )
        if im_id:
            nav_status = clean_str(data.get("status"), max_len=32) or "MOTTATT"
            feilkode = clean_str(data.get("feilkode"), max_len=64)
            raw_msg = clean_str(data.get("feilmelding") or data.get("melding"), max_len=400)
            return SifInntektsmeldingResult(
                inntektsmelding_id=im_id,
                status=nav_status,
                feilkode=feilkode,
                feilmelding=redact_fnr_like(raw_msg) if raw_msg else None,
            )
    logger.error(
        "NAV %s send response missing inntektsmeldingId (correlation_id=%s)",
        _API_NAME,
        correlation_id,
    )
    raise NavLpsError(
        "NAV returnerte ingen inntektsmeldings-ID (sykdom i familien).",
        status_code=response.status_code,
        correlation_id=correlation_id,
    )


async def submit_inntektsmelding(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> SifInntektsmeldingResult:
    """POST ``/v1/inntektsmelding/send-inn`` on NAV K9."""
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
            "Klarte ikke å sende inntektsmelding til NAV (sykdom i familien).",
            correlation_id=correlation_id,
        ) from err

    if response.status_code >= 400:
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="submit_inntektsmelding",
            correlation_id=correlation_id,
        )

    return _parse_send_response(response, correlation_id=correlation_id)


async def submit_omsorgspenger_refusjon(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> SifInntektsmeldingResult:
    """POST ``/v1/inntektsmelding/refusjonskrav-omsorgspenger/send`` (no forespørsel needed)."""
    correlation_id = new_correlation_id()
    url = f"{base_url(settings)}/v1/inntektsmelding/refusjonskrav-omsorgspenger/send"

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
            "NAV %s submit_omsorgspenger_refusjon network error: %s (correlation_id=%s)",
            _API_NAME,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Klarte ikke å sende refusjonskrav for omsorgspenger til NAV.",
            correlation_id=correlation_id,
        ) from err

    if response.status_code >= 400:
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="submit_omsorgspenger_refusjon",
            correlation_id=correlation_id,
        )

    return _parse_send_response(response, correlation_id=correlation_id)


async def get_inntektsmelding(
    token: str,
    *,
    inntektsmelding_id: str,
    settings: Settings | None = None,
) -> SifInntektsmeldingStatus:
    """GET ``/v1/inntektsmelding/hent/{inntektsmeldingId}`` on NAV K9."""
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
            "Klarte ikke å hente status for inntektsmelding fra NAV (sykdom i familien).",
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
            "Uventet svar fra NAV ved statussjekk (sykdom i familien).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        )

    status_val = clean_str(data.get("status"), max_len=32) or "GODKJENT"
    feilkode = clean_str(data.get("feilkode"), max_len=64)
    raw_msg = clean_str(data.get("feilmelding") or data.get("melding"), max_len=400)
    return SifInntektsmeldingStatus(
        inntektsmelding_id=clean_str(data.get("inntektsmeldingId"), max_len=64) or safe_uuid,
        status=status_val,
        feilkode=feilkode,
        feilmelding=redact_fnr_like(raw_msg) if raw_msg else None,
    )
