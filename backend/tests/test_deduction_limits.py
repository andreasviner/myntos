"""The yearly limits for meals with and gifts to customers, and the texts that name them."""

from __future__ import annotations

from decimal import Decimal

from myntos.domain.kontohjelp import GLOSSARY_BY_ID, SCENARIOS_BY_ID
from myntos.domain.ledger.deduction_limits import DEDUCTION_LIMITS_BY_YEAR, deduction_limits
from myntos.domain.ledger.statutory import today_in_norway


def test_the_table_covers_this_year() -> None:
    year = today_in_norway().year
    assert year in DEDUCTION_LIMITS_BY_YEAR, (
        f"The deduction limits for {year} are missing, and last year's are in use. Look up "
        f"«representasjon» (FSFIN § 6-21-2, per person) and «reklamegaver» (FSFIN § 6-21-5, per "
        f"gift) for {year} at skatteetaten.no/satser, and add the year to "
        "DEDUCTION_LIMITS_BY_YEAR in myntos/domain/ledger/deduction_limits.py."
    )
    years = sorted(DEDUCTION_LIMITS_BY_YEAR)
    assert years == list(range(years[0], years[-1] + 1)), "a year in between is missing"


def test_each_year_has_its_own_limits() -> None:
    assert deduction_limits(2026).client_meal == Decimal("592")
    assert deduction_limits(2027).client_meal == Decimal("608")
    assert deduction_limits(2026).client_gift == Decimal("324")
    assert deduction_limits(2027).client_gift == Decimal("333")
    first, last = min(DEDUCTION_LIMITS_BY_YEAR), max(DEDUCTION_LIMITS_BY_YEAR)
    assert deduction_limits(first - 5) == DEDUCTION_LIMITS_BY_YEAR[first]
    assert deduction_limits(last + 5) == DEDUCTION_LIMITS_BY_YEAR[last]


def test_the_help_texts_name_the_newest_limits() -> None:
    year = max(DEDUCTION_LIMITS_BY_YEAR)
    limits = DEDUCTION_LIMITS_BY_YEAR[year]
    meal = SCENARIOS_BY_ID["representasjon-kundemiddag"]
    gift = SCENARIOS_BY_ID["gaver-til-kunder"]
    for text, limit in (
        (meal.summary, limits.client_meal),
        (GLOSSARY_BY_ID["representasjon"].short_definition, limits.client_meal),
        (gift.summary, limits.client_gift),
    ):
        assert f"{limit} kr" in text
        assert f"i {year}" in text
    assert str(limits.client_meal) in meal.keywords
    assert str(limits.client_gift) in gift.keywords
