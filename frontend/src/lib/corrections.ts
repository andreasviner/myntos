/**
 * Reading a register back as events rather than as vouchers.
 *
 * Correcting a posted entry leaves three vouchers where one payment happened:
 * the original, the reversal that cancels it, and the replacement. Reversing an
 * entry outright leaves two. All of them stay in the ledger permanently, which
 * is bokføringsloven working as intended, but a register that lists them side
 * by side makes one purchase look like three, and shows the reversal of a
 * purchase as money coming in.
 *
 * So the listing folds them: one row per event, with the vouchers it consumed
 * kept underneath and one click away. Nothing is hidden from the record and
 * nothing is posted differently. It is only the table that stops counting the
 * same payment three times.
 *
 * The links come from the database, never from matching dates and amounts.
 * ``corrects_id`` runs from a replacement to what it replaced, and
 * ``reversed_by_id`` from an entry to the voucher that undid it. A guess from
 * dates and sums would eventually fold two genuine payments to the same
 * supplier on the same day into a correction that never happened, and then the
 * register would be lying about the books rather than merely cluttered.
 */

import {
  COMPOSITE_TYPE,
  INVOICE_PAYMENT_TYPE,
  type CashFlowEntry,
  type CashFlowPaymentMethod,
} from './api';
import { t } from './i18n';

/** One line in the register, and the vouchers folded underneath it. */
export interface RegisterRow {
  /** The entry that stands: the correction, or the entry that was reversed. */
  lead: CashFlowEntry;
  /** What it consumed, newest first. Empty for an ordinary payment. */
  history: CashFlowEntry[];
}

/**
 * Group a register listing into one row per event.
 *
 * Order is preserved: a row appears where its lead appeared. A correction is
 * newer than what it replaced, so folding lifts the whole group to the top of
 * the list and leaves nothing behind further down.
 *
 * Only vouchers present in ``entries`` are folded. A listing cut off at 200
 * rows can hold a reversal whose original fell outside it, and that reversal
 * stays as its own line rather than vanishing into a group that is not shown.
 */
export function foldCorrections(entries: CashFlowEntry[]): RegisterRow[] {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const history = new Map<number, CashFlowEntry[]>();
  const folded = new Set<number>();

  const reversalOf = (entry: CashFlowEntry): CashFlowEntry | undefined =>
    entry.reversed_by_id === null ? undefined : byId.get(entry.reversed_by_id);

  // 1. Corrections, following corrects_id back through however many rounds of
  //    editing there have been. Each step takes the entry that was replaced
  //    and the reversal that cancelled it.
  for (const entry of entries) {
    if (entry.corrects_id === null) continue;
    const trail: CashFlowEntry[] = [];
    // Not paranoia alone: a link that pointed in a circle would otherwise hang
    // the tab, and a loop that cannot stop is worse than a row without history.
    const seen = new Set<number>([entry.id]);
    let at = byId.get(entry.corrects_id);
    while (at !== undefined && !seen.has(at.id)) {
      seen.add(at.id);
      trail.push(at);
      const undo = reversalOf(at);
      if (undo !== undefined && !seen.has(undo.id)) {
        seen.add(undo.id);
        trail.push(undo);
      }
      at = at.corrects_id === null ? undefined : byId.get(at.corrects_id);
    }
    if (trail.length === 0) continue;
    history.set(entry.id, trail);
    for (const older of trail) folded.add(older.id);
  }

  // 2. Reversals no correction accounted for. Two cases reach here and both
  //    want the same thing: a payment reversed outright because it should
  //    never have been recorded, and an edit made before the correction link
  //    existed, whose replacement therefore has nothing pointing back. Either
  //    way the entry and its reversal are one event and cancel to nothing.
  for (const entry of entries) {
    if (folded.has(entry.id)) continue;
    const undo = reversalOf(entry);
    if (undo === undefined || folded.has(undo.id)) continue;
    history.set(entry.id, [undo, ...(history.get(entry.id) ?? [])]);
    folded.add(undo.id);
  }

  const rows: RegisterRow[] = [];
  for (const entry of entries) {
    if (folded.has(entry.id)) continue;
    rows.push({ lead: entry, history: history.get(entry.id) ?? [] });
  }
  return rows;
}

/** Every voucher a row stands for, the visible one included. */
export function vouchersIn(row: RegisterRow): CashFlowEntry[] {
  return [row.lead, ...row.history];
}

/**
 * Whether the payment a row stands for is documented.
 *
 * The bilag may hang off any voucher in the group, and after an edit it
 * usually hangs off the one that was reversed: the archive is append-only, so
 * correcting an entry cannot move the PDF onto the replacement. It documents
 * the purchase either way, and the group is what the purchase is.
 */
