"""Exact integer-second duration parsing, conversion, arithmetic, and display helpers.

Time entries store ``duration_seconds`` (1..86400) as the exact source of truth
alongside the 2-decimal ``hours`` column so non-terminating durations such as
``1:20`` (80 minutes = 4 800 s = 4/3 h) never suffer 2-decimal truncation drift
across reports, summaries, payroll, or draft invoices.

Every calculation uses ``int`` and :class:`decimal.Decimal`; never ``float``.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from myntos.core.clock import as_utc
from myntos.core.i18n import current_language
from myntos.domain.timer.errors import InvalidTimerDataError

SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
MAX_DURATION_MINUTES = 24 * 60
MAX_DURATION_SECONDS = 24 * SECONDS_PER_HOUR

ZERO = Decimal("0.00")
_TWO_DECIMALS = Decimal("0.01")
_SIX_DECIMALS = Decimal("0.000001")
_DECIMAL_3600 = Decimal("3600")
_MAX_HOURS = Decimal("24.00")

_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_INVALID_DURATION_MSG = (
    "ugyldig varighet. Bruk TT:MM (for eksempel 1:20) eller desimaltimer (for eksempel 1,5)"
)


def validate_duration_seconds(seconds: int) -> int:
    """Validate an exact positive duration in seconds (1..86400)."""
    if seconds <= 0 or seconds > MAX_DURATION_SECONDS:
        raise InvalidTimerDataError("varigheten må være mellom 1 sekund og 24 timer")
    return seconds


def minutes_to_seconds(minutes: int) -> int:
    """Validate integer minutes (1..1440) and convert to exact seconds."""
    if minutes <= 0 or minutes > MAX_DURATION_MINUTES:
        raise InvalidTimerDataError("varighet i minutter må være mellom 1 og 1440")
    return minutes * SECONDS_PER_MINUTE


def hours_to_seconds(hours: Decimal) -> int:
    """Validate 2-decimal hours (0.01..24.00) and convert to exact integer seconds.

    Every 2-decimal hour (0.01 h = 36 s) maps to an exact integer number of seconds.
    """
    if not isinstance(hours, Decimal) or not hours.is_finite():
        raise InvalidTimerDataError("timer må være et gyldig tall")
    if hours <= ZERO or hours > _MAX_HOURS:
        raise InvalidTimerDataError(
            "antall timer må være større enn 0 og høyst 24 per registrering"
        )
    exponent = hours.as_tuple().exponent
    if not isinstance(exponent, int):
        raise InvalidTimerDataError("timer må være et gyldig tall")
    if exponent < -2:
        raise InvalidTimerDataError("timer kan ha høyst to desimaler")
    checked = hours.quantize(_TWO_DECIMALS)
    if checked <= ZERO or checked > _MAX_HOURS:
        raise InvalidTimerDataError(
            "antall timer må være større enn 0 og høyst 24 per registrering"
        )
    return int((checked * _DECIMAL_3600).to_integral_value(rounding=ROUND_HALF_UP))


def hours_to_signed_seconds(hours: Decimal) -> int:
    """Convert any finite (possibly zero or negative) decimal hour value to integer seconds."""
    return int((hours * _DECIMAL_3600).to_integral_value(rounding=ROUND_HALF_UP))


def parse_duration_to_seconds(raw: str) -> int:
    """Parse ``"H:MM"`` / ``"HH:MM"`` or decimal hours (``"1.5"``, ``"1,5"``) into seconds.

    Examples:
        ``"1:20"`` -> ``4800``
        ``"0:45"`` -> ``2700``
        ``"24:00"`` -> ``86400``
        ``"1,5"`` / ``"1.50"`` -> ``5400``
    """
    text = raw.strip()
    if not text:
        raise InvalidTimerDataError("varighet må fylles ut (for eksempel 1:20 eller 1,5)")

    if ":" in text:
        match = _HHMM_RE.match(text)
        if match is None:
            raise InvalidTimerDataError(_INVALID_DURATION_MSG)
        hours_part = int(match.group(1))
        minutes_part = int(match.group(2))
        if minutes_part >= 60:
            raise InvalidTimerDataError("minutter i varighet (TT:MM) må være mellom 00 og 59")
        total_seconds = hours_part * SECONDS_PER_HOUR + minutes_part * SECONDS_PER_MINUTE
        if total_seconds <= 0 or total_seconds > MAX_DURATION_SECONDS:
            raise InvalidTimerDataError("varigheten må være større enn 0 og høyst 24 timer (24:00)")
        return total_seconds

    normalized = text.replace(",", ".").strip()
    try:
        parsed = Decimal(normalized)
    except InvalidOperation as exc:
        raise InvalidTimerDataError(_INVALID_DURATION_MSG) from exc
    return hours_to_seconds(parsed)


def compute_duration_seconds_from_range(
    *, started_at: datetime, ended_at: datetime, break_minutes: int
) -> int:
    """Compute exact net integer seconds from a start/end timestamp range minus breaks."""
    start_utc = as_utc(started_at)
    end_utc = as_utc(ended_at)
    if end_utc <= start_utc:
        raise InvalidTimerDataError("sluttidspunkt må være etter starttidspunkt")
    if break_minutes < 0 or break_minutes > MAX_DURATION_MINUTES:
        raise InvalidTimerDataError("pause i minutter må være mellom 0 og 1440")

    delta = end_utc - start_utc
    gross_seconds = Decimal(delta.days * MAX_DURATION_SECONDS + delta.seconds) + (
        Decimal(delta.microseconds) / Decimal(1_000_000)
    )
    net_seconds_dec = gross_seconds - Decimal(break_minutes * SECONDS_PER_MINUTE)
    if net_seconds_dec <= Decimal(0):
        raise InvalidTimerDataError("pausen kan ikke være lengre enn eller lik arbeidstiden")

    net_seconds = int(net_seconds_dec.to_integral_value(rounding=ROUND_HALF_UP))
    if net_seconds <= 0:
        net_seconds = 1
    if net_seconds > MAX_DURATION_SECONDS:
        raise InvalidTimerDataError(
            "beregnet varighet overstiger 24 timer. Korriger sluttidspunkt eller pause"
        )
    return net_seconds


def resolve_entry_duration(
    *,
    hours: Decimal | None = None,
    duration: str | None = None,
    duration_minutes: int | None = None,
    duration_seconds: int | None = None,
    started_at: datetime | None = None,
    ended_at: datetime | None = None,
    break_minutes: int = 0,
) -> int:
    """Resolve one unambiguous exact duration in seconds from entry inputs.

    Refuses with :class:`InvalidTimerDataError` if more than one explicit duration
    field is supplied, or if none is supplied and ``started_at``/``ended_at`` are
    not both set.
    """
    explicit_count = sum(
        val is not None for val in (hours, duration, duration_minutes, duration_seconds)
    )
    if explicit_count > 1:
        raise InvalidTimerDataError(
            "oppgi bare en varighetsangivelse: enten hours, duration eller duration_minutes"
        )
    if duration_seconds is not None:
        return validate_duration_seconds(duration_seconds)
    if duration is not None:
        return parse_duration_to_seconds(duration)
    if duration_minutes is not None:
        return minutes_to_seconds(duration_minutes)
    if hours is not None:
        return hours_to_seconds(hours)
    if started_at is not None and ended_at is not None:
        return compute_duration_seconds_from_range(
            started_at=started_at, ended_at=ended_at, break_minutes=break_minutes
        )
    raise InvalidTimerDataError(
        "oppgi varighet (duration, duration_minutes eller hours) eller både start- og sluttidspunkt"
    )


def seconds_to_hours_2dp(seconds: int) -> Decimal:
    """Convert integer seconds (positive, zero, or negative) to 2-decimal hours."""
    return (Decimal(seconds) / _DECIMAL_3600).quantize(_TWO_DECIMALS, rounding=ROUND_HALF_UP)


def entry_hours_from_seconds(seconds: int) -> Decimal:
    """Convert a positive entry's exact seconds to the legacy 2-decimal ``hours`` column.

    Sub-18-second positive durations (e.g. a very brief live stopwatch click)
    clamp ``hours`` to ``0.01`` so ``time_entry``'s ``hours > 0`` check
    constraint holds while ``duration_seconds`` keeps the exact seconds.
    """
    rounded = seconds_to_hours_2dp(seconds)
    if seconds > 0 and rounded == ZERO:
        return _TWO_DECIMALS
    return rounded


def seconds_to_invoice_quantity(seconds: int) -> Decimal:
    """Convert exact positive seconds to a 6-decimal-max ``HUR`` invoice quantity.

    Matches ``SalesDocumentLine.quantity`` (``Numeric(24, 6)``) and avoids
    scientific notation (e.g. ``36000`` -> ``Decimal("10")``, not ``1E+1``).

    Examples:
        ``14400`` (4 h 00 min) -> ``Decimal("4")``
        ``5400`` (1 h 30 min) -> ``Decimal("1.5")``
        ``4800`` (1 h 20 min) -> ``Decimal("1.333333")``
    """
    if seconds <= 0:
        raise InvalidTimerDataError("varigheten må være større enn null")
    raw = (Decimal(seconds) / _DECIMAL_3600).quantize(_SIX_DECIMALS, rounding=ROUND_HALF_UP)
    text = format(raw, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return Decimal(text)


def compute_amount_from_seconds(seconds: int, hourly_rate: Decimal) -> Decimal:
    """Exact rational net amount ``(seconds * hourly_rate / 3600)`` rounded half-up to øre."""
    return (Decimal(seconds) * hourly_rate / _DECIMAL_3600).quantize(
        _TWO_DECIMALS, rounding=ROUND_HALF_UP
    )


def seconds_to_exact_minutes(seconds: int) -> int | None:
    """Return exact integer minutes when ``seconds`` is divisible by 60, else ``None``."""
    return seconds // SECONDS_PER_MINUTE if seconds % SECONDS_PER_MINUTE == 0 else None


def format_duration_nb(seconds: int) -> str:
    """Format exact duration in Norwegian Bokmål (e.g. ``"4 t 00 min"`` or ``"1,33 t"``)."""
    sign = "-" if seconds < 0 else ""
    abs_seconds = abs(seconds)
    if abs_seconds % SECONDS_PER_MINUTE == 0:
        total_minutes = abs_seconds // SECONDS_PER_MINUTE
        hours_part, minutes_part = divmod(total_minutes, 60)
        return f"{sign}{hours_part} t {minutes_part:02d} min"
    hours_dec = entry_hours_from_seconds(abs_seconds)
    return f"{sign}{format(hours_dec, 'f').replace('.', ',')} t"


def format_duration_en(seconds: int) -> str:
    """Format exact duration in English (e.g. ``"4 h 00 min"`` or ``"1.33 h"``)."""
    sign = "-" if seconds < 0 else ""
    abs_seconds = abs(seconds)
    if abs_seconds % SECONDS_PER_MINUTE == 0:
        total_minutes = abs_seconds // SECONDS_PER_MINUTE
        hours_part, minutes_part = divmod(total_minutes, 60)
        return f"{sign}{hours_part} h {minutes_part:02d} min"
    hours_dec = entry_hours_from_seconds(abs_seconds)
    return f"{sign}{format(hours_dec, 'f')} h"


def format_duration(seconds: int, *, language: str | None = None) -> str:
    """Format duration in the requested or active request language (``"nb"`` or ``"en"``)."""
    lang = language if language is not None else current_language()
    return format_duration_en(seconds) if lang == "en" else format_duration_nb(seconds)
