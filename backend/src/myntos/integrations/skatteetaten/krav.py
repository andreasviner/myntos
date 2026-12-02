"""Skatteetaten Krav og betalinger API HTTP client (``regnskapssystem``).

Fetches a company's open claims (krav), payments (innbetalinger / utbetalinger),
and refunds/credits (tilgodebeløp) from Skatteetaten using Maskinporten + Altinn
3 systembruker (:data:`SCOPE`, Altinn resource ``ske-krav-og-betalinger``).

Official documentation:
``skatteetaten.github.io/api-dokumentasjon/api/kravogbetalinger``
(SwaggerHub ``skatteetaten/krav-og-betalinger-api``).

Every monetary amount is parsed strictly as :class:`~decimal.Decimal` (using
``json.loads(..., parse_float=Decimal)`` so IEEE-754 floats never touch an
amount, per CLAUDE.md rule 4). Neither raw upstream bodies nor payment details
are logged.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import httpx

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.integrations.altinn import systemregister

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:kravogbetalinger"
RESOURCE = systemregister.KRAV_OG_BETALINGER_RESOURCE
RETTIGHETSPAKKE = "regnskapssystem"
_BASE_PATH = "/api/kravogbetalinger/v1"
_HTTP_TIMEOUT = httpx.Timeout(20.0, connect=8.0)
_TWO_PLACES = Decimal("0.01")
_ZERO = Decimal("0.00")

# Skatteetaten restricts historical lookups in Krav og betalinger to at most one
# year per call.
MAX_RANGE_DAYS = 365


def _client() -> httpx.AsyncClient:
    """HTTP client seam so tests can supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


class SkatteetatenKravError(Exception):
    """Skatteetaten refused or could not answer a Krav og betalinger request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.correlation_id = correlation_id


class SkatteetatenKravNotConfiguredError(SkatteetatenKravError):
    """Neither ``SKATTEETATEN_KRAV_API_BASE_URL`` nor ``SKATTEETATEN_API_BASE_URL`` is set."""


@dataclass(frozen=True)
class KravItem:
    """One tax or VAT claim from Skatteetaten."""

    krav_id: str | None
    kravtype: str
    beskrivelse: str
    periode: str | None
    opprinnelig_belop: Decimal
    gjenstaaende_belop: Decimal
    renter_belop: Decimal
    gebyr_belop: Decimal
    forfallsdato: date | None
    kid: str | None
    kontonummer: str | None
    status: str


@dataclass(frozen=True)
class BetalingItem:
    """One incoming or outgoing payment with Skatteetaten."""

    betaling_id: str | None
    retning: Literal["innbetaling", "utbetaling"]
    dato: date | None
    belop: Decimal
    beskrivelse: str
    kid: str | None
    kontonummer: str | None
    status: str | None


@dataclass(frozen=True)
class TilgodeItem:
    """One credit / refund amount owed to the company by Skatteetaten."""

    tilgode_id: str | None
    beskrivelse: str
    belop: Decimal
    periode: str | None
    status: str | None


@dataclass(frozen=True)
class KravOgBetalingerSnapshot:
    """Live snapshot of a company's Skatteetaten ledger (reskontro)."""

    orgnr: str
    hentet_tidspunkt: datetime
    krav: tuple[KravItem, ...]
    betalinger: tuple[BetalingItem, ...]
    tilgode: tuple[TilgodeItem, ...]


def is_configured(settings: Settings | None = None) -> bool:
    """Whether a Skatteetaten Krav og betalinger base URL is configured."""
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_krav_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Krav og betalinger base URL."""
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_krav_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenKravNotConfiguredError(
            "Skatteetaten Krav og betalinger API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_BASE_PATH}"


def _parse_decimal(value: Any, *, default: Decimal = _ZERO) -> Decimal:
    """Convert JSON strings/ints/Decimals to a 2-decimal ``Decimal`` without floats."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, Decimal):
        if not value.is_finite() or abs(value.adjusted()) > 15:
            return default
        try:
            return value.quantize(_TWO_PLACES)
        except InvalidOperation:
            return default
    if isinstance(value, int):
        try:
            dec = Decimal(value)
            if abs(dec.adjusted()) > 15:
                return default
            return dec.quantize(_TWO_PLACES)
        except InvalidOperation:
            return default
    if isinstance(value, str):
        cleaned = value.strip().replace(" ", "").replace(",", ".")
        if not cleaned:
            return default
        try:
            dec = Decimal(cleaned)
            if not dec.is_finite() or abs(dec.adjusted()) > 15:
                return default
            return dec.quantize(_TWO_PLACES)
        except InvalidOperation:
            return default
    return default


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


