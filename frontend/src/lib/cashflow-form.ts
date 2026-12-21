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
 * The active direction represented by the form page right now.
 *
 * The form headline reads «Registrer en inntekt» when `inn` is active and
 * «Registrer en utgift» otherwise, so every AI autofill request sends this
 * active side as `retning`. That guarantees the model can never silently flip
 * the page from utgift to inntekt (or vice versa) without showing the human
 * confirmation prompt first.
 */
export function activeFormDirection(direction: Direction | null): Direction {
  return direction ?? 'ut';
}

/**
 * The form card's heading above the upload box.
 *
 * Mirrors the direction so arriving via «Registrer inntekt» (`?retning=inn`)
 * or selecting «Penger inn» reads «Registrer en inntekt», while «Penger ut»
 * and the default read «Registrer en utgift». While editing an existing
 * voucher, the heading always names that voucher.
 */
export function formTitleLabel(
  direction: Direction | null,
  editingVoucherNo: string | null = null,
): string {
  if (editingVoucherNo !== null) return `Rediger bilag ${editingVoucherNo}`;
  return direction === 'inn' ? 'Registrer en inntekt' : 'Registrer en utgift';
}

/**
 * The description textarea's placeholder, matching the form heading's direction.
 */
export function descriptionPlaceholder(direction: Direction | null): string {
  return direction === 'inn' ? 'Hva gjaldt inntekten?' : 'Hva gjaldt utgiften?';
}

/**
 * The KI button inside the description box.
 *
 * Reads «Fyll ut med KI» before the form has values, and switches to
 * «Oppdater» once a receipt, description, edit, or manual entry has already
 * populated the form so re-running KI clearly updates what is there.
 */
export function aiFillLabel(alreadyFilled: boolean): string {
  return alreadyFilled ? 'Oppdater' : 'Fyll ut med KI';
}

/**
 * Prompt shown in the collapsed direction-confirmation box when the model's
 * direction pre-check disagrees with what the user clicked on the website, or
 * explicitly reports that it is unsure whether the entry is income or an expense.
 */
export function directionMismatchMessage(
  detected: Direction | null,
  _requested: Direction | null = null,
): string {
  if (detected === null) {
    return 'KI er usikker på om dette er en inntekt eller en utgift. Hva vil du registrere det som?';
  }
  return detected === 'ut'
    ? 'Dette ser ut som en utgift (penger ut), ikke en inntekt. Hva vil du registrere det som?'
    : 'Dette ser ut som en inntekt (penger inn), ikke en utgift. Hva vil du registrere det som?';
}

/**
 * The submit button's idle label.
 *
 * Mirrors the two buttons on the overview: «Registrer inntekt» when money is
 * coming in, «Registrer utgift» when money is going out (or before a direction
 * is chosen). A person who uploaded a supplier bill and sees «Registrer
 * inntekt» at the bottom immediately notices the direction flipped, instead of
 * clicking «Registrer utgift» and filing a cost as revenue.
 */
export function submitLabel(direction: Direction | null, editing: boolean): string {
  if (editing) return 'Lagre endringer';
  return direction === 'inn' ? 'Registrer inntekt' : 'Registrer utgift';
}

/** What the submit button says while the posting request is in flight. */
export function submittingLabel(direction: Direction | null, editing: boolean): string {
  if (editing) return 'Lagrer endringene …';
  return direction === 'inn' ? 'Fører inntekten …' : 'Fører utgiften …';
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
 * books with its bilag attached, instead of staring at a freshly cleared form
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
        : `Utgift registrert · Bilag ${entry.voucher_no}`;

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
  'kredittkort_oppgjor',
  'kundefordring_oppgjor',
  'leverandorgjeld_oppgjor',
  'mva_oppgjor',
  'mva_tilgode',
  'lonn_utbetaling',
  'forskuddstrekk',
  'arbeidsgiveravgift',
  'arbeidsgiveravgift_oppgjor',
  'forskuddsskatt',
  'skatt_oppgjor',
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
