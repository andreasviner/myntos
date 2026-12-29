"""Base adapter interface and dynamic UI manifest contract for 3rd-party connectors.

Every external webshop, payment gateway, or POS system implements
:class:`BaseConnectorAdapter` and declares a frozen :class:`ConnectorManifest`.
The frontend catalog and connection dialog render directly from this manifest,
so adding a new provider requires dropping in one adapter file and registering
it in :mod:`myntos.domain.koblinger.adapters`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from myntos.core.config import Settings
from myntos.domain.koblinger.canonical import (
    ZERO,
    AuthMode,
    CanonicalCommerceEvent,
    ConnectorCategory,
    EventKind,
    minor_units_to_decimal,
    quantize_money,
)
from myntos.domain.koblinger.errors import (
    ConnectorAuthError,
    ConnectorOAuthNotConfiguredError,
    ConnectorSyncError,
    InvalidConnectorConfigError,
)
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.ssrf import (
    ResponseTooLargeError,
    read_bounded_response,
    validate_webhook_url,
)

OSLO_TZ = ZoneInfo("Europe/Oslo")
_MAX_CONNECTOR_RESPONSE_BYTES = 10 * 1024 * 1024
ALLOWED_ACCOUNTING_CONFIG_KEYS: frozenset[str] = frozenset(
    {
        "default_tax_code",
        "default_income_account",
        "default_payout_account",
        "default_fee_account",
        "use_clearing_account",
    }
)
# Config keys that determine where outbound credentials/tokens are transmitted.
# Changing any of these must invalidate stored secrets so saved API keys or OAuth
# tokens can never be redirected to an attacker-controlled host or environment.
CREDENTIAL_BOUND_CONFIG_KEYS: frozenset[str] = frozenset(
    {"store_url", "shop_domain", "base_url", "host", "domain", "environment"}
)


def norm_endpoint_value(value: Any) -> str:
    """Normalize endpoint/scope config values for change comparison."""
    if value is None:
        return ""
    return str(value).strip().rstrip("/").lower()


def money_field(mapping: dict[str, Any], key: str, default: str = "0.00") -> Decimal:
    """Extract a nullable monetary field from a JSON dict as quantized ``Decimal``."""
    raw = mapping.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return quantize_money(default)
    return quantize_money(raw)


def minor_field(mapping: dict[str, Any], key: str, default: int = 0) -> Decimal:
    """Extract a nullable minor-unit monetary field from a JSON dict as ``Decimal``."""
    raw = mapping.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return minor_units_to_decimal(default)
    return minor_units_to_decimal(raw)


_OAUTH_INTERNAL_CRED_KEYS: frozenset[str] = frozenset(
    {
        "access_token",
        "refresh_token",
        "api_key",
        "expires_at",
    }
)

FieldKind = Literal["text", "secret", "url", "select"]


@dataclass(frozen=True)
class FieldOption:
    """Selectable option for a ``select`` credential or config field."""

    value: str
    label_nb: str
    label_en: str


@dataclass(frozen=True)
class ConnectorFieldSpec:
    """Declarative input field rendered dynamically by the frontend setup dialog."""

    key: str
    label_nb: str
    label_en: str
    kind: FieldKind = "text"
    required: bool = True
    placeholder: str = ""
    default: str | None = None
    help_nb: str = ""
    help_en: str = ""
    options: tuple[FieldOption, ...] = ()
    #: Changing this config field changes which upstream feed/scope is polled,
    #: so ``sync_cursor`` must be cleared to pull initial history cleanly.
    resets_sync_cursor: bool = False


@dataclass(frozen=True)
class ConnectorManifest:
    """Metadata and dynamic form schema describing one third-party connector."""

    slug: str
    name: str
    category: ConnectorCategory
    monogram: str
    tagline_nb: str
    tagline_en: str
    description_nb: str
    description_en: str
    setup_steps_nb: tuple[str, ...]
    setup_steps_en: tuple[str, ...]
    auth_modes: tuple[AuthMode, ...]
    supports_polling: bool
    supports_webhooks: bool
    default_event_kind: EventKind
    credential_fields: tuple[ConnectorFieldSpec, ...] = ()
    config_fields: tuple[ConnectorFieldSpec, ...] = ()
    #: How ``external_event_id`` starts for a whole day's sales and for a single order, when
    #: the provider sends both. The sync uses it to warn before a sale is booked twice.
    day_event_prefix: str = ""
    order_event_prefix: str = ""
    #: One settlement covers a whole trading day, so it is not complete until the day is over.
    settles_per_day: bool = False
    #: The longest period to ask for at a time when catching up after an outage.
    max_catch_up_days: int = 90


@dataclass(frozen=True)
class ConnectionTestResult:
    """Outcome of testing stored or supplied credentials against an external provider."""

    ok: bool
    message_nb: str
    message_en: str
    account_label: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


class ConnectorEventBatch(list[CanonicalCommerceEvent]):
    """Canonical event list carrying pagination and sync-cursor safety metadata.

    Subclasses ``list`` so existing callers and tests treating ``fetch_events``
    output as ``list[CanonicalCommerceEvent]`` remain 100% compatible, while
    :func:`~myntos.domain.koblinger.sync.sync_connection` can inspect:

    - ``truncated``: True when an adapter hit a pagination cap or incomplete
      fetch; ``sync_cursor`` MUST NOT advance when True.
    - ``cursor_until``: Optional finalized high-water date when only a prefix
      of ``[since, until]`` completed (e.g. Vipps ``tryLater: true`` on an open
      date or chunking a > 31-day window).
    - ``advance_cursor``: Set False when no date in the window finalized at all
      (for example when ``since`` itself returned ``tryLater: true``).
    """

    def __init__(
        self,
        events: Iterable[CanonicalCommerceEvent] = (),
        *,
        truncated: bool = False,
        cursor_until: date | None = None,
        advance_cursor: bool = True,
    ) -> None:
        super().__init__(events)
        self.truncated = truncated
        self.cursor_until = cursor_until
        self.advance_cursor = advance_cursor


def compute_expires_at(expires_in: Any) -> str | None:
    """Convert an OAuth ``expires_in`` seconds value to an ASCII Unix timestamp string."""
    if expires_in is None or isinstance(expires_in, bool):
        return None
    try:
        seconds = int(Decimal(str(expires_in).strip()))
    except (ValueError, ArithmeticError):
        return None
    if seconds <= 0:
        return None
    return str(int(time.time()) + seconds)


def oauth_token_expires_soon(credentials: dict[str, Any], *, buffer_seconds: int = 120) -> bool:
    """Return True when stored OAuth ``expires_at`` is already expired or within buffer."""
    raw = credentials.get("expires_at")
    if raw is None or isinstance(raw, bool):
        return False
    text = str(raw).strip()
    if not text:
        return False
    try:
        if text.isascii() and text.isdigit():
            if len(text) > 20:
                return False
            expiry_ts = int(text)
        else:
            iso = text[:-1] + "+00:00" if text.endswith("Z") else text
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            expiry_ts = int(dt.timestamp())
    except ValueError:
        return False
    return int(time.time()) >= (expiry_ts - buffer_seconds)


def require_non_empty(mapping: dict[str, Any], key: str, *, label: str) -> str:
    """Extract a required trimmed string field or raise :class:`InvalidConnectorConfigError`."""
    raw = mapping.get(key)
    cleaned = str(raw).strip() if raw is not None else ""
    if not cleaned:
        raise InvalidConnectorConfigError(f"feltet «{label}» må fylles ut")
    return cleaned


def validate_external_https_url(raw_url: str, *, label: str) -> str:
    """Validate an external merchant URL with Myntos's SSRF guard (HTTPS, no private IPs)."""
    cleaned = raw_url.strip().rstrip("/")
    if cleaned and "://" not in cleaned:
        cleaned = f"https://{cleaned}"
    try:
        validated = validate_webhook_url(cleaned)
    except InvalidWebhookUrlError as err:
        raise InvalidConnectorConfigError(f"{label}: {err}") from err
    parsed = urlparse(validated)
    if parsed.query or parsed.fragment:
        raise InvalidConnectorConfigError(
            f"{label}: nettadressen kan ikke inneholde spørrestreng (?...) eller fragment (#...)"
        )
    path_segments = [seg for seg in parsed.path.split("/") if seg]
    lower_path = parsed.path.lower()
    if (
        parsed.params
        or "\\" in validated
        or ".." in path_segments
        or "." in path_segments
        or any(tok in lower_path for tok in ("%2e", "%2f", "%5c", "%00"))
    ):
        raise InvalidConnectorConfigError(
            f"{label}: nettadressen kan ikke inneholde sti-parametere, omvendt skråstrek eller «..»"
        )
    return validated.rstrip("/")


