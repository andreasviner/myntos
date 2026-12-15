/**
 * The document archive's rules that are worth testing: what a file is called,
 * which documents belong to a loan, a contract or a customer, and when the
 * uploader's name is worth showing.
 *
 * The archive is the company's filing cabinet beside the books: loan
 * agreements, contracts, leases. It is not the bilag archive. A paper here can
 * be renamed, refiled and deleted; a bilag on a voucher never can.
 */

import type { ArchiveDocument, ArchiveFiling } from './api';
import { isoDate } from './format';
import { t } from './i18n';

/**
 * What the file dialog offers. The backend decides from the bytes, so this is
 * a convenience for the picker and never the check.
 */
export const ARCHIVE_ACCEPT = [
  '.pdf',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.gif',
  '.heic',
  '.docx',
  '.xlsx',
  '.pptx',
  '.odt',
  '.ods',
].join(',');

const KIND_BY_TYPE: Record<string, () => string> = {
  'application/pdf': () => 'PDF',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': () => 'Word',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': () => 'Excel',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation': () => 'PowerPoint',
  'application/vnd.oasis.opendocument.text': () => t('Tekstdokument', 'Text document'),
  'application/vnd.oasis.opendocument.spreadsheet': () => t('Regneark', 'Spreadsheet'),
};

/** A short name for the format, as a person would say it: «PDF», «Word», «Bilde». */
export function documentKind(contentType: string): string {
  const named = KIND_BY_TYPE[contentType];
  if (named !== undefined) return named();
  if (contentType.startsWith('image/')) return t('Bilde', 'Image');
  return t('Fil', 'File');
}

/** The calendar in Norway, as `yyyy-mm-dd` (the `sv-SE` locale writes dates that way). */
const OSLO_DAY = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Europe/Oslo',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

/**
 * The day a document was filed, in Norway, written the way every other date in
 * Myntos is.
 *
 * `uploaded_at` is a UTC instant. `isoDate` alone would cut the date off the
 * string and file something uploaded at 00:30 on 1 March under 28 February.
 */
export function uploadedOn(iso: string): string {
  const moment = new Date(iso);
  if (!Number.isFinite(moment.getTime())) return iso;
  return isoDate(OSLO_DAY.format(moment));
}

/** Whether `doc` is filed under everything `filing` names. */
export function isFiledUnder(doc: ArchiveDocument, filing: ArchiveFiling): boolean {
  if (typeof filing.party_id === 'number' && doc.party_id !== filing.party_id) return false;
  if (typeof filing.loan_id === 'number' && doc.loan_id !== filing.loan_id) return false;
  if (typeof filing.contract_id === 'number' && doc.contract_id !== filing.contract_id) {
    return false;
  }
  return true;
}

/** The documents filed under one loan, contract or customer, newest first as listed. */
export function documentsFor(docs: readonly ArchiveDocument[], filing: ArchiveFiling): ArchiveDocument[] {
  return docs.filter((doc) => isFiledUnder(doc, filing));
}

/**
 * The archive with one item's documents replaced by `replacement`, after a
 * panel uploaded or deleted something. Keeps the page's counts true without
 * asking the server for the whole archive again.
 */
export function replaceFiled(
  docs: readonly ArchiveDocument[],
  filing: ArchiveFiling,
  replacement: readonly ArchiveDocument[],
): ArchiveDocument[] {
  return [...replacement, ...docs.filter((doc) => !isFiledUnder(doc, filing))].sort(newestFirst);
}

/**
 * The archive page's filter value for one filing, such as `loan-5`. The
 * «Dokumenter» sections link to `/dokumentarkiv/?under=<key>`, so the archive
 * opens on the documents the section showed rather than on all of them.
 */
export function filterKey(filing: ArchiveFiling): string {
  if (typeof filing.loan_id === 'number') return `loan-${filing.loan_id}`;
  if (typeof filing.contract_id === 'number') return `contract-${filing.contract_id}`;
  if (typeof filing.party_id === 'number') return `party-${filing.party_id}`;
  return '';
}

/**
 * Whether `doc` belongs under a filter value: one from {@link filterKey},
 * `none` for documents filed under nothing, or empty for all of them. An
 * unknown value hides nothing, so a stale link still shows the archive.
 */
export function matchesFilter(doc: ArchiveDocument, key: string): boolean {
  if (key === 'none') {
    return doc.party_id === null && doc.loan_id === null && doc.contract_id === null;
  }
  const match = /^(party|loan|contract)-(\d+)$/.exec(key);
  if (match === null) return true;
  const id = Number(match[2]);
  if (match[1] === 'party') return doc.party_id === id;
  if (match[1] === 'loan') return doc.loan_id === id;
  return doc.contract_id === id;
}

export function newestFirst(a: ArchiveDocument, b: ArchiveDocument): number {
  if (a.uploaded_at !== b.uploaded_at) return a.uploaded_at < b.uploaded_at ? 1 : -1;
  return b.id - a.id;
}

/** The label on a «Dokumenter» button: the count only when there is one. */
export function documentsButtonLabel(count: number): string {
  return count > 0 ? t(`Dokumenter (${count})`, `Documents (${count})`) : t('Dokumenter', 'Documents');
}

export interface FilingLabel {
  kind: 'party' | 'loan' | 'contract';
  label: string;
}

/** What a document is filed under, as short labels for its row. */
export function filingLabels(doc: ArchiveDocument): FilingLabel[] {
  const labels: FilingLabel[] = [];
  if (doc.party_id !== null) {
    labels.push({ kind: 'party', label: doc.party_name ?? t('Kunde eller leverandør', 'Customer or supplier') });
  }
  if (doc.loan_id !== null) {
    labels.push({ kind: 'loan', label: `${t('Lån', 'Loan')}: ${doc.loan_name ?? ''}`.trim() });
  }
  if (doc.contract_id !== null) {
    labels.push({
      kind: 'contract',
      label: `${t('Avtale', 'Contract')}: ${doc.contract_title ?? ''}`.trim(),
    });
  }
  return labels;
}

/**
 * Distinct uploaders, counting "not recorded" as one of them.
 *
 * The rule from lib/authors.ts: who uploaded a document is shown only when the
 * archive has more than one hand in it, and hands are told apart by id, never
 * by name.
 */
export function uploaderCount(docs: readonly ArchiveDocument[]): number {
  return new Set(docs.map((doc) => doc.uploaded_by_user_id ?? 'ukjent')).size;
}

/** Whether a document matches what was typed in the search box. */
export function matchesSearch(doc: ArchiveDocument, query: string): boolean {
  const needle = query.trim().toLocaleLowerCase('nb');
  if (needle === '') return true;
  return [doc.title, doc.filename, doc.party_name, doc.loan_name, doc.contract_title]
    .filter((value): value is string => typeof value === 'string')
    .some((value) => value.toLocaleLowerCase('nb').includes(needle));
}
