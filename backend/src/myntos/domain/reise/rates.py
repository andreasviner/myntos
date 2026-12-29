"""Year-versioned Norwegian statutory travel and mileage rates.

Pure data and pure :class:`~decimal.Decimal` arithmetic: nothing here touches
the database, so every rate and calculation is inspectable and unit-testable
without a company.

**Verified 2026-2027 Norwegian statutory rates:**

- **Kilometergodtgjørelse** (private car, including EV):
  - Skatteetaten tax-free (trekkfri): ``3.50 kr/km`` (2026 & 2027)
  - Statens reiseregulativ: ``5.30 kr/km`` (2026, excess ``1.80 kr/km``) /
    ``5.71 kr/km`` (2027 per PM-2026-11, excess ``2.21 kr/km``; excess is
    taxable and subject to employer national insurance / AGA)
  - Tax-free supplements: passenger ``+1.00 kr/km`` per passenger,
    trailer/equipment ``+1.00 kr/km``, forest/construction road ``+1.00 kr/km``
- **Diett / kostgodtgjørelse & nattillegg (2026 → 2027, PM-2026-11):**
  - Day trip 6 to 12 hours: tax-free ``200 kr``, Statens ``397 kr`` (2026,
    excess ``197 kr``) / ``422 kr`` (2027, excess ``222 kr``)
  - Day trip > 12 hours: tax-free ``400 kr``, Statens ``736 kr`` (2026,
    excess ``336 kr``) / ``782 kr`` (2027, excess ``382 kr``)
  - Overnight hotel (no meals): tax-free ``693 kr/døgn`` (2026) / ``712 kr/døgn``
    (2027), Statens ``1 012 kr/døgn`` (2026, excess ``319 kr``) /
    ``1 080 kr/døgn`` (2027, excess ``368 kr``)
  - Overnight hybel without cooking / pensjonat / brakke: tax-free ``400 kr/døgn``
  - Overnight hybel with cooking or private: tax-free ``107 kr/døgn`` (2026) /
    ``110 kr/døgn`` (2027)
  - Long-haul truck driver (langtransport): tax-free ``400 kr/døgn``
  - Unsubstantiated overnight (ulegitimert nattillegg, domestic): ``452 kr/natt``
  - Foreign travel kompensasjonstillegg (§ 12, trips > 12h abroad): ``674 kr/døgn``
    (2026) / ``704 kr/døgn`` (2027 per PM-2026-10 effective 1 Jan 2027; country
    per-diem table remains provisional for 2027 until the full PM-2026-10
    appendix is imported)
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

from myntos.domain.ledger.posting import MAX_DECIMAL_EXPONENT, ZERO, quantize_money
from myntos.domain.reise.errors import InvalidTravelClaimError, UnsupportedRateYearError

FIRST_RATE_YEAR = 2026
LATEST_CONFIRMED_YEAR = 2027
# Statens utenlandsdietter are currently verified for 2026 only; later years fall
# back to the 2026 foreign table and must be flagged provisional=True.
LATEST_CONFIRMED_FOREIGN_YEAR = 2026
ENK_ANNUAL_KM_CAP = Decimal("6000.00")
ENK_APPROACHING_KM_THRESHOLD = Decimal("5000.00")
# Fits comfortably inside TravelClaimItem.km (Numeric(12, 2)) and ensures
# km * max_rate (with 20 passengers + supplements) never approaches Decimal overflow.
MAX_KM = Decimal("999999999.99")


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
    kompensasjonstillegg_utland: Decimal
    meal_deduction_breakfast: Decimal
    meal_deduction_lunch: Decimal
    meal_deduction_dinner: Decimal

    @property
    def km_excess(self) -> Decimal:
        return self.km_statens - self.km_tax_free

    @property
    def foreign_provisional(self) -> bool:
        """Whether Statens utenlandsdietter for ``self.year`` uses a fallback table."""
        return self.provisional or self.year not in FOREIGN_DIETT_BY_YEAR


@dataclass(frozen=True)
class ForeignDiettRate:
    """One 2026 Norwegian Statens utenlandsdiett destination rate (in NOK/døgn).

    For overnight hotel business travel abroad (``over_hotell``), Skatteetaten's
    tax-free rate equals Statens særavtale's published country/city rate
    (``daily_rate``). For day trips abroad (``dag_6_12`` / ``dag_over_12``) and
    lodging without cooking facilities (``over_hybel_uten_kok``), Skatteetaten's
    trekkfrie caps (``200 kr`` / ``400 kr``) remain fixed while Statens
    reiseregulativ pays up to the destination rate, creating a taxable/AGA
    excess when paying ``statens_sats``.
    """

    code: str
    country: str
    city: str | None
    label: str
    daily_rate: Decimal

    def rate_for_diett_type(
        self, diett_type: DiettType, domestic_rates: TravelRateTable
    ) -> tuple[Decimal, Decimal]:
        """Return ``(tax_free_per_day, statens_per_day)`` in NOK for ``diett_type``."""
        domestic = domestic_rates.diett[diett_type]
        if diett_type is DiettType.OVER_HOTELL:
            return self.daily_rate, self.daily_rate
        if diett_type is DiettType.DAG_6_12:
            two_thirds = quantize_money((self.daily_rate * Decimal("2")) / Decimal("3"))
            return domestic.tax_free, max(domestic.statens, two_thirds)
        if diett_type is DiettType.DAG_OVER_12:
            return domestic.tax_free, max(domestic.statens, self.daily_rate)
        if diett_type is DiettType.OVER_HYBEL_UTEN_KOK:
            return domestic.tax_free, max(domestic.statens, self.daily_rate)
        # OVER_HYBEL_MED_KOK and LANGTRANSPORT keep statutory fixed rates.
        return domestic.tax_free, domestic.statens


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
    kompensasjonstillegg_utland=Decimal("674.00"),
    meal_deduction_breakfast=Decimal("0.20"),
    meal_deduction_lunch=Decimal("0.30"),
    meal_deduction_dinner=Decimal("0.50"),
)

RATES_2027 = replace(
    RATES_2026,
    year=2027,
    provisional=False,
    km_statens=Decimal("5.71"),
    # PM-2026-10 (effective 1 Jan 2027) raises § 12 kompensasjonstillegg for
    # foreign travel > 12h to 704 kr/døgn; the country/city diett appendix is
    # still flagged provisional via foreign_provisional until imported.
    kompensasjonstillegg_utland=Decimal("704.00"),
    diett={
        **RATES_2026.diett,
        DiettType.DAG_6_12: DiettRate(
            code=DiettType.DAG_6_12,
            label="Dagsreise 6 til 12 timer",
            tax_free=Decimal("200.00"),
            statens=Decimal("422.00"),
        ),
        DiettType.DAG_OVER_12: DiettRate(
            code=DiettType.DAG_OVER_12,
            label="Dagsreise over 12 timer",
            tax_free=Decimal("400.00"),
            statens=Decimal("782.00"),
        ),
        DiettType.OVER_HOTELL: DiettRate(
            code=DiettType.OVER_HOTELL,
            label="Overnatting på hotell (uten måltider)",
            tax_free=Decimal("712.00"),
            statens=Decimal("1080.00"),
        ),
        DiettType.OVER_HYBEL_MED_KOK: DiettRate(
            code=DiettType.OVER_HYBEL_MED_KOK,
            label="Overnatting på hybel med kokemulighet eller privat",
            tax_free=Decimal("110.00"),
            statens=Decimal("110.00"),
        ),
    },
)

RATES_BY_YEAR: dict[int, TravelRateTable] = {
    2026: RATES_2026,
    2027: RATES_2027,
}

#: 2026 Norwegian Statens utenlandsdietter (særavtale for reiser utenlands, NOK/døgn).
#: Covers 60+ major international destinations plus fallback ``UTLAND_STANDARD``.
FOREIGN_DIETT_2026: tuple[ForeignDiettRate, ...] = (
    # Norden
    ForeignDiettRate(
        "SE_STOCKHOLM", "Sverige", "Stockholm", "Sverige - Stockholm", Decimal("972.00")
    ),
    ForeignDiettRate("SE", "Sverige", None, "Sverige (øvrige steder)", Decimal("885.00")),
    ForeignDiettRate(
        "DK_KOBENHAVN", "Danmark", "København", "Danmark - København", Decimal("1095.00")
    ),
    ForeignDiettRate("DK", "Danmark", None, "Danmark (øvrige steder)", Decimal("955.00")),
    ForeignDiettRate("FI_HELSINKI", "Finland", "Helsinki", "Finland - Helsinki", Decimal("985.00")),
    ForeignDiettRate("FI", "Finland", None, "Finland (øvrige steder)", Decimal("920.00")),
    ForeignDiettRate(
        "IS_REYKJAVIK", "Island", "Reykjavik", "Island - Reykjavik", Decimal("1210.00")
    ),
    ForeignDiettRate("IS", "Island", None, "Island (øvrige steder)", Decimal("1150.00")),
    # Vest- og Sentral-Europa
    ForeignDiettRate(
        "GB_LONDON", "Storbritannia", "London", "Storbritannia - London", Decimal("1120.00")
    ),
    ForeignDiettRate(
        "GB", "Storbritannia", None, "Storbritannia (øvrige steder)", Decimal("940.00")
    ),
    ForeignDiettRate("DE_BERLIN", "Tyskland", "Berlin", "Tyskland - Berlin", Decimal("910.00")),
    ForeignDiettRate("DE_MUNCHEN", "Tyskland", "München", "Tyskland - München", Decimal("970.00")),
    ForeignDiettRate("DE", "Tyskland", None, "Tyskland (øvrige steder)", Decimal("890.00")),
    ForeignDiettRate("FR_PARIS", "Frankrike", "Paris", "Frankrike - Paris", Decimal("1130.00")),
    ForeignDiettRate("FR", "Frankrike", None, "Frankrike (øvrige steder)", Decimal("940.00")),
    ForeignDiettRate("CH_ZURICH", "Sveits", "Zürich", "Sveits - Zürich", Decimal("1310.00")),
    ForeignDiettRate("CH_GENEVE", "Sveits", "Genève", "Sveits - Genève", Decimal("1310.00")),
    ForeignDiettRate("CH", "Sveits", None, "Sveits (øvrige steder)", Decimal("1190.00")),
    ForeignDiettRate(
        "NL_AMSTERDAM", "Nederland", "Amsterdam", "Nederland - Amsterdam", Decimal("990.00")
    ),
    ForeignDiettRate("NL", "Nederland", None, "Nederland (øvrige steder)", Decimal("920.00")),
    ForeignDiettRate("BE_BRUSSEL", "Belgia", "Brussel", "Belgia - Brussel", Decimal("975.00")),
    ForeignDiettRate("BE", "Belgia", None, "Belgia (øvrige steder)", Decimal("910.00")),
    ForeignDiettRate("LU_LUXEMBOURG", "Luxembourg", "Luxembourg", "Luxembourg", Decimal("1070.00")),
    ForeignDiettRate("IE_DUBLIN", "Irland", "Dublin", "Irland - Dublin", Decimal("1045.00")),
    ForeignDiettRate("IE", "Irland", None, "Irland (øvrige steder)", Decimal("950.00")),
    ForeignDiettRate("AT_WIEN", "Østerrike", "Wien", "Østerrike - Wien", Decimal("930.00")),
    ForeignDiettRate("AT", "Østerrike", None, "Østerrike (øvrige steder)", Decimal("880.00")),
    # Sør-Europa
    ForeignDiettRate("ES_MADRID", "Spania", "Madrid", "Spania - Madrid", Decimal("895.00")),
    ForeignDiettRate(
        "ES_BARCELONA", "Spania", "Barcelona", "Spania - Barcelona", Decimal("915.00")
    ),
    ForeignDiettRate("ES", "Spania", None, "Spania (øvrige steder)", Decimal("850.00")),
    ForeignDiettRate("IT_ROMA", "Italia", "Roma", "Italia - Roma", Decimal("920.00")),
    ForeignDiettRate("IT_MILANO", "Italia", "Milano", "Italia - Milano", Decimal("950.00")),
    ForeignDiettRate("IT", "Italia", None, "Italia (øvrige steder)", Decimal("865.00")),
    ForeignDiettRate("PT_LISBOA", "Portugal", "Lisboa", "Portugal - Lisboa", Decimal("825.00")),
    ForeignDiettRate("PT", "Portugal", None, "Portugal (øvrige steder)", Decimal("780.00")),
    ForeignDiettRate("GR_ATHEN", "Hellas", "Athen", "Hellas - Athen", Decimal("780.00")),
    ForeignDiettRate("HR_ZAGREB", "Kroatia", "Zagreb", "Kroatia - Zagreb", Decimal("740.00")),
    ForeignDiettRate("TR_ISTANBUL", "Tyrkia", "Istanbul", "Tyrkia - Istanbul", Decimal("760.00")),
    # Øst- og Baltikum-Europa
    ForeignDiettRate("PL_WARSZAWA", "Polen", "Warszawa", "Polen - Warszawa", Decimal("735.00")),
    ForeignDiettRate("PL", "Polen", None, "Polen (øvrige steder)", Decimal("695.00")),
    ForeignDiettRate("CZ_PRAHA", "Tsjekkia", "Praha", "Tsjekkia - Praha", Decimal("760.00")),
    ForeignDiettRate("HU_BUDAPEST", "Ungarn", "Budapest", "Ungarn - Budapest", Decimal("715.00")),
    ForeignDiettRate("EE_TALLINN", "Estland", "Tallinn", "Estland - Tallinn", Decimal("775.00")),
    ForeignDiettRate("LV_RIGA", "Latvia", "Riga", "Latvia - Riga", Decimal("745.00")),
    ForeignDiettRate("LT_VILNIUS", "Litauen", "Vilnius", "Litauen - Vilnius", Decimal("730.00")),
    ForeignDiettRate(
        "SK_BRATISLAVA", "Slovakia", "Bratislava", "Slovakia - Bratislava", Decimal("735.00")
    ),
    ForeignDiettRate(
        "SI_LJUBLJANA", "Slovenia", "Ljubljana", "Slovenia - Ljubljana", Decimal("765.00")
    ),
    ForeignDiettRate(
        "RO_BUCURESTI", "Romania", "Bucuresti", "Romania - Bucuresti", Decimal("710.00")
    ),
    ForeignDiettRate("BG_SOFIA", "Bulgaria", "Sofia", "Bulgaria - Sofia", Decimal("675.00")),
    # Nord-Amerika
    ForeignDiettRate("US_NEW_YORK", "USA", "New York", "USA - New York", Decimal("1280.00")),
    ForeignDiettRate(
        "US_SAN_FRANCISCO", "USA", "San Francisco", "USA - San Francisco", Decimal("1220.00")
    ),
    ForeignDiettRate(
        "US_WASHINGTON", "USA", "Washington D.C.", "USA - Washington D.C.", Decimal("1180.00")
    ),
    ForeignDiettRate("US", "USA", None, "USA (øvrige steder)", Decimal("1050.00")),
    ForeignDiettRate("CA_TORONTO", "Canada", "Toronto", "Canada - Toronto", Decimal("965.00")),
    ForeignDiettRate("CA", "Canada", None, "Canada (øvrige steder)", Decimal("910.00")),
    # Asia, Midtøsten, Oseania, Afrika, Sør-Amerika
    ForeignDiettRate("JP_TOKYO", "Japan", "Tokyo", "Japan - Tokyo", Decimal("930.00")),
    ForeignDiettRate("JP", "Japan", None, "Japan (øvrige steder)", Decimal("870.00")),
    ForeignDiettRate("SG_SINGAPORE", "Singapore", "Singapore", "Singapore", Decimal("1090.00")),
    ForeignDiettRate("AU_SYDNEY", "Australia", "Sydney", "Australia - Sydney", Decimal("980.00")),
    ForeignDiettRate("AU", "Australia", None, "Australia (øvrige steder)", Decimal("920.00")),
    ForeignDiettRate(
        "NZ_AUCKLAND", "New Zealand", "Auckland", "New Zealand - Auckland", Decimal("890.00")
    ),
    ForeignDiettRate("KR_SEOUL", "Sør-Korea", "Seoul", "Sør-Korea - Seoul", Decimal("920.00")),
    ForeignDiettRate("HK_HONG_KONG", "Hong Kong", "Hong Kong", "Hong Kong", Decimal("1085.00")),
    ForeignDiettRate(
        "AE_DUBAI", "De forente arabiske emirater", "Dubai", "UAE - Dubai", Decimal("1095.00")
    ),
    ForeignDiettRate("CN_BEIJING", "Kina", "Beijing", "Kina - Beijing", Decimal("860.00")),
    ForeignDiettRate("CN_SHANGHAI", "Kina", "Shanghai", "Kina - Shanghai", Decimal("890.00")),
    ForeignDiettRate("IN_NEW_DELHI", "India", "New Delhi", "India - New Delhi", Decimal("665.00")),
    ForeignDiettRate("TH_BANGKOK", "Thailand", "Bangkok", "Thailand - Bangkok", Decimal("695.00")),
    ForeignDiettRate(
        "MY_KUALA_LUMPUR", "Malaysia", "Kuala Lumpur", "Malaysia - Kuala Lumpur", Decimal("655.00")
    ),
    ForeignDiettRate(
        "BR_SAO_PAULO", "Brasil", "São Paulo", "Brasil - São Paulo", Decimal("745.00")
    ),
    ForeignDiettRate(
        "MX_MEXICO_CITY", "Mexico", "Mexico City", "Mexico - Mexico City", Decimal("780.00")
    ),
    ForeignDiettRate(
        "ZA_CAPE_TOWN", "Sør-Afrika", "Cape Town", "Sør-Afrika - Cape Town", Decimal("640.00")
    ),
    # Fallback for any unlisted country
    ForeignDiettRate(
        "UTLAND_STANDARD",
        "Øvrige land",
        None,
        "Utland - standardsats (øvrige land)",
        Decimal("680.00"),
    ),
)

FOREIGN_DIETT_BY_YEAR: dict[int, tuple[ForeignDiettRate, ...]] = {
    2026: FOREIGN_DIETT_2026,
}

FOREIGN_DIETT_BY_CODE: dict[str, ForeignDiettRate] = {
    entry.code: entry for entry in FOREIGN_DIETT_2026
}


def foreign_diett_rate(code: str, *, year: int | None = None) -> ForeignDiettRate:
    """Resolve one foreign per-diem destination code or raise ``InvalidTravelClaimError``."""
    cleaned = code.strip().upper()
    if year is not None and year in FOREIGN_DIETT_BY_YEAR:
        entries = FOREIGN_DIETT_BY_YEAR[year]
        entry = next((item for item in entries if item.code == cleaned), None)
    else:
        entry = FOREIGN_DIETT_BY_CODE.get(cleaned)
    if entry is None:
        raise InvalidTravelClaimError(
            f"ukjent utenlandsdestinasjon «{code}». Bruk en gyldig kode fra "
            "GET /reise/utenlandsdietter (for eksempel SE_STOCKHOLM, GB_LONDON eller "
            "UTLAND_STANDARD)"
        )
    return entry


def list_foreign_diett_rates(
    year: int, *, search: str | None = None
) -> tuple[TravelRateTable, list[ForeignDiettRate]]:
    """Return the rate table for ``year`` and matching foreign per-diem entries.

    Foreign per-diem rates are versioned independently from domestic rates
    (:data:`LATEST_CONFIRMED_FOREIGN_YEAR`). When ``year`` has no confirmed
    foreign table yet (for example 2027 using 2026 utenlandsdietter), the
    returned :class:`TravelRateTable` always carries ``provisional=True`` so
    callers never present fallback foreign rates as confirmed.
    """
    table = rates_for_year(year)
    if year not in FOREIGN_DIETT_BY_YEAR and not table.provisional:
        table = replace(table, provisional=True)
    source = FOREIGN_DIETT_BY_YEAR.get(year, FOREIGN_DIETT_BY_YEAR[LATEST_CONFIRMED_FOREIGN_YEAR])
    query = (search or "").strip().casefold()
    if not query:
        return table, list(source)
    matched = [
        entry
        for entry in source
        if query in entry.code.casefold()
        or query in entry.country.casefold()
        or (entry.city is not None and query in entry.city.casefold())
        or query in entry.label.casefold()
    ]
    return table, matched


def rates_for_year(year: int) -> TravelRateTable:
    """Return the statutory travel rate table for ``year``.

    Refuses years before :data:`FIRST_RATE_YEAR` because Myntos has not verified
    older tables. Future years past :data:`LATEST_CONFIRMED_YEAR` reuse the
    latest confirmed table with ``provisional=True`` so early planning is not
    blocked while clearly signalling that the upcoming year's rates are pending.
    """
    if isinstance(year, bool) or year < FIRST_RATE_YEAR or year > 9999:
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
    ``km_tax_free`` (1.80 kr/km in 2026, 2.21 kr/km in 2027) is taxable and
    AGA-liable.
    """
    if not isinstance(km, Decimal) or not km.is_finite():
        raise InvalidTravelClaimError("kilometer må være et desimaltall")
    exponent = km.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise InvalidTravelClaimError("kilometer kan ha høyst to desimaler")
    if km <= ZERO:
        raise InvalidTravelClaimError("kilometer må være større enn null")
    if abs(km.adjusted()) > MAX_DECIMAL_EXPONENT or km > MAX_KM:
        raise InvalidTravelClaimError("kilometer er utenfor gyldig område")
    if isinstance(passengers, bool) or passengers < 0 or passengers > 20:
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
    country_code: str | None = None,
) -> AllowanceSplit:
    """Calculate domestic or foreign subsistence allowance (diett) after meal deductions.

    Meal deductions (måltidstrekk) reduce the applicable daily rate by 20 % for
    breakfast, 30 % for lunch, and 50 % for dinner. When ``country_code`` is
    provided, Statens utenlandsdietter (2026) determines the daily NOK rate for
    that destination; otherwise domestic Norwegian rates apply. When paying
    Statens sats, both the total rate and the tax-free limit are reduced by the
    same meal deduction fraction, and the difference is the taxable excess.
    """
    if isinstance(days, bool) or days < 1 or days > 365:
        raise InvalidTravelClaimError("antall døgn/dager må være mellom 1 og 365")

    if country_code is not None and country_code.strip():
        foreign_entry = foreign_diett_rate(country_code, year=rates.year)
        base_tax_free, base_statens = foreign_entry.rate_for_diett_type(diett_type, rates)
    else:
        entry = rates.diett[diett_type]
        base_tax_free = entry.tax_free
        base_statens = entry.statens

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

    day_tax_free = quantize_money(base_tax_free * remaining)
    tax_free = day_tax_free * Decimal(days)
    if scheme is RateScheme.SKATTEETATEN_TREKKFRI:
        return AllowanceSplit(total=tax_free, tax_free=tax_free, taxable=ZERO)

    day_total = quantize_money(base_statens * remaining)
    total = day_total * Decimal(days)
    taxable = max(ZERO, total - tax_free)
    return AllowanceSplit(total=total, tax_free=tax_free, taxable=taxable)


def calculate_nattillegg(
    rates: TravelRateTable,
    *,
    nights: int = 1,
) -> AllowanceSplit:
    """Calculate domestic unsubstantiated overnight allowance (ulegitimert nattillegg)."""
    if isinstance(nights, bool) or nights < 1 or nights > 365:
        raise InvalidTravelClaimError("antall netter må være mellom 1 og 365")
    total = quantize_money(rates.nattillegg_ulegitimert * Decimal(nights))
    return AllowanceSplit(total=total, tax_free=total, taxable=ZERO)
