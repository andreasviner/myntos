"""NAV Sykepenger LPS HTTP client (``nav:helseytelser/sykepenger``).

Covers NAV's official Sykepenger LPS API (production ``https://sykepenger-api.nav.no``,
test ``https://sykepenger-api.ekstern.dev.nav.no``):

- ``POST /v1/sykmeldinger``: fetch sick notes for an underenhet orgnr
- ``GET /v1/sykmelding/{uuid}/pdf``: fetch official sykmelding PDF (max 10 MB)
- ``POST /v1/forespoersler``: fetch pending/answered inntektsmelding requests
- ``GET /v1/inntekt``: fetch 3-month A-inntekt comparison for a ``navReferanseId``
- ``POST /v1/inntektsmelding``: submit an inntektsmelding (``201 Created``)
- ``GET /v1/inntektsmelding/{innsendingId}``: poll submission validation status

Auth: raw Maskinporten systembruker JWT in ``Authorization: Bearer <token>``
(no Altinn token exchange). Zero PII is ever logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.integrations._http_safety import ResponseTooLargeError, send_bounded_request
from myntos.integrations.nav._common import (
    _get_nav_json,
    _post_nav_json,
    first_present_value,
    validate_nav_base_url,
)
from myntos.integrations.nav.errors import (
    NavAinntektResponse,
    NavLpsError,
    auth_headers,
    avsender_payload,
    check_response_orgnr,
    clean_str,
    naturalytelse_to_upper_snake,
    new_correlation_id,
    parse_ainntekt_payload,
    parse_decimal,
    parse_iso_date,
    parse_iso_datetime,
    quantize_nav_decimal,
    raise_for_nav_error,
    safe_nav_error_code,
    scrub_nav_message,
    validate_nav_orgnr,
    validate_nav_uuid,
    wire_amount,
)
from myntos.integrations.nav.errors import extract_int as _extract_int

logger = logging.getLogger(__name__)

SCOPE = "nav:helseytelser/sykepenger"

MAX_SYKMELDING_PDF_BYTES = 10 * 1024 * 1024  # 10 MB ceiling
_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_API_NAME = "sykepenger"


def _client() -> httpx.AsyncClient:
    """HTTP client seam for ``httpx.MockTransport`` unit tests."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=False, trust_env=False)


def base_url(settings: Settings | None = None) -> str:
    """Resolved NAV Sykepenger LPS base URL (production or ekstern.dev.nav.no)."""
    cfg = settings or get_settings()
    return validate_nav_base_url(cfg.resolved_nav_sykepenger_base_url, api_name=_API_NAME)


@dataclass(frozen=True)
class SykepengerSykmelding:
    """Parsed sick note (sykmelding) returned by ``POST /v1/sykmeldinger``."""

    sykmelding_id: str
    loepenr: int | None
    orgnr: str
    fnr: str | None
    employee_name: str | None
    status: str
    start_date: date
    end_date: date
    degree_percent: Decimal
    periods: tuple[dict[str, Any], ...]
    egenmeldinger: tuple[dict[str, Any], ...]
    followup_note: str | None
    sent_at: datetime | None


@dataclass(frozen=True)
class SykepengerForespoersel:
    """Parsed inntektsmelding request returned by ``POST /v1/forespoersler``."""

    nav_referanse_id: str
    loepenr: int | None
    orgnr: str
    fnr: str | None
    status: str
    forespoersel_type: str | None
    first_absence_day: date | None
    inntektsdato: date | None
    periods: tuple[dict[str, Any], ...]
    egenmeldinger: tuple[dict[str, Any], ...]
    nav_inntektsmelding_id: str | None
    created_at: datetime | None


@dataclass(frozen=True)
class SykepengerInntektsmeldingResult:
    """Response from ``POST /v1/inntektsmelding``."""

    innsending_id: str
    status: str = "MOTTATT"


