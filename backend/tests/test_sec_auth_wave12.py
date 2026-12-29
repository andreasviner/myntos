"""Wave 12 regression tests for shared decimal/date helpers and EN error cleanup.

Covers `#352` (`#351` items #27 and #30):
- `#351` #30: Shared ``myntos.core.amount_parse.parse_optional_decimal_or_none``
  and ``myntos.core.clock.add_years`` (preserving ``date`` vs ``datetime`` type,
  timezone info, and clamping 29 February to 28 February on non-leap years).
- `#351` #27: Removed the 2 superseded pre-CSV PSD2 subscription strings from
  ``core/error_messages_en.py`` while keeping the 2 live ``camt.053- og CSV-``
  entries intact.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from myntos.core import error_messages_en
from myntos.core.amount_parse import parse_optional_decimal_or_none
from myntos.core.clock import add_years


def test_wave12_parse_optional_decimal_or_none() -> None:
    """#351 #30: parse_optional_decimal_or_none parses valid values and returns None on invalid."""
    assert parse_optional_decimal_or_none(None) is None
    assert parse_optional_decimal_or_none("") is None
    assert parse_optional_decimal_or_none("   ") is None
    assert parse_optional_decimal_or_none("1 234,50") == Decimal("1234.50")
    assert parse_optional_decimal_or_none("-42.75") == Decimal("-42.75")
    assert parse_optional_decimal_or_none(Decimal("99.10")) == Decimal("99.10")
    assert parse_optional_decimal_or_none(100) == Decimal("100")
    assert parse_optional_decimal_or_none("ikke-et-tall") is None
    assert parse_optional_decimal_or_none("NaN") is None
    assert parse_optional_decimal_or_none(True) is None
    assert parse_optional_decimal_or_none(float("inf")) is None


def test_wave12_add_years_date_and_datetime_leap_day() -> None:
    """#351 #30: add_years handles date and datetime, clamping 29 Feb on non-leap target years."""
    d_plain = add_years(date(2025, 6, 15), 5)
    assert type(d_plain) is date
    assert d_plain == date(2030, 6, 15)

    d_leap_to_nonleap = add_years(date(2024, 2, 29), 5)
    assert type(d_leap_to_nonleap) is date
    assert d_leap_to_nonleap == date(2029, 2, 28)

    d_leap_to_leap = add_years(date(2024, 2, 29), 4)
    assert d_leap_to_leap == date(2028, 2, 29)

    dt_leap = datetime(2024, 2, 29, 14, 30, 5, tzinfo=UTC)
    dt_plus5 = add_years(dt_leap, 5)
    assert type(dt_plus5) is datetime
    assert dt_plus5 == datetime(2029, 2, 28, 14, 30, 5, tzinfo=UTC)
    assert dt_plus5.tzinfo is UTC


def test_wave12_superseded_pre_csv_psd2_en_strings_removed() -> None:
    """#351 #27: Superseded pre-CSV PSD2 strings are removed while live CSV strings stay mapped."""
    superseded_trial = (
        "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement og er ikke "
        "inkludert i gratis prøveperiode. Oppgrader til et aktivt betalt abonnement "
        "for å koble banken direkte, eller bruk camt.053-kontoutskrifter, OCR/camt.054 "
        "og pain.001-betalingsfiler gratis."
    )
    superseded_free = (
        "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement fordi hver "
        "tilkoblet bedrift medfører løpende kostnad hos bankleverandøren. På gratisplanen "
        "kan du fortsatt importere camt.053-kontoutskrifter, OCR/camt.054 og eksportere "
        "ISO 20022 pain.001-betalingsfiler helt gratis."
    )
    assert superseded_trial not in error_messages_en._EXACT_EN
    assert superseded_free not in error_messages_en._EXACT_EN

    live_trial = (
        "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement og er ikke "
        "inkludert i gratis prøveperiode. Oppgrader til et aktivt betalt abonnement "
        "for å koble banken direkte, eller bruk camt.053- og CSV-kontoutskrifter, "
        "OCR/camt.054 og pain.001-betalingsfiler gratis."
    )
    live_free = (
        "Automatisk bankkobling (PSD2) krever et aktivt betalt abonnement fordi hver "
        "tilkoblet bedrift medfører løpende kostnad hos bankleverandøren. På gratisplanen "
        "kan du fortsatt importere camt.053- og CSV-kontoutskrifter, OCR/camt.054 og "
        "eksportere ISO 20022 pain.001-betalingsfiler helt gratis."
    )
    assert "camt.053 and CSV bank statements" in error_messages_en.localize_text(
        live_trial, language="en"
    )
    assert "camt.053 and CSV bank statements" in error_messages_en.localize_text(
        live_free, language="en"
    )
