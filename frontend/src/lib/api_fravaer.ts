/**
 * Typed API client for vacation, sick leave, absence management (`/fravaer/`)
 * and NAV Inntektsmelding XML/PDF export.
 *
 * Uses `request`, `json`, and `requestBlob` from `./api` so every company-scoped
 * call inherits Myntos's consistency wall (`assertCompanyScope`) and credentials.
 */

import { json, request, requestBlob } from './api';

export type AbsenceKind =
  | 'ferie'
  | 'egenmelding'
  | 'sykemelding'
  | 'omsorgsdager'
  | 'foreldrepermisjon'
  | 'ulonnet_permisjon'
  | 'avspasering';

export type AbsenceStatus = 'utkast' | 'sokt' | 'godkjent' | 'avslatt' | 'kansellert';

export type InntektsmeldingYtelse =
  | 'sykepenger'
  | 'foreldrepenger'
  | 'svangerskapspenger'
  | 'pleiepenger'
  | 'omsorgspenger';

export type InntektsmeldingStatus = 'utkast' | 'klar' | 'sendt_manuelt';

export type FollowupMilestoneStatus = 'forfalt' | 'snart' | 'kommende';

export interface VacationBalance {
  company_id: number;
  employee_id: number;
  employee_name: string;
  employee_number: string | null;
  fnr_masked: string;
  birth_date: string | null;
  is_age_60_plus: boolean;
  year: number;
  statutory_days: number;
  extra_days: number;
  entitled_days: number;
  transferred_days: number;
  total_available_days: string;
  used_days: string;
  planned_days: string;
  remaining_days: string;
  has_custom_entitlement: boolean;
}

export interface VacationBalanceListResponse {
  company_id: number;
  year: number;
  total_entitled_days: number;
  total_transferred_days: number;
  total_used_days: string;
  total_planned_days: string;
  total_remaining_days: string;
  balances: VacationBalance[];
}

export interface UpsertVacationEntitlementPayload {
  employee_id: number;
  year: number;
  statutory_days?: number | null;
  transferred_days: number;
  extra_days: number;
}

export interface AbsenceRecord {
  company_id: number;
  id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  kind: AbsenceKind;
  status: AbsenceStatus;
  start_date: string;
  end_date: string;
  calendar_days: number;
  workdays: string;
  degree_percent: string;
  employer_period_days: number;
  nav_period_days: number;
  notes: string | null;
  requested_by_user_id: number | null;
  approved_by_user_id: number | null;
  approved_at: string | null;
  rejection_reason: string | null;
  nav_refund_claim_id: number | null;
  created_at: string;
}

export interface AbsenceListResponse {
  company_id: number;
  pending_count: number;
  active_sick_count: number;
  items: AbsenceRecord[];
}

export interface CreateAbsencePayload {
  employee_id: number;
  kind: AbsenceKind;
  start_date: string;
  end_date: string;
  status?: 'utkast' | 'sokt';
  workdays?: string | null;
  degree_percent?: string;
  notes?: string | null;
}

export interface UpdateAbsencePayload {
  kind?: AbsenceKind;
  start_date?: string;
  end_date?: string;
  workdays?: string | null;
  recalculate_workdays?: boolean;
  degree_percent?: string;
  notes?: string | null;
  clear_notes?: boolean;
  status?: AbsenceStatus;
}

export interface CreateNavRefundFromAbsencePayload {
  refund_amount?: string | null;
  feriepenger_refund_amount?: string;
  booked_date?: string | null;
  reference?: string | null;
  note?: string | null;
}

export interface AbsenceNavRefundResponse {
  company_id: number;
  absence: AbsenceRecord;
  nav_refund_claim_id: number;
  kind: string;
  period_from: string;
  period_to: string;
  booked_date: string;
  refund_amount: string;
  feriepenger_refund_amount: string;
  total_refund_amount: string;
  aga_refund_amount: string;
  accrual_voucher_id: number | null;
  status: string;
}

export interface FollowupMilestone {
  code: string;
  title: string;
  legal_ref: string;
  due_date: string;
  days_until_due: number;
  status: FollowupMilestoneStatus;
  action_hint: string;
}

export interface SickLeaveFollowupCase {
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  latest_absence_id: number;
  kind: AbsenceKind;
  status: AbsenceStatus;
  degree_percent: string;
  first_absence_day: string;
  current_end_date: string;
  days_sick: number;
  employer_period_end: string;
  requires_inntektsmelding: boolean;
  has_nav_refund_claim: boolean;
  next_milestone_code: string | null;
  next_milestone_due_date: string | null;
  milestones: FollowupMilestone[];
}

export interface SickLeaveFollowupListResponse {
  company_id: number;
  as_of: string;
  overdue_milestone_count: number;
  upcoming_within_7d_count: number;
  cases: SickLeaveFollowupCase[];
}

export interface InntektsmeldingDraft {
  company_id: number;
  id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  absence_record_id: number | null;
  ytelse: InntektsmeldingYtelse;
  first_absence_day: string;
  employer_period_start: string | null;
  employer_period_end: string | null;
  calculated_monthly_income: string;
  overridden_monthly_income: string | null;
  effective_monthly_income: string;
  monthly_6g_cap: string;
  income_basis_note: string | null;
  employer_requests_refund: boolean;
  refund_amount_monthly: string;
  naturalytelser_dropped_monthly: string;
  status: InntektsmeldingStatus;
  created_at: string;
}

export interface InntektsmeldingListResponse {
  company_id: number;
  items: InntektsmeldingDraft[];
}

