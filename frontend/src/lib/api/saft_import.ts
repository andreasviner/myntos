import { reportClientError } from '../clienterrors';
import { currentLanguage, t } from '../i18n';
import {
  API_BASE_URL,
  ApiError,
  assertActiveCompany,
  assertCompanyScope,
  json,
  messageFrom,
  request,
  requestBlob,
} from './core';
import type { SaftAccountToAdd, SaftPartyToAdd, YearFinding } from './ledger';
import type { PartyType } from './parties_quotes';

// --- SAF-T ----------------------------------------------------------------------

export type SaftVersion = '1.30' | '1.40';

/**
 * One thing the cross-reference check found. `feil` stops the download: the file
 * would pass Altinn's schema check and fail at the auditor. `merknad` is worth
 * reading and may well be right.
 */
export interface SaftFinding {
  severity: 'feil' | 'merknad';
  code: string;
  message: string;
}

/** What the backend's check says about one financial year, before any file exists. */
export interface SaftCheck {
  company_id: number;
  year: number;
  /** The version the file will be written in. */
  version: SaftVersion;
  /** Every version the year may be written in; one from 2027. */
  versions: SaftVersion[];
  exportable: boolean;
  number_of_entries: number;
  total_debit: string;
  total_credit: string;
  findings: SaftFinding[];
}

const saftQuery = (year: number, version: SaftVersion | null): string =>
  `aar=${year}` + (version === null ? '' : `&versjon=${encodeURIComponent(version)}`);

export const checkSaft = (
  companyId: number,
  year: number,
  version: SaftVersion | null = null,
): Promise<SaftCheck> =>
  request<SaftCheck>(`/api/v1/companies/${companyId}/saft/kontroll?${saftQuery(year, version)}`);

export const saftFilePath = (companyId: number, year: number, version: SaftVersion | null = null): string =>
  `/api/v1/companies/${companyId}/saft/fil?${saftQuery(year, version)}`;

/**
 * Download the SAF-T Financial XML file through the company-scope wall (`requestBlob`).
 * The backend refuses (422, `saft_not_exportable`) whenever the check above has a `feil`.
 */
export const downloadSaftFile = (
  companyId: number,
  year: number,
  version: SaftVersion | null = null,
): Promise<Blob> => requestBlob(saftFilePath(companyId, year, version), { cache: 'no-store' });

/** @deprecated Prefer `downloadSaftFile` / `saftFilePath` + `requestBlob` so downloads pass the tenant wall. */
export const saftFileUrl = (companyId: number, year: number, version: SaftVersion | null = null): string =>
  `${API_BASE_URL}${saftFilePath(companyId, year, version)}`;

export const fullExportPath = (companyId: number): string =>
  `/api/v1/companies/${companyId}/eksport/komplett`;

/** Download the complete repatriation ZIP through the company-scope wall (`requestBlob`). */
export const downloadFullExport = (companyId: number): Promise<Blob> =>
  requestBlob(fullExportPath(companyId), { cache: 'no-store' });

/** @deprecated Prefer `downloadFullExport` / `fullExportPath` + `requestBlob`. */
export const fullExportUrl = (companyId: number): string =>
  `${API_BASE_URL}${fullExportPath(companyId)}`;

export const dumpExportPath = (companyId: number, year?: number): string =>
  `/api/v1/companies/${companyId}/eksport/dump${year === undefined ? '' : `?aar=${year}`}`;

/** Download the portable Regnskapsdump ZIP through the company-scope wall (`requestBlob`). */
export const downloadDumpExport = (companyId: number, year?: number): Promise<Blob> =>
  requestBlob(dumpExportPath(companyId, year), { cache: 'no-store' });

/** @deprecated Prefer `downloadDumpExport` / `dumpExportPath` + `requestBlob`. */
export const dumpExportUrl = (companyId: number, year?: number): string =>
  `${API_BASE_URL}${dumpExportPath(companyId, year)}`;

export const excelExportPath = (companyId: number, year?: number): string =>
  `/api/v1/companies/${companyId}/eksport/excel${year === undefined ? '' : `?year=${year}`}`;

/** Download the single-workbook Excel (.xlsx) export through the company-scope wall (`requestBlob`). */
export const downloadExcelExport = (companyId: number, year?: number): Promise<Blob> =>
  requestBlob(excelExportPath(companyId, year), { cache: 'no-store' });

/** @deprecated Prefer `downloadExcelExport` / `excelExportPath` + `requestBlob`. */
export const excelExportUrl = (companyId: number, year?: number): string =>
  `${API_BASE_URL}${excelExportPath(companyId, year)}`;