def oslo_date_range_to_utc(since: date, until: date) -> tuple[datetime, datetime]:
    """Convert inclusive Europe/Oslo dates ``[since, until]`` to UTC ``[start, end_excl)``."""
    start_oslo = datetime(since.year, since.month, since.day, 0, 0, 0, tzinfo=OSLO_TZ)
    next_day = until + timedelta(days=1)
    end_oslo = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=OSLO_TZ)
    return start_oslo.astimezone(UTC), end_oslo.astimezone(UTC)


async def fetch_bounded_response(
    http_client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    provider_name: str,
    max_bytes: int = _MAX_CONNECTOR_RESPONSE_BYTES,
    **kwargs: Any,
) -> tuple[int, bytes, httpx.Headers]:
    """Perform an outbound request returning ``(status_code, body_bytes, headers)``."""
    try:
        async with http_client.stream(method, url, **kwargs) as resp:
            if 300 <= resp.status_code < 400:
                raise ConnectorSyncError(
                    f"{provider_name} svarte med omdirigering (HTTP {resp.status_code}). "
                    "Bruk den endelige HTTPS-adressen uten videresending"
                )
            body = await read_bounded_response(resp, max_bytes=max_bytes)
            return resp.status_code, body, resp.headers
    except ResponseTooLargeError as err:
        raise ConnectorSyncError(
            f"svaret fra {provider_name} er større enn tillatt grense"
        ) from err
    except InvalidWebhookUrlError as err:
        raise ConnectorSyncError(f"blokkerte usikker adresse hos {provider_name}: {err}") from err


