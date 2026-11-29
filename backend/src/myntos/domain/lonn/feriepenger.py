"""Norwegian statutory holiday pay (feriepenger, ferieloven § 10).

Rates:
- ``10.2 %`` (``Decimal("0.1020")``): statutory 4 weeks + 1 day (ferieloven § 10 (2)).
- ``12.0 %`` (``Decimal("0.1200")``): standard 5 weeks (tariff / avtalefestet).
- ``12.5 %`` (``Decimal("0.1250")``): age 60+ with 4w+1d (10.2 % + 2.3 % supplement).
- ``14.3 %`` (``Decimal("0.1430")``): age 60+ with 5w (12.0 % + 2.3 % supplement).

Age 60+ supplement cap (ferieloven § 10 (3)):
- The extra 2.3 percentage points for employees turning 60 or older during the
  holiday year apply ONLY to feriepengegrunnlag up to **6G** per calendar year.
- 2026 grunnbeløp: ``1G = 136 549 kr``, ``6G = 819 294 kr``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn.errors import InvalidPayrollDataError

RATE_STATUTORY = Decimal("0.1020")
RATE_FIVE_WEEKS = Decimal("0.1200")
RATE_AGE_60_SUPPLEMENT = Decimal("0.0230")
RATE_STATUTORY_60_PLUS = Decimal("0.1250")
RATE_FIVE_WEEKS_60_PLUS = Decimal("0.1430")

VALID_FERIEPENGER_RATES: tuple[Decimal, ...] = (
    RATE_STATUTORY,
    RATE_FIVE_WEEKS,
    RATE_STATUTORY_60_PLUS,
    RATE_FIVE_WEEKS_60_PLUS,
)

# Folketrygdens grunnbeløp (1G), year-versioned.
GRUNNBELOP_BY_YEAR: dict[int, Decimal] = {
    2025: Decimal("130160.00"),
    2026: Decimal("136549.00"),
}


def grunnbelop(year: int = 2026) -> Decimal:
    """Return 1G (folketrygdens grunnbeløp) for ``year``."""
    return GRUNNBELOP_BY_YEAR.get(year) or GRUNNBELOP_BY_YEAR[max(GRUNNBELOP_BY_YEAR)]


def six_g_cap(year: int = 2026) -> Decimal:
    """Return the 6G annual cap on the +2.3 % age-60+ feriepenger supplement."""
    return grunnbelop(year) * Decimal("6")


def validate_feriepenger_rate(rate: Decimal) -> Decimal:
    normalised = rate.quantize(Decimal("0.0001"))
    if normalised not in VALID_FERIEPENGER_RATES:
        raise InvalidPayrollDataError(
            "ugyldig feriepengesats. Bruk 0.1020 (10,2 %), 0.1200 (12,0 %), "
            "0.1250 (12,5 %, 60+) eller 0.1430 (14,3 %, 60+)."
        )
    return normalised


def turns_60_in_or_before(birth_date: date | None, year: int) -> bool:
    """Whether an employee turns 60 during ``year`` or earlier (ferieloven § 10 (3))."""
    if birth_date is None:
        return False
    return (year - birth_date.year) >= 60


def effective_feriepenger_rate(
    base_rate: Decimal,
    *,
    birth_date: date | None,
    year: int,
) -> Decimal:
    """Upgrade a 10.2 % / 12.0 % rate by +2.3 % automatically when the employee is 60+."""
    norm = validate_feriepenger_rate(base_rate)
    if not turns_60_in_or_before(birth_date, year):
        return norm
    if norm == RATE_STATUTORY:
        return RATE_STATUTORY_60_PLUS
    if norm == RATE_FIVE_WEEKS:
        return RATE_FIVE_WEEKS_60_PLUS
    return norm


@dataclass(frozen=True)
class FeriepengerAccrual:
    """Computed feriepenger accrual for one employee in one payroll run."""

    basis: Decimal
    rate: Decimal
    base_amount: Decimal
    supplement_amount: Decimal
    supplement_basis_used: Decimal
    total_accrued: Decimal


def compute_feriepenger_accrual(
    basis: Decimal,
    *,
    rate: Decimal,
    ytd_feriepenger_basis: Decimal = ZERO,
    year: int = 2026,
) -> FeriepengerAccrual:
    """Accrue feriepenger on ``basis``, enforcing the 6G cap on the +2.3 % 60+ supplement."""
    norm_rate = validate_feriepenger_rate(rate)
    positive_basis = max(ZERO, basis)
    if positive_basis <= ZERO:
        return FeriepengerAccrual(
            basis=ZERO,
            rate=norm_rate,
            base_amount=ZERO,
            supplement_amount=ZERO,
            supplement_basis_used=ZERO,
            total_accrued=ZERO,
        )

    if norm_rate in (RATE_STATUTORY_60_PLUS, RATE_FIVE_WEEKS_60_PLUS):
        base_rate = norm_rate - RATE_AGE_60_SUPPLEMENT
        cap = six_g_cap(year)
        remaining_under_cap = max(ZERO, cap - max(ZERO, ytd_feriepenger_basis))
        supplement_basis = min(positive_basis, remaining_under_cap)
        base_amount = quantize_money(positive_basis * base_rate)
        supplement_amount = quantize_money(supplement_basis * RATE_AGE_60_SUPPLEMENT)
        return FeriepengerAccrual(
            basis=positive_basis,
            rate=norm_rate,
            base_amount=base_amount,
            supplement_amount=supplement_amount,
            supplement_basis_used=supplement_basis,
            total_accrued=base_amount + supplement_amount,
        )

    base_amount = quantize_money(positive_basis * norm_rate)
    return FeriepengerAccrual(
        basis=positive_basis,
        rate=norm_rate,
        base_amount=base_amount,
        supplement_amount=ZERO,
        supplement_basis_used=ZERO,
        total_accrued=base_amount,
    )
