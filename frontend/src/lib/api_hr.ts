/**
 * Typed API client for Batch 1E modules:
 * - Payroll depth: naturalytelser, utleggstrekk/trekk, custom pay codes (lønnsarter), employee user-link
 * - Employee self-service portal (Ansattportal / «Min lønn»)
 * - HR & Personnel (personalmapper, aml. § 14-6 arbeidsavtaler + PDF, sjekklister, sertifikater, utstyr)
 *
 * Every call goes through `request`, `json`, and `requestBlob` from `./api` so
 * the company-scope wall protects every request and binary PDF download.
 */

import {
  json,
  request,
  requestBlob,
  type Employee,
  type PayrollPreview,
  type PayrollPreviewLine,
  type PayrollRun,
  type PayrollRunInputPayload,
  type PayrollRunLine,
} from './api';

// --- Extended payroll depth types (keeps shared api.ts untouched) ---------------

export type ExtendedPayrollVariableKind =
  | 'timelonn'
  | 'overtid'
  | 'bonus'
  | 'provisjon'
  | 'tillegg'
  | 'trekk'
  | 'styrehonorar'
  | 'frilanser'
  | 'kaar';

export interface ExtendedPayrollVariableLinePayload {
  employee_id: number;
  kind: ExtendedPayrollVariableKind;
  description?: string;
  hours?: string | null;
  rate?: string | null;
  amount?: string | null;
  feriepenger_eligible?: boolean | null;
  is_net_deduction?: boolean;
  pay_code_id?: number | null;
}

export interface ExtendedPayrollRunInputPayload
  extends Omit<PayrollRunInputPayload, 'variable_lines'> {
  variable_lines?: ExtendedPayrollVariableLinePayload[];
}

export interface ExtendedEmployee extends Employee {
  user_id?: number | null;
}

export interface ExtendedPayrollPreviewLine extends PayrollPreviewLine {
  taxable_benefits?: string;
  garnishment_deduction?: string;
}

export interface ExtendedPayrollPreview extends Omit<PayrollPreview, 'lines'> {
  total_taxable_benefits?: string;
  total_garnishment_deduction?: string;
  lines: ExtendedPayrollPreviewLine[];
}

export interface ExtendedPayrollRunLine extends PayrollRunLine {
  taxable_benefits?: string;
  garnishment_deduction?: string;
}

export interface ExtendedPayrollRun extends Omit<PayrollRun, 'lines'> {
  total_taxable_benefits?: string;
  total_garnishment_deduction?: string;
  lines: ExtendedPayrollRunLine[];
}

export const previewPayrollRunExtended = (
  companyId: number,
  payload: ExtendedPayrollRunInputPayload,
): Promise<ExtendedPayrollPreview> =>
  json<ExtendedPayrollPreview>(
    `/api/v1/companies/${companyId}/lonn/kjoringer/forhandsvis`,
    'POST',
    payload,
  );

export const createPayrollRunExtended = (
  companyId: number,
  payload: ExtendedPayrollRunInputPayload,
): Promise<ExtendedPayrollRun> =>
  json<ExtendedPayrollRun>(`/api/v1/companies/${companyId}/lonn/kjoringer`, 'POST', payload);

// --- Payroll depth (naturalytelser, trekk, lønnsarter, brukerkobling) -----------

export type BenefitKind = 'ekom' | 'firmabil' | 'forsikring' | 'fri_bolig' | 'annet';
export type DeductionKind = 'utleggstrekk' | 'bidragstrekk' | 'fagforening' | 'annet_trekk';
export type PayCodeCategory = 'lonn' | 'tillegg' | 'styrehonorar' | 'frilanser' | 'kaar' | 'trekk';