@dataclass(frozen=True)
class SykepengerInntektsmeldingStatus:
    """Status snapshot returned by ``GET /v1/inntektsmelding/{innsendingId}``."""

    innsending_id: str
    status: str
    feilkode: str | None = None
    feilmelding: str | None = None


def _parse_period_list(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        fom = parse_iso_date(item.get("fom") or item.get("fraOgMed"))
        tom = parse_iso_date(item.get("tom") or item.get("tilOgMed"))
        if fom is None or tom is None or tom < fom:
            continue
        entry: dict[str, Any] = {"fom": fom.isoformat(), "tom": tom.isoformat()}
        grad_raw = item.get("grad")
        if grad_raw is None and isinstance(item.get("gradert"), dict):
            grad_raw = item["gradert"].get("grad")
        grad = quantize_nav_decimal(parse_decimal(grad_raw))
        if grad is not None:
            entry["grad"] = str(grad)
        ptype = clean_str(item.get("type") or item.get("aktivitet"), max_len=64)
        if ptype:
            entry["type"] = ptype
        out.append(entry)
    return out


def _extract_fnr(entry: dict[str, Any]) -> str | None:
    for key in ("fnr", "sykmeldtFnr", "arbeidstakerFnr"):
        val = entry.get(key)
        if isinstance(val, str):
            stripped = val.strip()
            if len(stripped) == 11 and stripped.isascii() and stripped.isdigit():
                return stripped
    for nested_key in ("sykmeldt", "pasient", "arbeidstaker"):
        nested = entry.get(nested_key)
        if isinstance(nested, dict):
            for sub in ("fnr", "ident", "id"):
                val = nested.get(sub)
                if isinstance(val, str):
                    stripped = val.strip()
                    if len(stripped) == 11 and stripped.isascii() and stripped.isdigit():
                        return stripped
    return None


def _extract_name(entry: dict[str, Any]) -> str | None:
    for key in ("navn", "sykmeldtNavn", "arbeidstakerNavn"):
        cleaned = clean_str(entry.get(key), max_len=200)
        if cleaned:
            return cleaned
    for nested_key in ("sykmeldt", "pasient", "arbeidstaker"):
        nested = entry.get(nested_key)
        if isinstance(nested, dict):
            direct = clean_str(nested.get("navn"), max_len=200)
            if direct:
                return direct
            parts = [
                clean_str(nested.get(p), max_len=80) for p in ("fornavn", "mellomnavn", "etternavn")
            ]
            joined = " ".join(p for p in parts if p)
            if joined:
                return joined[:200]
    return None


async def fetch_sykmeldinger(
    token: str,
    *,
    orgnr: str,
    fnr: str | None = None,
    fom: date | None = None,
    tom: date | None = None,
    fra_loepenr: int | None = None,
    settings: Settings | None = None,
) -> tuple[SykepengerSykmelding, ...]:
    """POST ``/v1/sykmeldinger`` to fetch sick notes for ``orgnr`` (underenhet)."""
    clean_orgnr = validate_nav_orgnr(orgnr)
    url = f"{base_url(settings)}/v1/sykmeldinger"
    body: dict[str, Any] = {"orgnr": clean_orgnr}
    if fnr:
        body["fnr"] = fnr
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
        operation="fetch_sykmeldinger",
        network_error_message="Klarte ikke å nå NAVs tjeneste for sykmeldinger.",
        log=logger,
    )
    if not isinstance(payload, list):
        logger.error(
            "NAV %s fetch_sykmeldinger returned non-list JSON (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved henting av sykmeldinger.",
            status_code=status_code,
            correlation_id=correlation_id,
        )

    results: list[SykepengerSykmelding] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        syk_id = clean_str(raw.get("sykmeldingId") or raw.get("id"), max_len=64)
        if not syk_id:
            continue
        periods = _parse_period_list(raw.get("sykmeldingsperioder") or raw.get("perioder"))
        if periods:
            starts = [date.fromisoformat(p["fom"]) for p in periods]
            ends = [date.fromisoformat(p["tom"]) for p in periods]
            start_d = min(starts)
            end_d = max(ends)
            grads = [Decimal(p["grad"]) for p in periods if "grad" in p]
            degree = max(grads) if grads else Decimal("100.00")
            if degree <= Decimal("0") or degree > Decimal("100"):
                degree = Decimal("100.00")
        else:
            parsed_start = parse_iso_date(raw.get("fom") or raw.get("startdato"))
            parsed_end = parse_iso_date(raw.get("tom") or raw.get("sluttdato")) or parsed_start
            if parsed_start is None or parsed_end is None or parsed_end < parsed_start:
                continue
            start_d = parsed_start
            end_d = parsed_end
            degree = quantize_nav_decimal(parse_decimal(raw.get("grad"))) or Decimal("100.00")
            if degree <= Decimal("0") or degree > Decimal("100"):
                degree = Decimal("100.00")
            periods = [{"fom": start_d.isoformat(), "tom": end_d.isoformat(), "grad": str(degree)}]

        egenmeldinger = _parse_period_list(
            raw.get("egenmeldingsperioder") or raw.get("egenmeldingsdager")
        )
        if not egenmeldinger and isinstance(raw.get("sporsmal"), dict):
            egenmeldinger = _parse_period_list(raw["sporsmal"].get("egenmeldingsdager"))

        note = clean_str(
            raw.get("meldingTilArbeidsgiver")
            or raw.get("tiltakArbeidsplassen")
            or raw.get("oppfoelgingsnotat"),
            max_len=1000,
        )
        ag_obj = raw.get("arbeidsgiver")
        item_orgnr = check_response_orgnr(
            raw.get("orgnr"),
            expected_orgnr=clean_orgnr,
            api_name=_API_NAME,
            operation="fetch_sykmeldinger",
            status_code=status_code,
            correlation_id=correlation_id,
        )
        if isinstance(ag_obj, dict):
            item_orgnr = check_response_orgnr(
                ag_obj.get("orgnr"),
                expected_orgnr=clean_orgnr,
                api_name=_API_NAME,
                operation="fetch_sykmeldinger",
                status_code=status_code,
                correlation_id=correlation_id,
            )
        status_str = clean_str(raw.get("status"), max_len=32) or "SENDT"
        sent_at = parse_iso_datetime(
            raw.get("sendtTidspunkt") or raw.get("sendtDato") or raw.get("mottattTidspunkt")
        )
        quantized_degree = quantize_nav_decimal(degree) or Decimal("100.00")
        results.append(
            SykepengerSykmelding(
                sykmelding_id=syk_id,
                loepenr=_extract_int(raw.get("loepenr")),
                orgnr=item_orgnr,
                fnr=_extract_fnr(raw),
                employee_name=_extract_name(raw),
                status=status_str,
                start_date=start_d,
                end_date=end_d,
                degree_percent=quantized_degree,
                periods=tuple(periods),
                egenmeldinger=tuple(egenmeldinger),
                followup_note=note,
                sent_at=sent_at,
            )
        )
    return tuple(results)


