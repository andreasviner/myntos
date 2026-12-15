/**
 * Pure presentation, formatting, validation, and workflow helpers for the
 * /firmakort/ corporate credit card reconciliation page.
 */

import type { CardIssuer, CardTransaction, CardTxStatus } from './api_firmakort';

export const CARD_ISSUER_OPTIONS: ReadonlyArray<{ value: CardIssuer; label: string }> = [
  { value: 'eurocard', label: 'Eurocard' },
  { value: 'mastercard', label: 'Mastercard' },
  { value: 'visa', label: 'Visa' },
  { value: 'pleo', label: 'Pleo' },
  { value: 'mynt', label: 'Mynt' },
  { value: 'annet', label: 'Annet firmakort' },
];

export const CARD_BOOKING_TAX_CODES: ReadonlyArray<{ code: string; label: string }> = [
  { code: '0', label: '0 - Ingen mva (bompenger, mat, utland uten omvendt avgift)' },
  { code: '1', label: '1 - Inngående mva 25 % (ordinære kjøp i Norge)' },
  { code: '13', label: '13 - Inngående mva 12 % (hotell, persontransport)' },
  { code: '11', label: '11 - Inngående mva 15 % (næringsmidler)' },
  { code: '86', label: '86 - Tjenester fra utlandet 25 %, med fradragsrett (SaaS m.m.)' },
  { code: '87', label: '87 - Tjenester fra utlandet 25 %, uten fradragsrett' },
  { code: '88', label: '88 - Tjenester fra utlandet 12 %, med fradragsrett' },
  { code: '89', label: '89 - Tjenester fra utlandet 12 %, uten fradragsrett' },
];

const UNREGISTERED_CARD_TAX_CODES = new Set(['0', '87', '89']);

/** Whether the company was VAT-registered on ``onDate`` (YYYY-MM-DD). */
export function isVatRegisteredOnDate(
  company: {
    vat_registered: boolean;
    vat_registered_from?: string | null;
    vat_registered_until?: string | null;
  },
  onDate: string,
): boolean {
  if (!company.vat_registered && !company.vat_registered_until) return false;
  if (company.vat_registered_from && onDate < company.vat_registered_from) return false;
  if (company.vat_registered_until && onDate > company.vat_registered_until) return false;
  return company.vat_registered || Boolean(company.vat_registered_until);
}

/** Return the CARD_BOOKING_TAX_CODES allowed for ``company`` on ``onDate``. */
export function allowedCardTaxCodes(
  company: {
    orgnr: string | null;
    vat_registered: boolean;
    vat_registered_from?: string | null;
    vat_registered_until?: string | null;
  },
  onDate: string,
): ReadonlyArray<{ code: string; label: string }> {
  if (isVatRegisteredOnDate(company, onDate)) return CARD_BOOKING_TAX_CODES;
  if (company.orgnr === null) return CARD_BOOKING_TAX_CODES.filter((tc) => tc.code === '0');
  return CARD_BOOKING_TAX_CODES.filter((tc) => UNREGISTERED_CARD_TAX_CODES.has(tc.code));
}

export function issuerLabel(issuer: CardIssuer): string {
  const found = CARD_ISSUER_OPTIONS.find((item) => item.value === issuer);
  return found ? found.label : issuer;
}

export function txStatusLabel(status: CardTxStatus): string {
  switch (status) {
    case 'uavstemt':
      return 'Uavstemt';
    case 'matchet':
      return 'Matchet';
    case 'bokfort':
      return 'Bokført';
    case 'ignorert':
      return 'Ignorert';
  }
}

export function txStatusTone(status: CardTxStatus): 'ok' | 'warn' | 'muted' | 'danger' {
  switch (status) {
    case 'bokfort':
      return 'ok';
    case 'matchet':
      return 'ok';
    case 'uavstemt':
      return 'warn';
    case 'ignorert':
      return 'muted';
  }
}

/** Normalize user input for the masked last four digits of a corporate card. */
export function cleanLastFour(raw: string): string | null {
  const digits = raw.replace(/\D+/g, '');
  return digits.length === 4 ? digits : null;
}

/** Return masked card suffix like "•••• 4821". */
export function maskCardNumber(lastFour: string): string {
  return `•••• ${lastFour}`;
}

/** True if the transaction is a refund/credit memo (negative NOK amount). */
export function isRefundTransaction(tx: Pick<CardTransaction, 'amount'>): boolean {
  return tx.amount.trim().startsWith('-');
}

/** Format optional foreign amount metadata (e.g. "20,00 USD"), or empty string for NOK. */
export function formatForeignMeta(
  tx: Pick<CardTransaction, 'currency' | 'foreign_amount'>,
): string {
  if (!tx.currency || tx.currency === 'NOK' || !tx.foreign_amount) return '';
  const clean = tx.foreign_amount.replace('.', ',');
  return `${clean} ${tx.currency}`;
}

/** Build a link to inspect a posted KORT voucher in /bilag/. */
export function kortVoucherUrl(voucherNo: string): string {
  const yearMatch = /^(\d{4})-/.exec(voucherNo);
  const params = new URLSearchParams({ journal: 'KORT', sok: voucherNo });
  if (yearMatch?.[1]) params.set('aar', yearMatch[1]);
  return `/bilag/?${params.toString()}`;
}

/** Suggest a sensible default Norwegian expense account & VAT code from merchant text. */
export function suggestBookingDefaults(
  tx: Pick<CardTransaction, 'merchant' | 'description' | 'currency'>,
  vatRegistered: boolean,
): { expenseAccount: string; taxCode: string } {
  const hay = `${tx.merchant} ${tx.description}`.toLowerCase();
  const isForeign = tx.currency !== 'NOK';

  if (/(openai|github|figma|aws|amazon web|vercel|cloudflare|slack|notion|linear|google cloud|microsoft|adobe|anthropic|dropbox|zoom)/.test(hay)) {
    return {
      expenseAccount: '6810',
      taxCode: vatRegistered ? (isForeign ? '86' : '1') : '0',
    };
  }
  if (/(sas|norwegian|widerøe|vy\b|flytoget|ruter|uber|bolt|taxi|hotell|hotel|scandic|thon|strawberry|comfort|clarion)/.test(hay)) {
    return {
      expenseAccount: '7140',
      taxCode: vatRegistered && !isForeign ? '13' : '0',
    };
  }
  if (/(circle k|uno-x|shell|esso|bompenger|autopass|fremtind|parkering|easypark|apcoa)/.test(hay)) {
    return {
      expenseAccount: '7000',
      taxCode: vatRegistered && !isForeign && !/(bompenger|autopass|fremtind)/.test(hay) ? '1' : '0',
    };
  }
  if (/(telenor|telia|ice|altibox|broadband|mobil|telefon)/.test(hay)) {
    return {
      expenseAccount: '6900',
      taxCode: vatRegistered && !isForeign ? '1' : '0',
    };
  }
  if (/(elkjøp|komplett|clas ohlson|staples|lyreco|ark|kontor)/.test(hay)) {
    return {
      expenseAccount: '6800',
      taxCode: vatRegistered && !isForeign ? '1' : '0',
    };
  }
  return {
    expenseAccount: '7790',
    taxCode: vatRegistered && !isForeign ? '1' : '0',
  };
}
