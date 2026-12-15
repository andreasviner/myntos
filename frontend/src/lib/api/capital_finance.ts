import { json, request } from './core';

// --- Loans, amortization schedules, and AS dividends (laan og utbytte) -------

export type LoanType = 'banklan' | 'aksjonaerlan' | 'annet';
export type RepaymentType = 'annuitet' | 'serie' | 'avdragsfritt' | 'fleksibelt';
export type LoanStatus = 'aktiv' | 'nedbetalt' | 'avsluttet';
export type LoanEventType = 'utbetaling' | 'utvidelse' | 'termin' | 'ekstra_avdrag' | 'renter';
export type LoanInterestSettlement = 'bank' | 'kapitalisert' | 'paalopt';
export type DividendKind = 'ordinaert' | 'tilleggsutbytte' | 'ekstraordinaert';
export type DividendStatus = 'utkast' | 'avsatt' | 'delvis_utbetalt' | 'utbetalt' | 'reversert';

export interface NextInstalmentSuggestion {
  period_no: number;
  due_date: string;
  opening_balance: string;
  principal: string;
  interest: string;
  fee: string;
  total_payment: string;
  closing_balance: string;
}

export interface LoanScheduleRow {
  period_no: number;
  due_date: string;
  opening_balance: string;
  principal: string;
  interest: string;
  fee: string;
  total_payment: string;
  closing_balance: string;
}

