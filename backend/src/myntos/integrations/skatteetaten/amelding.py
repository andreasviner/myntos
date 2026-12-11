"""Skatteetaten A-melding API HTTP client (A02 submission, A03 feedback, A07 reconciliation).

Uses Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resources
``ske-innrapportering-amelding`` and ``ske-avstemmingsinformasjon-amelding``).

Endpoints:
- ``POST /innsending/{periode}/{opplysningspliktig}`` with ``idempotencyKey`` header:
  submits the canonical A02 XML (or JSON) payload and returns ``forsendelsesId``.
- ``GET /forsendelser/{forsendelsesId}``: retrieves A03 processing status,
  validation messages, and ``betalingsinformasjon`` (KID, account ``76940524802``,
  forskuddstrekk & AGA due dates).
- Avstemmingsrapport A-melding API (``skatteetaten/avstemmingsrapport-amelding-api``
  v1.0.2, hosted at ``https://ameldingavstemmingsrapport.api.skatteetaten.no/v1``
  in production and ``https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1``
  in test):
  1. ``POST /bestillinger`` with ``Bestilling`` JSON (``utenInntektsmottakere=True``).
  2. ``GET /bestillinger/{id}`` polling while ``status == "OPPRETTES"``.
  3. ``GET /rapporter/{id}`` returning ``A07AOrdningenAvstemmingsinformasjon`` JSON
     (or ``INGEN_DATA`` / HTTP 204 when no submissions exist for the period).

Neither employee fødselsnummer nor raw XML/A03/A07 personal payloads are ever logged.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from myntos.core.config import Settings, get_settings
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.altinn import systemregister

SCOPE = "skatteetaten:innrapporteringamelding"
RESOURCE = systemregister.AMELDING_RESOURCE
AVSTEMMING_RESOURCE = systemregister.AMELDING_AVSTEMMING_RESOURCE
_BASE_PATH = "/api/amelding/v1"
_AVSTEMMING_PROD_BASE_URL = "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1"
_AVSTEMMING_TEST_BASE_URL = "https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1"
_HTTP_TIMEOUT = httpx.Timeout(45.0, connect=10.0)
_A07_POLL_DELAYS: tuple[float, ...] = (
    0.4,
    0.6,
    1.0,
    1.5,
    2.0,
    2.0,
    2.0,
    2.0,
    2.0,
    2.0,
    2.0,
    2.0,
)


def _client() -> httpx.AsyncClient:
    """Seam for tests to supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


async def _sleep(seconds: float) -> None:
    """Seam for tests to avoid real wall-clock waiting while polling A07 orders."""
    await asyncio.sleep(seconds)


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
        or (cfg.skatteetaten_amelding_avstemming_api_base_url or "").strip()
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


