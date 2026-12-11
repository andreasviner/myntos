"""Shared Norwegian display formatting helpers for PDFs, exports, and messages."""

from __future__ import annotations

from decimal import Decimal

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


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
    return f"{quantized:,.2f}".replace(",", thousands_sep).replace(".", decimal_sep)
