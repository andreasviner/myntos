"""Per-company custom OpenAI-compatible AI backend configuration and runtime resolution.

Lets a company's owner or administrator connect their own AI endpoint (their own
Løynd API key, Løynd on-prem, Ollama, vLLM, llama.cpp, or another
OpenAI-compatible provider) for «Medium» and «Smart» — and optionally «Lite»
under Advanced settings — without requiring a Myntos KI subscription plan.
Image/PDF OCR stays on Myntos's built-in Løynd.

Security & privacy boundaries:
- Secrets (API keys and custom HTTP headers) are encrypted at rest with Fernet
  under ``KI_BACKEND_ENCRYPTION_KEY`` (falling back to ``WEBHOOK_ENCRYPTION_KEY``,
  ``TOTP_ENCRYPTION_KEY``, and ``GOVERNMENT_TOKEN_KEY``; fail-closed if none is
  configured). Plaintext secrets are never returned by any endpoint or logged.
- Every URL passes strict HTTPS + SSRF validation (reusing
  :mod:`myntos.domain.webhooks.ssrf`) both when saved and immediately before
  every outbound HTTP call, with redirects disabled.
- Enabling a custom backend requires explicit privacy/EEA acknowledgement from
  an Administrator or Owner. All routes are closed to agent and integration keys.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.core.clock import utc_now
from myntos.core.config import Settings, get_settings
from myntos.domain.ki.errors import (
    InvalidKiBackendConfigError,
    InvalidKiBackendUrlError,
    KiBackendNotAvailableError,
    KiBackendPrivacyConsentRequiredError,
)
from myntos.domain.ki.models import KiBackendProvider, KiCustomBackend
from myntos.domain.webhooks.errors import InvalidWebhookUrlError
from myntos.domain.webhooks.ssrf import (
    HostResolver,
    ResponseTooLargeError,
    build_ssrf_transport,
    read_bounded_response,
    validate_webhook_url,
    verify_host_addresses_async,
)
from myntos.integrations.loynd import (
    MODEL_HEADER,
    CustomEndpointConfig,
    Level,
    _build_custom_headers,
    _build_custom_payload,
    _extract_message_text,
)

logger = logging.getLogger(__name__)

DEFAULT_LOYND_BASE_URL = "https://api.loynd.no"
DEFAULT_LOYND_MEDIUM_MODEL = "medium"
DEFAULT_LOYND_SMART_MODEL = "high"

MAX_MODEL_LENGTH = 160
MAX_API_KEY_LENGTH = 512
MAX_EXTRA_BODY_KEYS = 30
MAX_EXTRA_BODY_BYTES = 4096
MAX_EXTRA_HEADERS = 10
MAX_HEADER_NAME_LENGTH = 100
MAX_HEADER_VALUE_LENGTH = 1024
MAX_EXTRA_HEADERS_BYTES = 4096
MIN_TIMEOUT_SECONDS = 10
MAX_TIMEOUT_SECONDS = 600

_FORBIDDEN_BODY_KEYS = frozenset({"messages", "stream"})
_FORBIDDEN_HEADER_NAMES = frozenset(
    {"host", "content-length", "transfer-encoding", "connection", "content-type"}
)
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")
_VERSION_SUFFIX_RE = re.compile(r"/v\d+(?:[a-z0-9_-]*)?$", re.IGNORECASE)

_LEVEL_LABELS: dict[Level, str] = {
    Level.FREE: "Lite",
    Level.MEDIUM: "Medium",
    Level.THINKING: "Smart",
    Level.ULTRA: "Ultra",
}


# Test hook: None in production so httpx uses its default transport and DNS checks.
def _default_transport() -> httpx.AsyncBaseTransport | None:
    return None


@dataclass(frozen=True)
class CustomBackendSummary:
    """Non-sensitive summary attached to ``GET /companies/{id}/ki``."""

    enabled: bool
    provider: str
    levels: tuple[Level, ...]


@dataclass(frozen=True)
class CustomBackendInput:
    """Validated fields submitted to ``PUT /companies/{id}/ki/backend`` or ``.../test``."""

    enabled: bool = False
    provider: str = KiBackendProvider.CUSTOM.value
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False
    medium_model: str | None = None
    medium_base_url: str | None = None
    medium_api_key: str | None = None
    clear_medium_api_key: bool = False
    smart_model: str | None = None
    smart_base_url: str | None = None
    smart_api_key: str | None = None
    clear_smart_api_key: bool = False
    free_model: str | None = None
    free_base_url: str | None = None
    free_api_key: str | None = None
    clear_free_api_key: bool = False
    extra_body: dict[str, Any] | None = None
    extra_headers: dict[str, str] | None = None
    clear_extra_headers: bool = False
    timeout_seconds: int | None = None
    privacy_acknowledged: bool = False


@dataclass(frozen=True)
class LevelTestResult:
    """Outcome of testing one configured KI level against the custom endpoint."""

    level: Level
    label: str
    model: str
    chat_url: str
    ok: bool
    http_status: int | None
    latency_ms: int | None
    answered_model: str | None
    detail: str


# --- Encryption & secret masking -----------------------------------------------------


_KI_BACKEND_FALLBACK_KDF_INFO = b"myntos-ki-backend-fernet-v1"


def _cipher(settings: Settings | None = None) -> Fernet | MultiFernet:
    from cryptography.fernet import MultiFernet

    from myntos.auth.idporten.vault import derive_domain_fernet_key

    cfg = settings or get_settings()
    dedicated = cfg.ki_backend_encryption_key.strip()
    key = (
        dedicated
        or cfg.webhook_encryption_key.strip()
        or cfg.totp_encryption_key.strip()
        or cfg.government_token_key.strip()
    )
    if not key:
        raise KiBackendNotAvailableError(
            "Egen KI-backend er ikke slått på i denne installasjonen (krypteringsnøkkel mangler)."
        )
    try:
        raw = key.encode("ascii")
        base_fernet = Fernet(raw)
        if dedicated:
            return base_fernet
        derived = derive_domain_fernet_key(raw, info=_KI_BACKEND_FALLBACK_KDF_INFO)
        return MultiFernet([Fernet(derived), base_fernet])
    except (ValueError, TypeError, UnicodeEncodeError) as error:
        raise KiBackendNotAvailableError(
            "Krypteringsnøkkelen for egen KI-backend er feilkonfigurert i denne installasjonen."
        ) from error


def is_backend_encryption_configured(settings: Settings | None = None) -> bool:
    """Whether a valid Fernet key is available to seal custom AI backend secrets."""
    try:
        _cipher(settings)
    except KiBackendNotAvailableError:
        return False
    return True


def seal_secret(raw: str, *, settings: Settings | None = None) -> bytes:
    """Encrypt a plaintext API key or header map for storage in ``ki_custom_backend``."""
    return _cipher(settings).encrypt(raw.encode("utf-8"))


def open_secret(blob: bytes, *, settings: Settings | None = None) -> str:
    """Decrypt a stored secret; fail closed if tampered or encryption key changed."""
    try:
        return _cipher(settings).decrypt(blob).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError) as error:
        raise KiBackendNotAvailableError(
            "Kunne ikke lese den lagrede nøkkelen for egen KI-backend. "
            "Legg inn nøkkelen på nytt eller kontakt den som drifter installasjonen."
        ) from error


def mask_api_key(raw_key: str) -> str:
    """Return a short non-secret display hint for a saved API key."""
    cleaned = raw_key.strip()
    if len(cleaned) >= 12:
        return f"{cleaned[:6]}…{cleaned[-4:]}"
    if len(cleaned) >= 6:
        return f"{cleaned[:2]}…{cleaned[-2:]}"
    return "••••"


# --- URL normalization & SSRF validation ---------------------------------------------


def _adapt_url_error(message: str) -> str:
    return message.replace("webhook-adressen", "KI-adressen").replace(
        "hooks.eksempel.no", "ki.eksempel.no"
    )


def validate_backend_url(url: str, *, settings: Settings | None = None) -> str:
    """Validate and clean a custom AI backend URL using Myntos's SSRF rules."""
    cfg = settings or get_settings()
    try:
        cleaned = validate_webhook_url(url, allow_insecure=cfg.ki_backend_allow_insecure_urls)
    except InvalidWebhookUrlError as error:
        raise InvalidKiBackendUrlError(_adapt_url_error(str(error))) from error
    parsed = urlparse(cleaned)
    if parsed.query or parsed.fragment:
        raise InvalidKiBackendUrlError(
            "KI-adressen kan ikke inneholde spørrestreng (?) eller anker (#)."
        )
    return cleaned.rstrip("/")


