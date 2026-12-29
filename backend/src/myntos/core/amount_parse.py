"""Shared strict decimal/amount parser for Norwegian and canonical numeric input.

Refuses ambiguous, non-numeric, or malformed values with :class:`ValueError`
rather than silently coercing unreadable input to ``0``.

Accepted deterministic forms:

- ``Decimal`` (finite, magnitude ``<= 10**max_exponent``)
- ``int`` (excluding ``bool``)
- ``float`` (finite JSON numbers, converted through ``str(raw)``)
- ``str`` (after stripping outer whitespace, converting Unicode minus ``U+2212``
  to ``-``, and normalizing NBSP / narrow NBSP / thin spaces to ASCII space):
  - Plain integer: ``"1500000"``, ``"-42"``
  - Canonical decimal (single dot, no spaces/commas): ``"1234.56"``, ``"1.234"``
  - Norwegian decimal (single comma, no spaces/dots): ``"1234,56"``, ``"1,5"``
  - Space-grouped thousands with optional comma or dot decimal:
    ``"1 500 000"``, ``"1 500 000,50"``, ``"1 500 000.50"``
  - Multi-dot Norwegian thousands (2+ dots, exact 3-digit groups):
    ``"1.500.000"``, ``"1.500.000,50"``, or single dot + comma ``"1.500,50"``
  - Multi-comma US thousands (2+ commas, exact 3-digit groups):
    ``"1,500,000"``, ``"1,500,000.50"``, or single comma + dot ``"1,500.50"``

A single dot without a comma (such as ``"1.234"``) is ALWAYS parsed as a
canonical decimal fraction (``Decimal("1.234")``), never silently multiplied by
1000. Letters, currency suffixes, broken grouping (``"1.50.000"``, ``"1 23"``),
scientific notation, ``NaN``/``Infinity``, and booleans all raise
:class:`ValueError`.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

_DEFAULT_MAX_EXPONENT = 15
_ONE = Decimal("1")

_PLAIN_INT_RE = re.compile(r"^[0-9]+$", re.ASCII)
_SINGLE_DOT_RE = re.compile(r"^[0-9]+\.[0-9]+$", re.ASCII)
_SINGLE_COMMA_RE = re.compile(r"^[0-9]+,[0-9]+$", re.ASCII)
_MULTI_DOT_THOUSANDS_RE = re.compile(r"^[0-9]{1,3}(?:\.[0-9]{3}){2,}$", re.ASCII)
_MULTI_COMMA_THOUSANDS_RE = re.compile(r"^[0-9]{1,3}(?:,[0-9]{3}){2,}$", re.ASCII)
_NO_THOUSANDS_COMMA_DEC_RE = re.compile(r"^[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]+$", re.ASCII)
_US_THOUSANDS_DOT_DEC_RE = re.compile(r"^[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]+$", re.ASCII)
_SPACE_THOUSANDS_RE = re.compile(r"^[0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]+)?$", re.ASCII)


def _max_precision_digits(max_exponent: int) -> int:
    # Allows full 28-digit Python Decimal division outputs while bounding
    # unbounded-precision payloads such as "1." + "0" * 100_000 (whose adjusted() is 0).
    return max(max_exponent * 2 + 32, 64)


def _check_bounds(value: Decimal, *, raw: Any, max_exponent: int) -> Decimal:
    if not value.is_finite():
        raise ValueError(f"ugyldig beløp: {raw!r}")
    dec_tuple = value.as_tuple()
    max_digits = _max_precision_digits(max_exponent)
    if (
        not isinstance(dec_tuple.exponent, int)
        or abs(dec_tuple.exponent) > max_digits
        or len(dec_tuple.digits) > max_digits
    ):
        raise ValueError("beløpet er utenfor gyldig tallområde")
    if abs(value.adjusted()) > max_exponent:
        raise ValueError(f"beløpet er utenfor gyldig tallområde: {raw!r}")
    return value


def _normalize_str_amount(raw: str) -> str:
    text = (
        raw.strip()
        .replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2009", " ")
        .replace("\u2212", "-")
    )
    if not text:
        raise ValueError("beløp mangler")

    sign = ""
    if text[0] in "+-":
        sign = "-" if text[0] == "-" else ""
        body = text[1:].lstrip()
    else:
        body = text

    if not body:
        raise ValueError(f"ugyldig beløp: {raw!r}")

    has_space = " " in body
    has_dot = "." in body
    has_comma = "," in body

    if has_space:
        if has_dot and has_comma:
            raise ValueError(f"ugyldig beløp: {raw!r}")
        if not _SPACE_THOUSANDS_RE.fullmatch(body):
            raise ValueError(f"ugyldig beløp: {raw!r}")
        canonical = body.replace(" ", "").replace(",", ".")
        return f"{sign}{canonical}"

    if has_dot and has_comma:
        if _NO_THOUSANDS_COMMA_DEC_RE.fullmatch(body):
            canonical = body.replace(".", "").replace(",", ".")
            return f"{sign}{canonical}"
        if _US_THOUSANDS_DOT_DEC_RE.fullmatch(body):
            canonical = body.replace(",", "")
            return f"{sign}{canonical}"
        raise ValueError(f"ugyldig beløp: {raw!r}")

    if has_comma:
        if _SINGLE_COMMA_RE.fullmatch(body):
            return f"{sign}{body.replace(',', '.')}"
        if _MULTI_COMMA_THOUSANDS_RE.fullmatch(body):
            return f"{sign}{body.replace(',', '')}"
        raise ValueError(f"ugyldig beløp: {raw!r}")

    if has_dot:
        if _SINGLE_DOT_RE.fullmatch(body):
            return f"{sign}{body}"
        if _MULTI_DOT_THOUSANDS_RE.fullmatch(body):
            return f"{sign}{body.replace('.', '')}"
        raise ValueError(f"ugyldig beløp: {raw!r}")

    if _PLAIN_INT_RE.fullmatch(body):
        return f"{sign}{body}"

    raise ValueError(f"ugyldig beløp: {raw!r}")


def parse_strict_decimal(
    raw: Any,
    *,
    max_exponent: int = _DEFAULT_MAX_EXPONENT,
) -> Decimal:
    """Parse ``raw`` into a finite :class:`Decimal`, raising ``ValueError`` on invalid input."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"ugyldig beløp: {raw!r}")
    if isinstance(raw, Decimal):
        return _check_bounds(raw, raw=raw, max_exponent=max_exponent)
    if isinstance(raw, int):
        if raw != 0 and raw.bit_length() > (max_exponent + 2) * 4:
            # Avoid formatting raw here: base-10 repr on huge ints is O(n^2) and
            # raises Python's int_max_str_digits ValueError past 4300 digits.
            raise ValueError("beløpet er utenfor gyldig tallområde")
        return _check_bounds(Decimal(raw), raw=raw, max_exponent=max_exponent)
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise ValueError(f"ugyldig beløp: {raw!r}")
        return _check_bounds(Decimal(str(raw)), raw=raw, max_exponent=max_exponent)
    if not isinstance(raw, str):
        raise ValueError(f"ugyldig beløp: {raw!r}")
    if len(raw) > _max_precision_digits(max_exponent) * 2:
        raise ValueError("beløpet er utenfor gyldig tallområde")

    canonical = _normalize_str_amount(raw)
    try:
        value = Decimal(canonical)
    except InvalidOperation as err:
        raise ValueError(f"ugyldig beløp: {raw!r}") from err
    return _check_bounds(value, raw=raw, max_exponent=max_exponent)


def parse_optional_decimal(
    raw: Any,
    *,
    max_exponent: int = _DEFAULT_MAX_EXPONENT,
) -> Decimal | None:
    """Return ``None`` for ``None`` or blank strings; otherwise parse strictly or raise."""
    if raw is None:
        return None
    if isinstance(raw, str) and not raw.strip():
        return None
    return parse_strict_decimal(raw, max_exponent=max_exponent)


def parse_optional_decimal_or_none(
    raw: Any,
    *,
    max_exponent: int = _DEFAULT_MAX_EXPONENT,
) -> Decimal | None:
    """Parse ``raw`` strictly into :class:`Decimal`, returning ``None`` when blank or invalid."""
    try:
        return parse_optional_decimal(raw, max_exponent=max_exponent)
    except ValueError:
        return None


def parse_optional_int(
    raw: Any,
    *,
    max_exponent: int = _DEFAULT_MAX_EXPONENT,
) -> int | None:
    """Return ``None`` for ``None`` or blank strings; otherwise parse strictly to whole krone."""
    dec = parse_optional_decimal(raw, max_exponent=max_exponent)
    if dec is None:
        return None
    return int(dec.quantize(_ONE, rounding=ROUND_HALF_UP))
