import { afterEach, describe, expect, it, vi } from 'vitest';

import type { CountLine, FinancialYearStatus } from './api';
import {
  appendCountRow,
  decimal,
  decodeCategory,
  encodeCategory,
  formatFarmRefusal,
  fromCountLine,
  parseCountRowInput,
  yearToOpen,
} from './farm';

function year(y: number, closed = false): FinancialYearStatus {
  return {
    company_id: 1,
    year: y,
    start_date: `${y}-01-01`,
    end_date: `${y}-12-31`,
    closed,
    closed_at: null,
    events: [],
  };
}

describe('the category select', () => {
  it('carries the kind only for «Annet»', () => {
    expect(encodeCategory('storfe_kyr_ib')).toBe('storfe_kyr_ib');
    expect(encodeCategory('annet', 'innkjopt')).toBe('annet:innkjopt');
    expect(decodeCategory('annet:egenprodusert')).toEqual({ category: 'annet', kind: 'egenprodusert' });
    expect(decodeCategory('korn')).toEqual({ category: 'korn', kind: null });
  });

  it('does not invent a kind the backend does not know', () => {
    expect(decodeCategory('annet:fisk')).toEqual({ category: 'annet', kind: null });
  });
});

describe('yearToOpen', () => {
  it('opens on the open year that is over, which is the one waiting for its count', () => {
    expect(yearToOpen([year(2025), year(2026)], '2026-02-10')).toBe(2025);
  });

  it('skips a closed year, and falls back to the running one', () => {
    expect(yearToOpen([year(2025, true), year(2026)], '2026-02-10')).toBe(2026);
    expect(yearToOpen([year(2025, true)], '2026-02-10')).toBe(2025);
    expect(yearToOpen([], '2026-02-10')).toBeNull();
  });
});

describe('decimal', () => {
  it('drops the scale the API pads with, normalizes -0 variants, and never drops zeros of a whole number', () => {
    expect(decimal('9000')).toBe('9000');
    expect(decimal('9000.0000')).toBe('9000');
    expect(decimal('2.500')).toBe('2,5');
    expect(decimal('0.4500')).toBe('0,45');
    expect(decimal('-0.000')).toBe('0');
    expect(decimal('-00.000')).toBe('0');
    expect(decimal('+0.00')).toBe('0');
    expect(decimal('+12.500')).toBe('12,5');
    expect(decimal(' -0 ')).toBe('0');
  });
});

describe('count row parsing and refusal formatting', () => {
  it('parses count rows without floats, normalizes -0, and rejects unreadable inputs', () => {
    expect(
      parseCountRowInput(
        {
          side: 'utgaende',
          categoryValue: 'annet:innkjopt',
          rawQuantity: '',
          rawUnitValue: '',
          valuation: '',
          accountNumber: '',
          description: '',
        },
        1,
      ),
    ).toBeNull();

    expect(
      parseCountRowInput(
        {
          side: 'utgaende',
          categoryValue: 'annet:innkjopt',
          rawQuantity: '12,500',
          rawUnitValue: '-0,00',
          valuation: 'kostpris',
          accountNumber: '1400',
          description: 'Kraftfôr',
        },
        2,
      ),
    ).toEqual({
      side: 'utgaende',
      category: 'annet',
      kind: 'innkjopt',
      quantity: '12.500',
      unit_value: '0',
      valuation: 'kostpris',
      account_number: '1400',
      description: 'Kraftfôr',
    });

    expect(
      parseCountRowInput(
        {
          side: 'utgaende',
          categoryValue: 'korn',
          rawQuantity: 'ti',
          rawUnitValue: '',
          valuation: '',
          accountNumber: '',
          description: '',
        },
        3,
      ),
    ).toBe('Antallet på linje 3 kan ikke leses.');
  });

  it('preserves editable unit_value only for kostpris, verdsatt, or opening rows', () => {
    const base: CountLine = {
      side: 'utgaende',
      kind: 'buskap',
      category: 'storfe_kyr',
      label: 'Kyr',
      description: '',
      quantity: '10',
      unit: 'stk',
      valuation: 'normalverdi',
      unit_value: '25000.00',
      value: '250000.00',
      account_number: '1450',
      nibio: null,
    };
    expect(fromCountLine(base).unit_value).toBeNull();
    expect(fromCountLine({ ...base, valuation: 'kostpris' }).unit_value).toBe('25000.00');
    expect(fromCountLine({ ...base, side: 'inngaende' }).unit_value).toBe('25000.00');
  });

  it('formats refusal strings safely including empty strings', () => {
    expect(formatFarmRefusal(null)).toBe('');
    expect(formatFarmRefusal('')).toBe('');
    expect(formatFarmRefusal('   ')).toBe('');
    expect(formatFarmRefusal('året er avsluttet')).toBe('Året er avsluttet.');
    expect(formatFarmRefusal('året er avsluttet.')).toBe('Året er avsluttet.');
  });
});

describe('appendCountRow historical category preservation', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('retains a historical category code not in the current catalogue instead of clearing the select', () => {
    interface FakeEl {
      tag: string;
      className: string;
      dataset: Record<string, string>;
      children: FakeEl[];
      _value: string;
      value: string;
      textContent: string;
      type: string;
      inputMode: string;
      label: string;
      setAttribute: (k: string, v: string) => void;
      addEventListener: () => void;
      append: (...nodes: FakeEl[]) => void;
      remove: () => void;
    }
    const makeEl = (tag: string): FakeEl => {
      const node: FakeEl = {
        tag,
        className: '',
        dataset: {},
        children: [],
        _value: '',
        textContent: '',
        type: '',
        inputMode: '',
        label: '',
        setAttribute() {},
        addEventListener() {},
        append(...nodes: FakeEl[]) {
          this.children.push(...nodes);
        },
        remove() {},
        get value() {
          return this._value;
        },
        set value(next: string) {
          if (tag === 'select') {
            const options: FakeEl[] = [];
            const walk = (n: FakeEl) => {
              if (n.tag === 'option') options.push(n);
              for (const c of n.children) walk(c);
            };
            walk(this);
            this._value = options.some((o) => o._value === next) ? next : '';
          } else {
            this._value = next;
          }
        },
      };
      return node;
    };
    vi.stubGlobal('document', { createElement: makeEl });
    const tbody = makeEl('tbody') as unknown as HTMLTableSectionElement;
    appendCountRow(tbody, [], 'utgaende', { category: 'legacy_sheep_2024', quantity: '4' });

    const tr = (tbody as unknown as FakeEl).children[0]!;
    const select = tr.children[0]!.children[0]!;
    expect(select.value).toBe('legacy_sheep_2024');
  });
});
