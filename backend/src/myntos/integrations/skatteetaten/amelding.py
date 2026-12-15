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
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlparse
from xml.etree import ElementTree as ET
from xml.parsers import expat

import httpx

from myntos.core.config import Settings, get_settings
from myntos.core.xml_safe import DeclarationRefusedError, local_name, parse_xml_bytes
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten._common import parse_error_payload
from myntos.integrations.skatteetaten._common import parse_iso_date as _parse_date

SCOPE = "skatteetaten:innrapporteringamelding"
RESOURCE = systemregister.AMELDING_RESOURCE
AVSTEMMING_RESOURCE = systemregister.AMELDING_AVSTEMMING_RESOURCE
MAX_A07_FILE_BYTES = 25 * 1024 * 1024
_BASE_PATH = "/api/amelding/v1"
_AVSTEMMING_PROD_BASE_URL = "https://ameldingavstemmingsrapport.api.skatteetaten.no/v1"
_AVSTEMMING_TEST_BASE_URL = "https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1"
_HTTP_TIMEOUT = httpx.Timeout(45.0, connect=10.0)
_VALID_EMPLOYMENT_TYPES: frozenset[str] = frozenset(
    {
        "ordinaertArbeidsforhold",
        "maritimtArbeidsforhold",
        "frilanserOppdragstakerHonorarPersonerMm",
        "pensjonEllerAndreTyperYtelseUtenAnsettelsesforhold",
    }
)
_VALID_AGA_ZONES: frozenset[str] = frozenset({"1", "1a", "2", "3", "4", "4a", "5"})
_YEAR_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_ORGNR_DIGITS_RE = re.compile(r"^[0-9]{9}$")
_XML_LIST_TAGS: frozenset[str] = frozenset(
    {
        "virksomhet",
        "inntektsmottaker",
        "arbeidsforhold",
        "inntekt",
        "forskuddstrekk",
        "innsendinger",
        "innsending",
        "loennOgGodtgjoerelse",
        "tilskuddOgPremieTilPensjon",
        "fradragIGrunnlagetForSone",
        "avgiftPerSone",
        "refusjonArbeidsgiveravgift",
        "sumForskuddstrekkPerLoennsutbetalingsdato",
    }
)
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


@dataclass(frozen=True)
class A07ImportedEmployment:
    """One employment relationship (``arbeidsforhold``) extracted from an A07 report."""

    arbeidsforhold_id: str
    employment_type: str
    start_date: date | None
    end_date: date | None
    end_reason: str | None
    occupation_code: str | None
    fte_percent: Decimal
    hours_per_week: Decimal
    remuneration_type: str
    working_time_scheme: str


@dataclass(frozen=True)
class A07ImportedRecipient:
    """One income recipient extracted from A07. ``fnr`` must NEVER be logged or exposed."""

    fnr: str
    full_name: str | None
    employments: tuple[A07ImportedEmployment, ...]
    gross_total: Decimal
    feriepenger_basis: Decimal
    forskuddstrekk: Decimal
    otp_amount: Decimal


@dataclass(frozen=True)
class A07DetailedReport:
    """Detailed A07 report including per-employee records and zero-PII ``safe_raw``."""

    reference: str | None
    opplysningspliktig_orgnr: str | None
    virksomhet_orgnr: str | None
    aga_zone: str | None
    year: int | None
    month_from: int | None
    month_to: int | None
    sum_gross: Decimal
    sum_forskuddstrekk: Decimal
    sum_aga: Decimal
    sum_aga_basis: Decimal
    recipients: tuple[A07ImportedRecipient, ...]
    months: tuple[A07MonthlyRow, ...]
    safe_raw: dict[str, Any]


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


def _parse_json_decimal(response: httpx.Response) -> Any:
    return json.loads(response.text, parse_float=Decimal)


def _parse_error(response: httpx.Response) -> SkatteetatenAmeldingError:
    parsed = parse_error_payload(
        response,
        default_message=f"Skatteetaten A-melding API svarte HTTP {response.status_code}.",
    )
    return SkatteetatenAmeldingError(
        parsed.message, status_code=response.status_code, code=parsed.code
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
    months = _parse_a07_months(mottatt)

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


# --- Detailed A07 parsing (JSON + XML) and live fetch with inntektsmottakere ------------


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _parse_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "ja"}:
        return True
    if text in {"false", "0", "no", "nei"}:
        return False
    return default


def _clean_orgnr(value: Any) -> str | None:
    if value is None:
        return None
    digits = re.sub(r"\s+", "", str(value))
    if _ORGNR_DIGITS_RE.match(digits):
        return digits
    return None


def _parse_year_month(value: Any) -> tuple[int, int] | None:
    if value is None:
        return None
    m = _YEAR_MONTH_RE.match(str(value).strip())
    if not m:
        return None
    yr = int(m.group(1))
    mo = int(m.group(2))
    if 2000 <= yr <= 2100 and 1 <= mo <= 12:
        return yr, mo
    return None


