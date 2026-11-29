"""Year-versioned Norwegian statutory travel and mileage rates.

Pure data and pure :class:`~decimal.Decimal` arithmetic: nothing here touches
the database, so every rate and calculation is inspectable and unit-testable
without a company.

**Verified 2026 Norwegian statutory rates:**

- **Kilometergodtgjørelse** (private car, including EV):
  - Skatteetaten tax-free (trekkfri): ``3.50 kr/km``
  - Statens reiseregulativ: ``5.30 kr/km`` (excess ``1.80 kr/km`` is taxable
    and subject to employer national insurance / AGA)
  - Tax-free supplements: passenger ``+1.00 kr/km`` per passenger,
    trailer/equipment ``+1.00 kr/km``, forest/construction road ``+1.00 kr/km``
- **Diett / kostgodtgjørelse & nattillegg (2026):**
  - Day trip 6 to 12 hours: tax-free ``200 kr``, Statens ``397 kr`` (excess ``197 kr``)
  - Day trip > 12 hours: tax-free ``400 kr``, Statens ``736 kr`` (excess ``336 kr``)
  - Overnight hotel (no meals): tax-free ``693 kr/døgn``, Statens ``1 012 kr/døgn``
    (excess ``319 kr``)
  - Overnight hybel without cooking / pensjonat / brakke: tax-free ``400 kr/døgn``
  - Overnight hybel with cooking or private: tax-free ``107 kr/døgn``
  - Long-haul truck driver (langtransport): tax-free ``400 kr/døgn``
  - Unsubstantiated overnight (ulegitimert nattillegg, domestic): ``452 kr/natt``
  - Meal deductions (måltidstrekk): ``-20 %`` breakfast, ``-30 %`` lunch,
    ``-50 %`` dinner on the applicable diett rate
- **ENK kjørebok:** ``3.50 kr/km`` (+ tax-free supplements), strictly capped at
  ``< 6 000 km/year`` cumulative business driving per car (reaching ``6 000 km``
  reclassifies the vehicle as a yrkesbil).

Rates are stored per year rather than as bare constants so future years can be
added without rewriting historical calculations. Years before
:data:`FIRST_RATE_YEAR` are refused rather than computed with unverified rates;
years after :data:`LATEST_CONFIRMED_YEAR` fall back to the latest confirmed
table and flag ``provisional=True``.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, replace
from decimal import Decimal

from myntos.domain.ledger.posting import ZERO, quantize_money
from myntos.domain.reise.errors import InvalidTravelClaimError, UnsupportedRateYearError

FIRST_RATE_YEAR = 2026
LATEST_CONFIRMED_YEAR = 2026
ENK_ANNUAL_KM_CAP = Decimal("6000.00")
ENK_APPROACHING_KM_THRESHOLD = Decimal("5000.00")


class RateScheme(enum.StrEnum):
    """Which statutory rate table governs the claim."""

    SKATTEETATEN_TREKKFRI = "skatteetaten_trekkfri"
    STATENS_SATS = "statens_sats"


class DiettType(enum.StrEnum):
    """Norwegian statutory subsistence allowance (diett) categories."""

    DAG_6_12 = "dag_6_12"
    DAG_OVER_12 = "dag_over_12"
    OVER_HOTELL = "over_hotell"
    OVER_HYBEL_UTEN_KOK = "over_hybel_uten_kok"
    OVER_HYBEL_MED_KOK = "over_hybel_med_kok"
    LANGTRANSPORT = "langtransport"


@dataclass(frozen=True)
class DiettRate:
    """Tax-free and Statens reiseregulativ rates for one diett category."""

    code: DiettType
    label: str
    tax_free: Decimal
    statens: Decimal

    @property
    def excess(self) -> Decimal:
        """Taxable / AGA-liable excess when paying Statens sats."""
        return self.statens - self.tax_free


@dataclass(frozen=True)
class TravelRateTable:
    """One year's complete Norwegian travel, diett, and mileage rates."""

    year: int
    provisional: bool
    km_tax_free: Decimal
    km_statens: Decimal
    km_passenger_supplement: Decimal
    km_trailer_supplement: Decimal
    km_off_road_supplement: Decimal
    enk_km_cap: Decimal
    diett: dict[DiettType, DiettRate]
    nattillegg_ulegitimert: Decimal
    meal_deduction_breakfast: Decimal
    meal_deduction_lunch: Decimal
    meal_deduction_dinner: Decimal

    @property
    def km_excess(self) -> Decimal:
        return self.km_statens - self.km_tax_free


