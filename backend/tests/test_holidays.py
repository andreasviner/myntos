"""Tests for official Norwegian public holidays and business-day deadline shifts."""

from __future__ import annotations

from datetime import date

import pytest

from myntos.core.holidays import (
    easter_sunday,
    is_norwegian_business_day,
    is_norwegian_public_holiday,
    next_norwegian_business_day,
    non_business_day_reason,
    norwegian_public_holidays,
    shift_to_norwegian_business_day,
)
from myntos.domain.frister import rules as frister_rules
from myntos.domain.mva.codes import Meldingskategori
from myntos.domain.mva.periods import PeriodType, Termin


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2020, date(2020, 4, 12)),
        (2021, date(2021, 4, 4)),
        (2022, date(2022, 4, 17)),
        (2023, date(2023, 4, 9)),
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2028, date(2028, 4, 16)),
        (2029, date(2029, 4, 1)),
        (2030, date(2030, 4, 21)),
        (2031, date(2031, 4, 13)),
        (2032, date(2032, 3, 28)),
    ],
)
def test_easter_sunday_matches_published_gregorian_dates(year: int, expected: date) -> None:
    assert easter_sunday(year) == expected


def test_easter_sunday_refuses_pre_gregorian_years() -> None:
    with pytest.raises(ValueError, match="1583"):
        easter_sunday(1582)


def test_2026_contains_all_twelve_official_norwegian_holidays() -> None:
    holidays = norwegian_public_holidays(2026)
    expected = {
        date(2026, 1, 1): "Første nyttårsdag",
        date(2026, 4, 2): "Skjærtorsdag",
        date(2026, 4, 3): "Langfredag",
        date(2026, 4, 5): "Første påskedag",
        date(2026, 4, 6): "Andre påskedag",
        date(2026, 5, 1): "Arbeidernes dag",
        date(2026, 5, 14): "Kristi himmelfartsdag",
        date(2026, 5, 17): "Grunnlovsdagen",
        date(2026, 5, 24): "Første pinsedag",
        date(2026, 5, 25): "Andre pinsedag",
        date(2026, 12, 25): "Første juledag",
        date(2026, 12, 26): "Andre juledag",
    }
    assert dict(holidays) == expected


def test_overlapping_fixed_and_movable_holiday_keeps_both_names() -> None:
    # In 2027 Easter is 28 March, so Andre pinsedag (+50 days) lands on 17 May.
    holidays = norwegian_public_holidays(2027)
    assert "Grunnlovsdagen" in holidays[date(2027, 5, 17)]
    assert "Andre pinsedag" in holidays[date(2027, 5, 17)]
    assert len(holidays) == 11


def test_julaften_and_nyttarsaften_are_not_full_statutory_holidays() -> None:
    assert not is_norwegian_public_holiday(date(2026, 12, 24))
    assert not is_norwegian_public_holiday(date(2026, 12, 31))
    assert is_norwegian_business_day(date(2026, 12, 24))
    assert is_norwegian_business_day(date(2026, 12, 31))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Ordinary weekday stays unchanged.
        (date(2026, 4, 10), date(2026, 4, 10)),
        # Easter stretch in 2026: Skjærtorsdag (2 Apr) through Andre påskedag (6 Apr) -> Tue 7 Apr.
        (date(2026, 4, 2), date(2026, 4, 7)),
        (date(2026, 4, 3), date(2026, 4, 7)),
        (date(2026, 4, 5), date(2026, 4, 7)),
        (date(2026, 4, 6), date(2026, 4, 7)),
        # 1 May 2026 is a Friday -> Monday 4 May.
        (date(2026, 5, 1), date(2026, 5, 4)),
        # Kristi himmelfartsdag (Thu 14 May 2026) -> Friday 15 May.
        (date(2026, 5, 14), date(2026, 5, 15)),
        # 17 May 2026 is Sunday -> Monday 18 May.
        (date(2026, 5, 17), date(2026, 5, 18)),
        # 1. and 2. pinsedag 2026 (Sun 24 May, Mon 25 May) -> Tuesday 26 May.
        (date(2026, 5, 24), date(2026, 5, 26)),
        (date(2026, 5, 25), date(2026, 5, 26)),
        # Christmas 2026: Fri 25 Dec, Sat 26 Dec, Sun 27 Dec -> Monday 28 Dec.
        (date(2026, 12, 25), date(2026, 12, 28)),
        # Year boundary: 1 Jan 2027 is Friday -> Monday 4 Jan 2027.
        (date(2027, 1, 1), date(2027, 1, 4)),
    ],
)
def test_next_norwegian_business_day(raw: date, expected: date) -> None:
    assert next_norwegian_business_day(raw) == expected