async def fetch_bounded_bytes(
    http_client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    provider_name: str,
    max_bytes: int = _MAX_CONNECTOR_RESPONSE_BYTES,
    **kwargs: Any,
) -> tuple[int, bytes]:
    """Perform an outbound request with a strict response byte ceiling and 3xx rejection."""
    status_code, body, _ = await fetch_bounded_response(
        http_client,
        method,
        url,
        provider_name=provider_name,
        max_bytes=max_bytes,
        **kwargs,
    )
    return status_code, body


def _reject_json_constant(constant: str) -> Any:
    raise ValueError(f"ugyldig JSON-konstant: {constant}")


def parse_decimal_json(raw_body: bytes, *, provider_name: str) -> Any:
    """Decode JSON bytes using ``Decimal`` for floats, rejecting ``NaN``/``Infinity``."""
    try:
        return json.loads(
            raw_body.decode("utf-8"),
            parse_float=Decimal,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, ValueError) as err:
        raise ConnectorSyncError(f"{provider_name} returnerte ugyldig JSON") from err


def to_oslo_date(raw_iso_or_ts: str | int | float | Decimal) -> date:
    """Convert an ISO-8601 timestamp or Unix epoch seconds into an Europe/Oslo calendar date."""
    if isinstance(raw_iso_or_ts, bool):
        raise InvalidConnectorConfigError("ugyldig datoformat")
    if isinstance(raw_iso_or_ts, (int, float, Decimal)):
        if isinstance(raw_iso_or_ts, Decimal) and not raw_iso_or_ts.is_finite():
            raise InvalidConnectorConfigError("ugyldig datoformat")
        try:
            ts = float(raw_iso_or_ts)
        except (OverflowError, ValueError) as err:
            raise ValueError("ugyldig datoformat") from err
        if not math.isfinite(ts):
            raise InvalidConnectorConfigError("ugyldig datoformat")
        try:
            return datetime.fromtimestamp(ts, tz=UTC).astimezone(OSLO_TZ).date()
        except (OverflowError, OSError, ValueError) as err:
            raise ValueError("ugyldig datoformat") from err
    text = str(raw_iso_or_ts).strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return date.fromisoformat(text)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.date()
    try:
        return dt.astimezone(OSLO_TZ).date()
    except OverflowError as err:
        raise ValueError("ugyldig datoformat") from err


