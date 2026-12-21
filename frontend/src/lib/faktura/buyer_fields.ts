/**
 * In-memory state store and lazy DOM sync for the manual buyer editor on /faktura/.
 *
 * Chrome Autofill still extracts values from hidden or `<fieldset disabled>`
 * address inputs when `#form-card` hides after an XHR draft save, prompting
 * «Save address?» for the customer's billing address. Keeping the six manual
 * buyer fields in JS state (`ctx.state.buyerDraft`) and leaving the DOM
 * controls completely empty whenever `#manual-buyer` is closed ensures Chrome
 * never sees any customer address in the form during KI fill, customer pick,
 * draft load, or review transition.
 */
import { populateCountrySelect } from '../countries';
import { setField, value } from './dom';
import type { FakturaContext } from './state';

export const MANUAL_BUYER_FIELDS = [
  'buyer_orgnr',
  'buyer_name',
  'buyer_address_line',
  'buyer_postal_code',
  'buyer_city',
  'buyer_country',
] as const;

export type ManualBuyerField = (typeof MANUAL_BUYER_FIELDS)[number];
export type BuyerDraft = Record<ManualBuyerField, string>;

const MANUAL_BUYER_FIELD_SET: ReadonlySet<string> = new Set(MANUAL_BUYER_FIELDS);

export function emptyBuyerDraft(): BuyerDraft {
  return {
    buyer_orgnr: '',
    buyer_name: '',
    buyer_address_line: '',
    buyer_postal_code: '',
    buyer_city: '',
    buyer_country: 'NO',
  };
}

export function isManualBuyerField(name: string): name is ManualBuyerField {
  return MANUAL_BUYER_FIELD_SET.has(name);
}

function buyerControl(
  ctx: FakturaContext,
  name: ManualBuyerField,
): HTMLInputElement | HTMLSelectElement | null {
  return ctx.dom.manualBuyerFields.querySelector<HTMLInputElement | HTMLSelectElement>(
    `[data-buyer-field="${name}"]`,
  );
}

export function getBuyerField(ctx: FakturaContext, name: ManualBuyerField): string {
  return ctx.state.buyerDraft[name].trim();
}

export function blankBuyerField(ctx: FakturaContext, name: ManualBuyerField): string | null {
  const text = getBuyerField(ctx, name);
  return text === '' ? null : text;
}

function isSelectElement(
  node: HTMLInputElement | HTMLSelectElement,
): node is HTMLSelectElement {
  return node.tagName === 'SELECT';
}

export function setBuyerField(ctx: FakturaContext, name: ManualBuyerField, fieldValue: string): void {
  const next = name === 'buyer_country' ? (fieldValue.trim() || 'NO') : fieldValue;
  ctx.state.buyerDraft[name] = next;
  if (!ctx.state.buyerEditOpen) return;
  const node = buyerControl(ctx, name);
  if (node === null) return;
  if (name === 'buyer_country' && isSelectElement(node)) {
    populateCountrySelect(node, next);
  } else if (node.value !== next) {
    node.value = next;
  }
}

export function clearManualBuyerDom(ctx: FakturaContext): void {
  for (const name of MANUAL_BUYER_FIELDS) {
    const node = buyerControl(ctx, name);
    if (node === null) continue;
    if (isSelectElement(node)) {
      const blankOpt = node.ownerDocument.createElement('option');
      blankOpt.value = '';
      blankOpt.textContent = '';
      node.replaceChildren(blankOpt);
      node.value = '';
    } else {
      node.value = '';
    }
  }
  ctx.dom.manualBuyerFields.disabled = true;
}

export function syncManualBuyerDom(ctx: FakturaContext): void {
  if (!ctx.state.buyerEditOpen) {
    clearManualBuyerDom(ctx);
    return;
  }
  ctx.dom.manualBuyerFields.disabled = false;
  for (const name of MANUAL_BUYER_FIELDS) {
    const node = buyerControl(ctx, name);
    if (node === null) continue;
    const draftVal = ctx.state.buyerDraft[name];
    if (name === 'buyer_country' && isSelectElement(node)) {
      const targetCountry = draftVal.trim() || 'NO';
      if (node.options.length <= 1 || node.value !== targetCountry) {
        populateCountrySelect(node, targetCountry);
      }
    } else if (node.value !== draftVal) {
      node.value = draftVal;
    }
  }
}

export function resetBuyerDraft(ctx: FakturaContext): void {
  ctx.state.buyerDraft = emptyBuyerDraft();
  clearManualBuyerDom(ctx);
}

export function readFormField(ctx: FakturaContext, name: string): string {
  if (isManualBuyerField(name)) return getBuyerField(ctx, name);
  return value(ctx.dom.form, name);
}

export function writeFormField(ctx: FakturaContext, name: string, fieldValue: string): void {
  if (isManualBuyerField(name)) {
    setBuyerField(ctx, name, fieldValue);
    return;
  }
  setField(ctx.dom, name, fieldValue);
}