export const section75Path = (companyId: number, format: 'pdf' | 'txt' = 'pdf'): string =>
  `/api/v1/companies/${companyId}/eksport/paragraf-7-5?format=${format}`;

/** Download the bokføringsforskriften § 7-5 letter through the company-scope wall (`requestBlob`). */
export const downloadSection75 = (companyId: number, format: 'pdf' | 'txt' = 'pdf'): Promise<Blob> =>
  requestBlob(section75Path(companyId, format), { cache: 'no-store' });

/** @deprecated Prefer `downloadSection75` / `section75Path` + `requestBlob`. */
export const section75Url = (companyId: number, format: 'pdf' | 'txt' = 'pdf'): string =>
  `${API_BASE_URL}${section75Path(companyId, format)}`;

// --- The old program's vouchers, and the two programs compared ------------------------
//
// The same SAF-T file again, read for its vouchers. It is uploaded with every
// call and kept by nobody, so the page holds on to the File between them.

export interface SaftFileSource {
  software: string | null;
  audit_file_version: string;
  orgnr: string;
  company_name: string;
  start_date: string;
  end_date: string;
}

export interface SaftComparison {
  company_id: number;
  source: SaftFileSource;
  start_date: string;
  through: string;
  matches: boolean;
  accounts_compared: number;
  parties_compared: number;
  terms_compared: number;
  accounts: {
    account_number: string;
    description: string;
    in_file: string;
    in_myntos: string;
    difference: string;
    months: number[];
  }[];
  parties: {
    party_type: PartyType;
    name: string;
    source_id: string | null;
    party_id: number | null;
    in_file: string;
    in_myntos: string;
    difference: string;
  }[];
  vat: {
    termin: string;
    code: string;
    spesifikasjon: string | null;
    base_in_file: string;
    base_in_myntos: string;
    vat_in_file: string;
    vat_in_myntos: string;
  }[];
  findings: YearFinding[];
}

const saftPath = (companyId: number): string => `/api/v1/companies/${companyId}/saft`;

// --- The previous program's files, read on the server ---------------------------------
//
// Uploaded once, then read, compared and posted by the server, which the page
// polls. Nothing needs the page to stay open after the upload: see
// backend/src/myntos/saft/jobs.py.

export type SaftImportStatus = 'reading' | 'ready' | 'posting' | 'posted' | 'failed';

export interface SaftImportFinding extends YearFinding {
  /** The year it is about, or null for the files as a whole. */
  year: number | null;
}

export interface SaftImportYear {
  year: number;
  file_name: string;
  software: string | null;
  software_id?: string | null;
  start_date: string;
  end_date: string;
  /** Whether the file runs to 31 December; only the last year may not. */
  complete: boolean;
  through: string;
  /** Whether the year is new in Myntos. */
  opened: boolean;
  vouchers: number;
  lines: number;
  first_date: string | null;
  last_date: string | null;
  already_imported: number;
  later: number;
  months: { month: number; vouchers: number; total: string }[];
}

export interface SaftDimensionToAdd {
  code: string;
  dimension_description: string;
  dimension_id: number | null;
  value: string;
  description: string;
}

export interface SaftSourceAccount {
  source_id: string;
  description: string;
  opening_balance: string;
  closing_balance: string;
  line_count: number;
  default_target: string | null;
  target_number: string;
  target_description: string;
  target_exists: boolean;
  is_bank_account: boolean;
  bank_account_number: string | null;
  collision_group: string | null;
  auto_split: boolean;
  locked_reason: 'reskontro' | 'mva' | 'landbruk_dimensjon' | null;
}

export interface SaftAccountMappingEntry {
  target_number: string;
  description: string | null;
  is_bank_account: boolean | null;
  auto_split?: boolean;
}

export interface SaftAccountMappingUpdateItem {
  source_id: string;
  target_number: string;
  description?: string | null;
  is_bank_account?: boolean | null;
}

export interface SaftMoveReview {
  kind: 'import';
  postable: boolean;
  vouchers: number;
  first_year_before: number | null;
  first_year_after: number;
  years_opened: number[];
  years: SaftImportYear[];
  opening: {
    year: number;
    action: 'post' | 'replace' | 'keep' | 'none';
    replaces: string | null;
    replaces_year: number | null;
    lines: number;
    total: string;
  } | null;
  accounts_to_add: SaftAccountToAdd[];
  parties_to_add: SaftPartyToAdd[];
  dimensions_to_add: SaftDimensionToAdd[];
  findings: SaftImportFinding[];
  /** The old program's complete exports in the upload, whose documents are kept on the yes. */
  archives: SaftArchive[];
  source_accounts?: SaftSourceAccount[];
  account_mappings?: Record<string, SaftAccountMappingEntry>;
  unused_source_accounts?: number;
}

