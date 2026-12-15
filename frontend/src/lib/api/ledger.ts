import type { AccountType, AttachmentInfo, TaxCode } from './cashflow';
import { API_BASE_URL, json, queryString, request } from './core';
import type { PartyType } from './parties_quotes';

// --- Inngående balanse og årsavslutning --------------------------------------------
//
// Both are review-then-post. The review comes from the backend (`.../kontroll`,
// the closing plan) and the page shows it as it is: the sums and the findings
// are the server's, never recomputed here, for the reason lib/format.ts gives.

export interface YearFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

/** One opening line as typed or as read from a saldobalanse. Amounts are strings. */
export interface OpeningLineInput {
  account_number: string;
  debit: string;
  credit: string;
  party_id: number | null;
  description: string | null;
}

export interface OpeningLine extends OpeningLineInput {
  account_description: string | null;
  party_name: string | null;
}

export interface OpeningReview {
  company_id: number;
  year: number | null;
  lines: OpeningLine[];
  total_debit: string;
  total_credit: string;
  difference: string;
  postable: boolean;
  findings: YearFinding[];
  source_filename?: string | null;
  source_sha256?: string | null;
}

export interface OpeningVoucher {
  id: number;
  voucher_no: string;
  transaction_date: string;
  posted_at: string | null;
  is_reversal: boolean;
  reversed: boolean;
  corrects_id: number | null;
  total: string;
  lines: OpeningLine[];
}

export interface OpeningState {
  company_id: number;
  year: number | null;
  allowed: boolean;
  refusal: string | null;
  standing: OpeningVoucher | null;
  history: OpeningVoucher[];
}

export interface PostedYearVoucher {
  company_id: number;
  id: number;
  voucher_no: string;
  transaction_date: string;
  description: string;
  total: string;
  attachment_id?: number | null;
  attachment_filename?: string | null;
  attachment_sha256?: string | null;
}

export interface OpeningArchiveSource {
  source_kind?: 'saldobalanse' | 'saft' | 'manuell';
  source_filename?: string | null;
  source_sha256?: string | null;
  archive_saldobalanse?: boolean;
}

const openingPath = (companyId: number): string => `/api/v1/companies/${companyId}/inngaende-balanse`;

export const getOpeningState = (companyId: number): Promise<OpeningState> =>
  request<OpeningState>(openingPath(companyId));

export const reviewOpening = (companyId: number, lines: OpeningLineInput[]): Promise<OpeningReview> =>
  json<OpeningReview>(`${openingPath(companyId)}/kontroll`, 'POST', { lines });

/** Reads a saldobalanse CSV into lines and reviews them. Nothing is posted or kept. */
export const readSaldobalanse = (companyId: number, file: File): Promise<OpeningReview> => {
  const form = new FormData();
  form.append('file', file);
  return request<OpeningReview>(`${openingPath(companyId)}/saldobalanse`, { method: 'POST', body: form });
};

/** An account a SAF-T file has a balance on that the kontoplan does not have yet. */
export interface SaftAccountToAdd {
  number: string;
  description: string;
  account_type: AccountType;
  grouping_category: string;
  grouping_code: string;
  /** The file's own account ids that land on this number. */
  source_accounts: string[];
}

/** A customer or supplier with open items in a SAF-T file that Myntos does not have. */
export interface SaftPartyToAdd {
  party_type: PartyType;
  name: string;
  orgnr: string | null;
  party_id: string | null;
  address_line: string | null;
  postal_code: string | null;
  city: string | null;
  source_id: string;
}

export interface SaftOpening extends OpeningReview {
  source: {
    software: string | null;
    audit_file_version: string;
    orgnr: string;
    company_name: string;
    start_date: string;
    end_date: string;
    /** Which of the file's balances were read: its opening ones, or the year before's closing. */
    balances: 'inngaende' | 'utgaende';
  };
  accounts_to_add: SaftAccountToAdd[];
  parties_to_add: SaftPartyToAdd[];
}

/** Reads the previous program's SAF-T file (XML or ZIP) into lines. Nothing is posted or kept. */
export const readSaft = (companyId: number, file: File): Promise<SaftOpening> => {
  const form = new FormData();
  form.append('file', file);
  return request<SaftOpening>(`${openingPath(companyId)}/saft`, { method: 'POST', body: form });
};

