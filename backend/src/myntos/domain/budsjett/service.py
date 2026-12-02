"""Budget operations: scenarios, dimensions, balance/liquidity budgets, seeding & variance.

Supports three budget kinds per ``(company, year, scenario, dimension_value_id)``:

- ``resultat`` (default): Operating and financial P&L accounts (NS 4102 classes
  3-8 excluding 83-89 tax and disposition). Actuals match ``/analyse/``
  (posted vouchers, excluding ``IB`` and ``AVS``).
- ``balanse``: Balance sheet budgets (NS 4102 classes 1-2). Each month stores
  expected ending balance; actuals compute cumulative ledger balances through
  each calendar month (including ``IB`` opening balances).
- ``likviditet``: Liquidity / cash-flow budgets spanning both P&L accounts
  (3000-8299) and balance sheet accounts (1000-2999), tracking monthly cash-flow
  movements (excluding ``IB`` and ``AVS``).

When ``dimension_value_id`` is set (department, project, driftsgren), actuals
are filtered through ``TransactionLineAnalysis`` using the exact same SQL
allocation semantics as :mod:`myntos.domain.ledger.dimensions`.

All money is :class:`~decimal.Decimal` end to end. Annual amounts split across
12 months put any øre remainder on December so ``sum(months) == annual`` to
the exact øre.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import case, delete, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.core.clock import utc_now
from myntos.domain.analyse.charts import Chart, ChartAxis, ChartSeries, ChartSource
from myntos.domain.budsjett.errors import (
    BudgetNotFoundError,
    InvalidBudgetError,
    NoPriorYearDataError,
)
from myntos.domain.budsjett.models import (
    DEFAULT_SCENARIO,
    Budget,
    BudgetKind,
    BudgetLine,
    make_scope_key,
)
from myntos.domain.ledger import dimensions as dimension_service
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.chart import CLOSING_JOURNAL_ID, OPENING_JOURNAL_ID
from myntos.domain.ledger.models import (
    Account,
    AccountType,
    Company,
    DimensionType,
    DimensionValue,
    Journal,
    Transaction,
    TransactionLine,
    TransactionLineAnalysis,
)

ZERO = Decimal("0.00")
_ORE = Decimal("0.01")
_PCT = Decimal("0.1")
_HUNDRED = Decimal("100")
_TWELVE = Decimal("12")
_OSLO = ZoneInfo("Europe/Oslo")

MAX_SCENARIO_LEN = 64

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


def today_in_norway() -> date:
    return utc_now().astimezone(_OSLO).date()


def _money(value: Decimal) -> Decimal:
    return value.quantize(_ORE, rounding=ROUND_HALF_UP)


def _require_year(year: int) -> None:
    if not (2000 <= year <= 2100):
        raise InvalidBudgetError(f"ugyldig regnskapsår: {year}")


def clean_scenario(scenario: str | None) -> str:
    """Validate and normalize a budget scenario name (default ``Hovedbudsjett``)."""
    cleaned = (scenario or "").strip() or DEFAULT_SCENARIO
    if len(cleaned) > MAX_SCENARIO_LEN:
        raise InvalidBudgetError(f"scenarionavn kan være høyst {MAX_SCENARIO_LEN} tegn")
    if ":" in cleaned:
        raise InvalidBudgetError("scenarionavn kan ikke inneholde tegnet ':'")
    return cleaned


def _require_finite(value: Decimal, field_name: str) -> Decimal:
    if not value.is_finite():
        raise InvalidBudgetError(f"{field_name} må være et gyldig tall")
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


# --- Ledger & dimension queries -----------------------------------------------------


async def list_dimension_options(db: AsyncSession, *, company: Company) -> list[DimensionOption]:
    """Return all dimension values (avdeling/prosjekt/driftsgren) belonging to ``company``."""
    rows = await db.execute(
        select(DimensionValue, DimensionType)
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .where(DimensionType.company_id == company.id)
        .order_by(DimensionType.code, DimensionValue.value)
    )
    out: list[DimensionOption] = []
    for val, dim in rows:
        out.append(
            DimensionOption(
                id=val.id,
                dimension_code=dim.code,
                dimension_name=dim.description,
                value=val.value,
                description=val.description,
                label=f"{dim.description}: {val.value} {val.description}",
                is_active=bool(dim.is_active and val.is_active),
            )
        )
    return out


async def _dimension_labels(
    db: AsyncSession, company: Company, value_ids: Sequence[int | None]
) -> dict[int, str]:
    ids = sorted({vid for vid in value_ids if vid is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(
            DimensionValue.id,
            DimensionType.description,
            DimensionValue.value,
            DimensionValue.description,
        )
        .join(DimensionType, DimensionType.id == DimensionValue.dimension_type_id)
        .where(DimensionType.company_id == company.id, DimensionValue.id.in_(ids))
    )
    return {int(vid): f"{dim_desc}: {code} {val_desc}" for vid, dim_desc, code, val_desc in rows}


async def _validate_dimension_value(
    db: AsyncSession, company: Company, dimension_value_id: int | None
) -> tuple[int | None, str | None]:
    if dimension_value_id is None:
        return None, None
    val = await dimension_service.get_value(db, company=company, value_pk=dimension_value_id)
    label = f"{val.dimension_type.description}: {val.value} {val.description}"
    return val.id, label


async def eligible_accounts(
    db: AsyncSession,
    *,
    company: Company,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
) -> list[EligibleAccount]:
    """Company's eligible accounts for ``budget_kind`` ordered by account number."""
    if budget_kind is BudgetKind.RESULTAT:
        allowed_types: tuple[AccountType, ...] = (AccountType.INNTEKT, AccountType.KOSTNAD)
    elif budget_kind is BudgetKind.BALANSE:
        allowed_types = (AccountType.EIENDEL, AccountType.EGENKAPITAL, AccountType.GJELD)
    else:
        allowed_types = (
            AccountType.EIENDEL,
            AccountType.EGENKAPITAL,
            AccountType.GJELD,
            AccountType.INNTEKT,
            AccountType.KOSTNAD,
        )

    accounts = list(
        await db.scalars(
            select(Account)
            .where(
                Account.company_id == company.id,
                Account.account_type.in_(allowed_types),
            )
            .order_by(Account.account_number)
        )
    )
    result: list[EligibleAccount] = []
    for account in accounts:
        group = ledger_report.group_of(account.account_number, account.account_type)
        if budget_kind is not BudgetKind.BALANSE and group.key in _AFTER_THE_RESULT:
            continue
        side = _side_for_type(account.account_type)
        result.append(
            EligibleAccount(
                account_number=account.account_number,
                description=account.description,
                side=side,
                group_key=group.key,
                group_label=group.label,
                is_active=account.is_active,
            )
        )
    return result


