"""Shared Norwegian display formatting helpers for PDFs, exports, and messages."""

from __future__ import annotations

from decimal import Decimal

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")


def format_orgnr(orgnr: str) -> str:
    """Format a 9-digit Norwegian organisasjonsnummer as ``123 456 789``."""
    digits = "".join(ch for ch in orgnr if ch.isdigit())
    if len(digits) == 9:
        return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
    return orgnr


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
