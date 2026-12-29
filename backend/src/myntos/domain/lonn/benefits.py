"""Year-versioned Norwegian statutory rules for naturalytelser (benefits in kind) and trekk.

Pure calculation functions with zero database dependencies:

- **EKOM (elektronisk kommunikasjon, FSFIN § 5-12-20):** flat taxable benefit
  capped at **4 392 kr/year** (``366.00 kr/month``) in 2025-2027.
- **Firmabil (standardregelen, skatteloven § 5-13 / FSFIN § 5-13-1):**
  - **2025-2026 (bracket model):** **30 %** of list price as new up to the
    year's bracket (``362 300 kr`` in 2025, ``370 300 kr`` in 2026), plus
    **20 %** of the list price exceeding the bracket, divided by 12. For cars
    older than 3 years as of 1 January (``year - car_first_reg_year > 3``), the
    calculation basis is reduced to **75 %** of the list price as new
    (FSFIN § 5-13-5).
  - **2027+ (enacted two-part model, Prop. 1 LS 2026-2027, effective
    2027-01-01):** flat **20 %** of list price as new plus a fixed annual
    drivetrain cost surcharge (``16 200 kr`` elbil/hydrogen, ``22 400 kr``
    ladbar hybrid, ``28 100 kr`` diesel, ``39 700 kr`` bensin). The **75 %**
    older-car reduction applies **only** to the 20 % list-price component,
    **never** to the fixed annual drivetrain surcharge. Drivetrain is never
    guessed silently when omitted.
- **Year-versioning:** rates live in :data:`BENEFIT_RATES_BY_YEAR` rather than
  bare constants. Years outside the confirmed table fall back to the nearest
  confirmed year with ``provisional=True`` so callers (such as payroll runs)
  warn the user clearly rather than silently computing with stale limits.
- **NS 4102 accounting:**
  - Naturalytelser are non-cash taxable benefits: they increase withholding-tax
    basis and employer AGA basis, do NOT increase net cash payout, do NOT earn
    feriepenger, and are booked as a self-balancing pair ``Dr 52xx / Cr 5290``.
  - Employee deductions (``utleggstrekk``, ``bidragstrekk``, ``fagforening``,
    ``annet_trekk``) reduce net cash payout after tax and credit liability
    account ``2620`` (utleggstrekk/bidragstrekk) or ``2690`` (fagforening /
    annet trekk).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from types import MappingProxyType

from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._decimals import check_payroll_decimal
from myntos.domain.lonn.errors import InvalidPayrollDataError

FIRMABIL_FUEL_TYPES: frozenset[str] = frozenset({"elbil", "ladbar_hybrid", "diesel", "bensin"})

FIRMABIL_2027_LIST_PRICE_RATE = Decimal("0.20")
FIRMABIL_2027_DRIVETRAIN_SURCHARGES: Mapping[str, Decimal] = MappingProxyType(
    {
        "elbil": Decimal("16200.00"),
        "ladbar_hybrid": Decimal("22400.00"),
        "diesel": Decimal("28100.00"),
        "bensin": Decimal("39700.00"),
    }
)


@dataclass(frozen=True)
class BenefitRateTable:
    """Statutory Norwegian naturalytelse rates for one income year.

    Years ``<= 2026`` use ``firmabil_bracket`` (30 % up to bracket + 20 % above).
    Years ``>= 2027`` use ``firmabil_list_price_rate`` +
    ``firmabil_drivetrain_surcharges`` (two-part model).
    """

    year: int
    provisional: bool
    ekom_annual_cap: Decimal
    ekom_monthly_cap: Decimal
    firmabil_bracket: Decimal | None = None
    firmabil_list_price_rate: Decimal | None = None
    firmabil_drivetrain_surcharges: Mapping[str, Decimal] | None = None

    @property
    def uses_two_part_firmabil(self) -> bool:
        """Return whether this income year uses the 2027+ two-part firmabil model."""
        return (
            self.firmabil_list_price_rate is not None
            and self.firmabil_drivetrain_surcharges is not None
        )


BENEFIT_RATES_2025 = BenefitRateTable(
    year=2025,
    provisional=False,
    ekom_annual_cap=Decimal("4392.00"),
    ekom_monthly_cap=Decimal("366.00"),
    firmabil_bracket=Decimal("362300.00"),
)

BENEFIT_RATES_2026 = BenefitRateTable(
    year=2026,
    provisional=False,
    ekom_annual_cap=Decimal("4392.00"),
    ekom_monthly_cap=Decimal("366.00"),
    firmabil_bracket=Decimal("370300.00"),
)

BENEFIT_RATES_2027 = BenefitRateTable(
    year=2027,
    provisional=False,
    ekom_annual_cap=Decimal("4392.00"),
    ekom_monthly_cap=Decimal("366.00"),
    firmabil_bracket=None,
    firmabil_list_price_rate=FIRMABIL_2027_LIST_PRICE_RATE,
    firmabil_drivetrain_surcharges=FIRMABIL_2027_DRIVETRAIN_SURCHARGES,
)

BENEFIT_RATES_BY_YEAR: dict[int, BenefitRateTable] = {
    2025: BENEFIT_RATES_2025,
    2026: BENEFIT_RATES_2026,
    2027: BENEFIT_RATES_2027,
}

FIRST_CONFIRMED_BENEFIT_YEAR = min(BENEFIT_RATES_BY_YEAR)
LATEST_CONFIRMED_BENEFIT_YEAR = max(BENEFIT_RATES_BY_YEAR)

FIRMABIL_RATE_LOW = Decimal("0.30")
FIRMABIL_RATE_HIGH = Decimal("0.20")
FIRMABIL_OLDER_CAR_FACTOR = Decimal("0.75")
MONTHS_PER_YEAR = Decimal("12")


def benefit_rates_for_year(year: int) -> BenefitRateTable:
    """Return statutory naturalytelse rates for ``year``.

    Confirmed years return ``provisional=False``. Earlier or later years fall
    back to the nearest confirmed table with ``provisional=True`` so callers
    can warn the user instead of silently using stale rates.
    """
    exact = BENEFIT_RATES_BY_YEAR.get(year)
    if exact is not None:
        return exact
    if year < FIRST_CONFIRMED_BENEFIT_YEAR:
        return replace(
            BENEFIT_RATES_BY_YEAR[FIRST_CONFIRMED_BENEFIT_YEAR],
            year=year,
            provisional=True,
        )
    return replace(
        BENEFIT_RATES_BY_YEAR[LATEST_CONFIRMED_BENEFIT_YEAR],
        year=year,
        provisional=True,
    )


def normalize_car_fuel_type(car_fuel_type: str | None) -> str | None:
    """Validate and normalize an optional firmabil drivetrain code.

    Blank or ``None`` returns ``None``. Any non-empty value outside
    :data:`FIRMABIL_FUEL_TYPES` raises :class:`InvalidPayrollDataError`.
    """
    if car_fuel_type is None:
        return None
    cleaned = car_fuel_type.strip().lower()
    if not cleaned:
        return None
    if cleaned not in FIRMABIL_FUEL_TYPES:
        raise InvalidPayrollDataError(
            f"ugyldig drivlinje for firmabil «{car_fuel_type.strip()}». "
            "Velg elbil, ladbar_hybrid, diesel eller bensin."
        )
    return cleaned


# NS 4102 accounts for naturalytelser (52xx) and motkonto (5290).
BENEFIT_OFFSET_ACCOUNT = "5290"
BENEFIT_GL_ACCOUNTS: dict[str, str] = {
    "firmabil": "5200",
    "ekom": "5210",
    "forsikring": "5220",
    "fri_bolig": "5230",
    "annet": "5280",
}

# A-melding beskrivelse for naturalytelser (fordel="naturalytelse").
BENEFIT_AMELDING_CODES: dict[str, str] = {
    "ekom": "elektroniskKommunikasjon",
    "firmabil": "bil",
    "forsikring": "skattepliktigDelForsikringer",
    "fri_bolig": "bolig",
    "annet": "annet",
}

# NS 4102 liability accounts for employee garnishments & deductions.
DEDUCTION_GL_ACCOUNTS: dict[str, str] = {
    "utleggstrekk": "2620",
    "bidragstrekk": "2620",
    "fagforening": "2690",
    "annet_trekk": "2690",
}


def compute_ekom_monthly_value(
    requested_monthly: Decimal | None = None,
    *,
    year: int = 2026,
) -> Decimal:
    """Return monthly taxable EKOM benefit for ``year``, capped at the statutory limit."""
    cap = benefit_rates_for_year(year).ekom_monthly_cap
    if requested_monthly is None:
        return cap
    requested_monthly = check_payroll_decimal(
        requested_monthly,
        error_message="oppgi en gyldig skattepliktig verdi per måned i kroner",
    )
    if requested_monthly < ZERO:
        raise InvalidPayrollDataError("månedlig skattepliktig EKOM-verdi kan ikke være negativ")
    return min(quantize_money(requested_monthly), cap)


def _firmabil_annual_with_bracket(
    car_list_price: Decimal,
    *,
    car_first_reg_year: int | None,
    year: int,
    bracket: Decimal,
) -> Decimal:
    basis = quantize_money(car_list_price)
    if car_first_reg_year is not None and (year - car_first_reg_year) > 3:
        basis = quantize_money(basis * FIRMABIL_OLDER_CAR_FACTOR)

    low_part = min(basis, bracket)
    high_part = max(ZERO, basis - bracket)
    return quantize_money(low_part * FIRMABIL_RATE_LOW + high_part * FIRMABIL_RATE_HIGH)


def _firmabil_annual_two_part(
    car_list_price: Decimal,
    *,
    car_first_reg_year: int | None,
    year: int,
    list_price_rate: Decimal,
    surcharge: Decimal,
) -> Decimal:
    """Compute 2027+ annual firmabil benefit: 20 % of (possibly 75 %-reduced) price + surcharge.

    The 75 % older-car factor applies strictly to the list-price component,
    never to the fixed annual drivetrain surcharge.
    """
    price_basis = quantize_money(car_list_price)
    if car_first_reg_year is not None and (year - car_first_reg_year) > 3:
        price_basis = quantize_money(price_basis * FIRMABIL_OLDER_CAR_FACTOR)
    return quantize_money(price_basis * list_price_rate + surcharge)


def compute_firmabil_annual_value(
    car_list_price: Decimal,
    *,
    car_first_reg_year: int | None = None,
    car_fuel_type: str | None = None,
    year: int = 2026,
) -> Decimal:
    """Compute annual taxable company-car benefit for ``year``.

    - ``year <= 2026``: 30 % up to the year's bracket + 20 % above, with 75 %
      basis reduction for cars older than 3 years on 1 January
      (``year - car_first_reg_year > 3``, FSFIN § 5-13-5).
    - ``year >= 2027``: flat 20 % of list price (75 %-reduced if older than
      3 years on 1 January) plus fixed annual drivetrain surcharge (not
      reduced by 75 %). Requires ``car_fuel_type`` (never guessed).
    """
    car_list_price = check_payroll_decimal(
        car_list_price,
        error_message="oppgi en gyldig listepris for firmabil i kroner",
    )
    if car_list_price <= ZERO or quantize_money(car_list_price) <= ZERO:
        raise InvalidPayrollDataError("listepris for firmabil må være større enn 0 kr")
    if car_first_reg_year is not None and not 1950 <= car_first_reg_year <= 2100:
        raise InvalidPayrollDataError("ugyldig førstegangsregistreringsår for firmabil")
    fuel = normalize_car_fuel_type(car_fuel_type)

    rates = benefit_rates_for_year(year)
    if (
        rates.firmabil_list_price_rate is not None
        and rates.firmabil_drivetrain_surcharges is not None
    ):
        if fuel is None:
            raise InvalidPayrollDataError(
                "firmabil fra 2027 krever valg av drivlinje "
                "(elbil, ladbar_hybrid, diesel eller bensin)"
            )
        return _firmabil_annual_two_part(
            car_list_price,
            car_first_reg_year=car_first_reg_year,
            year=year,
            list_price_rate=rates.firmabil_list_price_rate,
            surcharge=rates.firmabil_drivetrain_surcharges[fuel],
        )

    if rates.firmabil_bracket is None:
        raise InvalidPayrollDataError(f"mangler firmabilsatser for {year}")
    return _firmabil_annual_with_bracket(
        car_list_price,
        car_first_reg_year=car_first_reg_year,
        year=year,
        bracket=rates.firmabil_bracket,
    )


def compute_firmabil_monthly_value(
    car_list_price: Decimal,
    *,
    car_first_reg_year: int | None = None,
    car_fuel_type: str | None = None,
    year: int = 2026,
) -> Decimal:
    """Compute monthly taxable company-car benefit for ``year`` (annual value / 12)."""
    annual = compute_firmabil_annual_value(
        car_list_price,
        car_first_reg_year=car_first_reg_year,
        car_fuel_type=car_fuel_type,
        year=year,
    )
    return quantize_money(annual / MONTHS_PER_YEAR)


def resolve_benefit_monthly_value(
    *,
    benefit_kind: str,
    monthly_taxable_value: Decimal | None,
    car_list_price: Decimal | None = None,
    car_first_reg_year: int | None = None,
    car_fuel_type: str | None = None,
    year: int = 2026,
) -> Decimal:
    """Resolve and validate ``monthly_taxable_value`` for any naturalytelse kind."""
    fuel = normalize_car_fuel_type(car_fuel_type)
    if benefit_kind == "ekom":
        return compute_ekom_monthly_value(monthly_taxable_value, year=year)
    if benefit_kind == "firmabil":
        if monthly_taxable_value is not None:
            monthly_taxable_value = check_payroll_decimal(
                monthly_taxable_value,
                error_message="oppgi en gyldig skattepliktig verdi per måned i kroner",
            )
            if monthly_taxable_value < ZERO:
                raise InvalidPayrollDataError("månedlig skattepliktig verdi kan ikke være negativ")
            return quantize_money(monthly_taxable_value)
        if car_list_price is None:
            raise InvalidPayrollDataError(
                "firmabil krever enten listepris eller månedlig skattepliktig verdi"
            )
        if benefit_rates_for_year(year).uses_two_part_firmabil and fuel is None:
            raise InvalidPayrollDataError(
                "firmabil fra 2027 krever valg av drivlinje "
                "(elbil, ladbar_hybrid, diesel eller bensin) "
                "eller en manuelt oppgitt månedlig skattepliktig verdi"
            )
        return compute_firmabil_monthly_value(
            car_list_price,
            car_first_reg_year=car_first_reg_year,
            car_fuel_type=fuel,
            year=year,
        )
    if monthly_taxable_value is None:
        raise InvalidPayrollDataError(
            "naturalytelse krever en ikke-negativ månedlig skattepliktig verdi"
        )
    monthly_taxable_value = check_payroll_decimal(
        monthly_taxable_value,
        error_message="oppgi en gyldig skattepliktig verdi per måned i kroner",
    )
    if monthly_taxable_value < ZERO:
        raise InvalidPayrollDataError(
            "naturalytelse krever en ikke-negativ månedlig skattepliktig verdi"
        )
    return quantize_money(monthly_taxable_value)


def is_statutory_firmabil_value(
    stored_monthly_value: Decimal,
    *,
    car_list_price: Decimal,
    car_first_reg_year: int | None,
    start_year: int,
    target_year: int,
    reference_year: int | None = None,
    car_fuel_type: str | None = None,
) -> bool:
    """Return whether ``stored_monthly_value`` matches the standard firmabil formula.

    Distinguishes auto-calculated cars (including pre-2027 bracket rows and
    2027+ two-part rows carried across income years) from explicit manual
    overrides such as > 40 000 km yrkeskjøring (75 % on a newer car / 56.25 %
    on an older car) or varebil klasse 2.
    """
    stored = quantize_money(stored_monthly_value)
    fuel = normalize_car_fuel_type(car_fuel_type)
    candidate_years = {start_year, target_year}
    if reference_year is not None:
        candidate_years.add(reference_year)

    known_brackets = {
        tbl.firmabil_bracket
        for tbl in BENEFIT_RATES_BY_YEAR.values()
        if tbl.firmabil_bracket is not None
    }
    for cand_year in candidate_years:
        for bracket in known_brackets:
            annual = _firmabil_annual_with_bracket(
                car_list_price,
                car_first_reg_year=car_first_reg_year,
                year=cand_year,
                bracket=bracket,
            )
            if quantize_money(annual / MONTHS_PER_YEAR) == stored:
                return True

    if fuel is not None:
        for cand_year in candidate_years:
            for tbl in BENEFIT_RATES_BY_YEAR.values():
                if (
                    tbl.firmabil_list_price_rate is None
                    or tbl.firmabil_drivetrain_surcharges is None
                ):
                    continue
                annual = _firmabil_annual_two_part(
                    car_list_price,
                    car_first_reg_year=car_first_reg_year,
                    year=cand_year,
                    list_price_rate=tbl.firmabil_list_price_rate,
                    surcharge=tbl.firmabil_drivetrain_surcharges[fuel],
                )
                if quantize_money(annual / MONTHS_PER_YEAR) == stored:
                    return True
    return False


@dataclass(frozen=True)
class ResolvedBenefitForYear:
    """Effective monthly taxable value for a benefit in a given payroll year."""

    monthly_taxable_value: Decimal
    provisional_rates: bool = False
    missing_car_fuel_type: bool = False


def resolve_benefit_for_year(
    *,
    benefit_kind: str,
    stored_monthly_value: Decimal,
    car_list_price: Decimal | None,
    car_first_reg_year: int | None,
    start_year: int,
    year: int,
    reference_year: int | None = None,
    car_fuel_type: str | None = None,
) -> ResolvedBenefitForYear:
    """Compute the effective monthly taxable value of a persisted benefit in ``year``.

    Standard-rule ``firmabil`` benefits with ``car_list_price`` are recomputed
    for ``year`` so the 75 % basis reduction (FSFIN § 5-13-5) activates
    automatically on 1 January of the year the car exceeds 3 years of age, and
    year-specific rules apply (2025-2026 brackets vs. 2027+ two-part model).
    When a pre-2027 standard-rule car without ``car_fuel_type`` is carried into
    ``year >= 2027``, the drivetrain is never guessed: the stored monthly value
    is kept and ``missing_car_fuel_type=True`` signals callers to warn clearly.
    Explicit manual overrides are preserved.
    """
    stored_monthly_value = check_payroll_decimal(
        stored_monthly_value,
        error_message="oppgi en gyldig skattepliktig verdi per måned i kroner",
    )
    if car_list_price is not None:
        car_list_price = check_payroll_decimal(
            car_list_price,
            error_message="oppgi en gyldig listepris for firmabil i kroner",
        )
    rates = benefit_rates_for_year(year)
    fuel = normalize_car_fuel_type(car_fuel_type)
    if benefit_kind == "firmabil" and car_list_price is not None:
        if is_statutory_firmabil_value(
            stored_monthly_value,
            car_list_price=car_list_price,
            car_first_reg_year=car_first_reg_year,
            start_year=start_year,
            target_year=year,
            reference_year=reference_year,
            car_fuel_type=fuel,
        ):
            if rates.uses_two_part_firmabil and fuel is None:
                return ResolvedBenefitForYear(
                    monthly_taxable_value=quantize_money(stored_monthly_value),
                    provisional_rates=False,
                    missing_car_fuel_type=True,
                )
            return ResolvedBenefitForYear(
                monthly_taxable_value=compute_firmabil_monthly_value(
                    car_list_price,
                    car_first_reg_year=car_first_reg_year,
                    car_fuel_type=fuel,
                    year=year,
                ),
                provisional_rates=rates.provisional,
                missing_car_fuel_type=False,
            )
        return ResolvedBenefitForYear(
            monthly_taxable_value=quantize_money(stored_monthly_value),
            provisional_rates=False,
            missing_car_fuel_type=False,
        )
    if benefit_kind == "ekom":
        known_caps = {tbl.ekom_monthly_cap for tbl in BENEFIT_RATES_BY_YEAR.values()}
        stored = quantize_money(stored_monthly_value)
        if stored in known_caps:
            return ResolvedBenefitForYear(
                monthly_taxable_value=rates.ekom_monthly_cap,
                provisional_rates=rates.provisional,
            )
        return ResolvedBenefitForYear(
            monthly_taxable_value=min(stored, rates.ekom_monthly_cap),
            provisional_rates=rates.provisional and stored >= rates.ekom_monthly_cap,
        )
    return ResolvedBenefitForYear(
        monthly_taxable_value=quantize_money(stored_monthly_value),
        provisional_rates=False,
    )


def benefit_gl_account(benefit_kind: str) -> str:
    """Return NS 4102 debit account (52xx) for ``benefit_kind``."""
    return BENEFIT_GL_ACCOUNTS.get(benefit_kind, "5280")


def deduction_gl_account(deduction_kind: str) -> str:
    """Return NS 4102 liability credit account (2620/2690) for ``deduction_kind``."""
    return DEDUCTION_GL_ACCOUNTS.get(deduction_kind, "2690")


def compute_deduction_amount(
    *,
    gross_salary: Decimal,
    monthly_amount: Decimal | None,
    percent_of_gross: Decimal | None,
    total_debt_amount: Decimal | None,
    deducted_so_far: Decimal,
) -> Decimal:
    """Compute one period's garnishment/deduction, capped at remaining debt balance."""
    gross_salary = check_payroll_decimal(gross_salary)
    deducted_so_far = check_payroll_decimal(
        deducted_so_far, error_message="oppgi et gyldig trukket beløp hittil i kroner"
    )
    if monthly_amount is not None:
        monthly_amount = check_payroll_decimal(
            monthly_amount, error_message="oppgi et gyldig månedlig trekkbeløp i kroner"
        )
        raw = quantize_money(monthly_amount)
    elif percent_of_gross is not None:
        percent_of_gross = check_payroll_decimal(
            percent_of_gross,
            error_message="oppgi en gyldig trekkprosent mellom 0 og 100",
            max_abs=Decimal("100"),
        )
        raw = quantize_money(max(ZERO, gross_salary) * percent_of_gross / Decimal("100"))
    else:
        return ZERO

    if raw <= ZERO:
        return ZERO
    if total_debt_amount is not None:
        total_debt_amount = check_payroll_decimal(
            total_debt_amount, error_message="oppgi et gyldig samlet gjeldsbeløp i kroner"
        )
        remaining = max(ZERO, quantize_money(total_debt_amount - deducted_so_far))
        return min(raw, remaining)
    return raw
