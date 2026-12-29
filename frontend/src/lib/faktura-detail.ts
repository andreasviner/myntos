/**
 * Pure formatting and lookup helpers for the issued-invoice detail view on `/faktura/`.
 *
 * Kept out of the `.astro` page script so Vitest can assert the decimal-string
 * formatting, voucher search links, credit-note cross-references, and status
 * tones without spinning up a browser.
 */

import type { Faktura, InvoiceLine, InvoicePayment, Unit } from './api';
import { isEnglish } from './i18n';

const DECIMAL_TEXT_RE = /^[+-]?\d+(?:[.,]\d+)?$/;

/** True when a decimal string carries any non-zero digit, without converting to float. */
export function hasNonZeroDecimal(value: string | null | undefined): boolean {
  if (value === null || value === undefined) return false;
  const trimmed = value.trim();
  return DECIMAL_TEXT_RE.test(trimmed) && /[1-9]/.test(trimmed);
}

/** True when a decimal string represents a strictly positive amount. */
export function hasPositiveDecimal(value: string | null | undefined): boolean {
  if (value === null || value === undefined) return false;
  const trimmed = value.trim();
  return DECIMAL_TEXT_RE.test(trimmed) && !trimmed.startsWith('-') && /[1-9]/.test(trimmed);
}

/**
 * Format a decimal quantity string for display (`"10.00"` -> `"10"`,
 * `"2.50"` -> `"2,5"` in Norwegian / `"2.5"` in English, `"1250.25"` ->
 * `"1\u00a0250,25"` / `"1,250.25"`) without using float math.
 */
export function formatQuantity(value: string): string {
  const trimmed = value.trim();
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (match === null) return trimmed;
  const sign = match[1] === '-' && /[1-9]/.test(trimmed) ? '-' : '';
  const intRaw = match[2].replace(/^0+(?=\d)/, '');
  const en = isEnglish();
  const groupSep = en ? ',' : '\u00a0';
  const decSep = en ? '.' : ',';
  const intGrouped = intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, groupSep);
  const fracRaw = (match[3] ?? '').replace(/0+$/, '');
  return fracRaw === '' ? `${sign}${intGrouped}` : `${sign}${intGrouped}${decSep}${fracRaw}`;
}

/** Format a percentage decimal string (`"25.00"` -> `"25 %"`, `"12.5"` -> `"12,5 %"`). */
export function formatPercent(value: string): string {
  return `${formatQuantity(value)} %`;
}

/** True when at least one line carries a non-zero discount percentage. */
export function hasLineDiscount(lines: readonly Pick<InvoiceLine, 'discount_percent'>[]): boolean {
  return lines.some((line) => hasPositiveDecimal(line.discount_percent));
}

/** Resolve a UN/ECE unit code (e.g. `HUR`, `EA`) to its display label from the catalogue. */
export function unitLabel(unitCode: string, units: readonly Unit[]): string {
  const target = unitCode.trim().toUpperCase();
  const found = units.find((unit) => unit.code.toUpperCase() === target);
  return found !== undefined ? found.label : unitCode;
}

/** Heading for the invoice detail card. */
export function detailHeading(
  doc: Pick<Faktura, 'document_type' | 'status' | 'document_number'>,
): string {
  if (doc.status === 'utkast' || doc.document_number === null) return 'Fakturautkast';
  return doc.document_type === 'kreditnota'
    ? `Kreditnota ${doc.document_number}`
    : `Faktura ${doc.document_number}`;
}

/** Format a buyer's postal address onto one readable line, appending non-Norwegian country names. */
export function formatBuyerAddress(
  doc: Pick<
    Faktura,
    'buyer_address_line' | 'buyer_postal_code' | 'buyer_city' | 'buyer_country'
  >,
  countryName: (code: string) => string,
): string {
  const postalCity = [doc.buyer_postal_code?.trim() ?? '', doc.buyer_city?.trim() ?? '']
    .filter((part) => part !== '')
    .join(' ');
  const country =
    doc.buyer_country !== undefined &&
    doc.buyer_country.trim() !== '' &&
    doc.buyer_country.trim().toUpperCase() !== 'NO'
      ? countryName(doc.buyer_country)
      : '';
  return [doc.buyer_address_line?.trim() ?? '', postalCity, country]
    .filter((part) => part !== '')
    .join(', ');
}