@dataclass(frozen=True)
class AllowanceSplit:
    """Exact Decimal split of an allowance into total, tax-free, and taxable parts."""

    total: Decimal
    tax_free: Decimal
    taxable: Decimal


RATES_2026 = TravelRateTable(
    year=2026,
    provisional=False,
    km_tax_free=Decimal("3.50"),
    km_statens=Decimal("5.30"),
    km_passenger_supplement=Decimal("1.00"),
    km_trailer_supplement=Decimal("1.00"),
    km_off_road_supplement=Decimal("1.00"),
    enk_km_cap=ENK_ANNUAL_KM_CAP,
    diett={
        DiettType.DAG_6_12: DiettRate(
            code=DiettType.DAG_6_12,
            label="Dagsreise 6 til 12 timer",
            tax_free=Decimal("200.00"),
            statens=Decimal("397.00"),
        ),
        DiettType.DAG_OVER_12: DiettRate(
            code=DiettType.DAG_OVER_12,
            label="Dagsreise over 12 timer",
            tax_free=Decimal("400.00"),
            statens=Decimal("736.00"),
        ),
        DiettType.OVER_HOTELL: DiettRate(
            code=DiettType.OVER_HOTELL,
            label="Overnatting på hotell (uten måltider)",
            tax_free=Decimal("693.00"),
            statens=Decimal("1012.00"),
        ),
        DiettType.OVER_HYBEL_UTEN_KOK: DiettRate(
            code=DiettType.OVER_HYBEL_UTEN_KOK,
            label="Overnatting på hybel uten kokemulighet, pensjonat eller brakke",
            tax_free=Decimal("400.00"),
            statens=Decimal("400.00"),
        ),
        DiettType.OVER_HYBEL_MED_KOK: DiettRate(
            code=DiettType.OVER_HYBEL_MED_KOK,
            label="Overnatting på hybel med kokemulighet eller privat",
            tax_free=Decimal("107.00"),
            statens=Decimal("107.00"),
        ),
        DiettType.LANGTRANSPORT: DiettRate(
            code=DiettType.LANGTRANSPORT,
            label="Langtransportsjåfør",
            tax_free=Decimal("400.00"),
            statens=Decimal("400.00"),
        ),
    },
    nattillegg_ulegitimert=Decimal("452.00"),
    meal_deduction_breakfast=Decimal("0.20"),
    meal_deduction_lunch=Decimal("0.30"),
    meal_deduction_dinner=Decimal("0.50"),
)

RATES_BY_YEAR: dict[int, TravelRateTable] = {
    2026: RATES_2026,
}


def rates_for_year(year: int) -> TravelRateTable:
    """Return the statutory travel rate table for ``year``.

    Refuses years before :data:`FIRST_RATE_YEAR` because Myntos has not verified
    older tables. Future years past :data:`LATEST_CONFIRMED_YEAR` reuse the
    latest confirmed table with ``provisional=True`` so early planning is not
    blocked while clearly signalling that the upcoming year's rates are pending.
    """
    if year < FIRST_RATE_YEAR:
        raise UnsupportedRateYearError(
            f"Myntos har bekreftede reise- og kjøregodtgjørelsessatser fra og med "
            f"{FIRST_RATE_YEAR} (kan ikke beregne satser for {year})"
        )
    exact = RATES_BY_YEAR.get(year)
    if exact is not None:
        return exact
    return replace(RATES_BY_YEAR[LATEST_CONFIRMED_YEAR], year=year, provisional=True)


