"""Shared constants, pure helpers, and view/input dataclasses for budgets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from myntos.core.clock import oslo_today
from myntos.domain.analyse.charts import Chart
from myntos.domain.budsjett.errors import InvalidBudgetError
from myntos.domain.budsjett.models import DEFAULT_SCENARIO, BudgetKind
from myntos.domain.ledger.models import AccountType

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_PCT = Decimal("0.1")
_HUNDRED = Decimal("100")
_TWELVE = Decimal("12")

MAX_SCENARIO_LEN = 64
MAX_BUDGET_AMOUNT = Decimal("999999999999.99")

#: Groups excluded from operating/liquidity budgets (after result before tax).
_AFTER_THE_RESULT = frozenset({"skattekostnad", "disponering"})

#: Canonical NS 4102 P&L group order, labels, side, and default representative
#: account numbers when a caller submits a budget line by group key alone.
PL_GROUPS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("salgsinntekter", "Salgsinntekter", "inntekt", ("3000", "3100", "3200")),
    ("andre_driftsinntekter", "Andre driftsinntekter", "inntekt", ("3900", "3400", "3600")),
    ("varekostnad", "Varekostnad", "kostnad", ("4000", "4300", "4500")),
    ("lonnskostnad", "Lønnskostnad", "kostnad", ("5000", "5400", "5900")),
    ("avskrivninger", "Avskrivninger", "kostnad", ("6000", "6010")),
    ("andre_driftskostnader", "Andre driftskostnader", "kostnad", ("6800", "6300", "6900", "7700")),
    ("finansinntekter", "Finansinntekter", "inntekt", ("8050", "8060", "8000")),
    ("finanskostnader", "Finanskostnader", "kostnad", ("8150", "8160", "8100")),
)

#: Canonical NS 4102 balance-sheet groups used by ``balanse`` and ``likviditet`` budgets.
BALANCE_GROUPS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("immaterielle_eiendeler", "Immaterielle eiendeler", "eiendel", ("1070", "1010", "1000")),
    ("varige_driftsmidler", "Varige driftsmidler", "eiendel", ("1250", "1200", "1100")),
    ("finansielle_anleggsmidler", "Finansielle anleggsmidler", "eiendel", ("1355", "1350", "1300")),
    ("varer", "Varer", "eiendel", ("1400", "1460")),
    ("fordringer", "Fordringer", "eiendel", ("1500", "1570", "1580")),
    ("investeringer", "Investeringer", "eiendel", ("1800",)),
    ("bankinnskudd", "Bankinnskudd og kontanter", "eiendel", ("1920", "1900")),
    ("andre_eiendeler", "Andre eiendeler", "eiendel", ("1700",)),
    ("egenkapital", "Egenkapital", "gjeld_ek", ("2050", "2000", "2060")),
    ("avsetninger", "Avsetning for forpliktelser", "gjeld_ek", ("2120",)),
    ("annen_langsiktig_gjeld", "Annen langsiktig gjeld", "gjeld_ek", ("2220", "2240", "2290")),
    (
        "kortsiktig_gjeld",
        "Kortsiktig gjeld",
        "gjeld_ek",
        ("2400", "2385", "2740", "2600", "2500", "2910"),
    ),
)

ALL_GROUPS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = PL_GROUPS + BALANCE_GROUPS

_GROUP_META: dict[str, tuple[str, str, tuple[str, ...]]] = {
    key: (label, side, preferred) for key, label, side, preferred in ALL_GROUPS
}
_GROUP_ORDER: dict[str, int] = {key: idx for idx, (key, _, _, _) in enumerate(ALL_GROUPS)}

MIN_ADJUSTMENT_PERCENT = Decimal("-100")
MAX_ADJUSTMENT_PERCENT = Decimal("1000")


def groups_for_kind(
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
) -> tuple[tuple[str, str, str, tuple[str, ...]], ...]:
    """Return canonical NS 4102 groups available for ``budget_kind``."""
    if budget_kind is BudgetKind.BALANSE:
        return BALANCE_GROUPS
    if budget_kind is BudgetKind.LIKVIDITET:
        return ALL_GROUPS
    return PL_GROUPS


today_in_norway = oslo_today


def _money(value: Decimal) -> Decimal:
    return value.quantize(_ORE, rounding=ROUND_HALF_UP)


def _require_year(year: int) -> None:
    if not (2000 <= year <= 2100):
        raise InvalidBudgetError(f"ugyldig regnskapsår: {year}")


def clean_scenario(scenario: str | None) -> str:
    """Validate and normalize a budget scenario name (default ``Hovedbudsjett``)."""
    raw = scenario or ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise InvalidBudgetError("scenarionavn kan ikke inneholde linjeskift eller kontrolltegn")
    cleaned = " ".join(raw.split()) or DEFAULT_SCENARIO
    if len(cleaned) > MAX_SCENARIO_LEN:
        raise InvalidBudgetError(f"scenarionavn kan være høyst {MAX_SCENARIO_LEN} tegn")
    if ":" in cleaned:
        raise InvalidBudgetError("scenarionavn kan ikke inneholde tegnet ':'")
    return cleaned


def _require_finite(value: Decimal, field_name: str) -> Decimal:
    if not value.is_finite() or abs(value) > MAX_BUDGET_AMOUNT:
        raise InvalidBudgetError(f"{field_name} må være et gyldig tall innenfor tillatt område")
    return value


def split_annual_amount(annual: Decimal) -> list[Decimal]:
    """Split an annual amount evenly across 12 months with exact øre remainder in December."""
    total = _money(_require_finite(annual, "arsbelop"))
    monthly = (total / _TWELVE).quantize(_ORE, rounding=ROUND_HALF_UP)
    december = _money(total - monthly * 11)
    return [monthly] * 11 + [december]


def _side_for_type(account_type: AccountType) -> str:
    if account_type is AccountType.INNTEKT:
        return "inntekt"
    if account_type is AccountType.KOSTNAD:
        return "kostnad"
    if account_type is AccountType.EIENDEL:
        return "eiendel"
    return "gjeld_ek"


def _fallback_account_type(acc_no: str) -> AccountType:
    if acc_no.startswith("1"):
        return AccountType.EIENDEL
    if acc_no.startswith("20"):
        return AccountType.EGENKAPITAL
    if acc_no.startswith("2"):
        return AccountType.GJELD
    if acc_no.startswith(("3", "80")):
        return AccountType.INNTEKT
    return AccountType.KOSTNAD


def _is_positive_bucket(kind: BudgetKind, side: str, group_key: str) -> bool:
    """Whether a line rolls up into the ``inntekter`` (positive/inflow/assets) bucket."""
    if kind is BudgetKind.RESULTAT:
        return side == "inntekt"
    if kind is BudgetKind.BALANSE:
        return side == "eiendel"
    # LIKVIDITET: operating/finance income, liability/equity inflows, and bank movements
    # count as positive inflows; operating costs and non-cash asset tie-ups count as outflows.
    return side in ("inntekt", "gjeld_ek") or (side == "eiendel" and group_key == "bankinnskudd")


def _is_cost_side_variance(kind: BudgetKind, side: str, group_key: str) -> bool:
    """Whether lower actual than budget is favorable (``gunstig=True``)."""
    if kind is BudgetKind.RESULTAT:
        return side == "kostnad"
    if kind is BudgetKind.BALANSE:
        # For liabilities, lower debt than budgeted is favorable; for assets and equity, higher.
        return side == "gjeld_ek" and group_key != "egenkapital"
    return not _is_positive_bucket(kind, side, group_key)


def _signed_ledger_amount(account_type: AccountType, debit: Decimal, credit: Decimal) -> Decimal:
    if account_type in (AccountType.INNTEKT, AccountType.EGENKAPITAL, AccountType.GJELD):
        return credit - debit
    return debit - credit


# --- Views --------------------------------------------------------------------------


@dataclass(frozen=True)
class EligibleAccount:
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    is_active: bool


@dataclass(frozen=True)
class DimensionOption:
    id: int
    dimension_code: str
    dimension_name: str
    value: str
    description: str
    label: str
    is_active: bool


@dataclass(frozen=True)
class BudgetSummaryItem:
    id: int
    year: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
    name: str
    notes: str | None
    inntekter: Decimal
    kostnader: Decimal
    resultat: Decimal
    account_count: int
    updated_at: datetime


@dataclass(frozen=True)
class BudgetAccountRow:
    account_number: str
    description: str
    side: str
    group_key: str
    group_label: str
    months: tuple[Decimal, ...]  # length 12, Jan..Dec
    annual_total: Decimal


@dataclass(frozen=True)
class BudgetView:
    id: int
    year: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
    name: str
    notes: str | None
    created_at: datetime
    updated_at: datetime
    rows: tuple[BudgetAccountRow, ...]
    monthly_inntekter: tuple[Decimal, ...]
    monthly_kostnader: tuple[Decimal, ...]
    monthly_resultat: tuple[Decimal, ...]
    total_inntekter: Decimal
    total_kostnader: Decimal
    total_resultat: Decimal
    eligible_accounts: tuple[EligibleAccount, ...]


@dataclass(frozen=True)
class BudgetLineInput:
    """One budgeted account (or NS 4102 group) with either 12 monthly amounts or an annual total."""

    account_number: str | None = None
    group_key: str | None = None
    months: dict[int, Decimal] | None = None
    annual_amount: Decimal | None = None


@dataclass(frozen=True)
class VarianceFigure:
    budsjett: Decimal
    regnskap: Decimal
    avvik_kr: Decimal
    avvik_prosent: Decimal | None
    gunstig: bool


@dataclass(frozen=True)
class VarianceTotals:
    inntekter: VarianceFigure
    kostnader: VarianceFigure
    resultat: VarianceFigure


@dataclass(frozen=True)
class MonthlyVariance:
    month: int
    label: str  # YYYY-MM
    inntekter: VarianceFigure
    kostnader: VarianceFigure
    resultat: VarianceFigure


@dataclass(frozen=True)
class AccountVariance:
    account_number: str
    description: str
    side: str
    group_key: str
    ytd: VarianceFigure
    ar: VarianceFigure
    months: tuple[VarianceFigure, ...]  # length 12


@dataclass(frozen=True)
class GroupVariance:
    key: str
    label: str
    side: str
    ytd: VarianceFigure
    ar: VarianceFigure
    months: tuple[VarianceFigure, ...]  # length 12
    accounts: tuple[AccountVariance, ...]


@dataclass(frozen=True)
class BudgetComparison:
    year: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
    name: str
    notes: str | None
    ytd_month: int  # 0..12
    ytd: VarianceTotals
    ar: VarianceTotals
    months: tuple[MonthlyVariance, ...]
    groups: tuple[GroupVariance, ...]
    charts: tuple[Chart, Chart]


@dataclass(frozen=True)
class ScenarioComparisonItem:
    budget_id: int
    scenario: str
    budget_kind: BudgetKind
    dimension_value_id: int | None
    dimension_label: str | None
    name: str
    notes: str | None
    monthly_inntekter: tuple[Decimal, ...]
    monthly_kostnader: tuple[Decimal, ...]
    monthly_resultat: tuple[Decimal, ...]
    total_inntekter: Decimal
    total_kostnader: Decimal
    total_resultat: Decimal
    ytd: VarianceTotals
    ar: VarianceTotals


@dataclass(frozen=True)
class ScenarioComparisonView:
    year: int
    ytd_month: int
    scenarios: tuple[ScenarioComparisonItem, ...]
