import { json, request } from './core';
import type { PlannedLine, PostedYearVoucher, YearFinding } from './ledger';

// --- Anlegg og avskrivning -------------------------------------------------------
//
// The anleggsregister and the year's depreciation voucher. The register is data
// that may be changed while its years are open; the voucher is review-then-post,
// corrected by reversal from its own routes like the opening balance.

export type AccountingDepreciationMethod = 'saldo' | 'linear_monthly';

export interface FixedAsset {
  company_id: number;
  id: number;
  description: string;
  saldogruppe: string;
  saldogruppe_label: string;
  rate_variant: string | null;
  account_number: string;
  acquired_on: string;
  cost: string;
  grant: string;
  grant_reduces_cost: boolean;
  voucher_id: number | null;
  building_id: number | null;
  opening_year: number | null;
  opening_value: string | null;
  useful_life_years: number | null;
  accounting_depreciation_method: AccountingDepreciationMethod;
  useful_life_months: number | null;
  residual_value: string;
  depreciation_start_date: string | null;
  disposed_on: string | null;
  disposal_proceeds: string | null;
  note: string | null;
  saldo_key: string;
  created_at: string | null;
}

/** What the form sends. Amounts are decimal strings; null means "not given". */
export interface FixedAssetInput {
  description: string;
  saldogruppe: string;
  account_number: string | null;
  acquired_on: string | null;
  cost: string | null;
  grant: string;
  grant_reduces_cost: boolean;
  rate_variant: string | null;
  voucher_id: number | null;
  building_id: number | null;
  opening_value: string | null;
  useful_life_years: number | null;
  accounting_depreciation_method?: AccountingDepreciationMethod;
  useful_life_months?: number | null;
  residual_value?: string;
  depreciation_start_date?: string | null;
  note: string | null;
}

export interface FixedAssetOpening {
  id: number;
  year: number;
  saldogruppe: string;
  amount: string;
  account_number: string | null;
  building_id: number | null;
}

export interface FixedAssetRegister {
  company_id: number;
  start_year: number | null;
  assets: FixedAsset[];
  openings: FixedAssetOpening[];
  groups: { code: string; label: string; rate: string | null; collective: boolean }[];
  variants: { code: string; label: string; rate: string }[];
  capitalisation_limit: string | null;
}

export interface SaldoYear {
  key: string;
  saldogruppe: string;
  label: string;
  asset_id: number | null;
  rate_variant: string | null;
  rate: string | null;
  opening: string;
  additions: string;
  grants: string;
  disposals: string;
  basis: string;
  max_depreciation: string;
  min_income: string;
  depreciation: string;
  income: string;
  to_gain_loss_account: string;
  closing: string;
  small_rest: boolean;
}

export interface SaldoSpecification {
  company_id: number;
  year: number;
  start_year: number;
  rules_from_year: number | null;
  rates_confirmed: boolean;
  posted: boolean;
  saldi: SaldoYear[];
  gain_loss_account: {
    opening: string;
    gains: string;
    losses: string;
    basis: string;
    income: string;
    deduction: string;
    closing: string;
  };
  unposted_years: number[];
}

export interface DepreciationVoucher {
  id: number;
  voucher_no: string;
  year: number;
  transaction_date: string;
  posted_at: string | null;
  is_reversal: boolean;
  reversed: boolean;
  corrects_id: number | null;
  total: string;
}

export interface DepreciationPlan {
  company_id: number;
  year: number;
  specification: SaldoSpecification;
  lines: (PlannedLine & { saldo_key: string; kind: string })[];
  total: string;
  postable: boolean;
  findings: YearFinding[];
  standing: DepreciationVoucher | null;
  history: DepreciationVoucher[];
}

const anleggPath = (companyId: number): string => `/api/v1/companies/${companyId}/anlegg`;

export const getFixedAssets = (companyId: number): Promise<FixedAssetRegister> =>
  request<FixedAssetRegister>(anleggPath(companyId));

export const createFixedAsset = (companyId: number, asset: FixedAssetInput): Promise<FixedAsset> =>
  json<FixedAsset>(anleggPath(companyId), 'POST', asset);

export const updateFixedAsset = (
  companyId: number,
  assetId: number,
  asset: Partial<FixedAssetInput>,
): Promise<FixedAsset> => json<FixedAsset>(`${anleggPath(companyId)}/${assetId}`, 'PATCH', asset);

