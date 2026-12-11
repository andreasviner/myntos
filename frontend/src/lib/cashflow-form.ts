/**
 * Pure UI helpers for the payment registration form on `/kontantstrom/`.
 *
 * Kept out of the `.astro` script so Vitest can assert the exact labels and
 * post-registration confirmation text that stop an outgoing payment from being
 * mistaken for income (or a finished posting from looking like a blank reset).
 */

import type { CashFlowEntry, CashFlowType, Direction, InvoiceSuggestion } from './api';
import { kroner } from './format';

/**
 * The submit button's idle label.
 *
 * Mirrors the two buttons on the overview: «Registrer inntekt» when money is
 * coming in, «Registrer betaling» when money is going out (or before a
 * direction is chosen). A person who uploaded a supplier bill and sees
 * «Registrer inntekt» at the bottom immediately notices the direction flipped,
 * instead of clicking «Registrer betaling» and filing a cost as revenue.
 */
export function submitLabel(direction: Direction | null, editing: boolean): string {
  if (editing) return 'Lagre endringer';
  return direction === 'inn' ? 'Registrer inntekt' : 'Registrer betaling';
}

/** What the submit button says while the posting request is in flight. */
export function submittingLabel(direction: Direction | null, editing: boolean): string {
  if (editing) return 'Lagrer endringene …';
  return direction === 'inn' ? 'Fører inntekten …' : 'Fører betalingen …';
}

export interface PostedReceipt {
  /** Short headline naming what happened and the voucher number. */
  title: string;
  /** Key facts of the posted voucher: amount, direction, category, description, files. */
  meta: string;
}

/**
 * Build the confirmation shown right after a payment or income is posted.
 *
 * Repeating the direction («ut» / «inn»), amount, category and file count lets
 * the user verify at a glance that the entry landed on the right side of the
 * books with its bilag attached — instead of staring at a freshly cleared form
 * and wondering whether the press went through.
 */
export function postedReceipt(
  entry: Pick<CashFlowEntry, 'voucher_no' | 'direction' | 'gross_amount' | 'type_label' | 'description'>,
  options: {
    editedVoucherNo?: string | null;
    uploadedCount?: number;
  } = {},
): PostedReceipt {
  const editedVoucherNo = options.editedVoucherNo ?? null;
  const uploadedCount = options.uploadedCount ?? 0;

  const title =
    editedVoucherNo !== null
      ? `Bilag ${editedVoucherNo} er rettet · Nytt bilag ${entry.voucher_no}`
      : entry.direction === 'inn'
        ? `Inntekt registrert · Bilag ${entry.voucher_no}`
        : `Betaling registrert · Bilag ${entry.voucher_no}`;

  const parts: string[] = [
    `${kroner(entry.gross_amount)} ${entry.direction === 'inn' ? 'inn' : 'ut'}`,
  ];
  if (entry.type_label) parts.push(entry.type_label);
  if (entry.description) parts.push(entry.description);
  if (uploadedCount === 1) parts.push('1 bilagsfil lagret');
  else if (uploadedCount > 1) parts.push(`${uploadedCount} bilagsfiler lagret`);

  return { title, meta: parts.join(' · ') };
}

/**
 * Categories that can legitimately be posted without a separate supplier
 * invoice or store receipt (mirrors `NO_DOCUMENT_ALLOWED_TYPES` in the
 * backend ledger catalogue). Used as a fallback when a catalogue entry does
 * not carry `requires_bilag` yet.
 */
export const NO_DOCUMENT_ALLOWED_TYPES = new Set([
  'egenkapitalinnskudd',
  'privatuttak',
  'bankgebyr',
  'renteinntekt',
  'rentekostnad',
  'valutagevinst',
  'valutatap',
  'laneopptak',
  'avdrag_lan',
  'mva_oppgjor',
  'mva_tilgode',
  'forskuddstrekk',
  'arbeidsgiveravgift',
  'lonn',
]);

export const DEFAULT_MISSING_BILAG_MESSAGE =
  'Etter bokføringsloven krever kjøp, utgifter og salg dokumentasjon (kvittering eller faktura). Legg ved bilaget før du bokfører.';

export interface MissingBilagInput {
  /** Total attached files (newly selected files + existing attachments on edit). */
  fileCount: number;
  /** Selected category code(s): single type_code or every line's type_code on a split entry. */
  typeCodes: string[];
  /** Company catalogue entries carrying the server's `requires_bilag` flag. */
  catalogueTypes: Pick<CashFlowType, 'code' | 'requires_bilag'>[];
  /** Latest AI suggestion for this draft, if any. */
  suggestion: Pick<InvoiceSuggestion, 'bilag_required' | 'bilag_warning'> | null;
}

export interface MissingBilagCheck {
  required: boolean;
  message: string | null;
}

/**
 * Decide whether posting right now lacks legally required documentation.
 *
 * Returns `required: false` as soon as at least one file is attached (or kept
 * from the edited voucher). With zero files, flags the entry if either the AI
 * flagged `bilag_required` or any selected category requires a bilag.
 */
export function missingBilagWarning(input: MissingBilagInput): MissingBilagCheck {
  if (input.fileCount > 0) {
    return { required: false, message: null };
  }

  const aiFlagged = Boolean(input.suggestion?.bilag_required || input.suggestion?.bilag_warning);
  const byCode = new Map(input.catalogueTypes.map((item) => [item.code, item]));
  const categoryNeedsBilag = input.typeCodes.some((code) => {
    if (!code) return false;
    const entry = byCode.get(code);
    if (entry?.requires_bilag !== undefined) return entry.requires_bilag;
    return !NO_DOCUMENT_ALLOWED_TYPES.has(code);
  });

  if (!aiFlagged && !categoryNeedsBilag) {
    return { required: false, message: null };
  }

  return {
    required: true,
    message: input.suggestion?.bilag_warning?.trim() || DEFAULT_MISSING_BILAG_MESSAGE,
  };
}