def verify_hmac_sha256_hex(raw_body: bytes, secret: str, signature_hex: str) -> bool:
    """Constant-time verification of a lowercase/uppercase hex HMAC-SHA256 digest.

    Compares UTF-8 bytes rather than ``str`` so non-ASCII junk in inbound
    webhook headers returns ``False`` cleanly instead of raising ``TypeError``.
    """
    expected = (
        hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest().encode("ascii")
    )
    cleaned = signature_hex.strip().removeprefix("sha256=").strip().lower().encode("utf-8")
    return hmac.compare_digest(expected, cleaned)


def verify_hmac_sha256_base64(raw_body: bytes, secret: str, signature_b64: str) -> bool:
    """Constant-time verification of a base64-encoded HMAC-SHA256 digest (Shopify/Woo).

    Compares bytes so non-ASCII webhook headers return ``False`` cleanly.
    """
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest)
    return hmac.compare_digest(expected, signature_b64.strip().encode("utf-8"))


def compute_vat_pct(net_or_subtotal: Decimal, tax_amount: Decimal) -> Decimal:
    """Infer VAT percentage from net subtotal and tax amount, snapping clean Norwegian rates."""
    if tax_amount == ZERO or net_or_subtotal == ZERO:
        return Decimal("0")
    raw_pct = (abs(tax_amount) / abs(net_or_subtotal)) * Decimal("100")
    for standard in (Decimal("25"), Decimal("15"), Decimal("12"), Decimal("0")):
        if abs(raw_pct - standard) <= Decimal("0.35"):
            return standard
    return raw_pct.quantize(Decimal("0.01"))


