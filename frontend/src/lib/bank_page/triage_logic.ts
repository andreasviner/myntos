import type { BankAccount, BankLine, InternalTransferSuggestion } from '../api';

export type BankTriageFilter = 'alle' | 'klar' | 'overforinger' | 'gebyr' | 'bilag';

export interface TriageSummary {
  total: number;
  readyCount: number;
  transferLineCount: number;
  transferPairs: InternalTransferSuggestion[];
  smartLines: BankLine[];
  smartGroupedVoucherCount: number;
  smartTotalOre: number;
  needsReviewLines: BankLine[];
}

export interface SmartReviewGroup {
  key: string;
  bank_account_id: number;
  booking_date: string;
  type_code: string;
  type_label: string;
  tax_code: string;
  direction: 'inn' | 'ut';
  lines: BankLine[];
  totalOre: number;
}

export interface SmartSelectionSummary {
  selectedLines: BankLine[];
  voucherCount: number;
  totalOre: number;
}

export function transferPairKey(pair: InternalTransferSuggestion): string {
  return `${pair.from_line_id}:${pair.to_line_id}`;
}

export function smartGroupKey(line: BankLine): string {
  const smart = line.smart_suggestion;
  return `${line.bank_account_id}:${line.booking_date}:${smart?.type_code ?? ''}:${smart?.tax_code ?? ''}:${line.direction}`;
}

function isMatchedLine(line: BankLine): boolean {
  return (
    line.voucher_id !== null ||
    line.matched_vouchers.length > 0 ||
    line.match_kind === 'overforing' ||
    line.match_kind === 'splittet_bilag'
  );
}

/** True when an unmatched line can be reconciled in one click without hunting for a receipt. */
export function isOneClickReadyLine(line: BankLine): boolean {
  if (isMatchedLine(line)) return false;
  if (line.internal_transfer_suggestion) return true;
  if (line.smart_suggestion) return true;
  if (line.rule_suggestion !== null) return true;
  if (line.psd2_payment?.can_book) return true;
  if (
    line.direction === 'inn' &&
    line.invoice !== null &&
    (line.invoice.payment_state === 'ubetalt' || line.invoice.payment_state === 'delvis_betalt')
  ) {
    return true;
  }
  if (line.suggestions.some((s) => s.confidence === 'sterk')) return true;
  if (line.supplier_invoice_suggestions.some((s) => s.confidence === 'sterk')) return true;
  if (line.incoming_ehf_suggestions.some((s) => s.confidence === 'sterk')) return true;
  if (line.incoming_mail_suggestions.some((s) => s.confidence === 'sterk')) return true;
  return false;
}

/** True when a line has no strong deterministic suggestion and benefits from KI triage. */
export function isNeedsReviewLine(line: BankLine): boolean {
  if (isMatchedLine(line)) return false;
  return !isOneClickReadyLine(line);
}

function toOre(amount: string): number {
  const cleaned = amount.trim().replace(/\s+/g, '').replace(',', '.');
  const [wholeRaw, fracRaw = ''] = cleaned.split('.');
  const sign = wholeRaw.startsWith('-') ? -1 : 1;
  const whole = Number.parseInt(wholeRaw.replace(/^-/, '') || '0', 10);
  const frac = Number.parseInt(fracRaw.padEnd(2, '0').slice(0, 2), 10);
  if (Number.isNaN(whole) || Number.isNaN(frac)) return 0;
  return sign * (whole * 100 + frac);
}

export function formatOreAsDecimal(ore: number): string {
  const abs = Math.abs(Math.round(ore));
  const whole = Math.floor(abs / 100);
  const cents = String(abs % 100).padStart(2, '0');
  return `${ore < 0 ? '-' : ''}${whole}.${cents}`;
}

/**
 * Compute unique transfer pairs, smart-fee voucher groupings, and filter counts
 * across the currently loaded unmatched bank lines.
 */
