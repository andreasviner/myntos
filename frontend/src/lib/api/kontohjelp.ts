import type { AccountType } from './cashflow';
import { request } from './core';

/* --- Kontohjelp, Regnskapsordbok and route contextual help ----------------- */

export type KontohjelpCategory = 'alle' | 'scenario' | 'konto' | 'ordbok';
export type KontohjelpTaxDeductible = 'ja' | 'delvis' | 'nei';
export type KontohjelpAppliesTo = 'alle' | 'AS' | 'ENK';

export interface KontohjelpAccountOption {
  number: string;
  description: string;
  in_company_chart: boolean | null;
}

export interface KontohjelpScenario {
  id: string;
  title: string;
  keywords: string[];
  summary: string;
  recommended_account: string;
  recommended_account_name: string;
  alternative_accounts: KontohjelpAccountOption[];
  vat_rule: string;
  vat_note_for_company: string | null;
  tax_deductible: KontohjelpTaxDeductible;
  applies_to: KontohjelpAppliesTo;
  applies_to_company: boolean | null;
  in_company_chart: boolean | null;
  legal_ref: string;
  app_path: string;
}

export interface KontohjelpAccount {
  number: string;
  description: string;
  account_type: AccountType;
  account_class: string;
  is_active: boolean;
  is_custom: boolean;
  in_company_chart: boolean;
  is_standard_seed: boolean;
}

export interface KontohjelpGlossaryTerm {
  id: string;
  term: string;
  short_definition: string;
  example: string;
  related_path: string;
}

export interface KontohjelpHelpArticleRef {
  slug: string;
  title: string;
  path: string;
}

export interface KontohjelpRouteContext {
  route: string;
  matched_route: string;
  page_title: string;
  summary: string;
  scenarios: KontohjelpScenario[];
  glossary: KontohjelpGlossaryTerm[];
  help_articles: KontohjelpHelpArticleRef[];
}

export interface KontohjelpCompanyContext {
  company_id: number;
  organisation_form: string | null;
  vat_registered: boolean;
  landbruk: boolean;
  active_account_count: number;
}

export interface KontohjelpResponse {
  company_id: number | null;
  query: string;
  category: KontohjelpCategory;
  scenarios: KontohjelpScenario[];
  accounts: KontohjelpAccount[];
  glossary: KontohjelpGlossaryTerm[];
  route_context: KontohjelpRouteContext | null;
  company_context: KontohjelpCompanyContext | null;
}

export interface KontohjelpQueryParams {
  q?: string;
  kategori?: KontohjelpCategory;
  side?: string;
  selskapsform?: 'AS' | 'ENK';
}

export const MAX_KONTOHJELP_QUERY_LENGTH = 500;
export const MAX_KONTOHJELP_ROUTE_LENGTH = 120;

export function truncateKontohjelpQuery(
  raw: string,
  maxLength = MAX_KONTOHJELP_QUERY_LENGTH,
): string {
  const trimmed = raw.trim();
  if (trimmed.length <= maxLength) return trimmed;
  const sliced = trimmed.slice(0, maxLength);
  const lastSpace = sliced.lastIndexOf(' ');
  const bounded = lastSpace >= Math.floor(maxLength * 0.6) ? sliced.slice(0, lastSpace) : sliced;
  return bounded.trimEnd();
}

function buildKontohjelpQuery(params: KontohjelpQueryParams = {}): string {
  const query = new URLSearchParams();
  if (params.q !== undefined) {
    const q = truncateKontohjelpQuery(params.q);
    if (q !== '') query.set('q', q);
  }
  if (params.kategori !== undefined && params.kategori !== 'alle') {
    query.set('kategori', params.kategori);
  }
  if (params.side !== undefined && params.side.trim() !== '') {
    const side = params.side.trim();
    query.set('side', side.length <= MAX_KONTOHJELP_ROUTE_LENGTH ? side : '/');
  }
  if (params.selskapsform !== undefined) {
    query.set('selskapsform', params.selskapsform);
  }
  const encoded = query.toString();
  return encoded === '' ? '' : `?${encoded}`;
}

export const getPublicKontohjelp = (
  params: KontohjelpQueryParams = {},
): Promise<KontohjelpResponse> =>
  request<KontohjelpResponse>(`/api/v1/kontohjelp${buildKontohjelpQuery(params)}`);

export const getCompanyKontohjelp = (
  companyId: number,
  params: Omit<KontohjelpQueryParams, 'selskapsform'> = {},
): Promise<KontohjelpResponse> =>
  request<KontohjelpResponse>(
    `/api/v1/companies/${companyId}/kontohjelp${buildKontohjelpQuery(params)}`,
  );
