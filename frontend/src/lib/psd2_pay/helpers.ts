/**
 * Shared types, constants, fee estimation, readiness loader, and DOM/format
 * helpers for the PSD2 payment initiation & BankID SCA modal flow.
 */

import { ApiError, updateAccountPreferences, type User } from '../api';
import {
  getOpenBankingStatus,
  getPsd2FeeStatus,
  type ConnectedBankAccount,
  type Psd2FeeStatus,
  type Psd2PaymentInstruction,
} from '../api_bank_payments';
import { loadCompanies } from '../company';
import { createStyledNode as createEl } from '../dom';
import { kontonummer, kroner } from '../format';
import { isEnglish } from '../i18n';
import { parseOre, sumDecimalStrings } from '../meldinger';
import { canInCompany, loadSession, patchCachedSessionUser } from '../session';

export const DIALOG_ID = 'myntos-psd2-pay-dialog';
export const GATE_DIALOG_ID = 'myntos-psd2-gate-dialog';
export const RETURN_DIALOG_ID = 'myntos-psd2-return-dialog';
const PSD2_FEE_CONFIRM_STORAGE_PREFIX = 'myntos_hide_psd2_fee_confirm:';
export const PSD2_RETURN_CTX_STORAGE_KEY = 'myntos_psd2_return_ctx';
export const PSD2_RETURN_CTX_MAX_AGE_MS = 30 * 60 * 1000;
export const PSD2_CALLBACK_QUERY_KEYS = ['bank_flow', 'ztl_flow', 'bank_ids', 'status'] as const;

/** Direct deep-link to the PSD2 fee agreement panel under Innstillinger -> Tilkoblinger -> Bankintegrasjon. */
export const PSD2_FEE_AGREEMENT_HREF = '/organisasjon/#bankgebyr';

const ACTIVE_PSD2_CONSENT_STATUSES: ReadonlySet<string> = new Set([
  'aktiv',
  'utlop_snart',
]);

export interface Psd2PaymentReadiness {
  ready: boolean;
  paymentsEnabled?: boolean;
  accounts: ConnectedBankAccount[];
  defaultAccountId: number | null;
  feeStatus?: Psd2FeeStatus | null;
  feeAgreementRequired?: boolean;
  feeAgreementAccepted?: boolean;
  canManageBilling?: boolean;
  user?: User | null;
}

export interface EstimatedPsd2Fee {
  totalExclVatOre: bigint;
  totalExclVat: string;
  domesticCount: number;
  payrollCount: number;
  internationalCount: number;
  summaryText: string;
}

export interface Psd2SupplierInvoiceSummary {
  id: number;
  invoice_number: string;
  supplier_name: string;
  amount: string;
  currency: string;
  due_date: string;
  payment_reference: string | null;
  supplier_bank_account: string | null;
  country?: string | null;
}

export type Psd2PayTarget =
  | {
      kind: 'supplier_invoices';
      companyId: number;
      invoices: Psd2SupplierInvoiceSummary[];
      onInitiated?: () => void;
    }
  | {
      kind: 'payroll_run';
      companyId: number;
      runId: number;
      period: string;
      payday: string;
      employeeCount: number;
      totalNet: string;
      totalForskuddstrekk: string;
      onInitiated?: () => void;
    }
  | {
      kind: 'mva_filing';
      companyId: number;
      filingId: number;
      periodLabel: string;
      amount: string;
      dueDate: string | null;
      account: string;
      kid: string;
      onInitiated?: () => void;
    }
  | {
      kind: 'tax_claim';
      companyId: number;
      title: string;
      amount: string;
      dueDate: string | null;
      account: string;
      kid: string | null;
      purposeCode: 'TAXS' | 'VATX';
      onInitiated?: () => void;
    };

export interface ApprovalBatchGroups {
  payrollIds: number[];
  otherIds: number[];
  hasCrossBorder: boolean;
}

export interface Psd2EntryGateOptions {
  /** Human-readable payment amount (e.g. `"61,25 kr"` or `"500,00 €"`). */
  amountDisplay: string;
  /** Estimated total transaction fee excl. VAT as decimal string (from `.env` rates). */
  feeExclVat: string;
  /** Estimated total transaction fee excl. VAT in integer ore. */
  feeExclVatOre: bigint;
  /** Optional subtle subline (e.g. fee breakdown for multi-invoice or payroll). */
  breakdownNote?: string | null;
  readiness: Psd2PaymentReadiness;
  /** Optional primary button label on the confirmation dialog (default `"Ja"`). */
  confirmLabel?: string;
}

