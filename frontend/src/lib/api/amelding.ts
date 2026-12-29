import { API_BASE_URL, json, request, requestBlob } from './core';

export interface AmeldingSubmission {
  id: number;
  year: number;
  month: number;
  period: string;
  status: 'utkast' | 'sendt' | 'godkjent' | 'avvist' | 'feilet' | 'annet_program' | 'opphevet';
  idempotency_key: string;
  forsendelses_id: string | null;
  dialog_id: string | null;
  is_replacement: boolean;
  opplysningspliktig_orgnr: string;
  virksomhet_orgnr: string;
  total_gross: string;
  total_forskuddstrekk: string;
  total_aga: string;
  total_aga_basis: string;
  employee_count: number;
  a03_status_code: string | null;
  a03_messages: Array<{ kode?: string; alvorlighetsgrad?: string; beskrivelse?: string }> | null;
  betaling_kontonummer: string | null;
  forskuddstrekk_kid: string | null;
  forskuddstrekk_forfall: string | null;
  aga_kid: string | null;
  aga_forfall: string | null;
  error_message: string | null;
  filed_elsewhere_on?: string | null;
  filed_elsewhere_source?: 'manuell' | 'a07' | null;
  filed_elsewhere_note?: string | null;
  withdrawn_at?: string | null;
  created_at: string;
  submitted_at: string | null;
  confirmed_at: string | null;
}

export interface AmeldingOverview {
  company_id: number;
  amelding_available: boolean;
  systembruker_amelding_klar: boolean;
  systembruker_avstemming_klar: boolean;
  skatteetaten_payment_account: string;
  submissions: AmeldingSubmission[];
}

export interface AmeldingFinding {
  code: string;
  blocking: boolean;
  message: string;
}

export interface AmeldingPreview {
  company_id: number;
  company_name: string;
  year: number;
  month: number;
  period: string;
  opplysningspliktig_orgnr: string | null;
  virksomhet_orgnr: string | null;
  run_ids: number[];
  submittable: boolean;
  inntektsmottakere: Array<{
    employee_id: number;
    full_name: string;
    fnr_masked: string;
    arbeidsforhold: Array<{
      arbeidsforhold_id: string;
      employment_type: string;
      start_date: string;
      end_date: string | null;
      end_reason?: string | null;
      occupation_code: string | null;
      fte_percent: string;
      hours_per_week: string;
      remuneration_type?: string;
      working_time_scheme?: string;
    }>;
    inntekter: Array<{
      beskrivelse: string;
      beloep: string;
      utloeser_arbeidsgiveravgift: boolean;
      inngaar_i_feriepengegrunnlag: boolean;
      trekkpliktig: boolean;
      fordel?: string;
      antall?: string | null;
    }>;
    forskuddstrekk: string;
    gross_total: string;
    holiday_pay_payout: string;
    otp_amount: string;
  }>;
  arbeidsgiveravgift: Array<{
    sone: string;
    beregningsregel: string;
    sats: string;
    avgiftsgrunnlag: string;
    beregnet_avgift: string;
  }>;
  nav_refund_aga_basis?: string;
  nav_refund_aga_amount?: string;
  total_gross: string;
  total_forskuddstrekk: string;
  total_aga_basis: string;
  total_aga: string;
  total_otp: string;
  expected_forskuddstrekk_due_date: string | null;
  expected_aga_due_date: string;
  payment_account: string;
  findings: AmeldingFinding[];
}

export interface AmeldingReconciliation {
  year: number;
  month_from: number;
  month_to: number;
  source: string;
  a07_reference: string | null;
  fetched_at: string | null;
  reported_gross: string;
  reported_forskuddstrekk: string;
  reported_aga: string;
  reported_aga_basis: string;
  ledger_5000: string;
  ledger_2600: string;
  ledger_2770: string;
  diff_gross: string;
  diff_forskuddstrekk: string;
  diff_aga: string;
  is_balanced: boolean;
  discrepancies: string[];
  confirmed_months?: string[];
  synced_external_count?: number;
}

export interface SammenstillingEmployee {
  employee_id: number;
  employee_name: string;
  employee_number: string | null;
  fnr_masked: string;
  total_gross: string;
  total_holiday_pay_payout: string;
  total_vacation_deduction: string;
  total_forskuddstrekk: string;
  total_feriepenger_basis: string;
  total_feriepenger_accrued: string;
  total_otp: string;
  months_paid: number;
}

export interface SammenstillingList {
  company_id: number;
  year: number;
  employees: SammenstillingEmployee[];
}

