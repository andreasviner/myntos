/**
 * Pure BigInt øre math, Norwegian sales VAT calculation, local edit tracking,
 * payload mutation helpers, and `/faktura/` + `/tilbud/` manual handoff builders
 * for KI chat action proposals (`utkast_faktura`, `utkast_tilbud`, `produkt`).
 *
 * All money arithmetic uses exact `BigInt` øre (never `float`).
 */

import { formatOreBigInt, parseDecimalToOreBigInt } from '../amount';
import type { ChatActionProposal } from '../api_autopost';
import { formatMoney } from '../faktura/labels';
import { kroner } from '../format';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';
import { extractPreviewCard } from './preview_card_types';

export const EDITED_CHAT_PROPOSALS = new WeakSet<ChatActionProposal>();
const EXECUTING_CHAT_PROPOSALS = new WeakSet<ChatActionProposal>();

export function markProposalLocallyEdited(proposal: ChatActionProposal): void {
  EDITED_CHAT_PROPOSALS.add(proposal);
}

export function isProposalLocallyEdited(proposal: ChatActionProposal): boolean {
  return EDITED_CHAT_PROPOSALS.has(proposal);
}

/**
 * Acquire an exclusive in-memory execution lock for `proposal` so simultaneous
 * clicks on an individual card and a batch `Opprett alle` button can never
 * submit two API calls for the same proposal.
 */
export function tryAcquireProposalExecution(proposal: ChatActionProposal): boolean {
  if (proposal.executed || EXECUTING_CHAT_PROPOSALS.has(proposal)) return false;
  EXECUTING_CHAT_PROPOSALS.add(proposal);
  return true;
}

export function releaseProposalExecution(proposal: ChatActionProposal): void {
  EXECUTING_CHAT_PROPOSALS.delete(proposal);
}

export function isProposalExecuting(proposal: ChatActionProposal): boolean {
  return EXECUTING_CHAT_PROPOSALS.has(proposal);
}

/**
 * Build the base identifier + payload object for `executeKiChatAction`.
 *
 * When a persisted `action_id` proposal has been edited locally before
 * confirmation, passes BOTH `action_id` and the updated `payload` so the
 * backend applies the edits while marking that persisted `action_id` executed.
 */
export function buildExecuteActionBase(proposal: ChatActionProposal): {
  action_id?: number;
  action_type?: ChatActionProposal['action_type'];
  payload?: Record<string, unknown>;
} {
  if (proposal.action_id !== null) {
    return isProposalLocallyEdited(proposal)
      ? { action_id: proposal.action_id, payload: proposal.payload }
      : { action_id: proposal.action_id };
  }
  return { action_type: proposal.action_type, payload: proposal.payload };
}

const SALES_VAT_RATE_BIGINT: Readonly<Record<string, bigint>> = {
  '3': 25n,
  '31': 15n,
  '32': 12n,
  '33': 12n,
  '0': 0n,
  '5': 0n,
  '6': 0n,
  '52': 0n,
};

export function vatRatePercentForCode(taxCode: string): bigint {
  const cleaned = taxCode.trim();
  return SALES_VAT_RATE_BIGINT[cleaned] ?? 0n;
}

export interface SalesVatSelectOption {
  code: string;
  label: string;
}

export function getSalesVatSelectOptions(vatRegistered = true): SalesVatSelectOption[] {
  if (!vatRegistered) {
    return [
      {
        code: '0',
        label: t('0 – 0 % (ikke mva-registrert)', '0 – 0% (not VAT-registered)'),
      },
    ];
  }
  return [
    { code: '3', label: t('3 – 25 % mva (standard)', '3 – 25% VAT (standard)') },
    { code: '31', label: t('31 – 15 % mva (mat)', '31 – 15% VAT (food)') },
    { code: '32', label: t('32 – 12 % mva (lav)', '32 – 12% VAT (reduced)') },
    { code: '0', label: t('0 – 0 % (ingen mva)', '0 – 0% (no VAT)') },
    { code: '5', label: t('5 – 0 % (fritatt)', '5 – 0% (zero-rated)') },
    { code: '6', label: t('6 – 0 % (unntatt)', '6 – 0% (exempt)') },
  ];
}

/**
 * Parse a non-negative integer `due_days` value without losing `0` (due on
 * invoice date) through JavaScript falsy `||` coercion.
 */
