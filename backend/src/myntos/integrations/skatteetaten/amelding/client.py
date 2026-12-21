"""HTTP client operations for Skatteetaten A-melding (A02 submit, A03 feedback, A07 fetch)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from myntos.core.config import Settings
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.skatteetaten._common import parse_iso_date as _parse_date

from .a07_parser import _parse_a07_report, parse_a07_detailed_json
from .types import (
    _A07_POLL_DELAYS,
    A03Feedback,
    A03PaymentInfo,
    A07DetailedReport,
    A07Report,
    AmeldingSubmitReceipt,
    SkatteetatenAmeldingError,
    _parse_error,
    _parse_json_decimal,
    _pkg_client,
    _pkg_sleep,
    avstemming_base_url,
    base_url,
    logger,
)


async def submit_amelding(
    token: str,
    *,
    periode: str,
    opplysningspliktig: str,
    xml_payload: str,
    idempotency_key: str,
    settings: Settings | None = None,
) -> AmeldingSubmitReceipt:
    """POST ``/innsending/{periode}/{opplysningspliktig}`` with canonical A02 XML."""
    url = (
        f"{base_url(settings)}/innsending/"
        f"{quote(periode, safe='')}/{quote(opplysningspliktig, safe='')}"
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "idempotencyKey": idempotency_key,
        "Content-Type": "application/xml",
        "Accept": "application/json",
    }
    try:
        async with _pkg_client() as client:
            response = await client.post(url, content=xml_payload.encode("utf-8"), headers=headers)
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A-melding POST /innsending/{periode}/{orgnr} transport error: %s",
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å nå Skatteetatens tjeneste for a-melding."
        ) from err

    if response.status_code >= 400:
        raise _parse_error(
            response, method="POST", endpoint_template="/innsending/{periode}/{orgnr}"
        )

    try:
        body: Any = _parse_json_decimal(response)
    except ValueError as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved innsending av a-melding.",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat fra Skatteetaten ved innsending av a-melding.",
            status_code=response.status_code,
        )
    forsendelses_id = str(
        body.get("forsendelsesId") or body.get("forsendelseId") or body.get("id") or ""
    ).strip()
    if not forsendelses_id:
        raise SkatteetatenAmeldingError(
            "Skatteetaten returnerte ingen forsendelsesId etter innsending av a-melding.",
            status_code=response.status_code,
        )
    dialog_id = str(body["dialogId"]).strip() if body.get("dialogId") else None
    raw_status = str(body.get("status") or "sendt").strip().lower()
    mapped = "godkjent" if raw_status in {"godkjent", "accepted"} else "sendt"
    return AmeldingSubmitReceipt(
        forsendelses_id=forsendelses_id,
        dialog_id=dialog_id,
        status=mapped,
    )


async def fetch_a03_feedback(
    token: str,
    *,
    forsendelses_id: str,
    settings: Settings | None = None,
) -> A03Feedback:
    """GET ``/forsendelser/{forsendelses_id}`` and parse A03 status and payment info."""
    url = f"{base_url(settings)}/forsendelser/{quote(forsendelses_id, safe='')}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _pkg_client() as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A-melding GET /forsendelser/{id} transport error: %s",
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente tilbakemelding (A03) fra Skatteetaten."
        ) from err

    if response.status_code >= 400:
        raise _parse_error(response, method="GET", endpoint_template="/forsendelser/{id}")

    try:
        body: Any = _parse_json_decimal(response)
    except ValueError as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved henting av A03-tilbakemelding.",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for A03-tilbakemelding.",
            status_code=response.status_code,
        )

    raw_code = str(body.get("status") or body.get("tilbakemeldingsstatus") or "").strip()
    low = raw_code.lower()
    if low in {"godkjent", "ok", "accepted", "godkjent_med_advarsel", "ferdig_godkjent"}:
        norm_status = "godkjent"
    elif low in {"avvist", "feilet", "rejected", "error"}:
        norm_status = "avvist"
    else:
        norm_status = "sendt"

    raw_pay = body.get("betalingsinformasjon")
    pay_obj: dict[str, Any] = raw_pay if isinstance(raw_pay, dict) else {}

    def _pay_str(*keys: str) -> str | None:
        for k in keys:
            val = pay_obj.get(k)
            if val:
                return str(val).strip()
        return None

    payment = A03PaymentInfo(
        kontonummer=_pay_str("kontonummer", "konto"),
        forskuddstrekk_kid=_pay_str("forskuddstrekkKid", "kidForskuddstrekk"),
        forskuddstrekk_forfall=_parse_date(
            pay_obj.get("forskuddstrekkForfallsdato")
            or pay_obj.get("forskuddstrekkForfall")
            or pay_obj.get("forfallsdatoForskuddstrekk")
        ),
        aga_kid=_pay_str("arbeidsgiveravgiftKid", "kidArbeidsgiveravgift", "agaKid"),
        aga_forfall=_parse_date(
            pay_obj.get("arbeidsgiveravgiftForfallsdato")
            or pay_obj.get("agaForfall")
            or pay_obj.get("forfallsdatoArbeidsgiveravgift")
        ),
    )

    raw_msgs = body.get("avvik") or body.get("meldinger") or body.get("tilbakemeldinger") or []
    messages: list[dict[str, str]] = []
    if isinstance(raw_msgs, list):
        for item in raw_msgs:
            if not isinstance(item, dict):
                continue
            messages.append(
                {
                    "alvorlighetsgrad": str(
                        item.get("alvorlighetsgrad") or item.get("severity") or "info"
                    ),
                    "kode": str(item.get("kode") or item.get("id") or ""),
                    "beskrivelse": str(
                        item.get("beskrivelse") or item.get("melding") or item.get("tekst") or ""
                    ),
                }
            )

    return A03Feedback(
        forsendelses_id=forsendelses_id,
        status=norm_status,
        status_code=raw_code or None,
        payment=payment,
        messages=tuple(messages),
        raw_bytes=response.content,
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
    except ValueError as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved bestilling av avstemmingsrapport (A07).",
            status_code=response.status_code,
        ) from err
    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat ved bestilling av avstemmingsrapport (A07).",
            status_code=response.status_code,
        )
    order_id = str(body.get("id") or "").strip()
    order_status = str(body.get("status") or "").strip().upper()
    if not order_id or not order_status:
        raise SkatteetatenAmeldingError(
            "Skatteetaten returnerte mangelfull bestillingsstatus for avstemmingsrapport (A07).",
            status_code=response.status_code,
        )
    return order_id, order_status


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
    root = avstemming_base_url(settings)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    order_payload = {
        "opplysningspliktig": opplysningspliktig,
        "oensketInntektsaar": year,
        "oensketPeriodeFra": month_from,
        "oensketPeriodeTil": month_to,
        "utenInntektsmottakere": True,
    }
    try:
        async with _pkg_client() as client:
            order_resp = await client.post(
                f"{root}/bestillinger",
                json=order_payload,
                headers=headers,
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
            if order_resp.status_code >= 400:
                raise _parse_error(order_resp, method="POST", endpoint_template="/bestillinger")

            order_id, order_status = _parse_a07_order_response(order_resp)

            for delay in _A07_POLL_DELAYS:
                if order_status != "OPPRETTES":
                    break
                await _pkg_sleep(delay)
                poll_resp = await client.get(
                    f"{root}/bestillinger/{quote(order_id, safe='')}",
                    headers=headers,
                )
                if poll_resp.status_code >= 400:
                    raise _parse_error(
                        poll_resp, method="GET", endpoint_template="/bestillinger/{id}"
                    )
                _, order_status = _parse_a07_order_response(poll_resp)

            if order_status == "OPPRETTES":
                logger.warning(
                    "Skatteetaten A07 reconciliation still pending after %d polls",
                    len(_A07_POLL_DELAYS),
                )
                raise SkatteetatenAmeldingError(
                    "Avstemmingsrapporten (A07) er fortsatt under utarbeidelse hos "
                    "Skatteetaten. Prøv igjen om et øyeblikk.",
                    status_code=504,
                    code="A07_TIMEOUT",
                )
            if order_status == "INGEN_DATA":
                return _empty_a07_report(reference=order_id, status="INGEN_DATA")
            if order_status == "FEILET":
                logger.warning("Skatteetaten A07 reconciliation order returned status=FEILET")
                raise SkatteetatenAmeldingError(
                    "Skatteetaten klarte ikke å generere avstemmingsrapport (A07) for "
                    "valgt periode.",
                    status_code=502,
                    code="A07_FEILET",
                )
            if order_status != "KLAR":
                logger.warning(
                    "Skatteetaten A07 reconciliation returned unexpected status=%s",
                    order_status,
                )
                raise SkatteetatenAmeldingError(
                    f"Uventet bestillingsstatus for avstemmingsrapport (A07): {order_status}.",
                    status_code=502,
                    code=order_status,
                )

            report_resp = await client.get(
                f"{root}/rapporter/{quote(order_id, safe='')}",
                headers=headers,
            )
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A07 reconciliation transport error: %s",
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente avstemmingsrapport (A07) fra Skatteetaten."
        ) from err

    if report_resp.status_code == 204:
        return _empty_a07_report(reference=order_id, status="INGEN_DATA")
    if report_resp.status_code >= 400:
        raise _parse_error(report_resp, method="GET", endpoint_template="/rapporter/{id}")

    try:
        body: Any = _parse_json_decimal(report_resp)
    except ValueError as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved henting av avstemmingsrapport (A07).",
            status_code=report_resp.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07).",
            status_code=report_resp.status_code,
        )

    return _parse_a07_report(body, reference=order_id)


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
    root = avstemming_base_url(settings)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    order_payload = {
        "opplysningspliktig": opplysningspliktig,
        "oensketInntektsaar": year,
        "oensketPeriodeFra": month_from,
        "oensketPeriodeTil": month_to,
        "utenInntektsmottakere": False,
    }
    try:
        async with _pkg_client() as client:
            order_resp = await client.post(
                f"{root}/bestillinger",
                json=order_payload,
                headers=headers,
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
            if order_resp.status_code >= 400:
                raise _parse_error(order_resp, method="POST", endpoint_template="/bestillinger")

            order_id, order_status = _parse_a07_order_response(order_resp)

            for delay in _A07_POLL_DELAYS:
                if order_status != "OPPRETTES":
                    break
                await _pkg_sleep(delay)
                poll_resp = await client.get(
                    f"{root}/bestillinger/{quote(order_id, safe='')}",
                    headers=headers,
                )
                if poll_resp.status_code >= 400:
                    raise _parse_error(
                        poll_resp, method="GET", endpoint_template="/bestillinger/{id}"
                    )
                _, order_status = _parse_a07_order_response(poll_resp)

            if order_status == "OPPRETTES":
                logger.warning(
                    "Skatteetaten A07 detailed fetch still pending after %d polls",
                    len(_A07_POLL_DELAYS),
                )
                raise SkatteetatenAmeldingError(
                    "Avstemmingsrapporten (A07) er fortsatt under utarbeidelse hos "
                    "Skatteetaten. Prøv igjen om et øyeblikk.",
                    status_code=504,
                    code="A07_TIMEOUT",
                )
            if order_status == "INGEN_DATA":
                return _empty_a07_detailed_report(
                    reference=order_id,
                    opplysningspliktig=opplysningspliktig,
                    year=year,
                    month_from=month_from,
                    month_to=month_to,
                    status="INGEN_DATA",
                )
            if order_status == "FEILET":
                logger.warning("Skatteetaten A07 detailed order returned status=FEILET")
                raise SkatteetatenAmeldingError(
                    "Skatteetaten klarte ikke å generere avstemmingsrapport (A07) for "
                    "valgt periode.",
                    status_code=502,
                    code="A07_FEILET",
                )
            if order_status != "KLAR":
                logger.warning(
                    "Skatteetaten A07 detailed order returned unexpected status=%s",
                    order_status,
                )
                raise SkatteetatenAmeldingError(
                    f"Uventet bestillingsstatus for avstemmingsrapport (A07): {order_status}.",
                    status_code=502,
                    code=order_status,
                )

            report_resp = await client.get(
                f"{root}/rapporter/{quote(order_id, safe='')}",
                headers=headers,
            )
    except httpx.HTTPError as err:
        logger.warning(
            "Skatteetaten A07 detailed transport error: %s",
            type(err).__name__,
        )
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente avstemmingsrapport (A07) fra Skatteetaten."
        ) from err

    if report_resp.status_code == 204:
        return _empty_a07_detailed_report(
            reference=order_id,
            opplysningspliktig=opplysningspliktig,
            year=year,
            month_from=month_from,
            month_to=month_to,
            status="INGEN_DATA",
        )
    if report_resp.status_code >= 400:
        raise _parse_error(report_resp, method="GET", endpoint_template="/rapporter/{id}")

    try:
        body: Any = _parse_json_decimal(report_resp)
    except ValueError as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved henting av avstemmingsrapport (A07).",
            status_code=report_resp.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07).",
            status_code=report_resp.status_code,
        )

    parsed = parse_a07_detailed_json(body, reference=order_id)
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