async def _actuals_by_account_month(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> tuple[dict[str, list[Decimal]], dict[str, EligibleAccount]]:
    """Actual monthly figures for ``year`` in ``company`` matching ``budget_kind`` and dimension."""
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    by_number = {a.account_number: a for a in accounts}
    if not by_number:
        return {}, {}

    start = date(year, 1, 1)
    end = date(year, 12, 31)
    month_col = extract("month", Transaction.transaction_date)

    if budget_kind is BudgetKind.BALANSE:
        # Cumulative ending balance through each calendar month (including IB & prior years).
        opening_by_acct: dict[str, Decimal] = defaultdict(lambda: ZERO)
        if dimension_value_id is not None:
            prior_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.debit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.credit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                )
                .select_from(TransactionLineAnalysis)
                .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date < start,
                    TransactionLineAnalysis.dimension_value_id == dimension_value_id,
                )
                .group_by(Account.account_number, Account.account_type)
            )
            year_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    month_col,
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.debit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (TransactionLine.credit > 0, TransactionLineAnalysis.amount),
                                else_=ZERO,
                            )
                        ),
                        0,
                    ),
                )
                .select_from(TransactionLineAnalysis)
                .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
                .join(Account, Account.id == TransactionLine.account_id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date >= start,
                    Transaction.transaction_date <= end,
                    TransactionLineAnalysis.dimension_value_id == dimension_value_id,
                )
                .group_by(Account.account_number, Account.account_type, month_col)
            )
        else:
            prior_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    func.coalesce(func.sum(TransactionLine.debit), 0),
                    func.coalesce(func.sum(TransactionLine.credit), 0),
                )
                .join(TransactionLine, TransactionLine.account_id == Account.id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date < start,
                )
                .group_by(Account.account_number, Account.account_type)
            )
            year_stmt = (
                select(
                    Account.account_number,
                    Account.account_type,
                    month_col,
                    func.coalesce(func.sum(TransactionLine.debit), 0),
                    func.coalesce(func.sum(TransactionLine.credit), 0),
                )
                .join(TransactionLine, TransactionLine.account_id == Account.id)
                .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
                .join(Journal, Journal.id == Transaction.journal_id)
                .where(
                    Journal.company_id == company.id,
                    Account.company_id == company.id,
                    Account.account_number.in_(tuple(by_number)),
                    Transaction.posted_at.is_not(None),
                    Transaction.transaction_date >= start,
                    Transaction.transaction_date <= end,
                )
                .group_by(Account.account_number, Account.account_type, month_col)
            )

        for acc_no, acc_type, d_raw, c_raw in await db.execute(prior_stmt):
            opening_by_acct[str(acc_no)] = _money(
                _signed_ledger_amount(acc_type, Decimal(str(d_raw)), Decimal(str(c_raw)))
            )

        monthly_delta: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
        for acc_no, acc_type, m_raw, d_raw, c_raw in await db.execute(year_stmt):
            m = int(m_raw)
            if not (1 <= m <= 12):
                continue
            delta = _signed_ledger_amount(acc_type, Decimal(str(d_raw)), Decimal(str(c_raw)))
            monthly_delta[str(acc_no)][m - 1] = _money(monthly_delta[str(acc_no)][m - 1] + delta)

        actuals: dict[str, list[Decimal]] = {}
        for acc_no in sorted(set(opening_by_acct) | set(monthly_delta)):
            running = opening_by_acct.get(acc_no, ZERO)
            deltas = monthly_delta.get(acc_no, [ZERO] * 12)
            series: list[Decimal] = []
            for idx in range(12):
                running = _money(running + deltas[idx])
                series.append(running)
            if any(v != ZERO for v in series):
                actuals[acc_no] = series
        return actuals, by_number

    # Flow actuals for RESULTAT and LIKVIDITET (excluding IB and AVS)
    if dimension_value_id is not None:
        rows = await db.execute(
            select(
                Account.account_number,
                Account.account_type,
                month_col,
                func.coalesce(
                    func.sum(
                        case(
                            (TransactionLine.debit > 0, TransactionLineAnalysis.amount),
                            else_=ZERO,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (TransactionLine.credit > 0, TransactionLineAnalysis.amount),
                            else_=ZERO,
                        )
                    ),
                    0,
                ),
            )
            .select_from(TransactionLineAnalysis)
            .join(TransactionLine, TransactionLine.id == TransactionLineAnalysis.line_id)
            .join(Account, Account.id == TransactionLine.account_id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number.in_(tuple(by_number)),
                Transaction.posted_at.is_not(None),
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.transaction_date >= start,
                Transaction.transaction_date <= end,
                TransactionLineAnalysis.dimension_value_id == dimension_value_id,
            )
            .group_by(Account.account_number, Account.account_type, month_col)
        )
    else:
        rows = await db.execute(
            select(
                Account.account_number,
                Account.account_type,
                month_col,
                func.coalesce(func.sum(TransactionLine.debit), 0),
                func.coalesce(func.sum(TransactionLine.credit), 0),
            )
            .join(TransactionLine, TransactionLine.account_id == Account.id)
            .join(Transaction, Transaction.id == TransactionLine.transaction_pk)
            .join(Journal, Journal.id == Transaction.journal_id)
            .where(
                Journal.company_id == company.id,
                Account.company_id == company.id,
                Account.account_number.in_(tuple(by_number)),
                Transaction.posted_at.is_not(None),
                Journal.journal_id.not_in((OPENING_JOURNAL_ID, CLOSING_JOURNAL_ID)),
                Transaction.transaction_date >= start,
                Transaction.transaction_date <= end,
            )
            .group_by(Account.account_number, Account.account_type, month_col)
        )

    flow_actuals: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for acc_no, acc_type, m_raw, debit_raw, credit_raw in rows:
        m = int(m_raw)
        if not (1 <= m <= 12):
            continue
        debit = Decimal(str(debit_raw))
        credit = Decimal(str(credit_raw))
        amount = _signed_ledger_amount(acc_type, debit, credit)
        flow_actuals[str(acc_no)][m - 1] = _money(flow_actuals[str(acc_no)][m - 1] + amount)
    return dict(flow_actuals), by_number


