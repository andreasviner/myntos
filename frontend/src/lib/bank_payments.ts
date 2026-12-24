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
  ConnectedBankAccount,
  OcrItemMatchStatus,
  OpenBankingOverviewResponse,
  PaymentBatch,
  PaymentBatchKind,
  PaymentBatchStatus,
  PaymentItemKind,
  PaymentItemStatus,
  SyncAccountTransactionsResponse,
  SyncAllAccountsResponse,
} from './api_bank_payments';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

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
  const parsed = parseNorwegianAmount(raw, { decimals: 2, emptyAsZero: false });
  if (parsed === null) return 0n;
  const negative = parsed.startsWith('-');
  const unsigned = negative ? parsed.slice(1) : parsed;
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
  Cancelled: { label: 'Avsluttet', tone: 'neutral' },
};

const PSD2_PAYMENT_STATUS: Record<string, StatusBadge> = {
  Unsigned: { label: 'Klar for godkjenning', tone: 'warn' },
  PartlySigned: { label: 'Venter på 2. godkjenner', tone: 'warn' },
  Authorized: { label: 'Godkjent (BankID)', tone: 'neutral' },
  Scheduled: { label: 'Planlagt i bank', tone: 'neutral' },
  InProgress: { label: 'Under behandling i bank', tone: 'neutral' },
  Completed: { label: 'Betalt', tone: 'ok' },
  PartiallyFailed: { label: 'Delvis avvist', tone: 'warn' },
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
  return (
    status !== 'Completed' &&
    status !== 'PartiallyFailed' &&
    status !== 'Cancelled' &&
    status !== 'Rejected' &&
    status !== 'Failed'
  );
}

export function canDownloadPaymentProofPdf(instr: {
  kind: string;
  external_payment_id: string | null;
  status: string;
}): boolean {
  return (
    instr.kind === 'cross_border' &&
    Boolean(instr.external_payment_id) &&
    (instr.status === 'InProgress' || instr.status === 'Completed')
  );
}

// --- Bank-specific PSD2 userId guidance & validation ----------------------------

export interface BankUserIdGuide {
  label: string;
  placeholder: string;
  title: string;
  summary: string;
  steps: readonly string[];
  dnbBusinessFormatRequired: boolean;
}

export interface BankUserIdCheck {
  value: string;
  error: string | null;
}

/**
 * Return bank-specific Norwegian Bokmål guidance for the «Bruker-ID i banken»
 * consent input so business owners immediately see whether their bank expects
 * a 7-character DNB corporate ID, a 6-character Danske District ID, or an
 * 11-digit Norwegian national ID number.
 */
