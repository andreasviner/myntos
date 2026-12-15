"""Deterministic CSV parsers for Norwegian payment-service settlements.

Supports Vipps MobilePay, Stripe, Klarna, Zettle (PayPal), SumUp, and Shopify
Payments CSV settlement/payout reports, plus automatic provider detection from
column headers and transaction types. Pure Python standard library (``csv``,
``decimal``, ``datetime``) with zero external dependencies:

- Handles UTF-8 BOM, Windows-1252/Latin-1 fallback, and ``;``, ``,``, or tab
  delimiters.
- Parses both Norwegian (``1 234,50``, ``1.234,50``, Unicode minus U+2212) and
  English (``1234.50``, ``1,234.50``) decimal formats into exact :class:`Decimal`.
- Parses ISO (``2026-03-14``, timestamps) and Norwegian (``14.03.2026``) dates.
- Enforces NOK payout currency: foreign-currency settlement files are refused
  clearly rather than booked as kroner.
- Verifies ``gross_sales - refunds - fees == reported_net_payout`` and records
  any discrepancy in ``warnings`` and ``discrepancy``.
"""

from __future__ import annotations

import csv
import enum
import io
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
_CURRENCY_TOKEN = re.compile(r"^(?:NOK|KR\.?)\s*|\s*(?:NOK|KR\.?)$", re.IGNORECASE)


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
    text = _CURRENCY_TOKEN.sub("", text).strip()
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
        if len(parts) > 2:
            # 1,234,567 -> thousands separators
            text = "".join(parts)
        elif len(parts[1]) == 3 and len(parts[0]) >= 1 and len(parts[0]) <= 3:
            # Ambiguous e.g. 1,000 -> check: treat 3 digits after comma in integer context
            # only if > 2 digits and no decimals? Wait: in Stripe/English CSVs, 1,250 is
            # thousands, while Norwegian fees never use 3 decimal digits except sub-øre.
            # Safest: convert comma to dot if fractional (<= 2 digits or >= 4), else strip?
            # Actually Norwegian sub-øre fee like "1,234" could happen; comma decimal is standard
            # in Norway so treat single comma as decimal unless preceded by 1-3 digits and == 3
            # trailing digits? No: "12,50" has 2 digits; "1,234" is rare. Always treat single comma
            # as decimal mark so Norwegian decimals never turn into 1000x amounts!
            text = text.replace(",", ".")
        else:
            text = text.replace(",", ".")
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


# --- Column maps per provider -------------------------------------------------

_VIPPS_DATE_COLS = (
    "settlementdate",
    "settlement_date",
    "oppgjorsdato",
    "payoutdate",
    "payout_date",
    "utbetalingsdato",
    "transactiondate",
    "transaction_date",
    "transaksjonsdato",
    "date",
    "dato",
)
_VIPPS_REF_COLS = (
    "settlementid",
    "settlement_id",
    "oppgjors_id",
    "oppgjorsid",
    "oppgjorsnummer",
    "payoutid",
    "payout_id",
    "batchid",
    "batch_id",
)
_VIPPS_TYPE_COLS = ("transactiontype", "transaction_type", "transaksjonstype", "type")
_VIPPS_AMOUNT_COLS = ("amount", "belop", "grossamount", "gross_amount", "brutto", "bruttobelop")
_VIPPS_FEE_COLS = ("fee", "gebyr", "transactionfee", "transaction_fee", "transaksjonsgebyr")
_VIPPS_NET_COLS = ("netamount", "net_amount", "netto", "nettobelop", "net")
_VIPPS_CURRENCY_COLS = ("currency", "valuta")
_VIPPS_DESC_COLS = (
    "orderid",
    "order_id",
    "ordrenummer",
    "description",
    "beskrivelse",
    "reference",
    "referanse",
)

_STRIPE_DATE_COLS = (
    "available_on",
    "available_on_utc",
    "payout_date",
    "created",
    "created_utc",
    "effective_at",
)
_STRIPE_REF_COLS = (
    "automatic_payout_id",
    "payout_id",
    "transfer_id",
    "id",
    "balance_transaction_id",
)
_STRIPE_TYPE_COLS = ("type", "reporting_category")
_STRIPE_AMOUNT_COLS = ("amount", "gross")
_STRIPE_FEE_COLS = ("fee",)
_STRIPE_NET_COLS = ("net",)
_STRIPE_CURRENCY_COLS = ("currency",)
_STRIPE_DESC_COLS = ("description", "source", "id", "balance_transaction_id")

