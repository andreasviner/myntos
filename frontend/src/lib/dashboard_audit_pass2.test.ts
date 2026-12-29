/**
 * Pass 2 regression tests for foreign-currency decimal precision / -0 hygiene,
 * chart geometry under narrow & dense layouts, detached-before-mount
 * ResizeObserver lifecycle, and fail-closed import invite permissions.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Chart, Company, SaftImport } from './api';
import { barPath, donutAngles, layoutBars, layoutSeries } from './chart_layout';
import { renderChart } from './charts';
import { inntekterPerManed } from './charts.fixtures';
import { formatPsd2AccountAmount } from './dashboard_psd2';
import { renderHomeImportInvite } from './home_overview_tables';

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 1,
    organization_id: 1,
    name: 'Testbedrift AS',
    orgnr: '912345678',
    organisation_form: 'AS',
    vat_registered: true,
    vat_registered_from: '2025-01-01',
    vat_registered_confirmed: true,
    in_foretaksregisteret: true,
    is_private: false,
    is_test: false,
    verified: true,
    role: 'eier',
    permissions: ['ledger:read', 'ledger:write', 'invoices:write', 'organization:manage'],
    unbooked_incoming_count: 0,
    ...overrides,
  } as Company;
}

function makeFakeNode(tag = 'div', isConnected = true) {
  const attrs = new Map<string, string>();
  const node: {
    localName: string;
    hidden: boolean;
    className: string;
    textContent: string;
    isConnected: boolean;
    parentElement: typeof node | null;
    dataset: Record<string, string>;
    children: Array<typeof node>;
    setAttribute: (k: string, v: string) => void;
    getAttribute: (k: string) => string | null;
    append: (...items: unknown[]) => void;
    appendChild: <T>(item: T) => T;
    replaceWith: (next: unknown) => void;
    querySelector: (sel: string) => typeof node | null;
  } = {
    localName: tag.toLowerCase(),
    hidden: false,
    className: '',
    textContent: '',
    isConnected,
    parentElement: null,
    dataset: {},
    children: [],
    setAttribute(k: string, v: string) {
      attrs.set(k, String(v));
      if (k === 'class') this.className = String(v);
    },
    getAttribute(k: string) {
      return attrs.get(k) ?? null;
    },
    append(...items: unknown[]) {
      for (const item of items) this.appendChild(item);
    },
    appendChild<T>(item: T): T {
      if (item && typeof item === 'object' && 'localName' in item) {
        const child = item as unknown as typeof node;
        child.parentElement = this;
        this.children.push(child);
      }
      return item;
    },
    replaceWith(next: unknown) {
      const parent = this.parentElement;
      if (!parent) return;
      const idx = parent.children.indexOf(this);
      if (idx >= 0 && next && typeof next === 'object' && 'localName' in next) {
        const nextNode = next as typeof node;
        nextNode.parentElement = parent;
        parent.children[idx] = nextNode;
        this.parentElement = null;
      }
    },
    querySelector(sel: string) {
      for (const c of this.children) {
        if (sel.startsWith('.') && c.className.split(/\s+/).includes(sel.slice(1))) return c;
        const found = c.querySelector(sel);
        if (found !== null) return found;
      }
      return null;
    },
  };
  return node;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('formatPsd2AccountAmount precision and zero hygiene', () => {
  it('returns an en dash for empty/whitespace amounts instead of formatting 0,00', () => {
    expect(formatPsd2AccountAmount('', 'NOK')).toBe('–');
    expect(formatPsd2AccountAmount('   ', 'EUR')).toBe('–');
    expect(formatPsd2AccountAmount(null, 'USD')).toBe('–');
  });

  it('never renders negative zero (-0) for foreign currencies', () => {
    const formatted = formatPsd2AccountAmount('-0.00', 'EUR');
    expect(formatted).not.toMatch(/[-−]/);
    expect(formatted).toContain('0,00');
  });

  it('preserves exact digits for large foreign-currency decimal strings without float drift', () => {
    const formatted = formatPsd2AccountAmount('9007199254740993.12', 'EUR');
    const digitsOnly = formatted.replace(/\D/g, '');
    expect(digitsOnly).toBe('900719925474099312');
  });
});

describe('chart geometry invariants under narrow widths, dense series, and extreme shares', () => {
  it('keeps slot widths, column widths, and SVG arc radii strictly non-negative on narrow containers', () => {
    const narrow = layoutSeries(inntekterPerManed, 40);
    expect(narrow.plotRight).toBeGreaterThan(narrow.plotLeft);
    for (const slot of narrow.slots) {
      expect(slot.width).toBeGreaterThan(0);
      expect(Number.isFinite(slot.cx)).toBe(true);
      expect(Number.isFinite(slot.labelX)).toBe(true);
    }
    for (const col of narrow.columns) {
      expect(col.width).toBeGreaterThan(0);
      const d = barPath(true, col.x, col.width, col.base, col.end);
      expect(d).not.toMatch(/A-/);
      expect(d).not.toContain('NaN');
    }

    const zeroWidth = layoutSeries(inntekterPerManed, 0);
    expect(zeroWidth.width).toBe(480);
    const badBars = layoutBars(
      {
        ...inntekterPerManed,
        view: 'stolper',
        x: null,
        series: [],
        slices: [{ key: 'a', label: 'A', value: '100.00', share: '1' }],
      },
      -20,
    );
    expect(badBars.width).toBe(480);
  });

  it('never produces negative column widths on dense multi-series column charts', () => {
    const labels = Array.from({ length: 90 }, (_, i) => `2026-01-${String((i % 28) + 1).padStart(2, '0')}`);
    const dense: Chart = {
      ...inntekterPerManed,
      view: 'kolonner',
      x: { kind: 'dato', labels },
      series: [
        { key: 'a', label: 'A', role: 'hoved', values: labels.map(() => '1000.00') },
        { key: 'b', label: 'B', role: 'serie', values: labels.map(() => '500.00') },
        { key: 'c', label: 'C', role: 'serie', values: labels.map(() => '250.00') },
      ],
    };
    const layout = layoutSeries(dense, 300);
    expect(layout.columns.length).toBeGreaterThan(0);
    for (const col of layout.columns) {
      expect(col.width).toBeGreaterThan(0);
      const d = barPath(true, col.x, col.width, col.base, col.end);
      expect(d).not.toMatch(/A-/);
    }
  });

  it('returns null angles when slice share sum overflows to Infinity', () => {
    const angles = donutAngles([
      { key: 'a', label: 'A', value: '1', share: '1e308' },
      { key: 'b', label: 'B', value: '1', share: '1e308' },
    ]);
    expect(angles).toEqual([null, null]);
  });

  it('does not kill ResizeObserver before initial mount, and disconnects once unmounted', () => {
    const roState: {
      cb: ((entries: Array<{ contentRect: { width: number } }>) => void) | null;
    } = { cb: null };
    const disconnect = vi.fn();
    class FakeResizeObserver {
      constructor(cb: (entries: Array<{ contentRect: { width: number } }>) => void) {
        roState.cb = cb;
      }
      observe(): void {}
      disconnect(): void {
        disconnect();
      }
    }
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeFakeNode(tag, false),
      createElementNS: (_ns: string, tag: string) => makeFakeNode(tag, false),
      createTextNode: (v: string) => ({ data: v }),
    });

    const figure = renderChart(inntekterPerManed) as unknown as ReturnType<typeof makeFakeNode>;
    const plot = figure.querySelector('.chart-plot')!;
    expect(plot.isConnected).toBe(false);

    // Callback before initial mount must NOT disconnect the observer permanently.
    roState.cb?.([{ contentRect: { width: 0 } }]);
    expect(disconnect).not.toHaveBeenCalled();

    // Once mounted, ResizeObserver measures and redraws at the live width.
    plot.isConnected = true;
    roState.cb?.([{ contentRect: { width: 620 } }]);
    const svg = plot.children.find((c) => c.localName === 'svg')!;
    expect(svg.getAttribute('viewBox')).toMatch(/^0 0 620 /);
    expect(disconnect).not.toHaveBeenCalled();

    // Once unmounted after being connected, observer disconnects cleanly.
    plot.isConnected = false;
    roState.cb?.([{ contentRect: { width: 620 } }]);
    expect(disconnect).toHaveBeenCalledTimes(1);
  });
});

describe('renderHomeImportInvite fail-closed permission guard', () => {
  it('hides the import card for read-only users even when called with empty or active imports', () => {
    const nodes = new Map<string, ReturnType<typeof makeFakeNode>>();
    for (const id of [
      'start-import',
      'start-import-title',
      'start-import-text',
      'start-import-link',
      'start-import-dismiss',
    ]) {
      nodes.set(`#${id}`, makeFakeNode('div'));
    }
    vi.stubGlobal('document', {
      querySelector: (sel: string) => nodes.get(sel) ?? null,
    });
    vi.stubGlobal('window', {
      localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    });

    const reader = makeCompany({ role: 'leser', permissions: ['ledger:read'] });
    renderHomeImportInvite([], reader, false);
    expect(nodes.get('#start-import')?.hidden).toBe(true);

    const activeJob = {
      id: 9,
      status: 'ready',
      step: null,
      error: null,
    } as unknown as SaftImport;
    renderHomeImportInvite([activeJob], reader, false);
    expect(nodes.get('#start-import')?.hidden).toBe(true);
  });
});
