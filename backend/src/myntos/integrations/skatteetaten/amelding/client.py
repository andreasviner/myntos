"""HTTP client operations for Skatteetaten A-melding (A02 JSON submit, A03 feedback, A07 fetch)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from myntos.core.config import Settings
from myntos.domain.ledger.posting import ZERO
from myntos.integrations._http_safety import safe_orgnr_segment, safe_path_segment
from myntos.integrations.skatteetaten._common import (
    ResponseTooLargeError,
    clean_scalar_text,
    safe_error_code,
    send_bounded_request,
    validate_header_value,
)

from .a03_parser import parse_a03_feedback
from .a07_parser import _parse_a07_report, parse_a07_detailed_json
from .types import (
    _A07_POLL_DELAYS,
    A03Feedback,
    A07DetailedReport,
    A07Report,
    AmeldingSubmitReceipt,
    SkatteetatenAmeldingError,
    _parse_error,
    _parse_json_decimal,
    _pkg_client,
    _pkg_sleep,
    avstemming_base_url,
    innrapportering_base_url,
    logger,
    tilbakemelding_base_url,
)

# Cap A-melding API payloads to prevent memory exhaustion on oversized responses.
_MAX_AMELDING_RESPONSE_BYTES = 5 * 1024 * 1024
_MAX_A07_REPORT_BYTES = 25 * 1024 * 1024


async def submit_amelding(
    token: str,
    *,
    periode: str,
    opplysningspliktig: str,
    json_payload: dict[str, Any],
    idempotency_key: str,
    settings: Settings | None = None,
) -> AmeldingSubmitReceipt:
    """POST ``/v1/innsending/{periode}/{opplysningspliktig}`` with OpenAPI 3.0.3 JSON."""
    safe_periode = safe_path_segment(periode, label="periode", error_cls=SkatteetatenAmeldingError)
    safe_orgnr = safe_orgnr_segment(opplysningspliktig, error_cls=SkatteetatenAmeldingError)
    safe_idem = validate_header_value(
        idempotency_key, label="idempotency_key", error_cls=SkatteetatenAmeldingError
    )
    url = f"{innrapportering_base_url(settings)}/innsending/{safe_periode}/{safe_orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "idempotencyKey": safe_idem,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body_bytes = json.dumps(json_payload, ensure_ascii=False).encode("utf-8")
    try:
        async with _pkg_client() as client:
            response = await send_bounded_request(
                client,
                "POST",
                url,
                content=body_bytes,
                headers=headers,
                max_bytes=_MAX_AMELDING_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.warning(
            "Skatteetaten A-melding POST /innsending/{periode}/{orgnr} response exceeded %d bytes",
            err.max_bytes,
        )
        raise SkatteetatenAmeldingError(
            "Svaret fra Skatteetaten ved innsending av a-melding var for stort.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A-melding POST /innsending/{periode}/{orgnr} transport error: %s",
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å nå Skatteetatens tjeneste for a-melding."
        ) from err

    if not (200 <= response.status_code < 300):
        raise _parse_error(
            response, method="POST", endpoint_template="/innsending/{periode}/{orgnr}"
        )

    try:
        body: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved innsending av a-melding.",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat fra Skatteetaten ved innsending av a-melding.",
            status_code=response.status_code,
        )
    forsendelses_id = (
        clean_scalar_text(
            body.get("forsendelseId") or body.get("forsendelsesId") or body.get("id"),
            max_len=128,
        )
        or ""
    )
    if not forsendelses_id:
        raise SkatteetatenAmeldingError(
            "Skatteetaten returnerte ingen forsendelseId etter innsending av a-melding.",
            status_code=response.status_code,
        )
    dialog_id = clean_scalar_text(body.get("dialogId"), max_len=128)
    meldings_id = clean_scalar_text(body.get("meldingsId"), max_len=128)
    raw_status = (clean_scalar_text(body.get("status"), max_len=64) or "sendt").lower()
    mapped = "godkjent" if raw_status in {"godkjent", "accepted"} else "sendt"
    return AmeldingSubmitReceipt(
        forsendelses_id=forsendelses_id,
        dialog_id=dialog_id,
        status=mapped,
        meldings_id=meldings_id,
    )


async def fetch_a03_feedback(
    token: str,
    *,
    forsendelses_id: str,
    meldings_id: str | None = None,
    settings: Settings | None = None,
) -> A03Feedback:
    """GET ``/v1/forsendelser/{forsendelseId}`` on Skatteetaten's Tilbakemelding API."""
    safe_id = safe_path_segment(
        forsendelses_id, label="forsendelses_id", error_cls=SkatteetatenAmeldingError
    )
    url = f"{tilbakemelding_base_url(settings)}/forsendelser/{safe_id}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _pkg_client() as client:
            response = await send_bounded_request(
                client,
                "GET",
                url,
                headers=headers,
                max_bytes=_MAX_AMELDING_RESPONSE_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.warning(
            "Skatteetaten A-melding GET /forsendelser/{id} response exceeded %d bytes",
            err.max_bytes,
        )
        raise SkatteetatenAmeldingError(
            "Tilbakemeldingen (A03) fra Skatteetaten var for stor.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A-melding GET /forsendelser/{id} transport error: %s",
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente tilbakemelding (A03) fra Skatteetaten."
        ) from err

    if not (200 <= response.status_code < 300):
        raise _parse_error(response, method="GET", endpoint_template="/forsendelser/{id}")

    try:
        body: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved henting av A03-tilbakemelding.",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for A03-tilbakemelding.",
            status_code=response.status_code,
        )

    return parse_a03_feedback(
        body,
        forsendelses_id=forsendelses_id,
        raw_bytes=response.content,
        meldings_id=meldings_id,
    )


