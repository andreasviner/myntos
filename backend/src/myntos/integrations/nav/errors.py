"""Shared error hierarchy and zero-PII wire helpers for NAV LPS HTTP clients.

All three NAV LPS APIs (Sykepenger, Foreldrepenger, Sykdom i familien / K9)
accept raw Maskinporten systembruker JWTs directly (no Altinn token exchange)
and carry sensitive employee national IDs (fødselsnummer) and leave details.

Hard invariants enforced here:
- **Zero PII logging:** raw request payloads, raw upstream error bodies,
  employee names, and 11-digit national IDs are never written to logs.
- **Exact ``Decimal`` money parsing:** incoming JSON amounts are decoded with
  ``parse_float=Decimal`` (never Python ``float``). Outgoing JSON numeric
  fields are converted from quantized ``Decimal`` strictly at the final wire
  boundary via :func:`wire_amount`.
- **Strict UUID path validation:** every NAV reference UUID interpolated into a
  URL path is validated via :func:`validate_nav_uuid` so path traversal or
  header/query injection is impossible.
"""

from __future__ import annotations

import json
import logging
import math
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, NoReturn

import httpx

from myntos import __version__
from myntos.integrations._http_safety import (
    _FNR_RE,
    _ORGNR_RE,
)
from myntos.integrations._http_safety import (
    parse_iso_datetime as parse_iso_datetime,
)
from myntos.integrations.skatteetaten._common import clean_text as _clean_text

clean_str = _clean_text

logger = logging.getLogger(__name__)

_ELEVEN_DIGITS_RE = _FNR_RE
_SAFE_NAV_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$", re.ASCII)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TWO_DECIMALS = Decimal("0.01")
_MAX_NAV_DECIMAL_EXP = 15
_MAX_NAV_DECIMAL_STR_LEN = 64
_MAX_PG_INT32 = 2_147_483_647


class NavLpsError(Exception):
    """Base error raised when a NAV LPS API call fails or returns an invalid answer."""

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


class NavValidationError(NavLpsError):
    """NAV rejected the payload or query with HTTP 400 validation errors."""