def avstemming_base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Avstemmingsrapport A-melding (A07) API base URL.

    Skatteetaten serves Avstemmingsrapport A-melding on dedicated hosts separate
    from ``api.skatteetaten.no`` (which returns HTTP 404 for ``/api/amelding/v1``):
    - Prod: ``https://ameldingavstemmingsrapport.api.skatteetaten.no/v1``
    - Test: ``https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1``
    """
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_amelding_avstemming_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    amelding_override = (cfg.skatteetaten_amelding_api_base_url or "").strip().rstrip("/")
    if amelding_override:
        host = (urlparse(amelding_override).hostname or "").lower()
        if "ameldingavstemmingsrapport" in host:
            return amelding_override
        if host.endswith(("skatteetaten-test.no", "sits.no")):
            return _AVSTEMMING_TEST_BASE_URL
        if host.endswith("skatteetaten.no"):
            return _AVSTEMMING_PROD_BASE_URL
        # Custom non-Skatteetaten override (e.g. test harness URL https://amelding.test).
        return amelding_override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenAmeldingNotConfiguredError(
            "Skatteetaten A-melding API er ikke konfigurert på denne installasjonen."
        )
    host = (urlparse(raw).hostname or "").lower()
    if "test" in host or host.endswith("sits.no"):
        return _AVSTEMMING_TEST_BASE_URL
    return _AVSTEMMING_PROD_BASE_URL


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


def _parse_a07_aga_block(aga: dict[str, Any]) -> tuple[Decimal, Decimal]:
    """Extract ``(aga_basis, computed_aga)`` from an A07 ``Arbeidsgiveravgift`` object."""
    basis = ZERO
    computed_aga = ZERO
    for key in ("loennOgGodtgjoerelse", "tilskuddOgPremieTilPensjon"):
        rows = aga.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            grunnlag = _dec(row.get("avgiftsgrunnlagBeloep"))
            sats = _dec(row.get("prosentsatsForAvgiftsberegning"))
            basis += grunnlag
            computed_aga += (grunnlag * sats / Decimal("100")).quantize(Decimal("0.01"))

    utenl = aga.get("utenlandskeMedSaerskiltProsentsats")
    if isinstance(utenl, dict):
        grunnlag = _dec(utenl.get("avgiftsgrunnlagBeloep"))
        sats = _dec(utenl.get("prosentsatsForAvgiftsberegning"))
        basis += grunnlag
        computed_aga += (grunnlag * sats / Decimal("100")).quantize(Decimal("0.01"))

    fradrag_sone = aga.get("fradragIGrunnlagetForSone")
    if isinstance(fradrag_sone, list):
        for row in fradrag_sone:
            if not isinstance(row, dict):
                continue
            fradrag = abs(_dec(row.get("avgiftsfradragBeloep")))
            sats = _dec(row.get("prosentsatsForAvgiftsberegning"))
            basis -= fradrag
            computed_aga -= (fradrag * sats / Decimal("100")).quantize(Decimal("0.01"))

    fradrag_utenl = aga.get("fradragIGrunnlagetForUtenlandsk")
    if isinstance(fradrag_utenl, dict):
        fradrag = abs(_dec(fradrag_utenl.get("avgiftsfradragBeloep")))
        sats = _dec(fradrag_utenl.get("prosentsatsForAvgiftsberegning"))
        basis -= fradrag
        computed_aga -= (fradrag * sats / Decimal("100")).quantize(Decimal("0.01"))

    if basis == ZERO and aga.get("samletGrunnlagUnderOpplysningsplikt") is not None:
        basis = _dec(aga.get("samletGrunnlagUnderOpplysningsplikt"))

    return basis.quantize(Decimal("0.01")), computed_aga.quantize(Decimal("0.01"))


def _parse_a07_report(body: dict[str, Any], *, reference: str | None) -> A07Report:
    """Parse Skatteetaten's ``A07AOrdningenAvstemmingsinformasjon`` payload into totals.

    Preserves strict ``Decimal`` arithmetic and strips all identifying fields
    (company/sender names, orgnrs, employee data) from ``raw``.
    """
    mottatt = body.get("mottatt")
    if not isinstance(mottatt, dict):
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07): mangler «mottatt»-feltet.",
            status_code=200,
        )

    oppgave = mottatt.get("oppgave")
    oppgave_dict: dict[str, Any] = oppgave if isinstance(oppgave, dict) else {}
    betaling = oppgave_dict.get("betalingsinformasjon")
    betaling_dict: dict[str, Any] = betaling if isinstance(betaling, dict) else {}

    # Prefer Skatteetaten's pre-aggregated ``oppsummerteVirksomheter`` across all
    # underenheter; fall back to summing individual ``virksomhet`` entries only
    # when ``oppsummerteVirksomheter`` is absent (never double-count both).
    oppsummert = oppgave_dict.get("oppsummerteVirksomheter")
    units: list[dict[str, Any]] = []
    if isinstance(oppsummert, dict):
        units = [oppsummert]
    else:
        raw_virksomheter = oppgave_dict.get("virksomhet")
        if isinstance(raw_virksomheter, list):
            units = [v for v in raw_virksomheter if isinstance(v, dict)]

    sum_gross = ZERO
    sum_tax_from_units = ZERO
    sum_aga_basis = ZERO
    computed_aga = ZERO

    for unit in units:
        raw_inntekter = unit.get("inntekt")
        if isinstance(raw_inntekter, list):
            for item in raw_inntekter:
                if not isinstance(item, dict):
                    continue
                # Include salary/wage incomes (``loennsinntekt``) or untyped entries;
                # skip non-employer public/pension/business benefit subtypes if present.
                has_other_subtype = any(
                    item.get(k) is not None
                    for k in ("ytelseFraOffentlige", "pensjonEllerTrygd", "naeringsinntekt")
                )
                if item.get("loennsinntekt") is not None or not has_other_subtype:
                    sum_gross += _dec(item.get("beloep"))

        raw_trekk = unit.get("forskuddstrekk")
        if isinstance(raw_trekk, list):
            for item in raw_trekk:
                if not isinstance(item, dict):
                    continue
                sum_tax_from_units += _dec(item.get("beloep"))

        raw_aga = unit.get("arbeidsgiveravgift")
        if isinstance(raw_aga, dict):
            unit_basis, unit_aga = _parse_a07_aga_block(raw_aga)
            sum_aga_basis += unit_basis
            computed_aga += unit_aga

    # Skatteetaten reports forskuddstrekk as negative in A-melding; normalise to
    # positive withheld tax magnitude so it matches account 2600 credit directly.
    if betaling_dict.get("sumForskuddstrekk") is not None:
        sum_tax = abs(_dec(betaling_dict.get("sumForskuddstrekk")))
    else:
        sum_tax = abs(sum_tax_from_units)

    if betaling_dict.get("sumArbeidsgiveravgift") is not None:
        sum_aga = _dec(betaling_dict.get("sumArbeidsgiveravgift"))
    else:
        sum_aga = computed_aga

    # Build zero-PII monthly summary from active (non-replaced, non-rejected) submissions.
    months: list[A07MonthlyRow] = []
    opplysningspliktig_obj = mottatt.get("opplysningspliktig")
    raw_subs = (
        opplysningspliktig_obj.get("innsendinger")
        if isinstance(opplysningspliktig_obj, dict)
        else None
    )
    if isinstance(raw_subs, list):
        replaced_ids = {
            str(sub["erstatterMeldingsId"]).strip()
            for sub in raw_subs
            if isinstance(sub, dict) and sub.get("erstatterMeldingsId")
        }
        by_period: dict[str, tuple[Decimal, Decimal]] = {}
        for sub in raw_subs:
            if not isinstance(sub, dict):
                continue
            msg_id = str(sub.get("meldingsId") or "").strip()
            if msg_id and msg_id in replaced_ids:
                continue
            sub_status = str(sub.get("status") or "").strip().lower()
            if sub_status in {"avvist", "feilet", "rejected", "error"}:
                continue
            period_label = str(sub.get("kalendermaaned") or "").strip()
            if not period_label:
                continue
            tot = sub.get("mottattAvgiftOgTrekkTotalt")
            if not isinstance(tot, dict):
                continue
            prev_tax, prev_aga = by_period.get(period_label, (ZERO, ZERO))
            by_period[period_label] = (
                prev_tax + abs(_dec(tot.get("sumForskuddstrekk"))),
                prev_aga + _dec(tot.get("sumArbeidsgiveravgift")),
            )
        for period_label in sorted(by_period):
            m_tax, m_aga = by_period[period_label]
            months.append(
                A07MonthlyRow(
                    period=period_label,
                    gross=ZERO,
                    forskuddstrekk=m_tax.quantize(Decimal("0.01")),
                    aga=m_aga.quantize(Decimal("0.01")),
                    aga_basis=ZERO,
                )
            )

    safe_raw: dict[str, Any] = {
        "avstemmingsreferanse": reference,
        "avstemmingstidspunkt": str(mottatt.get("avstemmingstidspunkt") or "").strip() or None,
        "fom_kalendermaaned": str(mottatt.get("fomKalendermaaned") or "").strip() or None,
        "tom_kalendermaaned": str(mottatt.get("tomKalendermaaned") or "").strip() or None,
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
        reference=reference,
        sum_gross=sum_gross.quantize(Decimal("0.01")),
        sum_forskuddstrekk=sum_tax.quantize(Decimal("0.01")),
        sum_aga=sum_aga.quantize(Decimal("0.01")),
        sum_aga_basis=sum_aga_basis.quantize(Decimal("0.01")),
        months=tuple(months),
        raw=safe_raw,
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
        async with _client() as client:
            order_resp = await client.post(
                f"{root}/bestillinger",
                json=order_payload,
                headers=headers,
            )
            if order_resp.status_code == 429:
                err = _parse_error(order_resp)
                raise SkatteetatenAmeldingError(
                    "For mange samtidige bestillinger av avstemmingsrapport (A07) hos "
                    "Skatteetaten. Vent et øyeblikk og prøv igjen.",
                    status_code=429,
                    code=err.code or "RATE_LIMITED",
                )
            if order_resp.status_code >= 400:
                raise _parse_error(order_resp)

            order_id, order_status = _parse_a07_order_response(order_resp)

            for delay in _A07_POLL_DELAYS:
                if order_status != "OPPRETTES":
                    break
                await _sleep(delay)
                poll_resp = await client.get(
                    f"{root}/bestillinger/{quote(order_id, safe='')}",
                    headers=headers,
                )
                if poll_resp.status_code >= 400:
                    raise _parse_error(poll_resp)
                _, order_status = _parse_a07_order_response(poll_resp)

            if order_status == "OPPRETTES":
                raise SkatteetatenAmeldingError(
                    "Avstemmingsrapporten (A07) er fortsatt under utarbeidelse hos "
                    "Skatteetaten. Prøv igjen om et øyeblikk.",
                    status_code=504,
                    code="A07_TIMEOUT",
                )
            if order_status == "INGEN_DATA":
                return _empty_a07_report(reference=order_id, status="INGEN_DATA")
            if order_status == "FEILET":
                raise SkatteetatenAmeldingError(
                    "Skatteetaten klarte ikke å generere avstemmingsrapport (A07) for "
                    "valgt periode.",
                    status_code=502,
                    code="A07_FEILET",
                )
            if order_status != "KLAR":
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
        raise SkatteetatenAmeldingError(
            "Klarte ikke å hente avstemmingsrapport (A07) fra Skatteetaten."
        ) from err

    if report_resp.status_code == 204:
        return _empty_a07_report(reference=order_id, status="INGEN_DATA")
    if report_resp.status_code >= 400:
        raise _parse_error(report_resp)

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