export function summarizeTriageLines(lines: readonly BankLine[]): TriageSummary {
  const unmatched = lines.filter((ln) => !isMatchedLine(ln));
  const seenPairs = new Set<string>();
  const transferPairs: InternalTransferSuggestion[] = [];
  const smartLines: BankLine[] = [];
  const smartGroups = new Set<string>();
  const needsReviewLines: BankLine[] = [];
  let readyCount = 0;
  let transferLineCount = 0;
  let smartTotalOre = 0;

  for (const line of unmatched) {
    if (isOneClickReadyLine(line)) {
      readyCount += 1;
    } else {
      needsReviewLines.push(line);
    }
    const transfer = line.internal_transfer_suggestion ?? null;
    if (transfer !== null) {
      transferLineCount += 1;
      const key = transferPairKey(transfer);
      if (!seenPairs.has(key)) {
        seenPairs.add(key);
        transferPairs.push(transfer);
      }
    }
    const smart = line.smart_suggestion ?? null;
    if (smart !== null) {
      smartLines.push(line);
      smartGroups.add(smartGroupKey(line));
      const lineOre = toOre(line.amount);
      smartTotalOre += line.direction === 'ut' ? -lineOre : lineOre;
    }
  }

  return {
    total: unmatched.length,
    readyCount,
    transferLineCount,
    transferPairs,
    smartLines,
    smartGroupedVoucherCount: smartGroups.size,
    smartTotalOre,
    needsReviewLines,
  };
}

/** Filter lines according to the active triage chip when viewing unmatched lines. */
export function filterLinesForTriage(
  lines: readonly BankLine[],
  mode: BankTriageFilter,
): BankLine[] {
  switch (mode) {
    case 'alle':
      return [...lines];
    case 'klar':
      return lines.filter(isOneClickReadyLine);
    case 'overforinger':
      return lines.filter((ln) => !isMatchedLine(ln) && Boolean(ln.internal_transfer_suggestion));
    case 'gebyr':
      return lines.filter((ln) => !isMatchedLine(ln) && Boolean(ln.smart_suggestion));
    case 'bilag':
      return lines.filter(isNeedsReviewLine);
  }
}

/** Short scannable badge label for one of the company's bank accounts when 2+ accounts exist. */
export function compactBankAccountLabel(account: BankAccount): string {
  const digits = account.account.replace(/\D+/g, '');
  const tail = digits.length >= 4 ? `···${digits.slice(-4)}` : account.account;
  const label = (account.label ?? '').trim();
  if (label) {
    return label.length > 22 ? `${label.slice(0, 21)}…` : label;
  }
  return tail;
}

/**
 * Group smart fee/interest lines using the exact same voucher-grouping key as the backend
 * (bank account + booking date + category + VAT code + direction) for previewing before posting.
 */
export function groupSmartLinesForReview(lines: readonly BankLine[]): SmartReviewGroup[] {
  const byKey = new Map<string, SmartReviewGroup>();
  for (const line of lines) {
    const smart = line.smart_suggestion;
    if (!smart) continue;
    const key = smartGroupKey(line);
    const signedOre = (line.direction === 'ut' ? -1 : 1) * toOre(line.amount);
    const existing = byKey.get(key);
    if (existing) {
      existing.lines.push(line);
      existing.totalOre += signedOre;
    } else {
      byKey.set(key, {
        key,
        bank_account_id: line.bank_account_id,
        booking_date: line.booking_date,
        type_code: smart.type_code,
        type_label: smart.type_label,
        tax_code: smart.tax_code,
        direction: line.direction,
        lines: [line],
        totalOre: signedOre,
      });
    }
  }
  return [...byKey.values()].sort((a, b) => b.booking_date.localeCompare(a.booking_date));
}

/** Recalculate exact selected line count, total øre, and grouped voucher count as checkboxes change. */
export function summarizeSelectedSmartLines(
  lines: readonly BankLine[],
  excludedIds: ReadonlySet<number>,
): SmartSelectionSummary {
  const selectedLines: BankLine[] = [];
  const groups = new Set<string>();
  let totalOre = 0;
  for (const line of lines) {
    if (excludedIds.has(line.id) || !line.smart_suggestion) continue;
    selectedLines.push(line);
    groups.add(smartGroupKey(line));
    const ore = toOre(line.amount);
    totalOre += line.direction === 'ut' ? -ore : ore;
  }
  return {
    selectedLines,
    voucherCount: groups.size,
    totalOre,
  };
}

/** Compact display label for an account pair inside transfer descriptions. */
export function shortTransferAccountName(
  label: string | null | undefined,
  accountNumber: string,
): string {
  const cleaned = (label ?? '').trim();
  if (cleaned) return cleaned;
  const digits = accountNumber.replace(/\D+/g, '');
  return digits.length >= 4 ? `···${digits.slice(-4)}` : accountNumber;
}