def _clean_aga_zone(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    return cleaned if cleaned in _VALID_AGA_ZONES else None


def _parse_a07_aga_block_detailed(aga: dict[str, Any]) -> tuple[Decimal, Decimal, str | None]:
    """Extract ``(aga_basis, computed_aga, first_zone)`` from A07 or A02 AGA blocks."""
    basis, computed_aga = _parse_a07_aga_block(aga)
    first_zone: str | None = None

    for key in ("loennOgGodtgjoerelse", "tilskuddOgPremieTilPensjon"):
        for row in _as_dict_list(aga.get(key)):
            if first_zone is None:
                first_zone = _clean_aga_zone(row.get("sone"))

    # A02-style XML exports carry <avgiftPerSone> / <refusjonArbeidsgiveravgift>.
    avgift_per_sone = _as_dict_list(aga.get("avgiftPerSone"))
    if avgift_per_sone and basis == ZERO and computed_aga == ZERO:
        for row in avgift_per_sone:
            if first_zone is None:
                first_zone = _clean_aga_zone(row.get("sone"))
            grunnlag = _dec(row.get("avgiftsgrunnlag"))
            basis += grunnlag
            if row.get("beregnetAvgift") is not None:
                computed_aga += _dec(row.get("beregnetAvgift"))
            else:
                sats = _dec(row.get("prosentsats"))
                computed_aga += (grunnlag * sats / Decimal("100")).quantize(Decimal("0.01"))
        for ref_row in _as_dict_list(aga.get("refusjonArbeidsgiveravgift")):
            basis -= abs(_dec(ref_row.get("avgiftsgrunnlag")))
            computed_aga -= abs(_dec(ref_row.get("refundertAvgift")))

    return basis.quantize(Decimal("0.01")), computed_aga.quantize(Decimal("0.01")), first_zone


def _extract_innsendinger(opplysningspliktig_obj: Any) -> list[dict[str, Any]]:
    """Normalise both JSON lists and XML wrapper/repeated ``innsendinger`` nodes."""
    if not isinstance(opplysningspliktig_obj, dict):
        return []
    raw_subs = opplysningspliktig_obj.get("innsendinger")
    out: list[dict[str, Any]] = []
    for entry in _as_dict_list(raw_subs):
        nested = entry.get("innsending")
        if nested is not None:
            out.extend(_as_dict_list(nested))
        else:
            out.append(entry)
    return out


def _parse_a07_months(mottatt: dict[str, Any]) -> list[A07MonthlyRow]:
    """Build zero-PII monthly summary from active (non-replaced, non-rejected) submissions."""
    raw_subs = _extract_innsendinger(mottatt.get("opplysningspliktig"))
    if not raw_subs:
        return []

    replaced_ids = {
        str(sub["erstatterMeldingsId"]).strip()
        for sub in raw_subs
        if sub.get("erstatterMeldingsId")
    }
    by_period: dict[str, tuple[Decimal, Decimal]] = {}
    for sub in raw_subs:
        msg_id = str(sub.get("meldingsId") or "").strip()
        if msg_id and msg_id in replaced_ids:
            continue
        sub_status = str(sub.get("status") or "").strip().lower()
        if sub_status in {"avvist", "feilet", "rejected", "error"}:
            continue
        period_label = str(sub.get("kalendermaaned") or "").strip()
        if not period_label:
            continue
        # Zero-salary A-meldinger (active employments only) may omit the totals
        # block; still record the confirmed calendar month with 0.00 kr.
        tot = sub.get("mottattAvgiftOgTrekkTotalt")
        tot_dict = tot if isinstance(tot, dict) else {}
        prev_tax, prev_aga = by_period.get(period_label, (ZERO, ZERO))
        by_period[period_label] = (
            prev_tax + abs(_dec(tot_dict.get("sumForskuddstrekk"))),
            prev_aga + _dec(tot_dict.get("sumArbeidsgiveravgift")),
        )

    return [
        A07MonthlyRow(
            period=period_label,
            gross=ZERO,
            forskuddstrekk=m_tax.quantize(Decimal("0.01")),
            aga=m_aga.quantize(Decimal("0.01")),
            aga_basis=ZERO,
        )
        for period_label, (m_tax, m_aga) in sorted(by_period.items())
    ]


def _extract_recipient_name(item: dict[str, Any]) -> str | None:
    raw_direct = item.get("navn")
    if isinstance(raw_direct, str) and raw_direct.strip():
        return raw_direct.strip()[:255]
    ident = item.get("identifiserendeInformasjon")
    if isinstance(ident, dict):
        raw_ident_name = ident.get("navn")
        if isinstance(raw_ident_name, str) and raw_ident_name.strip():
            return raw_ident_name.strip()[:255]
        first = str(ident.get("fornavn") or "").strip()
        last = str(ident.get("etternavn") or "").strip()
        combined = " ".join(part for part in (first, last) if part)
        if combined:
            return combined[:255]
    first = str(item.get("fornavn") or "").strip()
    last = str(item.get("etternavn") or "").strip()
    combined = " ".join(part for part in (first, last) if part)
    return combined[:255] if combined else None


def _parse_employment(raw: dict[str, Any]) -> A07ImportedEmployment:
    af_id = str(raw.get("arbeidsforholdId") or raw.get("arbeidsforholdID") or "").strip()[:64]
    raw_type = str(raw.get("typeArbeidsforhold") or "").strip()
    employment_type = raw_type if raw_type in _VALID_EMPLOYMENT_TYPES else "ordinaertArbeidsforhold"
    start_dt = _parse_date(raw.get("startdato"))
    end_dt = _parse_date(raw.get("sluttdato"))
    end_reason = str(raw.get("aarsakTilSluttdato") or "").strip()[:64] or None

    raw_occ = str(raw.get("yrke") or "").strip()
    occ_digits = re.sub(r"\s+", "", raw_occ)
    occupation_code = occ_digits if len(occ_digits) == 7 and occ_digits.isdigit() else None

    raw_fte = raw.get("stillingsprosent")
    if raw_fte is not None and str(raw_fte).strip() != "":
        parsed_fte = _dec(raw_fte)
        fte_percent = parsed_fte if ZERO <= parsed_fte <= Decimal("100.00") else Decimal("100.00")
    else:
        fte_percent = Decimal("100.00")

    raw_hours = raw.get("antallTimerPerUkeSomEnFullStillingTilsvarer")
    if raw_hours is None:
        raw_hours = raw.get("antallTimerPrUkeSomEnFullStillingTilsvarer")
    if raw_hours is None:
        raw_hours = raw.get("antallTimerPrUke")
    if raw_hours is not None and str(raw_hours).strip() != "":
        parsed_hours = _dec(raw_hours)
        hours_per_week = (
            parsed_hours if ZERO < parsed_hours <= Decimal("168.00") else Decimal("37.50")
        )
    else:
        hours_per_week = Decimal("37.50")

    remuneration = str(raw.get("avloenningstype") or "fastloenn").strip()[:32] or "fastloenn"
    working_scheme = str(raw.get("arbeidstidsordning") or "ikkeSkift").strip()[:32] or "ikkeSkift"

    return A07ImportedEmployment(
        arbeidsforhold_id=af_id,
        employment_type=employment_type,
        start_date=start_dt,
        end_date=end_dt,
        end_reason=end_reason,
        occupation_code=occupation_code,
        fte_percent=fte_percent.quantize(Decimal("0.01")),
        hours_per_week=hours_per_week.quantize(Decimal("0.01")),
        remuneration_type=remuneration,
        working_time_scheme=working_scheme,
    )


def _merge_employment(
    prev: A07ImportedEmployment, newer: A07ImportedEmployment
) -> A07ImportedEmployment:
    """Merge duplicate records of the same ``arbeidsforhold_id``, keeping the richest data."""
    return A07ImportedEmployment(
        arbeidsforhold_id=prev.arbeidsforhold_id or newer.arbeidsforhold_id,
        employment_type=newer.employment_type or prev.employment_type,
        start_date=prev.start_date or newer.start_date,
        end_date=newer.end_date or prev.end_date,
        end_reason=newer.end_reason or prev.end_reason,
        occupation_code=newer.occupation_code or prev.occupation_code,
        fte_percent=newer.fte_percent,
        hours_per_week=newer.hours_per_week,
        remuneration_type=newer.remuneration_type or prev.remuneration_type,
        working_time_scheme=newer.working_time_scheme or prev.working_time_scheme,
    )


def _is_wage_income_item(item: dict[str, Any]) -> bool:
    has_other_subtype = any(
        item.get(k) is not None
        for k in ("ytelseFraOffentlige", "pensjonEllerTrygd", "naeringsinntekt")
    )
    return item.get("loennsinntekt") is not None or not has_other_subtype


def _parse_recipient_incomes(item: dict[str, Any]) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return ``(gross_total, feriepenger_basis, forskuddstrekk_signed, otp_amount)``."""
    gross = ZERO
    fp_basis = ZERO
    for inc in _as_dict_list(item.get("inntekt")):
        if not _is_wage_income_item(inc):
            continue
        amt = _dec(inc.get("beloep"))
        gross += amt
        if _parse_bool(inc.get("inngaarIGrunnlagForFeriepenger"), default=False):
            fp_basis += amt

    raw_tax = ZERO
    for trekk in _as_dict_list(item.get("forskuddstrekk")):
        raw_tax += _dec(trekk.get("beloep"))

    otp = ZERO
    for otp_key in ("otp", "tilskuddTilPensjon", "premieTilPensjonsordning"):
        raw_otp = item.get(otp_key)
        if isinstance(raw_otp, dict):
            otp += abs(_dec(raw_otp.get("beloep")))
        elif isinstance(raw_otp, list):
            for entry in raw_otp:
                if isinstance(entry, dict):
                    otp += abs(_dec(entry.get("beloep")))
                else:
                    otp += abs(_dec(entry))
        elif raw_otp is not None:
            otp += abs(_dec(raw_otp))

    return (
        gross.quantize(Decimal("0.01")),
        fp_basis.quantize(Decimal("0.01")),
        raw_tax.quantize(Decimal("0.01")),
        otp.quantize(Decimal("0.01")),
    )


def parse_a07_detailed_json(
    body: dict[str, Any], *, reference: str | None = None
) -> A07DetailedReport:
    """Parse Skatteetaten's ``A07AOrdningenAvstemmingsinformasjon`` JSON with recipients.

    Extracts ``opplysningspliktig_orgnr``, ``virksomhet_orgnr``, ``aga_zone``,
    period bounds, company totals (without double-counting ``oppsummerteVirksomheter``
    and per-``virksomhet`` entries), per-employee ``inntektsmottaker`` records, and a
    strictly zero-PII ``safe_raw`` snapshot.
    """
    mottatt_raw = body.get("mottatt")
    if isinstance(mottatt_raw, dict):
        mottatt = mottatt_raw
    elif isinstance(body.get("Leveranse"), dict):
        mottatt = body["Leveranse"]
    elif isinstance(body.get("leveranse"), dict):
        mottatt = body["leveranse"]
    elif isinstance(body.get("oppgave"), dict):
        mottatt = body
    else:
        raise SkatteetatenAmeldingError(
            "Uventet svarformat for avstemmingsrapport (A07): mangler «mottatt»-feltet.",
            status_code=200,
        )

    opplysningspliktig_obj = mottatt.get("opplysningspliktig")
    opplysningspliktig_orgnr = (
        _clean_orgnr(opplysningspliktig_obj.get("norskIdentifikator"))
        if isinstance(opplysningspliktig_obj, dict)
        else None
    )

    oppgave = mottatt.get("oppgave")
    oppgave_dict: dict[str, Any] = oppgave if isinstance(oppgave, dict) else {}
    betaling = oppgave_dict.get("betalingsinformasjon")
    betaling_dict: dict[str, Any] = betaling if isinstance(betaling, dict) else {}
    oppsummering = oppgave_dict.get("oppsummering")
    oppsummering_dict: dict[str, Any] = oppsummering if isinstance(oppsummering, dict) else {}

    oppsummert = oppgave_dict.get("oppsummerteVirksomheter")
    virksomheter = _as_dict_list(oppgave_dict.get("virksomhet"))

    virksomhet_orgnr: str | None = None
    for v in virksomheter:
        org = _clean_orgnr(v.get("norskIdentifikator"))
        if org is not None:
            virksomhet_orgnr = org
            break

    # Collect per-employee records from virksomhet[] (falling back to oppsummerteVirksomheter
    # or oppgave if no virksomhet carries inntektsmottaker[]). Merge duplicates by fnr.
    raw_recipients: list[dict[str, Any]] = []
    for v in virksomheter:
        raw_recipients.extend(_as_dict_list(v.get("inntektsmottaker")))
    if not raw_recipients and isinstance(oppsummert, dict):
        raw_recipients.extend(_as_dict_list(oppsummert.get("inntektsmottaker")))
    if not raw_recipients:
        raw_recipients.extend(_as_dict_list(oppgave_dict.get("inntektsmottaker")))

    rec_order: list[str] = []
    rec_names: dict[str, str | None] = {}
    rec_employments: dict[str, list[A07ImportedEmployment]] = {}
    rec_af_index: dict[str, dict[str, int]] = {}
    rec_totals: dict[str, list[Decimal]] = {}  # [gross, fp_basis, tax, otp]

    for raw_rec in raw_recipients:
        raw_fnr = str(raw_rec.get("norskIdentifikator") or "").replace(" ", "").replace("-", "")
        raw_fnr = raw_fnr.strip()
        if not raw_fnr:
            continue
        if raw_fnr not in rec_totals:
            rec_order.append(raw_fnr)
            rec_names[raw_fnr] = None
            rec_employments[raw_fnr] = []
            rec_af_index[raw_fnr] = {}
            rec_totals[raw_fnr] = [ZERO, ZERO, ZERO, ZERO]

        name = _extract_recipient_name(raw_rec)
        if name and not rec_names[raw_fnr]:
            rec_names[raw_fnr] = name

        for raw_af in _as_dict_list(raw_rec.get("arbeidsforhold")):
            parsed_af = _parse_employment(raw_af)
            if parsed_af.arbeidsforhold_id and parsed_af.arbeidsforhold_id in rec_af_index[raw_fnr]:
                idx = rec_af_index[raw_fnr][parsed_af.arbeidsforhold_id]
                rec_employments[raw_fnr][idx] = _merge_employment(
                    rec_employments[raw_fnr][idx], parsed_af
                )
            else:
                if parsed_af.arbeidsforhold_id:
                    rec_af_index[raw_fnr][parsed_af.arbeidsforhold_id] = len(
                        rec_employments[raw_fnr]
                    )
                rec_employments[raw_fnr].append(parsed_af)

        gross, fp_basis, tax_signed, otp = _parse_recipient_incomes(raw_rec)
        rec_totals[raw_fnr][0] += gross
        rec_totals[raw_fnr][1] += fp_basis
        rec_totals[raw_fnr][2] += tax_signed
        rec_totals[raw_fnr][3] += otp

    recipients = tuple(
        A07ImportedRecipient(
            fnr=fnr,
            full_name=rec_names[fnr],
            employments=tuple(rec_employments[fnr]),
            gross_total=rec_totals[fnr][0].quantize(Decimal("0.01")),
            feriepenger_basis=rec_totals[fnr][1].quantize(Decimal("0.01")),
            forskuddstrekk=abs(rec_totals[fnr][2]).quantize(Decimal("0.01")),
            otp_amount=rec_totals[fnr][3].quantize(Decimal("0.01")),
        )
        for fnr in rec_order
    )

    # Aggregate company totals without double-counting oppsummerteVirksomheter vs virksomhet[].
    summary_units: list[dict[str, Any]] = (
        [oppsummert] if isinstance(oppsummert, dict) else virksomheter
    )
    sum_gross = ZERO
    sum_tax_from_units = ZERO
    sum_aga_basis = ZERO
    computed_aga = ZERO
    aga_zone: str | None = None

    for unit in summary_units:
        unit_inntekter = _as_dict_list(unit.get("inntekt"))
        if unit_inntekter:
            for item in unit_inntekter:
                if _is_wage_income_item(item):
                    sum_gross += _dec(item.get("beloep"))
        else:
            for rec in _as_dict_list(unit.get("inntektsmottaker")):
                rec_gross, _, _, _ = _parse_recipient_incomes(rec)
                sum_gross += rec_gross

        unit_trekk = _as_dict_list(unit.get("forskuddstrekk"))
        if unit_trekk:
            for item in unit_trekk:
                sum_tax_from_units += _dec(item.get("beloep"))
        else:
            for rec in _as_dict_list(unit.get("inntektsmottaker")):
                for trekk in _as_dict_list(rec.get("forskuddstrekk")):
                    sum_tax_from_units += _dec(trekk.get("beloep"))

        raw_aga = unit.get("arbeidsgiveravgift")
        if isinstance(raw_aga, dict):
            u_basis, u_aga, u_zone = _parse_a07_aga_block_detailed(raw_aga)
            sum_aga_basis += u_basis
            computed_aga += u_aga
            if aga_zone is None and u_zone is not None:
                aga_zone = u_zone

    # Check oppgave-level arbeidsgiveravgift (e.g. A02-style XML) if units had none.
    oppgave_aga = oppgave_dict.get("arbeidsgiveravgift")
    if isinstance(oppgave_aga, dict) and (
        (sum_aga_basis == ZERO and computed_aga == ZERO) or aga_zone is None
    ):
        o_basis, o_aga, o_zone = _parse_a07_aga_block_detailed(oppgave_aga)
        if sum_aga_basis == ZERO and computed_aga == ZERO:
            sum_aga_basis = o_basis
            computed_aga = o_aga
        if aga_zone is None and o_zone is not None:
            aga_zone = o_zone

    # If oppsummerteVirksomheter didn't report a zone, inspect individual virksomhet blocks.
    if aga_zone is None and isinstance(oppsummert, dict):
        for v in virksomheter:
            raw_v_aga = v.get("arbeidsgiveravgift")
            if isinstance(raw_v_aga, dict):
                _, _, v_zone = _parse_a07_aga_block_detailed(raw_v_aga)
                if v_zone is not None:
                    aga_zone = v_zone
                    break

    if sum_gross == ZERO:
        if oppsummering_dict.get("sumLoenn") is not None:
            sum_gross = _dec(oppsummering_dict.get("sumLoenn"))
        elif recipients:
            sum_gross = sum((r.gross_total for r in recipients), ZERO)

    per_payday_tax = _as_dict_list(betaling_dict.get("sumForskuddstrekkPerLoennsutbetalingsdato"))
    if betaling_dict.get("sumForskuddstrekk") is not None:
        sum_tax = abs(_dec(betaling_dict.get("sumForskuddstrekk")))
    elif per_payday_tax:
        sum_tax = abs(sum((_dec(row.get("beloep")) for row in per_payday_tax), ZERO))
    elif oppsummering_dict.get("sumForskuddstrekk") is not None:
        sum_tax = abs(_dec(oppsummering_dict.get("sumForskuddstrekk")))
    elif sum_tax_from_units != ZERO:
        sum_tax = abs(sum_tax_from_units)
    else:
        sum_tax = sum((r.forskuddstrekk for r in recipients), ZERO)

    if betaling_dict.get("sumArbeidsgiveravgift") is not None:
        sum_aga = _dec(betaling_dict.get("sumArbeidsgiveravgift"))
    elif oppsummering_dict.get("sumArbeidsgiveravgift") is not None:
        sum_aga = _dec(oppsummering_dict.get("sumArbeidsgiveravgift"))
    else:
        sum_aga = computed_aga

    if (
        sum_aga_basis == ZERO
        and oppsummering_dict.get("sumArbeidsgiveravgiftsgrunnlag") is not None
    ):
        sum_aga_basis = _dec(oppsummering_dict.get("sumArbeidsgiveravgiftsgrunnlag"))

    months = _parse_a07_months(mottatt)

    # Derive period bounds from fom/tomKalendermaaned, single kalendermaaned, or months[].
    year: int | None = None
    month_from: int | None = None
    month_to: int | None = None
    fom_ym = _parse_year_month(mottatt.get("fomKalendermaaned"))
    tom_ym = _parse_year_month(mottatt.get("tomKalendermaaned"))
    single_ym = _parse_year_month(mottatt.get("kalendermaaned"))
    if fom_ym is not None and tom_ym is not None and fom_ym[0] == tom_ym[0]:
        year = fom_ym[0]
        month_from = fom_ym[1]
        month_to = tom_ym[1]
    elif fom_ym is not None:
        year = fom_ym[0]
        month_from = fom_ym[1]
        month_to = tom_ym[1] if (tom_ym is not None and tom_ym[0] == fom_ym[0]) else fom_ym[1]
    elif single_ym is not None:
        year, month_from, month_to = single_ym[0], single_ym[1], single_ym[1]
    elif months:
        parsed_periods = [ym for m in months if (ym := _parse_year_month(m.period)) is not None]
        if parsed_periods:
            years = {y for y, _ in parsed_periods}
            if len(years) == 1:
                year = next(iter(years))
                month_from = min(mo for _, mo in parsed_periods)
                month_to = max(mo for _, mo in parsed_periods)

    # STRICTLY zero-PII: never store employee fnr, employee names, or orgnrs in safe_raw.
    safe_raw: dict[str, Any] = {
        "avstemmingsreferanse": reference,
        "avstemmingstidspunkt": str(mottatt.get("avstemmingstidspunkt") or "").strip() or None,
        "fom_kalendermaaned": str(mottatt.get("fomKalendermaaned") or "").strip() or None,
        "tom_kalendermaaned": str(mottatt.get("tomKalendermaaned") or "").strip() or None,
        "antall_inntektsmottakere": len(recipients),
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

    return A07DetailedReport(
        reference=reference,
        opplysningspliktig_orgnr=opplysningspliktig_orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        aga_zone=aga_zone,
        year=year,
        month_from=month_from,
        month_to=month_to,
        sum_gross=sum_gross.quantize(Decimal("0.01")),
        sum_forskuddstrekk=sum_tax.quantize(Decimal("0.01")),
        sum_aga=sum_aga.quantize(Decimal("0.01")),
        sum_aga_basis=sum_aga_basis.quantize(Decimal("0.01")),
        recipients=recipients,
        months=tuple(months),
        safe_raw=safe_raw,
    )


def _xml_element_to_data(element: ET.Element) -> Any:
    children = list(element)
    if not children:
        return (element.text or "").strip()

    result: dict[str, Any] = {}
    for child in children:
        tag = local_name(child.tag)
        value = _xml_element_to_data(child)
        if tag in _XML_LIST_TAGS:
            existing = result.get(tag)
            if isinstance(existing, list):
                existing.append(value)
            else:
                result[tag] = [value]
        elif tag in result:
            existing = result[tag]
            if isinstance(existing, list):
                existing.append(value)
            else:
                result[tag] = [existing, value]
        else:
            result[tag] = value
    return result


def parse_a07_xml(raw_bytes: bytes, *, reference: str | None = None) -> A07DetailedReport:
    """Parse an Altinn/Skatteetaten A07 XML document using XXE-hardened Expat."""
    if not raw_bytes or not raw_bytes.strip():
        raise SkatteetatenAmeldingError("A07-filen er tom.")
    if len(raw_bytes) > MAX_A07_FILE_BYTES:
        raise SkatteetatenAmeldingError("A07-filen er for stor (maks 25 MB).")

    try:
        cleaned = raw_bytes
        if cleaned.startswith(b"\xef\xbb\xbf"):
            cleaned = cleaned[3:]
        if not cleaned.startswith((b"\xff\xfe", b"\xfe\xff")):
            cleaned = cleaned.lstrip(b" \t\r\n")
        root = parse_xml_bytes(cleaned)
    except DeclarationRefusedError as err:
        raise SkatteetatenAmeldingError(
            "XML-filen inneholder DTD eller eksterne entiteter som ikke er tillatt av "
            "sikkerhetsgrunner."
        ) from err
    except expat.ExpatError as err:
        raise SkatteetatenAmeldingError("Ugyldig XML-format i A07-filen.") from err

    root_tag = local_name(root.tag)
    parsed = _xml_element_to_data(root)
    if not isinstance(parsed, dict):
        raise SkatteetatenAmeldingError("Uventet XML-struktur i A07-filen.")

    body: dict[str, Any] = {"mottatt": parsed} if root_tag == "mottatt" else parsed
    return parse_a07_detailed_json(body, reference=reference)


_AMELDING_PDF_MARKERS: tuple[str, ...] = (
    "a-melding",
    "amelding",
    "a-ordningen",
    "avstemmingsinformasjon",
    "avstemmingsrapport",
    "opplysningspliktig",
    "arbeidsgiveravgift",
    "forskuddstrekk",
    "tilbakemelding (a03)",
    "a07",
    "a03",
    "a02",
)

_NB_MONTHS: dict[str, int] = {
    "januar": 1,
    "jan": 1,
    "februar": 2,
    "feb": 2,
    "mars": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "mai": 5,
    "may": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "oktober": 10,
    "okt": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "desember": 12,
    "des": 12,
    "dec": 12,
}

_PDF_AMOUNT_TOKEN_RE = re.compile(
    r"(?<![\d.,/\-])"
    r"([+-]?\s*(?:\d{1,3}(?:[ .]\d{3})+|\d+)(?:,\d{1,2}|\.\d{1,2})?)"
    r"(?!\.\d{4}\b)"
    r"(?!-\d{2}\b)"
    r"(?!\s*%)"
    r"(?![\d,/]|\.\d)"
    r"\s*(?:kr\.?|nok)?",
    re.IGNORECASE,
)

# Payment/footer metadata keywords whose lines carry due dates, KIDs, or bank
# account numbers rather than reported payroll/AGA totals.
_PDF_PAYMENT_METADATA_KEYWORDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("forfall", re.compile(r"forfall", re.IGNORECASE)),
    ("frist", re.compile(r"frist", re.IGNORECASE)),
    ("kid", re.compile(r"\bkid\b", re.IGNORECASE)),
    ("kontonummer", re.compile(r"kontonummer", re.IGNORECASE)),
    ("konto", re.compile(r"konto(?:nr|nummer)?\b", re.IGNORECASE)),
)
_PDF_NON_AMOUNT_PREFIX_RE = re.compile(
    r"(?:\bkid|\bkonto(?:nr|nummer)?|\bsone|\borg\.?\s*nr\.?)[\s:#-]*$",
    re.IGNORECASE,
)
_PDF_NON_PERIOD_LINE_RE = re.compile(
    r"(?:forfall|frist|utskrevet|skrevet\s+ut|betaling|kvittering|sendt\s+dato)",
    re.IGNORECASE,
)
_PDF_DAY_OF_MONTH_PREFIX_RE = re.compile(r"\b\d{1,2}\.?\s*$")


def _parse_pdf_amount(raw: str) -> Decimal | None:
    """Parse a Norwegian or international currency string into a 2-decimal ``Decimal``."""
    cleaned = re.sub(r"[\s\u00a0\u202f]+", "", raw.strip().replace("\u2212", "-"))
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        # Assume Norwegian grouping: 125.000,50 -> 125000.50
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    elif cleaned.count(".") > 1:
        cleaned = cleaned.replace(".", "")
    elif "." in cleaned:
        head, tail = cleaned.split(".", 1)
        # 125.000 (3 trailing digits) is a thousands separator, not decimals.
        if len(tail) == 3 and tail.isdigit():
            cleaned = head + tail
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not dec.is_finite() or abs(dec.adjusted()) > 15:
        return None
    try:
        return dec.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _is_plausible_pdf_amount_token(raw_token: str, prefix: str) -> bool:
    """Reject KIDs, account numbers, org numbers, and zone indices masquerading as amounts."""
    if _PDF_NON_AMOUNT_PREFIX_RE.search(prefix):
        return False
    stripped = raw_token.strip().lstrip("+-").strip()
    has_decimal = "," in stripped or "." in stripped
    has_group_space = " " in stripped
    digits_only = re.sub(r"\D", "", stripped)
    # Bare 9+ digit integers without decimals or thousand spaces are almost
    # always KIDs, bank account numbers (11 digits), or org numbers (9 digits).
    if not has_decimal and not has_group_space and len(digits_only) >= 9:
        return False
    # Leading-zero multi-digit integers without decimals (e.g. KID 00012345).
    return not (not has_decimal and len(digits_only) >= 2 and digits_only.startswith("0"))


def _extract_pdf_labeled_amount(
    text: str,
    label_pattern: str,
    *,
    exclude_pattern: str | None = None,
) -> Decimal | None:
    """Find the last monetary figure following ``label_pattern`` on a non-metadata line."""
    normalized = text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2212", "-")
    label_re = re.compile(rf"(?:{label_pattern})", re.IGNORECASE)
    exclude_re = re.compile(exclude_pattern, re.IGNORECASE) if exclude_pattern else None
    label_lower = label_pattern.lower()
    active_meta_res = [
        pattern for keyword, pattern in _PDF_PAYMENT_METADATA_KEYWORDS if keyword not in label_lower
    ]
    for line in reversed(normalized.splitlines()):
        if exclude_re and exclude_re.search(line):
            continue
        if any(meta_re.search(line) for meta_re in active_meta_res):
            continue
        for label_match in reversed(list(label_re.finditer(line))):
            tail = line[label_match.end() :]
            matches = list(_PDF_AMOUNT_TOKEN_RE.finditer(tail))
            for match in reversed(matches):
                token = match.group(1)
                if not _is_plausible_pdf_amount_token(token, tail[: match.start()]):
                    continue
                parsed = _parse_pdf_amount(token)
                if parsed is not None:
                    return parsed
    return None


def _extract_pdf_months(text: str) -> list[tuple[int, int]]:
    """Extract sorted unique ``(year, month)`` periods from an A-melding / A07 PDF."""
    found: set[tuple[int, int]] = set()
    # Ignore footer/payment lines (due dates, print timestamps, payment receipts)
    # so e.g. «Forfallsdato: 2026-05-15» or «15. mai 2026» is never mistaken for
    # a reported A-melding period.
    period_lines = [ln for ln in text.splitlines() if not _PDF_NON_PERIOD_LINE_RE.search(ln)]
    period_text = "\n".join(period_lines)

    # 1. Explicit YYYY-MM ranges, e.g. «2026-01 til 2026-06» or «2026-01 - 2026-03».
    for m in re.finditer(
        r"\b(20\d{2})-(0[1-9]|1[0-2])(?!-\d{2}\b)"
        r"\s*(?:til|to|-|\u2013|\u2014)\s*"
        r"(20\d{2})-(0[1-9]|1[0-2])(?!-\d{2}\b)\b",
        period_text,
        re.IGNORECASE,
    ):
        y1, m1, y2, m2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        if y1 == y2 and 2020 <= y1 <= 2100 and m1 <= m2:
            for month in range(m1, m2 + 1):
                found.add((y1, month))

    # 2. Individual YYYY-MM tokens (e.g. «Kalendermåned: 2026-03» or innsendinger table),
    #    anchored with (?!-\d{2}\b) so full ISO dates (2026-05-15) are never sliced.
    for m in re.finditer(r"\b(20\d{2})-(0[1-9]|1[0-2])(?!-\d{2}\b)\b", period_text):
        y, mo = int(m.group(1)), int(m.group(2))
        if 2020 <= y <= 2100:
            found.add((y, mo))

    # 3. Norwegian/English month names + year, including ranges «januar 2026 - mars 2026».
    month_names = "|".join(sorted(_NB_MONTHS.keys(), key=len, reverse=True))
    range_re = re.compile(
        rf"\b({month_names})\.?\s*(20\d{{2}})?\s*(?:til|to|-|\u2013)\s*"
        rf"({month_names})\.?\s+(20\d{{2}})\b",
        re.IGNORECASE,
    )
    single_month_re = re.compile(rf"\b({month_names})\.?\s+(20\d{{2}})\b", re.IGNORECASE)
    for line in period_lines:
        for m in range_re.finditer(line):
            start_mo = _NB_MONTHS.get(m.group(1).lower())
            y2 = int(m.group(4))
            y1 = int(m.group(2)) if m.group(2) else y2
            end_mo = _NB_MONTHS.get(m.group(3).lower())
            if (
                start_mo is not None
                and end_mo is not None
                and y1 == y2
                and 2020 <= y1 <= 2100
                and start_mo <= end_mo
            ):
                for month in range(start_mo, end_mo + 1):
                    found.add((y1, month))

        for m in single_month_re.finditer(line):
            # Skip full dates like «15. mai 2026» where a day-of-month precedes the month.
            if _PDF_DAY_OF_MONTH_PREFIX_RE.search(line[: m.start()]):
                continue
            single_mo = _NB_MONTHS.get(m.group(1).lower())
            y = int(m.group(2))
            if single_mo is not None and 2020 <= y <= 2100:
                found.add((y, single_mo))

    # 4. MM.YYYY or MM/YYYY next to periode/kalendermåned.
    for m in re.finditer(
        r"(?:periode|kalenderm[åa]ned|m[åa]ned)[^\d\n]{0,20}(?<!\d\.)(0?[1-9]|1[0-2])[./](20\d{2})\b",
        period_text,
        re.IGNORECASE,
    ):
        mo, y = int(m.group(1)), int(m.group(2))
        if 2020 <= y <= 2100:
            found.add((y, mo))

    return sorted(found)


def parse_amelding_pdf_text(text: str, *, reference: str | None = None) -> A07DetailedReport:
    """Parse extracted text from a Skatteetaten / Altinn A-melding PDF (A07, A03, or A02).

    Deterministically reads organisation number, sub-unit number, AGA zone,
    reported calendar month(s), and summary totals (gross salary, withholding
    tax, employer national insurance contributions, and AGA basis) without
    ever storing raw PDF text or personal identity numbers in ``safe_raw``.
    """
    normalized = (
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2212", "-")
        .replace("\r\n", "\n")
    )
    lower = normalized.lower()
    if not any(marker in lower for marker in _AMELDING_PDF_MARKERS):
        raise SkatteetatenAmeldingError(
            "PDF-filen ser ikke ut som en a-melding eller avstemmingsrapport (A07/A03) "
            "fra Skatteetaten eller Altinn."
        )

    opp_match = re.search(
        r"(?:opplysningspliktig|juridisk\s+enhet|organisasjonsnummer|org\.?\s*nr\.?)"
        r"[^\d\n]{0,45}(\d{3}\s?\d{3}\s?\d{3})\b",
        normalized,
        re.IGNORECASE,
    )
    opplysningspliktig_orgnr = _clean_orgnr(opp_match.group(1)) if opp_match else None

    virk_match = re.search(
        r"(?:virksomhet(?:snummer)?|underenhet|bedriftsnummer)"
        r"[^\d\n]{0,45}(\d{3}\s?\d{3}\s?\d{3})\b",
        normalized,
        re.IGNORECASE,
    )
    virksomhet_orgnr = _clean_orgnr(virk_match.group(1)) if virk_match else None
    if virksomhet_orgnr == opplysningspliktig_orgnr:
        virksomhet_orgnr = None

    ref_match = re.search(
        r"(?:meldingsid|forsendelsesid|arkivreferanse|avstemmingsreferanse|referanse(?:nummer)?)"
        r"\s*[:#]?\s*([A-Za-z0-9_-]{4,64})",
        normalized,
        re.IGNORECASE,
    )
    parsed_ref = reference or (ref_match.group(1).strip() if ref_match else None)

    zone_match = re.search(
        r"(?:avgiftssone|sone)\s*[:\s]?\s*(1a|4a|[1-5])\b",
        normalized,
        re.IGNORECASE,
    )
    aga_zone: str | None = None
    if zone_match:
        candidate_zone = zone_match.group(1).lower()
        if candidate_zone in _VALID_AGA_ZONES:
            aga_zone = candidate_zone

    sum_gross = (
        _extract_pdf_labeled_amount(
            normalized,
            r"sum\s+(?:brutto)?l[øo]nn(?:\s+og\s+(?:ytelser|godtgj[øo]relse))?"
            r"|bruttol[øo]nn|sum\s+inntekt(?:er)?|samlet\s+inntekt"
            r"|l[øo]nn\s+og\s+(?:ytelser|godtgj[øo]relse)",
        )
        or ZERO
    )
    raw_tax = _extract_pdf_labeled_amount(
        normalized,
        r"sum\s+forskuddstrekk|forskuddstrekk|sum\s+skattetrekk|skattetrekk",
    )
    sum_forskuddstrekk = abs(raw_tax) if raw_tax is not None else ZERO
    sum_aga_basis = (
        _extract_pdf_labeled_amount(
            normalized,
            r"(?:sum\s+)?(?:grunnlag\s+(?:for\s+)?arbeidsgiveravgift"
            r"|arbeidsgiveravgiftsgrunnlag|avgiftsgrunnlag)",
        )
        or ZERO
    )
    sum_aga = (
        _extract_pdf_labeled_amount(
            normalized,
            r"(?:sum|beregnet|skyldig)\s+arbeidsgiveravgift"
            r"|arbeidsgiveravgift(?!\s*(?:grunnlag|sone|sats|s-?grunnlag))",
            exclude_pattern=r"grunnlag",
        )
        or ZERO
    )

    periods = _extract_pdf_months(normalized)
    year: int | None = None
    month_from: int | None = None
    month_to: int | None = None
    monthly_rows: list[A07MonthlyRow] = []

    if periods:
        # Keep periods from the latest year present in the PDF (typically all belong to one year).
        year = periods[-1][0]
        year_months = sorted({mo for y, mo in periods if y == year})
        month_from = year_months[0]
        month_to = year_months[-1]
        if len(year_months) == 1:
            monthly_rows.append(
                A07MonthlyRow(
                    period=f"{year}-{year_months[0]:02d}",
                    gross=sum_gross,
                    forskuddstrekk=sum_forskuddstrekk,
                    aga=sum_aga,
                    aga_basis=sum_aga_basis,
                )
            )
        else:
            for mo in year_months:
                monthly_rows.append(
                    A07MonthlyRow(
                        period=f"{year}-{mo:02d}",
                        gross=ZERO,
                        forskuddstrekk=ZERO,
                        aga=ZERO,
                        aga_basis=ZERO,
                    )
                )

    has_any_data = (
        bool(monthly_rows)
        or sum_gross != ZERO
        or sum_forskuddstrekk != ZERO
        or sum_aga != ZERO
        or sum_aga_basis != ZERO
    )
    if not has_any_data:
        raise SkatteetatenAmeldingError(
            "Fant ingen periode eller beløp i a-melding PDF-en. Kontroller at PDF-en er en "
            "oppsummering eller avstemmingsrapport (A07/A03) fra Skatteetaten/Altinn, eller "
            "last opp A07 i JSON- eller XML-format."
        )

    safe_raw: dict[str, Any] = {
        "format": "pdf",
        "avstemmingsreferanse": parsed_ref,
        "opplysningspliktig_orgnr": opplysningspliktig_orgnr,
        "virksomhet_orgnr": virksomhet_orgnr,
        "aga_sone": aga_zone,
        "antall_inntektsmottakere": 0,
        "maaneder": [row.period for row in monthly_rows],
    }

    return A07DetailedReport(
        reference=parsed_ref,
        opplysningspliktig_orgnr=opplysningspliktig_orgnr,
        virksomhet_orgnr=virksomhet_orgnr,
        aga_zone=aga_zone,
        year=year,
        month_from=month_from,
        month_to=month_to,
        sum_gross=sum_gross.quantize(Decimal("0.01")),
        sum_forskuddstrekk=sum_forskuddstrekk.quantize(Decimal("0.01")),
        sum_aga=sum_aga.quantize(Decimal("0.01")),
        sum_aga_basis=sum_aga_basis.quantize(Decimal("0.01")),
        recipients=(),
        months=tuple(monthly_rows),
        safe_raw=safe_raw,
    )


def parse_a07_file(raw_bytes: bytes, *, reference: str | None = None) -> A07DetailedReport:
    """Auto-detect and parse an uploaded A07 file (JSON or XML, max 25 MB)."""
    if not raw_bytes or not raw_bytes.strip():
        raise SkatteetatenAmeldingError("A07-filen er tom.")
    if len(raw_bytes) > MAX_A07_FILE_BYTES:
        raise SkatteetatenAmeldingError("A07-filen er for stor (maks 25 MB).")

    trimmed = raw_bytes.lstrip(b"\xef\xbb\xbf").lstrip()
    if trimmed.startswith(b"{"):
        try:
            text = trimmed.decode("utf-8")
            body: Any = json.loads(text, parse_float=Decimal)
        except (UnicodeDecodeError, ValueError) as err:
            raise SkatteetatenAmeldingError("Ugyldig JSON-format i A07-filen.") from err
        if not isinstance(body, dict):
            raise SkatteetatenAmeldingError("A07 JSON-filen må inneholde et JSON-objekt.")
        return parse_a07_detailed_json(body, reference=reference)

    if trimmed.startswith(b"<"):
        return parse_a07_xml(trimmed, reference=reference)

    raise SkatteetatenAmeldingError(
        "Ukjent filformat. Last opp en a-melding eller A07-avstemmingsrapport i PDF-, JSON- "
        "eller XML-format fra Altinn."
    )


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
                return _empty_a07_detailed_report(
                    reference=order_id,
                    opplysningspliktig=opplysningspliktig,
                    year=year,
                    month_from=month_from,
                    month_to=month_to,
                    status="INGEN_DATA",
                )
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
        return _empty_a07_detailed_report(
            reference=order_id,
            opplysningspliktig=opplysningspliktig,
            year=year,
            month_from=month_from,
            month_to=month_to,
            status="INGEN_DATA",
        )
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
