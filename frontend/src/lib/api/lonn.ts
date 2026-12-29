import { currentLanguage } from '../i18n';
import { API_BASE_URL, json, queryString, request, requestBlob } from './core';

// --- Payroll (lønn) and A-melding (A02/A03/A07) ----------------------------------------

export interface PayrollSettings {
  company_id: number;
  underenhet_orgnr: string | null;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  default_feriepenger_rate: string;
  otp_rate: string;
  otp_provider_name: string | null;
  otp_provider_orgnr: string | null;
  default_payday_day: number;
  show_manual_tax_withholding?: boolean;
  skatteetaten_payment_account: string;
  pii_configured: boolean;
  skattekort_available: boolean;
  systembruker_skattekort_klar: boolean;
  updated_at: string;
}

export interface UpdatePayrollSettingsPayload {
  underenhet_orgnr?: string | null;
  aga_zone: string;
  aga_beregningsregel: string;
  default_feriepenger_rate: string;
  otp_rate: string;
  otp_provider_name?: string | null;
  otp_provider_orgnr?: string | null;
  default_payday_day: number;
  show_manual_tax_withholding?: boolean;
}

export interface Employment {
  id: number;
  employee_id: number;
  arbeidsforhold_id: string;
  employment_type: string;
  start_date: string;
  end_date: string | null;
  end_reason: string | null;
  occupation_code: string | null;
  fte_percent: string;
  hours_per_week: string;
  salary_type: string;
  monthly_salary: string;
  remuneration_type: string;
  working_time_scheme: string;
  is_primary: boolean;
}

export interface EmployeeTaxCard {
  year: number;
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_frikort_brukt: string;
  skattekort_source: string | null;
  skattekort_fetched_at: string | null;
}

export interface Employee {
  id: number;
  employee_number: string | null;
  full_name: string;
  email: string | null;
  bank_account: string | null;
  fnr_masked: string;
  birth_date: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  country_code: string;
  feriepenger_rate: string | null;
  skattekort_type: string;
  skattekort_year: number | null;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_frikort_brukt: string;
  skattekort_source: string | null;
  skattekort_fetched_at: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  is_active: boolean;
  employments: Employment[];
  tax_cards?: EmployeeTaxCard[];
}

export interface CreateEmployeePayload {
  full_name: string;
  fnr: string;
  employee_number?: string | null;
  email?: string | null;
  bank_account?: string | null;
  birth_date?: string | null;
  address_line?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country_code?: string;
  feriepenger_rate?: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
}

export interface UpdateEmployeePayload {
  full_name?: string | null;
  employee_number?: string | null;
  email?: string | null;
  bank_account?: string | null;
  birth_date?: string | null;
  address_line?: string | null;
  postal_code?: string | null;
  city?: string | null;
  country_code?: string | null;
  feriepenger_rate?: string | null;
  clear_feriepenger_rate?: boolean;
  extra_tax_amount?: string | null;
  clear_extra_tax_amount?: boolean;
  extra_tax_min_percent?: string | null;
  clear_extra_tax_min_percent?: boolean;
  is_active?: boolean | null;
}

export interface ManualSkattekortPayload {
  skattekort_type: string;
  year: number;
  tabellnummer?: string | null;
  prosent?: string | null;
  frikort_belop?: string | null;
  frikort_brukt?: string | null;
}

export interface FetchSkattekortResponse {
  year: number;
  updated_count: number;
  employees: Employee[];
}

export interface CreateEmploymentPayload {
  start_date: string;
  monthly_salary: string;
  arbeidsforhold_id?: string | null;
  employment_type?: string;
  end_date?: string | null;
  end_reason?: string | null;
  occupation_code?: string | null;
  fte_percent?: string;
  hours_per_week?: string;
  salary_type?: string;
  remuneration_type?: string;
  working_time_scheme?: string;
  is_primary?: boolean;
}

export interface UpdateEmploymentPayload {
  start_date?: string | null;
  monthly_salary?: string | null;
  fte_percent?: string | null;
  hours_per_week?: string | null;
  occupation_code?: string | null;
  salary_type?: string | null;
  remuneration_type?: string | null;
  end_date?: string | null;
  clear_end_date?: boolean;
  end_reason?: string | null;
  is_primary?: boolean | null;
}