def _validate_optional_url(raw: str | None, *, settings: Settings) -> str | None:
    cleaned = _clean_optional_text(raw)
    if cleaned is None:
        return None
    return validate_backend_url(cleaned, settings=settings)


def resolve_chat_completions_url(base_url: str) -> str:
    """Turn a user-supplied base URL into the concrete OpenAI ``/chat/completions`` URL.

    Accepts any of:
    - ``https://api.loynd.no`` -> ``https://api.loynd.no/v1/chat/completions``
    - ``https://api.loynd.no/v1`` -> ``https://api.loynd.no/v1/chat/completions``
    - ``https://openrouter.ai/api/v1`` -> ``https://openrouter.ai/api/v1/chat/completions``
    - ``https://generativelanguage.googleapis.com/v1beta/openai`` -> ``.../openai/chat/completions``
    - ``https://ki.eksempel.no/v1/chat/completions`` -> unchanged
    """
    trimmed = base_url.strip().rstrip("/")
    parsed = urlparse(trimmed)
    path = parsed.path.rstrip("/")
    lower = path.lower()
    if lower.endswith("/chat/completions"):
        return trimmed
    if lower.endswith("/openai") or _VERSION_SUFFIX_RE.search(path) is not None:
        return f"{trimmed}/chat/completions"
    return f"{trimmed}/v1/chat/completions"


def is_loynd_host(url: str) -> bool:
    """Whether ``url`` points at Løynd's hosted domain (``loynd.no``)."""
    host = (urlparse(url).hostname or "").rstrip(".").lower()
    return host == "loynd.no" or host.endswith(".loynd.no")


# --- Input validation ----------------------------------------------------------------


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _validate_provider(provider: str) -> str:
    cleaned = provider.strip().lower()
    if cleaned not in {KiBackendProvider.LOYND.value, KiBackendProvider.CUSTOM.value}:
        raise InvalidKiBackendConfigError("Ukjent leverandørtype. Velg «loynd» eller «custom».")
    return cleaned