export function getBankUserIdGuide(params: {
  bic: string | null | undefined;
  platform?: string | null;
  country?: string | null;
  branch?: string | null;
  usage?: 'BUSINESS' | 'PRIVATE' | string | null;
}): BankUserIdGuide {
  const bic = (params.bic || '').trim().toUpperCase();
  const platform = (params.platform || '').trim().toUpperCase();
  const country = (params.country || 'NO').trim().toUpperCase();
  const branch = (params.branch || '').trim().toUpperCase();
  const usage = (params.usage || 'BUSINESS').trim().toUpperCase();

  if (bic === 'DNBANOKK' || platform === 'DNB') {
    if (usage === 'PRIVATE') {
      return {
        label: 'Fødselsnummer (11 siffer)',
        placeholder: '11 siffer uten mellomrom',
        title: 'Slik kobler du til privatkonto i DNB (ENK)',
        summary:
          'For privatkonto brukt i enkeltpersonforetak (ENK) bruker du ditt 11-sifrede fødselsnummer uten mellomrom.',
        steps: [
          'Skriv inn ditt 11-sifrede fødselsnummer uten mellomrom.',
          'Har du bedriftskonto i DNB Bedrift, velg «Bedriftskonto (BUSINESS)» og bruk din 7-tegns bruker-ID (f.eks. TB12345).',
        ],
        dnbBusinessFormatRequired: false,
      };
    }
    return {
      label: 'Bruker-ID i DNB Bedrift',
      placeholder: 'F.eks. TB12345 eller TX12345',
      title: 'Slik finner du bruker-ID i DNB Bedrift',
      summary:
        'DNB Bedrift bruker en 7-tegns bruker-ID (2 bokstaver og 5 siffer, f.eks. TB12345 eller TX12345), ikke fødselsnummer.',
      steps: [
        'Logg inn på dnb.no med BankID og gå til Nettbank Bedrift.',
        'Din bruker-ID (2 bokstaver og 5 siffer) står under navnet ditt på forsiden eller i brukermenyen.',
        'Skriv den inn over (små eller store bokstaver går fint) og trykk «Start bankkobling».',
      ],
      dnbBusinessFormatRequired: true,
    };
  }

  if (bic === 'DABANO22') {
    if (branch === 'DISTRICT') {
      return {
        label: 'Bruker-ID i Danske Bank District',
        placeholder: 'F.eks. 222222 eller 2A2222',
        title: 'Slik finner du bruker-ID i Danske Bank District',
        summary:
          'Danske Bank District bruker en egen 6-tegns bruker-ID (vanligvis 6 siffer, eller 5 siffer og 1 bokstav).',
        steps: [
          'Logg inn i Danske Bank District og gå til Brukeradministrasjon, eller sjekk velkomstbrevet for District og e-SafeID.',
          'Skriv inn bruker-ID-en i feltet over og fullfør godkjenningen med BankID.',
        ],
        dnbBusinessFormatRequired: false,
      };
    }
    return {
      label: 'Bruker-ID i Danske Bank (eBanking)',
      placeholder: 'Fødselsnummer (11 siffer) eller bruker-ID',
      title: 'Slik finner du bruker-ID i Danske Bank',
      summary:
        'For Danske Bank Business eBanking bruker du normalt ditt 11-sifrede fødselsnummer (uten mellomrom) eller bruker-ID fra eBanking.',
      steps: [
        'Prøv først med ditt 11-sifrede fødselsnummer uten mellomrom.',
        'Bruker selskapet Danske Bank District i stedet, bytt «Bankgren» til District og bruk din 6-tegns District bruker-ID.',
      ],
      dnbBusinessFormatRequired: false,
    };
  }

  if (bic === 'NDEANOKK' || platform === 'NORDEA') {
    return {
      label: 'Fødselsnummer eller Nordea bruker-ID',
      placeholder: '11 siffer (fødselsnummer)',
      title: 'Slik finner du bruker-ID i Nordea',
      summary:
        'I Nordea Business bruker du normalt ditt 11-sifrede fødselsnummer uten mellomrom. Større avtaler i Nordea Corporate Netbank kan bruke egen bruker-ID.',
      steps: [
        'For vanlig Nordea Business: skriv inn ditt 11-sifrede fødselsnummer uten mellomrom.',
        'For Nordea Corporate Netbank: logg inn i Corporate Netbank og hent din bruker-ID fra brukerprofilen.',
      ],
      dnbBusinessFormatRequired: false,
    };
  }

  if (country === 'NO' && (platform === 'EVRY' || platform === 'SDC' || !bic)) {
    return {
      label: 'Fødselsnummer (11 siffer)',
      placeholder: '11 siffer uten mellomrom',
      title: 'Slik kobler du til med fødselsnummer',
      summary:
        'De fleste norske banker (blant annet SpareBank 1, Eika, Handelsbanken, BN Bank og lokalbanker) bruker ditt 11-sifrede fødselsnummer ved PSD2-samtykke.',
      steps: [
        'Skriv inn ditt 11-sifrede fødselsnummer uten mellomrom.',
        'Personen må ha kontotilgang i bedriftsnettbanken, og banken må ha åpnet kontoen for Open Banking (PSD2).',
        'Godkjenn samtykket med BankID når bankens side åpnes.',
      ],
      dnbBusinessFormatRequired: false,
    };
  }

  return {
    label: 'Bruker-ID i banken',
    placeholder: 'Bruker-ID eller personnummer i banken',
    title: 'Slik finner du bruker-ID i banken',
    summary:
      'Oppgi bruker-ID-en, e-postadressen eller personnummeret du bruker for å logge inn på bedriftens konto i valgt bank.',
    steps: [
      'Sjekk innloggings-ID eller brukerprofil i nettbanken for valgt bank.',
      'Skriv inn bruker-ID-en over uten mellomrom og fullfør godkjenningen i banken.',
    ],
    dnbBusinessFormatRequired: false,
  };
}

