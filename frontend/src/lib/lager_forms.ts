/**
 * Payload parsers and validators for `/lager/` forms.
 *
 * Uses the shared locale-aware `number_parse.ts` helpers so Norwegian thousands
 * dots ("1.500"), currency suffixes ("12 500 kr"), and English decimals ("2.375")
 * parse accurately while unreadable text fails with a clear validation message
 * instead of silently saving `0.00` or shrinking quantities 1000x.
 */

import { isZeroDecimal } from './amount';
import type { MovementKind, ValuationMethod } from './api_erp';
import { t } from './i18n';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

function positiveIntId(raw: unknown): number | null {
  const num = Number(raw);
  return Number.isInteger(num) && num > 0 ? num : null;
}

function normalizeNonNegative(value: string, zeroValue: string): string | null {
  if (isZeroDecimal(value)) return zeroValue;
  if (value.startsWith('-')) return null;
  return value;
}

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
  const productId = positiveIntId(data.get('product_id'));
  if (productId === null) {
    return {
      ok: false,
      error: t('Velg et produkt først.', 'Select a product first.'),
    };
  }
  const reorder = parseFormDecimalField(
    String(data.get('reorder_point') ?? ''),
    'bestillingspunkt',
    'reorder point',
    { decimals: 4, emptyAsZero: true, zeroValue: '0' },
  );
  if (!reorder.ok) return reorder;
  const nonNegReorder = normalizeNonNegative(reorder.value, '0');
  if (nonNegReorder === null) {
    return {
      ok: false,
      error: t('Bestillingspunkt kan ikke være negativt.', 'Reorder point cannot be negative.'),
    };
  }
  return {
    ok: true,
    value: {
      productId,
      payload: {
        track_stock: data.get('track_stock') === 'on',
        valuation_method: String(data.get('valuation_method') ?? 'vektet_snitt') as ValuationMethod,
        reorder_point: nonNegReorder,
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
  const whId = positiveIntId(data.get('warehouse_id'));
  if (whId === null) {
    return {
      ok: false,
      error: t('Velg et lagersted først.', 'Select a warehouse first.'),
    };
  }
  const productId = positiveIntId(data.get('product_id'));
  if (productId === null) {
    return {
      ok: false,
      error: t('Velg et produkt først.', 'Select a product first.'),
    };
  }
  const qty = parseFormDecimalField(String(data.get('quantity') ?? ''), 'antall', 'quantity', {
    decimals: 4,
    emptyAsZero: false,
  });
  if (!qty.ok) return qty;
  const movedOn = String(data.get('moved_on') ?? '').trim() || fallbackDate;
  const reference = String(data.get('reference') ?? '').trim() || null;

  if (kind === 'overforing') {
    const toWhId = positiveIntId(data.get('to_warehouse_id'));
    if (toWhId === null) {
      return {
        ok: false,
        error: t('Velg mottakslager for overføringen.', 'Select a destination warehouse for the transfer.'),
      };
    }
    if (toWhId === whId) {
      return {
        ok: false,
        error: t(
          'Velg to ulike lagersteder for overføring.',
          'Select two different warehouses for a transfer.',
        ),
      };
    }
    if (qty.value.startsWith('-') || isZeroDecimal(qty.value)) {
      return {
        ok: false,
        error: t(
          'Antall for overføring må være større enn 0.',
          'Transfer quantity must be greater than 0.',
        ),
      };
    }
    return {
      ok: true,
      value: {
        isTransfer: true,
        payload: {
          from_warehouse_id: whId,
          to_warehouse_id: toWhId,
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
  const nonNegCost = normalizeNonNegative(unitCost.value, '0.00');
  if (nonNegCost === null) {
    return {
      ok: false,
      error: t('Enhetskostnad kan ikke være negativ.', 'Unit cost cannot be negative.'),
    };
  }

  if (isZeroDecimal(qty.value)) {
    return {
      ok: false,
      error: t('Antall kan ikke være 0.', 'Quantity cannot be 0.'),
    };
  }
  if (kind === 'mottak' && qty.value.startsWith('-')) {
    return {
      ok: false,
      error: t(
        'Antall ved varemottak må være større enn 0.',
        'Quantity for goods receipt must be greater than 0.',
      ),
    };
  }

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
        unit_cost: nonNegCost,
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
  if (rows.length === 0) {
    return {
      ok: false,
      error: t(
        'Legg til minst en varelinje på innkjøpsordren.',
        'Add at least one item line to the purchase order.',
      ),
    };
  }
  const lines = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i]!;
    const idx = i + 1;
    const description = row.description.trim();
    if (description === '') {
      return {
        ok: false,
        error: t(
          `Skriv en varebeskrivelse på linje ${idx}.`,
          `Enter an item description on line ${idx}.`,
        ),
      };
    }
    const qty = parseFormDecimalField(
      row.qtyRaw,
      `antall på linje ${idx}`,
      `quantity on line ${idx}`,
      { decimals: 4, emptyAsZero: false },
    );
    if (!qty.ok) return qty;
    if (qty.value.startsWith('-') || isZeroDecimal(qty.value)) {
      return {
        ok: false,
        error: t(
          `Antall på linje ${idx} må være større enn 0.`,
          `Quantity on line ${idx} must be greater than 0.`,
        ),
      };
    }
    const price = parseFormDecimalField(
      row.priceRaw,
      `enhetspris på linje ${idx}`,
      `unit price on line ${idx}`,
      { decimals: 4, emptyAsZero: true, zeroValue: '0.00' },
    );
    if (!price.ok) return price;
    const nonNegPrice = normalizeNonNegative(price.value, '0.00');
    if (nonNegPrice === null) {
      return {
        ok: false,
        error: t(
          `Enhetspris på linje ${idx} kan ikke være negativ.`,
          `Unit price on line ${idx} cannot be negative.`,
        ),
      };
    }
    lines.push({
      product_id: positiveIntId(row.productVal),
      description,
      ordered_qty: qty.value,
      unit_price: nonNegPrice,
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
    if (isZeroDecimal(qty.value)) continue;
    if (qty.value.startsWith('-')) {
      return {
        ok: false,
        error: t(
          `Mottatt antall på linje ${idx} kan ikke være negativt.`,
          `Received quantity on line ${idx} cannot be negative.`,
        ),
      };
    }
    const cost = parseOptionalFormDecimalField(
      row.costRaw,
      `enhetskostnad på linje ${idx}`,
      `unit cost on line ${idx}`,
      { decimals: 4 },
    );
    if (!cost.ok) return cost;
    let nonNegCost: string | null = null;
    if (cost.value !== null) {
      nonNegCost = normalizeNonNegative(cost.value, '0.00');
      if (nonNegCost === null) {
        return {
          ok: false,
          error: t(
            `Enhetskostnad på linje ${idx} kan ikke være negativ.`,
            `Unit cost on line ${idx} cannot be negative.`,
          ),
        };
      }
    }
    const lineId = positiveIntId(row.lineId);
    if (lineId === null) {
      return {
        ok: false,
        error: t(
          `Ugyldig ordrelinje på linje ${idx}. Last siden på nytt og prøv igjen.`,
          `Invalid order line on line ${idx}. Reload the page and try again.`,
        ),
      };
    }
    recLines.push({
      line_id: lineId,
      receive_qty: qty.value,
      unit_cost: nonNegCost,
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
  if (rows.length === 0) {
    return {
      ok: false,
      error: t(
        'Legg til minst en produktlinje i varetellingen.',
        'Add at least one product line to the stocktake.',
      ),
    };
  }
  const seenProducts = new Set<number>();
  const items = [];
  for (let i = 0; i < rows.length; i += 1) {
    const row = rows[i]!;
    const idx = i + 1;
    const productId = positiveIntId(row.productId);
    if (productId === null) {
      return {
        ok: false,
        error: t(`Velg et produkt på linje ${idx}.`, `Select a product on line ${idx}.`),
      };
    }
    if (seenProducts.has(productId)) {
      return {
        ok: false,
        error: t(
          `Samme produkt er valgt flere ganger (linje ${idx}). Hvert produkt kan bare telles en gang per varetelling.`,
          `The same product is selected more than once (line ${idx}). Each product can only be counted once per stocktake.`,
        ),
      };
    }
    seenProducts.add(productId);
    const qty = parseFormDecimalField(
      row.qtyRaw,
      `talt antall på linje ${idx}`,
      `counted quantity on line ${idx}`,
      { decimals: 4, emptyAsZero: true, zeroValue: '0' },
    );
    if (!qty.ok) return qty;
    const nonNegQty = normalizeNonNegative(qty.value, '0');
    if (nonNegQty === null) {
      return {
        ok: false,
        error: t(
          `Talt antall på linje ${idx} kan ikke være negativt.`,
          `Counted quantity on line ${idx} cannot be negative.`,
        ),
      };
    }
    const cost = parseOptionalFormDecimalField(
      row.costRaw,
      `enhetskostnad på linje ${idx}`,
      `unit cost on line ${idx}`,
      { decimals: 4 },
    );
    if (!cost.ok) return cost;
    let nonNegCost: string | null = null;
    if (cost.value !== null) {
      nonNegCost = normalizeNonNegative(cost.value, '0.00');
      if (nonNegCost === null) {
        return {
          ok: false,
          error: t(
            `Enhetskostnad på linje ${idx} kan ikke være negativ.`,
            `Unit cost on line ${idx} cannot be negative.`,
          ),
        };
      }
    }
    items.push({
      product_id: productId,
      counted_qty: nonNegQty,
      unit_cost_override: nonNegCost,
    });
  }
  return { ok: true, value: items };
}