export interface PayrollLineOverridePayload {
  employee_id: number;
  base_salary?: string | null;
  bonus?: string;
  other_taxable?: string;
  vacation_deduction?: string;
  holiday_pay_payout?: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  target_forskuddstrekk?: string | null;
}

export interface PayrollDraftLineOverridePayload {
  employee_id: number;
  base_salary?: string | null;
  bonus?: string | null;
  other_taxable?: string | null;
  vacation_deduction?: string | null;
  holiday_pay_payout?: string | null;
  extra_tax_amount?: string | null;
  extra_tax_min_percent?: string | null;
  clear_extra_tax_amount_override?: boolean;
  clear_extra_tax_min_percent_override?: boolean;
  target_forskuddstrekk?: string | null;
  clear_target_forskuddstrekk_override?: boolean;
}

export type PayrollVariableKind =
  | 'timelonn'
  | 'overtid'
  | 'bonus'
  | 'provisjon'
  | 'tillegg'
  | 'trekk';

export interface PayrollVariableLinePayload {
  employee_id: number;
  kind: PayrollVariableKind;
  description?: string;
  hours?: string | null;
  rate?: string | null;
  amount?: string | null;
  feriepenger_eligible?: boolean | null;
  is_net_deduction?: boolean;
}

export interface PayrollVariableLine {
  id: number | null;
  employee_id: number;
  kind: PayrollVariableKind;
  description: string;
  hours: string | null;
  rate: string | null;
  amount: string;
  feriepenger_eligible: boolean;
  is_net_deduction: boolean;
}

export interface ReadyTravelClaim {
  id: number;
  claim_number: number;
  claim_type: string;
  status: string;
  employee_id: number | null;
  matched_employee_id: number | null;
  matched_employee_name: string | null;
  claimant_name: string;
  title: string;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  km_total: string;
  taxable_km_excess: string;
  taxable_diett_excess: string;
  is_booked: boolean;
}

export interface LinkedTravelClaim {
  id: number;
  claim_number: number;
  claim_type: string;
  status: string;
  employee_id: number | null;
  claimant_name: string;
  title: string;
  total_amount: string;
  tax_free_amount: string;
  taxable_amount: string;
  is_booked: boolean;
}

export interface PayrollRunInputPayload {
  year: number;
  month: number;
  payday?: string | null;
  is_june_settlement?: boolean;
  halv_skatt?: boolean;
  draft_run_id?: number | null;
  overrides?: PayrollLineOverridePayload[];
  variable_lines?: PayrollVariableLinePayload[];
  travel_claim_ids?: number[];
}

export interface UpdatePayrollRunDraftPayload {
  payday?: string | null;
  is_june_settlement?: boolean;
  halv_skatt?: boolean;
  overrides?: PayrollDraftLineOverridePayload[];
  variable_lines?: PayrollVariableLinePayload[];
  travel_claim_ids?: number[];
}

export interface PlannedVoucherLine {
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}

export interface PayrollRunLine {
  id: number;
  employee_id: number;
  employment_id: number | null;
  employee_name: string;
  fnr_masked: string;
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  base_salary: string;
  bonus: string;
  other_taxable: string;
  vacation_deduction: string;
  holiday_pay_payout: string;
  travel_tax_free: string;
  travel_taxable: string;
  net_deduction: string;
  gross_salary: string;
  forskuddstrekk: string;
  extra_forskuddstrekk?: string;
  extra_tax_override_amount?: string | null;
  extra_tax_override_min_percent?: string | null;
  target_forskuddstrekk_override?: string | null;
  net_pay: string;
  feriepenger_basis: string;
  feriepenger_rate: string;
  feriepenger_accrued: string;
  aga_basis: string;
  aga_amount: string;
  aga_feriepenger_accrued: string;
  otp_basis: string;
  otp_amount: string;
  has_payslip_pdf: boolean;
  variable_lines: PayrollVariableLine[];
}

export interface PayrollPreviewLine {
  employee_id: number;
  employment_id: number | null;
  employee_name: string;
  fnr_masked: string;
  skattekort_type: string;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  base_salary: string;
  bonus: string;
  other_taxable: string;
  vacation_deduction: string;
  holiday_pay_payout: string;
  travel_tax_free: string;
  travel_taxable: string;
  net_deduction: string;
  gross_salary: string;
  forskuddstrekk: string;
  extra_forskuddstrekk?: string;
  extra_tax_override_amount?: string | null;
  extra_tax_override_min_percent?: string | null;
  target_forskuddstrekk_override?: string | null;
  net_pay: string;
  feriepenger_basis: string;
  feriepenger_rate: string;
  feriepenger_accrued: string;
  aga_basis: string;
  aga_amount: string;
  aga_feriepenger_accrued: string;
  otp_basis: string;
  otp_amount: string;
  variable_lines: PayrollVariableLine[];
}