class NavDuplicateError(NavLpsError):
    """NAV rejected the submission with HTTP 409 because it was already sent."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
        correlation_id: str | None = None,
        innsending_id: str | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            code=code,
            correlation_id=correlation_id,
        )
        self.innsending_id = innsending_id


class NavAuthError(NavLpsError):
    """NAV refused the Maskinporten systembruker token with HTTP 401 or 403."""


class NavNotFoundError(NavLpsError):
    """NAV answered HTTP 404 for the requested sykmelding, forespørsel, or inntektsmelding."""


@dataclass(frozen=True)
class NavAinntektResponse:
    """Monthly A-inntekt breakdown and 3-month average returned by NAV."""

    inntekt_per_maaned: dict[str, Decimal | None]
    gjennomsnitt_av_maaneder: Decimal


# Canonical mapping between UPPER_SNAKE (sykepenger-api) and PascalCase (FP/K9 APIs).
NATURALYTELSE_UPPER_TO_PASCAL: dict[str, str] = {
    "ELEKTRONISK_KOMMUNIKASJON": "ElektroniskKommunikasjon",
    "AKSJER_GRUNNFONDSBEVIS_TIL_UNDERKURS": "AksjerGrunnfondsbevisTilUnderkurs",
    "LOSJI": "Losji",
    "KOST_DOEGN": "KostDoegn",
    "BESOEKSREISER_HJEMMET_ANNET": "BesoeksreiserHjemmetAnnet",
    "KOSTBESPARELSE_I_HJEMMET": "KostbesparelseIHjemmet",
    "RENTEFORDEL_LAAN": "RentefordelLaan",
    "BIL": "Bil",
    "KOST_DAGER": "KostDager",
    "BOLIG": "Bolig",
    "SKATTEPLIKTIG_DEL_FORSIKRINGER": "SkattepliktigDelForsikringer",
    "FRI_TRANSPORT": "FriTransport",
    "OPSJONER": "Opsjoner",
    "TILSKUDD_BARNEHAGEPLASS": "TilskuddBarnehageplass",
    "ANNET": "Annet",
    "BEDRIFTSBARNEHAGEPLASS": "Bedriftsbarnehageplass",
    "YRKEBIL_TJENESTLIGBEHOV_KILOMETER": "YrkebilTjenestligbehovKilometer",
    "YRKEBIL_TJENESTLIGBEHOV_LISTEPRIS": "YrkebilTjenestligbehovListepris",
    "INNBETALING_TIL_UTENLANDSK_PENSJONSORDNING": "InnbetalingTilUtenlandskPensjonsordning",
}

NATURALYTELSE_PASCAL_TO_UPPER: dict[str, str] = {
    pascal.lower(): upper for upper, pascal in NATURALYTELSE_UPPER_TO_PASCAL.items()
}


def naturalytelse_to_upper_snake(raw: str) -> str:
    """Normalise a NAV naturalytelse enum to ``UPPER_SNAKE`` for sykepenger-api."""
    cleaned = raw.strip()
    if not cleaned:
        return "ANNET"
    upper_candidate = cleaned.upper()
    if upper_candidate in NATURALYTELSE_UPPER_TO_PASCAL:
        return upper_candidate
    mapped = NATURALYTELSE_PASCAL_TO_UPPER.get(cleaned.lower())
    if mapped is not None:
        return mapped
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", cleaned).upper()
    return snake or "ANNET"


def naturalytelse_to_pascal(raw: str) -> str:
    """Normalise a NAV naturalytelse enum to ``PascalCase`` for foreldrepenger / K9 APIs."""
    cleaned = raw.strip()
    if not cleaned:
        return "Annet"
    upper_candidate = cleaned.upper()
    if upper_candidate in NATURALYTELSE_UPPER_TO_PASCAL:
        return NATURALYTELSE_UPPER_TO_PASCAL[upper_candidate]
    # Already PascalCase in our known set?
    if cleaned.lower() in NATURALYTELSE_PASCAL_TO_UPPER:
        canonical_upper = NATURALYTELSE_PASCAL_TO_UPPER[cleaned.lower()]
        return NATURALYTELSE_UPPER_TO_PASCAL[canonical_upper]
    if "_" in cleaned:
        return "".join(part.capitalize() for part in cleaned.lower().split("_") if part)
    return cleaned


def avsender_payload() -> dict[str, str]:
    """Standard ``avsender`` object identifying Myntos on every NAV LPS submission."""
    return {"systemNavn": "Myntos", "systemVersjon": __version__}


def new_correlation_id() -> str:
    """Generate a fresh UUID4 ``X-Correlation-Id`` for one NAV HTTP call."""
    return str(uuid.uuid4())


def auth_headers(
    token: str,
    *,
    correlation_id: str,
    accept: str = "application/json",
    content_type: str | None = None,
) -> dict[str, str]:
    """Build standard NAV LPS HTTP headers carrying the raw Maskinporten JWT."""
    if (
        not isinstance(token, str)
        or not token
        or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in token)
    ):
        raise NavValidationError("Ugyldig tilgangstoken for NAV-tjenesten.")
    headers: dict[str, str] = {
        "Authorization": f"Bearer {token}",
        "Accept": accept,
        "X-Correlation-Id": correlation_id,
    }
    if content_type is not None:
        headers["Content-Type"] = content_type
    return headers


def validate_nav_uuid(raw: str, *, label: str = "NAV-referanse-ID") -> str:
    """Validate and canonicalise a UUID before interpolating it into a NAV URL path."""
    cleaned = (raw or "").strip()
    try:
        parsed = uuid.UUID(cleaned)
    except (ValueError, AttributeError) as err:
        raise NavValidationError(f"Ugyldig UUID for {label}.") from err
    return str(parsed)


def validate_nav_orgnr(raw: str, *, label: str = "orgnr") -> str:
    """Validate a 9-digit Norwegian organisasjonsnummer before sending to NAV."""
    cleaned = raw.strip() if isinstance(raw, str) else ""
    if not _ORGNR_RE.fullmatch(cleaned):
        raise NavValidationError(f"Ugyldig organisasjonsnummer for {label}.")
    return cleaned


def check_response_orgnr(
    raw_orgnr: Any,
    *,
    expected_orgnr: str,
    api_name: str,
    operation: str,
    status_code: int,
    correlation_id: str,
) -> str:
    """Verify an upstream NAV item's ``orgnr`` (if present) matches ``expected_orgnr``."""
    if raw_orgnr is None:
        return expected_orgnr
    cleaned = clean_str(raw_orgnr, max_len=32)
    if not cleaned:
        return expected_orgnr
    if cleaned != expected_orgnr:
        logger.error(
            "NAV %s %s returned mismatched orgnr (correlation_id=%s)",
            api_name,
            operation,
            correlation_id,
        )
        raise NavLpsError(
            "NAV returnerte data for et annet organisasjonsnummer enn forespurt.",
            status_code=status_code,
            correlation_id=correlation_id,
        )
    return cleaned


