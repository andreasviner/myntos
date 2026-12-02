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
  type CreateTimeEntryPayload,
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

export interface ExtendedCreateTimeEntryPayload extends CreateTimeEntryPayload {
  employee_id?: number | null;
  started_at?: string | null;
  ended_at?: string | null;
  break_minutes?: number;
  entry_kind?: TimeEntryKind;
}

export interface EmployeeTimeSettings {
  company_id: number;
  employee_id: number;
  employee_name: string;
  normal_hours_per_week: string;
  internal_cost_rate: string;
  overtime_50_rate: string | null;
  overtime_100_rate: string | null;
  hourly_wage_rate: string | null;
  flexitime_opening_hours: string;
  is_persisted: boolean;
  updated_at: string | null;
}

export interface UpsertEmployeeTimeSettingsPayload {
  normal_hours_per_week: string;
  internal_cost_rate: string;
  overtime_50_rate?: string | null;
  overtime_100_rate?: string | null;
  hourly_wage_rate?: string | null;
  flexitime_opening_hours: string;
}

export interface ActiveClock {
  id: number;
  company_id: number;
  user_id: number | null;
  employee_id: number | null;
  employee_name: string | null;
  project_id: number;
  project_code: string;
  project_name: string;
  activity: string;
  description: string;
  billable: boolean;
  entry_kind: TimeEntryKind;
  started_at: string;
}

export interface ActiveClockStatus {
  company_id: number;
  clock: ActiveClock | null;
}

export interface StartClockPayload {
  project_id: number;
  activity: string;
  description?: string;
  billable?: boolean;
  employee_id?: number | null;
  entry_kind?: TimeEntryKind;
}

export interface StopClockPayload {
  clock_id?: number | null;
  employee_id?: number | null;
  break_minutes?: number;
  activity?: string | null;
  description?: string | null;
  billable?: boolean | null;
  entry_kind?: TimeEntryKind | null;
  hourly_rate?: string | null;
}

export interface TimesheetHoursBreakdown {
  total_worked_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  entry_count: number;
}

