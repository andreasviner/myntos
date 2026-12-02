"""Skatteetaten A-melding API HTTP client (A02 submission, A03 feedback, A07 reconciliation).

Uses Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resources
``ske-innrapportering-amelding`` and ``ske-avstemmingsinformasjon-amelding``).

Endpoints:
- ``POST /innsending/{periode}/{opplysningspliktig}`` with ``idempotencyKey`` header:
  submits the canonical A02 XML (or JSON) payload and returns ``forsendelsesId``.
- ``GET /forsendelser/{forsendelsesId}``: retrieves A03 processing status,
  validation messages, and ``betalingsinformasjon`` (KID, account ``76940524802``,
  forskuddstrekk & AGA due dates).
- ``GET /avstemming/{opplysningspliktig}?fraPeriode=YYYY-MM&tilPeriode=YYYY-MM``:
  fetches the official A07 avstemmingsrapport totals for ledger reconciliation.

Neither employee fødselsnummer nor raw XML/A03 payloads are ever logged.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

import httpx

from myntos.core.config import Settings, get_settings
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.altinn import systemregister

SCOPE = "skatteetaten:innrapporteringamelding"
RESOURCE = systemregister.AMELDING_RESOURCE
AVSTEMMING_RESOURCE = systemregister.AMELDING_AVSTEMMING_RESOURCE
_BASE_PATH = "/api/amelding/v1"
_HTTP_TIMEOUT = httpx.Timeout(45.0, connect=10.0)


def _client() -> httpx.AsyncClient:
    """Seam for tests to supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


