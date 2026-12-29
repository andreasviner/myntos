/**
 * Loaded-scope guard for `/budsjett/` so a failed or in-flight year/scope load
 * can never overwrite the newly selected year with the previous year's figures.
 */

import type { BudgetKind, BudgetScope } from './api_budsjett_v2';

export interface LoadedBudgetScope {
  year: number;
  scenario: string;
  budget_kind: BudgetKind;
  dimension_value_id: number | null;
}

/** Build a frozen snapshot of the loaded budget scope. */
export function makeLoadedBudgetScope(year: number, scope: BudgetScope): LoadedBudgetScope {
  return {
    year,
    scenario: scope.scenario ?? 'Hovedbudsjett',
    budget_kind: scope.budget_kind ?? 'resultat',
    dimension_value_id: scope.dimension_value_id ?? null,
  };
}

/**
 * True only when the currently mounted editor grid actually belongs to
 * `(selectedYear, selectedScope)`.
 */
export function isBudgetScopeLoaded(
  loaded: LoadedBudgetScope | null,
  selectedYear: number,
  selectedScope: BudgetScope,
): boolean {
  if (loaded === null) return false;
  return (
    loaded.year === selectedYear &&
    loaded.scenario === (selectedScope.scenario ?? 'Hovedbudsjett') &&
    loaded.budget_kind === (selectedScope.budget_kind ?? 'resultat') &&
    loaded.dimension_value_id === (selectedScope.dimension_value_id ?? null)
  );
}

/**
 * True only when the user may mutate the mounted budget grid: has write
 * permission, the current scope finished loading, and no save/copy/delete
 * request is already in flight.
 */
export function canMutateBudgetScope(params: {
  loaded: LoadedBudgetScope | null;
  selectedYear: number;
  selectedScope: BudgetScope;
  mayWrite: boolean;
  mutationInFlight: boolean;
}): boolean {
  return (
    params.mayWrite &&
    !params.mutationInFlight &&
    isBudgetScopeLoaded(params.loaded, params.selectedYear, params.selectedScope)
  );
}
