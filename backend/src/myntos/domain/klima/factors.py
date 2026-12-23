"""Deterministic Norwegian spend-based & activity-based GHG emission factors.

Aligned with GHG Protocol Corporate Standard, Miljødirektoratet, NVE Norwegian
electricity mix (location-based), and EFRAG VSME Basic Module B3.

Spend-based factors are expressed in **kg CO2e per 1 000 NOK (excl. VAT)**
mapped to NS 4102 operating expense account ranges. Payroll (5000-5999) and
depreciation (6000-6099) carry zero spend-based emissions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from myntos.domain.klima.models import (
    ClimateActivityOverride,
    ClimateActivityUnit,
    ClimateScope,
)

ZERO = Decimal("0.00")
ORE = Decimal("0.01")
THOUSAND = Decimal("1000.00")


@dataclass(frozen=True)
class SpendFactorRule:
    account_from: int
    account_to: int
    scope: ClimateScope
    category: str
    category_label: str
    kg_co2e_per_1000_nok: Decimal
    source_note: str


@dataclass(frozen=True)
class ActivityFactorSpec:
    unit: ClimateActivityUnit
    label: str
    default_scope: ClimateScope
    default_category: str
    kg_co2e_per_unit: Decimal
    source_note: str


#: Deterministic NS 4102 expense account range -> Norwegian spend-based factor.
SPEND_FACTOR_RULES: tuple[SpendFactorRule, ...] = (
    SpendFactorRule(
        account_from=6300,
        account_to=6339,
        scope=ClimateScope.SCOPE_3,
        category="leie_lokaler",
        category_label="Leie av lokaler",
        kg_co2e_per_1000_nok=Decimal("16.00"),
        source_note="Næringsbygg forvaltning og drift (EXIOBASE/SSB)",
    ),
    SpendFactorRule(
        account_from=6340,
        account_to=6349,
        scope=ClimateScope.SCOPE_2,
        category="strom_og_energi",
        category_label="Strøm og oppvarming (norsk/nordisk miks)",
        kg_co2e_per_1000_nok=Decimal("18.00"),
        source_note="NVE lokasjonsbasert norsk/nordisk strømmiks",
    ),
    SpendFactorRule(
        account_from=6350,
        account_to=6399,
        scope=ClimateScope.SCOPE_3,
        category="lokaler_og_drift",
        category_label="Renhold og øvrige lokalkostnader",
        kg_co2e_per_1000_nok=Decimal("22.00"),
        source_note="Bygningsdrift og renhold (SSB)",
    ),
    SpendFactorRule(
        account_from=7000,
        account_to=7099,
        scope=ClimateScope.SCOPE_1,
        category="drivstoff_og_kjoretoy",
        category_label="Drivstoff og drift av egne kjøretøy",
        kg_co2e_per_1000_nok=Decimal("115.00"),
        source_note="Miljødirektoratet / DEFRA fossilt drivstoff Scope 1",
    ),
    SpendFactorRule(
        account_from=7100,
        account_to=7199,
        scope=ClimateScope.SCOPE_3,
        category="reiser_og_fly",
        category_label="Tjenestereiser, fly og diett",
        kg_co2e_per_1000_nok=Decimal("88.00"),
        source_note="DEFRA flyreiser og kollektiv/overnatting Scope 3",
    ),
    SpendFactorRule(
        account_from=4000,
        account_to=4999,
        scope=ClimateScope.SCOPE_3,
        category="varekjop_og_materialer",
        category_label="Varekjøp, råvarer og innsatsfaktorer",
        kg_co2e_per_1000_nok=Decimal("65.00"),
        source_note="EXIOBASE varekjøp og materialer Scope 3 kat. 1",
    ),
    SpendFactorRule(
        account_from=6100,
        account_to=6199,
        scope=ClimateScope.SCOPE_3,
        category="frakt_og_logistikk",
        category_label="Frakt, transport og logistikk",
        kg_co2e_per_1000_nok=Decimal("95.00"),
        source_note="DEFRA godstransport og logistikk Scope 3 kat. 4",
    ),
    SpendFactorRule(
        account_from=6400,
        account_to=6499,
        scope=ClimateScope.SCOPE_3,
        category="leie_maskiner_utstyr",
        category_label="Leie av maskiner, utstyr og biler",
        kg_co2e_per_1000_nok=Decimal("32.00"),
        source_note="EXIOBASE utleie og leasing Scope 3",
    ),
    SpendFactorRule(
        account_from=6500,
        account_to=6599,
        scope=ClimateScope.SCOPE_3,
        category="it_og_utstyr",
        category_label="IT-utstyr, verktøy og inventar",
        kg_co2e_per_1000_nok=Decimal("26.00"),
        source_note="EXIOBASE elektronikk og kontorutstyr Scope 3",
    ),
    SpendFactorRule(
        account_from=6600,
        account_to=6899,
        scope=ClimateScope.SCOPE_3,
        category="vedlikehold_og_kontor",
        category_label="Vedlikehold, kontorrekvisita og trykksaker",
        kg_co2e_per_1000_nok=Decimal("28.00"),
        source_note="EXIOBASE reparasjon og kontor Scope 3",
    ),
    SpendFactorRule(
        account_from=6900,
        account_to=6999,
        scope=ClimateScope.SCOPE_3,
        category="telekom_og_programvare",
        category_label="Telefon, internett og skytjenester",
        kg_co2e_per_1000_nok=Decimal("22.00"),
        source_note="EXIOBASE telekom og IKT-tjenester Scope 3",
    ),
    SpendFactorRule(
        account_from=7200,
        account_to=7299,
        scope=ClimateScope.SCOPE_3,
        category="provisjon_og_salg",
        category_label="Provisjoner og salgstjenester",
        kg_co2e_per_1000_nok=Decimal("15.00"),
        source_note="EXIOBASE forretningstjenester Scope 3",
    ),
    SpendFactorRule(
        account_from=7300,
        account_to=7399,
        scope=ClimateScope.SCOPE_3,
        category="markedsforing",
        category_label="Markedsføring, reklame og representasjon",
        kg_co2e_per_1000_nok=Decimal("19.00"),
        source_note="EXIOBASE markedsføring og media Scope 3",
    ),
    SpendFactorRule(
        account_from=7400,
        account_to=7999,
        scope=ClimateScope.SCOPE_3,
        category="konsulent_og_ovrige",
        category_label="Konsulenter, forsikring og øvrige tjenester",
        kg_co2e_per_1000_nok=Decimal("15.00"),
        source_note="EXIOBASE rådgivning og finanstjenester Scope 3",
    ),
)

#: Activity-based emission factors (kg CO2e per physical unit).
ACTIVITY_FACTORS: tuple[ActivityFactorSpec, ...] = (
    ActivityFactorSpec(
        unit=ClimateActivityUnit.KWH,
        label="Strømforbruk (kWh)",
        default_scope=ClimateScope.SCOPE_2,
        default_category="strom_aktivitet",
        kg_co2e_per_unit=Decimal("0.019"),
        source_note="NVE lokasjonsbasert norsk strømmiks (19 g CO2e/kWh)",
    ),
    ActivityFactorSpec(
        unit=ClimateActivityUnit.LITER_DIESEL,
        label="Diesel (liter)",
        default_scope=ClimateScope.SCOPE_1,
        default_category="drivstoff_diesel",
        kg_co2e_per_unit=Decimal("2.680"),
        source_note="Miljødirektoratet / DEFRA diesel (2,68 kg CO2e/liter)",
    ),
    ActivityFactorSpec(
        unit=ClimateActivityUnit.LITER_BENSIN,
        label="Bensin (liter)",
        default_scope=ClimateScope.SCOPE_1,
        default_category="drivstoff_bensin",
        kg_co2e_per_unit=Decimal("2.310"),
        source_note="Miljødirektoratet / DEFRA bensin (2,31 kg CO2e/liter)",
    ),
    ActivityFactorSpec(
        unit=ClimateActivityUnit.KM_BIL,
        label="Bil / tjenestekjøring (km)",
        default_scope=ClimateScope.SCOPE_3,
        default_category="bilkjoring",
        kg_co2e_per_unit=Decimal("0.170"),
        source_note="Gjennomsnittlig personbil (0,17 kg CO2e/km)",
    ),
    ActivityFactorSpec(
        unit=ClimateActivityUnit.KM_FLY,
        label="Flyreiser (personkilometer)",
        default_scope=ClimateScope.SCOPE_3,
        default_category="flyreiser",
        kg_co2e_per_unit=Decimal("0.185"),
        source_note="DEFRA kort-/mellomdistanse fly inkl. høyeffekt (0,185 kg CO2e/km)",
    ),
    ActivityFactorSpec(
        unit=ClimateActivityUnit.KG_CO2E,
        label="Direkte målt utslipp (kg CO2e)",
        default_scope=ClimateScope.SCOPE_3,
        default_category="direkte_maaling",
        kg_co2e_per_unit=Decimal("1.000"),
        source_note="Direkte leverandør- eller måledata i kg CO2e",
    ),
)

ACTIVITY_FACTORS_BY_UNIT: dict[str, ActivityFactorSpec] = {
    spec.unit.value: spec for spec in ACTIVITY_FACTORS
}

#: Spend-based ``(scope, category)`` replaced when a physical activity override
#: is recorded with the matching unit and scope (GHG Protocol / EFRAG VSME B3:
#: primary measured activity data supersedes spend-based ledger estimates so
#: emissions are never double-counted).
ACTIVITY_UNIT_REPLACES_SPEND: dict[str, tuple[str, str]] = {
    ClimateActivityUnit.KWH.value: (ClimateScope.SCOPE_2.value, "strom_og_energi"),
    ClimateActivityUnit.LITER_DIESEL.value: (
        ClimateScope.SCOPE_1.value,
        "drivstoff_og_kjoretoy",
    ),
    ClimateActivityUnit.LITER_BENSIN.value: (
        ClimateScope.SCOPE_1.value,
        "drivstoff_og_kjoretoy",
    ),
    ClimateActivityUnit.KM_FLY.value: (ClimateScope.SCOPE_3.value, "reiser_og_fly"),
}


def replaced_spend_keys(overrides: Sequence[ClimateActivityOverride]) -> set[tuple[str, str]]:
    """Return ``(scope, category)`` spend keys superseded by ``overrides``.

    Matches both explicit ``(scope, category)`` overrides and physical activity
    units with a canonical NS 4102 spend counterpart (kWh -> 6340-6349 power,
    diesel/petrol litres -> 7000-7099 fuel, flight km -> 7100-7199 travel).
    """
    replaced: set[tuple[str, str]] = set()
    for ov in overrides:
        replaced.add((ov.scope, ov.category))
        mapped = ACTIVITY_UNIT_REPLACES_SPEND.get(ov.activity_unit)
        if mapped is not None and ov.scope == mapped[0]:
            replaced.add(mapped)
    return replaced


def spend_rule_for_account(account_number: str) -> SpendFactorRule | None:
    """Resolve the spend-based GHG factor rule for an NS 4102 account number, or None."""
    cleaned = account_number.strip()
    digits = cleaned[:4]
    if not digits.isdigit():
        return None
    num = int(digits)
    for rule in SPEND_FACTOR_RULES:
        if rule.account_from <= num <= rule.account_to:
            return rule
    return None


def compute_spend_co2e_kg(spend_nok: Decimal, kg_per_1000_nok: Decimal) -> Decimal:
    """Compute kg CO2e from net NOK spend (positive spend only)."""
    if spend_nok <= ZERO:
        return ZERO
    return (spend_nok / THOUSAND * kg_per_1000_nok).quantize(ORE, rounding=ROUND_HALF_UP)


def compute_activity_co2e_kg(activity_amount: Decimal, activity_unit: str) -> Decimal:
    """Compute kg CO2e from physical activity quantity and unit."""
    spec = ACTIVITY_FACTORS_BY_UNIT[activity_unit]
    return (activity_amount * spec.kg_co2e_per_unit).quantize(ORE, rounding=ROUND_HALF_UP)