def redact_fnr_like(text: str) -> str:
    """Scrub any 11-digit number sequences from upstream error strings as defense-in-depth."""
    return _ELEVEN_DIGITS_RE.sub("***********", text)


def scrub_nav_message(value: Any, *, max_len: int = 400) -> str | None:
    """Normalise an upstream NAV error message and redact 11-digit fnr BEFORE truncating.

    Scrubbing prior to slicing guarantees an 11-digit fødselsnummer straddling
    ``max_len`` can never be truncated to an unredacted 8-10 digit fragment.
    """
    if not isinstance(value, str):
        return None
    normalized = " ".join(_CTRL_CHARS_RE.sub("", value).split()).strip()
    if not normalized:
        return None
    return redact_fnr_like(normalized)[:max_len]


def safe_nav_error_code(value: Any) -> str | None:
    """Normalise an upstream NAV error code and redact any 11-digit fnr sequences."""
    if not isinstance(value, str):
        return None
    normalized = " ".join(_CTRL_CHARS_RE.sub("", value).split()).strip()
    if not normalized:
        return None
    return redact_fnr_like(normalized)[:64]


def _log_safe_error_code(code: str | None) -> str:
    """Return ``code`` only when it matches a strict machine-token allowlist (zero-PII logging)."""
    if code is None:
        return "none"
    if _SAFE_NAV_ERROR_CODE_RE.fullmatch(code) and not _ELEVEN_DIGITS_RE.search(code):
        return code
    return "redacted"


def _reject_json_constant(token: str) -> NoReturn:
    raise ValueError(f"non-finite JSON constant: {token!r}")


def _loads_decimal_json(content: bytes) -> Any:
    return json.loads(
        content.decode("utf-8"),
        parse_float=Decimal,
        parse_constant=_reject_json_constant,
    )


def quantize_nav_decimal(value: Decimal | None) -> Decimal | None:
    """Quantize a finite, bounded ``Decimal`` to 2 decimal places without raising."""
    if value is None or not value.is_finite():
        return None
    if value != 0 and abs(value.adjusted()) > _MAX_NAV_DECIMAL_EXP:
        return None
    try:
        return value.quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return None


def wire_amount(value: Decimal) -> float:
    """Convert a quantized ``Decimal`` amount to a JSON number strictly at the wire boundary."""
    quantized = quantize_nav_decimal(value)
    if quantized is None:
        raise NavValidationError("Ugyldig beløp i innsending til NAV.")
    return float(quantized)


def encode_json_body(payload: dict[str, Any]) -> bytes:
    """Encode a NAV JSON body preserving literal UTF-8 Norwegian letters (æ/ø/å)."""
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def parse_json_decimal(response: httpx.Response, *, api_name: str, correlation_id: str) -> Any:
    """Parse JSON from NAV using ``Decimal`` for all numbers (never ``float``)."""
    try:
        return _loads_decimal_json(response.content)
    except (ValueError, UnicodeDecodeError, RecursionError, InvalidOperation) as err:
        logger.error(
            "NAV %s returned unreadable JSON (status=%d correlation_id=%s)",
            api_name,
            response.status_code,
            correlation_id,
            exc_info=err,
        )
        raise NavLpsError(
            "Uventet svar fra NAV (ugyldig JSON).",
            status_code=response.status_code,
            correlation_id=correlation_id,
        ) from err


def parse_decimal(value: Any) -> Decimal | None:
    """Safely parse a finite, bounded JSON scalar into ``Decimal``, rejecting booleans."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        if value.bit_length() > 60:
            return None
        parsed = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
    elif isinstance(value, str):
        cleaned = value.strip().replace(",", ".")
        if not cleaned or len(cleaned) > _MAX_NAV_DECIMAL_STR_LEN:
            return None
        try:
            parsed = Decimal(cleaned)
        except (InvalidOperation, ValueError):
            return None
    else:
        return None

    if not parsed.is_finite():
        return None
    if parsed != 0 and abs(parsed.adjusted()) > _MAX_NAV_DECIMAL_EXP:
        return None
    return parsed


def parse_iso_date(value: Any) -> date | None:
    """Parse an ISO date or datetime string returned by NAV."""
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


def parse_ainntekt_payload(
    payload: Any, *, api_name: str, correlation_id: str
) -> NavAinntektResponse:
    """Parse NAV's A-inntekt comparison payload (shared shape across all 3 APIs)."""
    if not isinstance(payload, dict):
        logger.error(
            "NAV %s inntekt returned non-object JSON (correlation_id=%s)",
            api_name,
            correlation_id,
        )
        raise NavLpsError(
            "Uventet svar fra NAV ved henting av A-inntekt.",
            correlation_id=correlation_id,
        )

    raw_months = payload.get("inntektPerMaaned")
    months: dict[str, Decimal | None] = {}
    if isinstance(raw_months, dict):
        for month_key, amount_val in raw_months.items():
            key_str = str(month_key).strip()
            if not key_str:
                continue
            parsed_amt = quantize_nav_decimal(parse_decimal(amount_val))
            months[key_str] = parsed_amt

    raw_avg = payload.get("gjennomsnittAvMaaneder")
    parsed_avg = quantize_nav_decimal(parse_decimal(raw_avg))
    avg = parsed_avg if parsed_avg is not None else Decimal("0.00")
    return NavAinntektResponse(
        inntekt_per_maaned=months,
        gjennomsnitt_av_maaneder=avg,
    )