# --- CRUD & seeding -----------------------------------------------------------------


async def _load_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> Budget | None:
    scope = make_scope_key(clean_scenario(scenario), budget_kind, dimension_value_id)
    result = await db.execute(
        select(Budget)
        .where(
            Budget.company_id == company.id,
            Budget.financial_year == year,
            Budget.scope_key == scope,
        )
        .options(selectinload(Budget.lines))
    )
    return result.scalar_one_or_none()


def _to_budget_view(
    budget: Budget,
    accounts: Sequence[EligibleAccount],
    *,
    dimension_label: str | None = None,
) -> BudgetView:
    kind = BudgetKind(budget.budget_kind)
    by_number = {a.account_number: a for a in accounts}
    per_account: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for line in budget.lines:
        if 1 <= line.month <= 12:
            per_account[line.account_number][line.month - 1] = _money(line.amount)

    rows: list[BudgetAccountRow] = []
    m_inc = [ZERO] * 12
    m_cost = [ZERO] * 12
    for acc_no in sorted(per_account):
        months = per_account[acc_no]
        meta = by_number.get(acc_no)
        if meta is not None:
            desc = meta.description
            side = meta.side
            g_key = meta.group_key
            g_label = meta.group_label
        else:
            acc_type = _fallback_account_type(acc_no)
            side = _side_for_type(acc_type)
            group = ledger_report.group_of(acc_no, acc_type)
            desc = acc_no
            g_key = group.key
            g_label = group.label
        total = months[11] if kind is BudgetKind.BALANSE else _money(sum(months, ZERO))
        positive_bucket = _is_positive_bucket(kind, side, g_key)
        for idx in range(12):
            if positive_bucket:
                m_inc[idx] = _money(m_inc[idx] + months[idx])
            else:
                m_cost[idx] = _money(m_cost[idx] + months[idx])
        rows.append(
            BudgetAccountRow(
                account_number=acc_no,
                description=desc,
                side=side,
                group_key=g_key,
                group_label=g_label,
                months=tuple(months),
                annual_total=total,
            )
        )

    rows.sort(key=lambda r: (_GROUP_ORDER.get(r.group_key, 99), r.account_number))
    m_res = [_money(m_inc[i] - m_cost[i]) for i in range(12)]
    if kind is BudgetKind.BALANSE:
        tot_inc = m_inc[11]
        tot_cost = m_cost[11]
    else:
        tot_inc = _money(sum(m_inc, ZERO))
        tot_cost = _money(sum(m_cost, ZERO))
    return BudgetView(
        id=budget.id,
        year=budget.financial_year,
        scenario=budget.scenario,
        budget_kind=kind,
        dimension_value_id=budget.dimension_value_id,
        dimension_label=dimension_label,
        name=budget.name or f"Budsjett {budget.financial_year}",
        notes=budget.notes,
        created_at=budget.created_at,
        updated_at=budget.updated_at,
        rows=tuple(rows),
        monthly_inntekter=tuple(m_inc),
        monthly_kostnader=tuple(m_cost),
        monthly_resultat=tuple(m_res),
        total_inntekter=tot_inc,
        total_kostnader=tot_cost,
        total_resultat=_money(tot_inc - tot_cost),
        eligible_accounts=tuple(accounts),
    )