def _clean_text(value: Any, *, max_len: int = 240) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _clean_digits(value: Any, *, max_len: int = 40) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch for ch in value if ch.isdigit())
    if not cleaned:
        return None
    return cleaned[:max_len]


def _extract_payment_info(raw: dict[str, Any]) -> tuple[str | None, str | None]:
    pay = raw.get("betalingsinformasjon")
    pay_dict = pay if isinstance(pay, dict) else {}
    kid = _clean_digits(
        raw.get("kid") or raw.get("kidNummer") or pay_dict.get("kid") or pay_dict.get("kidNummer")
    )
    konto = _clean_digits(
        raw.get("kontonummer")
        or raw.get("mottakerKontonummer")
        or pay_dict.get("kontonummer")
        or pay_dict.get("bankkontonummer")
    )
    return kid, konto


def _parse_krav(raw: Any) -> KravItem | None:
    if not isinstance(raw, dict):
        return None
    opprinnelig_raw = (
        raw.get("opprinneligBeloep")
        if raw.get("opprinneligBeloep") is not None
        else raw.get("opprinneligBelop")
    )
    gjenstaaende_raw = next(
        (
            raw.get(key)
            for key in (
                "gjenstaaendeBeloep",
                "gjenstaaendeBelop",
                "utestaaendeBeloep",
                "utestaaendeBelop",
                "beloep",
                "belop",
            )
            if raw.get(key) is not None
        ),
        None,
    )
    gjenstaaende = _parse_decimal(gjenstaaende_raw, default=_ZERO)
    opprinnelig = (
        _parse_decimal(opprinnelig_raw, default=gjenstaaende)
        if opprinnelig_raw is not None
        else gjenstaaende
    )
    raw_renter = (
        raw.get("renteBeloep")
        if raw.get("renteBeloep") is not None
        else (
            raw.get("renterBeloep")
            if raw.get("renterBeloep") is not None
            else (
                raw.get("renter") if raw.get("renter") is not None else raw.get("forsinkelsesrente")
            )
        )
    )
    renter = _parse_decimal(raw_renter, default=_ZERO)
    gebyr = _parse_decimal(
        raw.get("gebyrBeloep") if raw.get("gebyrBeloep") is not None else raw.get("gebyr"),
        default=_ZERO,
    )
    forfallsdato = (
        _parse_date(raw.get("forfallsdato"))
        or _parse_date(raw.get("betalingsfrist"))
        or _parse_date(raw.get("fristdato"))
    )
    kravtype = (
        _clean_text(raw.get("kravtype") or raw.get("type") or raw.get("skatteart"), max_len=80)
        or "krav"
    )
    beskrivelse = (
        _clean_text(raw.get("beskrivelse") or raw.get("navn") or raw.get("tittel")) or kravtype
    )
    periode = _clean_text(
        raw.get("periode") or raw.get("skattleggingsperiode") or raw.get("inntektsaar"),
        max_len=64,
    )
    if periode is None and isinstance(raw.get("inntektsaar"), int):
        periode = str(raw["inntektsaar"])
    kid, kontonummer = _extract_payment_info(raw)
    status_raw = _clean_text(raw.get("status"), max_len=48)
    status_norm = (
        status_raw.lower() if status_raw else ("betalt" if gjenstaaende <= _ZERO else "aapen")
    )

    return KravItem(
        krav_id=_clean_text(
            raw.get("kravidentifikator") or raw.get("id") or raw.get("kravId"),
            max_len=128,
        ),
        kravtype=kravtype,
        beskrivelse=beskrivelse,
        periode=periode,
        opprinnelig_belop=opprinnelig,
        gjenstaaende_belop=gjenstaaende,
        renter_belop=renter,
        gebyr_belop=gebyr,
        forfallsdato=forfallsdato,
        kid=kid,
        kontonummer=kontonummer,
        status=status_norm,
    )