_KLARNA_DATE_COLS = (
    "payout_date",
    "settlement_date",
    "sale_date",
    "capture_date",
    "posting_date",
)
_KLARNA_REF_COLS = (
    "payout_reference",
    "settlement_id",
    "payment_reference",
    "klarna_reference",
    "order_id",
)
_KLARNA_TYPE_COLS = ("type", "transaction_type", "detailed_type")
_KLARNA_AMOUNT_COLS = ("amount", "gross_amount", "capture_amount", "detailed_type_amount")
_KLARNA_FEE_COLS = ("merchant_fee", "fee", "commission_fee", "commission")
_KLARNA_NET_COLS = ("net_amount", "net", "payout_amount")
_KLARNA_CURRENCY_COLS = ("settlement_currency", "currency", "purchase_currency")
_KLARNA_DESC_COLS = ("merchant_reference1", "order_id", "klarna_reference", "description")

_ZETTLE_DATE_COLS = (
    "payout_date",
    "utbetalingsdato",
    "transaction_date",
    "transaksjonsdato",
    "date",
    "dato",
    "timestamp",
    "tidspunkt",
)
_ZETTLE_REF_COLS = (
    "payout_id",
    "utbetalings_id",
    "utbetalingsid",
    "payout_reference",
    "utbetalingsreferanse",
    "settlement_id",
    "receipt_number",
    "kvitteringsnummer",
    "reference",
    "referanse",
)
_ZETTLE_TYPE_COLS = (
    "type",
    "transaction_type",
    "transaksjonstype",
    "payment_method",
    "betalingsmaate",
    "betalingsmetode",
)
_ZETTLE_AMOUNT_COLS = (
    "total",
    "totalt",
    "gross",
    "gross_amount",
    "brutto",
    "bruttobelop",
    "amount",
    "belop",
    "sales",
    "salg",
)
_ZETTLE_FEE_COLS = (
    "zettle_fee",
    "zettle_gebyr",
    "card_fee",
    "kortgebyr",
    "transaction_fee",
    "transaksjonsgebyr",
    "fee",
    "gebyr",
)
_ZETTLE_NET_COLS = (
    "net",
    "netto",
    "net_amount",
    "nettobelop",
    "payout_amount",
    "utbetalt",
)
_ZETTLE_CURRENCY_COLS = ("currency", "valuta")
_ZETTLE_DESC_COLS = (
    "receipt_number",
    "kvitteringsnummer",
    "description",
    "beskrivelse",
    "payment_method",
    "betalingsmaate",
    "card_type",
    "korttype",
    "reference",
    "referanse",
)

_SUMUP_DATE_COLS = (
    "payout_date",
    "utbetalingsdato",
    "date",
    "dato",
    "transaction_date",
    "transaksjonsdato",
    "timestamp",
    "tidspunkt",
)
_SUMUP_REF_COLS = (
    "payout_reference",
    "utbetalingsreferanse",
    "payout_id",
    "utbetalings_id",
    "utbetalingsid",
    "transaction_code",
    "transaksjonskode",
    "tx_code",
    "transaction_id",
    "transaksjons_id",
    "transaksjonsid",
)
_SUMUP_TYPE_COLS = (
    "type",
    "transaction_type",
    "transaksjonstype",
    "payment_type",
    "betalingstype",
)
_SUMUP_AMOUNT_COLS = (
    "amount",
    "belop",
    "total",
    "totalt",
    "gross_amount",
    "bruttobelop",
    "transaction_amount",
    "transaksjonsbelop",
    "price_gross",
    "gross",
)
_SUMUP_FEE_COLS = (
    "sumup_fee",
    "sumup_gebyr",
    "transaction_fee",
    "transaksjonsgebyr",
    "fee",
    "gebyr",
)
_SUMUP_NET_COLS = (
    "payout",
    "utbetaling",
    "payout_amount",
    "utbetalingsbelop",
    "net",
    "netto",
    "net_amount",
    "nettobelop",
)
_SUMUP_CURRENCY_COLS = ("currency", "valuta")
_SUMUP_DESC_COLS = (
    "description",
    "beskrivelse",
    "transaction_code",
    "transaksjonskode",
    "transaction_id",
    "transaksjons_id",
    "payment_type",
    "betalingstype",
    "reference",
    "referanse",
)