def _empty_a07_report(*, reference: str | None, status: str) -> A07Report:
    """Zero-total A07 report when Skatteetaten reports ``INGEN_DATA`` / HTTP 204."""
    return A07Report(
        reference=reference,
        sum_gross=ZERO,
        sum_forskuddstrekk=ZERO,
        sum_aga=ZERO,
        sum_aga_basis=ZERO,
        months=(),
        raw={
            "avstemmingsreferanse": reference,
            "status": status,
            "maaneder": [],
        },
    )


def _parse_a07_order_response(response: httpx.Response) -> tuple[str, str]:
    """Parse ``BestillingRespons`` (``{"id": "<uuid>", "status": "..."}``)."""
    try:
        body: Any = _parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved bestilling av avstemmingsrapport (A07).",
            status_code=response.status_code,
        ) from err
    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat ved bestilling av avstemmingsrapport (A07).",
            status_code=response.status_code,
        )
    order_id = clean_scalar_text(body.get("id"), max_len=128) or ""
    order_status = (clean_scalar_text(body.get("status"), max_len=64) or "").upper()
    if not order_id or not order_status:
        raise SkatteetatenAmeldingError(
            "Skatteetaten returnerte mangelfull bestillingsstatus for avstemmingsrapport (A07).",
            status_code=response.status_code,
        )
    return order_id, order_status


