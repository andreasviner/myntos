/**
 * Companion API helpers for Budget Scenarios, Dimension Budgets, and
 * Balance/Liquidity Budgets (#80).
 *
 * Imports `request` and `json` from `./api` so `api.ts` remains untouched.
 */

import {
  API_BASE_URL,
  json,
  request,
  type BudgetComparisonResponse,
  type BudgetGroupMeta,
  type BudgetRow,
  type EligibleBudgetAccount,
  type VarianceTotals,
} from './api';

export type BudgetKind = 'resultat' | 'balanse' | 'likviditet';

export interface BudgetScope {
  scenario?: string;
  budget_kind?: BudgetKind;
  dimension_value_id?: number | null;
}

export interface BudgetDimensionOption {
  id: number;
  dimension_code: string;
  dimension_name: string;
  value: string;
  description: string;
  label: string;
  is_active: boolean;
}

export interface BudgetSummaryV2 {
  id: number;
  year: number;
  scenario: string;
  budget_kind: BudgetKind;
  dimension_value_id: number | null;
  dimension_label: string | null;
  name: string;
  notes: string | null;
  inntekter: string;
  kostnader: string;
  resultat: string;
  account_count: number;
  updated_at: string;
}

export interface EligibleBudgetAccountV2 extends Omit<EligibleBudgetAccount, 'side'> {
  side: 'inntekt' | 'kostnad' | 'eiendel' | 'gjeld_ek';
}

export interface BudgetRowV2 extends Omit<BudgetRow, 'side'> {
  side: 'inntekt' | 'kostnad' | 'eiendel' | 'gjeld_ek';
}

export interface BudgetListResponseV2 {
  company_id: number;
  current_year: number;
  budget_kind: BudgetKind;
  budgets: BudgetSummaryV2[];
  groups: BudgetGroupMeta[];
  accounts: EligibleBudgetAccountV2[];
  dimensions: BudgetDimensionOption[];
}

export interface BudgetResponseV2 {
  id: number;
  company_id: number;
  year: number;
  scenario: string;
  budget_kind: BudgetKind;
  dimension_value_id: number | null;
  dimension_label: string | null;
  name: string;
  notes: string | null;
  created_at: string;
  updated_at: string;
  rows: BudgetRowV2[];
  monthly_inntekter: string[];
  monthly_kostnader: string[];
  monthly_resultat: string[];
  total_inntekter: string;
  total_kostnader: string;
  total_resultat: string;
  accounts: EligibleBudgetAccountV2[];
}

export interface BudgetComparisonResponseV2 extends BudgetComparisonResponse {
  scenario: string;
  budget_kind: BudgetKind;
  dimension_value_id: number | null;
  dimension_label: string | null;
}

export interface ScenarioComparisonItem {
  budget_id: number;
  scenario: string;
  budget_kind: BudgetKind;
  dimension_value_id: number | null;
  dimension_label: string | null;
  name: string;
  notes: string | null;
  monthly_inntekter: string[];
  monthly_kostnader: string[];
  monthly_resultat: string[];
  total_inntekter: string;
  total_kostnader: string;
  total_resultat: string;
  hittil: VarianceTotals;
  ar: VarianceTotals;
}

export interface ScenarioComparisonResponse {
  company_id: number;
  year: number;
  tom_maned: number;
  scenarier: ScenarioComparisonItem[];
}

function scopeParams(scope: BudgetScope = {}, extra: Record<string, string | number | null | undefined> = {}): string {
  const params = new URLSearchParams();
  if (scope.scenario && scope.scenario.trim()) params.set('scenario', scope.scenario.trim());
  if (scope.budget_kind) params.set('budget_kind', scope.budget_kind);
  if (scope.dimension_value_id != null) {
    params.set('dimension_value_id', String(scope.dimension_value_id));
  }
  for (const [key, value] of Object.entries(extra)) {
    if (value != null && value !== '') params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

export const listBudgetsV2 = (
  companyId: number,
  budgetKind: BudgetKind = 'resultat',
): Promise<BudgetListResponseV2> =>
  request<BudgetListResponseV2>(
    `/api/v1/companies/${companyId}/budsjett?budget_kind=${encodeURIComponent(budgetKind)}`,
  );

export const getBudgetV2 = (
  companyId: number,
  year: number,
  scope: BudgetScope = {},
): Promise<BudgetResponseV2> =>
  request<BudgetResponseV2>(
    `/api/v1/companies/${companyId}/budsjett/${year}${scopeParams(scope)}`,
  );

export const upsertBudgetV2 = (
  companyId: number,
  year: number,
  payload: {
    scenario?: string;
    budget_kind?: BudgetKind;
    dimension_value_id?: number | null;
    name?: string | null;
    notes?: string | null;
    lines: Array<{
      account_number?: string | null;
      gruppe?: string | null;
      maneder?: Record<number, string> | null;
      arsbelop?: string | null;
    }>;
  },
): Promise<BudgetResponseV2> =>
  json<BudgetResponseV2>(`/api/v1/companies/${companyId}/budsjett/${year}`, 'PUT', payload);

export const copyBudgetFromPriorYearV2 = (
  companyId: number,
  year: number,
  payload: {
    scenario?: string;
    budget_kind?: BudgetKind;
    dimension_value_id?: number | null;
    justering_prosent: string;
    name?: string | null;
    notes?: string | null;
  },
): Promise<BudgetResponseV2> =>
  json<BudgetResponseV2>(
    `/api/v1/companies/${companyId}/budsjett/${year}/kopier-fra-i-fjor`,
    'POST',
    payload,
  );

export const getBudgetComparisonV2 = (
  companyId: number,
  year: number,
  throughMonth?: number | null,
  scope: BudgetScope = {},
): Promise<BudgetComparisonResponseV2> =>
  request<BudgetComparisonResponseV2>(
    `/api/v1/companies/${companyId}/budsjett/${year}/avvik${scopeParams(scope, { tom_maned: throughMonth })}`,
  );

export const compareBudgetScenarios = (
  companyId: number,
  year: number,
  options: {
    budget_kind?: BudgetKind | null;
    dimension_value_id?: number | null;
    tom_maned?: number | null;
  } = {},
): Promise<ScenarioComparisonResponse> => {
  const qs = scopeParams(
    {
      budget_kind: options.budget_kind ?? undefined,
      dimension_value_id: options.dimension_value_id ?? undefined,
    },
    { tom_maned: options.tom_maned },
  );
  return request<ScenarioComparisonResponse>(
    `/api/v1/companies/${companyId}/budsjett/${year}/scenarier${qs}`,
  );
};

export const deleteBudgetV2 = (
  companyId: number,
  year: number,
  scope: BudgetScope = {},
): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/budsjett/${year}${scopeParams(scope)}`, {
    method: 'DELETE',
  });

export const budgetPdfUrlV2 = (
  companyId: number,
  year: number,
  throughMonth?: number | null,
  scope: BudgetScope = {},
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/budsjett/${year}/pdf${scopeParams(scope, { tom_maned: throughMonth })}`;

export const budgetCsvUrlV2 = (
  companyId: number,
  year: number,
  throughMonth?: number | null,
  scope: BudgetScope = {},
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/budsjett/${year}/csv${scopeParams(scope, { tom_maned: throughMonth })}`;