export interface EmployeeBenefit {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  benefit_kind: BenefitKind;
  description: string;
  monthly_taxable_value: string;
  car_list_price: string | null;
  car_first_reg_year: number | null;
  active: boolean;
  start_date: string;
  end_date: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateEmployeeBenefitPayload {
  employee_id: number;
  benefit_kind: BenefitKind;
  description: string;
  monthly_taxable_value?: string | null;
  car_list_price?: string | null;
  car_first_reg_year?: number | null;
  active?: boolean;
  start_date: string;
  end_date?: string | null;
}

export interface EmployeeDeduction {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  deduction_kind: DeductionKind;
  creditor_name: string;
  creditor_account: string | null;
  kid: string | null;
  monthly_amount: string | null;
  percent_of_gross: string | null;
  total_debt_amount: string | null;
  deducted_so_far: string;
  remaining_debt: string | null;
  active: boolean;
  start_date: string;
  end_date: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateEmployeeDeductionPayload {
  employee_id: number;
  deduction_kind: DeductionKind;
  creditor_name: string;
  creditor_account?: string | null;
  kid?: string | null;
  monthly_amount?: string | null;
  percent_of_gross?: string | null;
  total_debt_amount?: string | null;
  deducted_so_far?: string;
  active?: boolean;
  start_date: string;
  end_date?: string | null;
}

export interface CustomPayCode {
  id: number;
  company_id: number;
  code: string;
  name: string;
  category: PayCodeCategory;
  gl_account: string;
  aga_liable: boolean;
  feriepenger_eligible: boolean;
  taxable: boolean;
  amelding_beskrivelse: string;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export interface CreateCustomPayCodePayload {
  code: string;
  name: string;
  category: PayCodeCategory;
  gl_account: string;
  aga_liable?: boolean | null;
  feriepenger_eligible?: boolean | null;
  taxable?: boolean;
  amelding_beskrivelse?: string | null;
  active?: boolean;
}

export const linkEmployeeUser = (
  companyId: number,
  employeeId: number,
  userId: number | null,
): Promise<{ id: number; user_id: number | null }> =>
  json<{ id: number; user_id: number | null }>(
    `/api/v1/companies/${companyId}/lonn/ansatte/${employeeId}/bruker`,
    'PUT',
    { user_id: userId },
  );

export const listEmployeeBenefits = (
  companyId: number,
  opts?: { employeeId?: number; activeOnly?: boolean },
): Promise<EmployeeBenefit[]> => {
  const params = new URLSearchParams();
  if (opts?.employeeId !== undefined) params.set('employee_id', String(opts.employeeId));
  if (opts?.activeOnly) params.set('active_only', 'true');
  const q = params.toString() ? `?${params.toString()}` : '';
  return request<EmployeeBenefit[]>(`/api/v1/companies/${companyId}/lonn/naturalytelser${q}`);
};

export const createEmployeeBenefit = (
  companyId: number,
  payload: CreateEmployeeBenefitPayload,
): Promise<EmployeeBenefit> =>
  json<EmployeeBenefit>(`/api/v1/companies/${companyId}/lonn/naturalytelser`, 'POST', payload);

export const updateEmployeeBenefit = (
  companyId: number,
  benefitId: number,
  payload: Partial<CreateEmployeeBenefitPayload> & {
    recalculate_value?: boolean;
    clear_end_date?: boolean;
  },
): Promise<EmployeeBenefit> =>
  json<EmployeeBenefit>(
    `/api/v1/companies/${companyId}/lonn/naturalytelser/${benefitId}`,
    'PATCH',
    payload,
  );

export const deleteEmployeeBenefit = (companyId: number, benefitId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/lonn/naturalytelser/${benefitId}`, {
    method: 'DELETE',
  });

export const listEmployeeDeductions = (
  companyId: number,
  opts?: { employeeId?: number; activeOnly?: boolean },
): Promise<EmployeeDeduction[]> => {
  const params = new URLSearchParams();
  if (opts?.employeeId !== undefined) params.set('employee_id', String(opts.employeeId));
  if (opts?.activeOnly) params.set('active_only', 'true');
  const q = params.toString() ? `?${params.toString()}` : '';
  return request<EmployeeDeduction[]>(`/api/v1/companies/${companyId}/lonn/trekk${q}`);
};

export const createEmployeeDeduction = (
  companyId: number,
  payload: CreateEmployeeDeductionPayload,
): Promise<EmployeeDeduction> =>
  json<EmployeeDeduction>(`/api/v1/companies/${companyId}/lonn/trekk`, 'POST', payload);

export const updateEmployeeDeduction = (
  companyId: number,
  deductionId: number,
  payload: Partial<CreateEmployeeDeductionPayload> & { clear_end_date?: boolean },
): Promise<EmployeeDeduction> =>
  json<EmployeeDeduction>(
    `/api/v1/companies/${companyId}/lonn/trekk/${deductionId}`,
    'PATCH',
    payload,
  );

export const deleteEmployeeDeduction = (companyId: number, deductionId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/lonn/trekk/${deductionId}`, {
    method: 'DELETE',
  });

export const listPayCodes = (
  companyId: number,
  activeOnly = false,
): Promise<CustomPayCode[]> => {
  const q = activeOnly ? '?active_only=true' : '';
  return request<CustomPayCode[]>(`/api/v1/companies/${companyId}/lonn/lonnsarter${q}`);
};

export const createPayCode = (
  companyId: number,
  payload: CreateCustomPayCodePayload,
): Promise<CustomPayCode> =>
  json<CustomPayCode>(`/api/v1/companies/${companyId}/lonn/lonnsarter`, 'POST', payload);

export const updatePayCode = (
  companyId: number,
  payCodeId: number,
  payload: Partial<Omit<CreateCustomPayCodePayload, 'code'>>,
): Promise<CustomPayCode> =>
  json<CustomPayCode>(
    `/api/v1/companies/${companyId}/lonn/lonnsarter/${payCodeId}`,
    'PATCH',
    payload,
  );

export const deletePayCode = (companyId: number, payCodeId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/lonn/lonnsarter/${payCodeId}`, {
    method: 'DELETE',
  });

// --- Employee Self-Service Portal (Ansattportal / «Min lønn») -------------------

export interface PortalEmployment {
  id: number;
  arbeidsforhold_id: string;
  employment_type: string;
  start_date: string;
  end_date: string | null;
  occupation_code: string;
  fte_percent: string;
  hours_per_week: string;
  salary_type: string;
  monthly_salary: string;
  is_primary: boolean;
}

export interface PortalBenefit {
  id: number;
  benefit_kind: BenefitKind;
  description: string;
  monthly_taxable_value: string;
  start_date: string;
  end_date: string | null;
}

export interface PortalDeduction {
  id: number;
  deduction_kind: DeductionKind;
  creditor_name: string;
  monthly_amount: string | null;
  percent_of_gross: string | null;
  total_debt_amount: string | null;
  deducted_so_far: string;
  remaining_debt: string | null;
  start_date: string;
  end_date: string | null;
}

export interface PortalProfile {
  company_id: number;
  company_name: string;
  employee_id: number;
  employee_number: string | null;
  full_name: string;
  email: string | null;
  fnr_masked: string;
  bank_account: string | null;
  skattekort_type: string;
  skattekort_year: number | null;
  skattekort_tabell: string | null;
  skattekort_prosent: string | null;
  skattekort_frikort_belop: string | null;
  skattekort_frikort_brukt: string;
  skattekort_source: string | null;
  skattekort_fetched_at: string | null;
  employments: PortalEmployment[];
  benefits: PortalBenefit[];
  deductions: PortalDeduction[];
}

export interface PortalPayslipSummary {
  run_id: number;
  line_id: number;
  year: number;
  month: number;
  period: string;
  payday: string;
  is_june_settlement: boolean;
  halv_skatt: boolean;
  gross_salary: string;
  taxable_benefits: string;
  holiday_pay_payout: string;
  forskuddstrekk: string;
  garnishment_deduction: string;
  net_deduction: string;
  net_pay: string;
  feriepenger_basis: string;
  feriepenger_accrued: string;
  has_payslip_pdf: boolean;
}

export interface PortalPayslipList {
  company_id: number;
  employee_id: number;
  employee_name: string;
  available_years: number[];
  payslips: PortalPayslipSummary[];
}

export const getOwnPayrollProfile = (companyId: number): Promise<PortalProfile> =>
  request<PortalProfile>(`/api/v1/companies/${companyId}/min-lonn/profil`);

export const listOwnPayslips = (companyId: number): Promise<PortalPayslipList> =>
  request<PortalPayslipList>(`/api/v1/companies/${companyId}/min-lonn/lonnsslipper`);

export const fetchOwnPayslipPdf = (companyId: number, runId: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/min-lonn/lonnsslipper/${runId}/pdf`);

export const fetchOwnSammenstillingPdf = (companyId: number, year: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/min-lonn/sammenstilling/${year}/pdf`);

// --- HR & Personnel Module ------------------------------------------------------

export type HrContractType = 'fast' | 'midlertidig' | 'ekstrahjelp' | 'tilkalling' | 'styreverv';
export type HrContractStatus = 'utkast' | 'sendt' | 'signert' | 'avsluttet';
export type HrChecklistPhase = 'onboarding' | 'offboarding';

export interface HrOverview {
  company_id: number;
  active_employees: number;
  profiles_count: number;
  contracts_count: number;
  unsigned_contracts_count: number;
  open_onboarding_tasks: number;
  open_offboarding_tasks: number;
  expiring_certificates_60d: number;
  expired_certificates: number;
  unreturned_equipment: number;
}

export interface HrProfile {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  job_title: string | null;
  department_name: string | null;
  manager_name: string | null;
  next_of_kin_name: string | null;
  next_of_kin_phone: string | null;
  next_of_kin_relation: string | null;
  probation_end_date: string | null;
  notice_period_months: number;
  notes: string | null;
  updated_at: string;
}

export interface UpsertHrProfilePayload {
  job_title?: string | null;
  department_name?: string | null;
  manager_name?: string | null;
  next_of_kin_name?: string | null;
  next_of_kin_phone?: string | null;
  next_of_kin_relation?: string | null;
  probation_end_date?: string | null;
  notice_period_months?: number;
  notes?: string | null;
}

export interface HrContract {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  contract_type: HrContractType;
  title: string;
  start_date: string;
  end_date: string | null;
  workplace: string;
  weekly_hours: string;
  monthly_salary: string | null;
  hourly_rate: string | null;
  probation_months: number;
  notice_months: number;
  tariff_agreement: string | null;
  status: HrContractStatus;
  signed_at: string | null;
  created_at: string;
}

export interface CreateHrContractPayload {
  employee_id: number;
  contract_type: HrContractType;
  title: string;
  start_date: string;
  end_date?: string | null;
  workplace: string;
  weekly_hours: string;
  monthly_salary?: string | null;
  hourly_rate?: string | null;
  probation_months: number;
  notice_months: number;
  tariff_agreement?: string | null;
  status?: HrContractStatus;
}

export interface HrChecklistItem {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  phase: HrChecklistPhase;
  title: string;
  due_date: string | null;
  completed: boolean;
  completed_at: string | null;
}

export interface HrCertificate {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  name: string;
  issuer: string | null;
  issued_date: string | null;
  expires_at: string | null;
  certificate_number: string | null;
  notes: string | null;
  created_at: string;
}

export interface CreateHrCertificatePayload {
  employee_id: number;
  name: string;
  issuer?: string | null;
  issued_date?: string | null;
  expires_at?: string | null;
  certificate_number?: string | null;
  notes?: string | null;
}

export interface HrEquipment {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  fnr_masked: string;
  item_name: string;
  serial_number: string | null;
  handed_out_on: string;
  returned_on: string | null;
  value_nok: string | null;
  notes: string | null;
  created_at: string;
}

export interface CreateHrEquipmentPayload {
  employee_id: number;
  item_name: string;
  serial_number?: string | null;
  handed_out_on: string;
  returned_on?: string | null;
  value_nok?: string | null;
  notes?: string | null;
}

export const getHrOverview = (companyId: number): Promise<HrOverview> =>
  request<HrOverview>(`/api/v1/companies/${companyId}/hr/oversikt`);

export const listHrProfiles = (companyId: number): Promise<HrProfile[]> =>
  request<HrProfile[]>(`/api/v1/companies/${companyId}/hr/profiler`);

export const upsertHrProfile = (
  companyId: number,
  employeeId: number,
  payload: UpsertHrProfilePayload,
): Promise<HrProfile> =>
  json<HrProfile>(`/api/v1/companies/${companyId}/hr/profiler/${employeeId}`, 'PUT', payload);

export const listHrContracts = (
  companyId: number,
  employeeId?: number,
): Promise<HrContract[]> => {
  const q = employeeId !== undefined ? `?employee_id=${employeeId}` : '';
  return request<HrContract[]>(`/api/v1/companies/${companyId}/hr/kontrakter${q}`);
};

export const createHrContract = (
  companyId: number,
  payload: CreateHrContractPayload,
): Promise<HrContract> =>
  json<HrContract>(`/api/v1/companies/${companyId}/hr/kontrakter`, 'POST', payload);

export const updateHrContract = (
  companyId: number,
  contractId: number,
  payload: Partial<Omit<CreateHrContractPayload, 'employee_id'>> & { clear_end_date?: boolean },
): Promise<HrContract> =>
  json<HrContract>(`/api/v1/companies/${companyId}/hr/kontrakter/${contractId}`, 'PATCH', payload);

export const deleteHrContract = (companyId: number, contractId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/hr/kontrakter/${contractId}`, {
    method: 'DELETE',
  });

export const fetchHrContractPdf = (companyId: number, contractId: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/hr/kontrakter/${contractId}/pdf`);

export const listHrChecklist = (
  companyId: number,
  opts?: { employeeId?: number; phase?: HrChecklistPhase },
): Promise<HrChecklistItem[]> => {
  const params = new URLSearchParams();
  if (opts?.employeeId !== undefined) params.set('employee_id', String(opts.employeeId));
  if (opts?.phase !== undefined) params.set('phase', opts.phase);
  const q = params.toString() ? `?${params.toString()}` : '';
  return request<HrChecklistItem[]>(`/api/v1/companies/${companyId}/hr/sjekkliste${q}`);
};

export const createHrChecklistItem = (
  companyId: number,
  payload: { employee_id: number; phase: HrChecklistPhase; title: string; due_date?: string | null },
): Promise<HrChecklistItem> =>
  json<HrChecklistItem>(`/api/v1/companies/${companyId}/hr/sjekkliste`, 'POST', payload);

export const applyHrChecklistTemplate = (
  companyId: number,
  payload: { employee_id: number; phase: HrChecklistPhase; reference_date?: string | null },
): Promise<HrChecklistItem[]> =>
  json<HrChecklistItem[]>(`/api/v1/companies/${companyId}/hr/sjekkliste/mal`, 'POST', payload);

export const updateHrChecklistItem = (
  companyId: number,
  itemId: number,
  payload: { title?: string; due_date?: string | null; clear_due_date?: boolean; completed?: boolean },
): Promise<HrChecklistItem> =>
  json<HrChecklistItem>(`/api/v1/companies/${companyId}/hr/sjekkliste/${itemId}`, 'PATCH', payload);

export const deleteHrChecklistItem = (companyId: number, itemId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/hr/sjekkliste/${itemId}`, { method: 'DELETE' });

export const listHrCertificates = (
  companyId: number,
  opts?: { employeeId?: number; expiringWithinDays?: number },
): Promise<HrCertificate[]> => {
  const params = new URLSearchParams();
  if (opts?.employeeId !== undefined) params.set('employee_id', String(opts.employeeId));
  if (opts?.expiringWithinDays !== undefined) {
    params.set('expiring_within_days', String(opts.expiringWithinDays));
  }
  const q = params.toString() ? `?${params.toString()}` : '';
  return request<HrCertificate[]>(`/api/v1/companies/${companyId}/hr/sertifikater${q}`);
};

export const createHrCertificate = (
  companyId: number,
  payload: CreateHrCertificatePayload,
): Promise<HrCertificate> =>
  json<HrCertificate>(`/api/v1/companies/${companyId}/hr/sertifikater`, 'POST', payload);

export const deleteHrCertificate = (companyId: number, certificateId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/hr/sertifikater/${certificateId}`, {
    method: 'DELETE',
  });

export const listHrEquipment = (
  companyId: number,
  opts?: { employeeId?: number; unreturnedOnly?: boolean },
): Promise<HrEquipment[]> => {
  const params = new URLSearchParams();
  if (opts?.employeeId !== undefined) params.set('employee_id', String(opts.employeeId));
  if (opts?.unreturnedOnly) params.set('unreturned_only', 'true');
  const q = params.toString() ? `?${params.toString()}` : '';
  return request<HrEquipment[]>(`/api/v1/companies/${companyId}/hr/utstyr${q}`);
};

export const createHrEquipment = (
  companyId: number,
  payload: CreateHrEquipmentPayload,
): Promise<HrEquipment> =>
  json<HrEquipment>(`/api/v1/companies/${companyId}/hr/utstyr`, 'POST', payload);

export const updateHrEquipment = (
  companyId: number,
  equipmentId: number,
  payload: Partial<Omit<CreateHrEquipmentPayload, 'employee_id'>> & { clear_returned_on?: boolean },
): Promise<HrEquipment> =>
  json<HrEquipment>(`/api/v1/companies/${companyId}/hr/utstyr/${equipmentId}`, 'PATCH', payload);

export const deleteHrEquipment = (companyId: number, equipmentId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/hr/utstyr/${equipmentId}`, { method: 'DELETE' });