export interface LoanEvent {
  id: number;
  loan_id: number;
  event_type: LoanEventType;
  event_date: string;
  principal_amount: string;
  interest_amount: string;
  fee_amount: string;
  total_amount: string;
  settlement_mode: LoanInterestSettlement;
  interest_account_number: string | null;
  transaction_id: number | null;
  voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  reversed: boolean;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface CompanyLoan {
  company_id: number;
  id: number;
  journal: string;
  name: string;
  lender_name: string;
  party_id: number | null;
  party_name: string | null;
  loan_type: LoanType;
  liability_account_number: string;
  interest_account_number: string;
  principal_amount: string;
  annual_interest_rate: string;
  term_months: number | null;
  repayment_type: RepaymentType;
  start_date: string;
  first_payment_date: string | null;
  monthly_fee: string;
  status: LoanStatus;
  notes: string | null;
  drawdown_transaction_id: number | null;
  drawdown_voucher_no: string | null;
  drawdown_booked: boolean;
  principal_expanded: string;
  principal_repaid: string;
  interest_paid: string;
  fees_paid: string;
  remaining_principal: string;
  posted_termin_count: number;
  next_instalment: NextInstalmentSuggestion | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  events: LoanEvent[];
}

export interface LoanListResponse {
  company_id: number;
  journal: string;
  loans: CompanyLoan[];
}

export interface LoanScheduleResponse {
  company_id: number;
  loan_id: number;
  loan_name: string;
  repayment_type: RepaymentType;
  principal_amount: string;
  annual_interest_rate: string;
  term_months: number;
  monthly_fee: string;
  total_principal: string;
  total_interest: string;
  total_fees: string;
  total_payments: string;
  remaining_principal: string;
  next_instalment: NextInstalmentSuggestion | null;
  rows: LoanScheduleRow[];
}

export interface LoanActionResponse {
  company_id: number;
  loan: CompanyLoan;
  event: LoanEvent;
  voucher_id: number;
  voucher_no: string;
}

export interface LoanDeleteReversalResponse {
  company_id: number;
  deleted_loan_id: number;
  deleted_loan_name: string;
  reversed_count: number;
  reversal_voucher_ids: number[];
  reversal_voucher_nos: string[];
}

export interface CreateLoanPayload {
  name: string;
  lender_name: string;
  loan_type: LoanType;
  liability_account_number?: string | null;
  interest_account_number?: string | null;
  party_id?: number | null;
  principal_amount: string;
  annual_interest_rate?: string;
  term_months?: number | null;
  repayment_type: RepaymentType;
  start_date: string;
  first_payment_date?: string | null;
  monthly_fee?: string;
  notes?: string | null;
}

export interface UpdateLoanPayload {
  name?: string;
  lender_name?: string;
  loan_type?: LoanType;
  liability_account_number?: string;
  interest_account_number?: string;
  party_id?: number | null;
  principal_amount?: string;
  annual_interest_rate?: string;
  term_months?: number | null;
  repayment_type?: RepaymentType;
  start_date?: string;
  first_payment_date?: string | null;
  monthly_fee?: string;
  notes?: string | null;
}

export interface BookDrawdownPayload {
  event_date?: string | null;
  payment_account?: string;
  description?: string | null;
}

export interface BookExpansionPayload {
  event_date?: string | null;
  amount: string;
  payment_account?: string;
  description?: string | null;
}

export interface BookInstalmentPayload {
  event_date?: string | null;
  principal_amount: string;
  interest_amount: string;
  fee_amount?: string;
  event_type?: 'termin' | 'ekstra_avdrag';
  payment_account?: string;
  interest_account_number?: string | null;
  description?: string | null;
}

export interface BookInterestPayload {
  event_date?: string | null;
  interest_amount?: string;
  fee_amount?: string;
  settlement_mode?: LoanInterestSettlement;
  interest_account_number?: string | null;
  payment_account?: string;
  description?: string | null;
}

export interface DividendPayout {
  id: number;
  decision_id: number;
  paid_on: string;
  amount: string;
  payment_account: string;
  transaction_id: number | null;
  voucher_no: string | null;
  reversal_transaction_id: number | null;
  reversal_voucher_no: string | null;
  reversed: boolean;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface DividendDecision {
  company_id: number;
  id: number;
  journal: string;
  fiscal_year: number;
  decision_date: string;
  kind: DividendKind;
  total_amount: string;
  paid_amount: string;
  remaining_amount: string;
  status: DividendStatus;
  provision_transaction_id: number | null;
  provision_voucher_no: string | null;
  provision_reversal_id: number | null;
  provision_reversal_voucher_no: string | null;
  notes: string | null;
  created_by_id: number | null;
  created_by_name: string | null;
  created_at: string;
  payouts: DividendPayout[];
}

export interface DividendListResponse {
  company_id: number;
  journal: string;
  is_enk: boolean;
  dividends: DividendDecision[];
}

export interface DividendActionResponse {
  company_id: number;
  dividend: DividendDecision;
  voucher_id: number;
  voucher_no: string;
}

export interface CreateDividendPayload {
  fiscal_year: number;
  decision_date: string;
  kind: DividendKind;
  total_amount: string;
  notes?: string | null;
}

export const listLoans = (companyId: number): Promise<LoanListResponse> =>
  request<LoanListResponse>(`/api/v1/companies/${companyId}/laan`);

export const getLoan = (companyId: number, loanId: number): Promise<CompanyLoan> =>
  request<CompanyLoan>(`/api/v1/companies/${companyId}/laan/${loanId}`);

export const createLoan = (companyId: number, payload: CreateLoanPayload): Promise<CompanyLoan> =>
  json<CompanyLoan>(`/api/v1/companies/${companyId}/laan`, 'POST', payload);

export const updateLoan = (
  companyId: number,
  loanId: number,
  payload: UpdateLoanPayload,
): Promise<CompanyLoan> =>
  json<CompanyLoan>(`/api/v1/companies/${companyId}/laan/${loanId}`, 'PATCH', payload);

export const deleteLoan = (companyId: number, loanId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/laan/${loanId}`, { method: 'DELETE' });

export const reverseAndDeleteLoan = (
  companyId: number,
  loanId: number,
  explanation: string,
): Promise<LoanDeleteReversalResponse> =>
  json<LoanDeleteReversalResponse>(
    `/api/v1/companies/${companyId}/laan/${loanId}/reverser-og-slett`,
    'POST',
    { explanation },
  );

export const getLoanSchedule = (
  companyId: number,
  loanId: number,
): Promise<LoanScheduleResponse> =>
  request<LoanScheduleResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/plan`);

export const bookLoanDrawdown = (
  companyId: number,
  loanId: number,
  payload: BookDrawdownPayload = {},
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/utbetaling`, 'POST', payload);

export const bookLoanExpansion = (
  companyId: number,
  loanId: number,
  payload: BookExpansionPayload,
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/utvidelse`, 'POST', payload);

export const bookLoanInstalment = (
  companyId: number,
  loanId: number,
  payload: BookInstalmentPayload,
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/termin`, 'POST', payload);

export const bookLoanInterest = (
  companyId: number,
  loanId: number,
  payload: BookInterestPayload,
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(`/api/v1/companies/${companyId}/laan/${loanId}/renter`, 'POST', payload);

export const reverseLoanEvent = (
  companyId: number,
  loanId: number,
  loanEventId: number,
  explanation: string,
): Promise<LoanActionResponse> =>
  json<LoanActionResponse>(
    `/api/v1/companies/${companyId}/laan/${loanId}/hendelser/${loanEventId}/reverser`,
    'POST',
    { explanation },
  );

export const listDividends = (companyId: number): Promise<DividendListResponse> =>
  request<DividendListResponse>(`/api/v1/companies/${companyId}/utbytte`);

export const getDividend = (companyId: number, dividendId: number): Promise<DividendDecision> =>
  request<DividendDecision>(`/api/v1/companies/${companyId}/utbytte/${dividendId}`);

export const createDividend = (
  companyId: number,
  payload: CreateDividendPayload,
): Promise<DividendDecision> =>
  json<DividendDecision>(`/api/v1/companies/${companyId}/utbytte`, 'POST', payload);

export const deleteDividend = (companyId: number, dividendId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/utbytte/${dividendId}`, { method: 'DELETE' });

export const bookDividendProvision = (
  companyId: number,
  dividendId: number,
  postingDate?: string | null,
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/avsett`,
    'POST',
    postingDate ? { posting_date: postingDate } : {},
  );

export const bookDividendPayout = (
  companyId: number,
  dividendId: number,
  payload: { paid_on?: string | null; amount: string; payment_account?: string },
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/utbetal`,
    'POST',
    payload,
  );

export const reverseDividendProvision = (
  companyId: number,
  dividendId: number,
  explanation: string,
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/reverser`,
    'POST',
    { explanation },
  );

export const reverseDividendPayout = (
  companyId: number,
  dividendId: number,
  dividendPayoutId: number,
  explanation: string,
): Promise<DividendActionResponse> =>
  json<DividendActionResponse>(
    `/api/v1/companies/${companyId}/utbytte/${dividendId}/utbetalinger/${dividendPayoutId}/reverser`,
    'POST',
    { explanation },
  );

// --- Verdipapirer og formuesverdier ----------------------------------------------

export type SecurityType =
  | 'aksje_norsk'
  | 'aksje_utenlandsk'
  | 'aksjefond'
  | 'rentefond'
  | 'obligasjon'
  | 'annet';

export interface OwnedSecurity {
  id: number;
  company_id: number;
  security_type: SecurityType;
  name: string;
  orgnr: string | null;
  isin: string | null;
  country_code: string;
  quantity: string;
  acquisition_cost: string;
  account_code: string;
  fritaksmetoden_eligible: boolean;
  acquired_on: string | null;
  disposed_on: string | null;
  realized_gain_loss: string;
  dividends_received: string;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface OwnedSecurityCreate {
  security_type: SecurityType;
  name: string;
  orgnr?: string | null;
  isin?: string | null;
  country_code?: string;
  quantity?: string;
  acquisition_cost?: string;
  account_code?: string;
  fritaksmetoden_eligible?: boolean;
  acquired_on?: string | null;
  disposed_on?: string | null;
  realized_gain_loss?: string;
  dividends_received?: string;
  note?: string | null;
}

export type OwnedSecurityPatch = Partial<OwnedSecurityCreate>;

export interface SecuritiesList {
  company_id: number;
  securities: OwnedSecurity[];
  total_acquisition_cost: string;
  total_dividends_received: string;
  total_realized_gain_loss: string;
}

export type FormueAssetKind = 'eiendom' | 'verdipapir' | 'annet';

export interface FormueValuation {
  id: number;
  company_id: number;
  tax_year: number;
  asset_kind: FormueAssetKind;
  security_id: number | null;
  fixed_asset_id: number | null;
  label: string;
  kommune_nr: string | null;
  gnr_bnr: string | null;
  book_value: string;
  formue_value: string;
  note: string | null;
  created_at: string;
  updated_at: string;
}

export interface FormueValuationCreate {
  tax_year: number;
  asset_kind: FormueAssetKind;
  security_id?: number | null;
  fixed_asset_id?: number | null;
  label: string;
  kommune_nr?: string | null;
  gnr_bnr?: string | null;
  book_value?: string;
  formue_value: string;
  note?: string | null;
}

export type FormueValuationPatch = Partial<FormueValuationCreate>;

export interface FormueValuationList {
  company_id: number;
  tax_year: number | null;
  valuations: FormueValuation[];
  total_book_value: string;
  total_formue_value: string;
}

export const listSecurities = (companyId: number): Promise<SecuritiesList> =>
  request<SecuritiesList>(`/api/v1/companies/${companyId}/verdipapirer`);

export const createSecurity = (
  companyId: number,
  payload: OwnedSecurityCreate,
): Promise<OwnedSecurity> =>
  json<OwnedSecurity>(`/api/v1/companies/${companyId}/verdipapirer`, 'POST', payload);

export const updateSecurity = (
  companyId: number,
  securityId: number,
  payload: OwnedSecurityPatch,
): Promise<OwnedSecurity> =>
  json<OwnedSecurity>(
    `/api/v1/companies/${companyId}/verdipapirer/${securityId}`,
    'PATCH',
    payload,
  );

export const deleteSecurity = (companyId: number, securityId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/verdipapirer/${securityId}`, { method: 'DELETE' });

export const listFormueValuations = (
  companyId: number,
  taxYear?: number,
): Promise<FormueValuationList> =>
  request<FormueValuationList>(
    `/api/v1/companies/${companyId}/verdipapirer/formue${taxYear === undefined ? '' : `?tax_year=${taxYear}`}`,
  );

export const createFormueValuation = (
  companyId: number,
  payload: FormueValuationCreate,
): Promise<FormueValuation> =>
  json<FormueValuation>(`/api/v1/companies/${companyId}/verdipapirer/formue`, 'POST', payload);

export const updateFormueValuation = (
  companyId: number,
  valuationId: number,
  payload: FormueValuationPatch,
): Promise<FormueValuation> =>
  json<FormueValuation>(
    `/api/v1/companies/${companyId}/verdipapirer/formue/${valuationId}`,
    'PATCH',
    payload,
  );

export const deleteFormueValuation = (companyId: number, valuationId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/verdipapirer/formue/${valuationId}`, {
    method: 'DELETE',
  });
