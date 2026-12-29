/**
 * Pure formatting and summary helpers for the compact Bokfør and Send faktura
 * confirmation cards across /kontantstrom/, /innkommende/, and /faktura/.
 */
import { formatOreBigInt, parseDecimalToOreBigInt } from './amount';
import type { TaxCode } from './api';
import { formatDecimalInput, isoDate, kroner } from './format';
import { currentLanguage, t } from './i18n';
import { parseNorwegianAmount } from './number_parse';

const REVERSE_CHARGE_SERVICES_CODES = new Set(['86', '87', '88', '89']);
const REVERSE_CHARGE_IMPORT_CODES = new Set(['81', '82', '83', '84', '85']);
const REVERSE_CHARGE_DOMESTIC_CODES = new Set(['91', '92']);
const VAT_ONLY_IMPORT_CODES = new Set(['14', '15']);

const NB_MONTHS_SHORT = [
  'jan.',
  'feb.',
  'mar.',
  'apr.',
  'mai',
  'jun.',
  'jul.',
  'aug.',
  'sep.',
  'okt.',
  'nov.',
  'des.',
];

const EN_MONTHS_SHORT = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

/**
 * Derive a crisp 1-2 character monogram for a counterparty or buyer name.
 * Strips common Norwegian legal suffixes (AS, ASA, ENK, DA, ANS, SA, NUF)
 * so "Fjord Design AS" becomes "FD" rather than "FA".
 */
export function counterpartyInitials(name: string | null | undefined, fallback = 'B'): string {
  const cleaned = (name ?? '').trim();
  if (cleaned === '') return fallback;
  const LEGAL_SUFFIX = /^(as|asa|enk|da|ans|sa|nuf|ba|sti|fl)$/i;
  const words = cleaned
    .replace(/[^\p{L}\p{N}\s]+/gu, ' ')
    .split(/\s+/)
    .filter((w) => w.length > 0);
  const meaningful = words.filter((w) => !LEGAL_SUFFIX.test(w));
  const pool = meaningful.length > 0 ? meaningful : words;
  if (pool.length === 0) return fallback;
  if (pool.length === 1) return pool[0]!.slice(0, 2).toUpperCase();
  return `${pool[0]![0] ?? ''}${pool[1]![0] ?? ''}`.toUpperCase();
}

/**
 * Format an ISO date compactly for card subtitles ("13. nov. 2026" or "10. des.").
 * Falls back to `isoDate()` if the string is not a valid YYYY-MM-DD value.
 */
export function compactDate(iso: string | null | undefined, options: { omitYear?: boolean } = {}): string {
  if (!iso) return '–';
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso.trim());
  if (match === null) return isoDate(iso);
  const year = match[1]!;
  const monthIdx = Number(match[2]!) - 1;
  const day = Number(match[3]!);
  if (monthIdx < 0 || monthIdx > 11 || day < 1 || day > 31) return isoDate(iso);
  if (currentLanguage() === 'en') {
    const mon = EN_MONTHS_SHORT[monthIdx]!;
    return options.omitYear ? `${day} ${mon}` : `${day} ${mon} ${year}`;
  }
  const mon = NB_MONTHS_SHORT[monthIdx]!;
  return options.omitYear ? `${day}. ${mon}` : `${day}. ${mon} ${year}`;
}

/**
 * Format a signed NOK total for compact booking cards using exact integer-øre
 * parsing for string amounts (avoiding binary float drift).
 * Uses a minus sign for outgoing payments and never marks routine expenses as errors.
 */
export function formatSignedKroner(
  grossAmount: string | number,
  direction: 'inn' | 'ut',
): string {
  let ore: bigint | null;
  if (typeof grossAmount === 'number') {
    if (!Number.isFinite(grossAmount)) return '–';
    ore = BigInt(Math.round(grossAmount * 100));
  } else {
    ore = parseDecimalToOreBigInt(grossAmount);
  }
  if (ore === null) return '–';
  if (ore === 0n) return kroner('0.00');
  const absFormatted = kroner(formatOreBigInt(ore < 0n ? -ore : ore));
  return direction === 'ut' ? `-${absFormatted}` : `+${absFormatted}`;
}

function decimalToScaledBigInt(decimal: string, scale: number): bigint | null {
  const trimmed = decimal.trim();
  if (!/^-?\d+(?:\.\d+)?$/.test(trimmed)) return null;
  const negative = trimmed.startsWith('-');
  const unsigned = negative ? trimmed.slice(1) : trimmed;
  const [whole, frac = ''] = unsigned.split('.');
  const padded = (frac + '0'.repeat(scale)).slice(0, scale);
  const value = BigInt(`${whole}${padded}`);
  return negative ? -value : value;
}

