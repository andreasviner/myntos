/**
 * Shared pure mapping and summary helpers for AI-proposed composite vouchers
 * (`suggested_lines` -> `POST .../cashflow/sammensatt` or composite Mottatt
 * booking) across `/kontantstrom/` and `/innkommende/`.
 */

import { normaliseAmount, parseDecimalToOreBigInt } from './amount';
import type {
  CompanyCatalogue,
  Direction,
  InvoiceSuggestion,
  SuggestedCompositeLine,
} from './api';
import { formatCompactBookingVat, formatSignedKroner } from './compact_card';
import { t, translateText } from './i18n';
import { netOf } from './lines';

export interface CompositeLineDraft {
  type_code: string;
  gross_amount: string;
  tax_code: string | null;
  account_number?: string | null;
  description?: string | null;
  dimension_value_ids?: number[];
}

export interface CompactCompositeLineView {
  typeCode: string;
  typeLabel: string;
  accountNumber: string;
  direction: Direction;
  grossAmount: string;
  taxCode: string;
  vatSummary: string;
  description: string | null;
}

export interface CompositeSummaryResult {
  lines: CompactCompositeLineView[];
  allComplete: boolean;
  netDirection: Direction | null;
  netAmount: string;
}

/** Whether an AI suggestion proposes one multi-line composite voucher (2+ lines). */
export function hasSuggestedCompositeLines(
  suggestion: Pick<InvoiceSuggestion, 'suggested_lines'> | null | undefined,
): boolean {
  return Array.isArray(suggestion?.suggested_lines) && suggestion.suggested_lines.length >= 2;
}

/**
 * Convert AI `suggested_lines` into editable composite form lines, resolving
 * omitted `tax_code` values to each category's catalogue `default_tax_code`
 * so codes such as `14` on `mva_innforsel` are shown explicitly instead of
 * falling back to an empty/zero select option.
 */
export function toCompositeLineValues(
  suggestedLines: readonly SuggestedCompositeLine[],
  catalogue: Pick<CompanyCatalogue, 'types' | 'tax_codes'>,
): CompositeLineDraft[] {
  const allowedTaxCodes = new Set(catalogue.tax_codes.map((code) => code.code));
  return suggestedLines.map((line) => {
    const typeCode = (line.type_code ?? '').trim();
    const chosen = catalogue.types.find((entry) => entry.code === typeCode);
    const rawTax = line.tax_code?.trim() ?? '';
    let resolvedTax: string | null = null;
    if (rawTax !== '' && (allowedTaxCodes.size === 0 || allowedTaxCodes.has(rawTax))) {
      resolvedTax = rawTax;
    } else if (chosen !== undefined && chosen.default_tax_code !== '') {
      resolvedTax = chosen.default_tax_code;
    }
    const rawAccount = line.account_number?.trim() ?? '';
    const rawDesc = line.description?.trim() ?? '';
    return {
      type_code: typeCode,
      gross_amount: (line.gross_amount ?? '').trim(),
      tax_code: resolvedTax,
      account_number: rawAccount !== '' ? rawAccount : null,
      description: rawDesc !== '' ? rawDesc : null,
    };
  });
}

/**
 * Summarize a list of composite draft lines for display in compact booking
 * confirmation cards, computing the exact integer-øre net bank movement.
 */
export function summarizeCompositeLines(
  draftLines: readonly CompositeLineDraft[],
  catalogue: Pick<CompanyCatalogue, 'types' | 'tax_codes'>,
  voucherDescription?: string | null,
): CompositeSummaryResult {
  const views: CompactCompositeLineView[] = [];
  let allComplete = draftLines.length >= 2;
  const netInputs: { amount: string; direction: Direction | null }[] = [];
  const baseDesc = (voucherDescription ?? '').trim().toLowerCase();

  for (const draft of draftLines) {
    const entry = catalogue.types.find((candidate) => candidate.code === draft.type_code);
    const normalisedAmount = normaliseAmount(draft.gross_amount);
    const amountOre = normalisedAmount !== null ? parseDecimalToOreBigInt(normalisedAmount) : null;
    const amountValid = amountOre !== null && amountOre > 0n;
    if (entry === undefined || !amountValid) {
      allComplete = false;
    }
    const direction: Direction = entry?.direction ?? 'ut';
    const taxCode = draft.tax_code?.trim() || entry?.default_tax_code || '0';
    const accountNumber = draft.account_number?.trim() || entry?.account_number || '';
    const lineDescRaw = draft.description?.trim() ?? '';
    const distinctDesc =
      lineDescRaw !== '' && lineDescRaw.toLowerCase() !== baseDesc ? lineDescRaw : null;

    netInputs.push({
      amount: normalisedAmount ?? draft.gross_amount,
      direction: entry?.direction ?? null,
    });

    views.push({
      typeCode: draft.type_code,
      typeLabel: entry ? translateText(entry.label) : draft.type_code || t('Ukjent kategori', 'Unknown category'),
      accountNumber,
      direction,
      grossAmount: normalisedAmount ?? draft.gross_amount,
      taxCode,
      vatSummary: formatCompactBookingVat({
        grossAmount: normalisedAmount ?? draft.gross_amount,
        taxCode,
        taxCodes: catalogue.tax_codes,
      }),
      description: distinctDesc,
    });
  }

  const net = netOf(netInputs);
  if (net.unreadable.length > 0 || net.direction === null) {
    allComplete = false;
  }

  return {
    lines: views,
    allComplete,
    netDirection: net.direction,
    netAmount: net.amount,
  };
}

/**
 * Render itemized composite lines into a `.compact-lines` list element inside
 * a compact booking confirmation card (using `textContent` only).
 */
export function renderCompactCompositeLines(
  listEl: HTMLUListElement,
  lines: readonly CompactCompositeLineView[],
): void {
  listEl.replaceChildren();
  for (const line of lines) {
    const li = document.createElement('li');
    li.className = 'compact-line';

    const main = document.createElement('div');
    main.className = 'compact-line__main';

    const desc = document.createElement('span');
    desc.className = 'compact-line__desc';
    desc.textContent =
      line.description !== null && line.description.toLowerCase() !== line.typeLabel.toLowerCase()
        ? `${line.typeLabel} · ${line.description}`
        : line.typeLabel;

    const meta = document.createElement('span');
    meta.className = 'compact-line__meta';
    const metaParts = [line.accountNumber, line.vatSummary].filter((part) => part !== '');
    meta.textContent = metaParts.join(' · ');

    main.append(desc, meta);

    const amount = document.createElement('span');
    amount.className = 'compact-row__value compact-row__value--num';
    amount.textContent = formatSignedKroner(line.grossAmount, line.direction);

    li.append(main, amount);
    listEl.append(li);
  }
}