// --- The bilagsjournal ----------------------------------------------------------------

export interface VoucherLine {
  account_number: string;
  account_description: string;
  description: string | null;
  debit: string;
  credit: string;
  party_name: string | null;
  tax_code: string | null;
  dimensions: string[];
}

export interface Voucher {
  id: number;
  journal: string;
  journal_description: string;
  voucher_no: string;
  transaction_date: string;
  description: string;
  voucher_type: string | null;
  source_document: string | null;
  total: string;
  reverses_id: number | null;
  reversed_by_id: number | null;
  created_by_name: string | null;
  lines: VoucherLine[];
  /** With an account asked about: the voucher's movement on it, debit positive. */
  movement: string | null;
  balance: string | null;
  /** The files the bilag archive holds for it, each downloaded with `documentUrl`. */
  documents: VoucherDocument[];
}

export interface VoucherDocument {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
}

export interface VoucherPage {
  company_id: number;
  year: number;
  month: number | null;
  total_count: number;
  offset: number;
  vouchers: Voucher[];
  journals: { code: string; description: string; vouchers: number }[];
  account_number: string | null;
  account_description: string | null;
  opening_balance: string | null;
  closing_balance: string | null;
}

export interface VoucherFilter {
  year: number;
  month?: number | null;
  journal?: string | null;
  account?: string | null;
  search?: string | null;
  /** Only vouchers with a document in the bilag archive. */
  withDocuments?: boolean;
  /** The newest first; the API's default is the oldest first. */
  newestFirst?: boolean;
  offset?: number;
}

export function listVouchers(companyId: number, filter: VoucherFilter): Promise<VoucherPage> {
  const query = new URLSearchParams({ aar: String(filter.year) });
  if (filter.month) query.set('maaned', String(filter.month));
  if (filter.journal) query.set('journal', filter.journal);
  if (filter.account) query.set('konto', filter.account);
  if (filter.search) query.set('sok', filter.search);
  if (filter.withDocuments) query.set('med_dokument', 'true');
  if (filter.newestFirst) query.set('rekkefolge', 'nyeste');
  if (filter.offset) query.set('fra', String(filter.offset));
  return request<VoucherPage>(`/api/v1/companies/${companyId}/bilag?${query.toString()}`);
}

/** Posts the opening balance; `correct` reverses the standing one and replaces it. */
export const postOpening = (
  companyId: number,
  lines: OpeningLineInput[],
  correct: boolean,
  source?: OpeningArchiveSource,
): Promise<PostedYearVoucher> =>
  json<PostedYearVoucher>(openingPath(companyId), 'POST', {
    lines,
    korriger: correct,
    ...(source ?? {}),
  });

export const reverseOpening = (companyId: number): Promise<PostedYearVoucher> =>
  request<PostedYearVoucher>(`${openingPath(companyId)}/reversering`, { method: 'POST' });

export interface YearEvent {
  /** `opplost`: the books ended early at the dissolution; `opplost_angret`: undone. */
  action: 'avsluttet' | 'gjenapnet' | 'opplost' | 'opplost_angret';
  occurred_at: string;
  user_id: number | null;
  reason: string | null;
  result: string | null;
  tax: string | null;
  deferred_tax?: string | null;
}

export interface FinancialYearStatus {
  company_id: number;
  year: number;
  start_date: string;
  end_date: string;
  closed: boolean;
  closed_at: string | null;
  events: YearEvent[];
}

export const listFinancialYears = (companyId: number): Promise<FinancialYearStatus[]> =>
  request<FinancialYearStatus[]>(`/api/v1/companies/${companyId}/regnskapsaar`);

export interface PlannedLine {
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}

export interface ClosingPlan {
  company_id: number;
  year: number;
  organisation_form: string | null;
  closed: boolean;
  closed_at: string | null;
  revenue: string;
  costs: string;
  result_before_tax: string;
  tax: string;
  deferred_tax?: string;
  deferred_tax_liability?: string;
  deferred_tax_asset?: string;
  temporary_differences?: string | null;
  recognize_deferred_tax_asset?: boolean;
  result: string;
  tax_lines: PlannedLine[];
  disposition_lines: PlannedLine[];
  closable: boolean;
  findings: YearFinding[];
}

