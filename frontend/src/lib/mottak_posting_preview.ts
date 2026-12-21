/**
 * Quiet, exact integer-øre live posting preview for Mottatt (`/innkommende/`).
 *
 * Gives users an instant one-line sanity check of debit, credit, and VAT split
 * right above the «Bokfør» button without adding interactive noise.
 */

import { normaliseAmount } from './amount';
import type { TaxCode } from './api';
import { kroner } from './format';
import { t } from './i18n';

export interface PostingPreviewInput {
  accountNumber: string | null;
  rawAmount: string;
  taxCode: TaxCode | null;
  asSupplierInvoice: boolean;
  paymentMethod: 'bank' | 'kontant';
  /** True for EHF credit notes (flips debit/credit sides). */
  isCreditNote: boolean;
  /** True when booking directly to an income (3xxx) account on a paid receipt. */
  isIncomeAccount: boolean;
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

function oreToDecimal(ore: bigint): string {
  const negative = ore < 0n;
  const abs = negative ? -ore : ore;
  const whole = abs / 100n;
  const cents = (abs % 100n).toString().padStart(2, '0');
  return `${negative ? '-' : ''}${whole}.${cents}`;
}

/**
 * Format a compact single-line accounting preview («Debet … · Kredit …»),
 * or null when account number or a positive NOK amount is not yet entered.
 */
export function formatPostingPreview(input: PostingPreviewInput): string | null {
  if (!input.accountNumber || !/^\d{4}$/.test(input.accountNumber)) return null;
  const normalized = normaliseAmount(input.rawAmount);
  if (normalized === null) return null;
  const grossOre = decimalToScaledBigInt(normalized, 2);
  if (grossOre === null || grossOre <= 0n) return null;

  const rateBps =
    input.taxCode !== null ? (decimalToScaledBigInt(input.taxCode.rate_percent, 2) ?? 0n) : 0n;
  const isReverseCharge = input.taxCode?.kind === 'omvendt' && rateBps > 0n;

  let netOre = grossOre;
  let vatOre = 0n;
  if (isReverseCharge) {
    vatOre = (grossOre * rateBps + 5000n) / 10000n;
  } else if (rateBps > 0n) {
    const denom = 10000n + rateBps;
    netOre = (grossOre * 10000n + denom / 2n) / denom;
    vatOre = grossOre - netOre;
  }

  const contraLabel = input.asSupplierInvoice
    ? t('2400 Leverandørgjeld', '2400 Accounts payable')
    : input.paymentMethod === 'kontant'
      ? t('1900 Kontant', '1900 Cash')
      : t('1920 Bank', '1920 Bank');

  const grossText = kroner(oreToDecimal(grossOre));
  const netText = kroner(oreToDecimal(netOre));
  const vatText = kroner(oreToDecimal(vatOre));

  const targetSide =
    !isReverseCharge && vatOre > 0n
      ? t(
          `${input.accountNumber} (${netText}) + mva ${vatText}`,
          `${input.accountNumber} (${netText}) + VAT ${vatText}`,
        )
      : `${input.accountNumber} (${grossText})`;

  const contraSide = `${contraLabel} (${grossText})`;

  // Income accounts on paid receipts and credit notes debit the contra account
  // and credit the target account; normal purchases/costs debit the target account.
  const flipsSides = input.isIncomeAccount || input.isCreditNote;
  const debitPart = flipsSides ? contraSide : targetSide;
  const creditPart = flipsSides ? targetSide : contraSide;

  const base = t(`Debet ${debitPart} · Kredit ${creditPart}`, `Debit ${debitPart} · Credit ${creditPart}`);
  if (isReverseCharge && vatOre > 0n) {
    return `${base} · ${t(`Beregnet mva ${vatText}`, `Calculated VAT ${vatText}`)}`;
  }
  return base;
}