export const deleteFixedAsset = (companyId: number, assetId: number): Promise<void> =>
  request<void>(`${anleggPath(companyId)}/${assetId}`, { method: 'DELETE' });

export const disposeFixedAsset = (
  companyId: number,
  assetId: number,
  disposedOn: string,
  proceeds: string,
): Promise<FixedAsset> =>
  json<FixedAsset>(`${anleggPath(companyId)}/${assetId}/avgang`, 'POST', {
    disposed_on: disposedOn,
    proceeds,
  });

export const undoFixedAssetDisposal = (companyId: number, assetId: number): Promise<FixedAsset> =>
  request<FixedAsset>(`${anleggPath(companyId)}/${assetId}/avgang`, { method: 'DELETE' });

export const setFixedAssetOpenings = (
  companyId: number,
  year: number,
  rows: { saldogruppe: string; amount: string; account_number: string | null; building_id: number | null }[],
): Promise<FixedAssetOpening[]> =>
  json<FixedAssetOpening[]>(`${anleggPath(companyId)}/inngaende-saldo`, 'PUT', { aar: year, rows });

export const getDepreciation = (companyId: number, year: number): Promise<DepreciationPlan> =>
  request<DepreciationPlan>(`${anleggPath(companyId)}/avskrivning?aar=${year}`);

/** The review with the person's own amounts per saldo key. Stores nothing. */
export const reviewDepreciation = (
  companyId: number,
  year: number,
  choices: Record<string, string>,
): Promise<DepreciationPlan> =>
  json<DepreciationPlan>(`${anleggPath(companyId)}/avskrivning/kontroll`, 'POST', {
    aar: year,
    valg: choices,
  });

/** Posts the year's depreciation; `correct` reverses the standing voucher and replaces it. */
export const postDepreciation = (
  companyId: number,
  year: number,
  choices: Record<string, string>,
  correct: boolean,
): Promise<PostedYearVoucher> =>
  json<PostedYearVoucher>(`${anleggPath(companyId)}/avskrivning`, 'POST', {
    aar: year,
    valg: choices,
    korriger: correct,
  });

export const reverseDepreciation = (companyId: number, year: number): Promise<PostedYearVoucher> =>
  json<PostedYearVoucher>(`${anleggPath(companyId)}/avskrivning/reversering`, 'POST', { aar: year });

export interface FixedAssetAccountingEvent {
  id: number;
  company_id: number;
  asset_id: number;
  asset_description: string;
  event_type: 'linear_monthly' | 'nedskrivning';
  event_date: string;
  period_year: number;
  period_month: number;
  amount: string;
  expense_account_number: string;
  asset_account_number: string;
  reason: string | null;
  voucher_id: number;
  voucher_no: string;
  reversed: boolean;
  reversal_voucher_id: number | null;
  reversal_voucher_no: string | null;
  reversal_reason: string | null;
  created_at: string;
}

export interface MonthlyDepreciationPreviewItem {
  asset_id: number;
  description: string;
  saldogruppe: string;
  account_number: string;
  expense_account_number: string;
  useful_life_months: number;
  remaining_months: number;
  residual_value: string;
  carrying_value_before: string;
  amount: string;
  carrying_value_after: string;
  already_posted: boolean;
  posted_event_id: number | null;
  posted_voucher_no: string | null;
}

export interface MonthlyDepreciationPreview {
  company_id: number;
  year: number;
  month: number;
  voucher_date: string;
  items: MonthlyDepreciationPreviewItem[];
  total_to_post: string;
  total_already_posted: string;
  events: FixedAssetAccountingEvent[];
}

export interface MonthlyDepreciationPostResult {
  company_id: number;
  year: number;
  month: number;
  already_posted: boolean;
  voucher_id: number;
  voucher_no: string;
  voucher_date: string;
  total: string;
  events: FixedAssetAccountingEvent[];
}

export interface MonthlyDepreciationReversalResult {
  company_id: number;
  reversal: PostedYearVoucher;
  events: FixedAssetAccountingEvent[];
}