export interface OpenPsd2PayDialogOptions {
  /** Skip the entry gate when the caller already ran `confirmPsd2PaymentEntry()`. */
  skipEntryGate?: boolean;
}

export interface Psd2PaymentReturnParams {
  flow: 'approve';
  instructionIds: number[];
  callbackStatus: string | null;
}

export interface Psd2ReturnOutcome {
  kind: 'completed' | 'approved' | 'partly_signed' | 'cancelled' | 'rejected' | 'mixed' | 'unknown';
  tone: 'info' | 'warn' | 'err';
  titleNb: string;
  titleEn: string;
  messageNb: string;
  messageEn: string;
}

export interface Psd2PaymentReturnOptions {
  /** Whether the active user has `ledger:write` permission to refresh status and book completed payments in 1 click. */
  canWrite?: boolean;
  /** Whether the active user has `organization:manage` permission to start or retry BankID payment approval. */
  canManage?: boolean;
  /** Called after a completed payment is booked from the confirmation modal so the page can refresh. */
  onBooked?: () => void | Promise<void>;
}

function oreToDecimalString(ore: bigint): string {
  const neg = ore < 0n;
  const abs = neg ? -ore : ore;
  const whole = abs / 100n;
  const frac = (abs % 100n).toString().padStart(2, '0');
  return `${neg ? '-' : ''}${whole}.${frac}`;
}

/** Format a NOK fee amount string using exact integer ore (`"0.00"` -> `"0 kr"`, `"2.50"` -> `"2,50 kr"`). */
export function formatPsd2FeeRate(raw: string): string {
  const ore = parseOre(raw);
  return ore === 0n ? '0 kr' : kroner(oreToDecimalString(ore));
}

/**
 * Whether the per-payment PSD2 cost confirmation popup should be skipped for
 * this user. Only applies after the company's fee agreement is already
 * accepted (or not required in sandbox); never bypasses the fee agreement gate.
 */
export function isPsd2FeeConfirmHidden(
  user: { id: number; hide_psd2_payment_fee_confirm?: boolean } | null | undefined,
): boolean {
  if (!user) return false;
  if (user.hide_psd2_payment_fee_confirm === true) return true;
  try {
    return window.localStorage.getItem(`${PSD2_FEE_CONFIRM_STORAGE_PREFIX}${user.id}`) === '1';
  } catch {
    return false;
  }
}

/** Remember locally that this user checked "Ikke vis denne igjen" on the PSD2 payment cost popup. */
export function rememberPsd2FeeConfirmHidden(userId: number): void {
  try {
    window.localStorage.setItem(`${PSD2_FEE_CONFIRM_STORAGE_PREFIX}${userId}`, '1');
  } catch {
    // Ignore restricted storage environments; server preference still persists.
  }
}

export function persistPsd2FeeConfirmHidden(
  user: User | null | undefined,
  readiness?: Psd2PaymentReadiness,
): void {
  if (!user) return;
  rememberPsd2FeeConfirmHidden(user.id);
  patchCachedSessionUser({ hide_psd2_payment_fee_confirm: true });
  if (readiness?.user && readiness.user.id === user.id) {
    readiness.user = { ...readiness.user, hide_psd2_payment_fee_confirm: true };
  }
  void updateAccountPreferences({ hide_psd2_payment_fee_confirm: true }).catch(() => {
    // Non-fatal: localStorage already remembers the choice in this browser.
  });
}

/** Build the Norwegian confirmation sentence showing payment amount + configured env fee. */
export function buildPsd2FeeConfirmMessage(
  amountDisplay: string,
  feeExclVat: string,
  feeExclVatOre: bigint,
): string {
  if (feeExclVatOre === 0n) {
    return `Er du sikker? Dette vil koste ${amountDisplay} + 0 kr i transaksjonsgebyr.`;
  }
  const feeStr = formatPsd2FeeRate(feeExclVat);
  return `Er du sikker? Dette vil koste ${amountDisplay} + ${feeStr} i transaksjonsgebyr (eks. mva).`;
}