export const getAmeldingOverview = (
  companyId: number,
  year?: number,
): Promise<AmeldingOverview> =>
  request<AmeldingOverview>(
    `/api/v1/companies/${companyId}/amelding${year !== undefined ? `?year=${year}` : ''}`,
  );

export const previewAmelding = (
  companyId: number,
  year: number,
  month: number,
): Promise<AmeldingPreview> =>
  request<AmeldingPreview>(
    `/api/v1/companies/${companyId}/amelding/forhandsvis?year=${year}&month=${month}`,
  );

/** @deprecated Prefer `fetchAmeldingPreviewXml` so downloads stay behind `requestBlob` and MIME neutralization. */
export const ameldingPreviewXmlUrl = (companyId: number, year: number, month: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/amelding/xml?year=${year}&month=${month}`;

export const fetchAmeldingPreviewXml = (
  companyId: number,
  year: number,
  month: number,
): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/amelding/xml?year=${year}&month=${month}`, {
    cache: 'no-store',
  });

/** @deprecated Prefer `fetchAmeldingSubmissionXml` so downloads stay behind `requestBlob` and MIME neutralization. */
export const ameldingSubmissionXmlUrl = (companyId: number, ameldingId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/xml`;

export const fetchAmeldingSubmissionXml = (companyId: number, ameldingId: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/xml`, {
    cache: 'no-store',
  });

export const submitAmelding = (
  companyId: number,
  year: number,
  month: number,
): Promise<AmeldingSubmission> =>
  json<AmeldingSubmission>(`/api/v1/companies/${companyId}/amelding/send`, 'POST', { year, month });

export const pollAmeldingA03 = (
  companyId: number,
  ameldingId: number,
): Promise<AmeldingSubmission> =>
  request<AmeldingSubmission>(
    `/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/oppdater`,
    { method: 'POST' },
  );

export interface RecordAmeldingElsewherePayload {
  year: number;
  month: number;
  filed_on: string;
  total_gross?: string | null;
  total_forskuddstrekk?: string | null;
  total_aga?: string | null;
  note?: string | null;
}

export const recordAmeldingFiledElsewhere = (
  companyId: number,
  payload: RecordAmeldingElsewherePayload,
): Promise<AmeldingSubmission> =>
  json<AmeldingSubmission>(
    `/api/v1/companies/${companyId}/amelding/annet-program`,
    'POST',
    payload,
  );

export interface WithdrawAmeldingElsewherePayload {
  replacement_meldings_id?: string | null;
  confirm_not_filed_at_skatteetaten?: boolean;
}

export const withdrawAmeldingFiledElsewhere = (
  companyId: number,
  ameldingId: number,
  payload?: WithdrawAmeldingElsewherePayload,
): Promise<AmeldingSubmission> =>
  payload
    ? json<AmeldingSubmission>(
        `/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/angre`,
        'POST',
        payload,
      )
    : request<AmeldingSubmission>(
        `/api/v1/companies/${companyId}/amelding/innsendinger/${ameldingId}/angre`,
        { method: 'POST' },
      );

export const getAmeldingReconciliation = (
  companyId: number,
  year: number,
  monthFrom = 1,
  monthTo = 12,
): Promise<AmeldingReconciliation> =>
  request<AmeldingReconciliation>(
    `/api/v1/companies/${companyId}/amelding/avstemming?year=${year}&month_from=${monthFrom}&month_to=${monthTo}`,
  );

export const fetchA07Reconciliation = (
  companyId: number,
  year: number,
  monthFrom = 1,
  monthTo = 12,
): Promise<AmeldingReconciliation> =>
  json<AmeldingReconciliation>(`/api/v1/companies/${companyId}/amelding/avstemming/hent`, 'POST', {
    year,
    month_from: monthFrom,
    month_to: monthTo,
  });

export const listSammenstilling = (
  companyId: number,
  year: number,
): Promise<SammenstillingList> =>
  request<SammenstillingList>(`/api/v1/companies/${companyId}/amelding/sammenstilling?year=${year}`);

/** @deprecated Prefer `fetchSammenstillingPdf` so downloads stay behind `requestBlob` and `assertActiveCompany`. */
export const sammenstillingPdfUrl = (
  companyId: number,
  employeeId: number,
  year: number,
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/amelding/sammenstilling/${employeeId}/pdf?year=${year}`;

export const fetchSammenstillingPdf = (
  companyId: number,
  employeeId: number,
  year: number,
): Promise<Blob> =>
  requestBlob(
    `/api/v1/companies/${companyId}/amelding/sammenstilling/${employeeId}/pdf?year=${year}`,
    { cache: 'no-store' },
  );