export interface DeferredTaxInput {
  temporaryDifferences?: string | null;
  recognizeDeferredTaxAsset?: boolean;
}

const closingPath = (companyId: number): string => `/api/v1/companies/${companyId}/arsavslutning`;

export const getClosingPlan = (
  companyId: number,
  year: number,
  tax: string,
  deferred?: DeferredTaxInput,
): Promise<ClosingPlan> => {
  const params = new URLSearchParams({ aar: String(year), skattekostnad: tax || '0' });
  if (deferred?.temporaryDifferences !== undefined && deferred.temporaryDifferences !== null) {
    params.set('midlertidige_forskjeller', deferred.temporaryDifferences);
  }
  if (deferred?.recognizeDeferredTaxAsset === true) {
    params.set('balansefor_utsatt_skattefordel', 'true');
  }
  return request<ClosingPlan>(`${closingPath(companyId)}?${params.toString()}`);
};

export const closeYear = (
  companyId: number,
  year: number,
  tax: string,
  deferred?: DeferredTaxInput,
): Promise<ClosingPlan & { vouchers: PostedYearVoucher[] }> =>
  json(closingPath(companyId), 'POST', {
    aar: year,
    skattekostnad: tax || '0',
    ...(deferred?.temporaryDifferences !== undefined && deferred.temporaryDifferences !== null
      ? { midlertidige_forskjeller: deferred.temporaryDifferences }
      : {}),
    balansefor_utsatt_skattefordel: deferred?.recognizeDeferredTaxAsset === true,
    bekreftet: true,
  });

export const reopenYear = (
  companyId: number,
  year: number,
  reason: string,
): Promise<{ company_id: number; year: number; reversals: PostedYearVoucher[] }> =>
  json(`${closingPath(companyId)}/gjenapning`, 'POST', { aar: year, begrunnelse: reason, bekreftet: true });

/** Where a company's books stand at the dissolution. */
export interface WindingUp {
  company_id: number;
  /** The last day of the books, or null while the company is in business. */
  last_day: string | null;
  year: number | null;
  year_closed: boolean;
}

/**
 * End the books on a dissolved company's last day (an ISO date). The year then
 * ends there, nothing can be posted after it, and its skattemelding is a
 * forhåndsfastsetting. Refused with `winding_up_conflict` when anything is
 * dated after the day, and `invalid_winding_up_date` for a day in the future.
 */
export const windUp = (companyId: number, lastDay: string): Promise<WindingUp> =>
  json<WindingUp>(`${closingPath(companyId)}/opplosning`, 'POST', {
    siste_dag: lastDay,
    bekreftet: true,
  });

/** Let the last year run to 31 December again, while it is open. */
export const undoWindUp = (companyId: number): Promise<WindingUp> =>
  request<WindingUp>(`${closingPath(companyId)}/opplosning/angre`, { method: 'POST' });

// --- Manuelt bilag ----------------------------------------------------------------
//
// Accounts with debit and credit and a written reason, no bank line: the
// year-end adjustments. Review-then-post like the opening balance, and the
// review is the backend's. Corrections and reversals are their own routes,
// because the register's reversal refuses a manual voucher.

/** One line as typed. With a `tax_code` the amount includes VAT. */
export interface ManualLineInput {
  account_number: string;
  debit: string;
  credit: string;
  description: string | null;
  party_id: number | null;
  tax_code: string | null;
  /** Kept through a correction so it does not drop what an agent or the register set. */
  dimension_value_ids?: number[];
}

export interface ManualVoucherInput {
  occurred_on: string;
  description: string;
  /** Why it is posted (bokføringsforskriften § 5-12). Filed beside the voucher for good. */
  explanation: string;
  lines: ManualLineInput[];
}

/** A line as it is (or would be) posted. `generated` marks the VAT lines Myntos adds. */
export interface ManualLine {
  from_line: number;
  account_number: string;
  account_description: string | null;
  description: string;
  debit: string;
  credit: string;
  party_id: number | null;
  party_name: string | null;
  tax_code: string | null;
  vat_amount: string | null;
  generated: boolean;
  dimension_value_ids: number[];
}