async def list_budgets(
    db: AsyncSession,
    *,
    company: Company,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
) -> tuple[list[BudgetSummaryItem], list[EligibleAccount]]:
    """Return every budget saved for ``company`` plus eligible accounts for ``budget_kind``."""
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    all_accounts = await eligible_accounts(db, company=company, budget_kind=BudgetKind.LIKVIDITET)
    by_number = {a.account_number: a for a in all_accounts}
    budgets = list(
        await db.scalars(
            select(Budget)
            .where(Budget.company_id == company.id)
            .options(selectinload(Budget.lines))
            .order_by(
                Budget.financial_year.desc(),
                Budget.budget_kind.asc(),
                Budget.scenario.asc(),
                Budget.id.asc(),
            )
        )
    )
    dim_labels = await _dimension_labels(db, company, [b.dimension_value_id for b in budgets])
    items: list[BudgetSummaryItem] = []
    for b in budgets:
        kind = BudgetKind(b.budget_kind)
        m_inc = [ZERO] * 12
        m_cost = [ZERO] * 12
        accts: set[str] = set()
        for line in b.lines:
            accts.add(line.account_number)
            if not (1 <= line.month <= 12):
                continue
            meta = by_number.get(line.account_number)
            if meta is not None:
                side = meta.side
                g_key = meta.group_key
            else:
                acc_type = _fallback_account_type(line.account_number)
                side = _side_for_type(acc_type)
                g_key = ledger_report.group_of(line.account_number, acc_type).key
            if _is_positive_bucket(kind, side, g_key):
                m_inc[line.month - 1] += line.amount
            else:
                m_cost[line.month - 1] += line.amount
        if kind is BudgetKind.BALANSE:
            inc = _money(m_inc[11])
            cost = _money(m_cost[11])
        else:
            inc = _money(sum(m_inc, ZERO))
            cost = _money(sum(m_cost, ZERO))
        items.append(
            BudgetSummaryItem(
                id=b.id,
                year=b.financial_year,
                scenario=b.scenario,
                budget_kind=kind,
                dimension_value_id=b.dimension_value_id,
                dimension_label=(
                    dim_labels.get(b.dimension_value_id)
                    if b.dimension_value_id is not None
                    else None
                ),
                name=b.name or f"Budsjett {b.financial_year}",
                notes=b.notes,
                inntekter=inc,
                kostnader=cost,
                resultat=_money(inc - cost),
                account_count=len(accts),
                updated_at=b.updated_at,
            )
        )
    return items, accounts


