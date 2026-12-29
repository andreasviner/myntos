/**
 * Typed API client for employee timesheets (timelister), live clock-in/out
 * (stempling), overtime/flexitime, payroll transfer, and full project
 * accounting (prosjektregnskap / WIP / a-konto).
 *
 * Imports `request`, `json`, and `requestBlob` from `./api` so every call
 * passes through the company-scope wall (`assertCompanyScope`).
 */

import {
  json,
  request,
  requestBlob,
  type CreateTimeProjectPayload,
  type TimeProject,
  type UpdateTimeProjectPayload,
} from './api';

export type ProjectBillingType = 'timepris' | 'fastpris';

export interface ExtendedTimeProject extends TimeProject {
  billing_type: ProjectBillingType;
  fixed_price_amount: string | null;
  budget_amount_nok: string | null;
  parent_project_id: number | null;
  parent_project_code: string | null;
  progress_percent: string;
}

export interface ExtendedCreateTimeProjectPayload extends CreateTimeProjectPayload {
  billing_type?: ProjectBillingType;
  fixed_price_amount?: string | null;
  budget_amount_nok?: string | null;
  parent_project_id?: number | null;
  progress_percent?: string;
}

export interface ExtendedUpdateTimeProjectPayload extends UpdateTimeProjectPayload {
  billing_type?: ProjectBillingType;
  fixed_price_amount?: string | null;
  budget_amount_nok?: string | null;
  parent_project_id?: number | null;
  progress_percent?: string;
}

export interface MilestoneInvoiceItem {
  id: number;
  sales_document_id: number;
  document_number: string | null;
  status: string;
  description: string;
  percent_billed: string | null;
  amount_nok: string;
  created_at: string;
}

export interface ProjectAccountBreakdown {
  account_number: string;
  account_description: string;
  account_type: 'inntekt' | 'kostnad';
  amount_nok: string;
  voucher_count: number;
}

export interface ProjectProfitability {
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  party_id: number | null;
  party_name: string | null;
  billing_type: ProjectBillingType;
  active: boolean;
  parent_project_id: number | null;
  parent_project_code: string | null;
  sub_project_count: number;
  included_project_ids: number[];
  year?: number | null;
  available_years?: number[];
  fixed_price_amount: string | null;
  progress_percent: string;
  budget_hours: string | null;
  budget_hours_remaining: string | null;
  budget_amount_nok: string | null;
  budget_nok_remaining: string | null;
  total_hours: string;
  billable_hours: string;
  unbilled_hours: string;
  billed_hours: string;
  total_duration_seconds?: number;
  total_duration_display?: string;
  billable_duration_seconds?: number;
  unbilled_duration_seconds?: number;
  billed_duration_seconds?: number;
  billed_revenue_nok: string;
  draft_billed_nok: string;
  gl_dimension_revenue_nok?: string;
  unbilled_wip_nok: string;
  total_revenue_nok: string;
  internal_labor_cost_nok: string;
  rebill_expenses_cost_nok: string;
  gl_dimension_expenses_nok: string;
  direct_expenses_nok: string;
  total_cost_nok: string;
  gross_margin_nok: string;
  gross_margin_percent: string | null;
  gl_revenue_total_nok?: string;
  gl_cost_total_nok?: string;
  gl_result_nok?: string;
  accounts?: ProjectAccountBreakdown[];
  remaining_contract_value_nok: string | null;
  milestone_invoices: MilestoneInvoiceItem[];
}

export interface BillMilestonePayload {
  percent?: string | null;
  amount_nok?: string | null;
  description?: string | null;
  party_id?: number | null;
  delivery_date?: string | null;
  due_date?: string | null;
  note?: string | null;
  update_progress?: boolean;
  allow_exceed_contract?: boolean;
}

export interface BillMilestoneResult {
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  milestone_id: number;
  document_id: number;
  status: string;
  buyer_name: string;
  description: string;
  percent_billed: string | null;
  net_total: string;
  vat_total: string;
  gross_total: string;
  remaining_contract_value_nok: string;
  progress_percent: string;
}

// --- Extended projects & entries -----------------------------------------------------

export const listExtendedTimeProjects = (
  companyId: number,
  options?: { activeOnly?: boolean },
): Promise<ExtendedTimeProject[]> => {
  const query = options?.activeOnly ? '?active_only=true' : '';
  return request<ExtendedTimeProject[]>(`/api/v1/companies/${companyId}/timer/prosjekter${query}`);
};

export const createExtendedTimeProject = (
  companyId: number,
  payload: ExtendedCreateTimeProjectPayload,
): Promise<ExtendedTimeProject> =>
  json<ExtendedTimeProject>(`/api/v1/companies/${companyId}/timer/prosjekter`, 'POST', payload);

export const updateExtendedTimeProject = (
  companyId: number,
  projectId: number,
  payload: ExtendedUpdateTimeProjectPayload,
): Promise<ExtendedTimeProject> =>
  json<ExtendedTimeProject>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}`,
    'PATCH',
    payload,
  );

// --- Project profitability, WIP, CSV & fixed-price a-konto ---------------------------

export const getProjectProfitability = (
  companyId: number,
  projectId: number,
  options?: { includeSubprojects?: boolean; year?: number | null },
): Promise<ProjectProfitability> => {
  const params = new URLSearchParams();
  if (options?.includeSubprojects) params.set('include_subprojects', 'true');
  if (options?.year != null) params.set('aar', String(options.year));
  const qs = params.toString();
  return request<ProjectProfitability>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/lonnsomhet${qs ? `?${qs}` : ''}`,
  );
};

export const downloadProjectProfitabilityCsv = (
  companyId: number,
  options?: { activeOnly?: boolean },
): Promise<Blob> => {
  const query = options?.activeOnly ? '?active_only=true' : '';
  return requestBlob(
    `/api/v1/companies/${companyId}/timer/prosjekter/lonnsomhet.csv${query}`,
    { cache: 'no-store' },
  );
};

export const billFixedPriceMilestone = (
  companyId: number,
  projectId: number,
  payload: BillMilestonePayload,
): Promise<BillMilestoneResult> =>
  json<BillMilestoneResult>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/akonto-faktura`,
    'POST',
    payload,
  );