export function readDueDays(raw: unknown, fallback = 14): number {
  if (typeof raw === 'number' && Number.isInteger(raw) && raw >= 0 && raw <= 365) {
    return raw;
  }
  if (typeof raw === 'string' && /^\d+$/.test(raw.trim())) {
    const parsed = Number.parseInt(raw.trim(), 10);
    if (parsed >= 0 && parsed <= 365) return parsed;
  }
  return fallback;
}

/** Parse a positive integer `valid_days` (`1..365`) safely. */
export function readValidDays(raw: unknown, fallback = 30): number {
  if (typeof raw === 'number' && Number.isInteger(raw) && raw >= 1 && raw <= 365) {
    return raw;
  }
  if (typeof raw === 'string' && /^\d+$/.test(raw.trim())) {
    const parsed = Number.parseInt(raw.trim(), 10);
    if (parsed >= 1 && parsed <= 365) return parsed;
  }
  return fallback;
}

/** Verify `YYYY-MM-DD` represents a real calendar date (rejects e.g. `2026-02-31`). */
export function isValidIsoCalendarDate(raw: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  if (match === null) return false;
  const year = Number.parseInt(match[1]!, 10);
  const month = Number.parseInt(match[2]!, 10);
  const day = Number.parseInt(match[3]!, 10);
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const dt = new Date(Date.UTC(year, month - 1, day));
  return (
    dt.getUTCFullYear() === year &&
    dt.getUTCMonth() === month - 1 &&
    dt.getUTCDate() === day
  );
}

export function strVal(value: unknown): string {
  if (typeof value === 'string') return value.trim();
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return '';
}

export function isProductProposal(proposal: ChatActionProposal): boolean {
  if (proposal.action_type !== 'api_utfor') return false;
  const card = extractPreviewCard(proposal);
  if (card?.entity_kind === 'produkt') return true;
  const path = strVal(proposal.payload?.path).toLowerCase();
  const method = strVal(proposal.payload?.method).toUpperCase();
  return (method === '' || method === 'POST') && /\/produkter\/?$/.test(path);
}

/** Whether `proposal` supports inline quick editing before confirmation. */
export function canQuickEditProposal(proposal: ChatActionProposal): boolean {
  if (proposal.executed) return false;
  return (
    proposal.action_type === 'utkast_faktura' ||
    proposal.action_type === 'utkast_tilbud' ||
    isProductProposal(proposal)
  );
}

export function proposalCurrencyCode(proposal: ChatActionProposal): string {
  const raw = strVal(proposal.payload?.currency_code);
  return raw !== '' ? raw.toUpperCase() : 'NOK';
}

export function formatProposalAmount(decimalStr: string, currency: string): string {
  return currency === 'NOK' ? kroner(decimalStr) : formatMoney(decimalStr, currency);
}

export interface EditableLineDraft {
  description: string;
  quantity: string;
  unit_price: string;
  tax_code: string;
  unit?: string;
  unit_code?: string;
  discount_percent?: string;
  /**
   * Original index in `payload.lines` (`null` for newly added rows). Preserves
   * per-line backend metadata (discount, product_id, account) even when earlier
   * rows are removed in Quick Edit.
   */
  sourceIndex?: number | null;
}

export interface CalculatedLineResult {
  description: string;
  quantity: string;
  unitPrice: string;
  taxCode: string;
  ratePercent: number;
  unitLabel: string;
  discountPercent: string;
  netOre: bigint;
  vatOre: bigint;
  grossOre: bigint;
  net: string;
  vat: string;
  gross: string;
}

export interface CalculatedDocumentTotals {
  netOre: bigint;
  vatOre: bigint;
  grossOre: bigint;
  totalEksMva: string;
  totalMva: string;
  totalInklMva: string;
  lines: CalculatedLineResult[];
}

export function displayUnitForLine(raw: Record<string, unknown>): string {
  const explicitUnit = strVal(raw.unit);
  if (explicitUnit !== '') return explicitUnit;
  const code = strVal(raw.unit_code).toUpperCase();
  switch (code) {
    case 'EA':
      return t('stk', 'pcs');
    case 'HUR':
      return t('time', 'hr');
    case 'DAY':
      return t('dag', 'day');
    case 'MON':
      return t('mnd', 'mo');
    case 'KGM':
      return 'kg';
    case 'MTR':
      return 'm';
    case 'LTR':
      return 'l';
    default:
      return code !== '' ? code.toLowerCase() : t('stk', 'pcs');
  }
}

