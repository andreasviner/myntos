"""Pure ``Decimal`` amortization schedule engine for Norwegian business loans.

Supports three standard repayment structures:

- ``annuitet`` (annuitetslån): fixed monthly payment ``M = P * r / (1 - (1+r)^-n)``
  excluding fee, where interest decreases and principal increases over time.
- ``serie`` (serielån): fixed monthly principal ``P / n`` plus declining interest
  on the remaining balance.
- ``avdragsfritt`` (interest-only / bullet): monthly interest (and optional fee)
  only until maturity, when the full remaining principal falls due.

Every monetary calculation stays in :class:`decimal.Decimal` (no floats), rounds
each period cleanly to 0.01 kr (``ROUND_HALF_UP``), and applies exact residual
adjustment on the final period so ``sum(row.principal) == principal_amount`` to
the exact øre and closing balance reaches ``0.00``.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, localcontext

from myntos.domain.laan.errors import InvalidLoanDataError
from myntos.domain.laan.models import RepaymentType

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
# Upper bound safely inside posting.MAX_DECIMAL_EXPONENT (10^15) even across
# 600-month 100 % schedules, preventing Decimal.quantize() InvalidOperation.
MAX_MONEY = Decimal("999999999999.99")
MIN_TERM_MONTHS = 1
MAX_TERM_MONTHS = 600
MAX_ANNUAL_RATE = Decimal("100.0000")


@dataclass(frozen=True)
class ScheduleRow:
    """One monthly instalment row in an amortization schedule."""

    period_no: int
    due_date: date
    opening_balance: Decimal
    principal: Decimal
    interest: Decimal
    fee: Decimal
    total_payment: Decimal
    closing_balance: Decimal


@dataclass(frozen=True)
class LoanSchedule:
    """Complete amortization schedule with exact totals."""

    repayment_type: RepaymentType
    principal_amount: Decimal
    annual_interest_rate: Decimal
    term_months: int
    monthly_fee: Decimal
    total_principal: Decimal
    total_interest: Decimal
    total_fees: Decimal
    total_payments: Decimal
    rows: list[ScheduleRow]


@dataclass(frozen=True)
class NextInstalmentSuggestion:
    """Pre-filled suggestion for the next due instalment, aware of actual balance."""

    period_no: int
    due_date: date
    opening_balance: Decimal
    principal: Decimal
    interest: Decimal
    fee: Decimal
    total_payment: Decimal
    closing_balance: Decimal


def add_months(base: date, months: int) -> date:
    """Advance ``base`` by ``months`` calendar months, clamping end-of-month dates."""
    total_months = base.year * 12 + (base.month - 1) + months
    year, zero_month = divmod(total_months, 12)
    month = zero_month + 1
    if not 1 <= year <= 9999:
        raise InvalidLoanDataError("forfallsdatoen må ha et firesifret årstall")
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _check_money(value: Decimal, *, label: str, allow_zero: bool = False) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidLoanDataError(f"{label} må være et gyldig desimaltall")
    exp = value.as_tuple().exponent
    if not isinstance(exp, int) or exp < -2:
        raise InvalidLoanDataError(f"{label} kan ikke ha mer enn to desimaler (øre)")
    if allow_zero:
        if value < ZERO:
            raise InvalidLoanDataError(f"{label} kan ikke være negativt")
    elif value <= ZERO:
        raise InvalidLoanDataError(f"{label} må være større enn null")
    if value == ZERO:
        return ZERO
    if value > MAX_MONEY:
        raise InvalidLoanDataError("beløpet er for stort")
    return value.quantize(ORE)


def check_rate(rate: Decimal) -> Decimal:
    if not isinstance(rate, Decimal) or not rate.is_finite():
        raise InvalidLoanDataError("årsrenten må være et gyldig desimaltall")
    exp = rate.as_tuple().exponent
    if not isinstance(exp, int) or exp < -4:
        raise InvalidLoanDataError("årsrenten kan ha høyst fire desimaler")
    if rate < Decimal("0") or rate > MAX_ANNUAL_RATE:
        raise InvalidLoanDataError("årsrenten må være mellom 0 % og 100 %")
    return rate.quantize(Decimal("0.0001"))


def _monthly_interest(balance: Decimal, annual_rate_percent: Decimal) -> Decimal:
    if balance <= ZERO or annual_rate_percent == Decimal("0"):
        return ZERO
    with localcontext() as ctx:
        ctx.prec = 28
        monthly_rate = annual_rate_percent / Decimal("1200")
        return (balance * monthly_rate).quantize(ORE, rounding=ROUND_HALF_UP)


def _annuity_payment(principal: Decimal, annual_rate_percent: Decimal, term_months: int) -> Decimal:
    """Fixed monthly principal + interest payment ``M = P * r / (1 - (1+r)^-n)``."""
    with localcontext() as ctx:
        ctx.prec = 28
        r = annual_rate_percent / Decimal("1200")
        factor = (Decimal(1) + r) ** term_months
        payment = (principal * r * factor) / (factor - Decimal(1))
        return payment.quantize(ORE, rounding=ROUND_HALF_UP)


def _equal_principal_base(principal: Decimal, term_months: int) -> Decimal:
    base = (principal / Decimal(term_months)).quantize(ORE, rounding=ROUND_HALF_UP)
    if term_months > 1 and base * (term_months - 1) > principal:
        # Tiny principals (e.g. 0.05 kr over 12 months) where ROUND_HALF_UP
        # would exhaust the principal before the final period.
        base = (principal / Decimal(term_months)).quantize(ORE, rounding=ROUND_DOWN)
    return base


def build_schedule(
    *,
    principal_amount: Decimal,
    annual_interest_rate: Decimal,
    term_months: int,
    repayment_type: RepaymentType,
    first_payment_date: date,
    monthly_fee: Decimal = ZERO,
) -> LoanSchedule:
    """Build a complete øre-exact amortization schedule for a loan."""
    if repayment_type is RepaymentType.FLEKSIBELT:
        raise InvalidLoanDataError("fleksible lån har ingen fast nedbetalingsplan")
    principal = _check_money(principal_amount, label="hovedstol", allow_zero=False)
    rate = check_rate(annual_interest_rate)
    fee = _check_money(monthly_fee, label="termingebyr", allow_zero=True)
    if not MIN_TERM_MONTHS <= term_months <= MAX_TERM_MONTHS:
        raise InvalidLoanDataError(
            f"løpetiden må være mellom {MIN_TERM_MONTHS} og {MAX_TERM_MONTHS} måneder"
        )

    fixed_annuity: Decimal | None = None
    equal_principal: Decimal | None = None
    if repayment_type is RepaymentType.ANNUITET:
        if rate > Decimal("0") and term_months > 1:
            fixed_annuity = _annuity_payment(principal, rate, term_months)
        else:
            equal_principal = _equal_principal_base(principal, term_months)
    elif repayment_type is RepaymentType.SERIE:
        equal_principal = _equal_principal_base(principal, term_months)

    remaining = principal
    rows: list[ScheduleRow] = []
    total_principal = ZERO
    total_interest = ZERO
    total_fees = ZERO

    for period_no in range(1, term_months + 1):
        due_date = add_months(first_payment_date, period_no - 1)
        opening = remaining
        interest = _monthly_interest(opening, rate)

        if period_no == term_months:
            # Final period absorbs any rounding residual so total principal
            # repaid equals principal_amount to the exact øre.
            principal_part = remaining
        elif repayment_type is RepaymentType.AVDRAGSFRITT:
            principal_part = ZERO
        elif fixed_annuity is not None:
            principal_part = fixed_annuity - interest
            if principal_part < ZERO:
                principal_part = ZERO
            elif principal_part > remaining:
                principal_part = remaining
        elif equal_principal is not None:
            principal_part = min(equal_principal, remaining)
        else:
            principal_part = remaining

        closing = remaining - principal_part
        total_payment = principal_part + interest + fee
        rows.append(
            ScheduleRow(
                period_no=period_no,
                due_date=due_date,
                opening_balance=opening,
                principal=principal_part,
                interest=interest,
                fee=fee,
                total_payment=total_payment,
                closing_balance=closing,
            )
        )
        total_principal += principal_part
        total_interest += interest
        total_fees += fee
        remaining = closing

    return LoanSchedule(
        repayment_type=repayment_type,
        principal_amount=principal,
        annual_interest_rate=rate,
        term_months=term_months,
        monthly_fee=fee,
        total_principal=total_principal,
        total_interest=total_interest,
        total_fees=total_fees,
        total_payments=total_principal + total_interest + total_fees,
        rows=rows,
    )


def next_due_instalment(
    schedule: LoanSchedule,
    *,
    remaining_principal: Decimal,
    posted_termin_count: int,
    last_event_date: date | None = None,
) -> NextInstalmentSuggestion | None:
    """Return the next suggested instalment, adjusted for actual remaining balance.

    Returns ``None`` when the loan has already been fully repaid.
    """
    remaining = remaining_principal.quantize(ORE)
    if remaining <= ZERO:
        return None

    next_index = posted_termin_count
    if next_index < len(schedule.rows):
        row = schedule.rows[next_index]
        if remaining == row.opening_balance:
            return NextInstalmentSuggestion(
                period_no=row.period_no,
                due_date=row.due_date,
                opening_balance=row.opening_balance,
                principal=row.principal,
                interest=row.interest,
                fee=row.fee,
                total_payment=row.total_payment,
                closing_balance=row.closing_balance,
            )
        # Balance drifted from plan (e.g. extra principal repayment or custom
        # instalment): recompute interest on live remaining balance and cap
        # principal so the suggestion never overpays past zero.
        interest = _monthly_interest(remaining, schedule.annual_interest_rate)
        is_last = next_index == len(schedule.rows) - 1
        principal_part = remaining if is_last else min(row.principal, remaining)
        closing = remaining - principal_part
        return NextInstalmentSuggestion(
            period_no=row.period_no,
            due_date=row.due_date,
            opening_balance=remaining,
            principal=principal_part,
            interest=interest,
            fee=schedule.monthly_fee,
            total_payment=principal_part + interest + schedule.monthly_fee,
            closing_balance=closing,
        )

    # All scheduled periods were posted, yet principal remains (due to earlier
    # smaller custom payments): suggest settling the residual balance.
    base_date = last_event_date or schedule.rows[-1].due_date
    due_date = add_months(base_date, 1)
    interest = _monthly_interest(remaining, schedule.annual_interest_rate)
    return NextInstalmentSuggestion(
        period_no=posted_termin_count + 1,
        due_date=due_date,
        opening_balance=remaining,
        principal=remaining,
        interest=interest,
        fee=schedule.monthly_fee,
        total_payment=remaining + interest + schedule.monthly_fee,
        closing_balance=ZERO,
    )