export interface ManualReview {
  company_id: number;
  year: number;
  occurred_on: string;
  description: string;
  explanation: string;
  corrects_id: number | null;
  lines: ManualLine[];
  total_debit: string;
  total_credit: string;
  difference: string;
  postable: boolean;
  findings: YearFinding[];
}

export interface ManualVoucher {
  company_id: number;
  id: number;
  voucher_no: string;
  journal: string;
  occurred_on: string;
  posted_at: string | null;
  description: string;
  explanation: string | null;
  total: string;
  lines: ManualLine[];
  /** The voucher as it was typed: what a correction starts from. */
  input_lines: (ManualLineInput & { dimension_value_ids: number[] })[];
  is_reversal: boolean;
  reverses_id: number | null;
  reversed_by_id: number | null;
  corrects_id: number | null;
  corrected_by_id: number | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_via: string | null;
  attachments: AttachmentInfo[];
}

export interface ManualVoucherList {
  company_id: number;
  year: number;
  closed: boolean;
  tax_codes: TaxCode[];
  entries: ManualVoucher[];
}

const manualPath = (companyId: number): string => `/api/v1/companies/${companyId}/manuelt-bilag`;

export const listManualVouchers = (companyId: number, year: number): Promise<ManualVoucherList> =>
  request<ManualVoucherList>(`${manualPath(companyId)}?aar=${year}`);

export const getManualVoucher = (companyId: number, voucherId: number): Promise<ManualVoucher> =>
  request<ManualVoucher>(`${manualPath(companyId)}/${voucherId}`);

/** The review. Stores nothing; `correctsId` reviews it as the replacement of that voucher. */
export const reviewManualVoucher = (
  companyId: number,
  voucher: ManualVoucherInput,
  correctsId: number | null = null,
): Promise<ManualReview> =>
  json<ManualReview>(`${manualPath(companyId)}/kontroll`, 'POST', { ...voucher, corrects_id: correctsId });

export const postManualVoucher = (companyId: number, voucher: ManualVoucherInput): Promise<ManualVoucher> =>
  json<ManualVoucher>(manualPath(companyId), 'POST', voucher);

/** Reverses `voucherId` and posts `voucher` in its place, linked. Answers with the replacement. */
export const correctManualVoucher = (
  companyId: number,
  voucherId: number,
  voucher: ManualVoucherInput,
): Promise<ManualVoucher> => json<ManualVoucher>(`${manualPath(companyId)}/${voucherId}`, 'PUT', voucher);

export const reverseManualVoucher = (
  companyId: number,
  voucherId: number,
  explanation: string,
): Promise<ManualVoucher> =>
  json<ManualVoucher>(`${manualPath(companyId)}/${voucherId}/reversering`, 'POST', { explanation });

// --- Kontoplan --------------------------------------------------------------------

export interface LedgerAccount {
  id: number;
  number: string;
  description: string;
  account_type: AccountType;
  is_active: boolean;
  /** Used by Myntos itself: cannot be deactivated or deleted. */
  is_locked: boolean;
  /** Anything ever posted to it; such an account can only be deactivated. */
  has_postings: boolean;
  created_date: string | null;
  /** Null only for an account added after the year was closed. */
  grouping_category: string | null;
  grouping_code: string | null;
  /** Set when a person chose the post; null when the seed or the default did. */
  grouping_chosen_at: string | null;
  /**
   * The company's money sits here, so the overview counts it as the bank:
   * always 1920 and 1900, and any other account marked as a bank account.
   */
  is_bank_account: boolean;
}

export interface GroupingOption {
  category: string;
  code: string;
  description: string;
}

export interface Kontoplan {
  year: number;
  /** A closed year's groupings are not changed. */
  closed: boolean;
  /** Whose published list the options come from; differs from `year` before one is out. */
  list_year: number;
  accounts: LedgerAccount[];
  groupings: GroupingOption[];
}

