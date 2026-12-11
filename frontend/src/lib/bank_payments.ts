/**
 * Pure presentation, validation, and øre-exact arithmetic helpers for `/betalinger/`.
 *
 * Kept framework-free and side-effect-free so Vitest can assert every business
 * invariant (status labels, two-person approval eligibility, BigInt decimal sums,
 * Norwegian mod-11 account checks, and PSD2 consent expiry counters).
 */

import type {
  BalanceCheckStatus,
  BankConsent,
  OcrItemMatchStatus,
  PaymentBatch,
  PaymentBatchKind,
  PaymentBatchStatus,
  PaymentItemKind,
  PaymentItemStatus,
} from './api_bank_payments';

export type BadgeTone = 'ok' | 'warn' | 'error' | 'neutral';

export interface StatusBadge {
  label: string;
  tone: BadgeTone;
}

const BATCH_STATUS: Record<PaymentBatchStatus, StatusBadge> = {
  utkast: { label: 'Utkast', tone: 'neutral' },
  godkjent: { label: 'Godkjent', tone: 'ok' },
  eksportert: { label: 'Eksportert (pain.001)', tone: 'ok' },
  sendt: { label: 'Sendt til bank', tone: 'neutral' },
  betalt: { label: 'Betalt', tone: 'ok' },
  delvis_betalt: { label: 'Delvis betalt', tone: 'warn' },
  avvist: { label: 'Avvist av bank', tone: 'error' },
};

const BATCH_ITEM_STATUS: Record<PaymentItemStatus, StatusBadge> = {
  venter: { label: 'Venter', tone: 'neutral' },
  akseptert: { label: 'Akseptert', tone: 'ok' },
  betalt: { label: 'Betalt', tone: 'ok' },
  avvist: { label: 'Avvist', tone: 'error' },
};

const OCR_MATCH_STATUS: Record<OcrItemMatchStatus, StatusBadge> = {
  treff: { label: 'Treff på faktura', tone: 'ok' },
  overbetaling: { label: 'Overbetaling', tone: 'warn' },
  allerede_betalt: { label: 'Allerede betalt', tone: 'neutral' },
  ukjent_kid: { label: 'Ukjent KID', tone: 'warn' },
  utgaende: { label: 'Utgående / retur', tone: 'neutral' },
  bokfort: { label: 'Bokført', tone: 'ok' },
};

const RECONCILIATION_STATUS: Record<BalanceCheckStatus, StatusBadge> = {
  avstemt: { label: 'Avstemt', tone: 'ok' },
  avvik: { label: 'Avvik', tone: 'error' },
  mangler_utskrift: { label: 'Mangler kontoutskrift', tone: 'neutral' },
};

const CONSENT_STATUS: Record<string, StatusBadge> = {
  venter: { label: 'Venter på BankID', tone: 'neutral' },
  aktiv: { label: 'Aktiv', tone: 'ok' },
  utlop_snart: { label: 'Utløper snart', tone: 'warn' },
  utlopt: { label: 'Utløpt', tone: 'error' },
  tilbakekalt: { label: 'Tilbakekalt', tone: 'neutral' },
  feilet: { label: 'Feilet', tone: 'error' },
};

const BATCH_KIND_LABELS: Record<PaymentBatchKind, string> = {
  leverandor: 'Leverandørfakturaer',
  lonn: 'Lønn og skattetrekk',
  skatt_mva: 'Skatt og MVA',
  blandet: 'Blandet bunt',
};

const ITEM_KIND_LABELS: Record<PaymentItemKind, string> = {
  leverandorfaktura: 'Leverandørfaktura',
  nettolonn: 'Nettolønn',
  forskuddstrekk: 'Forskuddstrekk (Skatteetaten)',
  mva: 'Merverdiavgift',
  skatt: 'Skatt',
  manuell: 'Manuell betaling',
};

