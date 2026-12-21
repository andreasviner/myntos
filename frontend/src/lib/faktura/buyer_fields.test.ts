import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  blankBuyerField,
  emptyBuyerDraft,
  getBuyerField,
  MANUAL_BUYER_FIELDS,
  resetBuyerDraft,
  setBuyerField,
  syncManualBuyerDom,
  type ManualBuyerField,
} from './buyer_fields';
import type { FakturaContext } from './state';

interface FakeNode {
  tagName: string;
  value: string;
  label: string;
  textContent: string;
  children: FakeNode[];
  append: (...items: FakeNode[]) => void;
}

interface FakeControl {
  tagName: 'INPUT' | 'SELECT';
  value: string;
  options: FakeNode[];
  ownerDocument: {
    createElement: (tag: string) => FakeNode;
  };
  replaceChildren: (...items: FakeNode[]) => void;
  append: (...items: FakeNode[]) => void;
}

function createFakeNode(tag: string): FakeNode {
  const node: FakeNode = {
    tagName: tag.toUpperCase(),
    value: '',
    label: '',
    textContent: '',
    children: [],
    append(...items: FakeNode[]) {
      this.children.push(...items);
    },
  };
  return node;
}

function collectOptions(nodes: FakeNode[]): FakeNode[] {
  const out: FakeNode[] = [];
  for (const node of nodes) {
    if (node.tagName === 'OPTION') out.push(node);
    if (node.children.length > 0) out.push(...collectOptions(node.children));
  }
  return out;
}

function makeFakeContext(): {
  ctx: FakturaContext;
  controls: Record<ManualBuyerField, FakeControl>;
  fieldset: { disabled: boolean };
} {
  const fakeDoc = {
    createElement: (tag: string) => createFakeNode(tag),
  };
  const controls = Object.fromEntries(
    MANUAL_BUYER_FIELDS.map((name) => {
      const isSelect = name === 'buyer_country';
      const ctrl: FakeControl = {
        tagName: isSelect ? 'SELECT' : 'INPUT',
        value: '',
        options: isSelect ? [createFakeNode('option')] : [],
        ownerDocument: fakeDoc,
        replaceChildren(...items: FakeNode[]) {
          this.options = collectOptions(items);
        },
        append(...items: FakeNode[]) {
          this.options.push(...collectOptions(items));
        },
      };
      return [name, ctrl];
    }),
  ) as Record<ManualBuyerField, FakeControl>;

  const fieldset = {
    disabled: true,
    querySelector(selector: string) {
      const match = selector.match(/\[data-buyer-field="([^"]+)"\]/);
      if (!match) return null;
      return controls[match[1] as ManualBuyerField] ?? null;
    },
  };

  const ctx = {
    dom: { manualBuyerFields: fieldset },
    state: { buyerEditOpen: false, buyerDraft: emptyBuyerDraft() },
  } as unknown as FakturaContext;

  return { ctx, controls, fieldset };
}

describe('manual buyer draft state and DOM clearing', () => {
  const previousDocument = globalThis.document;

  beforeEach(() => {
    (globalThis as unknown as { document: unknown }).document = {
      documentElement: { lang: 'nb' },
      createElement: (tag: string) => createFakeNode(tag),
    };
  });

  afterEach(() => {
    (globalThis as unknown as { document: unknown }).document = previousDocument;
  });
  it('keeps DOM address inputs empty while the manual buyer editor is closed', () => {
    const { ctx, controls, fieldset } = makeFakeContext();

    setBuyerField(ctx, 'buyer_orgnr', '938193045');
    setBuyerField(ctx, 'buyer_name', 'LINDEMAN TECHNOLOGIES AS');
    setBuyerField(ctx, 'buyer_address_line', 'Magnus den Godes gate 8');
    setBuyerField(ctx, 'buyer_postal_code', '7030');
    setBuyerField(ctx, 'buyer_city', 'TRONDHEIM');
    setBuyerField(ctx, 'buyer_country', 'NO');
    syncManualBuyerDom(ctx);

    // State holds the full buyer for payload building and summary pill rendering.
    expect(getBuyerField(ctx, 'buyer_name')).toBe('LINDEMAN TECHNOLOGIES AS');
    expect(getBuyerField(ctx, 'buyer_address_line')).toBe('Magnus den Godes gate 8');
    expect(getBuyerField(ctx, 'buyer_postal_code')).toBe('7030');
    expect(getBuyerField(ctx, 'buyer_city')).toBe('TRONDHEIM');
    expect(getBuyerField(ctx, 'buyer_country')).toBe('NO');

    // Every DOM control remains completely empty and disabled so Chrome Autofill
    // never sees customer addresses when the form hides after an XHR save.
    expect(fieldset.disabled).toBe(true);
    for (const field of MANUAL_BUYER_FIELDS) {
      expect(controls[field].value).toBe('');
    }
    expect(controls.buyer_country.options).toHaveLength(1);
    expect(controls.buyer_country.options[0]?.value).toBe('');
  });

  it('populates DOM controls only while open and clears them again on close without losing state', () => {
    const { ctx, controls, fieldset } = makeFakeContext();
    setBuyerField(ctx, 'buyer_name', 'LINDEMAN TECHNOLOGIES AS');
    setBuyerField(ctx, 'buyer_address_line', 'Magnus den Godes gate 8');
    setBuyerField(ctx, 'buyer_postal_code', '7030');
    setBuyerField(ctx, 'buyer_city', 'TRONDHEIM');
    setBuyerField(ctx, 'buyer_country', 'NO');

    // Opening manual editor populates and enables all controls.
    ctx.state.buyerEditOpen = true;
    syncManualBuyerDom(ctx);
    expect(fieldset.disabled).toBe(false);
    expect(controls.buyer_name.value).toBe('LINDEMAN TECHNOLOGIES AS');
    expect(controls.buyer_address_line.value).toBe('Magnus den Godes gate 8');
    expect(controls.buyer_postal_code.value).toBe('7030');
    expect(controls.buyer_city.value).toBe('TRONDHEIM');
    expect(controls.buyer_country.value).toBe('NO');
    expect(controls.buyer_country.options.length).toBeGreaterThan(1);

    // Closing manual editor clears every DOM control while preserving buyerDraft.
    ctx.state.buyerEditOpen = false;
    syncManualBuyerDom(ctx);
    expect(fieldset.disabled).toBe(true);
    for (const field of MANUAL_BUYER_FIELDS) {
      expect(controls[field].value).toBe('');
    }
    expect(getBuyerField(ctx, 'buyer_address_line')).toBe('Magnus den Godes gate 8');
    expect(blankBuyerField(ctx, 'buyer_city')).toBe('TRONDHEIM');
  });

  it('resets both buyerDraft and DOM controls cleanly', () => {
    const { ctx, controls } = makeFakeContext();
    ctx.state.buyerEditOpen = true;
    setBuyerField(ctx, 'buyer_address_line', 'Storgata 1');
    setBuyerField(ctx, 'buyer_country', 'SE');

    ctx.state.buyerEditOpen = false;
    resetBuyerDraft(ctx);

    expect(blankBuyerField(ctx, 'buyer_address_line')).toBeNull();
    expect(getBuyerField(ctx, 'buyer_country')).toBe('NO');
    expect(controls.buyer_address_line.value).toBe('');
    expect(controls.buyer_country.value).toBe('');
  });
});
