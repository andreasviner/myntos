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

Age 60+ supplement (ferieloven § 5 (2) & § 10 (3)):
- Employees who turn 60 during the **holiday year (ferieåret)** are entitled to
  an extra week of holiday and +2.3 percentage points of holiday pay.
- Because holiday pay is earned in the **preceding calendar year
  (opptjeningsåret)**, the +2.3 % supplement is accrued starting in the calendar
  year the employee turns **59** (so it is paid out in the year they turn 60).
- The extra 2.3 percentage points apply ONLY to feriepengegrunnlag up to **6G**
  per earning year.
- 2026 grunnbeløp: ``1G = 136 549 kr``, ``6G = 819 294 kr``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._decimals import check_payroll_decimal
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

# Calendar-year 1G (as of 31 December each year), used for ferieloven § 10 (3)
# and OTP 12G cap (innskuddspensjonsloven § 5-5).
# 1G changes on 1 May each year (trygdeoppgjøret), so Jan-Apr 2027 legally uses
# the 1 May 2026 rate (136 549 kr), while 1 May-31 Dec 2027 provisionally reuses
# 136 549 kr until NAV / Stortinget publishes the 1 May 2027 trygdeoppgjør rate.
GRUNNBELOP_BY_YEAR: dict[int, Decimal] = {
    **{effective_from.year: amount for effective_from, amount in GRUNNBELOP_SCHEDULE},
    2027: Decimal("136549.00"),
}

#: Calendar years whose 1G value is provisional (reusing the prior confirmed
#: 1 May rate until NAV / Stortinget enacts the upcoming 1 May trygdeoppgjør).
PROVISIONAL_GRUNNBELOP_YEARS: frozenset[int] = frozenset({2027})

SUPPORTED_GRUNNBELOP_YEARS: tuple[int, ...] = tuple(sorted(GRUNNBELOP_BY_YEAR))
# First date from which grunnbelop_on() returns a provisional fallback rate.
_PROVISIONAL_GRUNNBELOP_FROM = date(2027, 5, 1)
# Upper exclusive date bound for grunnbelop_on(): covers all of 2027
# (confirmed 2026-05-01 G through 2027-04-30, provisional 2027 G from
# 2027-05-01 through 2027-12-31) without crashing NAV/payroll lookups in H2 2027.
_GRUNNBELOP_SCHEDULE_END_EXCLUSIVE = date(2028, 1, 1)


def is_grunnbelop_provisional(year: int) -> bool:
    """Whether ``grunnbelop(year)`` uses a provisional fallback 1G rate."""
    return year in PROVISIONAL_GRUNNBELOP_YEARS


def is_grunnbelop_provisional_on(on: date) -> bool:
    """Whether ``grunnbelop_on(on)`` uses a provisional fallback 1G rate.

    Jan-Apr 2027 legally uses the enacted 1 May 2026 rate (not provisional);
    dates from 1 May 2027 through 31 December 2027 are provisional until the
    1 May 2027 trygdeoppgjør is enacted.
    """
    return _PROVISIONAL_GRUNNBELOP_FROM <= on < _GRUNNBELOP_SCHEDULE_END_EXCLUSIVE