/**
 * Link into `/bilag/` filtered to the voucher posted when this invoice or credit note was issued.
 *
 * Mirrors `domain/faktura/service.py`: every posted receivable line starts with
 * `Faktura <number>,` or `Kreditnota <number>,`.
 */
export function invoiceBilagHref(
  doc: Pick<Faktura, 'voucher_id' | 'issue_date' | 'document_number' | 'document_type'>,
): string | null {
  if (
    doc.voucher_id === null ||
    doc.issue_date === null ||
    !/^\d{4}/.test(doc.issue_date) ||
    doc.document_number === null
  ) {
    return null;
  }
  const kind = doc.document_type === 'kreditnota' ? 'Kreditnota' : 'Faktura';
  const query = new URLSearchParams({
    aar: doc.issue_date.slice(0, 4),
    sok: `${kind} ${doc.document_number}`,
  });
  return `/bilag/?${query.toString()}`;
}

export interface RelatedDocuments {
  /** Original invoice when viewing a credit note, if present in the loaded list. */
  creditsDoc: Faktura | null;
  /** Credit notes reversing or partially crediting this invoice, in list order without duplicates. */
  creditedByDocs: Faktura[];
}

/** Resolve credit-note cross-references against the loaded document list. */
export function findRelatedDocuments(doc: Faktura, all: readonly Faktura[]): RelatedDocuments {
  const byId = new Map<number, Faktura>();
  for (const each of all) byId.set(each.id, each);

  const creditsDoc =
    doc.credits_document_id !== null ? (byId.get(doc.credits_document_id) ?? null) : null;

  const creditIds: number[] = [];
  for (const id of doc.credited_by_document_ids ?? []) {
    if (!creditIds.includes(id)) creditIds.push(id);
  }
  if (doc.credited_by_document_id !== null && !creditIds.includes(doc.credited_by_document_id)) {
    creditIds.push(doc.credited_by_document_id);
  }
  const creditedByDocs = creditIds
    .map((id) => byId.get(id))
    .filter((item): item is Faktura => item !== undefined);

  return { creditsDoc, creditedByDocs };
}

/**
 * Whether a payment entry on an invoice can be reversed directly from `/faktura/`.
 *
 * Payments with `payment_account === '1500'` are internal 1500 reallocations
 * created during an atomic invoice date change (`endre-dato`); those cannot be
 * reversed in isolation without stranding the original credited invoice.
 */
export function isReversiblePayment(
  payment: Pick<InvoicePayment, 'payment_account'>,
): boolean {
  return payment.payment_account !== '1500';
}

/** Readable Norwegian Bokmål source label for a payment's counter-account. */
export function paymentAccountLabel(paymentAccount: string): string {
  if (paymentAccount === '1900') return 'kontant';
  if (paymentAccount === '1500') return 'omført fra tidligere faktura';
  return 'til banken';
}

/**
 * Whether the «Marker som ubetalt» bulk-reversal action should be offered.
 *
 * Shown for writers on issued paid invoices whose standing payments are all
 * directly reversible bank/cash receipts (excluding 1500 reallocations).
 */
export function canMarkInvoiceUnpaid(
  doc: Pick<Faktura, 'status' | 'document_type' | 'payment_state' | 'payments'>,
  mayWrite: boolean,
): boolean {
  return (
    mayWrite &&
    doc.status === 'utstedt' &&
    doc.document_type === 'faktura' &&
    doc.payment_state === 'betalt' &&
    doc.payments.length > 0 &&
    doc.payments.every(isReversiblePayment)
  );
}

/**
 * Whether clicking a row opens the read-only detail card.
 *
 * Issued documents always open the detail card so users can inspect line items,
 * totals, VAT, payments, and PDF without leaving the page. Drafts open the
 * detail card only for read-only roles (writers open drafts in the editor).
 */