export const getKontoplan = (companyId: number, year: number): Promise<Kontoplan> =>
  request<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan?aar=${year}`);

export const suggestAccount = (
  companyId: number,
  number: string,
  year: number,
): Promise<{ account_type: AccountType; grouping_category: string; grouping_code: string }> =>
  request(
    `/api/v1/companies/${companyId}/kontoplan/forslag?nummer=${encodeURIComponent(number)}&aar=${year}`,
  );

export const createAccount = (
  companyId: number,
  year: number,
  payload: {
    number: string;
    description: string;
    account_type?: AccountType | null;
    grouping_category?: string | null;
    grouping_code?: string | null;
  },
): Promise<Kontoplan> =>
  json<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan?aar=${year}`, 'POST', payload);

export const updateAccount = (
  companyId: number,
  accountId: number,
  year: number,
  payload: { description?: string; is_active?: boolean; is_bank_account?: boolean },
): Promise<Kontoplan> =>
  json<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan/${accountId}?aar=${year}`, 'PATCH', payload);

export const setGrouping = (
  companyId: number,
  accountId: number,
  payload: { year: number; grouping_category: string; grouping_code: string },
): Promise<Kontoplan> =>
  json<Kontoplan>(`/api/v1/companies/${companyId}/kontoplan/${accountId}/gruppering`, 'PUT', payload);

export const deleteAccount = (companyId: number, accountId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/kontoplan/${accountId}`, { method: 'DELETE' });

// --- Dimensjoner: avdelinger, prosjekter, driftsgrener ------------------------------

/** One value of a dimension: avdeling 20 «Jordbruk», driftsgren 6110. */
export interface DimensionValue {
  /** What an entry sends in `dimension_value_ids`. */
  id: number;
  /** The code, never changed: «6110», «20», «P-104». */
  value: string;
  description: string;
  is_active: boolean;
  /** Posted lines carrying it. Above zero it is switched off, never deleted. */
  lines: number;
}

/** A second way to sort the books beside the account (SAF-T's analysis type). */
export interface Dimension {
  id: number;
  code: string;
  description: string;
  is_active: boolean;
  /** `AVDELING`, `PROSJEKT`, `DRIFTSGR` or `PRODUKT` when Myntos knows it as one. */
  kind: string | null;
  /** What the report calls lines with no value: «Uten driftsgren». */
  without_label: string;
  values: DimensionValue[];
}

/** NIBIO's lists, offered only when the books have the farming add-on. */
export interface DimensionSuggestions {
  landbruk: boolean;
  source: string | null;
  sets: {
    kind: string;
    description: string;
    dimension_id: number | null;
    values: { code: string; name: string; group: string; added: boolean }[];
  }[];
}

export interface DimensionFigures {
  income: string;
  costs: string;
  result: string;
}

export interface DimensionResultRow {
  /** Null on «Uten …» and on the total. */
  value_id: number | null;
  value: string | null;
  description: string;
  is_active: boolean;
  total: DimensionFigures;
  /** Twelve, January first. */
  months: (DimensionFigures & { month: number })[];
}

export interface DimensionResult {
  year: number;
  dimension: Dimension;
  rows: DimensionResultRow[];
  unallocated: DimensionResultRow;
  total: DimensionResultRow;
  partly_allocated: number;
}

export const listDimensions = (companyId: number): Promise<Dimension[]> =>
  request<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner`);

export const getDimensionSuggestions = (companyId: number): Promise<DimensionSuggestions> =>
  request<DimensionSuggestions>(`/api/v1/companies/${companyId}/dimensjoner/forslag`);

export const addSuggestedDimensions = (
  companyId: number,
  kind: string,
  codes: string[],
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner/forslag`, 'POST', { kind, codes });

export const createDimension = (
  companyId: number,
  payload: { code: string; description: string },
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner`, 'POST', payload);

export const updateDimension = (
  companyId: number,
  dimensionId: number,
  payload: { description?: string; is_active?: boolean },
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjoner/${dimensionId}`, 'PATCH', payload);

export const deleteDimension = (companyId: number, dimensionId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/dimensjoner/${dimensionId}`, { method: 'DELETE' });

export const createDimensionValue = (
  companyId: number,
  dimensionId: number,
  payload: { value: string; description: string },
): Promise<Dimension[]> =>
  json<Dimension[]>(
    `/api/v1/companies/${companyId}/dimensjoner/${dimensionId}/verdier`,
    'POST',
    payload,
  );

export const updateDimensionValue = (
  companyId: number,
  valueId: number,
  payload: { description?: string; is_active?: boolean },
): Promise<Dimension[]> =>
  json<Dimension[]>(`/api/v1/companies/${companyId}/dimensjonsverdier/${valueId}`, 'PATCH', payload);

export const deleteDimensionValue = (companyId: number, valueId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/dimensjonsverdier/${valueId}`, {
    method: 'DELETE',
  });

