"""Shared payload builder and JSON HTTP helpers for NAV LPS APIs."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

import httpx

from myntos.integrations._http_safety import (
    ResponseTooLargeError,
    normalize_discovery_endpoint_url,
    send_bounded_request,
)
from myntos.integrations.nav.errors import (
    NavLpsError,
    NavValidationError,
    auth_headers,
    avsender_payload,
    encode_json_body,
    naturalytelse_to_pascal,
    new_correlation_id,
    parse_decimal,
    parse_json_decimal,
    raise_for_nav_error,
    validate_nav_uuid,
    wire_amount,
)

# Cap NAV LPS JSON responses (10 MB) so an oversized upstream/proxy reply
# cannot exhaust worker RAM on the VPS while streaming.
MAX_NAV_JSON_RESPONSE_BYTES = 10 * 1024 * 1024
_NAV_PUBLIC_REFERENCE_URL = "https://sykepenger-api.nav.no"


def validate_nav_base_url(raw_url: str, *, api_name: str) -> str:
    """Validate that a configured NAV LPS base URL is a clean public HTTPS origin (anti-SSRF).

    Blocks plain HTTP, loopback/private/link-local/CGNAT IPs, embedded userinfo,
    control characters, query strings, and fragments so a misconfigured override
    cannot forward live Maskinporten Bearer JWTs to internal services.
    """
    normalized = normalize_discovery_endpoint_url(raw_url, well_known_url=_NAV_PUBLIC_REFERENCE_URL)
    if normalized is None:
        raise NavValidationError("Ugyldig nettadresse for NAV-tjenesten.")
    parsed = urlparse(normalized)
    if parsed.query or parsed.fragment:
        raise NavValidationError("Ugyldig nettadresse for NAV-tjenesten.")
    return normalized.rstrip("/")


def first_present_value(mapping: dict[str, Any], *keys: str) -> Any:
    """Return the first non-None, non-empty-string value for ``keys``.

    Preserves falsy numeric values such as ``0`` and ``Decimal("0.00")`` so
    employer refund stop dates and zero-value benefits are never dropped.
    """
    for key in keys:
        val = mapping.get(key)
        if val is None:
            continue
        if isinstance(val, str) and not val.strip():
            continue
        return val
    return None


async def _post_nav_json(
    *,
    client_factory: Callable[[], httpx.AsyncClient],
    url: str,
    token: str,
    body: dict[str, Any],
    api_name: str,
    operation: str,
    network_error_message: str,
    log: logging.Logger,
    max_bytes: int = MAX_NAV_JSON_RESPONSE_BYTES,
) -> tuple[Any, int, str]:
    """POST JSON to a NAV LPS endpoint, checking status and parsing Decimal JSON."""
    correlation_id = new_correlation_id()
    try:
        async with client_factory() as http:
            response = await send_bounded_request(
                http,
                "POST",
                url,
                max_bytes=max_bytes,
                content=encode_json_body(body),
                headers=auth_headers(
                    token, correlation_id=correlation_id, content_type="application/json"
                ),
            )
    except ResponseTooLargeError as err:
        log.error(
            "NAV %s %s response exceeded size cap (%d bytes, status=%d, correlation_id=%s)",
            api_name,
            operation,
            err.max_bytes,
            err.status_code,
            correlation_id,
        )
        raise NavLpsError(
            "Svaret fra NAV overstiger maks tillatt størrelse.",
            status_code=err.status_code,
            correlation_id=correlation_id,
        ) from err
    except httpx.HTTPError as err:
        log.error(
            "NAV %s %s network error: %s (correlation_id=%s)",
            api_name,
            operation,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            network_error_message,
            correlation_id=correlation_id,
        ) from err

    if not (200 <= response.status_code < 300):
        raise_for_nav_error(
            response,
            api_name=api_name,
            operation=operation,
            correlation_id=correlation_id,
        )

    payload = parse_json_decimal(response, api_name=api_name, correlation_id=correlation_id)
    return payload, response.status_code, correlation_id


async def _get_nav_json(
    *,
    client_factory: Callable[[], httpx.AsyncClient],
    url: str,
    token: str,
    api_name: str,
    operation: str,
    network_error_message: str,
    log: logging.Logger,
    params: dict[str, str] | None = None,
    max_bytes: int = MAX_NAV_JSON_RESPONSE_BYTES,
) -> tuple[Any, int, str]:
    """GET JSON from a NAV LPS endpoint, checking status and parsing Decimal JSON."""
    correlation_id = new_correlation_id()
    try:
        async with client_factory() as http:
            response = await send_bounded_request(
                http,
                "GET",
                url,
                max_bytes=max_bytes,
                params=params,
                headers=auth_headers(token, correlation_id=correlation_id),
            )
    except ResponseTooLargeError as err:
        log.error(
            "NAV %s %s response exceeded size cap (%d bytes, status=%d, correlation_id=%s)",
            api_name,
            operation,
            err.max_bytes,
            err.status_code,
            correlation_id,
        )
        raise NavLpsError(
            "Svaret fra NAV overstiger maks tillatt størrelse.",
            status_code=err.status_code,
            correlation_id=correlation_id,
        ) from err
    except httpx.HTTPError as err:
        log.error(
            "NAV %s %s network error: %s (correlation_id=%s)",
            api_name,
            operation,
            type(err).__name__,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            network_error_message,
            correlation_id=correlation_id,
        ) from err

    if not (200 <= response.status_code < 300):
        raise_for_nav_error(
            response,
            api_name=api_name,
            operation=operation,
            correlation_id=correlation_id,
        )

    payload = parse_json_decimal(response, api_name=api_name, correlation_id=correlation_id)
    return payload, response.status_code, correlation_id


def build_shared_inntektsmelding_payload(
    *,
    forespoersel_id: str,
    soeker_fnr: str,
    startdato: date,
    nav_ytelse: str,
    monthly_income: Decimal,
    contact_name: str,
    contact_phone: str,
    endring_aarsaker: list[dict[str, Any]] | None = None,
    employer_requests_refund: bool = True,
    refund_amount_monthly: Decimal | None = None,
    refusjon_endringer: list[dict[str, Any]] | None = None,
    naturalytelser: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the ``POST /v1/inntektsmelding/send-inn`` JSON body shared by Foreldrepenger and K9."""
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

    refusjon_block: dict[str, Any] | None = None
    if employer_requests_refund and refund_amount_monthly is not None:
        cleaned_ref_changes: list[dict[str, Any]] = []
        for ch in refusjon_endringer or []:
            amt = parse_decimal(
                first_present_value(ch, "beloepPerMaaned", "beloep_per_maaned", "beloep")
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
            first_present_value(nat, "beloepPerMaaned", "beloep_per_maaned", "verdiBeloep")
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
        "ytelse": nav_ytelse,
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