export function canOpenInvoiceDetail(doc: Pick<Faktura, 'status'>, mayWrite: boolean): boolean {
  return doc.status === 'utstedt' || !mayWrite;
}

export type DetailStatusTone = 'ok' | 'info' | 'warn' | 'danger' | 'muted';

/**
 * Semantic pill tone for an invoice's current status (shared between the
 * invoice table and the detail card header).
 *
 * Red = overdue, blue = unpaid, amber = partially paid, green = paid,
 * neutral = draft, credited, credit note, or written off.
 */
export function detailStatusTone(
  doc: Pick<Faktura, 'status' | 'document_type' | 'payment_state' | 'overdue'>,
): DetailStatusTone {
  if (doc.status === 'utkast') return 'muted';
  if (doc.overdue) return 'danger';
  if (doc.payment_state === 'betalt') return 'ok';
  if (doc.payment_state === 'ubetalt') return 'info';
  if (doc.payment_state === 'delvis_betalt') return 'warn';
  return 'muted';
}

export type RowShortcutKind =
  | 'edit'
  | 'pay'
  | 'reminder'
  | 'send-ehf'
  | 'refund'
  | 'pdf'
  | 'copy'
  | 'delete';

export type RowShortcutTone = 'primary' | 'muted' | 'danger';

export interface RowShortcut {
  kind: RowShortcutKind;
  tone: RowShortcutTone;
}

/**
 * Pick the concise, high-frequency shortcuts shown directly in an invoice row.
 *
 * Secondary and infrequent actions (crediting, bad-debt write-off, date
 * changes, raw EHF downloads, attachments, payment and reminder history) stay
 * inside the detail card opened by selecting the row, keeping the table
 * scannable without a wall of accent links.
 */
export function listRowShortcuts(
  doc: Pick<
    Faktura,
    | 'status'
    | 'document_type'
    | 'payment_state'
    | 'overdue'
    | 'gross_total'
    | 'remaining_refundable'
  >,
  options: { mayWrite: boolean; mayWriteBooks?: boolean; canSendEhf: boolean },
): RowShortcut[] {
  const { mayWrite, canSendEhf } = options;
  const mayWriteBooks = options.mayWriteBooks ?? mayWrite;

  if (doc.status === 'utkast') {
    if (!mayWrite) return [{ kind: 'pdf', tone: 'muted' }];
    return [
      { kind: 'edit', tone: 'primary' },
      { kind: 'pdf', tone: 'muted' },
      { kind: 'delete', tone: 'danger' },
    ];
  }

  const shortcuts: RowShortcut[] = [];

  if (doc.document_type === 'kreditnota') {
    if (mayWriteBooks && hasPositiveDecimal(doc.remaining_refundable ?? doc.gross_total)) {
      shortcuts.push({ kind: 'refund', tone: 'primary' });
    }
    if (mayWrite && canSendEhf) {
      shortcuts.push({ kind: 'send-ehf', tone: shortcuts.length === 0 ? 'primary' : 'muted' });
    }
    shortcuts.push({ kind: 'pdf', tone: 'muted' });
    return shortcuts;
  }

  const isOwing = doc.payment_state === 'ubetalt' || doc.payment_state === 'delvis_betalt';
  if (isOwing) {
    if (mayWriteBooks) {
      shortcuts.push({ kind: 'pay', tone: 'primary' });
    }
    if (mayWrite) {
      if (doc.overdue) {
        shortcuts.push({ kind: 'reminder', tone: shortcuts.length === 0 ? 'primary' : 'muted' });
      }
      if (canSendEhf) {
        shortcuts.push({ kind: 'send-ehf', tone: shortcuts.length === 0 ? 'primary' : 'muted' });
      }
    }
    shortcuts.push({ kind: 'pdf', tone: 'muted' });
    return shortcuts;
  }

  // Paid, credited, or written-off invoices keep only everyday calm shortcuts
  // in the grid; credit notes, payment history, and archived reminders live in
  // the detail card when the row is selected.
  shortcuts.push({ kind: 'pdf', tone: 'muted' });
  if (mayWrite) {
    shortcuts.push({ kind: 'copy', tone: 'muted' });
  }
  return shortcuts;
}
