import { describe, expect, it } from 'vitest';
import type { StockCount } from './api_erp';
import { countDetails, countSummary, valuationLabel } from './lager_varetelling';

const count: StockCount = {
  id: 1,
  company_id: 1,
  warehouse_id: 2,
  warehouse_name: 'Hovedlager',
  counted_on: '2026-12-31',
  reference: 'Årstelling',
  counted_by: 'Kari Nordmann',
  created_at: '2026-12-31T12:00:00Z',
  lines: [
    {
      product_id: 1,
      product_number: '100',
      product_name: 'Kopp',
      unit: 'stk',
      book_qty: '10.000',
      counted_qty: '10',
      unit_cost: '50.00',
      counted_value_nok: '500.00',
      valuation: 'vektet_snitt',
    },
  ],
  book_value_nok: '500.00',
  counted_value_nok: '500.00',
  voucher_id: null,
  voucher_no: null,
  reversed: false,
};

describe('a saved count', () => {
  it('says when everything matched, and when it was reversed', () => {
    expect(countSummary(count)).toContain('Hovedlager · 1 vare');
    expect(countSummary(count)).toContain('alt stemte');
    const reversed = { ...count, reversed: true, voucher_no: '3' };
    expect(countSummary(reversed)).toContain('reversert');
    expect(countSummary(reversed)).not.toContain('alt stemte');
    expect(countDetails(reversed)).toBe('Årstelling · registrert av Kari Nordmann · bilag LAGER 3');
    const differs = { ...count, lines: [{ ...count.lines[0]!, counted_qty: '9' }] };
    expect(countSummary(differs)).not.toContain('alt stemte');
  });

  it('says how each value was calculated', () => {
    expect(valuationLabel('vektet_snitt')).toBe('Gjennomsnittskost');
    expect(valuationLabel('fifo')).toBe('FIFO');
    expect(valuationLabel('oppgitt')).toBe('Oppgitt kostpris');
  });
});
