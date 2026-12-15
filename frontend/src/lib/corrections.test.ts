import { describe, expect, it } from 'vitest';

import type { CashFlowEntry } from './api';
import {
  buildTaxCodeEditPayload,
  foldCorrections,
  foldNote,
  hasDocument,
  isBulkVatEditable,
  paymentMethodOf,
  resolveEditableEntry,
  terminDateRange,
  vouchersIn,
} from './corrections';

function entry(overrides: Partial<CashFlowEntry> & { id: number }): CashFlowEntry {
  return {
    ...overrides,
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

describe('bulk VAT editing, deep-link resolution, and termin date ranges', () => {
  it('identifies editable cashflow entries and maps payment accounts accurately', () => {
    const normal = entry({ id: 1, type_code: 'datakostnad', payment_account: '2385' });
    const invoice = entry({ id: 2, type_code: 'innbetaling_faktura' });
    const split = entry({ id: 3, type_code: 'sammensatt' });
    const reversed = entry({ id: 4, type_code: 'datakostnad', reversed_by_id: 5 });
    const reversal = entry({ id: 5, type_code: 'datakostnad', is_reversal: true });

    expect(isBulkVatEditable(normal)).toBe(true);
    expect(isBulkVatEditable(invoice)).toBe(false);
    expect(isBulkVatEditable(split)).toBe(false);
    expect(isBulkVatEditable(reversed)).toBe(false);
    expect(isBulkVatEditable(reversal)).toBe(false);

    expect(paymentMethodOf('1920')).toBe('bank');
    expect(paymentMethodOf('2385')).toBe('kredittkort');
    expect(paymentMethodOf('1900')).toBe('kontant');
  });

  it('follows folded correction chains to the live entry and builds a full PUT payload', () => {
    const v1 = entry({ id: 10, reversed_by_id: 11, type_code: 'datakostnad' });
    const rev1 = entry({ id: 11, is_reversal: true, type_code: 'datakostnad' });
    const v2 = entry({
      id: 12,
      corrects_id: 10,
      type_code: 'datakostnad',
      occurred_on: '2026-03-31',
      gross_amount: '220.47',
      description: 'Google Workspace',
      tax_code: '0',
      payment_account: '2385',
      party_id: 7,
      account_number: '6810',
      dimension_value_ids: [4],
    });
    const pureRevOrig = entry({ id: 20, reversed_by_id: 21, type_code: 'varekjop' });
    const pureRev = entry({ id: 21, is_reversal: true, type_code: 'varekjop' });

    const rows = foldCorrections([v2, rev1, v1, pureRev, pureRevOrig]);
    expect(resolveEditableEntry(rows, 10)?.id).toBe(12);
    expect(resolveEditableEntry(rows, 12)?.id).toBe(12);
    expect(resolveEditableEntry(rows, 20)).toBeNull();
    expect(resolveEditableEntry(rows, 999)).toBeNull();

    expect(buildTaxCodeEditPayload(v2, '86')).toEqual({
      type_code: 'datakostnad',
      occurred_on: '2026-03-31',
      gross_amount: '220.47',
      description: 'Google Workspace',
      tax_code: '86',
      payment_method: 'kredittkort',
      party_id: 7,
      account_number: '6810',
      dimension_value_ids: [4],
    });
  });

  it('computes bi-monthly Norwegian VAT termin date ranges including leap years', () => {
    expect(terminDateRange(2026, 1)).toEqual({ fra: '2026-01-01', til: '2026-02-28' });
    expect(terminDateRange(2024, 1)).toEqual({ fra: '2024-01-01', til: '2024-02-29' });
    expect(terminDateRange(2026, 2)).toEqual({ fra: '2026-03-01', til: '2026-04-30' });
    expect(terminDateRange(2026, 6)).toEqual({ fra: '2026-11-01', til: '2026-12-31' });
    expect(terminDateRange(2026, 0)).toBeNull();
    expect(terminDateRange(2026, 7)).toBeNull();
  });
});
