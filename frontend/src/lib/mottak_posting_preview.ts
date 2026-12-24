/**
 * Quiet, exact integer-øre live posting preview for Mottatt (`/innkommende/`).
 *
 * Gives users an instant one-line sanity check of debit, credit, and VAT split
 * right above the «Bokfør» button without adding interactive noise.
 */

import { normaliseAmount } from './amount';
import type { CompanyCatalogue, TaxCode } from './api';
import { kroner } from './format';
import { t } from './i18n';
import { isSeparateLegalEntityForm } from './kontantstrom/type_prompts';
import { netOf } from './lines';

const VAT_ONLY_CODES = new Set(['14', '15']);

export type MailPaymentMethod = 'bank' | 'kredittkort' | 'kontant';
export type PaidByRole = 'eier' | 'ansatt';

export interface OutlayContraAccount {
  accountNumber: '2060' | '2910' | '2915';
  label: string;
}

/** Resolve which contra account a private outlay credits for a given company and payer role. */
export function resolvePrivateOutlayContra(
  organisationForm: string | null | undefined,
  paidByRole: PaidByRole | null | undefined,
): OutlayContraAccount {
  if (paidByRole === 'ansatt') {
    return {
      accountNumber: '2910',
      label: t('2910 Gjeld til ansatte', '2910 Payable to employees'),
    };
  }
  if (!isSeparateLegalEntityForm(organisationForm)) {
    return {
      accountNumber: '2060',
      label: t('2060 Privatkonto', '2060 Owner private account'),
    };
  }
  if (paidByRole === 'eier') {
    return {
      accountNumber: '2915',
      label: t('2915 Kortsiktig gjeld til aksjonær', '2915 Short-term shareholder loan'),
    };
  }
  return {
    accountNumber: '2910',
    label: t('2910 Gjeld til ansatte', '2910 Payable to employees'),
  };
}

export interface PostingPreviewInput {
  accountNumber: string | null;
  rawAmount: string;
  taxCode: TaxCode | null;
  asSupplierInvoice: boolean;
  paymentMethod: MailPaymentMethod;
  paidPrivately?: boolean;
  paidByRole?: PaidByRole | null;
  organisationForm?: string | null;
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
  const isVatOnly = input.taxCode !== null && VAT_ONLY_CODES.has(input.taxCode.code);
  const isReverseCharge = input.taxCode?.kind === 'omvendt' && rateBps > 0n;

  let netOre = grossOre;
  let vatOre = 0n;
  if (isVatOnly) {
    netOre = grossOre;
    vatOre = grossOre;
  } else if (isReverseCharge) {
    vatOre = (grossOre * rateBps + 5000n) / 10000n;
  } else if (rateBps > 0n) {
    const denom = 10000n + rateBps;
    netOre = (grossOre * 10000n + denom / 2n) / denom;
    vatOre = grossOre - netOre;
  }

  const contraLabel = input.asSupplierInvoice
    ? t('2400 Leverandørgjeld', '2400 Accounts payable')
    : input.paidPrivately
      ? resolvePrivateOutlayContra(input.organisationForm, input.paidByRole).label
      : input.paymentMethod === 'kontant'
        ? t('1900 Kontant', '1900 Cash')
        : input.paymentMethod === 'kredittkort'
          ? t('2385 Kredittkortgjeld', '2385 Credit card liability')
          : t('1920 Bank', '1920 Bank');

  const grossText = kroner(oreToDecimal(grossOre));
  const netText = kroner(oreToDecimal(netOre));
  const vatText = kroner(oreToDecimal(vatOre));

  const targetSide = isVatOnly
    ? t(`2710 Inngående mva (${grossText})`, `2710 Input VAT (${grossText})`)
    : !isReverseCharge && vatOre > 0n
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

export interface CompositePostingPreviewLine {
  type_code: string;
  gross_amount: string;
}

/**
 * Format a compact single-line summary for a multi-line (composite) booking
 * on `/innkommende/`, returning null when fewer than 2 valid lines are ready.
 */
export function formatCompositePostingPreview(
  lines: readonly CompositePostingPreviewLine[],
  catalogue: Pick<CompanyCatalogue, 'types'>,
  options: {
    asSupplierInvoice: boolean;
    paymentMethod: MailPaymentMethod;
    paidPrivately?: boolean;
    paidByRole?: PaidByRole | null;
    organisationForm?: string | null;
  },
): string | null {
  if (lines.length < 2) return null;
  const mapped = lines.map((line) => {
    const entry = catalogue.types.find((candidate) => candidate.code === line.type_code);
    return {
      amount: line.gross_amount,
      direction: entry?.direction ?? null,
    };
  });
  if (mapped.some((m) => m.direction === null || m.amount.trim() === '')) return null;
  const net = netOf(mapped);
  if (net.unreadable.length > 0 || net.direction === null) return null;

  const grossText = kroner(net.amount);
  const count = lines.length;
  if (options.asSupplierInvoice) {
    return t(
      `${count} linjer · Kredit 2400 Leverandørgjeld (${grossText})`,
      `${count} lines · Credit 2400 Accounts payable (${grossText})`,
    );
  }
  const contraLabel = options.paidPrivately
    ? resolvePrivateOutlayContra(options.organisationForm, options.paidByRole).label
    : options.paymentMethod === 'kontant'
      ? t('1900 Kontant', '1900 Cash')
      : options.paymentMethod === 'kredittkort'
        ? t('2385 Kredittkortgjeld', '2385 Credit card liability')
        : t('1920 Bank', '1920 Bank');
  return net.direction === 'inn'
    ? t(
        `Sammensatt bilag (${count} linjer) · Debet ${contraLabel} (${grossText})`,
        `Composite voucher (${count} lines) · Debit ${contraLabel} (${grossText})`,
      )
    : t(
        `Sammensatt bilag (${count} linjer) · Kredit ${contraLabel} (${grossText})`,
        `Composite voucher (${count} lines) · Credit ${contraLabel} (${grossText})`,
      );
}