def _validate_model_name(value: str | None, *, label: str) -> str | None:
    cleaned = _clean_optional_text(value)
    if cleaned is None:
        return None
    if len(cleaned) > MAX_MODEL_LENGTH:
        raise InvalidKiBackendConfigError(
            f"Modellnavnet for {label} kan ha høyst {MAX_MODEL_LENGTH} tegn."
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise InvalidKiBackendConfigError(f"Modellnavnet for {label} inneholder ugyldige tegn.")
    return cleaned


def _validate_api_key(value: str | None, *, label: str) -> str | None:
    cleaned = _clean_optional_text(value)
    if cleaned is None:
        return None
    if len(cleaned) > MAX_API_KEY_LENGTH:
        raise InvalidKiBackendConfigError(
            f"API-nøkkelen for {label} kan ha høyst {MAX_API_KEY_LENGTH} tegn."
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise InvalidKiBackendConfigError(f"API-nøkkelen for {label} inneholder ugyldige tegn.")
    return cleaned


def validate_extra_body(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate optional extra JSON parameters merged into ``/chat/completions``."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise InvalidKiBackendConfigError("Ekstra JSON-parametere må være et JSON-objekt ({...}).")
    if len(raw) > MAX_EXTRA_BODY_KEYS:
        raise InvalidKiBackendConfigError(
            f"Ekstra JSON-parametere kan ha høyst {MAX_EXTRA_BODY_KEYS} nøkler."
        )
    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            raise InvalidKiBackendConfigError("Alle nøkler i ekstra JSON-parametere må være tekst.")
        k = key.strip()
        if k in _FORBIDDEN_BODY_KEYS:
            raise InvalidKiBackendConfigError(
                f"Feltet «{k}» styres av Myntos og kan ikke overstyres i ekstra JSON."
            )
        cleaned[k] = value
    try:
        encoded = json.dumps(cleaned, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise InvalidKiBackendConfigError(
            "Ekstra JSON-parametere inneholder verdier som ikke kan lagres som JSON."
        ) from error
    if len(encoded) > MAX_EXTRA_BODY_BYTES:
        raise InvalidKiBackendConfigError(
            f"Ekstra JSON-parametere kan være høyst {MAX_EXTRA_BODY_BYTES} byte."
        )
    return cleaned


def validate_extra_headers(raw: dict[str, str] | None) -> dict[str, str]:
    """Validate optional custom HTTP headers (stored Fernet-encrypted)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise InvalidKiBackendConfigError("Ekstra headere må være et JSON-objekt ({...}).")
    if len(raw) > MAX_EXTRA_HEADERS:
        raise InvalidKiBackendConfigError(
            f"Du kan legge til høyst {MAX_EXTRA_HEADERS} ekstra HTTP-headere."
        )
    cleaned: dict[str, str] = {}
    seen_lower: set[str] = set()
    for name, value in raw.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise InvalidKiBackendConfigError("Både headernavn og headerverdi må være tekst.")
        h_name = name.strip()
        h_val = value.strip()
        if not h_name or len(h_name) > MAX_HEADER_NAME_LENGTH or not _HEADER_NAME_RE.match(h_name):
            raise InvalidKiBackendConfigError(
                f"Ugyldig HTTP-headernavn: «{h_name[:40]}». "
                "Bruk bare bokstaver, tall og bindestrek."
            )
        lower = h_name.lower()
        if lower in _FORBIDDEN_HEADER_NAMES:
            raise InvalidKiBackendConfigError(
                f"HTTP-headeren «{h_name}» kan ikke overstyres av sikkerhetshensyn."
            )
        if lower in seen_lower:
            raise InvalidKiBackendConfigError(f"HTTP-headeren «{h_name}» er oppgitt flere ganger.")
        seen_lower.add(lower)
        if not h_val:
            raise InvalidKiBackendConfigError(f"HTTP-headeren «{h_name}» mangler verdi.")
        if len(h_val) > MAX_HEADER_VALUE_LENGTH:
            raise InvalidKiBackendConfigError(
                f"Verdien for HTTP-headeren «{h_name}» kan ha høyst {MAX_HEADER_VALUE_LENGTH} tegn."
            )
        if any(ch in h_val for ch in ("\r", "\n", "\x00")):
            raise InvalidKiBackendConfigError(
                f"HTTP-headeren «{h_name}» inneholder ugyldige linjeskift."
            )
        cleaned[h_name] = h_val
    encoded = json.dumps(cleaned, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_EXTRA_HEADERS_BYTES:
        raise InvalidKiBackendConfigError(
            f"Ekstra HTTP-headere kan være høyst {MAX_EXTRA_HEADERS_BYTES} byte til sammen."
        )
    return cleaned


def _validate_timeout(timeout_seconds: int | None) -> int | None:
    if timeout_seconds is None:
        return None
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int):
        raise InvalidKiBackendConfigError("Tidsgrense må være et heltall i sekunder.")
    if not (MIN_TIMEOUT_SECONDS <= timeout_seconds <= MAX_TIMEOUT_SECONDS):
        raise InvalidKiBackendConfigError(
            f"Tidsgrense må være mellom {MIN_TIMEOUT_SECONDS} og {MAX_TIMEOUT_SECONDS} sekunder."
        )
    return timeout_seconds


# --- CRUD & resolution ---------------------------------------------------------------


async def get_custom_backend(db: AsyncSession, company_id: int) -> KiCustomBackend | None:
    """Return this company's ``KiCustomBackend`` row, or ``None`` if never configured."""
    row: KiCustomBackend | None = await db.scalar(
        select(KiCustomBackend).where(KiCustomBackend.company_id == company_id)
    )
    return row


def configured_levels(row: KiCustomBackend | None) -> tuple[Level, ...]:
    """Which KI levels ``row`` has both a model name and an effective URL for."""
    if row is None or not row.enabled:
        return ()
    levels: list[Level] = []
    if row.free_model and (row.free_base_url or row.base_url):
        levels.append(Level.FREE)
    if row.medium_model and (row.medium_base_url or row.base_url):
        levels.append(Level.MEDIUM)
    if row.smart_model and (row.smart_base_url or row.base_url):
        levels.append(Level.THINKING)
    return tuple(levels)


def resolved_urls_for_row(row: KiCustomBackend | None) -> dict[str, str]:
    """Concrete ``/chat/completions`` URLs per configured level (for UI display)."""
    if row is None:
        return {}
    out: dict[str, str] = {}
    pairs = (
        (Level.FREE, row.free_model, row.free_base_url or row.base_url),
        (Level.MEDIUM, row.medium_model, row.medium_base_url or row.base_url),
        (Level.THINKING, row.smart_model, row.smart_base_url or row.base_url),
    )
    for level, model_id, raw_url in pairs:
        if model_id and raw_url:
            out[level.value] = resolve_chat_completions_url(raw_url)
    return out


async def summary_for_company(db: AsyncSession, company_id: int) -> CustomBackendSummary | None:
    """Non-sensitive summary for ``GET /companies/{id}/ki``, or ``None`` when disabled."""
    row = await get_custom_backend(db, company_id)
    levels = configured_levels(row)
    if row is None or not row.enabled or not levels:
        return None
    return CustomBackendSummary(enabled=True, provider=row.provider, levels=levels)


def _row_urls_signature(row: KiCustomBackend | None) -> tuple[str | None, ...]:
    if row is None:
        return (None, None, None, None)
    return (row.base_url, row.medium_base_url, row.smart_base_url, row.free_base_url)


def _resolve_secret_update(
    *,
    existing_blob: bytes | None,
    existing_hint: str | None,
    new_key: str | None,
    clear: bool,
    settings: Settings,
) -> tuple[bytes | None, str | None]:
    if clear:
        return None, None
    if new_key is not None:
        return seal_secret(new_key, settings=settings), mask_api_key(new_key)
    return existing_blob, existing_hint


async def upsert_custom_backend(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int | None,
    data: CustomBackendInput,
    settings: Settings | None = None,
) -> KiCustomBackend:
    """Create or update ``company_id``'s custom AI backend configuration."""
    cfg = settings or get_settings()
    existing = await get_custom_backend(db, company_id)

    provider = _validate_provider(data.provider)
    raw_base_url = _clean_optional_text(data.base_url)
    if provider == KiBackendProvider.LOYND.value and raw_base_url is None:
        raw_base_url = DEFAULT_LOYND_BASE_URL

    base_url = _validate_optional_url(raw_base_url, settings=cfg)
    medium_base_url = _validate_optional_url(data.medium_base_url, settings=cfg)
    smart_base_url = _validate_optional_url(data.smart_base_url, settings=cfg)
    free_base_url = _validate_optional_url(data.free_base_url, settings=cfg)

    medium_model = _validate_model_name(data.medium_model, label="Medium")
    smart_model = _validate_model_name(data.smart_model, label="Smart")
    free_model = _validate_model_name(data.free_model, label="Lite")

    new_api_key = _validate_api_key(data.api_key, label="standard")
    new_medium_key = _validate_api_key(data.medium_api_key, label="Medium")
    new_smart_key = _validate_api_key(data.smart_api_key, label="Smart")
    new_free_key = _validate_api_key(data.free_api_key, label="Lite")

    extra_body = validate_extra_body(data.extra_body)
    timeout_seconds = _validate_timeout(data.timeout_seconds)

    def _origin(raw: str | None) -> tuple[str, str, int | None] | None:
        if not raw:
            return None
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if scheme == "https" else (80 if scheme == "http" else None))
        return (scheme, host, port) if scheme and host else None

    def _same_origin(new_url: str | None, old_url: str | None) -> bool:
        return old_url is not None and _origin(new_url) == _origin(old_url)

    # Never carry stored write-only API keys or custom auth headers across a
    # host/origin change: an attacker could otherwise swap base_url to a
    # collector server and exfiltrate the saved plaintext secrets.
    keep_shared = existing is not None and _same_origin(base_url, existing.base_url)
    keep_medium = existing is not None and _same_origin(
        medium_base_url or base_url, existing.medium_base_url or existing.base_url
    )
    keep_smart = existing is not None and _same_origin(
        smart_base_url or base_url, existing.smart_base_url or existing.base_url
    )
    keep_free = existing is not None and _same_origin(
        free_base_url or base_url, existing.free_base_url or existing.base_url
    )

    # Seal secrets only when new secrets are submitted (fail-closed if no Fernet key).
    api_key_encrypted, api_key_hint = _resolve_secret_update(
        existing_blob=existing.api_key_encrypted if (existing and keep_shared) else None,
        existing_hint=existing.api_key_hint if (existing and keep_shared) else None,
        new_key=new_api_key,
        clear=data.clear_api_key,
        settings=cfg,
    )
    medium_key_encrypted, medium_key_hint = _resolve_secret_update(
        existing_blob=existing.medium_api_key_encrypted if (existing and keep_medium) else None,
        existing_hint=existing.medium_api_key_hint if (existing and keep_medium) else None,
        new_key=new_medium_key,
        clear=data.clear_medium_api_key,
        settings=cfg,
    )
    smart_key_encrypted, smart_key_hint = _resolve_secret_update(
        existing_blob=existing.smart_api_key_encrypted if (existing and keep_smart) else None,
        existing_hint=existing.smart_api_key_hint if (existing and keep_smart) else None,
        new_key=new_smart_key,
        clear=data.clear_smart_api_key,
        settings=cfg,
    )
    free_key_encrypted, free_key_hint = _resolve_secret_update(
        existing_blob=existing.free_api_key_encrypted if (existing and keep_free) else None,
        existing_hint=existing.free_api_key_hint if (existing and keep_free) else None,
        new_key=new_free_key,
        clear=data.clear_free_api_key,
        settings=cfg,
    )

    all_origins_unchanged = existing is not None and (
        keep_shared
        and (medium_base_url is None or _same_origin(medium_base_url, existing.medium_base_url))
        and (smart_base_url is None or _same_origin(smart_base_url, existing.smart_base_url))
        and (free_base_url is None or _same_origin(free_base_url, existing.free_base_url))
    )
    if data.clear_extra_headers:
        extra_headers_encrypted = None
        extra_header_names: list[str] = []
    elif data.extra_headers is not None:
        validated_headers = validate_extra_headers(data.extra_headers)
        if validated_headers:
            extra_headers_encrypted = seal_secret(
                json.dumps(validated_headers, sort_keys=True), settings=cfg
            )
            extra_header_names = sorted(validated_headers.keys())
        else:
            extra_headers_encrypted = None
            extra_header_names = []
    elif existing is not None and all_origins_unchanged:
        extra_headers_encrypted = existing.extra_headers_encrypted
        extra_header_names = list(existing.extra_header_names)
    else:
        extra_headers_encrypted = None
        extra_header_names = []

    new_urls = (base_url, medium_base_url, smart_base_url, free_base_url)
    urls_changed = new_urls != _row_urls_signature(existing)

    if data.enabled:
        active_tiers = [
            (
                "Medium",
                medium_model,
                medium_base_url or base_url,
                medium_key_encrypted or api_key_encrypted,
            ),
            (
                "Smart",
                smart_model,
                smart_base_url or base_url,
                smart_key_encrypted or api_key_encrypted,
            ),
            (
                "Lite",
                free_model,
                free_base_url or base_url,
                free_key_encrypted or api_key_encrypted,
            ),
        ]
        configured_any = False
        for tier_label, model_id, tier_url, tier_key in active_tiers:
            if not model_id:
                continue
            if not tier_url:
                raise InvalidKiBackendConfigError(
                    f"Legg inn en HTTPS-adresse (URL) for {tier_label}-modellen før du slår på "
                    "egen KI-backend."
                )
            if (
                provider == KiBackendProvider.LOYND.value
                and is_loynd_host(tier_url)
                and not tier_key
            ):
                raise InvalidKiBackendConfigError(
                    "Lim inn din egen Løynd API-nøkkel før du slår på Løynd-oppsettet."
                )
            configured_any = True
        if not configured_any:
            raise InvalidKiBackendConfigError(
                "Legg inn minst et modellnavn (for eksempel Medium eller Smart) før du slår på "
                "egen KI-backend."
            )
        previously_consented = (
            existing is not None
            and existing.privacy_acknowledged_at is not None
            and not urls_changed
        )
        if not data.privacy_acknowledged and not previously_consented:
            raise KiBackendPrivacyConsentRequiredError(
                "Du må bekrefte at selskapet selv har ansvaret for personvern og hvor endepunktet "
                "kjører før du slår på egen KI-backend."
            )

    now = utc_now()
    if existing is None:
        existing = KiCustomBackend(company_id=company_id)
        db.add(existing)

    existing.enabled = data.enabled
    existing.provider = provider
    existing.base_url = base_url
    existing.api_key_encrypted = api_key_encrypted
    existing.api_key_hint = api_key_hint
    existing.medium_model = medium_model
    existing.medium_base_url = medium_base_url
    existing.medium_api_key_encrypted = medium_key_encrypted
    existing.medium_api_key_hint = medium_key_hint
    existing.smart_model = smart_model
    existing.smart_base_url = smart_base_url
    existing.smart_api_key_encrypted = smart_key_encrypted
    existing.smart_api_key_hint = smart_key_hint
    existing.free_model = free_model
    existing.free_base_url = free_base_url
    existing.free_api_key_encrypted = free_key_encrypted
    existing.free_api_key_hint = free_key_hint
    existing.extra_body = extra_body
    existing.extra_headers_encrypted = extra_headers_encrypted
    existing.extra_header_names = extra_header_names
    existing.timeout_seconds = timeout_seconds
    if data.privacy_acknowledged:
        existing.privacy_acknowledged_at = now
    elif urls_changed and not data.enabled:
        # Changing URLs clears prior consent so enabling later re-confirms the new host.
        existing.privacy_acknowledged_at = None
    existing.updated_by_user_id = user_id
    existing.updated_at = now

    await db.flush()
    return existing


async def delete_custom_backend(db: AsyncSession, company_id: int) -> None:
    """Remove the company's custom AI backend and all encrypted credentials."""
    await db.execute(delete(KiCustomBackend).where(KiCustomBackend.company_id == company_id))
    await db.flush()


def _decrypt_headers(blob: bytes | None, *, settings: Settings) -> dict[str, str]:
    if blob is None:
        return {}
    raw = open_secret(blob, settings=settings)
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items()}


def _build_target(
    *,
    provider: str,
    raw_url: str | None,
    model_id: str | None,
    api_key: str | None,
    extra_headers: dict[str, str],
    extra_body: dict[str, Any],
    timeout_seconds: int | None,
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None,
    resolver: HostResolver | None,
) -> CustomEndpointConfig | None:
    if not model_id or not raw_url:
        return None
    chat_url = resolve_chat_completions_url(raw_url)
    return CustomEndpointConfig(
        chat_url=chat_url,
        model=model_id,
        api_key=api_key,
        extra_headers=dict(extra_headers),
        extra_body=dict(extra_body),
        timeout_seconds=float(timeout_seconds) if timeout_seconds is not None else None,
        provider=provider,
        send_loynd_no_search=(provider == KiBackendProvider.LOYND.value or is_loynd_host(chat_url)),
        allow_insecure_urls=settings.ki_backend_allow_insecure_urls,
        transport=transport,
        resolver=resolver,
    )


def _url_origin(raw: str | None) -> tuple[str, str, int | None] | None:
    if not raw:
        return None
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if scheme == "https" else (80 if scheme == "http" else None))
    return (scheme, host, port) if scheme and host else None


def _same_origin(new_url: str | None, old_url: str | None) -> bool:
    return old_url is not None and _url_origin(new_url) == _url_origin(old_url)


def _tier_inherits_shared(tier_base_url: str | None, base_url: str | None) -> bool:
    """Whether a tier URL shares the origin of ``base_url`` and may inherit shared secrets."""
    return tier_base_url is None or _same_origin(tier_base_url, base_url)


async def resolve_custom_targets(
    db: AsyncSession,
    company_id: int,
    *,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
) -> dict[Level, CustomEndpointConfig]:
    """Return runtime :class:`CustomEndpointConfig` per active level for ``company_id``.

    Returns an empty dict when no custom backend is enabled. If stored secrets
    cannot be decrypted (for example after an encryption key change), logs a
    warning and returns an empty dict so Myntos degrades safely rather than
    crashing bookkeeping requests.
    """
    row = await get_custom_backend(db, company_id)
    if row is None or not row.enabled:
        return {}
    cfg = settings or get_settings()
    resolved_transport = transport if transport is not None else _default_transport()

    try:
        shared_key = (
            open_secret(row.api_key_encrypted, settings=cfg)
            if row.api_key_encrypted is not None
            else None
        )
        medium_key = (
            open_secret(row.medium_api_key_encrypted, settings=cfg)
            if row.medium_api_key_encrypted is not None
            else (shared_key if _tier_inherits_shared(row.medium_base_url, row.base_url) else None)
        )
        smart_key = (
            open_secret(row.smart_api_key_encrypted, settings=cfg)
            if row.smart_api_key_encrypted is not None
            else (shared_key if _tier_inherits_shared(row.smart_base_url, row.base_url) else None)
        )
        free_key = (
            open_secret(row.free_api_key_encrypted, settings=cfg)
            if row.free_api_key_encrypted is not None
            else (shared_key if _tier_inherits_shared(row.free_base_url, row.base_url) else None)
        )
        extra_headers = _decrypt_headers(row.extra_headers_encrypted, settings=cfg)
    except (KiBackendNotAvailableError, ValueError):
        logger.exception(
            "Could not decrypt custom KI backend secrets for company %d; falling back",
            company_id,
        )
        return {}

    extra_body = dict(row.extra_body) if isinstance(row.extra_body, dict) else {}
    targets: dict[Level, CustomEndpointConfig] = {}

    for level, model_id, raw_tier_url, tier_key in (
        (Level.FREE, row.free_model, row.free_base_url, free_key),
        (Level.MEDIUM, row.medium_model, row.medium_base_url, medium_key),
        (Level.THINKING, row.smart_model, row.smart_base_url, smart_key),
    ):
        tier_url = raw_tier_url or row.base_url
        tier_headers = extra_headers if _tier_inherits_shared(raw_tier_url, row.base_url) else {}
        target = _build_target(
            provider=row.provider,
            raw_url=tier_url,
            model_id=model_id,
            api_key=tier_key,
            extra_headers=tier_headers,
            extra_body=extra_body,
            timeout_seconds=row.timeout_seconds,
            settings=cfg,
            transport=resolved_transport,
            resolver=resolver,
        )
        if target is not None:
            targets[level] = target

    return targets


async def has_active_custom_backend(db: AsyncSession, company_id: int) -> bool:
    """Whether ``company_id`` currently has an enabled custom backend covering any level."""
    row = await get_custom_backend(db, company_id)
    return bool(configured_levels(row))


# --- Connection testing --------------------------------------------------------------


def _test_error_message(status_code: int) -> str:
    if status_code == 401:
        return "Avvist med HTTP 401: sjekk API-nøkkelen."
    if status_code == 402:
        return "Avvist med HTTP 402: saldo eller kvote hos leverandøren er brukt opp."
    if status_code == 403:
        return "Avvist med HTTP 403: nøkkelen har ikke tilgang til denne modellen eller regionen."
    if status_code == 404:
        return "Fant ikke endepunktet eller modellen (HTTP 404): sjekk adressen og modellnavnet."
    if status_code == 400:
        return (
            "Serveren avviste forespørselen (HTTP 400): sjekk modellnavn og eventuelle ekstra "
            "JSON-parametere."
        )
    if status_code == 429:
        return "For mange forespørsler (HTTP 429): prøv igjen om litt."
    if status_code >= 500:
        return f"Serveren svarte med feil (HTTP {status_code})."
    return f"Uventet HTTP-status {status_code}."


async def _test_single_target(
    level: Level,
    target: CustomEndpointConfig,
) -> LevelTestResult:
    label = _LEVEL_LABELS[level]
    try:
        validate_webhook_url(target.chat_url, allow_insecure=target.allow_insecure_urls)
        if target.resolver is not None and target.transport is not None:
            await verify_host_addresses_async(
                target.chat_url,
                allow_insecure=target.allow_insecure_urls,
                resolver=target.resolver,
            )
    except InvalidWebhookUrlError:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=None,
            latency_ms=None,
            answered_model=None,
            detail="Blokkert av sikkerhetssjekk (privat eller lokal nettverksadresse).",
        )

    payload = _build_custom_payload(
        cfg=target,
        level=level,
        system="Svar bare med ordet OK.",
        prompt="OK",
        max_tokens=16,
        history=(),
        stream_flag=False,
    )
    headers = _build_custom_headers(target)
    read_limit = min(float(target.timeout_seconds or 25.0), 30.0)
    timeout = httpx.Timeout(read_limit, connect=5.0)
    started = time.monotonic()

    effective_transport = (
        target.transport
        if target.transport is not None
        else build_ssrf_transport(
            allow_insecure=target.allow_insecure_urls,
            resolver=target.resolver,
        )
    )
    try:
        async with (
            httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=effective_transport,
                trust_env=False,
            ) as client,
            client.stream("POST", target.chat_url, json=payload, headers=headers) as response,
        ):
            status_code = response.status_code
            response_headers = response.headers
            raw_body = (
                await read_bounded_response(response, max_bytes=2 * 1024 * 1024)
                if 200 <= status_code < 300
                else b""
            )
    except InvalidWebhookUrlError:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=None,
            latency_ms=int((time.monotonic() - started) * 1000),
            answered_model=None,
            detail="Blokkert av sikkerhetssjekk (privat eller lokal nettverksadresse).",
        )
    except ResponseTooLargeError:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=None,
            latency_ms=int((time.monotonic() - started) * 1000),
            answered_model=None,
            detail="Svaret fra serveren var for stort og ble avvist av sikkerhetshensyn.",
        )
    except httpx.TimeoutException:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=None,
            latency_ms=int((time.monotonic() - started) * 1000),
            answered_model=None,
            detail="Fikk ikke svar innen tidsfristen. Sjekk at serveren kjører og når ut.",
        )
    except (httpx.HTTPError, httpx.InvalidURL):
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=None,
            latency_ms=int((time.monotonic() - started) * 1000),
            answered_model=None,
            detail="Klarte ikke å koble til serveren. Sjekk domene, HTTPS-sertifikat og brannmur.",
        )

    elapsed_ms = int((time.monotonic() - started) * 1000)
    if 300 <= status_code < 400:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=status_code,
            latency_ms=elapsed_ms,
            answered_model=None,
            detail="Videresending (3xx) avvist. Oppgi den endelige HTTPS-adressen direkte.",
        )

    if status_code >= 400:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=status_code,
            latency_ms=elapsed_ms,
            answered_model=None,
            detail=_test_error_message(status_code),
        )

    try:
        body = json.loads(raw_body)
    except ValueError:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=status_code,
            latency_ms=elapsed_ms,
            answered_model=None,
            detail="Serveren svarte ikke med gyldig JSON. Sjekk at adressen peker på et "
            "OpenAI-kompatibelt API.",
        )

    if not isinstance(body, dict) or _extract_message_text(body) is None:
        return LevelTestResult(
            level=level,
            label=label,
            model=target.model,
            chat_url=target.chat_url,
            ok=False,
            http_status=status_code,
            latency_ms=elapsed_ms,
            answered_model=None,
            detail="Svaret manglet OpenAI-feltet choices[0].message.content.",
        )

    answered_model = (
        response_headers.get(MODEL_HEADER)
        or (body.get("model") if isinstance(body.get("model"), str) else None)
        or target.model
    )
    return LevelTestResult(
        level=level,
        label=label,
        model=target.model,
        chat_url=target.chat_url,
        ok=True,
        http_status=status_code,
        latency_ms=elapsed_ms,
        answered_model=answered_model,
        detail=f"Tilkoblet ({elapsed_ms} ms).",
    )


