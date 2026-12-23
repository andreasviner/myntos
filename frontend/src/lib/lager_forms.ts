/**
 * Payload parsers and validators for `/lager/` forms.
 *
 * Uses the shared locale-aware `number_parse.ts` helpers so Norwegian thousands
 * dots ("1.500"), currency suffixes ("12 500 kr"), and English decimals ("2.375")
 * parse accurately while unreadable text fails with a clear validation message
 * instead of silently saving `0.00` or shrinking quantities 1000x.
 */

import type { MovementKind, ValuationMethod } from './api_erp';
import { t } from './i18n';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

export function parseStockSettingsForm(data: FormData): ParseResult<{
  productId: number;
  payload: {
    track_stock: boolean;
    valuation_method: ValuationMethod;
    reorder_point: string;
    sku_location: string | null;
    barcode: string | null;
  };
}> {
  const productId = Number(data.get('product_id'));
  const reorder = parseFormDecimalField(
    String(data.get('reorder_point') ?? ''),
    'bestillingspunkt',
    'reorder point',
    { decimals: 4, emptyAsZero: true, zeroValue: '0' },
  );
  if (!reorder.ok) return reorder;
  return {
    ok: true,
    value: {
      productId,
      payload: {
        track_stock: data.get('track_stock') === 'on',
        valuation_method: String(data.get('valuation_method') ?? 'vektet_snitt') as ValuationMethod,
        reorder_point: reorder.value,
        sku_location: String(data.get('sku_location') ?? '').trim() || null,
        barcode: String(data.get('barcode') ?? '').trim() || null,
      },
    },
  };
}

export function parseStockMovementForm(
  data: FormData,
  fallbackDate: string,
): ParseResult<
  | {
      isTransfer: true;
      payload: {
        from_warehouse_id: number;
        to_warehouse_id: number;
        product_id: number;
        quantity: string;
        moved_on: string;
        reference: string | null;
      };
    }
  | {
      isTransfer: false;
      payload: {
        warehouse_id: number;
        product_id: number;
        movement_kind: MovementKind;
        quantity_delta: string;
        unit_cost: string;
        moved_on: string;
        reference: string | null;
      };
    }
> {
  const kind = String(data.get('movement_kind') ?? 'mottak') as MovementKind;
  const whId = Number(data.get('warehouse_id'));
  const productId = Number(data.get('product_id'));
  const qty = parseFormDecimalField(String(data.get('quantity') ?? ''), 'antall', 'quantity', {
    decimals: 4,
    emptyAsZero: false,
  });
  if (!qty.ok) return qty;
  const movedOn = String(data.get('moved_on') ?? fallbackDate);
  const reference = String(data.get('reference') ?? '').trim() || null;

  if (kind === 'overforing') {
    return {
      ok: true,
      value: {
        isTransfer: true,
        payload: {
          from_warehouse_id: whId,
          to_warehouse_id: Number(data.get('to_warehouse_id')),
          product_id: productId,
          quantity: qty.value,
          moved_on: movedOn,
          reference,
        },
      },
    };
  }

  const unitCost = parseFormDecimalField(
    String(data.get('unit_cost') ?? ''),
    'enhetskostnad',
    'unit cost',
    { decimals: 4, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!unitCost.ok) return unitCost;

  let signedQty = qty.value;
  if ((kind === 'uttak' || kind === 'salg') && !signedQty.startsWith('-')) {
    signedQty = `-${signedQty}`;
  }
  return {
    ok: true,
    value: {
      isTransfer: false,
      payload: {
        warehouse_id: whId,
        product_id: productId,
        movement_kind: kind,
        quantity_delta: signedQty,
        unit_cost: unitCost.value,
        moved_on: movedOn,
        reference,
      },
    },
  };
}

export interface PurchaseOrderLineInputRow {
  productVal: string;
  description: string;
  qtyRaw: string;
  priceRaw: string;
}

export function parsePurchaseOrderLines(rows: PurchaseOrderLineInputRow[]): ParseResult<
  Array<{
    product_id: number | null;
    description: string;
    ordered_qty: string;
    unit_price: string;
    tax_code: string;
  }>
> {
  const lines = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i]!;
    const idx = i + 1;
    const qty = parseFormDecimalField(
      row.qtyRaw,
      `antall på linje ${idx}`,
      `quantity on line ${idx}`,
      { decimals: 4, emptyAsZero: false },
    );
    if (!qty.ok) return qty;
    const price = parseFormDecimalField(
      row.priceRaw,
      `enhetspris på linje ${idx}`,
      `unit price on line ${idx}`,
      { decimals: 4, emptyAsZero: true, zeroValue: '0.00' },
    );
    if (!price.ok) return price;
    lines.push({
      product_id: row.productVal ? Number(row.productVal) : null,
      description: row.description.trim(),
      ordered_qty: qty.value,
      unit_price: price.value,
      tax_code: '1',
    });
  }
  return { ok: true, value: lines };
}

export interface ReceiptLineInputRow {
  lineId: number;
  qtyRaw: string;
  costRaw: string;
}

export function parseReceiptLines(rows: ReceiptLineInputRow[]): ParseResult<
  Array<{
    line_id: number;
    receive_qty: string;
    unit_cost: string | null;
  }>
> {
  const recLines = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i]!;
    const idx = i + 1;
    if (row.qtyRaw.trim() === '') continue;
    const qty = parseFormDecimalField(
      row.qtyRaw,
      `mottatt antall på linje ${idx}`,
      `received quantity on line ${idx}`,
      { decimals: 4, emptyAsZero: false },
    );
    if (!qty.ok) return qty;
    if (Number(qty.value) <= 0) continue;
    const cost = parseOptionalFormDecimalField(
      row.costRaw,
      `enhetskostnad på linje ${idx}`,
      `unit cost on line ${idx}`,
      { decimals: 4 },
    );
    if (!cost.ok) return cost;
    recLines.push({
      line_id: row.lineId,
      receive_qty: qty.value,
      unit_cost: cost.value,
    });
  }
  if (recLines.length === 0) {
    return {
      ok: false,
      error: t(
        'Oppgi mottatt antall større enn 0 på minst en linje.',
        'Enter a received quantity greater than 0 on at least one line.',
      ),
    };
  }
  return { ok: true, value: recLines };
}

export interface StocktakeLineInputRow {
  productId: number;
  qtyRaw: string;
  costRaw: string;
}

export function parseStocktakeItems(rows: StocktakeLineInputRow[]): ParseResult<
  Array<{
    product_id: number;
    counted_qty: string;
    unit_cost_override: string | null;
  }>
> {
  const items = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i]!;
    const idx = i + 1;
    const qty = parseFormDecimalField(
      row.qtyRaw,
      `talt antall på linje ${idx}`,
      `counted quantity on line ${idx}`,
      { decimals: 4, emptyAsZero: true, zeroValue: '0' },
    );
    if (!qty.ok) return qty;
    const cost = parseOptionalFormDecimalField(
      row.costRaw,
      `enhetskostnad på linje ${idx}`,
      `unit cost on line ${idx}`,
      { decimals: 4 },
    );
    if (!cost.ok) return cost;
    items.push({
      product_id: row.productId,
      counted_qty: qty.value,
      unit_cost_override: cost.value,
    });
  }
  return { ok: true, value: items };
}
