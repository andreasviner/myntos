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
from myntos.integrations.nav._common import (
    _get_nav_json,
    _post_nav_json,
    build_shared_inntektsmelding_payload,
    validate_nav_base_url,
)
from myntos.integrations.nav.errors import (
    NavAinntektResponse,
    NavLpsError,
    avsender_payload,
    check_response_orgnr,
    clean_str,
    parse_ainntekt_payload,
    parse_decimal,
    parse_iso_date,
    parse_iso_datetime,
    safe_nav_error_code,
    scrub_nav_message,
    validate_nav_orgnr,
    validate_nav_uuid,
    wire_amount,
)
from myntos.integrations.nav.errors import extract_int as _extract_int

logger = logging.getLogger(__name__)

SCOPE = "nav:inntektsmelding/sif"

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
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


def base_url(settings: Settings | None = None) -> str:
    """Resolved NAV K9 / Sykdom i familien LPS base URL (prod or test)."""
    cfg = settings or get_settings()
    return validate_nav_base_url(cfg.resolved_nav_sif_base_url, api_name=_API_NAME)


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


def _parse_periods(raw: Any) -> tuple[dict[str, str], ...]:
    if not isinstance(raw, list):
        return ()
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        fom = parse_iso_date(item.get("fom") or item.get("fraOgMed"))
        tom = parse_iso_date(item.get("tom") or item.get("tilOgMed"))
        if fom is not None and tom is not None and tom >= fom:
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
    clean_orgnr = validate_nav_orgnr(orgnr)
    url = f"{base_url(settings)}/v1/forespoersel/forespoersler"
    body: dict[str, Any] = {"orgnr": clean_orgnr}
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

    payload, status_code, correlation_id = await _post_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        body=body,
        api_name=_API_NAME,
        operation="fetch_forespoersler",
        network_error_message=(
            "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (sykdom i familien)."
        ),
        log=logger,
    )
    if not isinstance(payload, list):
        logger.error(
            "NAV %s fetch_forespoersler returned non-list JSON (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved henting av forespørsler (sykdom i familien).",
            status_code=status_code,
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
        stripped_fnr = raw_fnr.strip() if isinstance(raw_fnr, str) else ""
        fnr_val = (
            stripped_fnr
            if len(stripped_fnr) == 11 and stripped_fnr.isascii() and stripped_fnr.isdigit()
            else None
        )
        ytelse_raw = clean_str(raw.get("ytelseType") or raw.get("ytelse"), max_len=48) or (
            "PLEIEPENGER_SYKT_BARN"
        )
        periods = _parse_periods(raw.get("etterspurtePerioder"))
        startdato = parse_iso_date(
            raw.get("startdato") or raw.get("fom") or (periods[0]["fom"] if periods else None)
        )
        item_orgnr = check_response_orgnr(
            raw.get("orgnr"),
            expected_orgnr=clean_orgnr,
            api_name=_API_NAME,
            operation="fetch_forespoersler",
            status_code=status_code,
            correlation_id=correlation_id,
        )
        results.append(
            SifForespoersel(
                forespoersel_id=f_id,
                loepenr=_extract_int(raw.get("loepenr")),
                orgnr=item_orgnr,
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
    url = f"{base_url(settings)}/v1/inntekt/{safe_uuid}"
    payload, _, correlation_id = await _get_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        api_name=_API_NAME,
        operation="fetch_inntekt",
        network_error_message=(
            "Klarte ikke å hente A-inntekt-grunnlag fra NAV (sykdom i familien)."
        ),
        log=logger,
    )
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
    return build_shared_inntektsmelding_payload(
        forespoersel_id=forespoersel_id,
        soeker_fnr=soeker_fnr,
        startdato=startdato,
        nav_ytelse=to_nav_ytelse(ytelse),
        monthly_income=monthly_income,
        contact_name=contact_name,
        contact_phone=contact_phone,
        endring_aarsaker=endring_aarsaker,
        employer_requests_refund=employer_requests_refund,
        refund_amount_monthly=refund_amount_monthly,
        refusjon_endringer=refusjon_endringer,
        naturalytelser=naturalytelser,
    )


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
        if not isinstance(item, dict):
            continue
        aarsak_val = str(item.get("aarsak") or "").strip()
        if not aarsak_val:
            continue
        entry: dict[str, Any] = {"aarsak": aarsak_val}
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
        "orgnr": validate_nav_orgnr(orgnr),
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
    data: Any, *, status_code: int, correlation_id: str
) -> SifInntektsmeldingResult:
    """Parse K9 send response: accepts either bare JSON UUID string or JSON object."""
    if isinstance(data, str):
        bare_id = clean_str(data, max_len=64)
        if bare_id:
            return SifInntektsmeldingResult(
                inntektsmelding_id=bare_id,
                status="MOTTATT",
            )
    if isinstance(data, dict):
        im_id = clean_str(
            data.get("inntektsmeldingId") or data.get("innsendingId") or data.get("id"),
            max_len=64,
        )
        if im_id:
            nav_status = clean_str(data.get("status"), max_len=32) or "MOTTATT"
            feilkode = safe_nav_error_code(data.get("feilkode"))
            feilmelding = scrub_nav_message(data.get("feilmelding") or data.get("melding"))
            return SifInntektsmeldingResult(
                inntektsmelding_id=im_id,
                status=nav_status,
                feilkode=feilkode,
                feilmelding=feilmelding,
            )
    logger.error(
        "NAV %s send response missing inntektsmeldingId (correlation_id=%s)",
        _API_NAME,
        correlation_id,
    )
    raise NavLpsError(
        "NAV returnerte ingen inntektsmeldings-ID (sykdom i familien).",
        status_code=status_code,
        correlation_id=correlation_id,
    )


async def submit_inntektsmelding(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> SifInntektsmeldingResult:
    """POST ``/v1/inntektsmelding/send-inn`` on NAV K9."""
    url = f"{base_url(settings)}/v1/inntektsmelding/send-inn"
    data, status_code, correlation_id = await _post_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        body=payload,
        api_name=_API_NAME,
        operation="submit_inntektsmelding",
        network_error_message=("Klarte ikke å sende inntektsmelding til NAV (sykdom i familien)."),
        log=logger,
    )
    return _parse_send_response(data, status_code=status_code, correlation_id=correlation_id)


async def submit_omsorgspenger_refusjon(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> SifInntektsmeldingResult:
    """POST ``/v1/inntektsmelding/refusjonskrav-omsorgspenger/send`` (no forespørsel needed)."""
    url = f"{base_url(settings)}/v1/inntektsmelding/refusjonskrav-omsorgspenger/send"
    data, status_code, correlation_id = await _post_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        body=payload,
        api_name=_API_NAME,
        operation="submit_omsorgspenger_refusjon",
        network_error_message="Klarte ikke å sende refusjonskrav for omsorgspenger til NAV.",
        log=logger,
    )
    return _parse_send_response(data, status_code=status_code, correlation_id=correlation_id)


async def get_inntektsmelding(
    token: str,
    *,
    inntektsmelding_id: str,
    settings: Settings | None = None,
) -> SifInntektsmeldingStatus:
    """GET ``/v1/inntektsmelding/hent/{inntektsmeldingId}`` on NAV K9."""
    safe_uuid = validate_nav_uuid(inntektsmelding_id, label="inntektsmeldingId")
    url = f"{base_url(settings)}/v1/inntektsmelding/hent/{safe_uuid}"
    data, status_code, correlation_id = await _get_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        api_name=_API_NAME,
        operation="get_inntektsmelding",
        network_error_message=(
            "Klarte ikke å hente status for inntektsmelding fra NAV (sykdom i familien)."
        ),
        log=logger,
    )
    if not isinstance(data, dict):
        logger.error(
            "NAV %s get_inntektsmelding returned non-object JSON (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved statussjekk (sykdom i familien).",
            status_code=status_code,
            correlation_id=correlation_id,
        )

    status_val = clean_str(data.get("status"), max_len=32) or "GODKJENT"
    feilkode = safe_nav_error_code(data.get("feilkode"))
    feilmelding = scrub_nav_message(data.get("feilmelding") or data.get("melding"))
    return SifInntektsmeldingStatus(
        inntektsmelding_id=clean_str(data.get("inntektsmeldingId"), max_len=64) or safe_uuid,
        status=status_val,
        feilkode=feilkode,
        feilmelding=feilmelding,
    )
