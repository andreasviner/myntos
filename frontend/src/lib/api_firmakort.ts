/**
 * API client helpers for Corporate Credit Cards & Expense Card Matching
 * (firmakort og kortavstemming, #77).
 *
 * Imports `request` and `json` from `./api` so every call stays protected by
 * session auth, CSRF, idempotency, and the company-scope boundary.
 */

import { json, request } from './api';

export type CardIssuer = 'eurocard' | 'mastercard' | 'visa' | 'pleo' | 'mynt' | 'annet';
export type CardTxStatus = 'uavstemt' | 'matchet' | 'bokfort' | 'ignorert';

export interface CorporateCard {
  id: number;
  company_id: number;
  card_name: string;
  last_four: string;
  issuer: CardIssuer;
  holder_name: string;
  employee_id: number | null;
  liability_account: string;
  active: boolean;
  created_at: string;
  unreconciled_count: number;
  unreconciled_amount: string;
  missing_receipt_count: number;
  missing_receipt_amount: string;
  total_transactions: number;
  liability_balance: string;
}

export interface CorporateCardListResponse {
  company_id: number;
  cards: CorporateCard[];
}

export interface CreateCorporateCardPayload {
  card_name: string;
  last_four: string;
  issuer?: CardIssuer;
  holder_name: string;
  employee_id?: number | null;
  liability_account?: string;
  active?: boolean;
}

export interface UpdateCorporateCardPayload {
  card_name?: string;
  last_four?: string;
  issuer?: CardIssuer;
  holder_name?: string;
  employee_id?: number | null;
  liability_account?: string;
  active?: boolean;
}

export interface CardTransaction {
  id: number;
  company_id: number;
  card_id: number;
  card_name: string;
  last_four: string;
  holder_name: string;
  liability_account: string;
  tx_date: string;
  merchant: string;
  description: string;
  amount: string;
  currency: string;
  foreign_amount: string | null;
  status: CardTxStatus;
  matched_transaction_pk: number | null;
  voucher_no: string | null;
  receipt_missing: boolean;
  created_at: string;
}

export interface CardTransactionListResponse {
  company_id: number;
  transactions: CardTransaction[];
}

export interface CardImportResponse {
  company_id: number;
  card_id: number;
  detected_issuer: CardIssuer;
  imported_count: number;
  skipped_duplicates: number;
  warnings: string[];
  transactions: CardTransaction[];
}

export interface CardBookingActionResponse {
  company_id: number;
  transaction: CardTransaction;
  voucher_id: number;
  voucher_no: string;
  journal: string;
}

export interface CardSettlementResponse {
  company_id: number;
  card_id: number;
  voucher_id: number;
  voucher_no: string;
  journal: string;
  settlement_date: string;
  amount: string;
  liability_account: string;
  bank_account: string;
  remaining_liability_balance: string;
}

export interface LiabilityAccountBalance {
  account_number: string;
  description: string;
  balance: string;
}

export interface CardholderSummary {
  card_id: number;
  card_name: string;
  last_four: string;
  issuer: CardIssuer;
  holder_name: string;
  employee_id: number | null;
  liability_account: string;
  active: boolean;
  unreconciled_count: number;
  unreconciled_amount: string;
  missing_receipt_count: number;
  missing_receipt_amount: string;
  matched_count: number;
  booked_count: number;
  liability_balance: string;
}

export interface FirmakortSummary {
  company_id: number;
  total_cards: number;
  active_cards: number;
  unreconciled_count: number;
  unreconciled_amount: string;
  matched_count: number;
  booked_count: number;
  ignored_count: number;
  missing_receipt_count: number;
  missing_receipt_amount: string;
  total_liability_balance: string;
  liability_accounts: LiabilityAccountBalance[];
  cardholders: CardholderSummary[];
}

export const getFirmakortSummary = (companyId: number): Promise<FirmakortSummary> =>
  request<FirmakortSummary>(`/api/v1/companies/${companyId}/firmakort/sammendrag`);

export const listCorporateCards = (
  companyId: number,
  activeOnly = false,
): Promise<CorporateCardListResponse> => {
  const qs = activeOnly ? '?kun_aktive=true' : '';
  return request<CorporateCardListResponse>(`/api/v1/companies/${companyId}/firmakort/kort${qs}`);
};

export const createCorporateCard = (
  companyId: number,
  payload: CreateCorporateCardPayload,
): Promise<CorporateCard> =>
  json<CorporateCard>(`/api/v1/companies/${companyId}/firmakort/kort`, 'POST', payload);

