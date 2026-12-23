"""Constants, data models, errors, URL configuration, and HTTP seams for A-melding."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlparse

import httpx

from myntos.core.config import Settings, get_settings
from myntos.domain.ledger.posting import ZERO
from myntos.integrations.altinn import systemregister
from myntos.integrations.skatteetaten._common import parse_error_payload

logger = logging.getLogger("myntos.integrations.skatteetaten.amelding")

SCOPE = "skatteetaten:innrapporteringamelding"
RESOURCE = systemregister.AMELDING_RESOURCE
MAX_A07_FILE_BYTES = 25 * 1024 * 1024
_BASE_PATH = "/api/amelding/v1"
_INNRAPPORTERING_PROD_BASE_URL = "https://innrapporteringamelding.api.skatteetaten.no/v1"
_INNRAPPORTERING_TEST_BASE_URL = "https://innrapporteringamelding.api.skatteetaten-test.no/v1"
_TILBAKEMELDING_PROD_BASE_URL = "https://ameldingtilbakemelding.api.skatteetaten.no/v1"
_TILBAKEMELDING_TEST_BASE_URL = "https://ameldingtilbakemelding.api.skatteetaten-test.no/v1"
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


def _pkg_client() -> httpx.AsyncClient:
    """Resolve ``_client`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.integrations.skatteetaten.amelding")
    fn = getattr(pkg, "_client", _client)
    client: httpx.AsyncClient = fn()
    return client


async def _pkg_sleep(seconds: float) -> None:
    """Resolve ``_sleep`` via the package namespace for test monkeypatches."""
    pkg = sys.modules.get("myntos.integrations.skatteetaten.amelding")
    fn = getattr(pkg, "_sleep", _sleep)
    await fn(seconds)


class SkatteetatenAmeldingError(Exception):
    """Skatteetaten refused or failed an A-melding API request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
        detail_keys: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code
        self.correlation_id = correlation_id
        self.detail_keys = detail_keys


class SkatteetatenAmeldingNotConfiguredError(SkatteetatenAmeldingError):
    """Skatteetaten A-melding base URL is not configured on this deployment."""


@dataclass(frozen=True)
class AmeldingSubmitReceipt:
    forsendelses_id: str
    dialog_id: str | None = None
    status: str = "sendt"
    meldings_id: str | None = None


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
    meldings_id: str | None = None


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
        or (cfg.skatteetaten_amelding_tilbakemelding_api_base_url or "").strip()
        or (cfg.skatteetaten_amelding_avstemming_api_base_url or "").strip()
        or (cfg.skatteetaten_api_base_url or "").strip()
    )


def _normalize_dedicated_override(raw_url: str, *, host_marker: str) -> str:
    """Append ``/v1`` if a dedicated Skatteetaten host override omits its version path."""
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host_marker in host and not parsed.path.strip("/"):
        return f"{cleaned}/v1"
    return cleaned


def _resolve_dedicated_base_url(
    *,
    explicit_override: str | None,
    shared_override: str | None,
    general_api_url: str | None,
    host_marker: str,
    prod_url: str,
    test_url: str,
) -> str:
    """Resolve one of Skatteetaten's dedicated A-melding API hosts (prod or test)."""
    explicit = (explicit_override or "").strip().rstrip("/")
    if explicit:
        host = (urlparse(explicit).hostname or "").lower()
        if host_marker in host:
            return _normalize_dedicated_override(explicit, host_marker=host_marker)
        if host in {"api-test.sits.no", "idporten-api-test.sits.no"} or host.endswith(
            ("skatteetaten-test.no", "sits.no")
        ):
            return test_url
        if host in {"api.skatteetaten.no", "idporten.api.skatteetaten.no"}:
            return prod_url
        # Custom non-Skatteetaten override (e.g. test harness URL https://amelding.test).
        return explicit

    shared = (shared_override or "").strip().rstrip("/")
    if shared:
        host = (urlparse(shared).hostname or "").lower()
        if host_marker in host:
            return _normalize_dedicated_override(shared, host_marker=host_marker)
        if host.endswith(("skatteetaten-test.no", "sits.no")):
            return test_url
        if host.endswith("skatteetaten.no"):
            return prod_url
        return shared

    raw = (general_api_url or "").strip().rstrip("/")
    if not raw:
        raise SkatteetatenAmeldingNotConfiguredError(
            "Skatteetaten A-melding API er ikke konfigurert på denne installasjonen."
        )
    host = (urlparse(raw).hostname or "").lower()
    if "test" in host or host.endswith("sits.no"):
        return test_url
    return prod_url


def innrapportering_base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Innrapportering A-melding REST API base URL.

    OpenAPI ``skatteetaten/innrapportering-amelding-api`` (v0.1.2) runs on
    dedicated hosts separate from ``api.skatteetaten.no`` (which returns 404):
    - Prod: ``https://innrapporteringamelding.api.skatteetaten.no/v1``
    - Test: ``https://innrapporteringamelding.api.skatteetaten-test.no/v1``
    """
    cfg = settings or get_settings()
    return _resolve_dedicated_base_url(
        explicit_override=cfg.skatteetaten_amelding_api_base_url,
        shared_override=None,
        general_api_url=cfg.skatteetaten_api_base_url,
        host_marker="innrapporteringamelding",
        prod_url=_INNRAPPORTERING_PROD_BASE_URL,
        test_url=_INNRAPPORTERING_TEST_BASE_URL,
    )


def tilbakemelding_base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's A-melding Tilbakemelding (A03) API base URL.

    OpenAPI ``skatteetaten/amelding-tilbakemelding-api`` (v0.1.0) runs on:
    - Prod: ``https://ameldingtilbakemelding.api.skatteetaten.no/v1``
    - Test: ``https://ameldingtilbakemelding.api.skatteetaten-test.no/v1``
    """
    cfg = settings or get_settings()
    return _resolve_dedicated_base_url(
        explicit_override=cfg.skatteetaten_amelding_tilbakemelding_api_base_url,
        shared_override=cfg.skatteetaten_amelding_api_base_url,
        general_api_url=cfg.skatteetaten_api_base_url,
        host_marker="ameldingtilbakemelding",
        prod_url=_TILBAKEMELDING_PROD_BASE_URL,
        test_url=_TILBAKEMELDING_TEST_BASE_URL,
    )


def base_url(settings: Settings | None = None) -> str:
    """Backward-compatible alias for :func:`innrapportering_base_url`."""
    return innrapportering_base_url(settings)


def avstemming_base_url(settings: Settings | None = None) -> str:
    """Resolve Skatteetaten's Avstemmingsrapport A-melding (A07) API base URL.

    Skatteetaten serves Avstemmingsrapport A-melding on dedicated hosts separate
    from ``api.skatteetaten.no`` (which returns HTTP 404 for ``/api/amelding/v1``):
    - Prod: ``https://ameldingavstemmingsrapport.api.skatteetaten.no/v1``
    - Test: ``https://ameldingavstemmingsrapport.api.skatteetaten-test.no/v1``
    """
    cfg = settings or get_settings()
    return _resolve_dedicated_base_url(
        explicit_override=cfg.skatteetaten_amelding_avstemming_api_base_url,
        shared_override=cfg.skatteetaten_amelding_api_base_url,
        general_api_url=cfg.skatteetaten_api_base_url,
        host_marker="ameldingavstemmingsrapport",
        prod_url=_AVSTEMMING_PROD_BASE_URL,
        test_url=_AVSTEMMING_TEST_BASE_URL,
    )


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


def _parse_error(
    response: httpx.Response,
    *,
    method: str = "",
    endpoint_template: str = "",
) -> SkatteetatenAmeldingError:
    parsed = parse_error_payload(
        response,
        default_message=f"Skatteetaten A-melding API svarte HTTP {response.status_code}.",
    )
    if method and endpoint_template:
        keys_str = ",".join(parsed.detail_keys) if parsed.detail_keys else "-"
        logger.warning(
            "Skatteetaten A-melding %s %s failed: HTTP %d code=%s correlation_id=%s detail_keys=%s",
            method,
            endpoint_template,
            response.status_code,
            parsed.code or "-",
            parsed.correlation_id or "-",
            keys_str,
        )
    return SkatteetatenAmeldingError(
        parsed.message,
        status_code=response.status_code,
        code=parsed.code,
        correlation_id=parsed.correlation_id,
        detail_keys=parsed.detail_keys,
    )


def _clean_orgnr(value: Any) -> str | None:
    if value is None:
        return None
    digits = re.sub(r"\s+", "", str(value))
    if _ORGNR_DIGITS_RE.match(digits):
        return digits
    return None