def raise_for_nav_error(
    response: httpx.Response,
    *,
    api_name: str,
    operation: str,
    correlation_id: str,
) -> None:
    """Map a non-2xx NAV HTTP response to a typed :class:`NavLpsError` with zero-PII logging."""
    status = response.status_code
    code: str | None = None
    message: str | None = None

    try:
        raw: Any = _loads_decimal_json(response.content)
    except (ValueError, UnicodeDecodeError, RecursionError, InvalidOperation):
        raw = None

    if isinstance(raw, dict):
        raw_code = (
            raw.get("feilkode")
            or raw.get("kode")
            or raw.get("type")
            or raw.get("code")
            or raw.get("error")
        )
        code = safe_nav_error_code(raw_code)

        val_err = raw.get("valideringsfeil")
        if isinstance(val_err, dict):
            val_code = safe_nav_error_code(val_err.get("feilkode"))
            val_msg = scrub_nav_message(val_err.get("feilmelding"))
            if val_code is not None and code is None:
                code = val_code
            if val_msg is not None:
                message = val_msg

        if message is None:
            raw_msg = (
                raw.get("feilmelding")
                or raw.get("feiltekst")
                or raw.get("melding")
                or raw.get("detail")
                or raw.get("message")
                or raw.get("title")
            )
            message = scrub_nav_message(raw_msg)

    safe_message = message if message else f"NAV svarte med HTTP {status}."
    log_code = _log_safe_error_code(code)

    # Zero-PII structured logging: never log response body, free-text errors, fnr, or names.
    if status >= 500:
        logger.error(
            "NAV %s %s failed with HTTP %d (feilkode=%s correlation_id=%s)",
            api_name,
            operation,
            status,
            log_code,
            correlation_id,
        )
    else:
        logger.warning(
            "NAV %s %s refused with HTTP %d (feilkode=%s correlation_id=%s)",
            api_name,
            operation,
            status,
            log_code,
            correlation_id,
        )

    if status in (401, 403):
        raise NavAuthError(
            "NAV avviste tilgangen. Kontroller at Altinn-systembrukeren har tilgang til "
            "riktig NAV-tjeneste.",
            status_code=status,
            code=code,
            correlation_id=correlation_id,
        )
    if status == 404:
        raise NavNotFoundError(
            safe_message,
            status_code=status,
            code=code,
            correlation_id=correlation_id,
        )
    if status == 409:
        duplicate_id: str | None = None
        if isinstance(raw, dict):
            raw_dup_id = raw.get("innsendingId") or raw.get("inntektsmeldingId")
            if isinstance(raw_dup_id, str) and raw_dup_id.strip():
                try:
                    duplicate_id = validate_nav_uuid(raw_dup_id, label="innsendingId")
                except NavValidationError:
                    duplicate_id = None
        raise NavDuplicateError(
            safe_message,
            status_code=status,
            code=code,
            correlation_id=correlation_id,
            innsending_id=duplicate_id,
        )
    if status == 400:
        raise NavValidationError(
            safe_message,
            status_code=status,
            code=code,
            correlation_id=correlation_id,
        )
    raise NavLpsError(
        safe_message,
        status_code=status,
        code=code,
        correlation_id=correlation_id,
    )


def extract_int(value: Any) -> int | None:
    """Safely parse a non-negative INT32 integer field from NAV JSON payloads."""
    if isinstance(value, bool) or value is None:
        return None
    parsed: int | None = None
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if cleaned.isascii() and cleaned.isdigit():
            parsed = int(cleaned)
    if parsed is None or parsed < 0 or parsed > _MAX_PG_INT32:
        return None
    return parsed
