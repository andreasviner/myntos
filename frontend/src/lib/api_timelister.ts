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
  type TimeEntry,
  type TimeProject,
  type UpdateTimeProjectPayload,
} from './api';

export type ProjectBillingType = 'timepris' | 'fastpris';
export type TimeEntryKind =
  | 'normal'
  | 'overtid_50'
  | 'overtid_100'
  | 'kveld_helg'
  | 'avspasering';
export type TimesheetStatus =
  | 'utkast'
  | 'innsendt'
  | 'godkjent'
  | 'avvist'
  | 'overfort_lonn';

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

export interface ExtendedTimeEntry extends TimeEntry {
  employee_id: number | null;
  employee_name: string | null;
  started_at: string | null;
  ended_at: string | null;
  break_minutes: number;
  entry_kind: TimeEntryKind;
  timesheet_period_id: number | null;
  payroll_run_id: number | null;
}

export interface WeeklyDaySummary {
  worked_on: string;
  weekday_index: number;
  expected_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  total_worked_hours: string;
  flex_delta_hours: string;
  entries: ExtendedTimeEntry[];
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
  billed_revenue_nok: string;
  draft_billed_nok: string;
  unbilled_wip_nok: string;
  total_revenue_nok: string;
  internal_labor_cost_nok: string;
  rebill_expenses_cost_nok: string;
  gl_dimension_expenses_nok: string;
  direct_expenses_nok: string;
  total_cost_nok: string;
  gross_margin_nok: string;
  gross_margin_percent: string | null;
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
  options?: { includeSubprojects?: boolean },
): Promise<ProjectProfitability> => {
  const query = options?.includeSubprojects ? '?include_subprojects=true' : '';
  return request<ProjectProfitability>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/lonnsomhet${query}`,
  );
};

export const downloadProjectProfitabilityCsv = (
  companyId: number,
  options?: { activeOnly?: boolean },
): Promise<Blob> => {
  const query = options?.activeOnly ? '?active_only=true' : '';
  return requestBlob(
    `/api/v1/companies/${companyId}/timer/prosjekter/lonnsomhet.csv${query}`,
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
