/**
 * Typed API client for customs declarations and their import VAT
 * (`/api/v1/companies/{company_id}/utvidet/toll/...`).
 *
 * All calls go through `request` and `json` from `./api`, so the company wall
 * guards them. Import from `./api_skatt_ekstra`, which re-exports this module.
 */

import { json, request } from './api';

export type CustomsMvaCode = '81' | '82' | '83' | '84' | '85';
export type CustomsStatus = 'registrert' | 'bokfort' | 'reversert';
/** How `vat_basis_nok` came about. `uavklart` has to be answered before booking. */
export type CustomsBasisSource = 'beregnet' | 'oppgitt' | 'uavklart' | 'uten_avgifter';

/** Why a booked declaration cannot be reversed: the year is closed, or its month is locked. */
export type CustomsReversalBlock = 'aar_avsluttet' | 'periode_laast';

export interface CustomsDeclaration {
  company_id: number;
  id: number;
  declaration_number: string;
  declaration_date: string;
  supplier_name: string;
  currency: string;
  customs_value_nok: string;
  mva_code: CustomsMvaCode;
  vat_amount_nok: string;
  /** Duty, other import charges and freight together: what booking can post as a cost. */
  freight_duty_nok: string;
  /** The part of it that belongs in the VAT basis. `null`: one mixed amount. */
  import_charges_nok: string | null;
  freight_nok: string | null;
  vat_basis_nok: string | null;
  vat_basis_source: CustomsBasisSource;
  /** `reversert` is unbooked again: it can be corrected and booked a second time. */
  status: CustomsStatus;
  /** The voucher that booked it, or the one that was reversed. */
  transaction_pk: number | null;
  /** Set only when certain: this much stands on 2400 without a supplier. */
  payable_without_supplier_nok: string | null;
  /** The VAT return for the declaration's period is filed. */
  vat_return_filed: boolean;
  reversal_blocked_by: CustomsReversalBlock | null;
  created_at: string;
}

export interface CreateCustomsDeclarationPayload {
  declaration_number: string;
  declaration_date: string;
  supplier_name: string;
  currency: string;
  customs_value_nok: string;
  mva_code: CustomsMvaCode;
  import_charges_nok?: string;
  freight_nok?: string;
  /** The complete basis, for the exceptions in mval. § 4-11. Nothing is added to it. */
  vat_basis_nok?: string;
}

/** What to change on a declaration that is not booked yet. At least one field. */
export interface CustomsVatBasisPayload {
  import_charges_nok?: string;
  vat_basis_nok?: string;
  mva_code?: CustomsMvaCode;
}

export interface BookCustomsDeclarationPayload {
  cost_account_number?: string;
  contra_account_number?: string;
  /** Who is owed duty and freight. Left out, the amount stands on 2990 until somebody knows. */
  supplier_party_id?: number;
  /** `false` when duty and freight are already booked from the forwarder's invoice. */
  book_freight_duty?: boolean;
}

export interface BookCustomsDeclarationResponse {
  company_id: number;
  declaration: CustomsDeclaration;
  voucher_id: number;
  voucher_no: string;
}

export interface ReverseCustomsDeclarationResponse {
  company_id: number;
  declaration: CustomsDeclaration;
  reversal_voucher_id: number;
  reversal_voucher_no: string;
}

export interface CustomsImportRow {
  row_number: number;
  declaration_number: string;
  status: string;
  message: string;
  declaration_id: number | null;
  mva_code: string | null;
  customs_value_nok: string | null;
  vat_amount_nok: string | null;
  freight_duty_nok: string | null;
  import_charges_nok: string | null;
  vat_basis_nok: string | null;
}

export type CustomsImportRowResult = CustomsImportRow;

export interface CustomsImportResponse {
  company_id: number;
  source_format: 'xml' | 'csv' | 'zip';
  dry_run: boolean;
  total_rows: number;
  imported_count: number;
  skipped_count: number;
  error_count: number;
  rows: CustomsImportRow[];
}

export type AltinnCustomsStatusCode =
  | 'klar'
  | 'mangler_orgnr'
  | 'ikke_konfigurert'
  | 'mangler_systembruker'
  | 'mangler_ressurs';

