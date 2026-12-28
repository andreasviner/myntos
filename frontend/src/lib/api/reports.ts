import { API_BASE_URL, json, queryString, request } from './core';
import type { Chart } from './ki_chat_analyse';

/** One account behind a line of the accounts. */
export interface ReportAccount {
  account_number: string;
  description: string;
  amount: string;
}

/** One line of a resultatregnskap or balanse; `key` is the same in every year. */
export interface ReportLine {
  key: string;
  label: string;
  /** `gruppe` sums accounts, listed in `accounts`; `sum` adds up lines above. */
  kind: 'gruppe' | 'sum';
  amount: string;
  accounts: ReportAccount[];
}

export interface ReportYear {
  year: number;
  start_date: string;
  end_date: string;
  closed: boolean;
  voucher_count: number;
  /** The date of the year's last voucher; null when nothing is posted in it. */
  last_entry: string | null;
  resultat: ReportLine[];
  balanse: ReportLine[];
}

export interface ReportPeriod {
  start_date: string;
  end_date: string;
  voucher_count: number;
  last_entry: string | null;
  resultat: ReportLine[];
  balanse: ReportLine[];
}

export interface Accounts {
  company_id: number;
  /** Newest first. */
  years: ReportYear[];
  /** Populated when a custom date range (`fra`, `til`) was requested. */
  period: ReportPeriod | null;
}

export interface TrialBalanceRow {
  account_number: string;
  description: string;
  account_type: 'eiendel' | 'gjeld' | 'egenkapital' | 'inntekt' | 'kostnad';
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  period_net: string;
  closing_balance: string;
  is_derived: boolean;
}

export interface TrialBalanceTotals {
  opening_debit: string;
  opening_credit: string;
  period_debit: string;
  period_credit: string;
  period_net: string;
  closing_debit: string;
  closing_credit: string;
  balanced: boolean;
}

export interface TrialBalance {
  company_id: number;
  start_date: string;
  end_date: string;
  rows: TrialBalanceRow[];
  totals: TrialBalanceTotals;
  undisposed_prior_result: string;
}

export interface GeneralLedgerLine {
  transaction_date: string;
  voucher_id: number;
  voucher_no: string;
  journal: string;
  description: string;
  party_name: string | null;
  tax_code: string | null;
  debit: string;
  credit: string;
  running_balance: string;
}

export interface GeneralLedgerAccount {
  account_number: string;
  description: string;
  account_type: 'eiendel' | 'gjeld' | 'egenkapital' | 'inntekt' | 'kostnad';
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  closing_balance: string;
  lines: GeneralLedgerLine[];
}

export interface GeneralLedger {
  company_id: number;
  start_date: string;
  end_date: string;
  account_filter: string | null;
  accounts: GeneralLedgerAccount[];
  total_debit: string;
  total_credit: string;
  line_count: number;
}

export interface AgingBreakdown {
  ikke_forfalt: string;
  dager_1_30: string;
  dager_31_60: string;
  dager_61_90: string;
  over_90: string;
}

export interface OpenItem {
  reference: string;
  document_date: string;
  due_date: string;
  days_overdue: number;
  amount: string;
  description: string;
}

export interface SubledgerParty {
  party_id: number;
  party_number: string;
  name: string;
  orgnr: string | null;
  balance_account: string;
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  closing_balance: string;
  aging: AgingBreakdown;
  open_items: OpenItem[];
}

export interface SubledgerTotals {
  opening_balance: string;
  period_debit: string;
  period_credit: string;
  closing_balance: string;
  aging: AgingBreakdown;
}

export interface SubledgerReport {
  company_id: number;
  party_type: 'kunde' | 'leverandor';
  as_of: string;
  period_start: string;
  control_accounts: string[];
  parties: SubledgerParty[];
  totals: SubledgerTotals;
  control_account_balance: string;
  unallocated_balance: string;
  reconciles: boolean;
}

export interface VatSummaryRow {
  standard_tax_code: string;
  tax_code: string;
  description: string;
  side: 'utgaaende' | 'inngaaende' | 'ikke_rapporterbar';
  is_reportable: boolean;
  rate: string;
  vat_specification: string | null;
  basis: string | null;
  vat_amount: string;
  line_count: number;
}

