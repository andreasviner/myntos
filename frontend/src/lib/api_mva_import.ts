/**
 * Typed API client for Altinn / Skatteetaten MVA return sync and XML import.
 *
 * Uses `json` and `request` from `./api` so every call inherits credentials,
 * `Accept-Language`, `ApiError` decoding, and the company-scope wall.
 */

import { json, request } from './api';
import type { MvaFilingStatus } from './api';

export type MvaAltinnSyncAction =
  | 'allerede_i_myntos'
  | 'klar_for_merking'
  | 'ikke_levert'
  | 'ikke_utlopt';

export interface MvaAltinnSyncTerm {
  year: number;
  termin: number;
  label: string;
  start: string;
  end: string;
  deadline: string;
  altinn_status: string | null;
  altinn_filed_on: string | null;
  altinn_reference: string | null;
  altinn_amount: string | null;
  myntos_status: MvaFilingStatus | null;
  ledger_amount: string;
  difference: string | null;
  agrees: boolean | null;
  action: MvaAltinnSyncAction;
  marked: boolean;
  filing_id: number | null;
}

export interface MvaAltinnSyncResult {
  company_id: number;
  year: number;
  naering: string;
  dry_run: boolean;
  sources_used: string[];
  notice: string | null;
  ready_to_mark_count: number;
  marked_count: number;
  already_closed_count: number;
  open_count: number;
  terms: MvaAltinnSyncTerm[];
}

export interface MvaXmlComparisonLine {
  mva_kode: string;
  description: string;
  spesifikasjon: string | null;
  imported_grunnlag: string | null;
  ledger_grunnlag: string | null;
  imported_mva: string;
  ledger_mva: string;
  difference: string;
  matches: boolean;
}

export interface MvaXmlImportResult {
  company_id: number;
  dry_run: boolean;
  orgnr: string | null;
  year: number;
  termin: number;
  period_type: string;
  period_label: string;
  category: string;
  filed_on: string;
  reference: string | null;
  imported_fastsatt: string;
  ledger_fastsatt: string;
  difference: string;
  agrees: boolean;
  lines: MvaXmlComparisonLine[];
  already_closed: boolean;
  already_filed_in_myntos: boolean;
  already_marked_elsewhere: boolean;
  marked: boolean;
  filing_id: number | null;
}

export function syncMvaFromAltinn(
  companyId: number,
  payload: { year: number; dry_run?: boolean; book_settlement?: boolean; naering?: string | null },
): Promise<MvaAltinnSyncResult> {
  return json<MvaAltinnSyncResult>(
    `/api/v1/companies/${companyId}/mva/hent-fra-altinn`,
    'POST',
    {
      year: payload.year,
      dry_run: payload.dry_run ?? true,
      book_settlement: payload.book_settlement ?? false,
      ...(payload.naering ? { naering: payload.naering } : {}),
    },
  );
}

export function importMvaXml(
  companyId: number,
  file: File,
  options: { filed_on?: string | null; dry_run?: boolean; book_settlement?: boolean } = {},
): Promise<MvaXmlImportResult> {
  const params = new URLSearchParams();
  params.set('dry_run', String(options.dry_run ?? true));
  if (options.book_settlement) {
    params.set('book_settlement', 'true');
  }
  if (options.filed_on && options.filed_on.trim() !== '') {
    params.set('filed_on', options.filed_on.trim());
  }
  const form = new FormData();
  form.append('file', file);
  return request<MvaXmlImportResult>(
    `/api/v1/companies/${companyId}/mva/importer-xml?${params.toString()}`,
    {
      method: 'POST',
      body: form,
    },
  );
}