def _parse_betaling(
    raw: Any,
    *,
    default_retning: Literal["innbetaling", "utbetaling"] = "innbetaling",
) -> BetalingItem | None:
    if not isinstance(raw, dict):
        return None
    raw_dir = str(raw.get("retning") or raw.get("betalingstype") or raw.get("type") or "").lower()
    retning: Literal["innbetaling", "utbetaling"] = (
        "utbetaling" if "utbetal" in raw_dir or default_retning == "utbetaling" else "innbetaling"
    )
    belop = abs(
        _parse_decimal(
            raw.get("beloep") if raw.get("beloep") is not None else raw.get("belop"),
            default=_ZERO,
        )
    )
    dato = (
        _parse_date(raw.get("betalingsdato"))
        or _parse_date(raw.get("dato"))
        or _parse_date(raw.get("posteringsdato"))
        or _parse_date(raw.get("utbetalingsdato"))
    )
    default_desc = (
        "Utbetaling fra Skatteetaten" if retning == "utbetaling" else "Innbetaling til Skatteetaten"
    )
    beskrivelse = (
        _clean_text(raw.get("beskrivelse") or raw.get("tekst") or raw.get("forklaring"))
        or default_desc
    )
    kid, kontonummer = _extract_payment_info(raw)
    return BetalingItem(
        betaling_id=_clean_text(
            raw.get("betalingsidentifikator") or raw.get("id") or raw.get("transaksjonsid"),
            max_len=128,
        ),
        retning=retning,
        dato=dato,
        belop=belop,
        beskrivelse=beskrivelse,
        kid=kid,
        kontonummer=kontonummer,
        status=_clean_text(raw.get("status"), max_len=48),
    )


def _parse_tilgode(raw: Any) -> TilgodeItem | None:
    if not isinstance(raw, dict):
        return None
    belop = abs(
        _parse_decimal(
            raw.get("beloep")
            if raw.get("beloep") is not None
            else (raw.get("belop") if raw.get("belop") is not None else raw.get("tilgodebeloep")),
            default=_ZERO,
        )
    )
    if belop <= _ZERO:
        return None
    beskrivelse = (
        _clean_text(raw.get("beskrivelse") or raw.get("navn") or raw.get("type"))
        or "Tilgodebeløp hos Skatteetaten"
    )
    periode = _clean_text(raw.get("periode") or raw.get("skattleggingsperiode"), max_len=64)
    return TilgodeItem(
        tilgode_id=_clean_text(raw.get("id") or raw.get("kravidentifikator"), max_len=128),
        beskrivelse=beskrivelse,
        belop=belop,
        periode=periode,
        status=_clean_text(raw.get("status"), max_len=48),
    )


def _parse_error(response: httpx.Response) -> SkatteetatenKravError:
    code: str | None = None
    correlation_id: str | None = None
    try:
        payload: Any = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        raw_code = payload.get("kode") or payload.get("code")
        raw_corr = payload.get("korrelasjonsid") or payload.get("correlationId")
        if isinstance(raw_code, str) and raw_code.strip():
            code = raw_code.strip()
        if isinstance(raw_corr, str) and raw_corr.strip():
            correlation_id = raw_corr.strip()
    return SkatteetatenKravError(
        f"Skatteetaten Krav og betalinger API svarte HTTP {response.status_code}.",
        status_code=response.status_code,
        code=code,
        correlation_id=correlation_id,
    )


