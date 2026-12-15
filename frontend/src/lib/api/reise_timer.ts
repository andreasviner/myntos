import { API_BASE_URL, json, request } from './core';

// --- Travel claims, employee outlays, and ENK kjørebok (reise) ---------------------

export type TravelClaimType = 'reiseregning' | 'utlegg' | 'kjorebok';
export type TravelClaimStatus = 'utkast' | 'godkjent' | 'bokfort' | 'utbetalt' | 'reversert';
export type TravelRateScheme = 'skatteetaten_trekkfri' | 'statens_sats';
export type TravelItemKind = 'kjoring' | 'diett' | 'nattillegg' | 'utlegg';
export type TravelDiettType =
  | 'dag_6_12'
  | 'dag_over_12'
  | 'over_hotell'
  | 'over_hybel_uten_kok'
  | 'over_hybel_med_kok'
  | 'langtransport';

export interface TravelDiettRate {
  code: TravelDiettType;
  label: string;
  tax_free: string;
  statens: string;
  excess: string;
}

export interface TravelRatesResponse {
  company_id: number;
  year: number;
  provisional: boolean;
  is_enk: boolean;
  km_tax_free: string;
  km_statens: string;
  km_excess: string;
  km_passenger_supplement: string;
  km_trailer_supplement: string;
  km_off_road_supplement: string;
  enk_km_cap: string;
  nattillegg_ulegitimert: string;
  meal_deduction_breakfast: string;
  meal_deduction_lunch: string;
  meal_deduction_dinner: string;
  diett: TravelDiettRate[];
}

export interface VehicleKmStatus {
  vehicle_reg: string | null;
  booked_km: string;
  draft_km: string;
  booked_amount: string;
  cap_km: string;
  remaining_km: string;
  percent_used: string;
  approaching_cap: boolean;
  cap_reached: boolean;
}

export interface KjorebokStatusResponse {
  company_id: number;
  year: number;
  is_enk: boolean;
  km_rate: string;
  cap_km: string;
  total_booked_km: string;
  total_draft_km: string;
  total_booked_amount: string;
  vehicles: VehicleKmStatus[];
}

export interface TravelClaimItemPayload {
  item_kind: TravelItemKind;
  occurred_on: string;
  description?: string;
  from_place?: string | null;
  to_place?: string | null;
  vehicle_reg?: string | null;
  km?: string | null;
  passengers?: number;
  trailer?: boolean;
  off_road?: boolean;
  diett_type?: TravelDiettType | null;
  quantity?: number;
  breakfast_covered?: boolean;
  lunch_covered?: boolean;
  dinner_covered?: boolean;
  gross_amount?: string | null;
  tax_code?: string | null;
  account_number?: string | null;
}

export interface CreateTravelClaimPayload {
  claim_type: TravelClaimType;
  claimant_name: string;
  employee_id?: number | null;
  title: string;
  purpose?: string | null;
  departure_at?: string | null;
  return_at?: string | null;
  destination?: string | null;
  rate_scheme?: TravelRateScheme;
  items: TravelClaimItemPayload[];
}

export interface UpdateTravelClaimPayload {
  claimant_name?: string | null;
  employee_id?: number | null;
  clear_employee_id?: boolean;
  title?: string | null;
  purpose?: string | null;
  departure_at?: string | null;
  return_at?: string | null;
  destination?: string | null;
  rate_scheme?: TravelRateScheme | null;
  items?: TravelClaimItemPayload[] | null;
}

export interface TravelClaimAttachment {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
}

export interface TravelClaimItem {
  id: number;
  line_no: number;
  item_kind: TravelItemKind;
  occurred_on: string;
  description: string;
  from_place: string | null;
  to_place: string | null;
  vehicle_reg: string | null;
  km: string | null;
  passengers: number;
  trailer: boolean;
  off_road: boolean;
  diett_type: TravelDiettType | null;
  quantity: number;
  breakfast_covered: boolean;
  lunch_covered: boolean;
  dinner_covered: boolean;
  gross_amount: string;
  tax_code: string | null;
  account_number: string;
  tax_free_amount: string;
  taxable_amount: string;
}

