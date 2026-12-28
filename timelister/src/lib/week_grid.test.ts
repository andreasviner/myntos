import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, type SelfProject, type SelfWeeklyTimesheet } from './api';
import { renderWeekGrid } from './week_grid';

class FakeEl {
  tagName: string;
  className = '';
  type = '';
  inputMode = '';
  placeholder = '';
  title = '';
  value = '';
  disabled = false;
  textContent = '';
  innerHTML = '';
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: FakeEl[] = [];
  parent: FakeEl | null = null;
  listeners = new Map<string, Array<(ev: unknown) => unknown>>();
  doc: FakeDocument;

  constructor(tagName: string, doc: FakeDocument) {
    this.tagName = tagName.toUpperCase();
    this.doc = doc;
  }

  get firstElementChild(): FakeEl | null {
    return this.children[0] ?? null;
  }

  get lastElementChild(): FakeEl | null {
    return this.children[this.children.length - 1] ?? null;
  }

  appendChild(child: FakeEl): FakeEl {
    if (child.parent) {
      child.parent.children = child.parent.children.filter((c) => c !== child);
    }
    child.parent = this;
    this.children.push(child);
    return child;
  }

  replaceChildren(...nodes: FakeEl[]): void {
    for (const c of this.children) c.parent = null;
    this.children = [];
    for (const n of nodes) this.appendChild(n);
  }

  contains(target: FakeEl | null): boolean {
    let cur = target;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parent;
    }
    return false;
  }

  setAttribute(k: string, v: string): void {
    this.attributes.set(k, v);
  }

  addEventListener(type: string, fn: (ev: unknown) => unknown): void {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type)!.push(fn);
  }

  async dispatch(type: string, ev: unknown = {}): Promise<void> {
    for (const fn of this.listeners.get(type) ?? []) {
      await fn(ev);
    }
  }

  focus(): void {
    this.doc.activeElement = this;
  }

  blur(): void {
    if (this.doc.activeElement === this) this.doc.activeElement = null;
    void this.dispatch('blur');
  }

  querySelectorAll<T = FakeEl>(selector: string): T[] {
    const out: FakeEl[] = [];
    const walk = (node: FakeEl) => {
      for (const c of node.children) {
        if (selector === 'tr[data-row-key]' && c.tagName === 'TR' && c.dataset.rowKey) {
          out.push(c);
        } else if (
          selector === 'input.grid-cell-input' &&
          c.tagName === 'INPUT' &&
          c.className.includes('grid-cell-input')
        ) {
          out.push(c);
        }
        walk(c);
      }
    };
    walk(this);
    return out as unknown as T[];
  }
}

class FakeDocument {
  activeElement: FakeEl | null = null;
  createElement(tag: string): FakeEl {
    return new FakeEl(tag, this);
  }
  createTextNode(text: string): FakeEl {
    const node = new FakeEl('#text', this);
    node.textContent = text;
    return node;
  }
}

function makeWeekly(monHours = '0.00', tueHours = '0.00'): SelfWeeklyTimesheet {
  const monSec = Math.round(Number(monHours) * 3600);
  const tueSec = Math.round(Number(tueHours) * 3600);
  const days = [
    '2026-12-21',
    '2026-12-22',
    '2026-12-23',
    '2026-12-24',
    '2026-12-25',
    '2026-12-26',
    '2026-12-27',
  ].map((worked_on, idx) => {
    const sec = idx === 0 ? monSec : idx === 1 ? tueSec : 0;
    const hrs = idx === 0 ? monHours : idx === 1 ? tueHours : '0.00';
    return {
      worked_on,
      is_public_holiday: false,
      holiday_name: null,
      total_worked_hours: hrs,
      total_worked_duration_seconds: sec,
      entries:
        sec > 0
          ? [
              {
                id: 100 + idx,
                project_id: 1,
                project_code: 'P1',
                project_name: 'Kundeprosjekt',
                activity: 'Utvikling',
                entry_kind: 'normal' as const,
                billable: true,
                hours: hrs,
                duration_seconds: sec,
                locked: false,
              },
            ]
          : [],
    };
  });
  return {
    week_start: '2026-12-21',
    week_end: '2026-12-27',
    total_worked_hours: String(Number(monHours) + Number(tueHours)),
    total_worked_duration_seconds: monSec + tueSec,
    days,
  } as unknown as SelfWeeklyTimesheet;
}