export interface PayrollPreview {
  year: number;
  month: number;
  period: string;
  payday: string;
  is_june_settlement: boolean;
  halv_skatt: boolean;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  otp_rate: string;
  forskuddstrekk_due_date: string;
  aga_due_date: string;
  skatteetaten_payment_account: string;
  total_gross: string;
  total_holiday_pay_payout: string;
  total_vacation_deduction: string;
  total_forskuddstrekk: string;
  total_net: string;
  total_aga: string;
  total_feriepenger_accrued: string;
  total_aga_feriepenger_accrued: string;
  total_otp: string;
  total_travel_tax_free: string;
  total_travel_taxable: string;
  total_net_deduction: string;
  lines: PayrollPreviewLine[];
  voucher_lines: PlannedVoucherLine[];
  travel_claims: LinkedTravelClaim[];
  warnings: string[];
}

export interface PayrollRunPaymentItemStatus {
  account_number: string;
  run_amount: string;
  remaining_amount: string;
  account_balance: string;
  status: 'not_applicable' | 'open' | 'partial' | 'paid';
}

export interface PayrollRunPaymentStatus {
  net_salary: PayrollRunPaymentItemStatus;
  forskuddstrekk: PayrollRunPaymentItemStatus;
  aga: PayrollRunPaymentItemStatus;
  open_count: number;
  all_settled: boolean;
}

export interface PayrollRun {
  id: number;
  year: number;
  month: number;
  period: string;
  payday: string;
  status: 'utkast' | 'bokfort' | 'reversert';
  is_june_settlement: boolean;
  halv_skatt: boolean;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  otp_rate: string;
  forskuddstrekk_due_date: string;
  aga_due_date: string;
  skatteetaten_payment_account: string;
  total_gross: string;
  total_holiday_pay_payout: string;
  total_vacation_deduction: string;
  total_forskuddstrekk: string;
  total_net: string;
  total_aga: string;
  total_feriepenger_accrued: string;
  total_aga_feriepenger_accrued: string;
  total_otp: string;
  total_travel_tax_free: string;
  total_travel_taxable: string;
  total_net_deduction: string;
  transaction_pk: number | null;
  reversal_transaction_pk: number | null;
  reversal_reason: string | null;
  created_at: string;
  posted_at: string | null;
  reversed_at: string | null;
  lines: PayrollRunLine[];
  travel_claims: LinkedTravelClaim[];
  payment_status?: PayrollRunPaymentStatus | null;
}

export type NavRefundKind = 'sykepenger' | 'foreldrepenger' | 'pleiepenger';
export type NavRefundStatus = 'registrert' | 'bokfort' | 'utbetalt' | 'reversert';

export interface NavRefundClaim {
  id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  kind: NavRefundKind;
  period_from: string;
  period_to: string;
  booked_date: string;
  paid_date: string | null;
  refund_amount: string;
  feriepenger_refund_amount: string;
  total_refund_amount: string;
  aga_rate: string;
  aga_refund_amount: string;
  status: NavRefundStatus;
  accrual_voucher_id: number | null;
  payout_voucher_id: number | null;
  reversed_by_voucher_id: number | null;
  payout_reversal_voucher_id: number | null;
  reference: string | null;
  note: string | null;
  created_at: string;
}

export interface NavRefundListResponse {
  outstanding_receivable: string;
  received_ytd: string;
  total_aga_reduction: string;
  claims: NavRefundClaim[];
}

export interface CreateNavRefundPayload {
  employee_id: number;
  kind: NavRefundKind;
  period_from: string;
  period_to: string;
  refund_amount: string;
  feriepenger_refund_amount?: string;
  aga_rate?: string | null;
  aga_refund_amount?: string | null;
  booked_date?: string | null;
  reference?: string | null;
  note?: string | null;
}

export const getPayrollSettings = (companyId: number): Promise<PayrollSettings> =>
  request<PayrollSettings>(`/api/v1/companies/${companyId}/lonn/innstillinger`);