export interface TravelClaim {
  company_id: number;
  id: number;
  claim_number: number;
  claim_type: TravelClaimType;
  status: TravelClaimStatus;
  journal: string;
  employee_id: number | null;
  payroll_run_id: number | null;
  claimant_name: string;
  title: string;
  purpose: string | null;
  departure_at: string | null;
  return_at: string | null;
  destination: string | null;
  rate_scheme: TravelRateScheme;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  transaction_id: number | null;
  voucher_no: string | null;
  payout_transaction_id: number | null;
  payout_voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  payout_reversal_transaction_id: number | null;
  payout_reversal_voucher_no: string | null;
  approved_by_id: number | null;
  approved_by_name: string | null;
  approved_at: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  items: TravelClaimItem[];
  attachments: TravelClaimAttachment[];
}

export interface TravelClaimListResponse {
  company_id: number;
  journal: string;
  is_enk: boolean;
  claims: TravelClaim[];
}

export interface TravelClaimActionResponse {
  company_id: number;
  claim: TravelClaim;
  voucher_ids: number[];
  voucher_nos: string[];
}

export const getTravelRates = (companyId: number, year?: number): Promise<TravelRatesResponse> =>
  request<TravelRatesResponse>(
    `/api/v1/companies/${companyId}/reise/satser${year !== undefined ? `?aar=${year}` : ''}`,
  );

export const getKjorebokStatus = (
  companyId: number,
  year?: number,
): Promise<KjorebokStatusResponse> =>
  request<KjorebokStatusResponse>(
    `/api/v1/companies/${companyId}/reise/kjorebok/status${year !== undefined ? `?aar=${year}` : ''}`,
  );

export const listTravelClaims = (
  companyId: number,
  filters?: { claim_type?: TravelClaimType; status?: TravelClaimStatus; year?: number },
): Promise<TravelClaimListResponse> => {
  const params = new URLSearchParams();
  if (filters?.claim_type) params.set('type', filters.claim_type);
  if (filters?.status) params.set('status', filters.status);
  if (filters?.year !== undefined) params.set('aar', String(filters.year));
  const query = params.toString();
  return request<TravelClaimListResponse>(
    `/api/v1/companies/${companyId}/reise${query ? `?${query}` : ''}`,
  );
};

export const getTravelClaim = (companyId: number, claimId: number): Promise<TravelClaim> =>
  request<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}`);

export const createTravelClaim = (
  companyId: number,
  payload: CreateTravelClaimPayload,
): Promise<TravelClaim> => json<TravelClaim>(`/api/v1/companies/${companyId}/reise`, 'POST', payload);

export const updateTravelClaim = (
  companyId: number,
  claimId: number,
  payload: UpdateTravelClaimPayload,
): Promise<TravelClaim> =>
  json<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}`, 'PATCH', payload);

export const deleteTravelClaim = (companyId: number, claimId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/reise/${claimId}`, { method: 'DELETE' });

export const approveTravelClaim = (companyId: number, claimId: number): Promise<TravelClaim> =>
  json<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}/godkjenn`, 'POST', {});

export const bookTravelClaim = (
  companyId: number,
  claimId: number,
  postingDate?: string | null,
): Promise<TravelClaimActionResponse> =>
  json<TravelClaimActionResponse>(`/api/v1/companies/${companyId}/reise/${claimId}/bokfor`, 'POST', {
    posting_date: postingDate ?? null,
  });

export const payoutTravelClaim = (
  companyId: number,
  claimId: number,
  payload: { paid_on?: string | null; payment_method?: 'bank' | 'kontant' } = {},
): Promise<TravelClaimActionResponse> =>
  json<TravelClaimActionResponse>(
    `/api/v1/companies/${companyId}/reise/${claimId}/utbetal`,
    'POST',
    payload,
  );

