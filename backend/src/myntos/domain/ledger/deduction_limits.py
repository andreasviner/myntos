"""What a meal with a customer or a gift to one may cost and still be deductible, per year.

The one table every text and question about these limits reads:

- **Meal with a customer** (FSFIN § 6-21-2): per person. Above the limit
  nothing is deductible, not even the part below it.
- **Gift to a customer** (FSFIN § 6-21-5): per gift, VAT included.

The amounts for a new year are usually known in December. A year that is added
here is at once in the questions, the answers they recognise and the help texts.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class DeductionLimits:
    """The limits for one income year, in whole kroner."""

    client_meal: Decimal
    client_gift: Decimal


DEDUCTION_LIMITS_BY_YEAR: dict[int, DeductionLimits] = {
    2026: DeductionLimits(client_meal=Decimal("592"), client_gift=Decimal("324")),
    2027: DeductionLimits(client_meal=Decimal("608"), client_gift=Decimal("333")),
}


def deduction_limits(year: int) -> DeductionLimits:
    """The limits for ``year``, or those of the nearest year in the table."""
    nearest = min(DEDUCTION_LIMITS_BY_YEAR, key=lambda known: abs(known - year))
    return DEDUCTION_LIMITS_BY_YEAR[nearest]