export function hasDocument(row: RegisterRow): boolean {
  return vouchersIn(row).some((entry) => entry.attachments.length > 0);
}

/**
 * The sentence under a folded row, or null when there is nothing to explain.
 *
 * Two different things get folded and they do not mean the same thing. A
 * correction leaves a payment that stands; a bare reversal leaves one that
 * does not, and saying so is the difference between a row you can trust and a
 * row you have to open to understand.
 */
export function foldNote(row: RegisterRow): string | null {
  if (row.history.length === 0) return null;
  const reversal = row.history.find((entry) => entry.is_reversal);
  if (row.lead.reversed_by_id !== null) {
    return reversal === undefined
      ? t('Motpostert. Går i null.', 'Reversed. Nets to zero.')
      : t(
          `Motpostert av bilag ${reversal.voucher_no}. Går i null.`,
          `Reversed by voucher ${reversal.voucher_no}. Nets to zero.`,
        );
  }
  // "Bilag" is the same in the singular and the plural, so no count agreement.
  // The triangle already says there is something to open, so the sentence only
  // has to say what happened and how much of it there is.
  return t(
    `Rettet. ${row.history.length} eldre bilag.`,
    `Edited. ${row.history.length} prior ${row.history.length === 1 ? 'voucher' : 'vouchers'}.`,
  );
}

/** Whether an entry can be batch-updated to a new VAT code via `PUT /cashflow/{id}`. */
export function isBulkVatEditable(entry: CashFlowEntry): boolean {
  return (
    entry.reversed_by_id === null &&
    !entry.is_reversal &&
    entry.type_code !== null &&
    entry.type_code !== INVOICE_PAYMENT_TYPE &&
    entry.type_code !== COMPOSITE_TYPE
  );
}

/**
 * Find the live, editable entry for `voucherId` across folded rows.
 *
 * If `voucherId` is an older voucher that was already corrected, follows the
 * folded group to its current live `lead` so deep links from `/bilag/` always
 * open the active version. Returns null when the voucher is missing or purely
 * reversed.
 */
export function resolveEditableEntry(
  rows: readonly RegisterRow[],
  voucherId: number,
): CashFlowEntry | null {
  for (const row of rows) {
    if (vouchersIn(row).some((item) => item.id === voucherId)) {
      if (row.lead.reversed_by_id !== null || row.lead.is_reversal) return null;
      return row.lead;
    }
  }
  return null;
}

/** Map a cash-flow payment account (`1920`, `2385`, `1900`) back to its API payment method. */
export function paymentMethodOf(accountNumber: string): CashFlowPaymentMethod {
  if (accountNumber === '1900') return 'kontant';
  if (accountNumber === '2385') return 'kredittkort';
  return 'bank';
}

/**
 * Build the complete `PUT /cashflow/{id}` replacement payload that changes only
 * `tax_code`, keeping every other posted field (including dimensions and custom
 * accounts) intact.
 */
export function buildTaxCodeEditPayload(
  entry: CashFlowEntry,
  taxCode: string,
): {
  type_code: string;
  occurred_on: string;
  gross_amount: string;
  description: string;
  tax_code: string;
  payment_method: CashFlowPaymentMethod;
  party_id: number | null;
  account_number: string;
  dimension_value_ids: number[];
} {
  if (entry.type_code === null) {
    throw new Error('Cannot build VAT edit payload for an entry without type_code');
  }
  return {
    type_code: entry.type_code,
    occurred_on: entry.occurred_on,
    gross_amount: entry.gross_amount,
    description: entry.description,
    tax_code: taxCode,
    payment_method: paymentMethodOf(entry.payment_account),
    party_id: entry.party_id,
    account_number: entry.account_number,
    dimension_value_ids: [...entry.dimension_value_ids],
  };
}

/**
 * Date range (`fra`, `til`) for a standard bi-monthly Norwegian VAT term (1–6)
 * in `year`, handling leap years cleanly. Returns null for out-of-range inputs.
 */
export function terminDateRange(
  year: number,
  termin: number,
): { fra: string; til: string } | null {
  if (!Number.isInteger(year) || year < 2000 || year > 2100) return null;
  if (!Number.isInteger(termin) || termin < 1 || termin > 6) return null;
  const startMonth = (termin - 1) * 2 + 1;
  const endMonth = startMonth + 1;
  const lastDay = new Date(Date.UTC(year, endMonth, 0)).getUTCDate();
  const mmStart = String(startMonth).padStart(2, '0');
  const mmEnd = String(endMonth).padStart(2, '0');
  const ddEnd = String(lastDay).padStart(2, '0');
  return {
    fra: `${year}-${mmStart}-01`,
    til: `${year}-${mmEnd}-${ddEnd}`,
  };
}