export interface AltinnCustomsStatus {
  company_id: number;
  available: boolean;
  status: AltinnCustomsStatusCode;
  status_message: string;
  resource_id: string;
  altinn_inbox_url: string;
}

export interface AltinnCustomsPullPayload {
  year?: number | null;
  from_date?: string | null;
  to_date?: string | null;
  default_mva_code?: string;
  dry_run?: boolean;
}

export interface AltinnCustomsCorrespondenceSummary {
  correspondence_id: string;
  published_at: string | null;
  title: string;
  attachment_names: string[];
  imported_count: number;
  skipped_count: number;
  error_count: number;
  note: string | null;
}

export interface AltinnCustomsPullResponse {
  company_id: number;
  available: boolean;
  status: string;
  status_message: string;
  dry_run: boolean;
  from_date: string;
  to_date: string;
  correspondences_found: number;
  correspondences_checked: number;
  correspondences: AltinnCustomsCorrespondenceSummary[];
  total_rows: number;
  imported_count: number;
  skipped_count: number;
  error_count: number;
  rows: CustomsImportRowResult[];
  altinn_inbox_url: string;
}

export function listCustomsDeclarations(
  companyId: number,
  options: { year?: number; status?: string } = {},
): Promise<CustomsDeclaration[]> {
  const qs = new URLSearchParams();
  if (options.year !== undefined) qs.set('year', String(options.year));
  if (options.status) qs.set('status', options.status);
  const query = qs.toString();
  return request<CustomsDeclaration[]>(
    `/api/v1/companies/${companyId}/utvidet/toll${query ? `?${query}` : ''}`,
  );
}

export function createCustomsDeclaration(
  companyId: number,
  payload: CreateCustomsDeclarationPayload,
): Promise<CustomsDeclaration> {
  return json<CustomsDeclaration>(`/api/v1/companies/${companyId}/utvidet/toll`, 'POST', payload);
}

export function importCustomsFile(
  companyId: number,
  file: File,
  options: { defaultMvaCode?: CustomsMvaCode; dryRun?: boolean } = {},
): Promise<CustomsImportResponse> {
  const qs = new URLSearchParams();
  if (options.defaultMvaCode) qs.set('default_mva_code', options.defaultMvaCode);
  if (options.dryRun) qs.set('dry_run', 'true');
  const form = new FormData();
  form.append('file', file);
  const query = qs.toString();
  return request<CustomsImportResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/importer${query ? `?${query}` : ''}`,
    { method: 'POST', body: form },
  );
}

export function getAltinnCustomsStatus(companyId: number): Promise<AltinnCustomsStatus> {
  return request<AltinnCustomsStatus>(`/api/v1/companies/${companyId}/utvidet/toll/altinn-status`);
}

export function pullCustomsFromAltinn(
  companyId: number,
  payload: AltinnCustomsPullPayload = {},
): Promise<AltinnCustomsPullResponse> {
  return json<AltinnCustomsPullResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/hent-fra-altinn`,
    'POST',
    payload,
  );
}

export function setCustomsVatBasis(
  companyId: number,
  declarationId: number,
  payload: CustomsVatBasisPayload,
): Promise<CustomsDeclaration> {
  return json<CustomsDeclaration>(
    `/api/v1/companies/${companyId}/utvidet/toll/${declarationId}/grunnlag`,
    'PUT',
    payload,
  );
}

export function bookCustomsDeclaration(
  companyId: number,
  declarationId: number,
  payload: BookCustomsDeclarationPayload = {},
): Promise<BookCustomsDeclarationResponse> {
  return json<BookCustomsDeclarationResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/${declarationId}/bokfor`,
    'POST',
    payload,
  );
}

/** Undo the voucher of a booked declaration. `explanation` is kept with the reversal. */
export function reverseCustomsDeclaration(
  companyId: number,
  declarationId: number,
  explanation: string,
): Promise<ReverseCustomsDeclarationResponse> {
  return json<ReverseCustomsDeclarationResponse>(
    `/api/v1/companies/${companyId}/utvidet/toll/${declarationId}/reverser`,
    'POST',
    { explanation },
  );
}
