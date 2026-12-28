"""The asset rules as data: what a year's figures are, without a company or a database."""

from __future__ import annotations

from decimal import Decimal

from myntos.domain.anlegg import rules


def test_the_capitalisation_limit_is_the_year_s_own() -> None:
    """15 000 kr until LOV-2023-12-20-98, 30 000 kr from the income year 2024."""
    assert rules.capitalisation_limit(2023) == Decimal("15000.00")
    assert rules.capitalisation_limit(2024) == Decimal("30000.00")
    newest = rules.rules_for(rules.CONFIRMED_THROUGH)
    assert newest is not None
    # Years to come keep the newest figures until a budget changes them.
    assert rules.capitalisation_limit(rules.CONFIRMED_THROUGH + 5) == newest.capitalisation_limit