export function normaliseAndValidateBankUserId(params: {
  rawValue: string;
  bic: string | null | undefined;
  platform?: string | null;
  usage?: 'BUSINESS' | 'PRIVATE' | string | null;
  isSandbox?: boolean;
}): BankUserIdCheck {
  const cleaned = params.rawValue.replace(/\s+/g, '').trim();
  if (!cleaned) {
    return { value: '', error: null };
  }
  const bic = (params.bic || '').trim().toUpperCase();
  const platform = (params.platform || '').trim().toUpperCase();
  const usage = (params.usage || 'BUSINESS').trim().toUpperCase();
  if ((bic === 'DNBANOKK' || platform === 'DNB') && usage === 'BUSINESS') {
    const upper = cleaned.toUpperCase();
    if (params.isSandbox && (upper === 'REJECTED' || upper === 'EXPIRED')) {
      return { value: upper, error: null };
    }
    if (!/^[A-Z]{2}\d{5}$/.test(upper)) {
      return {
        value: cleaned,
        error:
          'DNB Bedrift krever din 7-tegns bruker-ID (2 bokstaver og 5 siffer, f.eks. TB12345 eller TX12345), ikke fødselsnummer.',
      };
    }
    return { value: upper, error: null };
  }
  return { value: cleaned, error: null };
}

/**
 * Return true when the company has an active PSD2 consent with at least one
 * connected bank account already linked to a registered CompanyBankAccount.
 */
export function hasSyncablePsd2Account(
  overview: Pick<
    OpenBankingOverviewResponse,
    'configured' | 'active_consents_count' | 'connected_accounts'
  > | null,
): boolean {
  if (overview === null || !overview.configured || overview.active_consents_count <= 0) {
    return false;
  }
  return overview.connected_accounts.some(
    (acct) =>
      acct.company_bank_account_id !== null &&
      (acct.consent_status === 'aktiv' || acct.consent_status === 'utlop_snart'),
  );
}

/**
 * Return true when at least one discovered account on a newly active consent is
 * already linked to a CompanyBankAccount and has never been synced yet.
 */
export function needsInitialConsentSync(
  accounts: readonly Pick<ConnectedBankAccount, 'company_bank_account_id' | 'last_synced_at'>[],
): boolean {
  return accounts.some(
    (acct) => acct.company_bank_account_id !== null && acct.last_synced_at === null,
  );
}

/**
 * Format how many customer and/or supplier invoices were automatically marked
 * as paid by exact KID + exact amount during AIS sync, or empty string if none.
 */
export function formatAutoSettledSentence(
  customerCount: number,
  supplierCount: number,
): string {
  const cust = Math.max(0, customerCount);
  const supp = Math.max(0, supplierCount);
  if (cust === 0 && supp === 0) return '';
  if (cust > 0 && supp > 0) {
    const custNb = `${cust} ${cust === 1 ? 'faktura' : 'fakturaer'}`;
    const suppNb = `${supp} ${supp === 1 ? 'leverandørfaktura' : 'leverandørfakturaer'}`;
    const custEn = `${cust} ${cust === 1 ? 'invoice' : 'invoices'}`;
    const suppEn = `${supp} ${supp === 1 ? 'supplier invoice' : 'supplier invoices'}`;
    return t(
      `${custNb} og ${suppNb} ble automatisk merket som betalt (KID og beløp).`,
      `${custEn} and ${suppEn} were automatically marked as paid (KID and amount).`,
    );
  }
  if (cust > 0) {
    return t(
      `${cust} ${cust === 1 ? 'faktura' : 'fakturaer'} ble automatisk merket som betalt (KID og beløp).`,
      `${cust} ${cust === 1 ? 'invoice was' : 'invoices were'} automatically marked as paid (KID and amount).`,
    );
  }
  return t(
    `${supp} ${supp === 1 ? 'leverandørfaktura' : 'leverandørfakturaer'} ble automatisk merket som betalt (KID og beløp).`,
    `${supp} ${supp === 1 ? 'supplier invoice was' : 'supplier invoices were'} automatically marked as paid (KID and amount).`,
  );
}

/**
 * Format a clear user-facing summary of `POST .../synkroniser-alle` across
 * `/faktura/`, `/bank/`, `/`, and `/organisasjon/#bankintegrasjon`.
 */