async def fetch_sykmelding_pdf(
    token: str,
    *,
    sykmelding_id: str,
    settings: Settings | None = None,
) -> bytes:
    """GET ``/v1/sykmelding/{uuid}/pdf`` with strict UUID validation and 10 MB ceiling."""
    safe_uuid = validate_nav_uuid(sykmelding_id, label="sykmeldingId")
    correlation_id = new_correlation_id()
    url = f"{base_url(settings)}/v1/sykmelding/{safe_uuid}/pdf"

    try:
        async with _client() as http:
            response = await send_bounded_request(
                http,
                "GET",
                url,
                max_bytes=MAX_SYKMELDING_PDF_BYTES,
                max_error_bytes=65_536,
                headers=auth_headers(
                    token,
                    correlation_id=correlation_id,
                    accept="application/pdf",
                ),
            )
    except ResponseTooLargeError as err:
        logger.error(
            "NAV %s sykmelding PDF exceeded size cap (%d bytes, status=%d, correlation_id=%s)",
            _API_NAME,
            err.max_bytes,
            err.status_code,
            correlation_id,
        )
        raise NavLpsError(
            "Sykmeldings-PDF fra NAV overstiger maksgrensen på 10 MB.",
            status_code=err.status_code,
            correlation_id=correlation_id,
        ) from err
    except httpx.HTTPError as err:
        logger.error(
            "NAV %s fetch_sykmelding_pdf network error: %s (correlation_id=%s)",
            _API_NAME,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Klarte ikke å hente sykmeldings-PDF fra NAV.",
            correlation_id=correlation_id,
        ) from err

    if not (200 <= response.status_code < 300):
        raise_for_nav_error(
            response,
            api_name=_API_NAME,
            operation="fetch_sykmelding_pdf",
            correlation_id=correlation_id,
        )

    pdf_bytes = response.content

    if not pdf_bytes.startswith(b"%PDF-"):
        logger.error(
            "NAV %s sykmelding PDF did not start with PDF header (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "NAV returnerte ikke en gyldig PDF-fil for sykmeldingen.",
            correlation_id=correlation_id,
        )
    return pdf_bytes


