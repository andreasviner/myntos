"""Shared response-parsing helpers for Skatteetaten HTTP API clients."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import httpx


@dataclass(frozen=True)
class ParsedErrorPayload:
    """Common fields extracted from a Skatteetaten JSON error response."""

    code: str | None
    message: str
    correlation_id: str | None
    payload: dict[str, Any] | None


def parse_error_payload(response: httpx.Response, *, default_message: str) -> ParsedErrorPayload:
    """Parse Skatteetaten's JSON error body (``kode``/``melding``/``korrelasjonsid``)."""
    code: str | None = None
    message = default_message
    correlation_id: str | None = None
    payload: dict[str, Any] | None = None

    try:
        raw: Any = response.json()
    except ValueError:
        raw = None

    if isinstance(raw, dict):
        payload = raw
        raw_code = raw.get("kode") or raw.get("code")
        raw_msg = raw.get("melding") or raw.get("message")
        raw_corr = raw.get("korrelasjonsid") or raw.get("correlationId")
        if isinstance(raw_code, str) and raw_code.strip():
            code = raw_code.strip()
        if isinstance(raw_msg, str) and raw_msg.strip():
            message = raw_msg.strip()
        if isinstance(raw_corr, str) and raw_corr.strip():
            correlation_id = raw_corr.strip()

    return ParsedErrorPayload(
        code=code,
        message=message,
        correlation_id=correlation_id,
        payload=payload,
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