export function formatSyncAllSummary(
  res: Pick<
    SyncAllAccountsResponse,
    | 'accounts_synced'
    | 'accounts_skipped'
    | 'accounts_failed'
    | 'total_lines_new'
    | 'total_lines_known'
    | 'kid_invoice_matches_count'
    | 'auto_settled_invoices_count'
    | 'auto_settled_supplier_invoices_count'
  >,
  options: { prefix?: string; includeKnown?: boolean } = {},
): string {
  const prefix = options.prefix ? `${options.prefix.trim()} ` : '';
  if (res.accounts_synced === 0 && res.accounts_failed === 0) {
    return `${prefix}${t(
      'Ingen aktive tilkoblede bankkontoer var klare for synkronisering.',
      'No active linked bank accounts were ready to sync.',
    )}`;
  }

  const acctWordNb = res.accounts_synced === 1 ? 'konto' : 'kontoer';
  const acctWordEn = res.accounts_synced === 1 ? 'account' : 'accounts';
  const newWordNb = res.total_lines_new === 1 ? 'ny bevegelse' : 'nye bevegelser';
  const newWordEn = res.total_lines_new === 1 ? 'new transaction' : 'new transactions';
  const knownPart =
    options.includeKnown && res.total_lines_known > 0
      ? t(
          ` (${res.total_lines_known} fantes fra før)`,
          ` (${res.total_lines_known} already imported)`,
        )
      : '';

  const parts: string[] = [
    `${prefix}${t(
      `Synkroniserte ${res.accounts_synced} ${acctWordNb}: ${res.total_lines_new} ${newWordNb}${knownPart}.`,
      `Synced ${res.accounts_synced} ${acctWordEn}: ${res.total_lines_new} ${newWordEn}${knownPart}.`,
    )}`,
  ];

  const autoCust = res.auto_settled_invoices_count ?? 0;
  const autoSupp = res.auto_settled_supplier_invoices_count ?? 0;
  const settledSentence = formatAutoSettledSentence(autoCust, autoSupp);
  if (settledSentence) {
    parts.push(settledSentence);
  }

  const remainingKid = Math.max(0, res.kid_invoice_matches_count - autoCust);
  if (remainingKid > 0) {
    parts.push(
      t(
        `${remainingKid} KID-treff krever gjennomgang under Bankavstemming.`,
        `${remainingKid} KID ${remainingKid === 1 ? 'match needs' : 'matches need'} review under Bank reconciliation.`,
      ),
    );
  }

  if (res.accounts_failed > 0) {
    parts.push(
      t(
        `${res.accounts_failed} ${res.accounts_failed === 1 ? 'konto' : 'kontoer'} kunne ikke synkroniseres.`,
        `${res.accounts_failed} ${res.accounts_failed === 1 ? 'account' : 'accounts'} could not be synced.`,
      ),
    );
  }

  return parts.join(' ');
}

/**
 * Format a clear user-facing summary of syncing a single connected account.
 */
export function formatSingleAccountSyncSummary(
  res: Pick<
    SyncAccountTransactionsResponse,
    | 'from_date'
    | 'to_date'
    | 'lines_new'
    | 'lines_known'
    | 'skipped_unbooked'
    | 'auto_settled_invoices_count'
    | 'auto_settled_supplier_invoices_count'
  >,
): string {
  const newWordNb = res.lines_new === 1 ? 'ny bevegelse' : 'nye bevegelser';
  const newWordEn = res.lines_new === 1 ? 'new transaction' : 'new transactions';
  const unbookedPart =
    res.skipped_unbooked > 0
      ? t(
          `, ${res.skipped_unbooked} ikke bokført ennå`,
          `, ${res.skipped_unbooked} pending`,
        )
      : '';
  const parts: string[] = [
    t(
      `Synkronisert (${res.from_date}–${res.to_date}): ${res.lines_new} ${newWordNb}, ${res.lines_known} fantes fra før${unbookedPart}.`,
      `Synced (${res.from_date}–${res.to_date}): ${res.lines_new} ${newWordEn}, ${res.lines_known} already imported${unbookedPart}.`,
    ),
  ];
  const settledSentence = formatAutoSettledSentence(
    res.auto_settled_invoices_count ?? 0,
    res.auto_settled_supplier_invoices_count ?? 0,
  );
  if (settledSentence) {
    parts.push(settledSentence);
  }
  return parts.join(' ');
}

export {
  bankAccountDisplayName,
  formatSharedLedgerSummary,
  groupSharedLedgerAccounts,
  type SharedLedgerAccountGroup,
} from './betalinger_page/gl_comparison';