_SHOPIFY_DATE_COLS = (
    "payout_date",
    "utbetalingsdato",
    "available_on",
    "tilgjengelig",
    "transaction_date",
    "transaksjonsdato",
    "date",
    "dato",
)
_SHOPIFY_REF_COLS = (
    "payout_id",
    "shopify_payout_id",
    "utbetalings_id",
    "utbetalingsid",
    "payout_reference",
    "reference",
    "referanse",
    "order",
    "ordre",
    "checkout",
)
_SHOPIFY_TYPE_COLS = ("type", "transaction_type", "transaksjonstype")
_SHOPIFY_AMOUNT_COLS = ("amount", "belop", "gross", "gross_amount", "brutto", "charge")
_SHOPIFY_FEE_COLS = (
    "fee",
    "gebyr",
    "shopify_fee",
    "shopify_gebyr",
    "transaction_fee",
    "transaksjonsgebyr",
)
_SHOPIFY_NET_COLS = ("net", "netto", "net_amount", "nettobelop")
# Always validate the payout/settlement currency, never Presentment Currency
# (a Norwegian Shopify store may charge a customer in EUR while settling in NOK).
_SHOPIFY_CURRENCY_COLS = ("currency", "valuta")
_SHOPIFY_DESC_COLS = (
    "order",
    "ordre",
    "checkout",
    "description",
    "beskrivelse",
    "payment_method_name",
    "card_brand",
    "kortmerke",
    "reference",
    "referanse",
)

_SUMUP_SKIP_STATUSES: frozenset[str] = frozenset(
    {
        "failed",
        "declined",
        "cancelled",
        "canceled",
        "pending",
        "mislykket",
        "avvist",
        "avbrutt",
        "kansellert",
        "venter",
    }
)
_SHOPIFY_SKIP_PAYOUT_STATUSES: frozenset[str] = frozenset(
    {"failed", "canceled", "cancelled", "mislykket", "kansellert"}
)


# --- Provider auto-detection --------------------------------------------------


def detect_provider(headers: set[str], sample_rows: list[dict[str, str]]) -> PaymentProvider:
    """Detect Vipps, Stripe, Klarna, Zettle, SumUp, or Shopify Payments from CSV headers/rows."""
    # 1. Shopify Payments first: real Shopify exports share ``available_on`` with Stripe,
    #    so Shopify's distinct columns must be recognised before Stripe.
    if _has_any(
        headers,
        (
            "payout_status",
            "utbetalingsstatus",
            "card_brand",
            "kortmerke",
            "card_source",
            "presentment_currency",
            "presentment_amount",
            "payment_method_name",
            "checkout",
            "shopify_payout_id",
            "shopify_fee",
            "shopify_gebyr",
        ),
    ) or (
        _has_any(headers, ("order", "ordre"))
        and _has_any(headers, ("payout_date", "utbetalingsdato"))
        and _has_any(headers, _SHOPIFY_FEE_COLS)
        and _has_any(headers, _SHOPIFY_NET_COLS)
    ):
        return PaymentProvider.SHOPIFY

    # 2. Stripe strong signatures.
    if _has_any(
        headers,
        ("available_on", "available_on_utc", "reporting_category", "automatic_payout_id"),
    ) or ({"created", "type", "amount", "fee", "net", "currency"} <= headers):
        return PaymentProvider.STRIPE

    # 3. Klarna strong signatures (before SumUp/Zettle so Klarna merchant_fee never collides).
    if _has_any(
        headers,
        (
            "sale_date",
            "merchant_fee",
            "klarna_reference",
            "merchant_reference1",
            "purchase_currency",
            "settlement_currency",
        ),
    ):
        return PaymentProvider.KLARNA

    # 4. SumUp strong signatures.
    if _has_any(
        headers,
        (
            "transaction_code",
            "transaksjonskode",
            "sumup_fee",
            "sumup_gebyr",
            "payment_type",
            "betalingstype",
            "reader_type",
            "kortleser",
            "tx_code",
        ),
    ) or (
        _has_any(headers, ("transaction_id", "transaksjons_id", "transaksjonsid"))
        and "status" in headers
        and _has_any(headers, _SUMUP_AMOUNT_COLS)
        and _has_any(headers, _SUMUP_FEE_COLS)
    ):
        return PaymentProvider.SUMUP

    # 5. Zettle (PayPal Zettle) strong signatures.
    if _has_any(
        headers,
        (
            "receipt_number",
            "kvitteringsnummer",
            "zettle_fee",
            "zettle_gebyr",
            "card_type",
            "korttype",
            "izettle_reference",
            "zettle_reference",
            "zettle_id",
        ),
    ) or (
        _has_any(headers, ("payment_method", "betalingsmaate", "betalingsmetode"))
        and _has_any(headers, _ZETTLE_AMOUNT_COLS)
        and _has_any(headers, _ZETTLE_FEE_COLS)
    ):
        return PaymentProvider.ZETTLE

    # 6. Klarna fallback signature (payout_date + type + amount + fee).
    if {"payout_date", "type", "amount"} <= headers and _has_any(headers, _KLARNA_FEE_COLS):
        return PaymentProvider.KLARNA

    # 7. Vipps MobilePay strong signatures.
    if _has_any(
        headers,
        (
            "settlementdate",
            "settlement_date",
            "oppgjorsdato",
            "settlementid",
            "settlement_id",
            "oppgjors_id",
            "oppgjorsid",
            "transactiontype",
            "transaksjonstype",
            "belop",
            "gebyr",
            "netto",
        ),
    ):
        return PaymentProvider.VIPPS

    # 8. Secondary check on row type tokens and descriptions.
    types = {
        (
            row.get("type")
            or row.get("transactiontype")
            or row.get("transaction_type")
            or row.get("transaksjonstype")
            or ""
        )
        .strip()
        .lower()
        for row in sample_rows
    }
    blob = " ".join(
        (v or "").strip().lower() for row in sample_rows[:10] for v in row.values() if v
    )
    if "shopify" in blob:
        return PaymentProvider.SHOPIFY
    if "sumup" in blob:
        return PaymentProvider.SUMUP
    if (
        "zettle" in blob
        or "izettle" in blob
        or types & {"card payment", "kortbetaling", "card refund"}
    ):
        return PaymentProvider.ZETTLE
    if types & {"charge", "stripe_fee", "payment_refund"}:
        return PaymentProvider.STRIPE
    if types & {"return"} and "sale" in types:
        return PaymentProvider.KLARNA
    if types & {"sale", "salg", "capture", "refusjon"} and _has_any(headers, _VIPPS_AMOUNT_COLS):
        return PaymentProvider.VIPPS

    raise UnsupportedSettlementFormatError(
        "klarte ikke å gjenkjenne formatet på oppgjørsfilen. Støttede formater er CSV-eksport "
        "fra Vipps MobilePay, Stripe, Klarna, Zettle, SumUp og Shopify Payments (i NOK). "
        "Velg leverandør manuelt eller sjekk kolonneoverskriftene"
    )