class SkatteetatenAmeldingError(Exception):
    """Skatteetaten refused or failed an A-melding API request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class SkatteetatenAmeldingNotConfiguredError(SkatteetatenAmeldingError):
    """Skatteetaten A-melding base URL is not configured on this deployment."""


@dataclass(frozen=True)
class AmeldingSubmitReceipt:
    forsendelses_id: str
    dialog_id: str | None = None
    status: str = "sendt"


@dataclass(frozen=True)
class A03PaymentInfo:
    kontonummer: str | None = None
    forskuddstrekk_kid: str | None = None
    forskuddstrekk_forfall: date | None = None
    aga_kid: str | None = None
    aga_forfall: date | None = None


@dataclass(frozen=True)
class A03Feedback:
    forsendelses_id: str
    status: str  # "godkjent" | "avvist" | "sendt"
    status_code: str | None
    payment: A03PaymentInfo
    messages: tuple[dict[str, str], ...]
    raw_bytes: bytes


@dataclass(frozen=True)
class A07MonthlyRow:
    period: str
    gross: Decimal
    forskuddstrekk: Decimal
    aga: Decimal
    aga_basis: Decimal


@dataclass(frozen=True)
class A07Report:
    reference: str | None
    sum_gross: Decimal
    sum_forskuddstrekk: Decimal
    sum_aga: Decimal
    sum_aga_basis: Decimal
    months: tuple[A07MonthlyRow, ...]
    raw: dict[str, Any]


def is_configured(settings: Settings | None = None) -> bool:
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_amelding_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_amelding_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenAmeldingNotConfiguredError(
            "Skatteetaten A-melding API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_BASE_PATH}"


def _dec(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        return ZERO
    try:
        dec = Decimal(str(value).strip().replace(",", "."))
        if not dec.is_finite() or abs(dec.adjusted()) > 15:
            return ZERO
        return dec.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return ZERO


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


def _parse_json_decimal(response: httpx.Response) -> Any:
    return json.loads(response.text, parse_float=Decimal)


def _parse_error(response: httpx.Response) -> SkatteetatenAmeldingError:
    code: str | None = None
    message = f"Skatteetaten A-melding API svarte HTTP {response.status_code}."
    try:
        payload: Any = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        raw_code = payload.get("kode") or payload.get("code")
        raw_msg = payload.get("melding") or payload.get("message")
        if isinstance(raw_code, str) and raw_code.strip():
            code = raw_code.strip()
        if isinstance(raw_msg, str) and raw_msg.strip():
            message = raw_msg.strip()
    return SkatteetatenAmeldingError(message, status_code=response.status_code, code=code)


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
        async with _client() as client:
            response = await client.post(url, content=xml_payload.encode("utf-8"), headers=headers)
    except httpx.HTTPError as err:
        raise SkatteetatenAmeldingError(
            "Klarte ikke å nå Skatteetatens tjeneste for a-melding."
        ) from err

    if response.status_code >= 400:
        raise _parse_error(response)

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
        async with _client() as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as err:
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente tilbakemelding (A03) fra Skatteetaten."
        ) from err

    if response.status_code >= 400:
        raise _parse_error(response)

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


async def fetch_a07_reconciliation(
    token: str,
    *,
    opplysningspliktig: str,
    year: int,
    month_from: int,
    month_to: int,
    settings: Settings | None = None,
) -> A07Report:
    """GET ``/avstemming/{opplysningspliktig}`` for official A07 reconciliation totals."""
    url = f"{base_url(settings)}/avstemming/{quote(opplysningspliktig, safe='')}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    params = {
        "fraPeriode": f"{year:04d}-{month_from:02d}",
        "tilPeriode": f"{year:04d}-{month_to:02d}",
    }
    try:
        async with _client() as client:
            response = await client.get(url, params=params, headers=headers)
    except httpx.HTTPError as err:
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente avstemmingsrapport (A07) fra Skatteetaten."
        ) from err

    if response.status_code >= 400:
        raise _parse_error(response)

    try:
        body: Any = _parse_json_decimal(response)
    except ValueError as err:
        raise SkatteetatenAmeldingError(
            "Uventet svar fra Skatteetaten ved henting av avstemmingsrapport (A07).",
            status_code=response.status_code,
        ) from err

    if not isinstance(body, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07).",
            status_code=response.status_code,
        )

    # Skatteetaten reports forskuddstrekk as negative in A-melding; normalise to
    # positive withheld tax magnitude so it matches account 2600 credit directly.
    sum_gross = _dec(body.get("sumLoenn") or body.get("sumBruttoloenn") or body.get("sumInntekt"))
    raw_tax = _dec(body.get("sumForskuddstrekk"))
    sum_tax = abs(raw_tax)
    sum_aga = _dec(body.get("sumArbeidsgiveravgift"))
    sum_aga_basis = _dec(
        body.get("sumArbeidsgiveravgiftGrunnlag") or body.get("arbeidsgiveravgiftsgrunnlag")
    )

    months: list[A07MonthlyRow] = []
    raw_months = body.get("maaneder") or body.get("perioder") or []
    if isinstance(raw_months, list):
        for entry in raw_months:
            if not isinstance(entry, dict):
                continue
            period_label = str(entry.get("kalendermaaned") or entry.get("periode") or "").strip()
            if not period_label:
                continue
            months.append(
                A07MonthlyRow(
                    period=period_label,
                    gross=_dec(entry.get("sumLoenn") or entry.get("bruttoloenn")),
                    forskuddstrekk=abs(
                        _dec(entry.get("sumForskuddstrekk") or entry.get("forskuddstrekk"))
                    ),
                    aga=_dec(entry.get("sumArbeidsgiveravgift") or entry.get("arbeidsgiveravgift")),
                    aga_basis=_dec(
                        entry.get("sumArbeidsgiveravgiftGrunnlag")
                        or entry.get("arbeidsgiveravgiftsgrunnlag")
                    ),
                )
            )

    if sum_gross == ZERO and sum_tax == ZERO and sum_aga == ZERO and months:
        sum_gross = sum((m.gross for m in months), ZERO)
        sum_tax = sum((m.forskuddstrekk for m in months), ZERO)
        sum_aga = sum((m.aga for m in months), ZERO)
        sum_aga_basis = sum((m.aga_basis for m in months), ZERO)

    ref = str(body.get("avstemmingsreferanse") or body.get("referanse") or "").strip() or None
    # Serialise Decimal values to strings in ``raw`` so it is JSON-column safe.
    safe_raw: dict[str, Any] = {
        "avstemmingsreferanse": ref,
        "maaneder": [
            {
                "periode": m.period,
                "sum_gross": f"{m.gross:.2f}",
                "sum_forskuddstrekk": f"{m.forskuddstrekk:.2f}",
                "sum_aga": f"{m.aga:.2f}",
                "sum_aga_basis": f"{m.aga_basis:.2f}",
            }
            for m in months
        ],
    }
    return A07Report(
        reference=ref,
        sum_gross=sum_gross,
        sum_forskuddstrekk=sum_tax,
        sum_aga=sum_aga,
        sum_aga_basis=sum_aga_basis,
        months=tuple(months),
        raw=safe_raw,
    )
