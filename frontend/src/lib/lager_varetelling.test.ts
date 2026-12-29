import { describe, expect, it } from 'vitest';
import type { StockCount } from './api_erp';
import {
  parsePurchaseOrderLines,
  parseReceiptLines,
  parseStockMovementForm,
  parseStockSettingsForm,
  parseStocktakeItems,
} from './lager_forms';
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

  it('compares canonical 3-decimal API quantities without Norwegian thousands-dot inflation', () => {
    const decimalMatch: StockCount = {
      ...count,
      lines: [{ ...count.lines[0]!, book_qty: '1.500', counted_qty: '1.5' }],
    };
    expect(countSummary(decimalMatch)).toContain('alt stemte');
  });
});

describe('lager form validation guards', () => {
  it('rejects negative reorder points, invalid transfers, zero movements, and invalid PO/receipt/stocktake rows', () => {
    const badSettings = new FormData();
    badSettings.set('product_id', '1');
    badSettings.set('reorder_point', '-5');
    expect(parseStockSettingsForm(badSettings).ok).toBe(false);

    const sameWhTransfer = new FormData();
    sameWhTransfer.set('movement_kind', 'overforing');
    sameWhTransfer.set('warehouse_id', '1');
    sameWhTransfer.set('to_warehouse_id', '1');
    sameWhTransfer.set('product_id', '2');
    sameWhTransfer.set('quantity', '5');
    expect(parseStockMovementForm(sameWhTransfer, '2026-06-01').ok).toBe(false);

    const zeroUttak = new FormData();
    zeroUttak.set('movement_kind', 'uttak');
    zeroUttak.set('warehouse_id', '1');
    zeroUttak.set('product_id', '2');
    zeroUttak.set('quantity', '0,00');
    expect(parseStockMovementForm(zeroUttak, '2026-06-01').ok).toBe(false);

    expect(parsePurchaseOrderLines([]).ok).toBe(false);
    expect(
      parsePurchaseOrderLines([{ productVal: '', description: '  ', qtyRaw: '1', priceRaw: '10' }]).ok,
    ).toBe(false);
    expect(
      parsePurchaseOrderLines([{ productVal: '', description: 'Vare', qtyRaw: '0', priceRaw: '10' }]).ok,
    ).toBe(false);
    expect(
      parsePurchaseOrderLines([{ productVal: '', description: 'Vare', qtyRaw: '1', priceRaw: '-1' }]).ok,
    ).toBe(false);

    expect(parseReceiptLines([{ lineId: 1, qtyRaw: '-2', costRaw: '10' }]).ok).toBe(false);
    expect(parseReceiptLines([{ lineId: 1, qtyRaw: '2', costRaw: '-5' }]).ok).toBe(false);
    expect(parseReceiptLines([{ lineId: Number.NaN, qtyRaw: '2', costRaw: '5' }]).ok).toBe(false);
    expect(parseReceiptLines([{ lineId: 0, qtyRaw: '2', costRaw: '5' }]).ok).toBe(false);

    const parsedPoBadProduct = parsePurchaseOrderLines([
      { productVal: 'not-an-id', description: 'Vare', qtyRaw: '2', priceRaw: '100' },
    ]);
    expect(parsedPoBadProduct.ok).toBe(true);
    if (parsedPoBadProduct.ok) {
      expect(parsedPoBadProduct.value[0]?.product_id).toBeNull();
    }

    expect(parseStocktakeItems([]).ok).toBe(false);
    expect(
      parseStocktakeItems([
        { productId: 1, qtyRaw: '5', costRaw: '' },
        { productId: 1, qtyRaw: '3', costRaw: '' },
      ]).ok,
    ).toBe(false);
    expect(parseStocktakeItems([{ productId: 1, qtyRaw: '-1', costRaw: '' }]).ok).toBe(false);
    expect(parseStocktakeItems([{ productId: 1, qtyRaw: '1', costRaw: '-10' }]).ok).toBe(false);
  });
});