/** Format the dynamic fee-schedule summary line from backend `.env` rates. */
export function buildPsd2FeeScheduleLine(
  feeStatus: Psd2FeeStatus | null | undefined,
): string {
  const domStr = formatPsd2FeeRate(feeStatus?.domestic_fee_nok ?? '2.50');
  const payStr = formatPsd2FeeRate(feeStatus?.payroll_fee_nok ?? '5.00');
  const intlStr = formatPsd2FeeRate(feeStatus?.international_fee_nok ?? '0.00');
  const thresholdStr = kroner(feeStatus?.billing_threshold_nok ?? '100.00');
  const accruedStr = kroner(feeStatus?.unbilled_total_excl_vat ?? '0.00');
  return (
    `Priser (eks. mva): ${domStr} per innenlands betaling, ${payStr} per innenlands lønnstransaksjon og ${intlStr} for utenlandsbetaling. ` +
    `Påløpte gebyrer samles opp og faktureres månedlig først når totalen når ${thresholdStr} (påløpt nå: ${accruedStr}).`
  );
}

/** Estimate the exact PSD2 transaction fee (excl. VAT) for a workflow payment target. */
export function estimatePsd2TargetFee(
  target: Psd2PayTarget,
  feeStatus: Psd2FeeStatus | null | undefined,
  includeForskuddstrekk = true,
): EstimatedPsd2Fee {
  const domRate = parseOre(feeStatus?.domestic_fee_nok ?? '2.50');
  const payRate = parseOre(feeStatus?.payroll_fee_nok ?? '5.00');
  const intlRate = parseOre(feeStatus?.international_fee_nok ?? '0.00');

  let domesticCount = 0;
  let payrollCount = 0;
  let internationalCount = 0;

  if (target.kind === 'supplier_invoices') {
    for (const inv of target.invoices) {
      const ccy = (inv.currency || 'NOK').trim().toUpperCase();
      const country = (inv.country || 'NO').trim().toUpperCase();
      if (ccy !== 'NOK' || (country && country !== 'NO')) {
        internationalCount += 1;
      } else {
        domesticCount += 1;
      }
    }
  } else if (target.kind === 'payroll_run') {
    payrollCount = Math.max(0, target.employeeCount);
    if (includeForskuddstrekk && parseOre(target.totalForskuddstrekk) > 0n) {
      domesticCount += 1;
    }
  } else {
    domesticCount = 1;
  }

  const totalOre =
    BigInt(domesticCount) * domRate +
    BigInt(payrollCount) * payRate +
    BigInt(internationalCount) * intlRate;
  const totalExclVat = oreToDecimalString(totalOre);

  const parts: string[] = [];
  if (domesticCount > 0) {
    const rateLabel = kroner(oreToDecimalString(domRate));
    parts.push(
      domesticCount === 1
        ? `1 innenlands betaling (${rateLabel})`
        : `${domesticCount} innenlands betalinger (${rateLabel} per betaling)`,
    );
  }
  if (payrollCount > 0) {
    const rateLabel = kroner(oreToDecimalString(payRate));
    parts.push(
      payrollCount === 1
        ? `1 innenlands lønnstransaksjon (${rateLabel})`
        : `${payrollCount} innenlands lønnstransaksjoner (${rateLabel} per ansatt)`,
    );
  }
  if (internationalCount > 0) {
    const rateLabel = intlRate === 0n ? '0 kr' : kroner(oreToDecimalString(intlRate));
    parts.push(
      internationalCount === 1
        ? `1 utenlandsbetaling (${rateLabel})`
        : `${internationalCount} utenlandsbetalinger (${rateLabel})`,
    );
  }

  const totalLabel = totalOre === 0n ? '0 kr' : `${kroner(totalExclVat)} eks. mva`;
  const breakdown = parts.length > 0 ? ` (${parts.join(' + ')})` : '';
  const summaryText = `Estimert betalingsgebyr: ${totalLabel}${breakdown}.`;
  return {
    totalExclVatOre: totalOre,
    totalExclVat,
    domesticCount,
    payrollCount,
    internationalCount,
    summaryText,
  };
}

