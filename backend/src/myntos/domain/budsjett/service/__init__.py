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

from ._common import (
    _AFTER_THE_RESULT,
    _GROUP_META,
    _GROUP_ORDER,
    _HUNDRED,
    _ORE,
    _OSLO,
    _PCT,
    _TWELVE,
    ALL_GROUPS,
    BALANCE_GROUPS,
    MAX_ADJUSTMENT_PERCENT,
    MAX_SCENARIO_LEN,
    MIN_ADJUSTMENT_PERCENT,
    PL_GROUPS,
    ZERO,
    AccountVariance,
    BudgetAccountRow,
    BudgetComparison,
    BudgetLineInput,
    BudgetSummaryItem,
    BudgetView,
    DimensionOption,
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
    _require_finite,
    _require_year,
    _side_for_type,
    _signed_ledger_amount,
    clean_scenario,
    groups_for_kind,
    split_annual_amount,
    today_in_norway,
)
from .actuals import (
    _actuals_by_account_month,
    _dimension_labels,
    _validate_dimension_value,
    eligible_accounts,
    list_dimension_options,
)
from .crud import (
    _load_budget,
    _resolve_target_account,
    _to_budget_view,
    copy_from_prior_year,
    delete_budget,
    get_budget,
    list_budgets,
    upsert_budget,
)
from .variance import (
    _build_charts,
    _compute_comparison_for_budget,
    _resolve_ytd_month,
    _variance,
    _variance_totals,
    compare_budget_vs_actual,
    compare_scenarios,
)

__all__ = [
    "ALL_GROUPS",
    "BALANCE_GROUPS",
    "MAX_ADJUSTMENT_PERCENT",
    "MAX_SCENARIO_LEN",
    "MIN_ADJUSTMENT_PERCENT",
    "PL_GROUPS",
    "ZERO",
    "_AFTER_THE_RESULT",
    "_GROUP_META",
    "_GROUP_ORDER",
    "_HUNDRED",
    "_ORE",
    "_OSLO",
    "_PCT",
    "_TWELVE",
    "AccountVariance",
    "BudgetAccountRow",
    "BudgetComparison",
    "BudgetLineInput",
    "BudgetSummaryItem",
    "BudgetView",
    "DimensionOption",
    "EligibleAccount",
    "GroupVariance",
    "MonthlyVariance",
    "ScenarioComparisonItem",
    "ScenarioComparisonView",
    "VarianceFigure",
    "VarianceTotals",
    "_actuals_by_account_month",
    "_build_charts",
    "_compute_comparison_for_budget",
    "_dimension_labels",
    "_fallback_account_type",
    "_is_cost_side_variance",
    "_is_positive_bucket",
    "_load_budget",
    "_money",
    "_require_finite",
    "_require_year",
    "_resolve_target_account",
    "_resolve_ytd_month",
    "_side_for_type",
    "_signed_ledger_amount",
    "_to_budget_view",
    "_validate_dimension_value",
    "_variance",
    "_variance_totals",
    "clean_scenario",
    "compare_budget_vs_actual",
    "compare_scenarios",
    "copy_from_prior_year",
    "delete_budget",
    "eligible_accounts",
    "get_budget",
    "groups_for_kind",
    "list_budgets",
    "list_dimension_options",
    "split_annual_amount",
    "today_in_norway",
    "upsert_budget",
]
