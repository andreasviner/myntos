"""Shared Norwegian display formatting helpers for PDFs, exports, and messages."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")

_ENGLISH_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def format_document_date(value: date, language: str = "nb") -> str:
    """Format a date for human-readable PDFs and delivery emails.

    Returns ``23.12.2026`` in Norwegian Bokmål (``nb``) and ``23 December 2026``
    in English (``en``) so day/month order is never ambiguous.
    """
    if (language or "nb").strip().lower() == "en":
        return f"{value.day} {_ENGLISH_MONTHS[value.month - 1]} {value.year:04d}"
    return f"{value.day:02d}.{value.month:02d}.{value.year:04d}"


def format_orgnr(orgnr: str | None) -> str:
    """Format a 9-digit Norwegian organisasjonsnummer as ``123 456 789``.

    Returns an empty string for ``None`` or blank input (private individuals
    without an organisasjonsnummer).
    """
    if not orgnr:
        return ""
    digits = "".join(ch for ch in orgnr if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return orgnr


def filename_orgnr(orgnr: str | None, company_id: int | None = None) -> str:
    """Safe filename segment identifying a company even without an orgnr.

    Returns the 9-digit ``orgnr`` when present, otherwise ``privat-<id>`` (or
    ``privat``) so exported PDFs, CSVs, and ZIPs never carry ``None`` in their
    filenames.
    """
    if orgnr:
        digits = "".join(ch for ch in orgnr if ch.isdigit())
        if digits:
            return digits
    if company_id is not None:
        return f"privat-{company_id}"
    return "privat"


def format_kroner(
    value: Decimal,
    *,
    thousands_sep: str = " ",
    decimal_sep: str = ",",
    rounding: str | None = None,
) -> str:
    """Format a ``Decimal`` amount to two decimal places (e.g. ``12 345,60``).

    Uses an ASCII hyphen (``-``) for negative values rather than U+2212 MINUS
    SIGN so generated PDFs using WinAnsi/cp1252 encoding never lose the sign,
    and normalises negative zero (``-0.00``) to ``0,00``.
    """
    quantized = (
        value.quantize(_CENT) if rounding is None else value.quantize(_CENT, rounding=rounding)
    )
    if quantized == _ZERO:
        quantized = _ZERO
    int_part, frac_part = f"{quantized:,.2f}".split(".", 1)
    return f"{int_part.replace(',', thousands_sep)}{decimal_sep}{frac_part}"


def format_decimal(
    value: Decimal | int | str,
    *,
    decimal_sep: str = ",",
    min_decimals: int = 0,
    max_decimals: int | None = None,
) -> str:
    """Format a decimal number cleanly without trailing zeroes or scientific notation.

    Defaults to Norwegian comma decimal separator (e.g. ``Decimal("37.50")`` ->
    ``"37,5"``, ``Decimal("100.00")`` -> ``"100"``, ``Decimal("11.1100")`` ->
    ``"11,11"``). Never emits scientific notation such as ``1E+2`` or ``1E-7``.
    """
    dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    if max_decimals is not None:
        quant = Decimal(1) if max_decimals == 0 else Decimal(1).scaleb(-max_decimals)
        dec = dec.quantize(quant)
    if dec == 0:
        if min_decimals > 0:
            return f"0{decimal_sep}{'0' * min_decimals}"
        return "0"
    rendered = format(dec.normalize(), "f")
    if "." in rendered:
        int_part, frac_part = rendered.split(".", 1)
        frac_part = frac_part.rstrip("0")
        if len(frac_part) < min_decimals:
            frac_part = frac_part.ljust(min_decimals, "0")
        rendered = f"{int_part}.{frac_part}" if frac_part else int_part
    elif min_decimals > 0:
        rendered = f"{rendered}.{'0' * min_decimals}"
    return rendered.replace(".", decimal_sep)