export interface VatLineDetail {
  gl_posting_date: string;
  transaction_date: string;
  voucher_id: number;
  voucher_no: string;
  journal: string;
  account_number: string;
  account_description: string;
  description: string;
  party_name: string | null;
  tax_code: string;
  standard_tax_code: string;
  is_reportable: boolean;
  vat_specification: string | null;
  rate: string;
  basis: string;
  output_vat: string;
  input_vat: string;
  net_vat: string;
}

export interface VatReport {
  company_id: number;
  start_date: string;
  end_date: string;
  summary: VatSummaryRow[];
  lines: VatLineDetail[];
  total_output_vat: string;
  total_input_vat: string;
  net_vat: string;
}


/** Resultat og balanse for every financial year, optionally plus a custom period. */
export const getAccounts = (
  companyId: number,
  range?: { fra?: string; til?: string },
): Promise<Accounts> =>
  request<Accounts>(
    `/api/v1/companies/${companyId}/regnskap${queryString({ fra: range?.fra, til: range?.til })}`,
  );

/** Download URL for Resultatregnskap og balanse (PDF or Excel CSV). */
export const accountsExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  range?: { fra?: string; til?: string },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/${format}${queryString({
    fra: range?.fra,
    til: range?.til,
  })}`;

/** Saldobalanse (trial balance) for a date range. */
export const getTrialBalance = (
  companyId: number,
  params?: { fra?: string; til?: string; inkluderNull?: boolean },
): Promise<TrialBalance> =>
  request<TrialBalance>(
    `/api/v1/companies/${companyId}/regnskap/saldobalanse${queryString({
      fra: params?.fra,
      til: params?.til,
      inkluder_null: params?.inkluderNull ? true : undefined,
    })}`,
  );

/** Download URL for Saldobalanse (PDF or Excel CSV). */
export const trialBalanceExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { fra?: string; til?: string; inkluderNull?: boolean },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/saldobalanse/${format}${queryString({
    fra: params?.fra,
    til: params?.til,
    inkluder_null: params?.inkluderNull ? true : undefined,
  })}`;

/** Hovedbok (general ledger specification) for a date range, optionally filtered to one account. */
export const getGeneralLedger = (
  companyId: number,
  params?: { fra?: string; til?: string; konto?: string },
): Promise<GeneralLedger> =>
  request<GeneralLedger>(
    `/api/v1/companies/${companyId}/regnskap/hovedbok${queryString({
      fra: params?.fra,
      til: params?.til,
      konto: params?.konto,
    })}`,
  );

/** Download URL for Hovedbok (PDF or Excel CSV). */
export const generalLedgerExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { fra?: string; til?: string; konto?: string },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/hovedbok/${format}${queryString({
    fra: params?.fra,
    til: params?.til,
    konto: params?.konto,
  })}`;

/** Kunde- eller leverandørspesifikasjon (open items & aging reconciled to 1500/2400). */
export const getSubledger = (
  companyId: number,
  params?: { type?: 'kunde' | 'leverandor'; per?: string; fra?: string; inkluderNull?: boolean },
): Promise<SubledgerReport> =>
  request<SubledgerReport>(
    `/api/v1/companies/${companyId}/regnskap/reskontro${queryString({
      type: params?.type,
      per: params?.per,
      fra: params?.fra,
      inkluder_null: params?.inkluderNull ? true : undefined,
    })}`,
  );

/** Download URL for Kunde- eller leverandørspesifikasjon (PDF or Excel CSV). */
export const subledgerExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { type?: 'kunde' | 'leverandor'; per?: string; fra?: string; inkluderNull?: boolean },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/reskontro/${format}${queryString({
    type: params?.type,
    per: params?.per,
    fra: params?.fra,
    inkluder_null: params?.inkluderNull ? true : undefined,
  })}`;