def test_mva_deadlines_shift_off_movable_holidays() -> None:
    # 10 April 2020 was Langfredag (Easter 2020 = 12 April) -> Tuesday 14 April.
    assert Termin(PeriodType.TO_MAANEDER, 2020, 1).deadline(Meldingskategori.ALMINNELIG) == date(
        2020, 4, 14
    )
    # 10 April 2023 was Andre påskedag (Easter 2023 = 9 April) -> Tuesday 11 April.
    assert Termin(PeriodType.TO_MAANEDER, 2023, 1).deadline(Meldingskategori.ALMINNELIG) == date(
        2023, 4, 11
    )
    # 10 April 2031 is Skjærtorsdag (Easter 2031 = 13 April) -> Tuesday 15 April.
    assert Termin(PeriodType.TO_MAANEDER, 2031, 1).deadline(Meldingskategori.ALMINNELIG) == date(
        2031, 4, 15
    )
    # 10 June 2030 is Andre pinsedag (Easter 2030 = 21 April) -> Tuesday 11 June.
    assert Termin(PeriodType.TO_MAANEDER, 2030, 2).deadline(Meldingskategori.ALMINNELIG) == date(
        2030, 6, 11
    )
    # Primærnæring yearly MVA for 2022 was due 10 April 2023 (Andre påskedag) -> 11 April 2023.
    assert Termin(PeriodType.AAR, 2022, 1).deadline(Meldingskategori.PRIMAERNAERING) == date(
        2023, 4, 11
    )


def test_non_business_day_reason_and_shift() -> None:
    assert non_business_day_reason(date(2027, 2, 1)) is None
    assert non_business_day_reason(date(2027, 1, 30)) == "lørdag"
    assert non_business_day_reason(date(2027, 1, 31)) == "søndag"
    # Public holiday falling on a Sunday reports the holiday name rather than just "søndag".
    assert non_business_day_reason(date(2026, 4, 5)) == "Første påskedag"
    assert non_business_day_reason(date(2022, 4, 15)) == "Langfredag"
    assert non_business_day_reason(date(2027, 5, 17)) == "Grunnlovsdagen / Andre pinsedag"

    assert shift_to_norwegian_business_day(date(2027, 2, 10)) == (date(2027, 2, 10), None, None)
    assert shift_to_norwegian_business_day(date(2027, 1, 31)) == (
        date(2027, 2, 1),
        date(2027, 1, 31),
        "søndag",
    )
    assert shift_to_norwegian_business_day(date(2026, 4, 5)) == (
        date(2026, 4, 7),
        date(2026, 4, 5),
        "Første påskedag",
    )


def test_frister_yearly_deadlines_shift_off_holidays_and_weekends() -> None:
    # Income year 2021 for AS: 2. termin forskuddsskatt falls on 15 April 2022 (Langfredag)
    # -> shifts past Easter Monday (18 April) to Tuesday 19 April 2022.
    duties_2021 = {d.label: d for d in frister_rules.yearly("AS", 2021)}
    forskudd2_2021 = duties_2021["Forskuddsskatt for 2021, 2. termin"]
    assert forskudd2_2021.deadline == date(2022, 4, 19)
    assert forskudd2_2021.opprinnelig_frist == date(2022, 4, 15)
    assert forskudd2_2021.flyttet_grunn == "Langfredag"
    # 31 July 2022 was Sunday -> Årsregnskapet stays fixed on 31 July (late fee starts 1 August).
    arsregnskap_2021 = duties_2021["Årsregnskapet for 2021"]
    assert arsregnskap_2021.deadline == date(2022, 7, 31)
    assert arsregnskap_2021.opprinnelig_frist is None
    assert arsregnskap_2021.flyttet_grunn is None
    assert arsregnskap_2021.note is not None
    assert "1. august" in arsregnskap_2021.note

    # Income year 2025 for AS: Skattemelding falls on 31 May 2026 (Sunday) -> Monday 1 June 2026.
    duties_2025 = {d.label: d for d in frister_rules.yearly("AS", 2025)}
    skatt_2025 = duties_2025["Skattemeldingen for 2025"]
    assert skatt_2025.deadline == date(2026, 6, 1)
    assert skatt_2025.opprinnelig_frist == date(2026, 5, 31)
    assert skatt_2025.flyttet_grunn == "søndag"
    # 31 July 2026 was Friday -> no weekend note.
    assert duties_2025["Årsregnskapet for 2025"].deadline == date(2026, 7, 31)
    assert duties_2025["Årsregnskapet for 2025"].note is None

    # Income year 2026 for AS: RF-1086 on Sun 31 Jan 2027 -> Mon 1 Feb 2027;
    # Årsregnskap on Sat 31 Jul 2027 stays fixed on 31 Jul 2027.
    duties_2026 = {d.label: d for d in frister_rules.yearly("AS", 2026)}
    aksjonaer_2026 = duties_2026["Aksjonærregisteroppgaven for 2026"]
    assert aksjonaer_2026.deadline == date(2027, 2, 1)
    assert aksjonaer_2026.opprinnelig_frist == date(2027, 1, 31)
    assert aksjonaer_2026.flyttet_grunn == "søndag"
    arsregnskap_2026 = duties_2026["Årsregnskapet for 2026"]
    assert arsregnskap_2026.deadline == date(2027, 7, 31)
    assert arsregnskap_2026.opprinnelig_frist is None
    assert arsregnskap_2026.flyttet_grunn is None
    assert arsregnskap_2026.note is not None
    assert "1. august" in arsregnskap_2026.note