class BaseConnectorAdapter(ABC):
    """Abstract base class implemented by every third-party connector adapter."""

    manifest: ConnectorManifest
    supports_oauth_refresh: bool = False

    def oauth_configured(self, settings: Settings) -> bool:
        """Whether optional platform OAuth app credentials are configured in settings."""
        del settings
        return False

    def can_refresh_oauth(
        self,
        *,
        credentials: dict[str, Any],
        settings: Settings,
    ) -> bool:
        """Whether stored OAuth credentials can be renewed via ``refresh_oauth_token``."""
        return bool(
            self.supports_oauth_refresh
            and str(credentials.get("refresh_token") or "").strip()
            and self.oauth_configured(settings)
        )

    async def refresh_oauth_token(
        self,
        *,
        settings: Settings,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        """Exchange a stored OAuth ``refresh_token`` for rotated access credentials."""
        del settings, credentials, config, http_client
        raise ConnectorOAuthNotConfiguredError(
            f"OAuth-fornyelse er ikke støttet for {self.manifest.name}"
        )

    def validate_inputs(
        self,
        *,
        auth_mode: AuthMode,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Validate & normalize credentials and config before persisting.

        Returns cleaned ``(credentials, config)`` dicts.
        """
        if auth_mode not in self.manifest.auth_modes:
            raise InvalidConnectorConfigError(
                f"{self.manifest.name} støtter ikke autentiseringsmetoden «{auth_mode.value}»"
            )
        allowed_cred_keys = {spec.key for spec in self.manifest.credential_fields}
        if auth_mode is AuthMode.OAUTH2:
            allowed_cred_keys |= _OAUTH_INTERNAL_CRED_KEYS
        clean_creds: dict[str, str] = {}
        for k, v in credentials.items():
            if v is None or str(k) not in allowed_cred_keys:
                continue
            val = str(v).strip()
            if val and (not val.isascii() or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in val)):
                raise InvalidConnectorConfigError(
                    "tilkoblingsnøkler kan bare inneholde vanlige ASCII-tegn uten linjeskift"
                )
            clean_creds[str(k)] = val
        allowed_config_keys = {
            spec.key for spec in self.manifest.config_fields
        } | ALLOWED_ACCOUNTING_CONFIG_KEYS
        clean_config = {k: v for k, v in config.items() if k in allowed_config_keys}
        if auth_mode is AuthMode.API_KEY:
            for spec in self.manifest.credential_fields:
                if spec.required and not clean_creds.get(spec.key):
                    raise InvalidConnectorConfigError(f"feltet «{spec.label_nb}» må fylles ut")
        for spec in self.manifest.config_fields:
            raw_val = clean_config.get(spec.key)
            val = str(raw_val).strip() if raw_val is not None else ""
            if not val and spec.default is not None:
                val = spec.default
            if spec.required and not val:
                raise InvalidConnectorConfigError(f"feltet «{spec.label_nb}» må fylles ut")
            if val and any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in val):
                raise InvalidConnectorConfigError("feltet inneholder ugyldige tegn")
            if spec.options and val:
                allowed = {opt.value for opt in spec.options}
                if val not in allowed:
                    raise InvalidConnectorConfigError(f"ugyldig valg «{val}» for «{spec.label_nb}»")
            if val:
                clean_config[spec.key] = val
        return clean_creds, clean_config

    @abstractmethod
    async def test_connection(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> ConnectionTestResult:
        """Verify live connectivity and credentials against the external provider."""

    @abstractmethod
    async def fetch_events(
        self,
        *,
        credentials: dict[str, Any],
        config: dict[str, Any],
        since: date,
        until: date,
        http_client: httpx.AsyncClient,
    ) -> list[CanonicalCommerceEvent]:
        """Pull provider payouts/orders in ``[since, until]`` and return canonical events."""

    def produces_daily_aggregates(self, config: dict[str, Any]) -> bool:
        """Whether polling gives sums for a whole day, so it must stop at yesterday."""
        del config
        return (
            self.manifest.settles_per_day
            or self.manifest.default_event_kind is EventKind.DAILY_SALES
        )

    def verify_and_parse_webhook(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
        webhook_secret: str,
        credentials: dict[str, Any],
        config: dict[str, Any],
    ) -> list[CanonicalCommerceEvent]:
        """Verify an inbound webhook signature and translate its payload into canonical events."""
        del headers, raw_body, webhook_secret, credentials, config
        raise ConnectorAuthError(f"{self.manifest.name} støtter ikke innkommende webhooks")

    def build_oauth_authorize_url(
        self,
        *,
        settings: Settings,
        state: str,
        redirect_uri: str,
        config: dict[str, Any],
    ) -> str:
        """Build the provider's OAuth 2.0 authorization URL when configured."""
        del settings, state, redirect_uri, config
        raise ConnectorOAuthNotConfiguredError(
            f"OAuth-tilkobling er ikke konfigurert for {self.manifest.name} i denne installasjonen"
        )

    def verify_oauth_callback(
        self,
        *,
        settings: Settings,
        query: Sequence[tuple[str, str]],
        config: dict[str, Any],
    ) -> None:
        """Check what the provider signs on its way back from sign-in, when it signs anything."""
        del settings, query, config

    async def exchange_oauth_code(
        self,
        *,
        settings: Settings,
        code: str,
        redirect_uri: str,
        config: dict[str, Any],
        http_client: httpx.AsyncClient,
    ) -> dict[str, Any]:
        """Exchange an OAuth 2.0 authorization code for credentials to store encrypted."""
        del settings, code, redirect_uri, config, http_client
        raise ConnectorOAuthNotConfiguredError(
            f"OAuth-tilkobling er ikke konfigurert for {self.manifest.name} i denne installasjonen"
        )