export interface AssetTemporaryDifference {
  asset_id: number | null;
  description: string;
  saldogruppe: string;
  saldo_key: string;
  account_number: string | null;
  accounting_method: AccountingDepreciationMethod;
  accounting_value: string;
  tax_value: string;
  temporary_difference: string;
  accounting_depreciation_year: string;
  tax_depreciation_year: string;
  writedowns_year: string;
  cumulative_writedowns: string;
}

export interface TemporaryDifferencesReport {
  company_id: number;
  year: number;
  tax_posted: boolean;
  items: AssetTemporaryDifference[];
  total_accounting_value: string;
  total_tax_value: string;
  total_temporary_difference: string;
  total_accounting_depreciation_year: string;
  total_tax_depreciation_year: string;
  total_writedowns_year: string;
  deferred_tax_rate: string;
  estimated_deferred_tax: string;
  writedowns: FixedAssetAccountingEvent[];
}

export interface WritedownReversalResult {
  company_id: number;
  reversal: PostedYearVoucher;
  event: FixedAssetAccountingEvent;
}

export const previewMonthlyDepreciation = (
  companyId: number,
  year: number,
  month: number,
): Promise<MonthlyDepreciationPreview> =>
  request<MonthlyDepreciationPreview>(
    `${anleggPath(companyId)}/regnskapsmessig/forhandsvis?year=${year}&month=${month}`,
  );

export const postMonthlyDepreciation = (
  companyId: number,
  year: number,
  month: number,
  assetIds?: number[],
): Promise<MonthlyDepreciationPostResult> =>
  json<MonthlyDepreciationPostResult>(`${anleggPath(companyId)}/regnskapsmessig/for`, 'POST', {
    year,
    month,
    ...(assetIds !== undefined ? { asset_ids: assetIds } : {}),
  });

export const reverseMonthlyDepreciation = (
  companyId: number,
  eventId: number,
  reason?: string | null,
): Promise<MonthlyDepreciationReversalResult> =>
  json<MonthlyDepreciationReversalResult>(
    `${anleggPath(companyId)}/regnskapsmessig/${eventId}/reverser`,
    'POST',
    { reason: reason ?? null },
  );

export const getAssetTemporaryDifferences = (
  companyId: number,
  year: number,
): Promise<TemporaryDifferencesReport> =>
  request<TemporaryDifferencesReport>(`${anleggPath(companyId)}/forskjeller?year=${year}`);

export const postAssetWritedown = (
  companyId: number,
  assetId: number,
  payload: { event_date: string; amount: string; reason: string },
): Promise<FixedAssetAccountingEvent> =>
  json<FixedAssetAccountingEvent>(
    `${anleggPath(companyId)}/${assetId}/nedskrivning`,
    'POST',
    payload,
  );

export const reverseAssetWritedown = (
  companyId: number,
  assetId: number,
  eventId: number,
  reason: string,
): Promise<WritedownReversalResult> =>
  json<WritedownReversalResult>(
    `${anleggPath(companyId)}/${assetId}/nedskrivning/${eventId}/reverser`,
    'POST',
    { reason },
  );

// --- Periodisering (accruals) ----------------------------------------------------

export type AccrualKind = 'forskuddsbetalt_kostnad' | 'forskuddsfakturert_inntekt';
export type AccrualStatus = 'aktiv' | 'fullfort' | 'avbrutt' | 'reversert';
export type InstallmentStatus = 'planlagt' | 'bokfort' | 'avbrutt' | 'reversert';

export interface AccrualPreviewPayload {
  kind: AccrualKind;
  description: string;
  total_amount: string;
  result_account_number: string;
  balance_account_number?: string | null;
  start_month: string;
  months: number;
  for_omklassifisering?: boolean;
  reclassification_date?: string | null;
  source_transaction_id?: number | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  note?: string | null;
}

export interface AccrualCreatePayload extends AccrualPreviewPayload {
  bokfor_forfalte?: boolean;
}

export interface PlannedInstallment {
  installment_no: number;
  period_year: number;
  period_month: number;
  posting_date: string;
  amount: string;
}

export interface PreviewWarning {
  code: string;
  blocking: boolean;
  message: string;
}

export interface ReclassificationPreview {
  posting_date: string;
  debit_account_number: string;
  debit_account_description: string;
  credit_account_number: string;
  credit_account_description: string;
  amount: string;
}