export const updatePayrollSettings = (
  companyId: number,
  payload: UpdatePayrollSettingsPayload,
): Promise<PayrollSettings> =>
  json<PayrollSettings>(`/api/v1/companies/${companyId}/lonn/innstillinger`, 'PUT', payload);

export const listEmployees = (
  companyId: number,
  includeInactive = false,
): Promise<Employee[]> =>
  request<Employee[]>(
    `/api/v1/companies/${companyId}/lonn/ansatte${includeInactive ? '?include_inactive=true' : ''}`,
  );

export const createEmployee = (
  companyId: number,
  payload: CreateEmployeePayload,
): Promise<Employee> =>
  json<Employee>(`/api/v1/companies/${companyId}/lonn/ansatte`, 'POST', payload);

export const updateEmployee = (
  companyId: number,
  employeeId: number,
  payload: UpdateEmployeePayload,
): Promise<Employee> =>
  json<Employee>(`/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}`, 'PATCH', payload);

export const setManualSkattekort = (
  companyId: number,
  employeeId: number,
  payload: ManualSkattekortPayload,
): Promise<Employee> =>
  json<Employee>(
    `/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}/skattekort`,
    'PUT',
    payload,
  );

export const fetchSkattekort = (
  companyId: number,
  year: number,
  employeeIds?: number[],
): Promise<FetchSkattekortResponse> =>
  json<FetchSkattekortResponse>(`/api/v1/companies/${companyId}/lonn/skattekort/hent`, 'POST', {
    year,
    employee_ids: employeeIds ?? null,
  });

export const createEmployment = (
  companyId: number,
  employeeId: number,
  payload: CreateEmploymentPayload,
): Promise<Employment> =>
  json<Employment>(
    `/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}/arbeidsforhold`,
    'POST',
    payload,
  );

export const updateEmployment = (
  companyId: number,
  employmentId: number,
  payload: UpdateEmploymentPayload,
): Promise<Employment> =>
  json<Employment>(
    `/api/v1/companies/${companyId}/lonn/arbeidsforhold/${employmentId}`,
    'PATCH',
    payload,
  );

export const listReadyTravelClaimsForPayroll = (companyId: number): Promise<ReadyTravelClaim[]> =>
  request<ReadyTravelClaim[]>(`/api/v1/companies/${companyId}/lonn/reiseregninger-klare`);

export const listPayrollRuns = (companyId: number, year?: number): Promise<PayrollRun[]> =>
  request<PayrollRun[]>(
    `/api/v1/companies/${companyId}/lonn/kjoringer${year !== undefined ? `?year=${year}` : ''}`,
  );