/**
 * Compute a plain-language VAT summary line for a booking card from gross amount
 * and the selected Norwegian tax code, using exact integer-øre arithmetic.
 */
export function formatCompactBookingVat(options: {
  grossAmount: string;
  taxCode: string;
  taxCodes: readonly TaxCode[];
  customVatAmount?: string | null;
}): string {
  const { grossAmount, taxCode, taxCodes, customVatAmount } = options;
  const trimmedCode = taxCode.trim();
  const entry = taxCodes.find((c) => c.code === trimmedCode);

  if (REVERSE_CHARGE_SERVICES_CODES.has(trimmedCode)) {
    return t('Kjøp av tjenester fra utlandet', 'Foreign services (reverse charge)');
  }
  if (REVERSE_CHARGE_IMPORT_CODES.has(trimmedCode)) {
    return t('Innførsel av varer (omvendt avgiftsplikt)', 'Import of goods (reverse charge)');
  }
  if (REVERSE_CHARGE_DOMESTIC_CODES.has(trimmedCode)) {
    return t('Omvendt avgiftsplikt', 'Reverse charge VAT');
  }

  const rateBps = entry ? (decimalToScaledBigInt(entry.rate_percent, 2) ?? 0n) : 0n;
  const parsedGross = parseNorwegianAmount(grossAmount, { decimals: 2 });
  const grossOre = parsedGross !== null ? decimalToScaledBigInt(parsedGross, 2) : null;
  const absGrossOre = grossOre !== null ? (grossOre < 0n ? -grossOre : grossOre) : null;

  const parsedCustomVat =
    customVatAmount && customVatAmount.trim() !== ''
      ? parseNorwegianAmount(customVatAmount, { decimals: 2 })
      : null;
  const customVatOre =
    parsedCustomVat !== null ? decimalToScaledBigInt(parsedCustomVat, 2) : null;

  if (VAT_ONLY_IMPORT_CODES.has(trimmedCode)) {
    if (absGrossOre !== null && grossOre !== null && grossOre > 0n) {
      return t(
        `100 % mva (kode ${trimmedCode}) · ${kroner(formatOreBigInt(absGrossOre))}`,
        `100% VAT (code ${trimmedCode}) · ${kroner(formatOreBigInt(absGrossOre))}`,
      );
    }
    return t(`Innførselsmva (kode ${trimmedCode})`, `Import VAT (code ${trimmedCode})`);
  }

  const rateText = formatDecimalInput(entry ? entry.rate_percent : '0');

  if (customVatOre !== null && customVatOre >= 0n) {
    const ratePart = rateBps > 0n ? `${rateText} % · ` : '';
    return `${ratePart}${kroner(formatOreBigInt(customVatOre))}`;
  }

  if (rateBps <= 0n) {
    if (trimmedCode === '0' || trimmedCode === '') {
      return t('Ingen mva (0 %)', 'No VAT (0%)');
    }
    return entry?.description ?? t('0 % mva', '0% VAT');
  }

  if (absGrossOre !== null && grossOre !== null && grossOre > 0n) {
    const denom = 10000n + rateBps;
    const netOre = (absGrossOre * 10000n + denom / 2n) / denom;
    const vatOre = absGrossOre - netOre;
    return `${rateText} % · ${kroner(formatOreBigInt(vatOre))}`;
  }

  return `${rateText} %`;
}

/**
 * Format a compact payment-method display label matching Myntos's real options.
 */
export function compactPaymentMethodLabel(method: string): string {
  switch (method) {
    case 'bank':
      return t('Bedriftskonto', 'Business account');
    case 'kredittkort':
      return t('Kredittkort', 'Credit card');
    case 'kontant':
      return t('Kontant', 'Cash');
    case 'supplier_invoice':
      return t('Leverandørfaktura', 'Supplier invoice');
    default:
      return method;
  }
}

/**
 * Split a "6510 – Håndverktøy" or "(6510) Håndverktøy" label into optional code + name
 * so the compact card can style the NS 4102 number subtly muted beside the category name.
 */
export function splitAccountLabel(
  accountNumber: string | null | undefined,
  categoryLabel: string | null | undefined,
): { code: string; name: string } {
  const code = (accountNumber ?? '').trim();
  const rawName = (categoryLabel ?? '').trim();
  if (rawName === '') return { code, name: code !== '' ? code : '–' };
  const escapedCode = code.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const stripped = code !== ''
    ? rawName.replace(new RegExp(`^${escapedCode}\\s*[–\\-:]?\\s*`), '').trim()
    : rawName;
  return { code, name: stripped || rawName };
}