async def get_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetView:
    """Return one company's budget for ``(year, scenario, budget_kind, dimension)`` or 404."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    dim_id, dim_label = await _validate_dimension_value(db, company, dimension_value_id)
    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year} ({clean_scen})")
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    return _to_budget_view(budget, accounts, dimension_label=dim_label)


def _resolve_target_account(
    item: BudgetLineInput,
    by_number: dict[str, EligibleAccount],
    by_group: dict[str, list[EligibleAccount]],
    budget_kind: BudgetKind,
) -> str:
    allowed_group_keys = {k for k, _, _, _ in groups_for_kind(budget_kind)}
    if item.account_number:
        acc_no = item.account_number.strip()
        if acc_no not in by_number:
            if budget_kind is BudgetKind.RESULTAT:
                raise InvalidBudgetError(
                    f"Konto {acc_no} finnes ikke som resultat- eller kostnadskonto (3000-8299) "
                    "i selskapets kontoplan."
                )
            if budget_kind is BudgetKind.BALANSE:
                raise InvalidBudgetError(
                    f"Konto {acc_no} finnes ikke som balansekonto (1000-2999) "
                    "i selskapets kontoplan."
                )
            raise InvalidBudgetError(
                f"Konto {acc_no} finnes ikke som tillatt konto (1000-8299) i selskapets kontoplan."
            )
        return acc_no
    if item.group_key:
        group_key = item.group_key.strip()
        if group_key not in allowed_group_keys or group_key not in _GROUP_META:
            raise InvalidBudgetError(
                f"ukjent kontogruppe for {budget_kind.value}-budsjett: «{group_key}»"
            )
        candidates = by_group.get(group_key, [])
        if not candidates:
            raise InvalidBudgetError(
                f"selskapets kontoplan har ingen kontoer i gruppen «{group_key}»"
            )
        active = [a for a in candidates if a.is_active] or candidates
        preferred = _GROUP_META[group_key][2]
        active_by_no = {a.account_number: a for a in active}
        for pref in preferred:
            if pref in active_by_no:
                return pref
        return active[0].account_number
    raise InvalidBudgetError("hver budsjettlinje må oppgi enten kontonummer eller kontogruppe")


async def upsert_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    name: str | None,
    notes: str | None,
    lines: Sequence[BudgetLineInput],
    user_id: int | None,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetView:
    """Create or replace a budget for ``(company, year, scenario, budget_kind, dimension)``."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    dim_id, dim_label = await _validate_dimension_value(db, company, dimension_value_id)
    accounts = await eligible_accounts(db, company=company, budget_kind=budget_kind)
    by_number = {a.account_number: a for a in accounts}
    by_group: dict[str, list[EligibleAccount]] = defaultdict(list)
    for acc in accounts:
        by_group[acc.group_key].append(acc)

    normalized: dict[str, list[Decimal]] = {}
    for item in lines:
        acc_no = _resolve_target_account(item, by_number, by_group, budget_kind)
        if acc_no in normalized:
            raise InvalidBudgetError(f"konto {acc_no} er oppgitt mer enn en gang i budsjettet")
        if item.months is not None and item.annual_amount is not None:
            raise InvalidBudgetError(
                f"konto {acc_no} kan ikke ha både månedsbeløp og årsbeløp samtidig"
            )
        if item.annual_amount is not None:
            if budget_kind is BudgetKind.BALANSE:
                # For balance-sheet budgets, an annual balance target applies as ending balance
                # across all 12 months unless specific monthly ending balances are given.
                val = _money(_require_finite(item.annual_amount, "arsbelop"))
                month_values = [val] * 12
            else:
                month_values = split_annual_amount(item.annual_amount)
        elif item.months is not None:
            month_values = [ZERO] * 12
            for month_num, raw_amt in item.months.items():
                if not (1 <= month_num <= 12):
                    raise InvalidBudgetError(f"ugyldig måned {month_num} på konto {acc_no}")
                amt = _money(
                    _require_finite(raw_amt, f"beløp for konto {acc_no} måned {month_num}")
                )
                month_values[month_num - 1] = amt
        else:
            month_values = [ZERO] * 12

        if any(v != ZERO for v in month_values):
            normalized[acc_no] = month_values

    default_title = (
        f"Budsjett {year}"
        if clean_scen == DEFAULT_SCENARIO and budget_kind is BudgetKind.RESULTAT
        else f"{clean_scen} {year}"
    )
    clean_name = (name or "").strip()[:120] or default_title
    clean_notes = notes.strip()[:2000] if isinstance(notes, str) and notes.strip() else None
    scope = make_scope_key(clean_scen, budget_kind, dim_id)

    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    if budget is None:
        budget = Budget(
            company_id=company.id,
            financial_year=year,
            scenario=clean_scen,
            budget_kind=budget_kind.value,
            dimension_value_id=dim_id,
            scope_key=scope,
            name=clean_name,
            notes=clean_notes,
            created_by_user_id=user_id,
            lines=[],
        )
        db.add(budget)
        await db.flush()
    else:
        budget.name = clean_name
        budget.notes = clean_notes
        budget.updated_at = utc_now()
        await db.execute(
            delete(BudgetLine).where(
                BudgetLine.budget_id == budget.id, BudgetLine.company_id == company.id
            )
        )
        await db.flush()

    new_lines: list[BudgetLine] = []
    for acc_no in sorted(normalized):
        for month_idx, amt in enumerate(normalized[acc_no], start=1):
            if amt == ZERO:
                continue
            new_lines.append(
                BudgetLine(
                    budget_id=budget.id,
                    company_id=company.id,
                    account_number=acc_no,
                    month=month_idx,
                    amount=amt,
                )
            )
    db.add_all(new_lines)
    await db.flush()
    await db.refresh(budget, attribute_names=["lines", "created_at", "updated_at"])
    return _to_budget_view(budget, accounts, dimension_label=dim_label)