export const deletePayrollRun = (companyId: number, payrollRunId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}`, {
    method: 'DELETE',
  });

export const postPayrollRun = (companyId: number, payrollRunId: number): Promise<PayrollRun> =>
  request<PayrollRun>(`/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/bokfor`, {
    method: 'POST',
  });

export const reversePayrollRun = (
  companyId: number,
  payrollRunId: number,
  reason: string,
): Promise<PayrollRun> =>
  json<PayrollRun>(`/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/reverser`, 'POST', {
    reason,
  });

export interface FeriepengerAdjustmentEmployeeLine {
  employee_id: number;
  employee_name: string;
  feriepenger_basis_ytd: string;
  booked_feriepenger: string;
  booked_aga_feriepenger: string;
  effective_rate: string;
  target_feriepenger: string;
  target_aga_feriepenger: string;
  feriepenger_delta: string;
  aga_feriepenger_delta: string;
  already_paid_next_year: string;
}

export interface FeriepengerAdjustmentHistoryItem {
  transaction_pk: number;
  voucher_number: string;
  entry_date: string;
  employee_count: number;
  total_feriepenger_delta: string;
  total_aga_feriepenger_delta: string;
  note: string | null;
  is_reversed: boolean;
  created_at: string;
}

export interface FeriepengerAdjustmentPreviewPayload {
  year: number;
  entry_date?: string | null;
  target_rate?: string | null;
  employee_ids?: number[] | null;
}

export interface FeriepengerAdjustmentPostPayload extends FeriepengerAdjustmentPreviewPayload {
  apply_rate_to_settings?: boolean;
  note?: string | null;
}

export interface FeriepengerAdjustmentPreview {
  year: number;
  entry_date: string;
  aga_zone: string;
  aga_beregningsregel: string;
  aga_rate: string;
  default_feriepenger_rate: string;
  target_rate: string | null;
  total_basis_ytd: string;
  total_booked_feriepenger: string;
  total_booked_aga_feriepenger: string;
  total_target_feriepenger: string;
  total_target_aga_feriepenger: string;
  total_feriepenger_delta: string;
  total_aga_feriepenger_delta: string;
  lines: FeriepengerAdjustmentEmployeeLine[];
  voucher_lines: PlannedVoucherLine[];
  previous_adjustments: FeriepengerAdjustmentHistoryItem[];
  warnings: string[];
  can_post: boolean;
}

export interface FeriepengerAdjustmentResult {
  year: number;
  entry_date: string;
  transaction_pk: number;
  voucher_number: string;
  total_feriepenger_delta: string;
  total_aga_feriepenger_delta: string;
  affected_employees: number;
  settings_updated: boolean;
  lines: FeriepengerAdjustmentEmployeeLine[];
  voucher_lines: PlannedVoucherLine[];
}

export interface FeriepengerAdjustmentReversalResult {
  year: number;
  original_transaction_pk: number;
  reversal_transaction_pk: number;
  reversal_voucher_number: string;
}

export const previewFeriepengerAdjustment = (
  companyId: number,
  payload: FeriepengerAdjustmentPreviewPayload,
): Promise<FeriepengerAdjustmentPreview> =>
  json<FeriepengerAdjustmentPreview>(
    `/api/v1/companies/${companyId}/lonn/feriepenger-justering/forhandsvis`,
    'POST',
    payload,
  );

export const postFeriepengerAdjustment = (
  companyId: number,
  payload: FeriepengerAdjustmentPostPayload,
): Promise<FeriepengerAdjustmentResult> =>
  json<FeriepengerAdjustmentResult>(
    `/api/v1/companies/${companyId}/lonn/feriepenger-justering`,
    'POST',
    payload,
  );

export const reverseFeriepengerAdjustment = (
  companyId: number,
  transactionPk: number,
  reason: string,
): Promise<FeriepengerAdjustmentReversalResult> =>
  json<FeriepengerAdjustmentReversalResult>(
    `/api/v1/companies/${companyId}/lonn/feriepenger-justering/${transactionPk}/reverser`,
    'POST',
    { reason },
  );

/** @deprecated Prefer `fetchPayslipPdf` so downloads stay behind `requestBlob` and `assertActiveCompany`. */
export const payslipPdfUrl = (
  companyId: number,
  payrollRunId: number,
  payrollLineId: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/lonnsslipp/${payrollLineId}/pdf${queryString({
    lang: currentLanguage(),
  })}`;

export const fetchPayslipPdf = (
  companyId: number,
  payrollRunId: number,
  payrollLineId: number,
): Promise<Blob> =>
  requestBlob(
    `/api/v1/companies/${companyId}/lonn/kjoringer/${payrollRunId}/lonnsslipp/${payrollLineId}/pdf${queryString({
      lang: currentLanguage(),
    })}`,
    { cache: 'no-store' },
  );

export const listNavRefunds = (
  companyId: number,
  year?: number,
): Promise<NavRefundListResponse> =>
  request<NavRefundListResponse>(
    `/api/v1/companies/${companyId}/lonn/nav-refusjon${year !== undefined ? `?year=${year}` : ''}`,
  );

export const createNavRefund = (
  companyId: number,
  payload: CreateNavRefundPayload,
): Promise<NavRefundClaim> =>
  json<NavRefundClaim>(`/api/v1/companies/${companyId}/lonn/nav-refusjon`, 'POST', payload);

export const markNavRefundPaid = (
  companyId: number,
  claimId: number,
  payload: { paid_date: string; payment_account_code?: string },
): Promise<NavRefundClaim> =>
  json<NavRefundClaim>(
    `/api/v1/companies/${companyId}/lonn/nav-refusjon/${claimId}/utbetalt`,
    'POST',
    payload,
  );

export const reverseNavRefund = (
  companyId: number,
  claimId: number,
  reason: string,
): Promise<NavRefundClaim> =>
  json<NavRefundClaim>(
    `/api/v1/companies/${companyId}/lonn/nav-refusjon/${claimId}/reverser`,
    'POST',
    { reason },
  );