export const reverseTravelClaim = (
  companyId: number,
  claimId: number,
  explanation: string,
): Promise<TravelClaimActionResponse> =>
  json<TravelClaimActionResponse>(
    `/api/v1/companies/${companyId}/reise/${claimId}/reverser`,
    'POST',
    { explanation },
  );

export const travelClaimPdfUrl = (companyId: number, claimId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/reise/${claimId}/pdf`;

export const uploadTravelClaimReceipt = (
  companyId: number,
  claimId: number,
  file: File,
): Promise<TravelClaimAttachment> => {
  const form = new FormData();
  form.append('file', file);
  return request<TravelClaimAttachment>(`/api/v1/companies/${companyId}/reise/${claimId}/vedlegg`, {
    method: 'POST',
    body: form,
  });
};

// --- Time tracking, projects and re-invoicing (timer og prosjekter) ----------------

export interface TimeProjectSummary {
  total_hours: string;
  billable_hours: string;
  unbilled_hours: string;
  billed_hours: string;
  unbilled_hours_amount: string;
  unbilled_expenses_total: string;
  unbilled_amount: string;
  budget_hours_remaining: string | null;
  unbilled_entry_count: number;
  unbilled_expense_count: number;
}

export interface TimeProject {
  id: number;
  company_id: number;
  code: string;
  name: string;
  party_id: number | null;
  party_name: string | null;
  dimension_value_id: number | null;
  dimension_label: string | null;
  default_hourly_rate: string;
  default_tax_code: string;
  budget_hours: string | null;
  active: boolean;
  created_at: string;
  summary: TimeProjectSummary;
}

export interface CreateTimeProjectPayload {
  code?: string | null;
  name: string;
  party_id?: number | null;
  dimension_value_id?: number | null;
  default_hourly_rate?: string;
  default_tax_code?: string | null;
  budget_hours?: string | null;
  active?: boolean;
}

export interface UpdateTimeProjectPayload {
  code?: string;
  name?: string;
  party_id?: number | null;
  dimension_value_id?: number | null;
  default_hourly_rate?: string;
  default_tax_code?: string;
  budget_hours?: string | null;
  active?: boolean;
}

export interface TimeEntry {
  id: number;
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  user_id: number | null;
  user_name: string | null;
  worked_on: string;
  hours: string;
  hourly_rate: string;
  amount: string;
  billable: boolean;
  activity: string;
  description: string;
  invoiced_document_id: number | null;
  invoiced_at: string | null;
  created_at: string;
}

export interface CreateTimeEntryPayload {
  project_id: number;
  worked_on: string;
  hours: string;
  hourly_rate?: string | null;
  billable?: boolean;
  activity: string;
  description?: string;
}

export interface UpdateTimeEntryPayload {
  worked_on?: string;
  hours?: string;
  hourly_rate?: string;
  billable?: boolean;
  activity?: string;
  description?: string;
}

export interface RebillExpense {
  id: number;
  company_id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  transaction_pk: number | null;
  description: string;
  cost_amount: string;
  markup_percent: string;
  billable_amount: string;
  tax_code: string;
  invoiced_document_id: number | null;
  invoiced_at: string | null;
  created_at: string;
}

export interface CreateRebillExpensePayload {
  project_id: number;
  transaction_pk?: number | null;
  description: string;
  cost_amount: string;
  markup_percent?: string;
  tax_code?: string | null;
}

export type TimeInvoiceGroupBy = 'aktivitet' | 'linje';

export interface InvoiceProjectPayload {
  group_by?: TimeInvoiceGroupBy;
  entry_ids?: number[] | null;
  expense_ids?: number[] | null;
  include_expenses?: boolean;
  include_outlay_attachments?: boolean;
  party_id?: number | null;
  delivery_date?: string | null;
  due_date?: string | null;
  note?: string | null;
}

export interface InvoiceProjectResult {
  company_id: number;
  document_id: number;
  status: string;
  buyer_name: string;
  project_id: number;
  project_code: string;
  project_name: string;
  billed_entry_count: number;
  billed_hours: string;
  billed_expense_count: number;
  net_total: string;
  vat_total: string;
  gross_total: string;
  line_count: number;
  attached_receipt_count?: number;
}

export const listTimeProjects = (
  companyId: number,
  options?: { activeOnly?: boolean },
): Promise<TimeProject[]> => {
  const query = options?.activeOnly ? '?active_only=true' : '';
  return request<TimeProject[]>(`/api/v1/companies/${companyId}/timer/prosjekter${query}`);
};

export const getTimeProjectOverview = (
  companyId: number,
  projectId: number,
): Promise<TimeProject> =>
  request<TimeProject>(`/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/oversikt`);

export const createTimeProject = (
  companyId: number,
  payload: CreateTimeProjectPayload,
): Promise<TimeProject> =>
  json<TimeProject>(`/api/v1/companies/${companyId}/timer/prosjekter`, 'POST', payload);

export const updateTimeProject = (
  companyId: number,
  projectId: number,
  payload: UpdateTimeProjectPayload,
): Promise<TimeProject> =>
  json<TimeProject>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}`,
    'PATCH',
    payload,
  );