def calculate_kjoring(
    rates: TravelRateTable,
    *,
    km: Decimal,
    scheme: RateScheme,
    passengers: int = 0,
    trailer: bool = False,
    off_road: bool = False,
) -> AllowanceSplit:
    """Calculate mileage allowance and split it into tax-free and taxable amounts.

    Supplements (passengers, trailer/equipment, forest/construction road) are
    always tax-free. Under ``statens_sats``, only the excess above
    ``km_tax_free`` (1.80 kr/km in 2026) is taxable and AGA-liable.
    """
    if not isinstance(km, Decimal):
        raise InvalidTravelClaimError("kilometer må være et desimaltall")
    exponent = km.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidTravelClaimError("kilometer kan ha høyst to desimaler")
    if km <= ZERO:
        raise InvalidTravelClaimError("kilometer må være større enn null")
    if passengers < 0 or passengers > 20:
        raise InvalidTravelClaimError("antall passasjerer må være mellom 0 og 20")

    supplements_per_km = (
        rates.km_passenger_supplement * Decimal(passengers)
        + (rates.km_trailer_supplement if trailer else ZERO)
        + (rates.km_off_road_supplement if off_road else ZERO)
    )
    tax_free = quantize_money(km * (rates.km_tax_free + supplements_per_km))
    if scheme is RateScheme.SKATTEETATEN_TREKKFRI:
        return AllowanceSplit(total=tax_free, tax_free=tax_free, taxable=ZERO)

    total = quantize_money(km * (rates.km_statens + supplements_per_km))
    taxable = max(ZERO, total - tax_free)
    return AllowanceSplit(total=total, tax_free=tax_free, taxable=taxable)


def calculate_diett(
    rates: TravelRateTable,
    *,
    diett_type: DiettType,
    scheme: RateScheme,
    days: int = 1,
    breakfast_covered: bool = False,
    lunch_covered: bool = False,
    dinner_covered: bool = False,
) -> AllowanceSplit:
    """Calculate subsistence allowance (diett) after statutory meal deductions.

    Meal deductions (måltidstrekk) reduce the applicable daily rate by 20 % for
    breakfast, 30 % for lunch, and 50 % for dinner. When paying Statens sats,
    both the total rate and the tax-free limit are reduced by the same meal
    deduction fraction, and the difference is the taxable excess.
    """
    if days < 1 or days > 365:
        raise InvalidTravelClaimError("antall døgn/dager må være mellom 1 og 365")

    entry = rates.diett[diett_type]
    deduction = (
        (rates.meal_deduction_breakfast if breakfast_covered else ZERO)
        + (rates.meal_deduction_lunch if lunch_covered else ZERO)
        + (rates.meal_deduction_dinner if dinner_covered else ZERO)
    )
    remaining = Decimal("1.00") - deduction
    if remaining <= ZERO:
        raise InvalidTravelClaimError(
            "alle tre måltider er dekket (100 % måltidstrekk gir 0,00 kr i diett)"
        )

    day_tax_free = quantize_money(entry.tax_free * remaining)
    tax_free = day_tax_free * Decimal(days)
    if scheme is RateScheme.SKATTEETATEN_TREKKFRI:
        return AllowanceSplit(total=tax_free, tax_free=tax_free, taxable=ZERO)

    day_total = quantize_money(entry.statens * remaining)
    total = day_total * Decimal(days)
    taxable = max(ZERO, total - tax_free)
    return AllowanceSplit(total=total, tax_free=tax_free, taxable=taxable)


def calculate_nattillegg(
    rates: TravelRateTable,
    *,
    nights: int = 1,
) -> AllowanceSplit:
    """Calculate domestic unsubstantiated overnight allowance (ulegitimert nattillegg)."""
    if nights < 1 or nights > 365:
        raise InvalidTravelClaimError("antall netter må være mellom 1 og 365")
    total = quantize_money(rates.nattillegg_ulegitimert * Decimal(nights))
    return AllowanceSplit(total=total, tax_free=total, taxable=ZERO)