def grunnbelop(year: int = 2026) -> Decimal:
    """Return 1G (folketrygdens grunnbeløp) for ``year``.

    Appropriate for calendar-year rules such as the +2.3 % age-60+ feriepenger
    supplement (ferieloven § 10 (3)) and OTP 12G cap (innskuddspensjonsloven
    § 5-5). For absence/NAV benefits whose 6G cap is locked to the G in force
    on a specific date, call :func:`grunnbelop_on`. Check
    :func:`is_grunnbelop_provisional` to tell whether the returned figure is a
    provisional fallback pending NAV's 1 May regulation. Raises
    :class:`InvalidPayrollDataError` for unsupported years instead of silently
    reusing another year's 1G.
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
    previous year's 1 May rate rather than the upcoming 1 May rate. Dates from
    1 May 2027 through 31 December 2027 return the provisional 2027 1G value
    cleanly (see :func:`is_grunnbelop_provisional_on`) rather than raising.
    Raises :class:`InvalidPayrollDataError` when ``on`` falls outside the
    supported date window.
    """
    earliest = GRUNNBELOP_SCHEDULE[0][0]
    if on < earliest or on >= _GRUNNBELOP_SCHEDULE_END_EXCLUSIVE:
        raise InvalidPayrollDataError(
            f"grunnbeløp (1G) for dato {on.isoformat()} er ikke lagt inn "
            f"(støttet periode: {earliest.isoformat()}-2027-12-31)."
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


def twelve_g_cap(year: int = 2026) -> Decimal:
    """Return the 12G annual cap on pensionable salary for OTP (innskuddspensjonsloven § 5-5)."""
    return grunnbelop(year) * Decimal("12")


def six_g_cap_on(on: date) -> Decimal:
    """Return the 6G annual cap effective on ``on`` (folketrygdloven § 8-10 / § 14-7)."""
    return grunnbelop_on(on) * Decimal("6")


def validate_feriepenger_rate(rate: Decimal) -> Decimal:
    rate = check_payroll_decimal(
        rate,
        error_message="oppgi en gyldig feriepengesats (f.eks. 0.1200 for 12 %)",
        max_abs=Decimal("1"),
    )
    normalised = rate.quantize(Decimal("0.0001"))
    if normalised not in VALID_FERIEPENGER_RATES:
        raise InvalidPayrollDataError(
            "ugyldig feriepengesats. Bruk 0.1020 (10,2 %), 0.1200 (12,0 %), "
            "0.1250 (12,5 %, 60+), 0.1430 (14,3 %, 60+) eller 0.0000 (ingen feriepenger)."
        )
    # "-0" passes the membership test above; store the one canonical zero.
    return RATE_NONE if normalised == RATE_NONE else normalised


def turns_60_in_or_before(birth_date: date | None, year: int) -> bool:
    """Whether an employee turns 60 during ``year`` or earlier (holiday year, ferieloven § 5 (2)).

    Used for vacation-day entitlement in the holiday year (``ferieåret``). For
    holiday-pay accrual in the earning year (``opptjeningsåret``), use
    :func:`earns_age_60_supplement` (which starts in the year the employee turns 59).
    """
    if birth_date is None:
        return False
    return (year - birth_date.year) >= 60


def earns_age_60_supplement(birth_date: date | None, earning_year: int) -> bool:
    """Whether an employee earns the +2.3 % age-60+ supplement in ``earning_year``.

    Per ferieloven § 5 (2) and § 10 (3), employees who turn 60 during the holiday
    year (``earning_year + 1``) earn the extra 2.3 percentage points during the
    preceding earning year (the calendar year they turn 59).
    """
    return turns_60_in_or_before(birth_date, earning_year + 1)


def effective_feriepenger_rate(
    base_rate: Decimal,
    *,
    birth_date: date | None,
    year: int,
) -> Decimal:
    """Upgrade a 10.2 % / 12.0 % rate by +2.3 % when the employee earns the 60+ supplement.

    ``year`` is the earning year (opptjeningsåret), so the supplement activates
    starting in the calendar year the employee turns 59 (for payout in the year
    they turn 60). 0 % stays 0 %: the supplement tops up holiday pay the law
    requires, and a rate of 0 says the law does not cover this person at all.
    """
    norm = validate_feriepenger_rate(base_rate)
    if not earns_age_60_supplement(birth_date, year):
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
    """Accrue (or adjust down) feriepenger on signed ``basis``, clamping YTD >= 0.

    Monthly ``basis`` may be negative (for example on a 5-week June holiday
    settlement where the 30/26 vacation deduction exceeds monthly base salary).
    Only the cumulative YTD basis is clamped at ``>= 0`` so June's negative
    4/26 adjustment reverses prior accrual (including rolling back any 60+
    +2.3 % supplement below the 6G cap) and matches A07 feriepengegrunnlag.
    """
    norm_rate = validate_feriepenger_rate(rate)
    basis = check_payroll_decimal(basis)
    ytd_feriepenger_basis = check_payroll_decimal(ytd_feriepenger_basis)
    signed_basis = quantize_money(basis)
    prior_effective = max(ZERO, quantize_money(ytd_feriepenger_basis))
    new_effective = max(ZERO, quantize_money(ytd_feriepenger_basis + signed_basis))
    effective_delta = new_effective - prior_effective

    if effective_delta == ZERO or norm_rate == RATE_NONE:
        return FeriepengerAccrual(
            basis=signed_basis,
            rate=norm_rate,
            base_amount=ZERO,
            supplement_amount=ZERO,
            supplement_basis_used=ZERO,
            total_accrued=ZERO,
        )

    if norm_rate in (RATE_STATUTORY_60_PLUS, RATE_FIVE_WEEKS_60_PLUS):
        base_rate = norm_rate - RATE_AGE_60_SUPPLEMENT
        cap = six_g_cap(year)
        prior_supp_basis = min(prior_effective, cap)
        new_supp_basis = min(new_effective, cap)
        supplement_basis = new_supp_basis - prior_supp_basis
        base_amount = quantize_money(effective_delta * base_rate)
        supplement_amount = quantize_money(supplement_basis * RATE_AGE_60_SUPPLEMENT)
        return FeriepengerAccrual(
            basis=signed_basis,
            rate=norm_rate,
            base_amount=base_amount,
            supplement_amount=supplement_amount,
            supplement_basis_used=supplement_basis,
            total_accrued=base_amount + supplement_amount,
        )

    base_amount = quantize_money(effective_delta * norm_rate)
    return FeriepengerAccrual(
        basis=signed_basis,
        rate=norm_rate,
        base_amount=base_amount,
        supplement_amount=ZERO,
        supplement_basis_used=ZERO,
        total_accrued=base_amount,
    )