const PROJECTS: SelfProject[] = [
  {
    id: 1,
    code: 'P1',
    name: 'Kundeprosjekt',
    activities: [{ id: 1, name: 'Utvikling' }],
  } as unknown as SelfProject,
];

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('renderWeekGrid live input preservation', () => {
  it('preserves focused Tuesday input while Monday save refresh finishes in the background', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    const banners: Array<{ msg: string; kind?: string }> = [];

    let resolveCreate!: () => void;
    const createSpy = vi.spyOn(api, 'createMyEntry').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCreate = () => resolve({ id: 100 } as never);
        }),
    );

    const onRefreshWeek = vi.fn(async () => {
      // Server returns Monday = 8h, Tuesday = 0h (not yet blurred/saved)
      renderWeekGrid({
        companyId: 7,
        weekly: makeWeekly('8.00', '0.00'),
        projects: PROJECTS,
        draftRows: [],
        lockedWeek: false,
        headRow: headRow as unknown as HTMLElement,
        bodyEl: bodyEl as unknown as HTMLElement,
        footRow: footRow as unknown as HTMLElement,
        onShowBanner: (msg, kind) => banners.push({ msg, kind }),
        onRefreshWeek,
      });
    });

    renderWeekGrid({
      companyId: 7,
      weekly: makeWeekly('0.00', '0.00'),
      projects: PROJECTS,
      draftRows: [],
      lockedWeek: false,
      headRow: headRow as unknown as HTMLElement,
      bodyEl: bodyEl as unknown as HTMLElement,
      footRow: footRow as unknown as HTMLElement,
      onShowBanner: (msg, kind) => banners.push({ msg, kind }),
      onRefreshWeek,
    });

    const inputs = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input');
    const monInput = inputs[0]!;
    const tueInput = inputs[1]!;

    // 1. User types 8 on Monday and tabs into Tuesday -> Monday starts saving async
    monInput.value = '8';
    const blurPromise = monInput.dispatch('blur');

    // 2. While Monday is saving, user focuses Tuesday and starts typing "7,5"
    tueInput.focus();
    tueInput.value = '7,5';

    // 3. Monday save completes and refreshes the week grid
    resolveCreate();
    await blurPromise;

    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(onRefreshWeek).toHaveBeenCalledTimes(1);

    // 4. Tuesday's DOM node and typed text MUST remain untouched and focused!
    const inputsAfter = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input');
    expect(inputsAfter[1]).toBe(tueInput);
    expect(doc.activeElement).toBe(tueInput);
    expect(tueInput.value).toBe('7,5');
    // Monday updated to server value (8,00 formatted in NB)
    expect(inputsAfter[0]).toBe(monInput);
    expect(monInput.value).toBe('8,00');
    expect(banners).toEqual([]);
  });

  it('keeps saved hours and shows a gentle warn banner when post-save refresh fails', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    const banners: Array<{ msg: string; kind?: string }> = [];

    vi.spyOn(api, 'createMyEntry').mockResolvedValue({ id: 100 } as never);
    const failingRefresh = vi.fn(async () => {
      throw new Error('503 temporary refresh error');
    });

    renderWeekGrid({
      companyId: 7,
      weekly: makeWeekly('0.00', '0.00'),
      projects: PROJECTS,
      draftRows: [],
      lockedWeek: false,
      headRow: headRow as unknown as HTMLElement,
      bodyEl: bodyEl as unknown as HTMLElement,
      footRow: footRow as unknown as HTMLElement,
      onShowBanner: (msg, kind) => banners.push({ msg, kind }),
      onRefreshWeek: failingRefresh,
    });

    const monInput = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input')[0]!;
    monInput.value = '7,5';
    await monInput.dispatch('blur');

    // Value stays 7,5 (not rolled back!) and banner is 'warn' (not 'err')
    expect(monInput.value).toBe('7,5');
    expect(banners).toHaveLength(1);
    expect(banners[0]?.kind).toBe('warn');
    expect(banners[0]?.msg).toContain('Timene ble lagret');
  });
});
