/** Which of the things worth a look are shown before «Vis alle». */

import type { AnalysisAttention } from './api';
import { t } from './i18n';

export interface Shown {
  item: AnalysisAttention;
  /** How many more of the same kind «Vis alle» holds. */
  alike: number;
}

/**
 * The first of each kind, in the order given. Twenty vouchers without a receipt
 * are one thing to know, and must not hide a purchase booked twice. Documents
 * are not grouped: each has something of its own to settle.
 */
export function shortList(items: AnalysisAttention[], top: number): Shown[] {
  const kinds = new Map<string, Shown>();
  for (const item of items) {
    const kind = item.type === 'kontroll' ? item.kode : item.emne;
    const first = kinds.get(kind);
    if (first === undefined) kinds.set(kind, { item, alike: 0 });
    else first.alike += 1;
  }
  return [...kinds.values()].slice(0, top);
}

export function alikeText(alike: number): string {
  return t(`Det er ${alike} til av samme slag.`, `There ${alike === 1 ? 'is' : 'are'} ${alike} more of the same kind.`);
}