export interface TimesheetPeriod {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  period_start: string;
  period_end: string;
  status: TimesheetStatus;
  submitted_at: string | null;
  submitted_by_user_id: number | null;
  submitted_by_name: string | null;
  approved_at: string | null;
  approved_by_user_id: number | null;
  approved_by_name: string | null;
  rejection_reason: string | null;
  payroll_run_id: number | null;
  created_at: string;
  hours: TimesheetHoursBreakdown;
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

export interface WeeklyTimesheet {
  company_id: number;
  employee_id: number | null;
  employee_name: string | null;
  iso_year: number;
  iso_week: number;
  week_start: string;
  week_end: string;
  normal_hours_per_week: string;
  total_worked_hours: string;
  normal_hours: string;
  overtime_50_hours: string;
  overtime_100_hours: string;
  evening_weekend_hours: string;
  avspasering_hours: string;
  delta_vs_normal_hours: string;
  week_flex_delta_hours: string;
  flexitime_opening_hours: string;
  flexitime_balance_hours: string;
  period: TimesheetPeriod | null;
  days: WeeklyDaySummary[];
}

export interface SubmitTimesheetPeriodPayload {
  employee_id: number;
  period_start: string;
  period_end: string;
}

export interface TransferTimesheetToPayrollPayload {
  payroll_run_id?: number | null;
  year?: number | null;
  month?: number | null;
  include_normal_hours?: boolean | null;
}

export interface TransferredVariableLine {
  kind: string;
  description: string;
  hours: string;
  rate: string;
  amount: string;
}

export interface TransferTimesheetToPayrollResult {
  company_id: number;
  period_id: number;
  employee_id: number;
  employee_name: string;
  payroll_run_id: number;
  payroll_period: string;
  created_new_draft: boolean;
  transferred_entry_count: number;
  variable_lines: TransferredVariableLine[];
  total_transferred_amount: string;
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

export const listExtendedTimeEntries = (
  companyId: number,
  options?: {
    projectId?: number;
    employeeId?: number;
    entryKind?: TimeEntryKind;
    unbilledOnly?: boolean;
    billableOnly?: boolean;
  },
): Promise<ExtendedTimeEntry[]> => {
  const params = new URLSearchParams();
  if (options?.projectId !== undefined) params.set('project_id', String(options.projectId));
  if (options?.employeeId !== undefined) params.set('employee_id', String(options.employeeId));
  if (options?.entryKind !== undefined) params.set('entry_kind', options.entryKind);
  if (options?.unbilledOnly) params.set('ufakturert_only', 'true');
  if (options?.billableOnly) params.set('billable_only', 'true');
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<ExtendedTimeEntry[]>(
    `/api/v1/companies/${companyId}/timer/registreringer${suffix}`,
  );
};

export const createExtendedTimeEntry = (
  companyId: number,
  payload: ExtendedCreateTimeEntryPayload,
): Promise<ExtendedTimeEntry> =>
  json<ExtendedTimeEntry>(`/api/v1/companies/${companyId}/timer/registreringer`, 'POST', payload);

// --- Employee time & cost settings ---------------------------------------------------

export const getEmployeeTimeSettings = (
  companyId: number,
  employeeId: number,
): Promise<EmployeeTimeSettings> =>
  request<EmployeeTimeSettings>(
    `/api/v1/companies/${companyId}/timer/ansatt-innstillinger/${employeeId}`,
  );

export const upsertEmployeeTimeSettings = (
  companyId: number,
  employeeId: number,
  payload: UpsertEmployeeTimeSettingsPayload,
): Promise<EmployeeTimeSettings> =>
  json<EmployeeTimeSettings>(
    `/api/v1/companies/${companyId}/timer/ansatt-innstillinger/${employeeId}`,
    'PUT',
    payload,
  );

// --- Live clock-in / clock-out (stempling) -------------------------------------------

export const getActiveClock = (
  companyId: number,
  employeeId?: number | null,
): Promise<ActiveClockStatus> => {
  const query = employeeId ? `?employee_id=${employeeId}` : '';
  return request<ActiveClockStatus>(`/api/v1/companies/${companyId}/timer/stempling${query}`);
};

export const startClock = (
  companyId: number,
  payload: StartClockPayload,
): Promise<ActiveClock> =>
  json<ActiveClock>(`/api/v1/companies/${companyId}/timer/stempling/start`, 'POST', payload);

export const stopClock = (
  companyId: number,
  payload: StopClockPayload = {},
): Promise<ExtendedTimeEntry> =>
  json<ExtendedTimeEntry>(`/api/v1/companies/${companyId}/timer/stempling/stopp`, 'POST', payload);

// --- Weekly grid & timesheet periods -------------------------------------------------

export const getWeeklyTimesheet = (
  companyId: number,
  options?: { dato?: string; employeeId?: number | null },
): Promise<WeeklyTimesheet> => {
  const params = new URLSearchParams();
  if (options?.dato) params.set('dato', options.dato);
  if (options?.employeeId) params.set('employee_id', String(options.employeeId));
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<WeeklyTimesheet>(`/api/v1/companies/${companyId}/timer/timelister/uke${suffix}`);
};

export const listTimesheetPeriods = (
  companyId: number,
  options?: { employeeId?: number; status?: TimesheetStatus },
): Promise<TimesheetPeriod[]> => {
  const params = new URLSearchParams();
  if (options?.employeeId !== undefined) params.set('employee_id', String(options.employeeId));
  if (options?.status !== undefined) params.set('status', options.status);
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<TimesheetPeriod[]>(
    `/api/v1/companies/${companyId}/timer/timelister/perioder${suffix}`,
  );
};

export const submitTimesheetPeriod = (
  companyId: number,
  payload: SubmitTimesheetPeriodPayload,
): Promise<TimesheetPeriod> =>
  json<TimesheetPeriod>(`/api/v1/companies/${companyId}/timer/timelister/perioder`, 'POST', payload);

export const approveTimesheetPeriod = (
  companyId: number,
  periodId: number,
): Promise<TimesheetPeriod> =>
  request<TimesheetPeriod>(
    `/api/v1/companies/${companyId}/timer/timelister/perioder/${periodId}/godkjenn`,
    { method: 'POST' },
  );

export const rejectTimesheetPeriod = (
  companyId: number,
  periodId: number,
  reason: string,
): Promise<TimesheetPeriod> =>
  json<TimesheetPeriod>(
    `/api/v1/companies/${companyId}/timer/timelister/perioder/${periodId}/avvis`,
    'POST',
    { reason },
  );

export const transferTimesheetToPayroll = (
  companyId: number,
  periodId: number,
  payload: TransferTimesheetToPayrollPayload = {},
): Promise<TransferTimesheetToPayrollResult> =>
  json<TransferTimesheetToPayrollResult>(
    `/api/v1/companies/${companyId}/timer/timelister/perioder/${periodId}/overfor-lonn`,
    'POST',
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