export const updateCorporateCard = (
  companyId: number,
  cardId: number,
  payload: UpdateCorporateCardPayload,
): Promise<CorporateCard> =>
  json<CorporateCard>(`/api/v1/companies/${companyId}/firmakort/kort/${cardId}`, 'PATCH', payload);

export const deleteCorporateCard = (companyId: number, cardId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/firmakort/kort/${cardId}`, { method: 'DELETE' });

export const importCorporateCardCsv = (
  companyId: number,
  cardId: number,
  file: File,
  invertSigns = false,
  exchangeRate?: string | null,
): Promise<CardImportResponse> => {
  const form = new FormData();
  form.append('file', file);
  form.append('inverter_fortegn', invertSigns ? 'true' : 'false');
  if (exchangeRate && exchangeRate.trim() !== '') {
    form.append('valutakurs', exchangeRate.trim());
  }
  return request<CardImportResponse>(
    `/api/v1/companies/${companyId}/firmakort/kort/${cardId}/importer`,
    { method: 'POST', body: form },
  );
};

export interface CardTransactionFilter {
  card_id?: number | null;
  status?: CardTxStatus | '';
  mangler_kvittering?: boolean | null;
  fra?: string | null;
  til?: string | null;
  limit?: number;
  offset?: number;
}

export const listCardTransactions = (
  companyId: number,
  filter: CardTransactionFilter = {},
): Promise<CardTransactionListResponse> => {
  const params = new URLSearchParams();
  if (filter.card_id != null) params.set('card_id', String(filter.card_id));
  if (filter.status) params.set('status', filter.status);
  if (filter.mangler_kvittering != null) {
    params.set('mangler_kvittering', filter.mangler_kvittering ? 'true' : 'false');
  }
  if (filter.fra) params.set('fra', filter.fra);
  if (filter.til) params.set('til', filter.til);
  if (filter.limit != null) params.set('limit', String(filter.limit));
  if (filter.offset != null && filter.offset > 0) params.set('offset', String(filter.offset));
  const qs = params.toString();
  return request<CardTransactionListResponse>(
    `/api/v1/companies/${companyId}/firmakort/transaksjoner${qs ? `?${qs}` : ''}`,
  );
};

export const updateCardTransaction = (
  companyId: number,
  txId: number,
  payload: { receipt_missing?: boolean; ignore?: boolean },
): Promise<CardTransaction> =>
  json<CardTransaction>(
    `/api/v1/companies/${companyId}/firmakort/transaksjoner/${txId}`,
    'PATCH',
    payload,
  );

export const matchCardTransaction = (
  companyId: number,
  txId: number,
  payload: { voucher_id: number; receipt_received?: boolean },
): Promise<CardTransaction> =>
  json<CardTransaction>(
    `/api/v1/companies/${companyId}/firmakort/transaksjoner/${txId}/match`,
    'POST',
    payload,
  );

export const unmatchCardTransaction = (
  companyId: number,
  txId: number,
): Promise<CardTransaction> =>
  request<CardTransaction>(
    `/api/v1/companies/${companyId}/firmakort/transaksjoner/${txId}/avkoble`,
    { method: 'POST' },
  );

export interface BookCardTransactionPayload {
  expense_account: string;
  tax_code?: string;
  posting_date?: string | null;
  description?: string | null;
  receipt_received?: boolean;
  dimension_value_ids?: number[];
  nok_amount?: string | null;
  exchange_rate?: string | null;
}

export const bookCardTransaction = (
  companyId: number,
  txId: number,
  payload: BookCardTransactionPayload,
): Promise<CardBookingActionResponse> =>
  json<CardBookingActionResponse>(
    `/api/v1/companies/${companyId}/firmakort/transaksjoner/${txId}/bokfor`,
    'POST',
    payload,
  );

export const reverseCardTransaction = (
  companyId: number,
  txId: number,
  explanation: string,
): Promise<CardBookingActionResponse> =>
  json<CardBookingActionResponse>(
    `/api/v1/companies/${companyId}/firmakort/transaksjoner/${txId}/reverser`,
    'POST',
    { explanation },
  );

export interface SettleCardPayload {
  amount: string;
  settlement_date: string;
  payment_method?: 'bank' | 'kontant';
  bank_account_number?: string | null;
  description?: string | null;
}

export const settleCorporateCard = (
  companyId: number,
  cardId: number,
  payload: SettleCardPayload,
): Promise<CardSettlementResponse> =>
  json<CardSettlementResponse>(
    `/api/v1/companies/${companyId}/firmakort/kort/${cardId}/oppgjor`,
    'POST',
    payload,
  );