export const deleteTimeProject = (companyId: number, projectId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/timer/prosjekter/${projectId}`, {
    method: 'DELETE',
  });

export const billTimeProject = (
  companyId: number,
  projectId: number,
  payload: InvoiceProjectPayload = {},
): Promise<InvoiceProjectResult> =>
  json<InvoiceProjectResult>(
    `/api/v1/companies/${companyId}/timer/prosjekter/${projectId}/fakturer`,
    'POST',
    payload,
  );

export const listTimeEntries = (
  companyId: number,
  options?: { projectId?: number; unbilledOnly?: boolean; billableOnly?: boolean },
): Promise<TimeEntry[]> => {
  const params = new URLSearchParams();
  if (options?.projectId !== undefined) params.set('project_id', String(options.projectId));
  if (options?.unbilledOnly) params.set('ufakturert_only', 'true');
  if (options?.billableOnly) params.set('billable_only', 'true');
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<TimeEntry[]>(`/api/v1/companies/${companyId}/timer/registreringer${suffix}`);
};

export const createTimeEntry = (
  companyId: number,
  payload: CreateTimeEntryPayload,
): Promise<TimeEntry> =>
  json<TimeEntry>(`/api/v1/companies/${companyId}/timer/registreringer`, 'POST', payload);

export const updateTimeEntry = (
  companyId: number,
  entryId: number,
  payload: UpdateTimeEntryPayload,
): Promise<TimeEntry> =>
  json<TimeEntry>(`/api/v1/companies/${companyId}/timer/registreringer/${entryId}`, 'PATCH', payload);

export const deleteTimeEntry = (companyId: number, entryId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/timer/registreringer/${entryId}`, {
    method: 'DELETE',
  });

export const listRebillExpenses = (
  companyId: number,
  options?: { projectId?: number; unbilledOnly?: boolean },
): Promise<RebillExpense[]> => {
  const params = new URLSearchParams();
  if (options?.projectId !== undefined) params.set('project_id', String(options.projectId));
  if (options?.unbilledOnly) params.set('ufakturert_only', 'true');
  const suffix = params.toString() ? `?${params.toString()}` : '';
  return request<RebillExpense[]>(`/api/v1/companies/${companyId}/timer/viderefakturering${suffix}`);
};

export const createRebillExpense = (
  companyId: number,
  payload: CreateRebillExpensePayload,
): Promise<RebillExpense> =>
  json<RebillExpense>(`/api/v1/companies/${companyId}/timer/viderefakturering`, 'POST', payload);

export const deleteRebillExpense = (companyId: number, expenseId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/timer/viderefakturering/${expenseId}`, {
    method: 'DELETE',
  });
