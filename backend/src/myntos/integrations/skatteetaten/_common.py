"""Shared response-parsing helpers for Skatteetaten HTTP API clients."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

_SAFE_DETAIL_KEY_RE = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,64}$")
_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _normalize_dedicated_override(raw_url: str, *, host_marker: str) -> str:
    """Append ``/v1`` if a dedicated Skatteetaten host override omits its version path."""
    cleaned = raw_url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host_marker in host and not parsed.path.strip("/"):
        return f"{cleaned}/v1"
    return cleaned


def resolve_dedicated_base_url(
    *,
    explicit_override: str | None,
    general_api_url: str | None,
    host_marker: str,
    prod_url: str,
    test_url: str,
    shared_override: str | None = None,
) -> str | None:
    """The base URL of a Skatteetaten API that has its own host, or ``None`` if unconfigured.

    Several of Skatteetaten's APIs live on ``<name>.api.skatteetaten[-test].no``
    and not under ``api.skatteetaten.no``, which answers 404 for them. The
    general ``SKATTEETATEN_API_BASE_URL`` then only says which environment this
    installation runs in. An override naming the API's own host is used as it
    stands, one naming Skatteetaten's general host picks the environment, and
    any other host (a test harness) is used as it stands.
    """
    explicit = (explicit_override or "").strip().rstrip("/")
    if explicit:
        host = (urlparse(explicit).hostname or "").lower()
        if host_marker in host:
            return _normalize_dedicated_override(explicit, host_marker=host_marker)
        if host.endswith(("skatteetaten-test.no", "sits.no")):
            return test_url
        if host in {"api.skatteetaten.no", "idporten.api.skatteetaten.no"}:
            return prod_url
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
        return None
    host = (urlparse(raw).hostname or "").lower()
    if "test" in host or host.endswith("sits.no"):
        return test_url
    return prod_url


@dataclass(frozen=True)
class ParsedErrorPayload:
    """Common fields extracted from a Skatteetaten JSON error response."""

    code: str | None
    message: str
    correlation_id: str | None
    payload: dict[str, Any] | None
    detail_keys: tuple[str, ...] = ()


def parse_error_payload(response: httpx.Response, *, default_message: str) -> ParsedErrorPayload:
    """Parse Skatteetaten JSON error bodies (``kode``/``feilkode``, ``melding``/``feilmelding``)."""
    code: str | None = None
    message = default_message
    correlation_id: str | None = None
    payload: dict[str, Any] | None = None
    detail_keys: tuple[str, ...] = ()

    try:
        raw: Any = response.json()
    except ValueError:
        raw = None

    if isinstance(raw, dict):
        payload = raw
        raw_code = raw.get("kode") or raw.get("code") or raw.get("feilkode")
        raw_msg = (
            raw.get("melding")
            or raw.get("message")
            or raw.get("beskrivelse")
            or raw.get("feilmelding")
        )
        raw_corr = raw.get("korrelasjonsid") or raw.get("correlationId")
        if isinstance(raw_code, str) and raw_code.strip():
            code = raw_code.strip()
        if isinstance(raw_msg, str) and raw_msg.strip():
            message = raw_msg.strip()
        if isinstance(raw_corr, str) and raw_corr.strip():
            correlation_id = raw_corr.strip()
        raw_details = raw.get("detaljer")
        safe_keys: list[str] = []
        if isinstance(raw_details, dict):
            safe_keys.extend(
                str(k).strip()
                for k in raw_details
                if isinstance(k, str) and _SAFE_DETAIL_KEY_RE.match(k.strip())
            )
        # Skatteetaten A-melding ``Feil`` carries ``spesifisering`` entries
        # (``{kode, melding, sti, angittVerdi}``). Extract only allowlist-shaped
        # error codes (never ``angittVerdi``, which may carry PII).
        raw_specs = raw.get("spesifisering")
        if isinstance(raw_specs, list):
            for spec in raw_specs:
                if not isinstance(spec, dict):
                    continue
                sk = spec.get("kode")
                if isinstance(sk, str) and _SAFE_DETAIL_KEY_RE.match(sk.strip()):
                    sk_clean = sk.strip()
                    if sk_clean not in safe_keys:
                        safe_keys.append(sk_clean)
        if safe_keys:
            detail_keys = tuple(safe_keys[:8])

    if not correlation_id:
        for hdr in ("x-correlation-id", "korrelasjonsid", "correlation-id"):
            val = response.headers.get(hdr)
            if isinstance(val, str) and val.strip():
                correlation_id = val.strip()[:64]
                break

    return ParsedErrorPayload(
        code=code,
        message=message,
        correlation_id=correlation_id,
        payload=payload,
        detail_keys=detail_keys,
    )


def safe_error_code(code: str | None) -> str | None:
    """``code`` when it looks like an error code, so upstream text never reaches a log."""
    return code if code is not None and _SAFE_ERROR_CODE_RE.match(code) else None


def safe_correlation_id(correlation_id: str | None) -> str | None:
    """``correlation_id`` only when it is a canonical UUID (never free text or identifiers)."""
    return correlation_id if correlation_id is not None and _UUID_RE.match(correlation_id) else None


def parse_iso_date(value: Any) -> date | None:
    """Parse an ISO date or datetime returned by Skatteetaten.

    Their ``Dato`` type allows both ``1998-12-21`` and ``19981221``.
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    raw = value.strip()
    is_basic_format = len(raw) == 8 and raw.isdecimal()
    if len(raw) < 10 and not is_basic_format:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def clean_text(value: Any, *, max_len: int = 240) -> str | None:
    """Normalise untrusted external text to single-line whitespace bounded to ``max_len``."""
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned[:max_len] if cleaned else None
