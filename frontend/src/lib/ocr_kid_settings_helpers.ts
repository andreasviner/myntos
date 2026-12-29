/**
 * Pure, DOM-free selection, bank-account resolution, live preview row, and
 * summary helpers for the reusable KID/OCR settings editor (`ocr_kid_settings.ts`).
 */

import type { BankAccount, Company, OcrKidFormat, OcrKidModulus } from './api';
import { bankAccountKindOf } from './bank_account_kinds';
import { kontonummer } from './format';
import { t } from './i18n';
import {
  buildKidPreview,
  describeKidRule,
  KID_MAX_LENGTH,
  normalizeKidFormat,
  normalizeKidModulus,
} from './kid';

export interface KidPreviewRow {
  label: string;
  kid: string;
  length: number;
}

/** Read and normalize the current KID format, length, and modulus from select controls. */
export function readKidSettingsSelection(
  formatSelect: Pick<HTMLSelectElement, 'value'>,
  lengthSelect: Pick<HTMLSelectElement, 'value'>,
  modulusSelect: Pick<HTMLSelectElement, 'value'>,
): {
  format: OcrKidFormat;
  length: number | null;
  modulus: OcrKidModulus;
} {
  const format = normalizeKidFormat(formatSelect.value);
  const rawLen = lengthSelect.value.trim();
  const parsedLen = /^\d+$/.test(rawLen) ? Number.parseInt(rawLen, 10) : null;
  const length =
    parsedLen !== null &&
    Number.isSafeInteger(parsedLen) &&
    parsedLen >= 1 &&
    parsedLen <= KID_MAX_LENGTH
      ? parsedLen
      : null;
  const modulus = normalizeKidModulus(modulusSelect.value);
  return { format, length, modulus };
}

/** Pick the bank account that should be selected by default for a company. */
export function resolveInitialBankAccount(
  company: Company,
  preferredId?: number | null,
): BankAccount | null {
  const accounts = company.bank_accounts.filter(
    (konto) => bankAccountKindOf(konto) === 'norsk_bank',
  );
  if (accounts.length === 0) return null;
  if (preferredId !== null && preferredId !== undefined) {
    const exact = accounts.find((konto) => konto.id === preferredId);
    if (exact !== undefined) return exact;
  }
  return accounts.find((konto) => konto.is_primary) ?? accounts[0] ?? null;
}

/**
 * Build the live preview rows shown inside the KID settings editor.
 *
 * Includes the company's real upcoming invoice number when known, followed by
 * representative sample numbers (`5`, `42`, `1000`) deduplicated by numeric
 * value so the user can see immediately whether digit length stays fixed or
 * grows as invoice numbers increase.
 */
export function buildKidPreviewRows(opts: {
  nextDocumentNumber?: string | null;
  prefix?: string;
  issueDate: string;
  format: OcrKidFormat;
  length: number | null;
  modulus: OcrKidModulus;
}): KidPreviewRow[] {
  const rows: KidPreviewRow[] = [];
  const seenDocs = new Set<string>();

  const pushSample = (docNumber: string, label: string, prefix?: string) => {
    const trimmed = docNumber.trim();
    if (trimmed === '' || seenDocs.has(trimmed)) return;
    seenDocs.add(trimmed);
    const value = buildKidPreview(trimmed, {
      issueDate: opts.issueDate,
      format: opts.format,
      length: opts.length,
      modulus: opts.modulus,
      prefix,
    });
    rows.push({ label, kid: value, length: value.length });
  };

  if (opts.nextDocumentNumber && opts.nextDocumentNumber.trim() !== '') {
    const next = opts.nextDocumentNumber.trim();
    pushSample(next, t(`Neste faktura (${next})`, `Next invoice (${next})`), opts.prefix);
  } else {
    pushSample('5', t('Faktura 5', 'Invoice 5'));
  }

  pushSample('42', t('Faktura 42', 'Invoice 42'));
  pushSample('1000', t('Faktura 1 000', 'Invoice 1,000'));

  return rows;
}

/** Concise one-line account + KID summary used on `/faktura/` (Innstillinger) and `/betalinger/`. */
export function summarizeAccountKidSettings(account: BankAccount | null | undefined): string {
  if (!account) {
    return t(
      'Ingen bankkonto registrert ennå.',
      'No bank account registered yet.',
    );
  }
  const acctNo = kontonummer(account.account);
  const ocrState = account.ocr_enabled
    ? t('OCR aktiv', 'OCR active')
    : t('OCR ikke aktivert', 'OCR not enabled');
  const rule = describeKidRule({
    format: account.ocr_kid_format,
    length: account.ocr_kid_length,
    modulus: account.ocr_kid_modulus,
  });
  return `${acctNo} · ${ocrState} · ${rule}`;
}

export function accountOptionLabel(konto: BankAccount): string {
  const num = kontonummer(konto.account);
  const parts = [num];
  if (konto.label) parts.push(konto.label);
  if (konto.is_primary) parts.push(t('Hovedkonto', 'Primary account'));
  return parts.join(' · ');
}
