"""Year-versioned Norwegian employer national insurance (arbeidsgiveravgift, AGA).

Implements the 2026 Stortinget AGA zone rates and payment deadlines:

- Zone rates (2026, generelle næringer):
  - Zone 1: 14.1 %
  - Zone 1a: 10.6 % up to 850 000 kr annual tax advantage (cumulative basis
    24 285 714.29 kr at the 3.5 percentage point difference), then 14.1 %
    above the threshold (EØS bagatellstøtte / fribeløp).
  - Zone 2: 10.6 %
  - Zone 3: 6.4 %
  - Zone 4: 5.1 %
  - Zone 4a: 7.9 %
  - Zone 5: 0.0 %
- Primary sector (``landbruk``: jordbruk, skogbruk, fiske):
  - Zone 1a is a flat 10.6 % with no fribeløp cap.
  - Zone 4a is 5.1 % instead of 7.9 %.
- Note: The temporary extra 5 % employer contribution on salaries over 850 000 kr
  (ekstra arbeidsgiveravgift) was abolished from 2025-01-01 and does not apply
  in 2026.

Payment deadlines (2026 «Fremtidens innkreving» reform, effective 2026-01-01):
- Forskuddstrekk: paid directly to Skatteetaten (account 7694 05 24802) at
  latest the first Norwegian business day after payday
  (``next_norwegian_business_day(payday + timedelta(days=1))``). Mandatory
  1950 skattetrekkskonto is abolished.
- AGA: paid bimonthly on 15 Jan, 15 Mar, 15 May, 15 Jul, 15 Sep, 15 Nov,
  shifted onto the next Norwegian business day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.holidays import next_norwegian_business_day
from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.lonn._decimals import check_payroll_decimal
from myntos.domain.lonn.errors import InvalidPayrollDataError

VALID_AGA_ZONES: tuple[str, ...] = ("1", "1a", "2", "3", "4", "4a", "5")
VALID_AGA_RULES: tuple[str, ...] = ("generelleNaeringer", "landbruk")

# Skatteetaten's unified payment account for forskuddstrekk and AGA from 2026.
SKATTEETATEN_PAYMENT_ACCOUNT = "76940524802"

# Annual tax-advantage cap (fribeløp) for zone 1a under generelleNaeringer.
ZONE_1A_FRIBELOP_KR = Decimal("850000.00")
ZONE_1A_RATE_DIFF = Decimal("0.035")
# 850 000 / 0.035 = 24 285 714.2857... -> 24 285 714.29 kr cumulative basis.
ZONE_1A_BASIS_CAP = (ZONE_1A_FRIBELOP_KR / ZONE_1A_RATE_DIFF).quantize(
    Decimal("0.01"), rounding=ROUND_HALF_UP
)

_RATES_2026_GENERAL: dict[str, Decimal] = {
    "1": Decimal("0.141"),
    "1a": Decimal("0.106"),
    "2": Decimal("0.106"),
    "3": Decimal("0.064"),
    "4": Decimal("0.051"),
    "4a": Decimal("0.079"),
    "5": Decimal("0.000"),
}

_RATES_2026_LANDBRUK: dict[str, Decimal] = {
    "1": Decimal("0.141"),
    "1a": Decimal("0.106"),
    "2": Decimal("0.106"),
    "3": Decimal("0.064"),
    "4": Decimal("0.051"),
    "4a": Decimal("0.051"),
    "5": Decimal("0.000"),
}

_RATES_BY_YEAR: dict[int, dict[str, dict[str, Decimal]]] = {
    2025: {
        "generelleNaeringer": _RATES_2026_GENERAL,
        "landbruk": _RATES_2026_LANDBRUK,
    },
    2026: {
        "generelleNaeringer": _RATES_2026_GENERAL,
        "landbruk": _RATES_2026_LANDBRUK,
    },
    # Stortinget 2027 budget agreement (regjeringen.no Skattesatser 2027):
    # zone rates and zone 1a 850 000 kr fribeløp are unchanged from 2026.
    2027: {
        "generelleNaeringer": _RATES_2026_GENERAL,
        "landbruk": _RATES_2026_LANDBRUK,
    },
}

SUPPORTED_AGA_YEARS: tuple[int, ...] = tuple(sorted(_RATES_BY_YEAR))


@dataclass(frozen=True)
class AgaCalculation:
    """Computed AGA breakdown for one basis amount."""

    zone: str
    beregningsregel: str
    basis: Decimal
    nominal_rate: Decimal
    high_rate: Decimal
    low_basis: Decimal
    high_basis: Decimal
    amount: Decimal
    fribelop_used: Decimal


def validate_aga_zone(zone: str) -> str:
    cleaned = zone.strip().lower()
    if cleaned not in VALID_AGA_ZONES:
        raise InvalidPayrollDataError(
            f"ugyldig arbeidsgiveravgiftssone «{zone}». Velg 1, 1a, 2, 3, 4, 4a eller 5."
        )
    return cleaned


def validate_aga_rule(rule: str) -> str:
    cleaned = rule.strip()
    if cleaned not in VALID_AGA_RULES:
        raise InvalidPayrollDataError(
            f"ugyldig beregningsregel «{rule}». Velg generelleNaeringer eller landbruk."
        )
    return cleaned


def aga_rate(
    zone: str,
    *,
    year: int = 2026,
    beregningsregel: str = "generelleNaeringer",
) -> Decimal:
    """Return the nominal AGA rate for ``zone``, ``year``, and ``beregningsregel``.

    Raises :class:`InvalidPayrollDataError` for unsupported years instead of
    silently reusing another year's rates.
    """
    z = validate_aga_zone(zone)
    rule = validate_aga_rule(beregningsregel)
    year_table = _RATES_BY_YEAR.get(year)
    if year_table is None:
        raise InvalidPayrollDataError(
            f"arbeidsgiveravgiftssatser for inntektsåret {year} er ikke lagt inn "
            f"(støttede år: {SUPPORTED_AGA_YEARS[0]}-{SUPPORTED_AGA_YEARS[-1]})."
        )
    return year_table[rule][z]


def compute_aga(
    basis: Decimal,
    *,
    zone: str,
    year: int = 2026,
    beregningsregel: str = "generelleNaeringer",
    ytd_zone_1a_basis: Decimal = ZERO,
) -> AgaCalculation:
    """Compute AGA on ``basis`` (which may be negative on June 5th-week adjustment).

    Handles zone 1a's 850 000 kr annual tax-advantage cap (24 285 714.29 kr
    cumulative basis) for ``generelleNaeringer`` by splitting any run that
    crosses the cap into a 10.6 % slice and a 14.1 % slice.
    """
    z = validate_aga_zone(zone)
    rule = validate_aga_rule(beregningsregel)
    basis = check_payroll_decimal(basis)
    ytd_zone_1a_basis = check_payroll_decimal(ytd_zone_1a_basis)
    low_rate = aga_rate(z, year=year, beregningsregel=rule)
    high_rate = aga_rate("1", year=year, beregningsregel=rule)

    if z == "1a" and rule == "generelleNaeringer":
        if basis > ZERO:
            remaining_cap = max(ZERO, ZONE_1A_BASIS_CAP - max(ZERO, ytd_zone_1a_basis))
            low_basis = min(basis, remaining_cap)
            high_basis = basis - low_basis
            amount = quantize_money(low_basis * low_rate + high_basis * high_rate)
            fribelop_used = quantize_money(low_basis * (high_rate - low_rate))
            return AgaCalculation(
                zone=z,
                beregningsregel=rule,
                basis=basis,
                nominal_rate=low_rate,
                high_rate=high_rate,
                low_basis=low_basis,
                high_basis=high_basis,
                amount=amount,
                fribelop_used=fribelop_used,
            )
        if basis < ZERO and ytd_zone_1a_basis > ZONE_1A_BASIS_CAP:
            # Reduce the 14.1 % tier above the fribeløp cap first so negative
            # adjustments credit back the exact rate originally paid.
            high_tier_used = ytd_zone_1a_basis - ZONE_1A_BASIS_CAP
            high_reduction = min(-basis, high_tier_used)
            high_basis = -high_reduction
            low_basis = basis - high_basis
            amount = quantize_money(low_basis * low_rate + high_basis * high_rate)
            fribelop_used = quantize_money(low_basis * (high_rate - low_rate))
            return AgaCalculation(
                zone=z,
                beregningsregel=rule,
                basis=basis,
                nominal_rate=low_rate,
                high_rate=high_rate,
                low_basis=low_basis,
                high_basis=high_basis,
                amount=amount,
                fribelop_used=fribelop_used,
            )

    amount = quantize_money(basis * low_rate)
    raw_fribelop = (
        quantize_money(basis * (high_rate - low_rate))
        if z == "1a" and rule == "generelleNaeringer"
        else ZERO
    )
    fribelop_used = ZERO if raw_fribelop == ZERO else raw_fribelop
    return AgaCalculation(
        zone=z,
        beregningsregel=rule,
        basis=basis,
        nominal_rate=low_rate,
        high_rate=high_rate,
        low_basis=basis,
        high_basis=ZERO,
        amount=amount,
        fribelop_used=fribelop_used,
    )


def forskuddstrekk_due_date(payday: date) -> date:
    """2026 direct payment deadline for forskuddstrekk: next Norwegian business day after payday."""
    if payday >= date(9999, 12, 31):
        raise InvalidPayrollDataError("oppgi en gyldig utbetalingsdato (ÅÅÅÅ-MM-DD)")
    return next_norwegian_business_day(payday + timedelta(days=1))


def bimonthly_aga_due_date(year: int, month: int) -> date:
    """Statutory bimonthly payment due date for AGA covering ``(year, month)``.

    Terms:
    - Jan-Feb (1-2) -> 15 March
    - Mar-Apr (3-4) -> 15 May
    - May-Jun (5-6) -> 15 July
    - Jul-Aug (7-8) -> 15 September
    - Sep-Oct (9-10) -> 15 November
    - Nov-Dec (11-12) -> 15 January of year + 1
    Shifted off weekends and Norwegian public holidays.
    """
    if isinstance(year, bool) or not 1 <= year <= 9998:
        raise InvalidPayrollDataError(f"ugyldig inntektsår: {year}")
    if isinstance(month, bool) or not 1 <= month <= 12:
        raise InvalidPayrollDataError(f"ugyldig måned: {month}")
    if month <= 2:
        raw = date(year, 3, 15)
    elif month <= 4:
        raw = date(year, 5, 15)
    elif month <= 6:
        raw = date(year, 7, 15)
    elif month <= 8:
        raw = date(year, 9, 15)
    elif month <= 10:
        raw = date(year, 11, 15)
    else:
        raw = date(year + 1, 1, 15)
    return next_norwegian_business_day(raw)