async def fetch_forespoersler(
    token: str,
    *,
    orgnr: str,
    fnr: str | None = None,
    nav_referanse_id: str | None = None,
    status: str | None = None,
    fom: date | None = None,
    tom: date | None = None,
    fra_loepenr: int | None = None,
    settings: Settings | None = None,
) -> tuple[SykepengerForespoersel, ...]:
    """POST ``/v1/forespoersler`` to fetch NAV sykepenger inntektsmelding requests."""
    clean_orgnr = validate_nav_orgnr(orgnr)
    url = f"{base_url(settings)}/v1/forespoersler"
    body: dict[str, Any] = {"orgnr": clean_orgnr}
    if fnr:
        body["fnr"] = fnr
    if nav_referanse_id:
        body["navReferanseId"] = validate_nav_uuid(nav_referanse_id, label="navReferanseId")
    if status:
        body["status"] = status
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
            "Klarte ikke å nå NAVs tjeneste for inntektsmeldingsforespørsler (sykepenger)."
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
            "Uventet svar fra NAV ved henting av forespørsler (sykepenger).",
            status_code=status_code,
            correlation_id=correlation_id,
        )

    results: list[SykepengerForespoersel] = []
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        ref_id = clean_str(
            raw.get("navReferanseId") or raw.get("forespoerselId") or raw.get("id"),
            max_len=64,
        )
        if not ref_id:
            continue
        periods = _parse_period_list(
            raw.get("arbeidsgiverperioder")
            or raw.get("sykmeldingsperioder")
            or raw.get("etterspurtePerioder")
        )
        egenmeldinger = _parse_period_list(raw.get("egenmeldingsperioder"))
        first_day = parse_iso_date(
            raw.get("skjaeringstidspunkt")
            or raw.get("foersteFravaersdag")
            or raw.get("fom")
            or (periods[0]["fom"] if periods else None)
        )
        inntektsdato = parse_iso_date(raw.get("inntektsdato")) or first_day
        item_orgnr = check_response_orgnr(
            raw.get("orgnr"),
            expected_orgnr=clean_orgnr,
            api_name=_API_NAME,
            operation="fetch_forespoersler",
            status_code=status_code,
            correlation_id=correlation_id,
        )
        results.append(
            SykepengerForespoersel(
                nav_referanse_id=ref_id,
                loepenr=_extract_int(raw.get("loepenr")),
                orgnr=item_orgnr,
                fnr=_extract_fnr(raw),
                status=clean_str(raw.get("status"), max_len=32) or "AKTIV",
                forespoersel_type=clean_str(
                    raw.get("type") or raw.get("forespoerselType"), max_len=32
                ),
                first_absence_day=first_day,
                inntektsdato=inntektsdato,
                periods=tuple(periods),
                egenmeldinger=tuple(egenmeldinger),
                nav_inntektsmelding_id=clean_str(
                    raw.get("inntektsmeldingId") or raw.get("innsendingId"), max_len=64
                ),
                created_at=parse_iso_datetime(
                    raw.get("opprettet") or raw.get("opprettetTidspunkt")
                ),
            )
        )
    return tuple(results)


