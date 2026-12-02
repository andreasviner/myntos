"""Skatteetaten Skattekort til arbeidsgiver API HTTP client.

Fetches employee electronic tax cards (skattekort) from Skatteetaten using
Maskinporten + Altinn 3 systembruker (:data:`SCOPE`, Altinn resource
``ske-skattekort-til-arbeidsgiver``).

Two-step async protocol (Skatteetaten ``skattekort-til-arbeidsgiver``):
1. ``POST /bestill``: order tax cards for a list of employee national IDs
   (fødselsnummer / D-nummer) for an income year; returns a
   ``bestillingsreferanse`` (or inline tax cards if already ready).
2. ``GET /hent/{bestillingsreferanse}``: fetch the tax-card batch for that
   order reference.

Neither employee fødselsnummer nor raw upstream payloads are ever logged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from myntos.core.config import Settings, get_settings
from myntos.domain.lonn.skattetrekk import SkattekortType
from myntos.integrations.altinn import systemregister

logger = logging.getLogger(__name__)

SCOPE = "skatteetaten:skattekorttilarbeidsgiver"
RESOURCE = systemregister.SKATTEKORT_RESOURCE
_BASE_PATH = "/api/skattekorttilarbeidsgiver/v1"
_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def _client() -> httpx.AsyncClient:
    """Seam for tests to supply an ``httpx.MockTransport``."""
    return httpx.AsyncClient(timeout=_HTTP_TIMEOUT)


class SkatteetatenSkattekortError(Exception):
    """Skatteetaten refused or failed a Skattekort til arbeidsgiver request."""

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


class SkatteetatenSkattekortNotConfiguredError(SkatteetatenSkattekortError):
    """Skatteetaten Skattekort base URL is not configured on this deployment."""


@dataclass(frozen=True)
class FetchedTaxCard:
    """One employee's electronic tax card parsed from Skatteetaten's response."""

    fnr: str
    skattekort_type: SkattekortType
    tabellnummer: str | None = None
    prosent: Decimal | None = None
    frikort_belop: Decimal | None = None
    identifikator: str | None = None
    year: int | None = None


@dataclass(frozen=True)
class SkattekortOrderResult:
    bestillingsreferanse: str
    cards: tuple[FetchedTaxCard, ...] = ()


def is_configured(settings: Settings | None = None) -> bool:
    cfg = settings or get_settings()
    return bool(
        (cfg.skatteetaten_skattekort_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def base_url(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    override = (cfg.skatteetaten_skattekort_api_base_url or "").strip().rstrip("/")
    if override:
        return override
    raw = (cfg.skatteetaten_api_base_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenSkattekortNotConfiguredError(
            "Skatteetaten Skattekort API er ikke konfigurert på denne installasjonen."
        )
    return f"{raw}{_BASE_PATH}"


def _parse_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None


def _parse_error(response: httpx.Response) -> SkatteetatenSkattekortError:
    code: str | None = None
    message = f"Skatteetaten Skattekort API svarte HTTP {response.status_code}."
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
    return SkatteetatenSkattekortError(message, status_code=response.status_code, code=code)


def _parse_cards(payload: Any, *, default_year: int | None = None) -> tuple[FetchedTaxCard, ...]:
    if not isinstance(payload, dict):
        logger.error("Skatteetaten Skattekort API returned non-object JSON")
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved henting av skattekort."
        )
    raw_list = (
        payload.get("arbeidstakere")
        or payload.get("skattekort")
        or payload.get("skattekortListe")
        or []
    )
    if not isinstance(raw_list, list):
        logger.error("Skatteetaten Skattekort API returned non-list tax cards")
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved henting av skattekort."
        )

    results: list[FetchedTaxCard] = []
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        fnr_raw = entry.get("arbeidstakeridentifikator") or entry.get("fnr") or entry.get("id")
        if not isinstance(fnr_raw, str) or len(fnr_raw.strip()) != 11:
            continue
        fnr = fnr_raw.strip()
        ident = (
            str(entry["skattekortidentifikator"]).strip()
            if entry.get("skattekortidentifikator")
            else None
        )
        year_val = entry.get("inntektsaar") or payload.get("inntektsaar") or default_year
        year = int(year_val) if isinstance(year_val, int) else default_year

        if entry.get("resultatPaaForespoersel") == "ikkeSkattekort" or entry.get("ikkeSkattekort"):
            results.append(
                FetchedTaxCard(
                    fnr=fnr,
                    skattekort_type=SkattekortType.MANGLER,
                    identifikator=ident,
                    year=year,
                )
            )
            continue

        # Accept either flat fields or nested ``skattekort`` / ``forskuddstrekk`` list.
        raw_card = entry.get("skattekort")
        card_obj: dict[str, Any] = raw_card if isinstance(raw_card, dict) else entry
        trekk_list = card_obj.get("forskuddstrekk")
        if isinstance(trekk_list, list) and trekk_list and isinstance(trekk_list[0], dict):
            trekk: dict[str, Any] = trekk_list[0]
        else:
            trekk = card_obj

        raw_type = str(
            trekk.get("skattekorttype")
            or trekk.get("trekkode")
            or trekk.get("type")
            or card_obj.get("skattekorttype")
            or ""
        ).lower()

        tabell = (
            str(trekk["tabellnummer"]).strip()
            if trekk.get("tabellnummer") is not None
            else (str(trekk["tabell"]).strip() if trekk.get("tabell") is not None else None)
        )
        prosent = _parse_decimal(
            trekk.get("prosentsats")
            if trekk.get("prosentsats") is not None
            else trekk.get("prosent")
        )
        frikort = _parse_decimal(
            trekk.get("frikortbeloep")
            if trekk.get("frikortbeloep") is not None
            else trekk.get("frikortBelop")
        )

        if "kildeskatt" in raw_type or trekk.get("erKildeskatt"):
            card_type = SkattekortType.KILDESKATT
        elif "frikort" in raw_type or (frikort is not None and not tabell and prosent is None):
            card_type = SkattekortType.FRIKORT
        elif "tabell" in raw_type or tabell:
            card_type = SkattekortType.TABELLKORT
        elif "prosent" in raw_type or prosent is not None:
            card_type = SkattekortType.PROSENTKORT
        else:
            card_type = SkattekortType.MANGLER

        results.append(
            FetchedTaxCard(
                fnr=fnr,
                skattekort_type=card_type,
                tabellnummer=tabell,
                prosent=prosent,
                frikort_belop=frikort,
                identifikator=ident,
                year=year,
            )
        )
    return tuple(results)


async def order_skattekort(
    token: str,
    *,
    orgnr: str,
    year: int,
    fnrs: list[str],
    settings: Settings | None = None,
) -> SkattekortOrderResult:
    """POST ``/bestill`` to order electronic tax cards for ``fnrs``."""
    url = f"{base_url(settings)}/bestill"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    body = {
        "arbeidsgiver": {"organisasjonsnummer": orgnr},
        "inntektsaar": year,
        "arbeidstakere": [{"arbeidstakeridentifikator": fnr} for fnr in fnrs],
    }
    try:
        async with _client() as client:
            response = await client.post(url, json=body, headers=headers)
    except httpx.HTTPError as err:
        logger.error("Skatteetaten Skattekort order failed: %s", type(err).__name__, exc_info=err)
        raise SkatteetatenSkattekortError(
            "Klarte ikke å nå Skatteetatens tjeneste for skattekort."
        ) from err

    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning("Skatteetaten Skattekort order answered HTTP %d", response.status_code)
        else:
            logger.error("Skatteetaten Skattekort order answered HTTP %d", response.status_code)
        raise _parse_error(response)

    try:
        payload: Any = response.json()
    except ValueError as err:
        logger.error("Skatteetaten Skattekort order returned unreadable JSON", exc_info=err)
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved bestilling av skattekort.",
            status_code=response.status_code,
        ) from err

    ref = (
        str(payload.get("bestillingsreferanse") or payload.get("referanse") or "").strip()
        if isinstance(payload, dict)
        else ""
    )
    inline_cards = _parse_cards(payload, default_year=year)
    if not ref and not inline_cards:
        logger.error("Skatteetaten Skattekort order returned neither reference nor tax cards")
        raise SkatteetatenSkattekortError(
            "Skatteetaten returnerte verken bestillingsreferanse eller skattekort.",
            status_code=response.status_code,
        )
    return SkattekortOrderResult(bestillingsreferanse=ref, cards=inline_cards)


async def fetch_skattekort_batch(
    token: str,
    *,
    bestillingsreferanse: str,
    year: int,
    settings: Settings | None = None,
) -> tuple[FetchedTaxCard, ...]:
    """GET ``/hent/{bestillingsreferanse}`` to retrieve the ordered tax cards."""
    from urllib.parse import quote

    url = f"{base_url(settings)}/hent/{quote(bestillingsreferanse, safe='')}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    try:
        async with _client() as client:
            response = await client.get(url, headers=headers)
    except httpx.HTTPError as err:
        logger.error(
            "Skatteetaten Skattekort batch fetch failed: %s", type(err).__name__, exc_info=err
        )
        raise SkatteetatenSkattekortError(
            "Klarte ikke å hente bestilte skattekort fra Skatteetaten."
        ) from err

    if response.status_code >= 400:
        if response.status_code in (401, 403):
            logger.warning(
                "Skatteetaten Skattekort batch fetch answered HTTP %d", response.status_code
            )
        else:
            logger.error(
                "Skatteetaten Skattekort batch fetch answered HTTP %d", response.status_code
            )
        raise _parse_error(response)

    try:
        payload: Any = response.json()
    except ValueError as err:
        logger.error("Skatteetaten Skattekort batch fetch returned unreadable JSON", exc_info=err)
        raise SkatteetatenSkattekortError(
            "Uventet svar fra Skatteetaten ved henting av skattekort.",
            status_code=response.status_code,
        ) from err

    return _parse_cards(payload, default_year=year)


async def fetch_skattekort_for_employees(
    token: str,
    *,
    orgnr: str,
    year: int,
    fnrs: list[str],
    settings: Settings | None = None,
) -> tuple[FetchedTaxCard, ...]:
    """Order and fetch electronic tax cards for a list of employee fnrs."""
    if not fnrs:
        return ()
    order = await order_skattekort(token, orgnr=orgnr, year=year, fnrs=fnrs, settings=settings)
    if order.cards:
        return order.cards
    return await fetch_skattekort_batch(
        token,
        bestillingsreferanse=order.bestillingsreferanse,
        year=year,
        settings=settings,
    )