/** Return connected accounts whose consent is currently active for PSD2 payments. */
export function filterActivePsd2Accounts(
  accounts: readonly ConnectedBankAccount[],
): ConnectedBankAccount[] {
  return accounts.filter(
    (acct) => acct.consent_status !== null && ACTIVE_PSD2_CONSENT_STATUSES.has(acct.consent_status),
  );
}

/** Pick the best default source account (linked NOK account first, else first active). */
export function pickDefaultPsd2AccountId(
  accounts: readonly ConnectedBankAccount[],
): number | null {
  if (accounts.length === 0) return null;
  const linkedNok = accounts.find(
    (a) => a.company_bank_account_id !== null && a.currency.toUpperCase() === 'NOK',
  );
  if (linkedNok) return linkedNok.id;
  const anyNok = accounts.find((a) => a.currency.toUpperCase() === 'NOK');
  return (anyNok ?? accounts[0]).id;
}

/**
 * Query whether `companyId` has PSD2 PIS enabled (`payments_enabled === true`
 * on an eligible plan) plus at least one active connected account ready for
 * outgoing payments. Fails gracefully to `{ ready: false }` so workflow pages
 * never break when PSD2 is unconfigured, AIS-only, or unavailable.
 */
export async function loadPsd2PaymentReadiness(
  companyId: number,
  options?: { canManageBilling?: boolean },
): Promise<Psd2PaymentReadiness> {
  try {
    const [status, feeStatus, companies, session] = await Promise.all([
      getOpenBankingStatus(companyId),
      getPsd2FeeStatus(companyId, 0).catch(() => null),
      options?.canManageBilling === undefined
        ? loadCompanies().catch(() => [])
        : Promise.resolve(null),
      loadSession().catch(() => null),
    ]);
    const active = filterActivePsd2Accounts(status.connected_accounts);
    const paymentsEnabled = Boolean(status.payments_enabled && status.plan_allowed);
    const canManageBilling =
      options?.canManageBilling ??
      canInCompany(
        companies?.find((c) => c.id === companyId),
        'billing:manage',
      );
    return {
      ready: paymentsEnabled && active.length > 0,
      paymentsEnabled,
      accounts: active,
      defaultAccountId: pickDefaultPsd2AccountId(active),
      feeStatus,
      feeAgreementRequired:
        feeStatus?.fee_agreement_required ?? status.fee_agreement_required ?? false,
      feeAgreementAccepted: feeStatus?.accepted ?? status.fee_agreement_accepted ?? false,
      canManageBilling,
      user: session?.user ?? null,
    };
  } catch {
    return {
      ready: false,
      paymentsEnabled: false,
      accounts: [],
      defaultAccountId: null,
      feeStatus: null,
      feeAgreementRequired: false,
      feeAgreementAccepted: false,
      canManageBilling: options?.canManageBilling ?? false,
      user: null,
    };
  }
}

/** Format an amount with NOK (`kroner`) or an ISO currency code cleanly. */
export function formatMoneyWithCurrency(amount: string, currency = 'NOK'): string {
  const ccy = (currency || 'NOK').trim().toUpperCase();
  if (ccy === 'NOK') return kroner(amount);
  const value = Number(amount);
  if (!Number.isFinite(value)) return `${amount} ${ccy}`;
  try {
    return new Intl.NumberFormat(isEnglish() ? 'en-GB' : 'nb-NO', {
      style: 'currency',
      currency: ccy,
      minimumFractionDigits: 2,
    }).format(value === 0 ? 0 : value);
  } catch {
    return `${amount} ${ccy}`;
  }
}

/** Format a connected bank account option with account number and live available balance. */
export function formatConnectedAccountOption(account: ConnectedBankAccount): string {
  const name = account.name?.trim() || 'Bankkonto';
  const rawAcct = account.bban || account.iban || account.external_account_id;
  const formattedAcct = kontonummer(rawAcct);
  if (account.available_balance !== null) {
    const ccy = (account.balance_currency || account.currency || 'NOK').toUpperCase();
    const balStr = formatMoneyWithCurrency(account.available_balance, ccy);
    return `${name} (${formattedAcct}) – Disponibelt: ${balStr}`;
  }
  return `${name} (${formattedAcct})`;
}

/**
 * Exact BigInt comparison: true when `totalAmount` exceeds `availableBalance`
 * in the same currency. Never uses IEEE-754 float arithmetic.
 */
