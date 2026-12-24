/**
 * Typed API client for Altinn A07 Payroll Bootstrap (direct Skatteetaten fetch
 * and Altinn JSON/XML file upload).
 *
 * Every company-scoped call routes through `json` and `request` from `./api`
 * so the frontend company-isolation wall remains enforced without touching
 * `api.ts`.
 */

import { json, request } from './api';

export interface A07ImportEmployment {
  arbeidsforhold_id: string;
  employment_type: string;
  start_date: string;
  end_date: string | null;
  occupation_code: string | null;
  fte_percent: string;
  hours_per_week: string;
  action: 'opprettes' | 'eksisterer' | string;
}

export interface A07ImportRecipient {
  fnr_masked: string;
  full_name: string;
  action: 'opprettes' | 'eksisterer' | 'ugyldig_fnr' | string;
  employee_id: number | null;
  employments: A07ImportEmployment[];
  new_employments_count: number;
  gross_total: string;
  feriepenger_basis: string;
  forskuddstrekk: string;
  otp_amount: string;
}

export interface A07ImportResult {
  company_id: number;
  source: 'skatteetaten_a07' | 'fil' | 'pdf' | string;
  dry_run: boolean;
  a07_reference: string | null;
  opplysningspliktig_orgnr: string | null;
  virksomhet_orgnr: string | null;
  aga_zone: string | null;
  year: number | null;
  month_from: number | null;
  month_to: number | null;
  will_update_settings: boolean;
  settings_updated: boolean;
  employees_created: number;
  employees_existing: number;
  employments_created: number;
  employments_existing: number;
  invalid_recipients_skipped: number;
  sum_gross: string;
  sum_forskuddstrekk: string;
  sum_aga: string;
  sum_aga_basis: string;
  existing_salary_in_ledger: string;
  ledger_already_has_salary: boolean;
  ytd_payroll_imported: boolean;
  payroll_run_id: number | null;
  voucher_number: string | null;
  reconciliation_id: number | null;
  warnings: string[];
  recipients: A07ImportRecipient[];
}

export interface FetchA07ImportPayload {
  year: number;
  month_from: number;
  month_to: number;
  save_reconciliation?: boolean;
  dry_run?: boolean;
}

export interface UploadA07ImportOptions {
  year?: number | null;
  month_from?: number | null;
  month_to?: number | null;
  save_reconciliation?: boolean;
  dry_run?: boolean;
}

/** Order detailed A07 from Skatteetaten (`utenInntektsmottakere=false`) to preview or import. */
export const importA07FromSkatteetaten = (
  companyId: number,
  payload: FetchA07ImportPayload,
): Promise<A07ImportResult> =>
  json<A07ImportResult>(
    `/api/v1/companies/${companyId}/amelding/import-a07/hent`,
    'POST',
    {
      year: payload.year,
      month_from: payload.month_from,
      month_to: payload.month_to,
      save_reconciliation: payload.save_reconciliation ?? true,
      dry_run: payload.dry_run ?? true,
    },
  );

/** Upload an Altinn A07 JSON or XML file to preview or import employees, employments, and settings. */
export const importA07FromFile = (
  companyId: number,
  file: File,
  options: UploadA07ImportOptions = {},
): Promise<A07ImportResult> => {
  const params = new URLSearchParams();
  if (options.year !== undefined && options.year !== null) {
    params.set('year', String(options.year));
  }
  if (options.month_from !== undefined && options.month_from !== null) {
    params.set('month_from', String(options.month_from));
  }
  if (options.month_to !== undefined && options.month_to !== null) {
    params.set('month_to', String(options.month_to));
  }
  params.set('save_reconciliation', String(options.save_reconciliation ?? true));
  params.set('dry_run', String(options.dry_run ?? true));

  const form = new FormData();
  form.append('file', file);
  return request<A07ImportResult>(
    `/api/v1/companies/${companyId}/amelding/import-a07/fil?${params.toString()}`,
    { method: 'POST', body: form },
  );
};
