import { afterEach, describe, expect, it, vi } from 'vitest';

import { DEFAULT_RATES_2026, estimateUtlegg } from './reise';
import { draftLineToPayload, type DraftLineState } from './reise_draft';
import { isPlausibleIsoDate, renderReiseDraftLines, syncOutlayVatSelect } from './reise_editor';

type Listener = (event: unknown) => void;

class FakeElement {
  tagName: string;
  className = '';
  textContent = '';
  type = '';
  inputMode = '';
  value = '';
  placeholder = '';
  disabled = false;
  checked = false;
  min = '';
  max = '';
  dataset: Record<string, string> = {};
  children: FakeElement[] = [];
  private listeners = new Map<string, Listener[]>();

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
  }

  get childElementCount(): number {
    return this.children.length;
  }

  append(...nodes: FakeElement[]): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.children = [...nodes];
  }

  addEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  dispatch(type: string): void {
    for (const fn of this.listeners.get(type) ?? []) {
      fn({ type, target: this });
    }
  }

  findAll(predicate: (node: FakeElement) => boolean): FakeElement[] {
    const out: FakeElement[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) {
      out.push(...child.findAll(predicate));
    }
    return out;
  }
}

function makeOutlayLine(overrides: Partial<DraftLineState> = {}): DraftLineState {
  return {
    item_kind: 'utlegg',
    occurred_on: '2026-04-15',
    description: 'Hotell Oslo',
    from_place: '',
    to_place: '',
    vehicle_reg: '',
    km: '',
    passengers: 0,
    trailer: false,
    off_road: false,
    diett_type: 'over_hotell',
    country_code: '',
    quantity: 1,
    breakfast_covered: false,
    lunch_covered: false,
    dinner_covered: false,
    gross_amount: '1500,00',
    currency: 'NOK',
    foreign_amount: '',
    exchange_rate: '',
    tax_code: '13',
    account_number: '7140',
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('isPlausibleIsoDate', () => {
  it('accepts full 4-digit modern ISO dates and rejects partial typing intermediates', () => {
    expect(isPlausibleIsoDate('2026-04-15')).toBe(true);
    expect(isPlausibleIsoDate('1999-12-31')).toBe(true);
    expect(isPlausibleIsoDate('')).toBe(false);
    expect(isPlausibleIsoDate('0002-04-15')).toBe(false);
    expect(isPlausibleIsoDate('0020-04-15')).toBe(false);
    expect(isPlausibleIsoDate('0202-04-15')).toBe(false);
    expect(isPlausibleIsoDate('2026-4-5')).toBe(false);
  });
});

describe('renderReiseDraftLines (Bug #37: typeable date + preserved VAT code)', () => {
  it('never rebuilds the DOM while typing a date and preserves the selected VAT code', () => {
    vi.stubGlobal('document', {
      createElement: (tag: string) => new FakeElement(tag),
    });

    const container = new FakeElement('div');
    const line = makeOutlayLine({ occurred_on: '2026-04-15', tax_code: '13' });
    const onRerender = vi.fn();
    const onSummaryChange = vi.fn();
    const company = { vat_registered: true, vat_registered_from: '2026-01-01' };

    renderReiseDraftLines({
      container: container as unknown as HTMLElement,
      draftLines: [line],
      allowedKinds: ['kjoring', 'diett', 'nattillegg', 'utlegg'],
      scheme: 'skatteetaten_trekkfri',
      rates: DEFAULT_RATES_2026,
      foreignDiettList: [],
      company,
      estimateDraftLine: (l) => estimateUtlegg(l.gross_amount),
      onSummaryChange,
      onRerender,
    });

    const dateInput = container.findAll((el) => el.tagName === 'INPUT' && el.type === 'date')[0]!;
    const vatSelect = container.findAll((el) => el.dataset.role === 'outlay-vat-code')[0]!;

    expect(dateInput).toBeDefined();
    expect(vatSelect).toBeDefined();
    expect(vatSelect.value).toBe('13');
    expect(vatSelect.disabled).toBe(false);

    // User picks VAT code '1' (25%) first.
    vatSelect.value = '1';
    vatSelect.dispatch('change');
    expect(line.tax_code).toBe('1');

    // User types a new date digit-by-digit: browser emits "", "0002-05-10", "0020-05-10", "2026-05-10".
    for (const partial of ['', '0002-05-10', '0020-05-10', '0202-05-10']) {
      dateInput.value = partial;
      dateInput.dispatch('input');
    }

    // Must NEVER trigger a full rerender (which would destroy dateInput and drop focus).
    expect(onRerender).not.toHaveBeenCalled();
    // VAT code MUST NOT be wiped to '0' by partial intermediate dates!
    expect(line.tax_code).toBe('1');
    expect(vatSelect.value).toBe('1');

    // User finishes typing a valid 2026 date.
    dateInput.value = '2026-05-10';
    dateInput.dispatch('input');
    dateInput.dispatch('change');
    expect(onRerender).not.toHaveBeenCalled();
    expect(line.occurred_on).toBe('2026-05-10');
    expect(line.tax_code).toBe('1');
    expect(vatSelect.value).toBe('1');

    // Moving temporarily before vat_registered_from forces 0, and returning to 2026 restores '1'!
    dateInput.value = '2025-12-20';
    dateInput.dispatch('change');
    expect(line.tax_code).toBe('0');
    expect(vatSelect.value).toBe('0');
    expect(vatSelect.disabled).toBe(true);

    dateInput.value = '2026-05-12';
    dateInput.dispatch('change');
    expect(line.tax_code).toBe('1');
    expect(vatSelect.value).toBe('1');
    expect(vatSelect.disabled).toBe(false);

    // Payload preserves both the typed date and the selected VAT code.
    const payload = draftLineToPayload(line);
    expect(payload.occurred_on).toBe('2026-05-12');
    expect(payload.tax_code).toBe('1');
  });

  it('syncOutlayVatSelect respects non-VAT-registered companies', () => {
    vi.stubGlobal('document', {
      createElement: (tag: string) => new FakeElement(tag),
    });
    const select = new FakeElement('select');
    const line = makeOutlayLine({ tax_code: '1' });
    syncOutlayVatSelect(
      select as unknown as HTMLSelectElement,
      line,
      { vat_registered: false, vat_registered_from: null },
      { value: '1' },
    );
    expect(line.tax_code).toBe('0');
    expect(select.value).toBe('0');
    expect(select.disabled).toBe(true);
  });
});
