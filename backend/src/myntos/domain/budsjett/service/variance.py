"""Budget-vs-actual variance computation, scenario comparison, and chart generation."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from myntos.domain.analyse.charts import Chart, ChartAxis, ChartSeries, ChartSource
from myntos.domain.budsjett.errors import BudgetNotFoundError, InvalidBudgetError
from myntos.domain.budsjett.models import DEFAULT_SCENARIO, Budget, BudgetKind
from myntos.domain.ledger import report as ledger_report
from myntos.domain.ledger.models import Company

from ._common import (
    _HUNDRED,
    _PCT,
    ZERO,
    AccountVariance,
    BudgetComparison,
    EligibleAccount,
    GroupVariance,
    MonthlyVariance,
    ScenarioComparisonItem,
    ScenarioComparisonView,
    VarianceFigure,
    VarianceTotals,
    _fallback_account_type,
    _is_cost_side_variance,
    _is_positive_bucket,
    _money,
    _require_year,
    _side_for_type,
    clean_scenario,
    groups_for_kind,
    today_in_norway,
)
from .actuals import (
    _actuals_by_account_month,
    _dimension_labels,
    _validate_dimension_value,
)
from .crud import _load_budget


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
        # Defense-in-depth for legacy rows whose dimension value was previously
        # deleted (ON DELETE SET NULL leaving scope_key "...:<old_id>"): never
        # compare an orphaned dimension budget against whole-company actuals.
        is_orphaned_dim = b.dimension_value_id is None and not b.scope_key.endswith(":0")
        if is_orphaned_dim:
            _, by_number = await _actuals_by_account_month(
                db, company=company, year=year, budget_kind=b_kind, dimension_value_id=-1
            )
            actuals: dict[str, list[Decimal]] = {}
        else:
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