export function isAmountExceedingBalance(
  totalAmount: string,
  availableBalance: string | null,
  totalCurrency = 'NOK',
  balanceCurrency: string | null = 'NOK',
): boolean {
  if (availableBalance === null) return false;
  const ccyA = totalCurrency.trim().toUpperCase();
  const ccyB = (balanceCurrency || 'NOK').trim().toUpperCase();
  if (ccyA !== ccyB) return false;
  return parseOre(totalAmount) > parseOre(availableBalance);
}

/** Today's ISO date in local browser time (`YYYY-MM-DD`). */
export function todayLocalIso(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** Clamp a candidate ISO date up to at least `todayIso` so overdue items default to today. */
export function defaultDueDateIso(
  candidateIso: string | null | undefined,
  todayIso: string = todayLocalIso(),
): string {
  if (!candidateIso) return todayIso;
  const clean = candidateIso.slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(clean)) return todayIso;
  return clean < todayIso ? todayIso : clean;
}

/** Infer `VATX` vs `TAXS` purpose code from a Skatteetaten claim's type and description. */
export function inferSkattekravPurposeCode(kravtype: string, beskrivelse: string): 'TAXS' | 'VATX' {
  // Skatteetaten's description follows the page's language, so both are matched.
  const text = `${kravtype} ${beskrivelse}`.toLowerCase();
  if (/mva|merverdiavgift|value added tax|\bvat\b/.test(text)) return 'VATX';
  return 'TAXS';
}

/** Format remaining time until a cross-border FX quote expires. */
export function formatFxQuoteCountdown(
  expiresAtIso: string | null,
  nowMs: number = Date.now(),
): { expired: boolean; label: string } {
  if (!expiresAtIso) {
    return { expired: false, label: '' };
  }
  const targetMs = Date.parse(expiresAtIso);
  if (Number.isNaN(targetMs)) {
    return { expired: false, label: '' };
  }
  const diffSec = Math.floor((targetMs - nowMs) / 1000);
  if (diffSec <= 0) {
    return { expired: true, label: 'Valutakursen har utløpt' };
  }
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  if (mins > 0) {
    return { expired: false, label: `Kurs utløper om ${mins} min ${secs} sek` };
  }
  return { expired: false, label: `Kurs utløper om ${secs} sek` };
}

/**
 * Return the earliest valid `quote_expires_at` timestamp among non-failed
 * cross-border instructions, comparing numeric epoch milliseconds rather than
 * raw ISO strings (which break across mixed offsets or fractional seconds).
 */
export function earliestCrossBorderQuoteExpiry(
  instructions: readonly Pick<Psd2PaymentInstruction, 'kind' | 'status' | 'quote_expires_at'>[],
): string | null {
  let earliestIso: string | null = null;
  let earliestMs = Number.POSITIVE_INFINITY;
  for (const instr of instructions) {
    if (instr.status === 'Failed' || instr.kind !== 'cross_border' || !instr.quote_expires_at) {
      continue;
    }
    const ms = Date.parse(instr.quote_expires_at);
    if (Number.isNaN(ms)) continue;
    if (ms < earliestMs) {
      earliestMs = ms;
      earliestIso = instr.quote_expires_at;
    }
  }
  return earliestIso;
}

/**
 * Partition non-failed PSD2 instructions into ZTL-compatible BankID approval groups:
 * ZTL requires `kind === 'payroll'` to be approved separately from domestic/FX payments.
 */
export function groupApprovalBatches(
  instructions: readonly Psd2PaymentInstruction[],
): ApprovalBatchGroups {
  const payrollIds: number[] = [];
  const otherIds: number[] = [];
  let hasCrossBorder = false;
  for (const instr of instructions) {
    if (instr.status === 'Failed') continue;
    if (instr.kind === 'payroll') {
      payrollIds.push(instr.id);
    } else {
      otherIds.push(instr.id);
      if (instr.kind === 'cross_border') {
        hasCrossBorder = true;
      }
    }
  }
  return { payrollIds, otherIds, hasCrossBorder };
}