async def _order_and_fetch_a07(
    token: str,
    *,
    opplysningspliktig: str,
    year: int,
    month_from: int,
    month_to: int,
    uten_inntektsmottakere: bool,
    log_kind: str,
    settings: Settings | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Order, poll, and download one A07 report JSON from ``avstemmingsrapport-amelding-api``.

    Returns ``(order_id, None)`` when Skatteetaten reports ``INGEN_DATA`` or
    answers HTTP 204, or ``(order_id, body_dict)`` once ``status == "KLAR"``.
    """
    safe_orgnr = safe_orgnr_segment(opplysningspliktig, error_cls=SkatteetatenAmeldingError)
    root = avstemming_base_url(settings)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    order_payload = {
        "opplysningspliktig": safe_orgnr,
        "oensketInntektsaar": year,
        "oensketPeriodeFra": month_from,
        "oensketPeriodeTil": month_to,
        "utenInntektsmottakere": uten_inntektsmottakere,
    }
    try:
        async with _pkg_client() as client:
            order_resp = await send_bounded_request(
                client,
                "POST",
                f"{root}/bestillinger",
                json=order_payload,
                headers=headers,
                max_bytes=_MAX_AMELDING_RESPONSE_BYTES,
            )
            if order_resp.status_code == 429:
                err = _parse_error(order_resp, method="POST", endpoint_template="/bestillinger")
                raise SkatteetatenAmeldingError(
                    "For mange samtidige bestillinger av avstemmingsrapport (A07) hos "
                    "Skatteetaten. Vent et øyeblikk og prøv igjen.",
                    status_code=429,
                    code=err.code or "RATE_LIMITED",
                    correlation_id=err.correlation_id,
                )
            if not (200 <= order_resp.status_code < 300):
                raise _parse_error(order_resp, method="POST", endpoint_template="/bestillinger")

            order_id, order_status = _parse_a07_order_response(order_resp)
            safe_order_id = safe_path_segment(
                order_id, label="order_id", error_cls=SkatteetatenAmeldingError
            )

            for delay in _A07_POLL_DELAYS:
                if order_status != "OPPRETTES":
                    break
                await _pkg_sleep(delay)
                poll_resp = await send_bounded_request(
                    client,
                    "GET",
                    f"{root}/bestillinger/{safe_order_id}",
                    headers=headers,
                    max_bytes=_MAX_AMELDING_RESPONSE_BYTES,
                )
                if not (200 <= poll_resp.status_code < 300):
                    raise _parse_error(
                        poll_resp, method="GET", endpoint_template="/bestillinger/{id}"
                    )
                _, order_status = _parse_a07_order_response(poll_resp)

            if order_status == "OPPRETTES":
                logger.warning(
                    "Skatteetaten A07 %s still pending after %d polls",
                    log_kind,
                    len(_A07_POLL_DELAYS),
                )
                raise SkatteetatenAmeldingError(
                    "Avstemmingsrapporten (A07) er fortsatt under utarbeidelse hos "
                    "Skatteetaten. Prøv igjen om et øyeblikk.",
                    status_code=504,
                    code="A07_TIMEOUT",
                )
            if order_status == "INGEN_DATA":
                return order_id, None
            if order_status == "FEILET":
                logger.warning("Skatteetaten A07 %s order returned status=FEILET", log_kind)
                raise SkatteetatenAmeldingError(
                    "Skatteetaten klarte ikke å generere avstemmingsrapport (A07) for "
                    "valgt periode.",
                    status_code=502,
                    code="A07_FEILET",
                )
            if order_status != "KLAR":
                safe_status = safe_error_code(order_status)
                logger.warning(
                    "Skatteetaten A07 %s order returned unexpected status=%s",
                    log_kind,
                    safe_status or "-",
                )
                raise SkatteetatenAmeldingError(
                    f"Uventet bestillingsstatus for avstemmingsrapport (A07): "
                    f"{safe_status or 'ukjent'}.",
                    status_code=502,
                    code=safe_status,
                )

            report_resp = await send_bounded_request(
                client,
                "GET",
                f"{root}/rapporter/{safe_order_id}",
                headers=headers,
                max_bytes=_MAX_A07_REPORT_BYTES,
            )
    except ResponseTooLargeError as err:
        logger.warning(
            "Skatteetaten A07 %s response exceeded %d bytes",
            log_kind,
            err.max_bytes,
        )
        raise SkatteetatenAmeldingError(
            "Avstemmingsrapporten (A07) fra Skatteetaten var for stor.",
            status_code=502,
        ) from err
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A07 %s transport error: %s",
            log_kind,
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente avstemmingsrapport (A07) fra Skatteetaten."
        ) from err

    if report_resp.status_code == 204:
        return order_id, None
    if not (200 <= report_resp.status_code < 300):
        raise _parse_error(report_resp, method="GET", endpoint_template="/rapporter/{id}")

    try:
        body: Any = _parse_json_decimal(report_resp)
    except (UnicodeDecodeError, ValueError, RecursionError) as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved henting av avstemmingsrapport (A07).",
            status_code=report_resp.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07).",
            status_code=report_resp.status_code,
        )
    return order_id, body


async def fetch_a07_reconciliation(
    token: str,
    *,
    opplysningspliktig: str,
    year: int,
    month_from: int,
    month_to: int,
    settings: Settings | None = None,
) -> A07Report:
    """Order, poll, and fetch official A07 avstemmingsrapport via Skatteetaten's v1 API.

    Follows ``skatteetaten/avstemmingsrapport-amelding-api`` v1.0.2:
    1. ``POST /bestillinger`` with ``utenInntektsmottakere=True`` (data minimization:
       reconciliation only requires company totals, never per-employee national IDs).
    2. Poll ``GET /bestillinger/{id}`` while ``status == "OPPRETTES"``.
    3. Return zero totals on ``INGEN_DATA`` (or HTTP 204 from ``/rapporter/{id}``),
       so reconciliation accurately compares ``0.00`` reported against ``LONN``.
    4. Fetch ``GET /rapporter/{id}`` and parse ``A07AOrdningenAvstemmingsinformasjon``.
    """
    safe_orgnr = safe_orgnr_segment(opplysningspliktig, error_cls=SkatteetatenAmeldingError)
    order_id, body = await _order_and_fetch_a07(
        token,
        opplysningspliktig=safe_orgnr,
        year=year,
        month_from=month_from,
        month_to=month_to,
        uten_inntektsmottakere=True,
        log_kind="reconciliation",
        settings=settings,
    )
    if body is None:
        return _empty_a07_report(reference=order_id, status="INGEN_DATA")
    return _parse_a07_report(body, reference=order_id, expected_orgnr=safe_orgnr)


def _empty_a07_detailed_report(
    *,
    reference: str | None,
    opplysningspliktig: str,
    year: int,
    month_from: int,
    month_to: int,
    status: str,
) -> A07DetailedReport:
    return A07DetailedReport(
        reference=reference,
        opplysningspliktig_orgnr=opplysningspliktig,
        virksomhet_orgnr=None,
        aga_zone=None,
        year=year,
        month_from=month_from,
        month_to=month_to,
        sum_gross=ZERO,
        sum_forskuddstrekk=ZERO,
        sum_aga=ZERO,
        sum_aga_basis=ZERO,
        recipients=(),
        months=(),
        safe_raw={
            "avstemmingsreferanse": reference,
            "status": status,
            "antall_inntektsmottakere": 0,
            "maaneder": [],
        },
    )


async def fetch_a07_detailed(
    token: str,
    *,
    opplysningspliktig: str,
    year: int,
    month_from: int,
    month_to: int,
    settings: Settings | None = None,
) -> A07DetailedReport:
    """Order, poll, and fetch detailed A07 with per-employee ``inntektsmottakere``.

    Uses ``utenInntektsmottakere=False`` on ``avstemmingsrapport-amelding-api`` v1.0.2
    so Skatteetaten includes employee identifiers, employments (``arbeidsforhold``),
    incomes, and withholding tax. Employee ``fnr`` and names are NEVER logged.
    """
    safe_orgnr = safe_orgnr_segment(opplysningspliktig, error_cls=SkatteetatenAmeldingError)
    order_id, body = await _order_and_fetch_a07(
        token,
        opplysningspliktig=safe_orgnr,
        year=year,
        month_from=month_from,
        month_to=month_to,
        uten_inntektsmottakere=False,
        log_kind="detailed",
        settings=settings,
    )
    if body is None:
        return _empty_a07_detailed_report(
            reference=order_id,
            opplysningspliktig=safe_orgnr,
            year=year,
            month_from=month_from,
            month_to=month_to,
            status="INGEN_DATA",
        )

    parsed = parse_a07_detailed_json(body, reference=order_id, expected_orgnr=safe_orgnr)
    if parsed.year is None or parsed.month_from is None or parsed.month_to is None:
        return A07DetailedReport(
            reference=parsed.reference,
            opplysningspliktig_orgnr=parsed.opplysningspliktig_orgnr,
            virksomhet_orgnr=parsed.virksomhet_orgnr,
            aga_zone=parsed.aga_zone,
            year=parsed.year if parsed.year is not None else year,
            month_from=parsed.month_from if parsed.month_from is not None else month_from,
            month_to=parsed.month_to if parsed.month_to is not None else month_to,
            sum_gross=parsed.sum_gross,
            sum_forskuddstrekk=parsed.sum_forskuddstrekk,
            sum_aga=parsed.sum_aga,
            sum_aga_basis=parsed.sum_aga_basis,
            recipients=parsed.recipients,
            months=parsed.months,
            safe_raw=parsed.safe_raw,
        )
    return parsed
