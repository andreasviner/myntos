"""Shared response-parsing helpers for Skatteetaten HTTP API clients."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx

_SAFE_DETAIL_KEY_RE = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,64}$")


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


def parse_iso_date(value: Any) -> date | None:
    """Parse an ISO date or datetime string/object returned by Skatteetaten."""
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


def clean_text(value: Any, *, max_len: int = 240) -> str | None:
    """Normalise untrusted external text to single-line whitespace bounded to ``max_len``."""
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned[:max_len] if cleaned else None