# --- Provider parsers ---------------------------------------------------------


def _classify_vipps(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {"sale", "capture", "salg", "betaling", "payment", "innbetaling"}:
        return SettlementRowKind.SALE
    if token in {"refund", "refusjon", "credit", "kreditering", "return", "retur"}:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "gebyr",
        "transaction fee",
        "transaksjonsgebyr",
        "vipps fee",
        "commission",
        "provisjon",
    }:
        return SettlementRowKind.FEE
    if token in {"payout", "utbetaling", "settlement", "oppgjor", "oppgjør", "total", "sum"}:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_stripe(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {"charge", "payment", "payment_intent"}:
        return SettlementRowKind.SALE
    if token in {"refund", "payment_refund", "chargeback", "dispute", "adjustment"}:
        return SettlementRowKind.REFUND if amount <= ZERO else SettlementRowKind.SALE
    if token in {"stripe_fee", "fee", "application_fee", "network_cost", "tax"}:
        return SettlementRowKind.FEE
    if token in {"payout", "payout_cancel", "payout_failure", "transfer"}:
        return SettlementRowKind.PAYOUT
    return None


def _classify_klarna(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {"sale", "capture", "purchase", "salg"}:
        return SettlementRowKind.SALE
    if token in {"return", "refund", "credit", "reversal", "chargeback", "retur", "refusjon"}:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "merchant_fee",
        "commission",
        "service_fee",
        "payout_fee",
        "gebyr",
        "provisjon",
    }:
        return SettlementRowKind.FEE
    if token in {"payout", "settlement", "utbetaling"}:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_zettle(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {
        "card",
        "kort",
        "card payment",
        "card_payment",
        "kortbetaling",
        "contactless",
        "kontaktlos",
        "kontaktløs",
        "apple pay",
        "google pay",
        "vipps",
        "swish",
        "klarna",
        "invoice",
        "invoice payment",
        "cash",
        "kontant",
    }:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {"sale", "salg", "payment", "betaling", "purchase", "kjop", "kjøp"}:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {
        "refund",
        "card refund",
        "card_refund",
        "refusjon",
        "kortrefusjon",
        "tilbakebetaling",
        "return",
        "retur",
        "credit",
        "kreditering",
        "chargeback",
    }:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "zettle fee",
        "zettle_fee",
        "card fee",
        "card_fee",
        "transaction fee",
        "gebyr",
        "zettle-gebyr",
        "kortgebyr",
        "transaksjonsgebyr",
        "monthly fee",
        "manedsgebyr",
        "månedsgebyr",
    }:
        return SettlementRowKind.FEE
    if token in {
        "payout",
        "bank payout",
        "bank_payout",
        "utbetaling",
        "bankutbetaling",
        "deposit",
        "overforing",
        "overføring",
        "settlement",
        "oppgjor",
        "oppgjør",
        "total",
    }:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_sumup(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {
        "sales",
        "sale",
        "salg",
        "payment",
        "betaling",
        "card",
        "kort",
        "contactless",
        "kontaktlos",
        "kontaktløs",
        "visa",
        "mastercard",
        "vpay",
        "maestro",
        "amex",
        "pos",
        "ecom",
        "payment link",
        "betalingslenke",
        "capture",
    }:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    if token in {
        "refund",
        "refunded",
        "refusjon",
        "refundert",
        "return",
        "retur",
        "chargeback",
        "tilbakebetaling",
        "reversal",
        "kreditering",
    }:
        return SettlementRowKind.REFUND
    if token in {
        "fee",
        "sumup fee",
        "sumup_fee",
        "transaction fee",
        "gebyr",
        "sumup-gebyr",
        "transaksjonsgebyr",
        "commission",
        "provisjon",
    }:
        return SettlementRowKind.FEE
    if token in {
        "payout",
        "utbetaling",
        "bank payout",
        "bankutbetaling",
        "settlement",
        "oppgjor",
        "oppgjør",
        "transfer",
    }:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _classify_shopify(raw_type: str, amount: Decimal) -> SettlementRowKind | None:
    token = raw_type.strip().lower()
    if token in {
        "charge",
        "sale",
        "salg",
        "payment",
        "betaling",
        "capture",
        "belastning",
        "marketplace_charge",
    }:
        return SettlementRowKind.SALE
    if token in {
        "refund",
        "refusjon",
        "chargeback",
        "dispute",
        "tilbakeforing",
        "tilbakeføring",
        "return",
        "retur",
        "credit",
        "kreditering",
        "adjustment",
        "justering",
        "chargeback_won",
    }:
        return SettlementRowKind.REFUND if amount <= ZERO else SettlementRowKind.SALE
    if token in {
        "fee",
        "shopify_fee",
        "shopify fee",
        "transaction_fee",
        "transaction fee",
        "billing",
        "app_fee",
        "dispute_fee",
        "gebyr",
        "shopify-gebyr",
        "transaksjonsgebyr",
    }:
        return SettlementRowKind.FEE
    if token in {
        "payout",
        "payout_failure",
        "payout_cancellation",
        "utbetaling",
        "transfer",
        "settlement",
    }:
        return SettlementRowKind.PAYOUT
    if not token:
        return SettlementRowKind.SALE if amount >= ZERO else SettlementRowKind.REFUND
    return None


def _parse_provider_rows(
    provider: PaymentProvider,
    raw_rows: list[tuple[int, dict[str, str]]],
    headers: set[str],
    filename: str | None,
) -> ParsedSettlement:
    date_cols: tuple[str, ...]
    ref_cols: tuple[str, ...]
    type_cols: tuple[str, ...]
    amount_cols: tuple[str, ...]
    fee_cols: tuple[str, ...]
    net_cols: tuple[str, ...]
    currency_cols: tuple[str, ...]
    desc_cols: tuple[str, ...]

    if provider is PaymentProvider.VIPPS:
        date_cols = _VIPPS_DATE_COLS
        ref_cols = _VIPPS_REF_COLS
        type_cols = _VIPPS_TYPE_COLS
        amount_cols = _VIPPS_AMOUNT_COLS
        fee_cols = _VIPPS_FEE_COLS
        net_cols = _VIPPS_NET_COLS
        currency_cols = _VIPPS_CURRENCY_COLS
        desc_cols = _VIPPS_DESC_COLS
        classifier = _classify_vipps
    elif provider is PaymentProvider.STRIPE:
        date_cols = _STRIPE_DATE_COLS
        ref_cols = _STRIPE_REF_COLS
        type_cols = _STRIPE_TYPE_COLS
        amount_cols = _STRIPE_AMOUNT_COLS
        fee_cols = _STRIPE_FEE_COLS
        net_cols = _STRIPE_NET_COLS
        currency_cols = _STRIPE_CURRENCY_COLS
        desc_cols = _STRIPE_DESC_COLS
        classifier = _classify_stripe
    elif provider is PaymentProvider.KLARNA:
        date_cols = _KLARNA_DATE_COLS
        ref_cols = _KLARNA_REF_COLS
        type_cols = _KLARNA_TYPE_COLS
        amount_cols = _KLARNA_AMOUNT_COLS
        fee_cols = _KLARNA_FEE_COLS
        net_cols = _KLARNA_NET_COLS
        currency_cols = _KLARNA_CURRENCY_COLS
        desc_cols = _KLARNA_DESC_COLS
        classifier = _classify_klarna
    elif provider is PaymentProvider.ZETTLE:
        date_cols = _ZETTLE_DATE_COLS
        ref_cols = _ZETTLE_REF_COLS
        type_cols = _ZETTLE_TYPE_COLS
        amount_cols = _ZETTLE_AMOUNT_COLS
        fee_cols = _ZETTLE_FEE_COLS
        net_cols = _ZETTLE_NET_COLS
        currency_cols = _ZETTLE_CURRENCY_COLS
        desc_cols = _ZETTLE_DESC_COLS
        classifier = _classify_zettle
    elif provider is PaymentProvider.SUMUP:
        date_cols = _SUMUP_DATE_COLS
        ref_cols = _SUMUP_REF_COLS
        type_cols = _SUMUP_TYPE_COLS
        amount_cols = _SUMUP_AMOUNT_COLS
        fee_cols = _SUMUP_FEE_COLS
        net_cols = _SUMUP_NET_COLS
        currency_cols = _SUMUP_CURRENCY_COLS
        desc_cols = _SUMUP_DESC_COLS
        classifier = _classify_sumup
    else:
        date_cols = _SHOPIFY_DATE_COLS
        ref_cols = _SHOPIFY_REF_COLS
        type_cols = _SHOPIFY_TYPE_COLS
        amount_cols = _SHOPIFY_AMOUNT_COLS
        fee_cols = _SHOPIFY_FEE_COLS
        net_cols = _SHOPIFY_NET_COLS
        currency_cols = _SHOPIFY_CURRENCY_COLS
        desc_cols = _SHOPIFY_DESC_COLS
        classifier = _classify_shopify

    if not _has_any(headers, amount_cols):
        raise UnsupportedSettlementFormatError(
            f"CSV-filen mangler beløpskolonne for {provider.label}"
        )

    has_net_col = _has_any(headers, net_cols)
    has_fee_col = _has_any(headers, fee_cols)
    has_klarna_split_fees = (
        provider is PaymentProvider.KLARNA and "fixed_fee" in headers and "variable_fee" in headers
    )

    gross_sales = ZERO
    refunds = ZERO
    fees = ZERO
    summed_row_nets = ZERO
    payout_row_net: Decimal | None = None
    payout_dates: list[date] = []
    all_dates: list[date] = []
    settlement_ref: str | None = None
    parsed_rows: list[SettlementRow] = []
    warnings: list[str] = []
    rounded_count = 0
    tx_count = 0

    for row_number, row in raw_rows:
        if all(not (v or "").strip() for v in row.values()):
            continue

        # Skip unsettled/failed rows exported by SumUp or Shopify Payments.
        if provider is PaymentProvider.SUMUP:
            raw_status = (row.get("status") or "").strip()
            if raw_status.lower() in _SUMUP_SKIP_STATUSES:
                warnings.append(
                    f"Linje {row_number}: transaksjon med status {raw_status!r} ble hoppet over."
                )
                continue
        elif provider is PaymentProvider.SHOPIFY:
            raw_status = (row.get("payout_status") or row.get("utbetalingsstatus") or "").strip()
            if raw_status.lower() in _SHOPIFY_SKIP_PAYOUT_STATUSES:
                warnings.append(
                    f"Linje {row_number}: rad med utbetalingsstatus {raw_status!r} ble hoppet over."
                )
                continue

        raw_currency, _ = _pick(row, currency_cols)
        currency = _check_currency(raw_currency, row_number=row_number)

        raw_amount, amount_key = _pick(row, amount_cols)
        amount, r1 = parse_decimal(raw_amount, row_number=row_number, field=amount_key)
        if r1:
            rounded_count += 1

        row_fee = ZERO
        if has_fee_col:
            raw_fee, fee_key = _pick(row, fee_cols)
            row_fee, r2 = parse_decimal(raw_fee, row_number=row_number, field=fee_key)
            if r2:
                rounded_count += 1
        elif has_klarna_split_fees:
            f1, r2 = parse_decimal(row.get("fixed_fee"), row_number=row_number, field="fixed_fee")
            f2, r3 = parse_decimal(
                row.get("variable_fee"), row_number=row_number, field="variable_fee"
            )
            row_fee = f1 + f2
            if r2 or r3:
                rounded_count += 1

        row_net_explicit: Decimal | None = None
        if has_net_col:
            raw_net, net_key = _pick(row, net_cols)
            if raw_net is not None:
                row_net_explicit, r4 = parse_decimal(raw_net, row_number=row_number, field=net_key)
                if r4:
                    rounded_count += 1

        raw_type, _ = _pick(row, type_cols)
        kind = classifier(raw_type or "", amount)
        if kind is None:
            warnings.append(
                f"Linje {row_number}: ukjent transaksjonstype {raw_type!r} ble hoppet over."
            )
            continue

        raw_date, _ = _pick(row, date_cols)
        row_date = parse_date(raw_date)
        if row_date is not None:
            all_dates.append(row_date)

        raw_ref, _ = _pick(row, ref_cols)
        if raw_ref and (settlement_ref is None or kind is SettlementRowKind.PAYOUT):
            settlement_ref = raw_ref

        raw_desc, _ = _pick(row, desc_cols)
        description = raw_desc or raw_type or provider.label

        if kind is SettlementRowKind.PAYOUT:
            if row_date is not None:
                payout_dates.append(row_date)
            # A Stripe payout row has negative net (leaving the Stripe balance into the bank).
            payout_amt = row_net_explicit if row_net_explicit is not None else amount
            payout_val = -payout_amt if provider is PaymentProvider.STRIPE else abs(payout_amt)
            payout_row_net = (payout_row_net or ZERO) + payout_val
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "payout",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=abs(amount),
                    fee_amount=abs(row_fee),
                    net_amount=payout_val,
                    currency=currency,
                )
            )
            continue

        tx_count += 1
        inline_fee = abs(row_fee)

        if kind is SettlementRowKind.SALE:
            sale_gross = abs(amount)
            gross_sales += sale_gross
            fees += inline_fee
            computed_net = sale_gross - inline_fee
            if row_net_explicit is not None:
                summed_row_nets += row_net_explicit
                row_net_out = row_net_explicit
            else:
                row_net_out = computed_net
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "sale",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=sale_gross,
                    fee_amount=inline_fee,
                    net_amount=row_net_out,
                    currency=currency,
                )
            )
        elif kind is SettlementRowKind.REFUND:
            refund_gross = abs(amount)
            refunds += refund_gross
            # Stripe and Shopify Payments may return a negative fee on a refund (fee rebate) or 0.
            # Keep fees exact: positive fee adds cost, negative fee reduces it when rebated.
            if provider in {PaymentProvider.STRIPE, PaymentProvider.SHOPIFY} and row_fee < ZERO:
                fees += row_fee
                row_fee_out = row_fee
                computed_net = -refund_gross - row_fee
            else:
                fees += inline_fee
                row_fee_out = inline_fee
                computed_net = -refund_gross - inline_fee
            if row_net_explicit is not None:
                summed_row_nets += row_net_explicit
                row_net_out = row_net_explicit
            else:
                row_net_out = computed_net
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "refund",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=refund_gross,
                    fee_amount=row_fee_out,
                    net_amount=row_net_out,
                    currency=currency,
                )
            )
        else:
            # Explicit standalone fee row (e.g. Vipps/Klarna Fee line or Stripe stripe_fee line).
            fee_amt = abs(amount) if amount != ZERO else abs(row_fee)
            fees += fee_amt
            if row_net_explicit is not None:
                summed_row_nets += row_net_explicit
                row_net_out = row_net_explicit
            else:
                row_net_out = -fee_amt
            parsed_rows.append(
                SettlementRow(
                    row_number=row_number,
                    row_date=row_date,
                    kind=kind,
                    raw_type=raw_type or "fee",
                    reference=raw_ref or "",
                    description=description,
                    gross_amount=ZERO,
                    fee_amount=fee_amt,
                    net_amount=row_net_out,
                    currency=currency,
                )
            )

    if tx_count == 0:
        raise UnsupportedSettlementFormatError(
            f"fant ingen transaksjonslinjer i {provider.label}-filen"
        )

    if rounded_count > 0:
        warnings.append(
            f"{rounded_count} beløp i filen hadde mer enn to desimaler og ble avrundet "
            "til hele øre."
        )

    if fees < ZERO:
        warnings.append(
            f"Sum gebyrer ble negativ ({fees} kr) etter gebyrrefusjoner; kontroller oppgjøret."
        )

    settlement_date = max(payout_dates) if payout_dates else (max(all_dates) if all_dates else None)
    if settlement_date is None:
        raise UnsupportedSettlementFormatError(
            f"fant ingen gyldig oppgjørsdato i {provider.label}-filen"
        )

    expected_net = gross_sales - refunds - fees
    reported_net: Decimal | None = None
    if payout_row_net is not None:
        reported_net = payout_row_net
    elif has_net_col:
        reported_net = summed_row_nets

    discrepancy = ZERO
    if reported_net is not None and reported_net != expected_net:
        discrepancy = reported_net - expected_net
        warnings.append(
            f"Avvik i oppgjørsfilen: beregnet netto (salg {gross_sales} - refusjoner {refunds} - "
            f"gebyrer {fees} = {expected_net} kr) avviker fra oppgitt netto i filen "
            f"({reported_net} kr) med {discrepancy} kr. Kontroller tallene før bokføring."
        )

    if not settlement_ref:
        stem = (filename or "").rsplit("/", 1)[-1].rsplit(".", 1)[0].strip()
        settlement_ref = stem or f"{provider.value}-{settlement_date.isoformat()}"
    settlement_ref = settlement_ref[:35]

    return ParsedSettlement(
        provider=provider,
        settlement_reference=settlement_ref,
        settlement_date=settlement_date,
        currency="NOK",
        gross_sales=gross_sales,
        refunds=refunds,
        fees=fees,
        net_payout=expected_net,
        reported_net_payout=reported_net,
        discrepancy=discrepancy,
        transaction_count=tx_count,
        rows=tuple(parsed_rows),
        warnings=tuple(warnings),
    )


