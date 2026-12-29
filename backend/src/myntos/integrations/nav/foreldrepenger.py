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
from myntos.integrations.nav._common import (
    _get_nav_json,
    _post_nav_json,
    build_shared_inntektsmelding_payload,
    validate_nav_base_url,
)
from myntos.integrations.nav.errors import (
    NavAinntektResponse,
    NavLpsError,
    check_response_orgnr,
    clean_str,
    parse_ainntekt_payload,
    parse_iso_date,
    parse_iso_datetime,
    safe_nav_error_code,
    scrub_nav_message,
    validate_nav_orgnr,
    validate_nav_uuid,
)
from myntos.integrations.nav.errors import extract_int as _extract_int

logger = logging.getLogger(__name__)

SCOPE = "nav:inntektsmelding/foreldrepenger"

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
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


def base_url(settings: Settings | None = None) -> str:
    """Resolved NAV Foreldrepenger LPS base URL (production or ekstern.dev.nav.no)."""
    cfg = settings or get_settings()
    return validate_nav_base_url(cfg.resolved_nav_foreldrepenger_base_url, api_name=_API_NAME)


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
            "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (foreldrepenger)."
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
            "Uventet svar fra NAV ved henting av forespørsler (foreldrepenger).",
            status_code=status_code,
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
        stripped_fnr = raw_fnr.strip() if isinstance(raw_fnr, str) else ""
        fnr_val = (
            stripped_fnr
            if len(stripped_fnr) == 11 and stripped_fnr.isascii() and stripped_fnr.isdigit()
            else None
        )
        ytelse_raw = clean_str(raw.get("ytelseType") or raw.get("ytelse"), max_len=48) or (
            "FORELDREPENGER"
        )
        startdato = parse_iso_date(
            raw.get("startdato") or raw.get("foersteUttaksdato") or raw.get("fom")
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
            ForeldrepengerForespoersel(
                forespoersel_id=f_id,
                loepenr=_extract_int(raw.get("loepenr")),
                orgnr=item_orgnr,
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
    url = f"{base_url(settings)}/v1/inntekt/{safe_uuid}"
    payload, _, correlation_id = await _get_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        api_name=_API_NAME,
        operation="fetch_inntekt",
        network_error_message="Klarte ikke å hente A-inntekt-grunnlag fra NAV (foreldrepenger).",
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
    """Build the exact ``POST /v1/inntektsmelding/send-inn`` JSON body for Foreldrepenger."""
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


async def submit_inntektsmelding(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> ForeldrepengerInntektsmeldingResult:
    """POST ``/v1/inntektsmelding/send-inn`` for foreldrepenger / svangerskapspenger."""
    url = f"{base_url(settings)}/v1/inntektsmelding/send-inn"
    data, status_code, correlation_id = await _post_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        body=payload,
        api_name=_API_NAME,
        operation="submit_inntektsmelding",
        network_error_message="Klarte ikke å sende inntektsmelding til NAV (foreldrepenger).",
        log=logger,
    )
    if isinstance(data, str):
        bare_id = clean_str(data, max_len=64)
        if bare_id:
            return ForeldrepengerInntektsmeldingResult(
                inntektsmelding_id=bare_id,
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
            status_code=status_code,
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
            status_code=status_code,
            correlation_id=correlation_id,
        )

    nav_status = clean_str(data.get("status"), max_len=32) or "MOTTATT"
    feilkode = safe_nav_error_code(data.get("feilkode"))
    feilmelding = scrub_nav_message(data.get("feilmelding") or data.get("melding"))
    return ForeldrepengerInntektsmeldingResult(
        inntektsmelding_id=im_id,
        status=nav_status,
        feilkode=feilkode,
        feilmelding=feilmelding,
    )


async def get_inntektsmelding(
    token: str,
    *,
    inntektsmelding_id: str,
    settings: Settings | None = None,
) -> ForeldrepengerInntektsmeldingStatus:
    """GET ``/v1/inntektsmelding/hent/{inntektsmeldingId}``."""
    safe_uuid = validate_nav_uuid(inntektsmelding_id, label="inntektsmeldingId")
    url = f"{base_url(settings)}/v1/inntektsmelding/hent/{safe_uuid}"
    data, status_code, correlation_id = await _get_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        api_name=_API_NAME,
        operation="get_inntektsmelding",
        network_error_message=(
            "Klarte ikke å hente status for inntektsmelding fra NAV (foreldrepenger)."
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
            "Uventet svar fra NAV ved statussjekk (foreldrepenger).",
            status_code=status_code,
            correlation_id=correlation_id,
        )

    status_val = clean_str(data.get("status"), max_len=32) or "GODKJENT"
    feilkode = safe_nav_error_code(data.get("feilkode"))
    feilmelding = scrub_nav_message(data.get("feilmelding") or data.get("melding"))
    return ForeldrepengerInntektsmeldingStatus(
        inntektsmelding_id=clean_str(data.get("inntektsmeldingId"), max_len=64) or safe_uuid,
        status=status_val,
        feilkode=feilkode,
        feilmelding=feilmelding,
    )
