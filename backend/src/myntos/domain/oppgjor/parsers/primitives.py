"""Core data types and low-level CSV/decimal/date helpers for settlement parsers."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from myntos.domain.oppgjor.errors import InvalidOppgjorError, UnsupportedSettlementFormatError

ZERO = Decimal("0.00")
ORE = Decimal("0.01")

#: Hard ceiling on uploaded settlement CSV size (5 MB).
MAX_SETTLEMENT_CSV_BYTES = 5 * 1024 * 1024
#: Hard ceiling on parsed data rows per settlement CSV (guards memory & CPU DoS).
MAX_SETTLEMENT_ROWS = 50_000

ProviderChoice = Literal["auto", "vipps", "stripe", "klarna", "zettle", "sumup", "shopify"]


class PaymentProvider(enum.StrEnum):
    """Supported payment-service settlement providers."""

    VIPPS = "vipps"
    STRIPE = "stripe"
    KLARNA = "klarna"
    ZETTLE = "zettle"
    SUMUP = "sumup"
    SHOPIFY = "shopify"

    @property
    def label(self) -> str:
        return {
            PaymentProvider.VIPPS: "Vipps MobilePay",
            PaymentProvider.STRIPE: "Stripe",
            PaymentProvider.KLARNA: "Klarna",
            PaymentProvider.ZETTLE: "Zettle (PayPal)",
            PaymentProvider.SUMUP: "SumUp",
            PaymentProvider.SHOPIFY: "Shopify Payments",
        }[self]


class SettlementRowKind(enum.StrEnum):
    """Normalized role of a single CSV row inside a settlement report."""

    SALE = "sale"
    REFUND = "refund"
    FEE = "fee"
    PAYOUT = "payout"


@dataclass(frozen=True)
class SettlementRow:
    """One parsed transaction row from a provider settlement CSV."""

    row_number: int
    row_date: date | None
    kind: SettlementRowKind
    raw_type: str
    reference: str
    description: str
    gross_amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    currency: str


@dataclass(frozen=True)
class ParsedSettlement:
    """Normalized summary of one payment-service settlement CSV."""

    provider: PaymentProvider
    settlement_reference: str
    settlement_date: date
    currency: str
    gross_sales: Decimal
    refunds: Decimal
    fees: Decimal
    net_payout: Decimal
    reported_net_payout: Decimal | None
    discrepancy: Decimal
    transaction_count: int
    rows: tuple[SettlementRow, ...]
    warnings: tuple[str, ...]


# --- Low-level CSV, decimal and date helpers ----------------------------------

_SPACE_CHARS = re.compile(r"[\s\u00a0\u2009\u202f]+")
_MAX_AMOUNT_TEXT_LEN = 64
_CURRENCY_PREFIX = re.compile(r"^(?:NOK|KR\.?)\s*", re.IGNORECASE)
_CURRENCY_SUFFIX = re.compile(r"(?:NOK|KR\.?)$", re.IGNORECASE)


def _normalise_header(name: str) -> str:
    """Normalise a CSV header to lowercase ASCII-ish tokens for resilient matching."""
    cleaned = name.strip().lstrip("\ufeff").lower()
    cleaned = (
        cleaned.replace("ø", "o")
        .replace("æ", "ae")
        .replace("å", "aa")
        .replace("-", "_")
        .replace(" ", "_")
        .replace(".", "_")
    )
    cleaned = re.sub(r"[()/]", "", cleaned)
    return re.sub(r"_+", "_", cleaned).strip("_")


def _decode_csv(content: bytes | str) -> str:
    if isinstance(content, str):
        if (
            len(content) > MAX_SETTLEMENT_CSV_BYTES
            or len(content.encode("utf-8")) > MAX_SETTLEMENT_CSV_BYTES
        ):
            raise InvalidOppgjorError("CSV-filen er for stor (maks 5 MB)")
        text = content.lstrip("\ufeff")
    else:
        if len(content) > MAX_SETTLEMENT_CSV_BYTES:
            raise InvalidOppgjorError("CSV-filen er for stor (maks 5 MB)")
        if b"\x00" in content:
            raise UnsupportedSettlementFormatError(
                "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
            )
        if not content.strip():
            raise UnsupportedSettlementFormatError("CSV-filen er tom")
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            # Norwegian POS/PSP exports occasionally arrive as Windows-1252.
            text = content.decode("cp1252", errors="replace").lstrip("\ufeff")
    if "\x00" in text:
        raise UnsupportedSettlementFormatError(
            "CSV-filen inneholder ugyldige binærdata (NUL-tegn) og kan ikke leses"
        )
    if not text.strip():
        raise UnsupportedSettlementFormatError("CSV-filen er tom")
    return text


def _detect_delimiter(text: str) -> str:
    """Detect ``;``, ``,``, or tab from the first non-empty line, outside quotes."""
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    counts = {";": 0, ",": 0, "\t": 0}
    in_quotes = False
    for ch in first_line:
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes and ch in counts:
            counts[ch] += 1
    if counts[";"] > 0 and counts[";"] >= counts[","]:
        return ";"
    if counts[","] > 0:
        return ","
    if counts["\t"] > 0:
        return "\t"
    raise UnsupportedSettlementFormatError(
        "klarte ikke å lese kolonnene i CSV-filen. Eksporter oppgjørsrapporten som semikolon- "
        "eller kommaseparert CSV fra Vipps, Stripe, Klarna, Zettle, SumUp eller Shopify Payments"
    )


def parse_decimal(raw: str | None, *, row_number: int, field: str) -> tuple[Decimal, bool]:
    """Parse Norwegian or English monetary text into an øre-quantized Decimal.

    Returns ``(value, was_rounded)`` where ``was_rounded`` is True when input
    carried non-zero sub-øre precision (for instance a percentage fee line).
    """
    if raw is None:
        return ZERO, False
    text = raw.strip()
    if not text:
        return ZERO, False
    if len(text) > _MAX_AMOUNT_TEXT_LEN:
        preview = f"{raw[:64]}..."
        raise UnsupportedSettlementFormatError(
            f"linje {row_number}: ugyldig beløp i kolonnen «{field}»: {preview!r}"
        )
    text = _CURRENCY_PREFIX.sub("", text).strip()
    text = _CURRENCY_SUFFIX.sub("", text).strip()
    text = text.replace("\u2212", "-").replace("\u2013", "-")
    text = _SPACE_CHARS.sub("", text)
    if not text:
        return ZERO, False

    negative = False
    if text.startswith("-"):
        negative = True
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]
    elif text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1]

    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            # 1.234,50 -> 1234.50
            text = text.replace(".", "").replace(",", ".")
        else:
            # 1,234.50 -> 1234.50
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        # Multiple commas are thousands separators ("1,234,567"); a single comma is always
        # treated as a decimal mark so Norwegian decimals never turn into 1000x amounts.
        text = "".join(parts) if len(parts) > 2 else text.replace(",", ".")
    elif text.count(".") > 1:
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
            text = text.replace(".", "")
        else:
            raise UnsupportedSettlementFormatError(
                f"linje {row_number}: ugyldig beløp i kolonnen «{field}»: {raw!r}"
            )

    try:
        parsed = Decimal(text)
    except InvalidOperation as error:
        raise UnsupportedSettlementFormatError(
            f"linje {row_number}: ugyldig beløp i kolonnen «{field}»: {raw!r}"
        ) from error

    if not parsed.is_finite() or abs(parsed.adjusted()) > 15:
        raise UnsupportedSettlementFormatError(
            f"linje {row_number}: ugyldig beløp i kolonnen «{field}»: {raw!r}"
        )
    if negative:
        parsed = -parsed
    try:
        quantized = parsed.quantize(ORE, rounding=ROUND_HALF_UP)
    except InvalidOperation as error:
        raise UnsupportedSettlementFormatError(
            f"linje {row_number}: ugyldig beløp i kolonnen «{field}»: {raw!r}"
        ) from error
    was_rounded = parsed != quantized
    return quantized, was_rounded


def parse_date(raw: str | None) -> date | None:
    """Parse ISO (YYYY-MM-DD / timestamp) or Norwegian (DD.MM.YYYY) date strings."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    # Strip trailing time portion if space or 'T' separated.
    head = re.split(r"[T\s]+", text, maxsplit=1)[0]
    # ISO YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", head):
        try:
            return date.fromisoformat(head)
        except ValueError:
            return None
    # Norwegian DD.MM.YYYY
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", head)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    # DD/MM/YYYY or YYYY/MM/DD
    m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", head)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", head)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    return None


def _pick(row: dict[str, str], keys: tuple[str, ...]) -> tuple[str | None, str]:
    """Return ``(value, matched_key)`` for the first non-empty key present in ``row``."""
    for key in keys:
        if key in row:
            val = row[key]
            if val is not None and val.strip() != "":
                return val.strip(), key
    return None, keys[0]


def _has_any(headers: set[str], keys: tuple[str, ...]) -> bool:
    return any(k in headers for k in keys)


def _check_currency(raw: str | None, *, row_number: int) -> str:
    if raw is None or not raw.strip():
        return "NOK"
    code = raw.strip().upper()
    if code != "NOK":
        raise UnsupportedSettlementFormatError(
            f"linje {row_number}: oppgjørsfilen bruker valuta {code}. Myntos støtter kun "
            "betalingsoppgjør utbetalt i NOK; bruk utbetalingsrapporten i NOK"
        )
    return "NOK"