async def delete_budget(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> None:
    """Delete one scoped budget or raise ``BudgetNotFoundError``."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    dim_id, _ = await _validate_dimension_value(db, company, dimension_value_id)
    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year} ({clean_scen})")
    await db.delete(budget)
    await db.flush()


async def copy_from_prior_year(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    adjustment_percent: Decimal = ZERO,
    name: str | None = None,
    notes: str | None = None,
    user_id: int | None = None,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetView:
    """Seed ``year``'s budget from ``year - 1`` ledger actuals, adjusted by percent."""
    _require_year(year)
    clean_scen = clean_scenario(scenario)
    dim_id, _ = await _validate_dimension_value(db, company, dimension_value_id)
    adj = _require_finite(adjustment_percent, "justering_prosent")
    if adj < MIN_ADJUSTMENT_PERCENT or adj > MAX_ADJUSTMENT_PERCENT:
        raise InvalidBudgetError("justering i prosent må være mellom -100 og 1000")

    prior_year = year - 1
    prior_actuals, _ = await _actuals_by_account_month(
        db,
        company=company,
        year=prior_year,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    factor = (_HUNDRED + adj) / _HUNDRED

    line_inputs: list[BudgetLineInput] = []
    for acc_no, monthly in sorted(prior_actuals.items()):
        adjusted = {idx + 1: _money(val * factor) for idx, val in enumerate(monthly) if val != ZERO}
        if any(v != ZERO for v in adjusted.values()):
            line_inputs.append(BudgetLineInput(account_number=acc_no, months=adjusted))

    if not line_inputs:
        raise NoPriorYearDataError(
            f"Det finnes ingen bokførte tall for valgt budsjettype/dimensjon i {prior_year} "
            "å kopiere fra."
        )

    existing = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    default_name = (existing.name if existing is not None else "") or (
        f"Budsjett {year}" if clean_scen == DEFAULT_SCENARIO else f"{clean_scen} {year}"
    )
    adj_text = f" ({'+' if adj > 0 else ''}{adj.normalize()} %)" if adj != ZERO else ""
    default_notes = (
        notes
        if notes is not None
        else (
            existing.notes
            if existing is not None and existing.notes
            else f"Kopiert fra regnskapet for {prior_year}{adj_text}."
        )
    )
    return await upsert_budget(
        db,
        company=company,
        year=year,
        name=name or default_name,
        notes=default_notes,
        lines=line_inputs,
        user_id=user_id,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )


# --- Variance comparison, scenario comparison & charts ------------------------------


def _variance(budsjett: Decimal, regnskap: Decimal, *, cost_side: bool) -> VarianceFigure:
    b = _money(budsjett)
    r = _money(regnskap)
    diff = _money(r - b)
    pct = ((diff / abs(b)) * _HUNDRED).quantize(_PCT, rounding=ROUND_HALF_UP) if b != ZERO else None
    favorable = (diff <= ZERO) if cost_side else (diff >= ZERO)
    return VarianceFigure(
        budsjett=b,
        regnskap=r,
        avvik_kr=diff,
        avvik_prosent=pct,
        gunstig=favorable,
    )


def _variance_totals(
    b_inc: Decimal, r_inc: Decimal, b_cost: Decimal, r_cost: Decimal
) -> VarianceTotals:
    return VarianceTotals(
        inntekter=_variance(b_inc, r_inc, cost_side=False),
        kostnader=_variance(b_cost, r_cost, cost_side=True),
        resultat=_variance(_money(b_inc - b_cost), _money(r_inc - r_cost), cost_side=False),
    )


def _build_charts(
    year: int, months: Sequence[MonthlyVariance], *, budget_kind: BudgetKind = BudgetKind.RESULTAT
) -> tuple[Chart, Chart]:
    """Two Chart specs rendered natively by ``frontend/src/lib/charts.ts``."""
    axis = ChartAxis(kind="maned", labels=[m.label for m in months])
    if budget_kind is BudgetKind.BALANSE:
        title_1 = f"Eiendeler: budsjett mot regnskap {year}"
        cap_1 = "Bokført saldo på eiendeler per måned sammenlignet med balansebudsjett."
        title_2 = f"Egenkapital og gjeld: budsjett mot regnskap {year}"
        cap_2 = "Bokført saldo på egenkapital og gjeld per måned sammenlignet med balansebudsjett."
    elif budget_kind is BudgetKind.LIKVIDITET:
        title_1 = f"Innbetalinger og tilgang: likviditetsbudsjett {year}"
        cap_1 = "Månedlig tilgang i regnskapet sammenlignet med likviditetsbudsjett."
        title_2 = f"Utbetalinger og binding: likviditetsbudsjett {year}"
        cap_2 = "Månedlig utgang i regnskapet sammenlignet med likviditetsbudsjett."
    else:
        title_1 = f"Inntekter: budsjett mot regnskap {year}"
        cap_1 = "Bokførte inntekter per måned sammenlignet med budsjett (ekskl. mva)."
        title_2 = f"Kostnader: budsjett mot regnskap {year}"
        cap_2 = "Bokførte kostnader per måned sammenlignet med budsjett (ekskl. mva)."

    income_chart = Chart(
        id="budsjett_inntekter_per_maned",
        view="kolonner",
        title=title_1,
        caption=cap_1,
        unit="kr",
        x=axis,
        series=[
            ChartSeries(
                key="regnskap",
                label="Regnskap",
                role="hoved",
                values=[m.inntekter.regnskap for m in months],
            ),
            ChartSeries(
                key="budsjett",
                label="Budsjett",
                role="sammenligning",
                values=[m.inntekter.budsjett for m in months],
            ),
        ],
        dataset=ChartSource(name="budsjett_inntekter", params={"aar": str(year)}),
    )
    cost_chart = Chart(
        id="budsjett_kostnader_per_maned",
        view="kolonner",
        title=title_2,
        caption=cap_2,
        unit="kr",
        x=axis,
        series=[
            ChartSeries(
                key="regnskap",
                label="Regnskap",
                role="hoved",
                values=[m.kostnader.regnskap for m in months],
            ),
            ChartSeries(
                key="budsjett",
                label="Budsjett",
                role="sammenligning",
                values=[m.kostnader.budsjett for m in months],
            ),
        ],
        dataset=ChartSource(name="budsjett_kostnader", params={"aar": str(year)}),
    )
    return income_chart, cost_chart


def _compute_comparison_for_budget(
    budget: Budget,
    actuals: dict[str, list[Decimal]],
    by_number: dict[str, EligibleAccount],
    *,
    ytd_month: int,
    dimension_label: str | None,
) -> BudgetComparison:
    year = budget.financial_year
    kind = BudgetKind(budget.budget_kind)

    budgeted: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * 12)
    for line in budget.lines:
        if 1 <= line.month <= 12:
            budgeted[line.account_number][line.month - 1] = _money(line.amount)

    all_account_numbers = sorted(set(budgeted) | set(actuals))

    grouped_accounts: dict[str, list[AccountVariance]] = defaultdict(list)
    m_b_inc = [ZERO] * 12
    m_r_inc = [ZERO] * 12
    m_b_cost = [ZERO] * 12
    m_r_cost = [ZERO] * 12

    for acc_no in all_account_numbers:
        meta = by_number.get(acc_no)
        if meta is not None:
            desc = meta.description
            side = meta.side
            g_key = meta.group_key
        else:
            acc_type = _fallback_account_type(acc_no)
            side = _side_for_type(acc_type)
            group = ledger_report.group_of(acc_no, acc_type)
            desc = acc_no
            g_key = group.key

        cost_var = _is_cost_side_variance(kind, side, g_key)
        pos_bucket = _is_positive_bucket(kind, side, g_key)
        b_arr = budgeted.get(acc_no, [ZERO] * 12)
        r_arr = actuals.get(acc_no, [ZERO] * 12)
        if all(v == ZERO for v in b_arr) and all(v == ZERO for v in r_arr):
            continue

        acc_months = tuple(_variance(b_arr[i], r_arr[i], cost_side=cost_var) for i in range(12))
        if kind is BudgetKind.BALANSE:
            ytd_b = b_arr[ytd_month - 1] if ytd_month >= 1 else ZERO
            ytd_r = r_arr[ytd_month - 1] if ytd_month >= 1 else ZERO
            ar_b = b_arr[11]
            ar_r = r_arr[11]
        else:
            ytd_b = _money(sum(b_arr[:ytd_month], ZERO))
            ytd_r = _money(sum(r_arr[:ytd_month], ZERO))
            ar_b = _money(sum(b_arr, ZERO))
            ar_r = _money(sum(r_arr, ZERO))

        for i in range(12):
            if pos_bucket:
                m_b_inc[i] = _money(m_b_inc[i] + b_arr[i])
                m_r_inc[i] = _money(m_r_inc[i] + r_arr[i])
            else:
                m_b_cost[i] = _money(m_b_cost[i] + b_arr[i])
                m_r_cost[i] = _money(m_r_cost[i] + r_arr[i])

        grouped_accounts[g_key].append(
            AccountVariance(
                account_number=acc_no,
                description=desc,
                side=side,
                group_key=g_key,
                ytd=_variance(ytd_b, ytd_r, cost_side=cost_var),
                ar=_variance(ar_b, ar_r, cost_side=cost_var),
                months=acc_months,
            )
        )

    groups: list[GroupVariance] = []
    for g_key, g_label, g_side, _ in groups_for_kind(kind):
        acc_list = grouped_accounts.get(g_key, [])
        if not acc_list:
            continue
        cost_var = _is_cost_side_variance(kind, g_side, g_key)
        g_months = tuple(
            _variance(
                sum((a.months[i].budsjett for a in acc_list), ZERO),
                sum((a.months[i].regnskap for a in acc_list), ZERO),
                cost_side=cost_var,
            )
            for i in range(12)
        )
        g_ytd = _variance(
            sum((a.ytd.budsjett for a in acc_list), ZERO),
            sum((a.ytd.regnskap for a in acc_list), ZERO),
            cost_side=cost_var,
        )
        g_ar = _variance(
            sum((a.ar.budsjett for a in acc_list), ZERO),
            sum((a.ar.regnskap for a in acc_list), ZERO),
            cost_side=cost_var,
        )
        groups.append(
            GroupVariance(
                key=g_key,
                label=g_label,
                side=g_side,
                ytd=g_ytd,
                ar=g_ar,
                months=g_months,
                accounts=tuple(acc_list),
            )
        )

    months = tuple(
        MonthlyVariance(
            month=i + 1,
            label=f"{year:04d}-{i + 1:02d}",
            inntekter=_variance(m_b_inc[i], m_r_inc[i], cost_side=False),
            kostnader=_variance(m_b_cost[i], m_r_cost[i], cost_side=True),
            resultat=_variance(
                _money(m_b_inc[i] - m_b_cost[i]),
                _money(m_r_inc[i] - m_r_cost[i]),
                cost_side=False,
            ),
        )
        for i in range(12)
    )

    if kind is BudgetKind.BALANSE:
        ytd_totals = _variance_totals(
            m_b_inc[ytd_month - 1] if ytd_month >= 1 else ZERO,
            m_r_inc[ytd_month - 1] if ytd_month >= 1 else ZERO,
            m_b_cost[ytd_month - 1] if ytd_month >= 1 else ZERO,
            m_r_cost[ytd_month - 1] if ytd_month >= 1 else ZERO,
        )
        ar_totals = _variance_totals(m_b_inc[11], m_r_inc[11], m_b_cost[11], m_r_cost[11])
    else:
        ytd_totals = _variance_totals(
            sum(m_b_inc[:ytd_month], ZERO),
            sum(m_r_inc[:ytd_month], ZERO),
            sum(m_b_cost[:ytd_month], ZERO),
            sum(m_r_cost[:ytd_month], ZERO),
        )
        ar_totals = _variance_totals(
            sum(m_b_inc, ZERO),
            sum(m_r_inc, ZERO),
            sum(m_b_cost, ZERO),
            sum(m_r_cost, ZERO),
        )

    return BudgetComparison(
        year=year,
        scenario=budget.scenario,
        budget_kind=kind,
        dimension_value_id=budget.dimension_value_id,
        dimension_label=dimension_label,
        name=budget.name or f"Budsjett {year}",
        notes=budget.notes,
        ytd_month=ytd_month,
        ytd=ytd_totals,
        ar=ar_totals,
        months=months,
        groups=tuple(groups),
        charts=_build_charts(year, months, budget_kind=kind),
    )


def _resolve_ytd_month(year: int, through_month: int | None, today: date | None) -> int:
    if through_month is not None:
        if not (1 <= through_month <= 12):
            raise InvalidBudgetError("tom_maned må være mellom 1 og 12")
        return through_month
    ref_today = today or today_in_norway()
    if year < ref_today.year:
        return 12
    if year == ref_today.year:
        return ref_today.month
    return 0


async def compare_budget_vs_actual(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    through_month: int | None = None,
    today: date | None = None,
    scenario: str = DEFAULT_SCENARIO,
    budget_kind: BudgetKind = BudgetKind.RESULTAT,
    dimension_value_id: int | None = None,
) -> BudgetComparison:
    """Compare one scoped budget for ``year`` against posted ledger actuals."""
    _require_year(year)
    ytd_month = _resolve_ytd_month(year, through_month, today)
    clean_scen = clean_scenario(scenario)
    dim_id, dim_label = await _validate_dimension_value(db, company, dimension_value_id)

    budget = await _load_budget(
        db,
        company=company,
        year=year,
        scenario=clean_scen,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    if budget is None:
        raise BudgetNotFoundError(f"finner ikke budsjett for {year} ({clean_scen})")

    actuals, by_number = await _actuals_by_account_month(
        db,
        company=company,
        year=year,
        budget_kind=budget_kind,
        dimension_value_id=dim_id,
    )
    return _compute_comparison_for_budget(
        budget, actuals, by_number, ytd_month=ytd_month, dimension_label=dim_label
    )


async def compare_scenarios(
    db: AsyncSession,
    *,
    company: Company,
    year: int,
    budget_kind: BudgetKind | None = None,
    dimension_value_id: int | None = None,
    through_month: int | None = None,
    today: date | None = None,
) -> ScenarioComparisonView:
    """Compare all saved budget scenarios for ``year`` side by side against actuals."""
    _require_year(year)
    ytd_month = _resolve_ytd_month(year, through_month, today)
    if dimension_value_id is not None:
        await _validate_dimension_value(db, company, dimension_value_id)

    stmt = (
        select(Budget)
        .where(Budget.company_id == company.id, Budget.financial_year == year)
        .options(selectinload(Budget.lines))
        .order_by(Budget.budget_kind.asc(), Budget.scenario.asc(), Budget.id.asc())
    )
    if budget_kind is not None:
        stmt = stmt.where(Budget.budget_kind == budget_kind.value)
    if dimension_value_id is not None:
        stmt = stmt.where(Budget.dimension_value_id == dimension_value_id)

    budgets = list(await db.scalars(stmt))
    dim_labels = await _dimension_labels(db, company, [b.dimension_value_id for b in budgets])

    # Cache actuals by (budget_kind, dimension_value_id) so comparing 3 scenarios on
    # the same kind & dimension hits the ledger once.
    actuals_cache: dict[
        tuple[BudgetKind, int | None],
        tuple[dict[str, list[Decimal]], dict[str, EligibleAccount]],
    ] = {}
    items: list[ScenarioComparisonItem] = []

    for b in budgets:
        b_kind = BudgetKind(b.budget_kind)
        cache_key = (b_kind, b.dimension_value_id)
        if cache_key not in actuals_cache:
            actuals_cache[cache_key] = await _actuals_by_account_month(
                db,
                company=company,
                year=year,
                budget_kind=b_kind,
                dimension_value_id=b.dimension_value_id,
            )
        actuals, by_number = actuals_cache[cache_key]
        d_label = dim_labels.get(b.dimension_value_id) if b.dimension_value_id is not None else None
        comp = _compute_comparison_for_budget(
            b, actuals, by_number, ytd_month=ytd_month, dimension_label=d_label
        )
        m_inc = tuple(m.inntekter.budsjett for m in comp.months)
        m_cost = tuple(m.kostnader.budsjett for m in comp.months)
        m_res = tuple(m.resultat.budsjett for m in comp.months)
        items.append(
            ScenarioComparisonItem(
                budget_id=b.id,
                scenario=b.scenario,
                budget_kind=b_kind,
                dimension_value_id=b.dimension_value_id,
                dimension_label=d_label,
                name=comp.name,
                notes=comp.notes,
                monthly_inntekter=m_inc,
                monthly_kostnader=m_cost,
                monthly_resultat=m_res,
                total_inntekter=comp.ar.inntekter.budsjett,
                total_kostnader=comp.ar.kostnader.budsjett,
                total_resultat=comp.ar.resultat.budsjett,
                ytd=comp.ytd,
                ar=comp.ar,
            )
        )

    return ScenarioComparisonView(
        year=year,
        ytd_month=ytd_month,
        scenarios=tuple(items),
    )