export const getDimensionResult = (
  companyId: number,
  dimensionId: number,
  year: number,
): Promise<DimensionResult> =>
  request<DimensionResult>(
    `/api/v1/companies/${companyId}/dimensjoner/${dimensionId}/resultat?aar=${year}`,
  );

// --- Monthly period locks (periodelås) and audit log (hendelseslogg) ----------------

export interface MonthLockStatus {
  year: number;
  month: number;
  period: string;
  locked: boolean;
  locked_at: string | null;
  locked_by_name: string | null;
  unlocked_at: string | null;
  unlocked_by_name: string | null;
  last_reason: string | null;
  voucher_count: number;
}

export interface PeriodLockEvent {
  id: number;
  year: number;
  month: number;
  period: string;
  action: 'laast' | 'laast_opp' | string;
  occurred_at: string;
  actor_name: string | null;
  reason: string | null;
}

export interface PeriodLockOverview {
  company_id: number;
  year: number;
  year_closed: boolean;
  available_years: number[];
  months: MonthLockStatus[];
  events: PeriodLockEvent[];
}

export interface LockActionResponse {
  company_id: number;
  year: number;
  locked_periods: string[];
  overview: PeriodLockOverview;
}

export interface UnlockActionResponse {
  company_id: number;
  year: number;
  unlocked_period: string;
  overview: PeriodLockOverview;
}

export type AuditCategory = 'bilag' | 'periodelas' | 'arsavslutning' | 'innsending' | 'tilgang';

export interface AuditEntry {
  id: string;
  occurred_at: string;
  category: AuditCategory;
  action: string;
  reference: string | null;
  summary: string;
  reason: string | null;
  actor_name: string | null;
  via_agent_key: string | null;
}

export interface AuditLogResponse {
  company_id: number;
  total: number;
  limit: number;
  offset: number;
  fra: string | null;
  til: string | null;
  category: AuditCategory | null;
  entries: AuditEntry[];
}

export const getPeriodLocks = (companyId: number, year?: number): Promise<PeriodLockOverview> =>
  request<PeriodLockOverview>(
    `/api/v1/companies/${companyId}/periodelas${year === undefined ? '' : `?aar=${year}`}`,
  );

export const lockPeriod = (
  companyId: number,
  payload: { aar: number; maaned: number; notat?: string | null },
): Promise<LockActionResponse> =>
  json<LockActionResponse>(`/api/v1/companies/${companyId}/periodelas/laas`, 'POST', payload);

export const lockPeriodsUpTo = (
  companyId: number,
  payload: { aar: number; til_og_med_maaned: number; notat?: string | null },
): Promise<LockActionResponse> =>
  json<LockActionResponse>(`/api/v1/companies/${companyId}/periodelas/laas-til`, 'POST', payload);

export const unlockPeriod = (
  companyId: number,
  payload: { aar: number; maaned: number; begrunnelse: string },
): Promise<UnlockActionResponse> =>
  json<UnlockActionResponse>(`/api/v1/companies/${companyId}/periodelas/laas-opp`, 'POST', payload);

export const getAuditLog = (
  companyId: number,
  params?: {
    fra?: string;
    til?: string;
    type?: AuditCategory;
    limit?: number;
    offset?: number;
  },
): Promise<AuditLogResponse> =>
  request<AuditLogResponse>(
    `/api/v1/companies/${companyId}/hendelseslogg${queryString({
      fra: params?.fra,
      til: params?.til,
      type: params?.type,
      limit: params?.limit === undefined ? undefined : String(params.limit),
      offset: params?.offset === undefined ? undefined : String(params.offset),
    })}`,
  );

export const auditLogCsvUrl = (
  companyId: number,
  params?: { fra?: string; til?: string; type?: AuditCategory },
): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/hendelseslogg/csv${queryString({
    fra: params?.fra,
    til: params?.til,
    type: params?.type,
  })}`;