export interface CreateInntektsmeldingPayload {
  employee_id: number;
  absence_record_id?: number | null;
  ytelse: InntektsmeldingYtelse;
  first_absence_day?: string | null;
  employer_period_start?: string | null;
  employer_period_end?: string | null;
  overridden_monthly_income?: string | null;
  employer_requests_refund: boolean;
  refund_amount_monthly?: string | null;
  naturalytelser_dropped_monthly?: string;
}

export interface UpdateInntektsmeldingPayload {
  employer_period_start?: string | null;
  employer_period_end?: string | null;
  clear_employer_period?: boolean;
  overridden_monthly_income?: string | null;
  clear_overridden_monthly_income?: boolean;
  employer_requests_refund?: boolean;
  refund_amount_monthly?: string | null;
  naturalytelser_dropped_monthly?: string | null;
  status?: InntektsmeldingStatus;
}

export const listVacationBalances = (
  companyId: number,
  year?: number,
): Promise<VacationBalanceListResponse> => {
  const qs = year !== undefined ? `?year=${year}` : '';
  return request<VacationBalanceListResponse>(
    `/api/v1/companies/${companyId}/fravaer/feriesaldo${qs}`,
  );
};

export const upsertVacationEntitlement = (
  companyId: number,
  payload: UpsertVacationEntitlementPayload,
): Promise<VacationBalance> =>
  json<VacationBalance>(`/api/v1/companies/${companyId}/fravaer/feriesaldo`, 'PUT', payload);

export const listAbsences = (
  companyId: number,
  filters: {
    employee_id?: number;
    kind?: string;
    status?: string;
    year?: number;
  } = {},
): Promise<AbsenceListResponse> => {
  const params = new URLSearchParams();
  if (filters.employee_id !== undefined) params.set('employee_id', String(filters.employee_id));
  if (filters.kind) params.set('kind', filters.kind);
  if (filters.status) params.set('status', filters.status);
  if (filters.year !== undefined) params.set('year', String(filters.year));
  const qs = params.toString();
  return request<AbsenceListResponse>(
    `/api/v1/companies/${companyId}/fravaer/registreringer${qs ? `?${qs}` : ''}`,
  );
};

export const createAbsence = (
  companyId: number,
  payload: CreateAbsencePayload,
): Promise<AbsenceRecord> =>
  json<AbsenceRecord>(`/api/v1/companies/${companyId}/fravaer/registreringer`, 'POST', payload);

export const updateAbsence = (
  companyId: number,
  absenceId: number,
  payload: UpdateAbsencePayload,
): Promise<AbsenceRecord> =>
  json<AbsenceRecord>(
    `/api/v1/companies/${companyId}/fravaer/registreringer/${absenceId}`,
    'PATCH',
    payload,
  );

export const deleteAbsence = (companyId: number, absenceId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/fravaer/registreringer/${absenceId}`, {
    method: 'DELETE',
  });

export const approveAbsence = (companyId: number, absenceId: number): Promise<AbsenceRecord> =>
  request<AbsenceRecord>(
    `/api/v1/companies/${companyId}/fravaer/registreringer/${absenceId}/godkjenn`,
    { method: 'POST' },
  );

export const rejectAbsence = (
  companyId: number,
  absenceId: number,
  reason: string,
): Promise<AbsenceRecord> =>
  json<AbsenceRecord>(
    `/api/v1/companies/${companyId}/fravaer/registreringer/${absenceId}/avvis`,
    'POST',
    { reason },
  );

export const createNavRefundFromAbsence = (
  companyId: number,
  absenceId: number,
  payload: CreateNavRefundFromAbsencePayload = {},
): Promise<AbsenceNavRefundResponse> =>
  json<AbsenceNavRefundResponse>(
    `/api/v1/companies/${companyId}/fravaer/registreringer/${absenceId}/nav-refusjon`,
    'POST',
    payload,
  );

export const listSickLeaveFollowups = (
  companyId: number,
  asOf?: string,
): Promise<SickLeaveFollowupListResponse> => {
  const qs = asOf ? `?as_of=${encodeURIComponent(asOf)}` : '';
  return request<SickLeaveFollowupListResponse>(
    `/api/v1/companies/${companyId}/fravaer/oppfolging${qs}`,
  );
};

export const listInntektsmeldingDrafts = (
  companyId: number,
  filters: { employee_id?: number; status?: string } = {},
): Promise<InntektsmeldingListResponse> => {
  const params = new URLSearchParams();
  if (filters.employee_id !== undefined) params.set('employee_id', String(filters.employee_id));
  if (filters.status) params.set('status', filters.status);
  const qs = params.toString();
  return request<InntektsmeldingListResponse>(
    `/api/v1/companies/${companyId}/fravaer/inntektsmelding${qs ? `?${qs}` : ''}`,
  );
};

export const createInntektsmeldingDraft = (
  companyId: number,
  payload: CreateInntektsmeldingPayload,
): Promise<InntektsmeldingDraft> =>
  json<InntektsmeldingDraft>(
    `/api/v1/companies/${companyId}/fravaer/inntektsmelding`,
    'POST',
    payload,
  );

export const updateInntektsmeldingDraft = (
  companyId: number,
  draftId: number,
  payload: UpdateInntektsmeldingPayload,
): Promise<InntektsmeldingDraft> =>
  json<InntektsmeldingDraft>(
    `/api/v1/companies/${companyId}/fravaer/inntektsmelding/${draftId}`,
    'PATCH',
    payload,
  );

export const downloadInntektsmeldingXml = (companyId: number, draftId: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/fravaer/inntektsmelding/${draftId}/xml`);

export const downloadInntektsmeldingPdf = (companyId: number, draftId: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/fravaer/inntektsmelding/${draftId}/pdf`);
