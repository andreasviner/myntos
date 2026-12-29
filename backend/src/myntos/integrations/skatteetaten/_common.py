"""Shared response-parsing helpers for Skatteetaten HTTP API clients."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

import httpx

from myntos.integrations._http_safety import (
    _FNR_RE,
    MAX_ERROR_RESPONSE_BYTES,
    ResponseTooLargeError,
    send_bounded_request,
)

__all__ = [
    "MAX_ERROR_RESPONSE_BYTES",
    "ParsedErrorPayload",
    "ResponseTooLargeError",
    "clean_scalar_text",
    "clean_text",
    "parse_error_payload",
    "parse_iso_date",
    "parse_json_decimal",
    "resolve_dedicated_base_url",
    "safe_correlation_id",
    "safe_error_code",
    "send_bounded_request",
    "strip_control_chars",
    "validate_header_value",
]


# Strip NUL (\x00) and C0/DEL control bytes (preserving TAB, LF, CR for whitespace normalization)
# so untrusted upstream payloads can never cause PostgreSQL UTF-8 500 errors or control injection.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_DETAIL_KEY_RE = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,64}$")
_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def strip_control_chars(value: str) -> str:
    """Strip NUL and C0/DEL control bytes while keeping TAB, LF, and CR."""
    return _CONTROL_CHARS_RE.sub("", value)


def validate_header_value(
    value: str,
    *,
    label: str = "header value",
    error_cls: type[Exception] = ValueError,
    max_len: int = 256,
) -> str:
    """Validate a single outbound HTTP header value against CR/LF/NUL injection."""
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > max_len
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)
    ):
        raise error_cls(f"invalid {label}")
    return cleaned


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


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"unsupported JSON numeric constant: {token}")


def parse_json_decimal(raw: httpx.Response | bytes | str) -> Any:
    """Decode JSON with floats parsed directly as :class:`Decimal`, rejecting NaN/Infinity."""
    if isinstance(raw, httpx.Response):
        text = raw.content.decode("utf-8")
    elif isinstance(raw, bytes):
        text = raw.decode("utf-8")
    else:
        text = raw
    return json.loads(
        text,
        parse_float=Decimal,
        parse_constant=_reject_json_constant,
    )


def parse_error_payload(response: httpx.Response, *, default_message: str) -> ParsedErrorPayload:
    """Parse Skatteetaten JSON error bodies (``kode``/``feilkode``, ``melding``/``feilmelding``)."""
    code: str | None = None
    message = default_message
    correlation_id: str | None = None
    payload: dict[str, Any] | None = None
    detail_keys: tuple[str, ...] = ()

    try:
        raw: Any = parse_json_decimal(response)
    except (UnicodeDecodeError, ValueError, RecursionError):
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
        cleaned_msg = clean_text(raw_msg, max_len=2000)
        if cleaned_msg is not None:
            message = cleaned_msg
        cleaned_corr = clean_text(raw_corr, max_len=64)
        if cleaned_corr is not None:
            correlation_id = cleaned_corr
        raw_details = raw.get("detaljer")
        safe_keys: list[str] = []
        if isinstance(raw_details, dict):
            for k in raw_details:
                if len(safe_keys) >= 8:
                    break
                if not isinstance(k, str):
                    continue
                k_clean = k.strip()
                if _SAFE_DETAIL_KEY_RE.fullmatch(k_clean) and not _FNR_RE.search(k_clean):
                    safe_keys.append(k_clean)
        # Skatteetaten A-melding ``Feil`` carries ``spesifisering`` entries
        # (``{kode, melding, sti, angittVerdi}``). Extract only allowlist-shaped
        # error codes (never ``angittVerdi``, which may carry PII).
        raw_specs = raw.get("spesifisering")
        if isinstance(raw_specs, list) and len(safe_keys) < 8:
            for spec in raw_specs:
                if len(safe_keys) >= 8:
                    break
                if not isinstance(spec, dict):
                    continue
                sk = spec.get("kode")
                if isinstance(sk, str):
                    sk_clean = sk.strip()
                    if (
                        _SAFE_DETAIL_KEY_RE.fullmatch(sk_clean)
                        and not _FNR_RE.search(sk_clean)
                        and sk_clean not in safe_keys
                    ):
                        safe_keys.append(sk_clean)
        if safe_keys:
            detail_keys = tuple(safe_keys)

    if not correlation_id:
        for hdr in ("x-correlation-id", "korrelasjonsid", "correlation-id"):
            val = clean_text(response.headers.get(hdr), max_len=64)
            if val is not None:
                correlation_id = val
                break

    return ParsedErrorPayload(
        code=code,
        message=message,
        correlation_id=correlation_id,
        payload=payload,
        detail_keys=detail_keys,
    )


def safe_error_code(code: str | None) -> str | None:
    """``code`` when it looks like an error code (never free text, newlines, or 11-digit fnr)."""
    if code is None or not _SAFE_ERROR_CODE_RE.fullmatch(code):
        return None
    if _FNR_RE.search(code):
        return None
    return code


def safe_correlation_id(correlation_id: str | None) -> str | None:
    """``correlation_id`` only when it is a canonical UUID (never free text or identifiers)."""
    return (
        correlation_id
        if correlation_id is not None and _UUID_RE.fullmatch(correlation_id)
        else None
    )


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
    is_basic_format = len(raw) == 8 and raw.isascii() and raw.isdigit()
    if len(raw) < 10 and not is_basic_format:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def clean_text(value: Any, *, max_len: int = 240) -> str | None:
    """Normalise untrusted external text to single-line whitespace bounded to ``max_len``.

    Strips NUL (``\\x00``) and C0/DEL control bytes before collapsing whitespace
    so upstream payloads cannot trigger PostgreSQL UTF-8 500 errors.
    """
    if not isinstance(value, str):
        return None
    cleaned = " ".join(_CONTROL_CHARS_RE.sub("", value).split()).strip()
    return cleaned[:max_len] if cleaned else None


def clean_scalar_text(value: Any, *, max_len: int = 240) -> str | None:
    """Clean a string or non-bool integer scalar, rejecting containers like dicts/lists."""
    if isinstance(value, str):
        return clean_text(value, max_len=max_len)
    if isinstance(value, int) and not isinstance(value, bool):
        return clean_text(str(value), max_len=max_len)
    return None