def parse_settlement_csv(
    content: bytes | str,
    *,
    provider: ProviderChoice = "auto",
    filename: str | None = None,
) -> ParsedSettlement:
    """Parse a Vipps, Stripe, Klarna, Zettle, SumUp, or Shopify Payments settlement CSV."""
    text = _decode_csv(content)
    delimiter = _detect_delimiter(text)

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header_row: list[str] | None = None
    header_line_no = 0
    try:
        for line_no, raw in enumerate(reader, start=1):
            if any(cell.strip() for cell in raw):
                header_row = raw
                header_line_no = line_no
                break
        if not header_row or len(header_row) < 2:
            raise UnsupportedSettlementFormatError("CSV-filen mangler gyldig kolonneoverskrift")

        normalised_headers = [_normalise_header(col) for col in header_row]
        header_set = {h for h in normalised_headers if h}

        raw_rows: list[tuple[int, dict[str, str]]] = []
        for offset, raw in enumerate(reader, start=header_line_no + 1):
            if not any(cell.strip() for cell in raw):
                continue
            mapped: dict[str, str] = {}
            for idx, key in enumerate(normalised_headers):
                if not key:
                    continue
                value = raw[idx] if idx < len(raw) else ""
                # Keep first non-empty occurrence if duplicate normalized headers exist.
                if key not in mapped or not mapped[key].strip():
                    mapped[key] = value
            raw_rows.append((offset, mapped))
    except csv.Error as error:
        raise UnsupportedSettlementFormatError(
            "CSV-filen er skadet eller har ugyldige anførselstegn"
        ) from error

    if not raw_rows:
        raise UnsupportedSettlementFormatError("CSV-filen inneholder ingen datarader")

    if provider == "auto":
        resolved_provider = detect_provider(header_set, [row for _, row in raw_rows[:25]])
    else:
        try:
            resolved_provider = PaymentProvider(provider)
        except ValueError as error:
            raise UnsupportedSettlementFormatError(
                f"ukjent betalingsleverandør: {provider!r}"
            ) from error

    return _parse_provider_rows(resolved_provider, raw_rows, header_set, filename)