/** MVA-spesifikasjon (VAT report by SAF-T code with underlying voucher lines). */
export const getVatReport = (
  companyId: number,
  params?: { fra?: string; til?: string },
): Promise<VatReport> =>
  request<VatReport>(
    `/api/v1/companies/${companyId}/regnskap/mva-spesifikasjon${queryString({
      fra: params?.fra,
      til: params?.til,
    })}`,
  );

/** Download URL for MVA-spesifikasjon (PDF or Excel CSV). */
export const vatReportExportUrl = (
  companyId: number,
  format: 'pdf' | 'csv',
  params?: { fra?: string; til?: string },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/regnskap/mva-spesifikasjon/${format}${queryString({
    fra: params?.fra,
    til: params?.til,
  })}`;

// --- Budgets and budget vs. actual (budsjett) ---------------------------------------

export interface EligibleBudgetAccount {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  group_label: string;
  is_active: boolean;
}

export interface BudgetGroupMeta {
  key: string;
  label: string;
  side: 'inntekt' | 'kostnad';
}

export interface BudgetRow {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  group_label: string;
  maneder: string[];
  arsbelop: string;
}

export interface VarianceFigure {
  budsjett: string;
  regnskap: string;
  avvik_kr: string;
  avvik_prosent: string | null;
  gunstig: boolean;
}

export interface VarianceTotals {
  inntekter: VarianceFigure;
  kostnader: VarianceFigure;
  resultat: VarianceFigure;
}

export interface MonthlyVariance {
  maned: number;
  label: string;
  inntekter: VarianceFigure;
  kostnader: VarianceFigure;
  resultat: VarianceFigure;
}

export interface AccountVariance {
  account_number: string;
  description: string;
  side: 'inntekt' | 'kostnad';
  group_key: string;
  hittil: VarianceFigure;
  ar: VarianceFigure;
  maneder: VarianceFigure[];
}

export interface GroupVariance {
  key: string;
  label: string;
  side: 'inntekt' | 'kostnad';
  hittil: VarianceFigure;
  ar: VarianceFigure;
  maneder: VarianceFigure[];
  kontoer: AccountVariance[];
}

export interface BudgetComparisonResponse {
  company_id: number;
  year: number;
  name: string;
  notes: string | null;
  tom_maned: number;
  hittil: VarianceTotals;
  ar: VarianceTotals;
  maneder: MonthlyVariance[];
  grupper: GroupVariance[];
  diagrammer: Chart[];
}

// --- Cash flow forecast (likviditetsprognose, Tier 3 #45) -------------------

export type CashForecastCategory =
  | 'kundefordring'
  | 'leverandorgjeld'
  | 'fast_faktura'
  | 'mva'
  | 'lonn'
  | 'forskuddstrekk'
  | 'aga';

export interface CashAccountBalance {
  account_number: string;
  description: string;
  balance: string;
}

export interface LiveBankAccountSnapshot {
  /** Null for an account that comes from a direct bank connection, not over PSD2. */
  connected_account_id: number | null;
  name: string | null;
  account: string | null;
  currency: string;
  booked_balance: string | null;
  available_balance: string | null;
  balance_fetched_at: string | null;
  last_synced_at: string | null;
  consent_status: string | null;
  /** The day the balance is true for. */
  balance_date: string | null;
}

export interface CashForecastEvent {
  event_date: string;
  category: CashForecastCategory;
  category_label: string;
  description: string;
  counterparty: string | null;
  reference: string | null;
  amount: string;
  is_projected: boolean;
  is_overdue: boolean;
  source_route: string;
  source_id: number | null;
  currency_note: string | null;
}

export interface CashForecastPoint {
  period: string;
  label: string;
  start_date: string;
  end_date: string;
  opening_balance: string;
  inflows: string;
  outflows: string;
  net_change: string;
  closing_balance: string;
  event_count: number;
}

export interface CashForecast {
  company_id: number;
  as_of: string;
  horizon_days: number;
  horizon_end: string;
  include_recurring: boolean;
  include_payroll: boolean;
  include_mva: boolean;
  opening_balance: string;
  ending_balance: string;
  lowest_balance: string;
  lowest_balance_date: string;
  goes_negative: boolean;
  total_inflows: string;
  total_outflows: string;
  net_change: string;
  overdue_receivables_total: string;
  overdue_payables_total: string;
  cash_accounts: CashAccountBalance[];
  weekly_points: CashForecastPoint[];
  monthly_points: CashForecastPoint[];
  events: CashForecastEvent[];
  overdue_items: CashForecastEvent[];
  warnings: string[];
  opening_balance_source?: 'gl' | 'live_bank';
  gl_opening_balance?: string;
  live_bank_accounts?: LiveBankAccountSnapshot[];
  live_booked_total?: string | null;
  live_available_total?: string | null;
  gl_vs_live_bank_diff?: string | null;
  pending_psd2_payments_count?: number;
  pending_psd2_payments_total?: string;
}

export interface CashForecastOptions {
  dager?: number;
  inkluder_faste?: boolean;
  inkluder_lonn?: boolean;
  inkluder_mva?: boolean;
  bruk_banksaldo?: boolean;
}

const cashForecastQuery = (options?: CashForecastOptions): string =>
  queryString({
    dager: options?.dager !== undefined ? String(options.dager) : undefined,
    inkluder_faste: options?.inkluder_faste,
    inkluder_lonn: options?.inkluder_lonn,
    inkluder_mva: options?.inkluder_mva,
    bruk_banksaldo: options?.bruk_banksaldo,
  });

/** Live deterministic cash flow forecast (likviditetsprognose). */
export const getCashForecast = (
  companyId: number,
  options?: CashForecastOptions,
): Promise<CashForecast> =>
  request<CashForecast>(
    `/api/v1/companies/${companyId}/likviditet${cashForecastQuery(options)}`,
  );

/** Download URL for the Norwegian Excel CSV cash flow forecast. */
export const cashForecastCsvUrl = (companyId: number, options?: CashForecastOptions): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/likviditet/csv${cashForecastQuery(options)}`;

// --- Reconciliation center, auditor ZIP, and guided tax bookings (Tier 3 #41/#43) -

export type ReconciliationCheckStatus =
  | 'avstemt'
  | 'avvik'
  | 'mangler_grunnlag'
  | 'ikke_relevant';

export interface ReconciliationDetailMetric {
  label: string;
  value: string;
  amount: string | null;
}

export interface ReconciliationCheck {
  code: string;
  title: string;
  status: ReconciliationCheckStatus;
  accounts: string[];
  gl_balance: string | null;
  reference_balance: string | null;
  difference: string | null;
  summary: string;
  drilldown_href: string;
  drilldown_label: string;
  metrics: ReconciliationDetailMetric[];
  issues: string[];
}

export interface ReconciliationSummary {
  avstemt_antall: number;
  avvik_antall: number;
  mangler_grunnlag_antall: number;
  ikke_relevant_antall: number;
}

export interface ReconciliationTaxBalances {
  as_of: string;
  account_2500_provision: string;
  account_2540_advance_tax: string;
  net_payable: string;
}

export interface ReconciliationSkatteetatenSummary {
  tilgjengelig: boolean;
  status: string;
  status_melding: string | null;
  sum_utestaaende: string;
  sum_forfalt: string;
  sum_tilgode: string;
  netto_saldo: string;
  krav_antall: number;
}

export interface Psd2AccountReconciliationSnapshot {
  connected_account_id: number;
  name: string | null;
  account: string | null;
  currency: string;
  booked_balance: string | null;
  available_balance: string | null;
  balance_fetched_at: string | null;
  last_synced_at: string | null;
  consent_status: string;
}

export interface BankPsd2Summary {
  psd2_connected_count: number;
  psd2_booked_total: string | null;
  psd2_available_total: string | null;
  psd2_last_synced_at: string | null;
  psd2_expiring_consents: number;
  psd2_accounts: Psd2AccountReconciliationSnapshot[];
}

export interface ReconciliationReport {
  company_id: number;
  year: number;
  as_of: string;
  organisation_form: string | null;
  summary: ReconciliationSummary;
  checks: ReconciliationCheck[];
  bank?: BankPsd2Summary;
  tax_balances: ReconciliationTaxBalances;
  skatteetaten: ReconciliationSkatteetatenSummary | null;
}

export type SettlementDirection = 'restskatt' | 'tilgode' | 'oppgjort';

export interface PlannedTaxLine {
  account_number: string;
  account_description: string;
  description: string;
  debit: string;
  credit: string;
}

export interface ForskuddsskattPayload {
  income_year: number;
  payment_date: string;
  amount: string;
  term?: number | null;
  description?: string | null;
  preview_only?: boolean;
}

export interface ForskuddsskattResult {
  company_id: number;
  preview_only: boolean;
  voucher_id: number | null;
  voucher_no: string | null;
  journal_id: string;
  voucher_type: string;
  income_year: number;
  payment_date: string;
  amount: string;
  term: number | null;
  organisation_form: string | null;
  is_enk: boolean;
  description: string;
  explanation: string;
  lines: PlannedTaxLine[];
  total_debit: string;
  total_credit: string;
  postable: boolean;
  blocking_reason: string | null;
  notes: string[];
}

export interface SkatteoppgjorPayload {
  income_year: number;
  settlement_date: string;
  assessed_tax: string;
  advance_tax_paid?: string | null;
  provision_booked?: string | null;
  interest_amount?: string;
  settlement_direction?: SettlementDirection | null;
  book_bank_settlement?: boolean;
  description?: string | null;
  preview_only?: boolean;
}

export interface SkatteoppgjorResult {
  company_id: number;
  preview_only: boolean;
  voucher_id: number | null;
  voucher_no: string | null;
  journal_id: string;
  voucher_type: string;
  income_year: number;
  settlement_date: string;
  organisation_form: string | null;
  is_enk: boolean;
  assessed_tax: string;
  advance_tax_paid: string;
  provision_booked: string;
  tax_correction: string;
  interest_amount: string;
  net_payable: string;
  settlement_direction: SettlementDirection;
  book_bank_settlement: boolean;
  description: string;
  lines: PlannedTaxLine[];
  total_debit: string;
  total_credit: string;
  postable: boolean;
  blocking_reason: string | null;
  notes: string[];
}

function reconciliationQuery(params?: {
  aar?: number;
  dato?: string;
  fra_skatteetaten?: boolean;
}): string {
  const query = new URLSearchParams();
  if (params?.aar !== undefined) query.set('aar', String(params.aar));
  if (params?.dato !== undefined && params.dato.trim() !== '') query.set('dato', params.dato.trim());
  if (params?.fra_skatteetaten === true) query.set('fra_skatteetaten', 'true');
  const encoded = query.toString();
  return encoded === '' ? '' : `?${encoded}`;
}

export const getReconciliation = (
  companyId: number,
  params?: { aar?: number; dato?: string; fra_skatteetaten?: boolean },
): Promise<ReconciliationReport> =>
  request<ReconciliationReport>(
    `/api/v1/companies/${companyId}/avstemming${reconciliationQuery(params)}`,
  );

export const reconciliationZipUrl = (
  companyId: number,
  params?: { aar?: number; dato?: string; fra_skatteetaten?: boolean },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/avstemming/dokumentasjon.zip${reconciliationQuery(params)}`;

export const bookForskuddsskatt = (
  companyId: number,
  payload: ForskuddsskattPayload,
): Promise<ForskuddsskattResult> =>
  json<ForskuddsskattResult>(
    `/api/v1/companies/${companyId}/avstemming/forskuddsskatt`,
    'POST',
    payload,
  );

export const previewSkatteoppgjor = (
  companyId: number,
  payload: Omit<SkatteoppgjorPayload, 'preview_only'>,
): Promise<SkatteoppgjorResult> =>
  json<SkatteoppgjorResult>(
    `/api/v1/companies/${companyId}/avstemming/skatteoppgjor/forhandsvis`,
    'POST',
    payload,
  );

export const bookSkatteoppgjor = (
  companyId: number,
  payload: SkatteoppgjorPayload,
): Promise<SkatteoppgjorResult> =>
  json<SkatteoppgjorResult>(
    `/api/v1/companies/${companyId}/avstemming/skatteoppgjor`,
    'POST',
    payload,
  );