async def fetch_inntekt(
    token: str,
    *,
    nav_referanse_id: str,
    inntektsdato: date,
    settings: Settings | None = None,
) -> NavAinntektResponse:
    """GET ``/v1/inntekt?navReferanseId={uuid}&inntektsdato={YYYY-MM-DD}``."""
    safe_uuid = validate_nav_uuid(nav_referanse_id, label="navReferanseId")
    url = f"{base_url(settings)}/v1/inntekt"
    params = {
        "navReferanseId": safe_uuid,
        "inntektsdato": inntektsdato.isoformat(),
    }
    payload, _, correlation_id = await _get_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        params=params,
        api_name=_API_NAME,
        operation="fetch_inntekt",
        network_error_message="Klarte ikke å hente A-inntekt-grunnlag fra NAV (sykepenger).",
        log=logger,
    )
    return parse_ainntekt_payload(payload, api_name=_API_NAME, correlation_id=correlation_id)


def build_inntektsmelding_payload(
    *,
    nav_referanse_id: str | None,
    sykmeldt_fnr: str,
    aarsak_innsending: str,
    arbeidsgiver_tlf: str,
    kontaktinformasjon: str,
    employer_period_start: date | None,
    employer_period_end: date | None,
    monthly_income: Decimal | None,
    inntektsdato: date | None,
    endring_aarsaker: list[dict[str, Any]] | None = None,
    employer_requests_refund: bool = True,
    refund_amount_monthly: Decimal | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
    redusert_loenn_i_agp: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the exact ``POST /v1/inntektsmelding`` JSON payload for NAV sykepenger-api.

    All required top-level keys are always emitted (even when ``None``) so NAV's
    strict JSON schema validator never rejects omitted optional blocks.
    """
    agp_block: dict[str, Any] | None = None
    if employer_period_start is not None and employer_period_end is not None:
        agp_block = {
            "perioder": [
                {
                    "fom": employer_period_start.isoformat(),
                    "tom": employer_period_end.isoformat(),
                }
            ],
            "redusertLoennIAgp": redusert_loenn_i_agp,
        }

    inntekt_block: dict[str, Any] | None = None
    if monthly_income is not None and inntektsdato is not None:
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
                ("bleKjentFra", "bleKjentFra"),
                ("ble_kjent_fra", "bleKjentFra"),
            ):
                if item.get(src_key) and dst_key not in entry:
                    entry[dst_key] = str(item[src_key])
            cleaned_aarsaker.append(entry)
        inntekt_block = {
            "beloep": wire_amount(monthly_income),
            "inntektsdato": inntektsdato.isoformat(),
            "endringAarsaker": cleaned_aarsaker,
        }

    refusjon_block: dict[str, Any] | None = None
    if employer_requests_refund and refund_amount_monthly is not None:
        cleaned_ref_changes: list[dict[str, Any]] = []
        for ch in refusjon_endringer or []:
            amt = parse_decimal(
                first_present_value(ch, "beloepPerMaaned", "beloep_per_maaned", "beloep")
            )
            fom_str = ch.get("fom") or ch.get("startdato")
            if amt is not None and fom_str:
                cleaned_ref_changes.append(
                    {
                        "beloep": wire_amount(amt),
                        "fom": str(fom_str),
                    }
                )
        refusjon_block = {
            "beloepPerMaaned": wire_amount(refund_amount_monthly),
            "endringer": cleaned_ref_changes,
        }

    nat_list: list[dict[str, Any]] = []
    for nat in naturalytelser or []:
        nat_type = naturalytelse_to_upper_snake(str(nat.get("naturalytelse") or "ANNET"))
        amt = parse_decimal(
            first_present_value(nat, "verdiBeloep", "beloepPerMaaned", "beloep_per_maaned")
        )
        sluttdato = nat.get("sluttdato") or nat.get("bortfallerFra") or nat.get("bortfaller_fra")
        if amt is not None and sluttdato:
            nat_list.append(
                {
                    "naturalytelse": nat_type,
                    "verdiBeloep": wire_amount(amt),
                    "sluttdato": str(sluttdato),
                }
            )

    return {
        "navReferanseId": (
            validate_nav_uuid(nav_referanse_id, label="navReferanseId")
            if nav_referanse_id
            else None
        ),
        "sykmeldtFnr": sykmeldt_fnr,
        "aarsakInnsending": aarsak_innsending,
        "arbeidsgiverTlf": arbeidsgiver_tlf,
        "kontaktinformasjon": kontaktinformasjon,
        "avsender": avsender_payload(),
        "agp": agp_block,
        "inntekt": inntekt_block,
        "refusjon": refusjon_block,
        "naturalytelser": nat_list,
    }


async def submit_inntektsmelding(
    token: str,
    *,
    payload: dict[str, Any],
    settings: Settings | None = None,
) -> SykepengerInntektsmeldingResult:
    """POST ``/v1/inntektsmelding`` to submit a sykepenger inntektsmelding to NAV."""
    url = f"{base_url(settings)}/v1/inntektsmelding"
    data, status_code, correlation_id = await _post_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        body=payload,
        api_name=_API_NAME,
        operation="submit_inntektsmelding",
        network_error_message="Klarte ikke å sende inntektsmelding til NAV (sykepenger).",
        log=logger,
    )
    innsending_id = (
        clean_str(data.get("innsendingId") or data.get("id"), max_len=64)
        if isinstance(data, dict)
        else (clean_str(data, max_len=64) if isinstance(data, str) else None)
    )
    if not innsending_id:
        logger.error(
            "NAV %s submit_inntektsmelding response missing innsendingId (correlation_id=%s)",
            _API_NAME,
            correlation_id,
        )
        raise NavLpsError(
            "NAV returnerte ingen innsendings-ID for inntektsmeldingen.",
            status_code=status_code,
            correlation_id=correlation_id,
        )
    nav_status = (
        clean_str(data.get("status"), max_len=32) if isinstance(data, dict) else None
    ) or "MOTTATT"
    return SykepengerInntektsmeldingResult(innsending_id=innsending_id, status=nav_status)


async def get_inntektsmelding(
    token: str,
    *,
    innsending_id: str,
    settings: Settings | None = None,
) -> SykepengerInntektsmeldingStatus:
    """GET ``/v1/inntektsmelding/{innsendingId}`` to poll NAV validation status."""
    safe_uuid = validate_nav_uuid(innsending_id, label="innsendingId")
    url = f"{base_url(settings)}/v1/inntektsmelding/{safe_uuid}"
    data, status_code, correlation_id = await _get_nav_json(
        client_factory=_client,
        url=url,
        token=token,
        api_name=_API_NAME,
        operation="get_inntektsmelding",
        network_error_message=(
            "Klarte ikke å hente status for inntektsmelding fra NAV (sykepenger)."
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
            "Uventet svar fra NAV ved statussjekk for inntektsmelding.",
            status_code=status_code,
            correlation_id=correlation_id,
        )

    status_val = clean_str(data.get("status"), max_len=32) or "MOTTATT"
    val_err = data.get("valideringsfeil")
    feilkode: str | None = None
    feilmelding: str | None = None
    if isinstance(val_err, dict):
        feilkode = safe_nav_error_code(val_err.get("feilkode"))
        feilmelding = scrub_nav_message(val_err.get("feilmelding"))

    return SykepengerInntektsmeldingStatus(
        innsending_id=clean_str(data.get("innsendingId"), max_len=64) or safe_uuid,
        status=status_val,
        feilkode=feilkode,
        feilmelding=feilmelding,
    )