/**
 * What keeping one export's documents does: every file in it, in the document
 * store, under the path it had in the export and on no voucher
 * (backend `saft/archive.py`).
 */
export interface SaftArchive {
  file_name: string;
  documents: number;
  bytes: number;
  /** The export's folders by how many files each holds, for showing only. */
  folders: { name: string; documents: number }[];
  /** Up to 50 of the files not kept; `skipped_count` is all of them. */
  skipped: { path: string; reason: 'encrypted' | 'too_large' | 'too_many' | 'broken' }[];
  skipped_count: number;
  /** Null until the documents are kept. */
  kept: number | null;
  already_kept: number | null;
  /** Present for portable regnskap-dump ZIPs (`"kronel"` or `"myntos"`). */
  dump_source?: string | null;
  /** Bilag PDFs/images in a regnskap-dump that bind directly onto their vouchers. */
  voucher_attachments?: number | null;
  attached?: number | null;
  already_attached?: number | null;
  products_count?: number | null;
  products_added?: number | null;
}

export type SaftComparisonReview = Omit<SaftComparison, 'company_id' | 'findings'> & {
  kind: 'sammenligning';
  findings: SaftImportFinding[];
};

export interface SaftImport {
  company_id: number;
  id: number;
  purpose: 'import' | 'sammenligning';
  status: SaftImportStatus;
  fra_aar?: number | null;
  til: string | null;
  created_at: string;
  updated_at: string;
  posted_at: string | null;
  /** What the server is doing now, in Norwegian. */
  step: string | null;
  done: number;
  total: number;
  running: boolean;
  files_kept: boolean;
  /** `export`: an old program's complete export, kept whole for its documents. */
  files: { filename: string; size: number; year: number | null; kind: 'read' | 'export' }[];
  review: SaftMoveReview | SaftComparisonReview | null;
  result: SaftMoveReview | null;
  error: string | null;
  error_code: string | null;
  may_post: boolean;
}

export type LedgerFormatOverride =
  | 'auto'
  | 'saft'
  | 'kronel_dump'
  | 'myntos_dump'
  | 'tripletex_csv'
  | 'sie4'
  | 'gbat10'
  | 'journal_csv'
  | 'journal_xlsx';

export type ExportType =
  | 'saft_xml'
  | 'saft_zip'
  | 'kronel_dump'
  | 'myntos_dump'
  | 'complete_export_zip'
  | 'tripletex_csv_dump'
  | 'tripletex_printout_pdf'
  | 'sie4'
  | 'gbat10'
  | 'journal_csv'
  | 'journal_xlsx'
  | 'saldobalanse_csv'
  | 'saldobalanse_xlsx'
  | 'parties_csv'
  | 'parties_xlsx'
  | 'products_csv'
  | 'products_xlsx'
  | 'invoices_csv'
  | 'invoices_xlsx'
  | 'expenses_csv'
  | 'expenses_xlsx'
  | 'bilag_zip'
  | 'bank_camt'
  | 'ehf_invoice'
  | 'mva_melding_xml'
  | 'a07_avstemming'
  | 'unsupported';

export type ImportTargetRoute =
  | 'ledger_import'
  | 'printout_vedlegg'
  | 'bilag_zip'
  | 'saldobalanse'
  | 'parties'
  | 'products'
  | 'invoices_csv'
  | 'expenses_csv'
  | 'bank'
  | 'ehf'
  | 'mva'
  | 'amelding'
  | 'unsupported';

export interface DetectedImportFile {
  filename: string;
  size: number;
  export_type: ExportType;
  export_type_label: string;
  target_route: ImportTargetRoute;
  ledger_format: LedgerFormatOverride | null;
  program_slug: string | null;
  program_name: string | null;
  confidence: 'high' | 'medium' | 'low';
  years: number[];
  orgnr: string | null;
  orgnr_matches: boolean | null;
  summary: string;
  details: Record<string, unknown>;
}

export interface DetectImportResponse {
  company_id: number;
  files: DetectedImportFile[];
  detected_program_slug: string | null;
  detected_program_name: string | null;
  routes: Record<string, number>;
}

const importPath = (companyId: number): string => `${saftPath(companyId)}/innlesing`;

/**
 * Auto-detect accounting program, export format, years, and target route for uploaded files.
 * Preview-only: stores and posts nothing.
 */
export function detectImportFiles(
  companyId: number,
  files: File[],
): Promise<DetectImportResponse> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  return request<DetectImportResponse>(`/api/v1/companies/${companyId}/import/gjenkjenn`, {
    method: 'POST',
    body: form,
  });
}

