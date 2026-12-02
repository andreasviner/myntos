/**
 * Companion API helpers for Foreign Travel Per Diem (utenlandsdietter),
 * foreign-currency employee outlays, and AutoPASS / bompenger CSV import (#79).
 *
 * Imports `request` and `json` from `./api` so `api.ts` remains untouched.
 */

import { json, request, type TravelClaim, type TravelClaimItemPayload } from './api';

export interface ForeignDiettRate {
  code: string;
  country: string;
  city: string | null;
  label: string;
  daily_rate: string;
  tax_free_hotel: string;
  tax_free_day_6_12: string;
  statens_day_6_12: string;
  excess_day_6_12: string;
  tax_free_day_over_12: string;
  statens_day_over_12: string;
  excess_day_over_12: string;
}

export interface ForeignDiettListResponse {
  company_id: number;
  year: number;
  provisional: boolean;
  count: number;
  rates: ForeignDiettRate[];
}

export interface TravelClaimItemFxPayload extends TravelClaimItemPayload {
  country_code?: string | null;
  currency?: string;
  foreign_amount?: string | null;
  exchange_rate?: string | null;
}

export interface TravelClaimItemFx {
  country_code?: string | null;
  currency?: string;
  foreign_amount?: string | null;
  exchange_rate?: string | null;
}

export interface AutopassImportResponse {
  company_id: number;
  claim_id: number;
  imported_count: number;
  skipped_count: number;
  added_amount: string;
  warnings: string[];
  claim: TravelClaim;
}

export const COMMON_TRAVEL_CURRENCIES = [
  'NOK',
  'EUR',
  'USD',
  'GBP',
  'SEK',
  'DKK',
  'CHF',
  'PLN',
  'CAD',
  'JPY',
  'AUD',
  'SGD',
] as const;

export const listForeignDiettRates = (
  companyId: number,
  year?: number,
  search?: string,
): Promise<ForeignDiettListResponse> => {
  const params = new URLSearchParams();
  if (year != null) params.set('aar', String(year));
  if (search && search.trim()) params.set('sok', search.trim());
  const qs = params.toString();
  return request<ForeignDiettListResponse>(
    `/api/v1/companies/${companyId}/reise/utenlandsdietter${qs ? `?${qs}` : ''}`,
  );
};

export const createTravelClaimFx = (
  companyId: number,
  payload: Record<string, unknown>,
): Promise<TravelClaim> =>
  json<TravelClaim>(`/api/v1/companies/${companyId}/reise`, 'POST', payload);

export const updateTravelClaimFx = (
  companyId: number,
  claimId: number,
  payload: Record<string, unknown>,
): Promise<TravelClaim> =>
  json<TravelClaim>(`/api/v1/companies/${companyId}/reise/${claimId}`, 'PATCH', payload);

export const importClaimAutopassCsv = (
  companyId: number,
  claimId: number,
  file: File,
): Promise<AutopassImportResponse> => {
  const form = new FormData();
  form.append('file', file);
  return request<AutopassImportResponse>(
    `/api/v1/companies/${companyId}/reise/${claimId}/autopass-csv`,
    { method: 'POST', body: form },
  );
};