async def test_custom_backend(
    db: AsyncSession,
    *,
    company_id: int,
    draft: CustomBackendInput | None = None,
    only_level: Level | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: HostResolver | None = None,
) -> list[LevelTestResult]:
    """Send a small probe completion to each configured level (saved or draft)."""
    cfg = settings or get_settings()
    existing = await get_custom_backend(db, company_id)
    resolved_transport = transport if transport is not None else _default_transport()

    if draft is None:
        if existing is None:
            raise InvalidKiBackendConfigError(
                "Ingen egen KI-backend er lagret ennå. Fyll inn adresse og modell først."
            )
        provider = existing.provider
        base_url = existing.base_url
        medium_model = existing.medium_model
        medium_base_url = existing.medium_base_url
        smart_model = existing.smart_model
        smart_base_url = existing.smart_base_url
        free_model = existing.free_model
        free_base_url = existing.free_base_url
        extra_body = dict(existing.extra_body) if isinstance(existing.extra_body, dict) else {}
        timeout_seconds = existing.timeout_seconds
        shared_key = (
            open_secret(existing.api_key_encrypted, settings=cfg)
            if existing.api_key_encrypted is not None
            else None
        )
        medium_key = (
            open_secret(existing.medium_api_key_encrypted, settings=cfg)
            if existing.medium_api_key_encrypted is not None
            else (shared_key if _tier_inherits_shared(medium_base_url, base_url) else None)
        )
        smart_key = (
            open_secret(existing.smart_api_key_encrypted, settings=cfg)
            if existing.smart_api_key_encrypted is not None
            else (shared_key if _tier_inherits_shared(smart_base_url, base_url) else None)
        )
        free_key = (
            open_secret(existing.free_api_key_encrypted, settings=cfg)
            if existing.free_api_key_encrypted is not None
            else (shared_key if _tier_inherits_shared(free_base_url, base_url) else None)
        )
        extra_headers = _decrypt_headers(existing.extra_headers_encrypted, settings=cfg)
    else:
        provider = _validate_provider(draft.provider)
        raw_base = _clean_optional_text(draft.base_url)
        if provider == KiBackendProvider.LOYND.value and raw_base is None:
            raw_base = DEFAULT_LOYND_BASE_URL
        base_url = _validate_optional_url(raw_base, settings=cfg)
        medium_base_url = _validate_optional_url(draft.medium_base_url, settings=cfg)
        smart_base_url = _validate_optional_url(draft.smart_base_url, settings=cfg)
        free_base_url = _validate_optional_url(draft.free_base_url, settings=cfg)
        medium_model = _validate_model_name(draft.medium_model, label="Medium")
        smart_model = _validate_model_name(draft.smart_model, label="Smart")
        free_model = _validate_model_name(draft.free_model, label="Lite")
        extra_body = validate_extra_body(draft.extra_body)
        timeout_seconds = _validate_timeout(draft.timeout_seconds)

        def _draft_origin(raw: str | None) -> tuple[str, str, int | None] | None:
            if not raw:
                return None
            parsed = urlparse(raw)
            scheme = parsed.scheme.lower()
            host = (parsed.hostname or "").lower()
            port = parsed.port or (443 if scheme == "https" else (80 if scheme == "http" else None))
            return (scheme, host, port) if scheme and host else None

        def _same_draft_origin(new_url: str | None, old_url: str | None) -> bool:
            return old_url is not None and _draft_origin(new_url) == _draft_origin(old_url)

        # Prefer newly typed keys; only fall back to stored encrypted keys when
        # the target origin matches the stored URL (prevents exfiltrating stored
        # secrets by dry-run testing against an attacker-controlled URL).
        def _pick_key(
            typed: str | None,
            clear: bool,
            stored_blob: bytes | None,
            can_reuse_stored: bool,
            fallback: str | None,
            label: str,
        ) -> str | None:
            if clear:
                return fallback
            cleaned = _validate_api_key(typed, label=label)
            if cleaned is not None:
                return cleaned
            if stored_blob is not None and can_reuse_stored:
                return open_secret(stored_blob, settings=cfg)
            return fallback

        shared_same_origin = existing is not None and _same_draft_origin(
            base_url, existing.base_url
        )
        medium_same_origin = existing is not None and _same_draft_origin(
            medium_base_url or base_url, existing.medium_base_url or existing.base_url
        )
        smart_same_origin = existing is not None and _same_draft_origin(
            smart_base_url or base_url, existing.smart_base_url or existing.base_url
        )
        free_same_origin = existing is not None and _same_draft_origin(
            free_base_url or base_url, existing.free_base_url or existing.base_url
        )

        shared_key = _pick_key(
            draft.api_key,
            draft.clear_api_key,
            existing.api_key_encrypted if existing else None,
            shared_same_origin,
            None,
            "standard",
        )
        medium_key = _pick_key(
            draft.medium_api_key,
            draft.clear_medium_api_key,
            existing.medium_api_key_encrypted if existing else None,
            medium_same_origin,
            shared_key if (medium_same_origin or draft.api_key is not None) else None,
            "Medium",
        )
        smart_key = _pick_key(
            draft.smart_api_key,
            draft.clear_smart_api_key,
            existing.smart_api_key_encrypted if existing else None,
            smart_same_origin,
            shared_key if (smart_same_origin or draft.api_key is not None) else None,
            "Smart",
        )
        free_key = _pick_key(
            draft.free_api_key,
            draft.clear_free_api_key,
            existing.free_api_key_encrypted if existing else None,
            free_same_origin,
            shared_key if (free_same_origin or draft.api_key is not None) else None,
            "Lite",
        )
        headers_same_origin = existing is not None and (
            shared_same_origin
            and (
                medium_base_url is None
                or _same_draft_origin(medium_base_url, existing.medium_base_url)
            )
            and (
                smart_base_url is None
                or _same_draft_origin(smart_base_url, existing.smart_base_url)
            )
            and (free_base_url is None or _same_draft_origin(free_base_url, existing.free_base_url))
        )
        if draft.clear_extra_headers:
            extra_headers = {}
        elif draft.extra_headers is not None:
            extra_headers = validate_extra_headers(draft.extra_headers)
        elif existing and existing.extra_headers_encrypted is not None and headers_same_origin:
            extra_headers = _decrypt_headers(existing.extra_headers_encrypted, settings=cfg)
        else:
            extra_headers = {}

    candidates = [
        (Level.MEDIUM, medium_model, medium_base_url, medium_key),
        (Level.THINKING, smart_model, smart_base_url, smart_key),
        (Level.FREE, free_model, free_base_url, free_key),
    ]
    targets: list[tuple[Level, CustomEndpointConfig]] = []
    for level, model_id, raw_tier_url, tier_key in candidates:
        if only_level is not None and level is not only_level:
            continue
        tier_url = raw_tier_url or base_url
        tier_headers = extra_headers if _tier_inherits_shared(raw_tier_url, base_url) else {}
        target = _build_target(
            provider=provider,
            raw_url=tier_url,
            model_id=model_id,
            api_key=tier_key,
            extra_headers=tier_headers,
            extra_body=extra_body,
            timeout_seconds=timeout_seconds,
            settings=cfg,
            transport=resolved_transport,
            resolver=resolver,
        )
        if target is not None:
            targets.append((level, target))

    if not targets:
        raise InvalidKiBackendConfigError(
            "Fyll inn adresse og minst et modellnavn (for eksempel Medium eller Smart) før du "
            "tester tilkoblingen."
        )

    results: list[LevelTestResult] = []
    for level, target in targets:
        results.append(await _test_single_target(level, target))
    return results