/**
 * Uploads accounting export files (SAF-T, Tripletex CSV dump, SIE4, GBAT10, Hovedbok CSV/Excel)
 * to be read on the server, reporting how much has gone up.
 */
export function uploadSaftFiles(
  companyId: number,
  files: File[],
  options: {
    fraAar?: number | null;
    til?: string | null;
    compare?: boolean;
    format?: LedgerFormatOverride;
    program?: string | null;
  },
  onProgress: (sent: number, total: number) => void,
): Promise<SaftImport> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  if (options.fraAar != null) form.append('fra_aar', String(options.fraAar));
  if (options.til) form.append('til', options.til);
  if (options.compare) form.append('sammenlign', 'true');
  if (options.format && options.format !== 'auto') form.append('format', options.format);
  if (options.program) form.append('program', options.program);
  return uploadWithProgress<SaftImport>(companyId, importPath(companyId), form, onProgress);
}

/**
 * Posts `form` to `path`, reporting how much has gone up.
 *
 * XMLHttpRequest rather than `request`, because fetch cannot say how far an
 * upload has come, and a year of vouchers is a long upload on a farm's line:
 * a bar that does not move reads as a page that froze. The company wall is the
 * same as `request`'s, checked before sending and on the answer.
 */
function uploadWithProgress<T>(
  companyId: number,
  path: string,
  form: FormData,
  onProgress: (sent: number, total: number) => void,
): Promise<T> {
  try {
    assertActiveCompany(companyId);
  } catch (err) {
    return Promise.reject(err);
  }
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `${API_BASE_URL}${path}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader('Accept-Language', currentLanguage());
    xhr.upload.addEventListener('progress', (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded, event.total);
    });
    xhr.addEventListener('abort', () =>
      reject(
        new ApiError(
          0,
          t('Opplastingen ble avbrutt.', 'The upload was aborted.'),
          'aborted',
        ),
      ),
    );
    xhr.addEventListener('error', () =>
      reject(
        new ApiError(
          0,
          t('Fikk ikke kontakt med serveren.', 'Could not reach the server.'),
          'network',
        ),
      ),
    );
    xhr.addEventListener('load', () => {
      let body: unknown = null;
      let invalidJson = false;
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        body = null;
        invalidJson = true;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        const code =
          typeof body === 'object' && body !== null && typeof (body as { code?: unknown }).code === 'string'
            ? (body as { code: string }).code
            : null;
        const err = new ApiError(xhr.status, messageFrom(xhr.status, body), code);
        if (xhr.status >= 500 && body === null) {
          reportClientError('api_unexpected_5xx', err);
        }
        reject(err);
        return;
      }
      if (xhr.responseText && invalidJson) {
        const err = new ApiError(
          xhr.status,
          t(
            'Uventet svar fra serveren. Prøv igjen om litt.',
            'Unexpected server response. Please try again.',
          ),
          'invalid_json',
        );
        reportClientError('api_invalid_json', err);
        reject(err);
        return;
      }
      try {
        assertActiveCompany(companyId);
        assertCompanyScope(companyId, body);
      } catch (error) {
        reject(error);
        return;
      }
      resolve(body as T);
    });
    xhr.send(form);
  });
}

export const listSaftImports = (companyId: number): Promise<SaftImport[]> =>
  request<SaftImport[]>(importPath(companyId));

export const getSaftImport = (companyId: number, importId: number): Promise<SaftImport> =>
  request<SaftImport>(`${importPath(companyId)}/${importId}`);

/** Starts posting what the review showed. The server does it; poll the import. */
export const postSaftImport = (companyId: number, importId: number): Promise<SaftImport> =>
  request<SaftImport>(`${importPath(companyId)}/${importId}/foring`, { method: 'POST' });

/** Replaces staged account mappings on a ready import and refreshes its review. */
export const updateSaftAccountMappings = (
  companyId: number,
  importId: number,
  mappings: SaftAccountMappingUpdateItem[],
): Promise<SaftImport> =>
  json<SaftImport>(`${importPath(companyId)}/${importId}/kontokobling`, 'PUT', { mappings });

export const discardSaftImport = (companyId: number, importId: number): Promise<void> =>
  request<void>(`${importPath(companyId)}/${importId}`, { method: 'DELETE' });

/** A file kept from an old program's complete export: on no voucher, under its path there. */
export interface ImportedDocument {
  id: number;
  /** Where it was in the export. Written by whoever made the ZIP: text to show, nothing more. */
  path: string;
  filename: string;
  content_type: string;
  byte_size: number;
  export_name: string;
  software: string | null;
  kept_at: string;
  import_id: number | null;
}

export interface ImportedDocumentPage {
  company_id: number;
  total_count: number;
  offset: number;
  documents: ImportedDocument[];
}

/** The kept documents, by path, a page of 100 at a time; `sok` looks in the path. */
export function listImportedDocuments(
  companyId: number,
  options: { sok?: string; fra?: number } = {},
): Promise<ImportedDocumentPage> {
  const query = new URLSearchParams();
  if (options.sok) query.set('sok', options.sok);
  if (options.fra) query.set('fra', String(options.fra));
  const text = query.toString();
  return request<ImportedDocumentPage>(`${saftPath(companyId)}/dokumenter${text ? `?${text}` : ''}`);
}

export const importedDocumentPath = (companyId: number, documentId: number): string =>
  `${saftPath(companyId)}/dokumenter/${documentId}`;

/** Download a kept export document through the company-scope wall and MIME neutralizer (`requestBlob`). */
export const downloadImportedDocument = (companyId: number, documentId: number): Promise<Blob> =>
  requestBlob(importedDocumentPath(companyId, documentId), { cache: 'no-store' });

/** @deprecated Prefer `downloadImportedDocument` / `importedDocumentPath` + `requestBlob`. */
export const importedDocumentUrl = (companyId: number, documentId: number): string =>
  `${API_BASE_URL}${importedDocumentPath(companyId, documentId)}`;

// --- The documents behind the vouchers, from the old program's printout ---------------
//
// The same upload, read, review and yes as the SAF-T files, on the same kind
// of record: see backend/src/myntos/saft/documents.py for how a document finds
// its voucher.

export type DocumentAction =
  | 'attach'
  | 'already_attached'
  | 'no_attachments'
  | 'not_in_books'
  | 'too_large'
  | 'repeated';

export interface PrintedVoucher {
  /** Tripletex's number, «240-2026». */
  number: string;
  file_name: string;
  first_page: number;
  pages: number;
  /** The pages after Tripletex's own: the receipts and invoices. */
  attachment_pages: number;
  printed_on: string | null;
  action: DocumentAction;
  sha256: string | null;
  byte_size: number | null;
  printed_debit: string | null;
  booked_debit: string | null;
  /** The vouchers in Myntos it goes on: more than one when the import split it by date. */
  targets: { voucher_id: number; voucher_no: string; already: boolean }[];
}

export interface DocumentReview {
  kind: 'vedlegg';
  postable: boolean;
  software: string;
  files: { file_name: string; pages: number; vouchers: number; loose_pages: number }[];
  vouchers_in_files: number;
  to_attach: number;
  /** How many files go into the archive: one per voucher in Myntos. */
  documents: number;
  already_attached: number;
  no_attachments: number;
  not_in_books: number;
  too_large: number;
  repeated: number;
  vouchers: PrintedVoucher[];
  findings: SaftImportFinding[];
}

export interface DocumentImport {
  company_id: number;
  id: number;
  status: SaftImportStatus;
  created_at: string;
  updated_at: string;
  posted_at: string | null;
  step: string | null;
  done: number;
  total: number;
  running: boolean;
  files_kept: boolean;
  files: { filename: string; size: number }[];
  review: DocumentReview | null;
  result: DocumentReview | null;
  error: string | null;
  error_code: string | null;
  may_post: boolean;
}

const documentsPath = (companyId: number): string => `${saftPath(companyId)}/vedlegg`;

/** Uploads the old program's printouts to be read on the server, reporting how much has gone up. */
export function uploadPrintouts(
  companyId: number,
  files: File[],
  onProgress: (sent: number, total: number) => void,
): Promise<DocumentImport> {
  const form = new FormData();
  for (const file of files) form.append('files', file);
  return uploadWithProgress<DocumentImport>(companyId, documentsPath(companyId), form, onProgress);
}

export const listDocumentImports = (companyId: number): Promise<DocumentImport[]> =>
  request<DocumentImport[]>(documentsPath(companyId));

export const getDocumentImport = (companyId: number, importId: number): Promise<DocumentImport> =>
  request<DocumentImport>(`${documentsPath(companyId)}/${importId}`);

/** Starts putting the documents in the bilag archive. The server does it; poll the upload. */
export const archiveDocumentImport = (
  companyId: number,
  importId: number,
): Promise<DocumentImport> =>
  request<DocumentImport>(`${documentsPath(companyId)}/${importId}/arkivering`, { method: 'POST' });

export const discardDocumentImport = (companyId: number, importId: number): Promise<void> =>
  request<void>(`${documentsPath(companyId)}/${importId}`, { method: 'DELETE' });