export interface AccrualPreview {
  company_id: number;
  kind: AccrualKind;
  description: string;
  note: string | null;
  total_amount: string;
  result_account_number: string;
  result_account_description: string;
  balance_account_number: string;
  balance_account_description: string;
  will_create_balance_account: boolean;
  start_year: number;
  start_month: number;
  months: number;
  for_omklassifisering: boolean;
  reclassification: ReclassificationPreview | null;
  source_transaction_id: number | null;
  source_voucher_no: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  installments: PlannedInstallment[];
  warnings: PreviewWarning[];
  postable: boolean;
}

export interface AccrualInstallment {
  id: number;
  installment_no: number;
  period_year: number;
  period_month: number;
  posting_date: string;
  amount: string;
  status: InstallmentStatus;
  transaction_id: number | null;
  voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  posted_at: string | null;
  reversed_at: string | null;
}

export interface AccrualSchedule {
  company_id: number;
  id: number;
  journal: string;
  kind: AccrualKind;
  status: AccrualStatus;
  description: string;
  note: string | null;
  total_amount: string;
  result_account_number: string;
  result_account_description: string | null;
  balance_account_number: string;
  balance_account_description: string | null;
  start_year: number;
  start_month: number;
  months: number;
  for_omklassifisering: boolean;
  reclassification_date: string | null;
  reclassification_transaction_id: number | null;
  reclassification_voucher_no: string | null;
  reclassification_reversal_transaction_id: number | null;
  reclassification_reversal_voucher_no: string | null;
  source_transaction_id: number | null;
  source_voucher_no: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  posted_count: number;
  remaining_count: number;
  cancelled_count: number;
  reversed_count: number;
  due_count: number;
  posted_amount: string;
  remaining_amount: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  installments: AccrualInstallment[];
}

export interface AccrualListResponse {
  company_id: number;
  journal: string;
  default_balance_accounts: Record<string, string>;
  schedules: AccrualSchedule[];
}

export interface AccrualPostResponse {
  schedule: AccrualSchedule;
  posted_voucher_ids: number[];
  posted_voucher_nos: string[];
}

export interface AccrualReversalResponse {
  schedule: AccrualSchedule;
  reversal_voucher_ids: number[];
  reversal_voucher_nos: string[];
}

export const previewPeriodisering = (
  companyId: number,
  payload: AccrualPreviewPayload,
): Promise<AccrualPreview> =>
  json<AccrualPreview>(`/api/v1/companies/${companyId}/periodisering/forhandsvis`, 'POST', payload);

export const listPeriodisering = (
  companyId: number,
  status?: AccrualStatus,
): Promise<AccrualListResponse> => {
  const query = status ? `?status=${encodeURIComponent(status)}` : '';
  return request<AccrualListResponse>(`/api/v1/companies/${companyId}/periodisering${query}`);
};

export const getPeriodisering = (
  companyId: number,
  scheduleId: number,
): Promise<AccrualSchedule> =>
  request<AccrualSchedule>(`/api/v1/companies/${companyId}/periodisering/${scheduleId}`);

export const createPeriodisering = (
  companyId: number,
  payload: AccrualCreatePayload,
): Promise<AccrualSchedule> =>
  json<AccrualSchedule>(`/api/v1/companies/${companyId}/periodisering`, 'POST', payload);

export const postPeriodiseringInstallments = (
  companyId: number,
  scheduleId: number,
  payload: { up_to_date?: string | null; installment_ids?: number[] | null } = {},
): Promise<AccrualPostResponse> =>
  json<AccrualPostResponse>(
    `/api/v1/companies/${companyId}/periodisering/${scheduleId}/bokfor`,
    'POST',
    payload,
  );

export const cancelPeriodisering = (
  companyId: number,
  scheduleId: number,
  payload: { reason?: string | null } = {},
): Promise<AccrualSchedule> =>
  json<AccrualSchedule>(
    `/api/v1/companies/${companyId}/periodisering/${scheduleId}/avbryt`,
    'POST',
    payload,
  );

export const reversePeriodisering = (
  companyId: number,
  scheduleId: number,
  payload: {
    explanation: string;
    installment_ids?: number[] | null;
    include_reclassification?: boolean | null;
  },
): Promise<AccrualReversalResponse> =>
  json<AccrualReversalResponse>(
    `/api/v1/companies/${companyId}/periodisering/${scheduleId}/reverser`,
    'POST',
    payload,
  );