export function batchStatusBadge(status: PaymentBatchStatus): StatusBadge {
  return BATCH_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function batchItemStatusBadge(status: PaymentItemStatus): StatusBadge {
  return BATCH_ITEM_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function ocrMatchBadge(status: OcrItemMatchStatus): StatusBadge {
  return OCR_MATCH_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function reconciliationBadge(status: BalanceCheckStatus): StatusBadge {
  return RECONCILIATION_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function consentStatusBadge(status: string): StatusBadge {
  return CONSENT_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function batchKindLabel(kind: PaymentBatchKind): string {
  return BATCH_KIND_LABELS[kind] ?? kind;
}

export function itemKindLabel(kind: PaymentItemKind): string {
  return ITEM_KIND_LABELS[kind] ?? kind;
}

export function ocrFormatLabel(format: 'nets_ocr' | 'camt054'): string {
  return format === 'camt054' ? 'ISO 20022 camt.054' : 'Nets OCR Giro';
}

/**
 * Sum decimal money strings (e.g. `["1250.50", "49.50"]`) using exact BigInt øre
 * arithmetic, never JavaScript floating-point numbers.
 */
export function sumDecimalStrings(values: readonly string[]): string {
  let totalOre = 0n;
  for (const raw of values) {
    totalOre += parseOre(raw);
  }
  return formatOre(totalOre);
}

function parseOre(raw: string): bigint {
  const trimmed = raw.trim().replace(/\s+/g, '').replace(',', '.');
  if (!trimmed) return 0n;
  const negative = trimmed.startsWith('-');
  const unsigned = negative ? trimmed.slice(1) : trimmed;
  if (!/^\d+(?:\.\d{1,2})?$/.test(unsigned)) return 0n;
  const [wholePart, fracPart = ''] = unsigned.split('.');
  const cents = fracPart.padEnd(2, '0').slice(0, 2);
  const ore = BigInt(wholePart || '0') * 100n + BigInt(cents);
  return negative ? -ore : ore;
}

function formatOre(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const cents = (abs % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole.toString()}.${cents}`;
}

/** Supported ISO 4217 currencies for ISO 20022 pain.001 outgoing payments. */
export const SUPPORTED_PAYMENT_CURRENCIES: readonly string[] = [
  'NOK',
  'EUR',
  'USD',
  'GBP',
  'SEK',
  'DKK',
  'CHF',
  'CAD',
  'AUD',
  'JPY',
  'PLN',
  'ISK',
  'CZK',
  'HUF',
  'NZD',
  'SGD',
  'HKD',
  'CNY',
];

/** Advisory ISO 13616 IBAN validation (structure + mod-97). Server has the final word. */
export function isValidIban(raw: string): boolean {
  const cleaned = raw.trim().replace(/[\s.-]+/g, '').toUpperCase();
  if (!/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(cleaned)) return false;
  const rearranged = cleaned.slice(4) + cleaned.slice(0, 4);
  let remainder = 0;
  for (const ch of rearranged) {
    if (ch >= '0' && ch <= '9') {
      remainder = (remainder * 10 + Number(ch)) % 97;
    } else {
      const code = ch.charCodeAt(0) - 65 + 10;
      remainder = (remainder * 100 + code) % 97;
    }
  }
  return remainder === 1;
}

/** Advisory ISO 9362 BIC/SWIFT format check (8 or 11 characters). Server has the final word. */
export function isValidBic(raw: string): boolean {
  const cleaned = raw.trim().replace(/[\s.-]+/g, '').toUpperCase();
  return /^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$/.test(cleaned);
}

/** Advisory Norwegian 11-digit bank account mod-11 check (server has the final word). */
export function isValidNorwegianAccount(raw: string): boolean {
  const digits = raw.trim().replace(/^NO\d{2}/i, '').replace(/[\s.-]+/g, '');
  if (!/^\d{11}$/.test(digits)) return false;
  const weights = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2];
  let sum = 0;
  for (let i = 0; i < 10; i += 1) {
    sum += Number(digits[i]) * weights[i]!;
  }
  const rem = sum % 11;
  if (rem === 1) return false;
  const expected = rem === 0 ? 0 : 11 - rem;
  return Number(digits[10]) === expected;
}

/** Advisory MOD10 (Luhn) or MOD11 check for Norwegian KID numbers (2..25 digits). */
export function isValidKid(raw: string): boolean {
  const digits = raw.trim();
  if (!/^\d{2,25}$/.test(digits)) return false;
  const base = digits.slice(0, -1);
  const check = Number(digits.slice(-1));

  // MOD10
  let mod10Sum = 0;
  for (let i = 0; i < base.length; i += 1) {
    const d = Number(base[base.length - 1 - i]);
    const prod = d * (i % 2 === 0 ? 2 : 1);
    mod10Sum += prod > 9 ? prod - 9 : prod;
  }
  const mod10 = (10 - (mod10Sum % 10)) % 10;
  if (check === mod10) return true;

  // MOD11
  let mod11Sum = 0;
  for (let i = 0; i < base.length; i += 1) {
    const d = Number(base[base.length - 1 - i]);
    mod11Sum += d * ((i % 6) + 2);
  }
  const rem = mod11Sum % 11;
  if (rem === 1) return false;
  const mod11 = rem === 0 ? 0 : 11 - rem;
  return check === mod11;
}

export interface ApprovalEligibility {
  allowed: boolean;
  reason: string | null;
}

/**
 * Determine whether the signed-in user may approve `batch`, mirroring the backend's
 * two-person (four-eyes) rule so the button can explain why when blocked.
 */
export function evaluateBatchApproval(
  batch: Pick<PaymentBatch, 'status' | 'require_two_person_approval' | 'created_by_user_id'>,
  currentUserId: number | null,
  canWrite: boolean,
): ApprovalEligibility {
  if (!canWrite) {
    return { allowed: false, reason: 'Du har bare lesetilgang i dette selskapet.' };
  }
  if (batch.status !== 'utkast') {
    return { allowed: false, reason: null };
  }
  if (
    batch.require_two_person_approval &&
    batch.created_by_user_id !== null &&
    currentUserId !== null &&
    batch.created_by_user_id === currentUserId
  ) {
    return {
      allowed: false,
      reason: 'To-personers godkjenning krever at en annen kollega godkjenner bunten.',
    };
  }
  return { allowed: true, reason: null };
}

export function canExportPain001(batch: Pick<PaymentBatch, 'status'>): boolean {
  return batch.status !== 'utkast' && batch.status !== 'avvist';
}

export function canUploadPain002(batch: Pick<PaymentBatch, 'status'>): boolean {
  return batch.status !== 'utkast';
}

export function countRenewableConsents(consents: readonly BankConsent[]): number {
  return consents.filter((c) => c.needs_renewal_reminder).length;
}

// --- ZTL V2 PSD2 presentation & FX timer helpers --------------------------------

const ONBOARDING_STATUS: Record<string, StatusBadge> = {
  Created: { label: 'Startet', tone: 'neutral' },
  AwaitingCustomerAction: { label: 'Venter på signering', tone: 'warn' },
  Processing: { label: 'Behandles', tone: 'neutral' },
  ManualHandling: { label: 'Manuell gjennomgang', tone: 'warn' },
  Accepted: { label: 'Godkjent', tone: 'ok' },
  Rejected: { label: 'Avvist / avbrutt', tone: 'error' },
};

const PSD2_PAYMENT_STATUS: Record<string, StatusBadge> = {
  Unsigned: { label: 'Klar for godkjenning', tone: 'warn' },
  PartlySigned: { label: 'Venter på 2. godkjenner', tone: 'warn' },
  Authorized: { label: 'Godkjent (BankID)', tone: 'neutral' },
  Scheduled: { label: 'Planlagt i bank', tone: 'neutral' },
  InProgress: { label: 'Under behandling i bank', tone: 'neutral' },
  Completed: { label: 'Betalt', tone: 'ok' },
  Rejected: { label: 'Avvist', tone: 'error' },
  Cancelled: { label: 'Kansellert', tone: 'neutral' },
  CustomerActionRequired: { label: 'Krever handling', tone: 'warn' },
  Failed: { label: 'Feilet ved opprettelse', tone: 'error' },
};

const PSD2_STATUS_REASONS: Record<string, string> = {
  PartlySigned: 'Delvis signert: venter på BankID-signering fra en 2. godkjenner (to-personers kontroll).',
  SmsConfirmationRequired: 'Banken krever bekreftelse på SMS før betalingen fullføres.',
  InsufficientFunds: 'Ikke tilstrekkelig dekning på konto. Banken prøver igjen før eventuell avvisning.',
  CancelledByUser: 'Kansellert av bruker eller i nettbank.',
  QuoteExpired: 'Valutakurs utløpt før godkjenning.',
};

export function onboardingStatusBadge(status: string | null | undefined): StatusBadge {
  if (!status) return { label: 'Ikke startet', tone: 'neutral' };
  return ONBOARDING_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function psd2PaymentStatusBadge(status: string): StatusBadge {
  return PSD2_PAYMENT_STATUS[status] ?? { label: status, tone: 'neutral' };
}

export function psd2StatusReasonLabel(reason: string | null | undefined): string | null {
  if (!reason) return null;
  return PSD2_STATUS_REASONS[reason] ?? reason;
}

export function psd2PaymentKindLabel(kind: string): string {
  if (kind === 'cross_border') return 'Utland / valuta';
  if (kind === 'payroll') return 'Lønnsutbetaling';
  return 'Innenlandsbetaling';
}

/** Remaining whole seconds until an ISO timestamp, clamped to `>= 0`. */
export function remainingQuoteSeconds(
  quoteExpiresAt: string | null | undefined,
  nowMs: number = Date.now(),
): number | null {
  if (!quoteExpiresAt) return null;
  const target = Date.parse(quoteExpiresAt);
  if (Number.isNaN(target)) return null;
  return Math.max(0, Math.ceil((target - nowMs) / 1000));
}

export function formatCountdownMmSs(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export function isPsd2Approvable(status: string, statusReason: string | null = null): boolean {
  return (
    status === 'Unsigned' ||
    status === 'PartlySigned' ||
    (status === 'CustomerActionRequired' && statusReason === 'PartlySigned')
  );
}

export function isPsd2Cancellable(status: string): boolean {
  return status !== 'Completed' && status !== 'Cancelled' && status !== 'Rejected' && status !== 'Failed';
}
