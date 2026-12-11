"""Norwegian statutory holiday pay (feriepenger, ferieloven § 10).

Rates:
- ``10.2 %`` (``Decimal("0.1020")``): statutory 4 weeks + 1 day (ferieloven § 10 (2)).
- ``12.0 %`` (``Decimal("0.1200")``): standard 5 weeks (tariff / avtalefestet).
- ``12.5 %`` (``Decimal("0.1250")``): age 60+ with 4w+1d (10.2 % + 2.3 % supplement).
- ``14.3 %`` (``Decimal("0.1430")``): age 60+ with 5w (12.0 % + 2.3 % supplement).
- ``0 %`` (``Decimal("0.0000")``): no holiday pay, for someone ferieloven does not cover.

Why 0 % exists: ferieloven § 2 (1) covers whoever works "for og underordnet en
annen". An owner who is the company's only employee and its daglig leder is often
outside that, and Myntos used to force at least 10.2 % on them anyway: the owner
of a one-person AS found 5020 and 5401 in the income statement for holiday pay
the company did not owe, with no way to turn it off. Whether the law covers someone is the
company's call, not Myntos's, so 0 % is an explicit choice and never a default,
and it takes no 60+ supplement (there is nothing to supplement).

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
# Falsy as a Decimal: read a stored rate with ``is None``, never ``or``, or a
# 0 % override silently becomes the company default.
RATE_NONE = Decimal("0.0000")

VALID_FERIEPENGER_RATES: tuple[Decimal, ...] = (
    RATE_STATUTORY,
    RATE_FIVE_WEEKS,
    RATE_STATUTORY_60_PLUS,
    RATE_FIVE_WEEKS_60_PLUS,
    RATE_NONE,
)

# Folketrygdens grunnbeløp (1G), adjusted annually on 1 May (NAV / Stortinget).
# Kept as an ascending effective-date schedule so date-based NAV caps
# (folketrygdloven § 8-10 / § 14-7) resolve Jan-Apr dates to the prior 1 May G,
# while calendar-year holiday-pay caps (ferieloven § 10 (3)) use 31 Dec G.
GRUNNBELOP_SCHEDULE: tuple[tuple[date, Decimal], ...] = (
    (date(2023, 5, 1), Decimal("118620.00")),
    (date(2024, 5, 1), Decimal("124028.00")),
    (date(2025, 5, 1), Decimal("130160.00")),
    (date(2026, 5, 1), Decimal("136549.00")),
)

# Calendar-year 1G (as of 31 December each year), used for ferieloven § 10 (3).
# 1G changes on 1 May each year (trygdeoppgjøret), so Jan-Apr 2027 legally uses
# the 1 May 2026 rate (136 549 kr) until NAV publishes the 1 May 2027 rate.
GRUNNBELOP_BY_YEAR: dict[int, Decimal] = {
    **{effective_from.year: amount for effective_from, amount in GRUNNBELOP_SCHEDULE},
    2027: Decimal("136549.00"),
}

SUPPORTED_GRUNNBELOP_YEARS: tuple[int, ...] = tuple(sorted(GRUNNBELOP_BY_YEAR))
# Upper exclusive date bound for grunnbelop_on(): the 2026-05-01 G stays in force
# through 2027-04-30; from 2027-05-01 a new NAV trygdeoppgjør entry is required.
_GRUNNBELOP_SCHEDULE_END_EXCLUSIVE = date(2027, 5, 1)


def grunnbelop(year: int = 2026) -> Decimal:
    """Return 1G (folketrygdens grunnbeløp) for ``year``.

    Appropriate for calendar-year rules such as the +2.3 % age-60+ feriepenger
    supplement (ferieloven § 10 (3)). For absence/NAV benefits whose 6G cap is
    locked to the G in force on a specific date, call :func:`grunnbelop_on`.
    Raises :class:`InvalidPayrollDataError` for unsupported years instead of
    silently reusing another year's 1G.
    """
    exact = GRUNNBELOP_BY_YEAR.get(year)
    if exact is None:
        raise InvalidPayrollDataError(
            f"grunnbeløp (1G) for inntektsåret {year} er ikke lagt inn "
            f"(støttede år: {SUPPORTED_GRUNNBELOP_YEARS[0]}-{SUPPORTED_GRUNNBELOP_YEARS[-1]})."
        )
    return exact


def grunnbelop_on(on: date) -> Decimal:
    """Return 1G (folketrygdens grunnbeløp) effective on ``on``.

    G is regulated on 1 May each year, so dates in January-April use the
    previous year's 1 May rate rather than the upcoming 1 May rate. Raises
    :class:`InvalidPayrollDataError` when ``on`` falls outside the known
    1 May schedule instead of silently guessing a future or pre-schedule G.
    """
    earliest = GRUNNBELOP_SCHEDULE[0][0]
    if on < earliest or on >= _GRUNNBELOP_SCHEDULE_END_EXCLUSIVE:
        raise InvalidPayrollDataError(
            f"grunnbeløp (1G) for dato {on.isoformat()} er ikke lagt inn "
            f"(støttet periode: {earliest.isoformat()}-2027-04-30)."
        )
    chosen = GRUNNBELOP_SCHEDULE[0][1]
    for effective_from, amount in GRUNNBELOP_SCHEDULE:
        if on >= effective_from:
            chosen = amount
        else:
            break
    return chosen


def six_g_cap(year: int = 2026) -> Decimal:
    """Return the 6G annual cap on the +2.3 % age-60+ feriepenger supplement."""
    return grunnbelop(year) * Decimal("6")


def six_g_cap_on(on: date) -> Decimal:
    """Return the 6G annual cap effective on ``on`` (folketrygdloven § 8-10 / § 14-7)."""
    return grunnbelop_on(on) * Decimal("6")


def validate_feriepenger_rate(rate: Decimal) -> Decimal:
    normalised = rate.quantize(Decimal("0.0001"))
    if normalised not in VALID_FERIEPENGER_RATES:
        raise InvalidPayrollDataError(
            "ugyldig feriepengesats. Bruk 0.1020 (10,2 %), 0.1200 (12,0 %), "
            "0.1250 (12,5 %, 60+), 0.1430 (14,3 %, 60+) eller 0.0000 (ingen feriepenger)."
        )
    # "-0" passes the membership test above; store the one canonical zero.
    return RATE_NONE if normalised == RATE_NONE else normalised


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
    """Upgrade a 10.2 % / 12.0 % rate by +2.3 % automatically when the employee is 60+.

    0 % stays 0 %: the supplement tops up holiday pay the law requires, and a
    rate of 0 says the law does not cover this person at all.
    """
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