def parse_krav_response(orgnr: str, payload: Any) -> KravOgBetalingerSnapshot:
    """Parse a Krav og betalinger JSON body into exact ``Decimal`` models."""
    now = utc_now()
    if not isinstance(payload, dict):
        logger.error("Skatteetaten Krav og betalinger API returned non-object JSON")
        raise SkatteetatenKravError(
            "Uventet svar fra Skatteetatens tjeneste for krav og betalinger."
        )

    krav_items: list[KravItem] = []
    for key in ("krav", "aapneKrav", "apneKrav"):
        entries = payload.get(key)
        if isinstance(entries, list):
            for entry in entries:
                parsed = _parse_krav(entry)
                if parsed is not None:
                    krav_items.append(parsed)

    betalinger_items: list[BetalingItem] = []
    if isinstance(payload.get("betalinger"), list):
        for entry in payload["betalinger"]:
            parsed_b = _parse_betaling(entry, default_retning="innbetaling")
            if parsed_b is not None:
                betalinger_items.append(parsed_b)
    if isinstance(payload.get("innbetalinger"), list):
        for entry in payload["innbetalinger"]:
            parsed_in = _parse_betaling(entry, default_retning="innbetaling")
            if parsed_in is not None:
                betalinger_items.append(parsed_in)
    if isinstance(payload.get("utbetalinger"), list):
        for entry in payload["utbetalinger"]:
            parsed_out = _parse_betaling(entry, default_retning="utbetaling")
            if parsed_out is not None:
                betalinger_items.append(parsed_out)

    tilgode_items: list[TilgodeItem] = []
    for key in ("tilgodebeloep", "tilgodebelop", "tilgode"):
        raw_tilgode = payload.get(key)
        if isinstance(raw_tilgode, list):
            for entry in raw_tilgode:
                parsed_t = _parse_tilgode(entry)
                if parsed_t is not None:
                    tilgode_items.append(parsed_t)
        elif raw_tilgode is not None and not isinstance(raw_tilgode, dict):
            # Some responses report a single aggregate scalar tilgodebeløp.
            scalar = abs(_parse_decimal(raw_tilgode, default=_ZERO))
            if scalar > _ZERO:
                tilgode_items.append(
                    TilgodeItem(
                        tilgode_id=None,
                        beskrivelse="Tilgodebeløp hos Skatteetaten",
                        belop=scalar,
                        periode=None,
                        status=None,
                    )
                )

    return KravOgBetalingerSnapshot(
        orgnr=orgnr,
        hentet_tidspunkt=now,
        krav=tuple(krav_items),
        betalinger=tuple(betalinger_items),
        tilgode=tuple(tilgode_items),
    )


async def fetch_krav_og_betalinger(
    token: str,
    *,
    orgnr: str,
    from_date: date | None = None,
    to_date: date | None = None,
    settings: Settings | None = None,
) -> KravOgBetalingerSnapshot:
    """GET ``/regnskapssystem/{orgnr}`` with optional ``fraDato`` / ``tilDato``.

    Uses ``json.loads(..., parse_float=Decimal)`` so floats never enter monetary
    calculations. Returns an empty snapshot on HTTP 404. Raises
    :class:`SkatteetatenKravError` on 403, other 4xx/5xx, or network errors.
    """
    url = f"{base_url(settings)}/{RETTIGHETSPAKKE}/{orgnr}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    params: dict[str, str] = {}
    if from_date is not None:
        params["fraDato"] = from_date.isoformat()
    if to_date is not None:
        params["tilDato"] = to_date.isoformat()

    try:
        async with _client() as client:
            response = await client.get(url, params=params or None, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten Krav og betalinger request failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenKravError(
            "Klarte ikke å nå Skatteetatens tjeneste for krav og betalinger."
        ) from err

    if response.status_code == httpx.codes.NOT_FOUND:
        return KravOgBetalingerSnapshot(
            orgnr=orgnr, hentet_tidspunkt=utc_now(), krav=(), betalinger=(), tilgode=()
        )
    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten Krav og betalinger answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten Krav og betalinger answered HTTP %d", response.status_code)
        raise _parse_error(response)

    try:
        # Parse JSON numbers directly into Decimal so floats never touch money.
        body: Any = json.loads(response.content.decode("utf-8"), parse_float=Decimal)
    except (UnicodeDecodeError, ValueError) as err:
        logger.error("Skatteetaten Krav og betalinger returned unreadable JSON", exc_info=err)
        raise SkatteetatenKravError(
            "Uventet svar fra Skatteetatens tjeneste for krav og betalinger.",
            status_code=response.status_code,
        ) from err

    return parse_krav_response(orgnr, body)
