/**
 * Pure UI helpers for the payment registration form on `/kontantstrom/`.
 *
 * Kept out of the `.astro` script so Vitest can assert the exact labels and
 * post-registration confirmation text that stop an outgoing payment from being
 * mistaken for income (or a finished posting from looking like a blank reset).
 */

import type { CashFlowEntry, Direction } from './api';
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
