import { describe, expect, it } from 'vitest';

import type { CashFlowEntry } from './api';
import { foldCorrections, foldNote, hasDocument, vouchersIn } from './corrections';

function entry(overrides: Partial<CashFlowEntry> & { id: number }): CashFlowEntry {
  return {
    id: overrides.id,
    voucher_no: overrides.voucher_no ?? `B-${overrides.id}`,
    corrects_id: overrides.corrects_id ?? null,
    reversed_by_id: overrides.reversed_by_id ?? null,
    is_reversal: overrides.is_reversal ?? false,
    attachments: overrides.attachments ?? [],
  } as unknown as CashFlowEntry;
}

describe('corrections register folding', () => {
  it('leaves ordinary entries unfolded with null foldNote', () => {
    const a = entry({ id: 1 });
    const rows = foldCorrections([a]);
    expect(rows).toHaveLength(1);
    expect(rows[0].lead.id).toBe(1);
    expect(rows[0].history).toEqual([]);
    expect(foldNote(rows[0])).toBeNull();
    expect(vouchersIn(rows[0]).map((e) => e.id)).toEqual([1]);
    expect(hasDocument(rows[0])).toBe(false);
  });

  it('folds a bare reversal underneath its original entry', () => {
    const orig = entry({ id: 10, voucher_no: 'B-10', reversed_by_id: 11 });
    const rev = entry({ id: 11, voucher_no: 'B-11', is_reversal: true });
    const rows = foldCorrections([rev, orig]);
    expect(rows).toHaveLength(1);
    expect(rows[0].lead.id).toBe(10);
    expect(rows[0].history.map((e) => e.id)).toEqual([11]);
    expect(foldNote(rows[0])).toBe('Motpostert av bilag B-11. Går i null.');
  });

  it('folds multi-round corrections and inherits attachments across folded vouchers', () => {
    const v1 = entry({
      id: 1,
      reversed_by_id: 2,
      attachments: [{ id: 99 } as CashFlowEntry['attachments'][number]],
    });
    const rev1 = entry({ id: 2, is_reversal: true });
    const v2 = entry({ id: 3, corrects_id: 1, reversed_by_id: 4 });
    const rev2 = entry({ id: 4, is_reversal: true });
    const v3 = entry({ id: 5, corrects_id: 3 });

    const rows = foldCorrections([v3, rev2, v2, rev1, v1]);
    expect(rows).toHaveLength(1);
    expect(rows[0].lead.id).toBe(5);
    expect(rows[0].history.map((e) => e.id)).toEqual([3, 4, 1, 2]);
    expect(hasDocument(rows[0])).toBe(true);
    expect(foldNote(rows[0])).toBe('Rettet. 4 eldre bilag.');
  });

  it('terminates safely on circular corrects_id pointers', () => {
    const a = entry({ id: 1, corrects_id: 2 });
    const b = entry({ id: 2, corrects_id: 1 });
    const rows = foldCorrections([a, b]);
    expect(Array.isArray(rows)).toBe(true);
  });
});