const CANONICAL_DECIMAL_RE = /^([+-]?)(\d+)(?:\.(\d+))?$/;

/**
 * Strictly parse a canonical dot-decimal API amount string (`"12500.00"`,
 * `"1.500"`, `"-45.25"`) into exact integer øre (BigInt), rounded half away
 * from zero. Never treats a single dot as Norwegian thousands grouping, so
 * 3-decimal backend values like `"1.500"` or `"25.000"` cannot inflate 1,000x.
 */
export function parseCanonicalDecimalToOreBigInt(raw: string | null | undefined): bigint | null {
  if (typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  const match = CANONICAL_DECIMAL_RE.exec(trimmed);
  if (match === null) return null;
  const negative = match[1] === '-';
  const whole = BigInt(match[2] ?? '0');
  const frac = match[3] ?? '';
  let mag: bigint;
  if (frac.length <= 2) {
    mag = whole * 100n + BigInt(frac.padEnd(2, '0'));
  } else {
    const cents = BigInt(frac.slice(0, 2));
    const roundUp = (frac[2] ?? '0') >= '5' ? 1n : 0n;
    mag = whole * 100n + cents + roundUp;
  }
  return negative && mag !== 0n ? -mag : mag;
}

/**
 * Format a canonical non-negative unit price (up to 4 decimals) for API
 * payloads: preserves at least 2 decimal places (`"100"` -> `"100.00"`) and
 * keeps non-zero 3rd/4th sub-øre decimals (`"0.1250"` -> `"0.125"`,
 * `"12.3456"` -> `"12.3456"`).
 */
export function formatNormalizedUnitPrice(canonical: string): string {
  const trimmed = canonical.trim();
  const match = CANONICAL_DECIMAL_RE.exec(trimmed);
  if (match === null) return trimmed;
  const whole = (match[2] ?? '0').replace(/^0+(?=\d)/, '');
  const rawFrac = (match[3] ?? '').slice(0, 4).replace(/0+$/, '');
  const frac = rawFrac.length < 2 ? rawFrac.padEnd(2, '0') : rawFrac;
  const isZero = whole === '0' && /^0+$/.test(frac);
  const sign = match[1] === '-' && !isZero ? '-' : '';
  return `${sign}${whole}.${frac}`;
}

function parseScaledBigInt(
  raw: string,
  scale: number,
  allowThousandsDot: boolean,
): bigint | null {
  const parsed = parseNorwegianAmount(raw, {
    decimals: scale,
    emptyAsZero: false,
    allowThousandsDot,
  });
  if (parsed === null) return null;
  const negative = parsed.startsWith('-');
  const unsigned = negative ? parsed.slice(1) : parsed;
  const [whole = '0', frac = ''] = unsigned.split('.');
  const padded = frac.padEnd(scale, '0').slice(0, scale);
  const mag = BigInt(whole || '0') * 10n ** BigInt(scale) + BigInt(padded || '0');
  return negative && mag !== 0n ? -mag : mag;
}

/**
 * Exact BigInt line-net calculator. Disables single-dot thousands grouping on
 * `quantity`, `discount`, and (by default) `unit_price` so canonical 3-decimal
 * backend numbers like `"1.500"` or `"25.000"` are never multiplied by 1,000.
 * Clamps discount percentages to `[0, 100]` at 4-decimal precision so >100%
 * discounts yield `0n` instead of silently reverting to full price.
 */
function computeLineNetOre(
  qtyRaw: string,
  priceRaw: string,
  discountRaw = '0',
  allowThousandsDot = false,
): bigint {
  const qty = parseScaledBigInt(qtyRaw, 4, false);
  const price = parseScaledBigInt(priceRaw, 4, allowThousandsDot);
  if (qty === null || price === null) return 0n;
  const disc = parseScaledBigInt(discountRaw.trim() === '' ? '0' : discountRaw, 4, false);
  const clampedDisc =
    disc === null || disc <= 0n ? 0n : disc >= 1_000_000n ? 1_000_000n : disc;
  const factor = 1_000_000n - clampedDisc;
  const scaled = qty * price * factor;
  const divisor = 1_000_000_000_000n;
  const half = divisor / 2n;
  return scaled >= 0n ? (scaled + half) / divisor : -((-scaled + half) / divisor);
}

export interface CalculateDocumentTotalsOptions {
  /**
   * Interpret single-dot Norwegian thousands separators (`"1.500"` -> `1500`)
   * on `unit_price`. Defaults to `false` (safe for canonical backend strings);
   * set `true` only when computing live previews from Norwegian form typing.
   */
  allowThousandsDot?: boolean;
  /** Safe fallback VAT code when a line omits `tax_code` (defaults to `'0'`). */
  defaultTaxCode?: string;
}

export function calculateDocumentTotals(
  rawLines: readonly Record<string, unknown>[],
  options: CalculateDocumentTotalsOptions = {},
): CalculatedDocumentTotals {
  const allowThousandsDot = options.allowThousandsDot ?? false;
  const defaultTaxCode = options.defaultTaxCode ?? '0';
  let netOre = 0n;
  const netByRate = new Map<bigint, bigint>();
  const lines: CalculatedLineResult[] = [];

  for (const raw of rawLines) {
    const description = strVal(raw.description) || t('Linje', 'Line');
    const quantity = strVal(raw.quantity) || '1';
    const unitPrice = strVal(raw.unit_price) || '0.00';
    const taxCode = strVal(raw.tax_code) || defaultTaxCode;
    const discountPercent = strVal(raw.discount_percent) || '0';
    const lineNetOre = computeLineNetOre(quantity, unitPrice, discountPercent, allowThousandsDot);
    const rate = vatRatePercentForCode(taxCode);
    const lineHalf = lineNetOre >= 0n ? 50n : -50n;
    const lineVatOre = (lineNetOre * rate + lineHalf) / 100n;
    const lineGrossOre = lineNetOre + lineVatOre;

    netOre += lineNetOre;
    netByRate.set(rate, (netByRate.get(rate) ?? 0n) + lineNetOre);
    lines.push({
      description,
      quantity,
      unitPrice,
      taxCode,
      ratePercent: Number(rate),
      unitLabel: displayUnitForLine(raw),
      discountPercent,
      netOre: lineNetOre,
      vatOre: lineVatOre,
      grossOre: lineGrossOre,
      net: formatOreBigInt(lineNetOre),
      vat: formatOreBigInt(lineVatOre),
      gross: formatOreBigInt(lineGrossOre),
    });
  }

  // Compute document VAT per rate bucket (bokføringsforskriften § 5-1-5 / EN 16931),
  // matching backend/src/myntos/domain/faktura/totals.py to the exact øre.
  let vatOre = 0n;
  for (const [rate, bucketNetOre] of netByRate) {
    if (rate === 0n || bucketNetOre === 0n) continue;
    const half = bucketNetOre >= 0n ? 50n : -50n;
    vatOre += (bucketNetOre * rate + half) / 100n;
  }

  const grossOre = netOre + vatOre;
  return {
    netOre,
    vatOre,
    grossOre,
    totalEksMva: formatOreBigInt(netOre),
    totalMva: formatOreBigInt(vatOre),
    totalInklMva: formatOreBigInt(grossOre),
    lines,
  };
}

export function calculateProductPrices(
  unitPriceRaw: string,
  taxCode: string,
): { net: string; vat: string; gross: string; ratePercent: number } | null {
  const norm = parseNorwegianAmount(unitPriceRaw, { decimals: 2, emptyAsZero: false });
  if (norm === null || norm.startsWith('-')) return null;
  const netOre = parseDecimalToOreBigInt(norm, { emptyAsZero: false });
  if (netOre === null || netOre < 0n) return null;
  const rate = vatRatePercentForCode(taxCode);
  const vatOre = (netOre * rate + 50n) / 100n;
  return {
    net: formatOreBigInt(netOre),
    vat: formatOreBigInt(vatOre),
    gross: formatOreBigInt(netOre + vatOre),
    ratePercent: Number(rate),
  };
}

export {
  applyInvoiceQuickEdit,
  applyProductQuickEdit,
  applyQuoteQuickEdit,
  buildFakturaHandoffFromProposal,
  buildTilbudHandoffFromProposal,
  type EditValidationResult,
  type InvoiceQuickEditInput,
  type ProductQuickEditInput,
  type QuoteQuickEditInput,
} from './proposal_mutations';