/** Validate a ZTL QR image payload before assigning to `<img src>`. */
export function safeQrImageSrc(qrImage: string | null | undefined): string | null {
  if (!qrImage) return null;
  const trimmed = qrImage.trim();
  if (!trimmed) return null;
  if (/^data:image\/(png|jpeg|jpg|webp);base64,[A-Za-z0-9+/=\s]+$/i.test(trimmed)) {
    return trimmed;
  }
  if (/^[A-Za-z0-9+/=\s]{40,}$/.test(trimmed)) {
    return `data:image/png;base64,${trimmed.replace(/\s+/g, '')}`;
  }
  return null;
}

/** Default plain payment message when sending a supplier invoice without KID/OCR. */
export function defaultSupplierFallbackMessage(invoiceNumber: string): string {
  const clean = (invoiceNumber || '').trim();
  if (!clean) return 'Faktura';
  if (clean.toLowerCase().startsWith('faktura')) return clean.slice(0, 140);
  return `Faktura ${clean}`.slice(0, 140);
}

/** Whether an API refusal came from a bank rejecting KID/OCR on the recipient account. */
export function isOcrNotSupportedError(err: unknown): boolean {
  return err instanceof ApiError && err.code === 'open_banking_ocr_not_supported';
}

export function normalizePositiveIds(ids: readonly number[], limit = 20): number[] {
  const seen = new Set<number>();
  const out: number[] = [];
  for (const raw of ids) {
    if (!Number.isInteger(raw) || raw <= 0 || seen.has(raw)) continue;
    seen.add(raw);
    out.push(raw);
    if (out.length >= limit) break;
  }
  return out;
}

export function formatApiError(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  return 'Noe gikk galt. Prøv igjen.';
}

export { createEl };

export function buildTargetHeading(target: Psd2PayTarget): { title: string; subtitle: string } {
  switch (target.kind) {
    case 'supplier_invoices':
      return {
        title:
          target.invoices.length === 1
            ? 'Betal leverandørfaktura i banken'
            : `Betal ${target.invoices.length} leverandørfakturaer i banken`,
        subtitle: 'Kontroller beløp og konto før betalingen opprettes for BankID-godkjenning.',
      };
    case 'payroll_run':
      return {
        title: `Utbetal lønn for ${target.period} via bank`,
        subtitle:
          'Nettolønn sendes som bankutbetaling. Eventuelt forskuddstrekk sendes som egen betaling til Skatteetaten.',
      };
    case 'mva_filing':
      return {
        title: `Betal MVA for ${target.periodLabel} i banken`,
        subtitle: 'Betaling opprettes med kontonummer og KID fra Skatteetaten.',
      };
    case 'tax_claim':
      return {
        title: 'Betal krav fra Skatteetaten i banken',
        subtitle: 'Kontroller kontonummer, KID og forfallsdato før du godkjenner med BankID.',
      };
  }
}

export function summarizeTargetForGate(
  target: Psd2PayTarget,
  feeStatus: Psd2FeeStatus | null | undefined,
): { amountDisplay: string; estimate: EstimatedPsd2Fee; breakdownNote: string | null } {
  const estimate = estimatePsd2TargetFee(target, feeStatus, true);
  if (target.kind === 'supplier_invoices') {
    const currencies = new Set(target.invoices.map((inv) => (inv.currency || 'NOK').toUpperCase()));
    const singleCcy = currencies.size === 1 ? [...currencies][0] : null;
    const amountDisplay = singleCcy
      ? formatMoneyWithCurrency(
          sumDecimalStrings(target.invoices.map((i) => i.amount)),
          singleCcy,
        )
      : `${target.invoices.length} fakturaer (flere valutaer)`;
    return {
      amountDisplay,
      estimate,
      breakdownNote: target.invoices.length > 1 ? estimate.summaryText : null,
    };
  }
  if (target.kind === 'payroll_run') {
    const hasTax = parseOre(target.totalForskuddstrekk) > 0n;
    const totalAmount = hasTax
      ? sumDecimalStrings([target.totalNet, target.totalForskuddstrekk])
      : target.totalNet;
    return {
      amountDisplay: formatMoneyWithCurrency(totalAmount),
      estimate,
      breakdownNote: estimate.summaryText,
    };
  }
  return {
    amountDisplay: formatMoneyWithCurrency(target.amount),
    estimate,
    breakdownNote: null,
  };
}
