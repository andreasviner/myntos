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

  get isConnected(): boolean {
    let cur: FakeEl | null = this;
    while (cur) {
      if (cur === this.doc.body) return true;
      cur = cur.parent;
    }
    return false;
  }

  get firstElementChild(): FakeEl | null {
    return this.children[0] ?? null;
  }

  get lastElementChild(): FakeEl | null {
    return this.children[this.children.length - 1] ?? null;
  }

  appendChild(child: FakeEl): FakeEl {
    if (child.parent) {
      const wasConnected = child.isConnected;
      child.parent.children = child.parent.children.filter((c) => c !== child);
      child.parent = null;
      // Mirror real browser DOM semantics: moving a focused node into a detached
      // container synchronously blurs it and drops document.activeElement.
      if (wasConnected && !this.isConnected && this.doc.activeElement === child) {
        child.blur();
      }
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
  body: FakeEl;
  constructor() {
    this.body = new FakeEl('body', this);
  }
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

  it('never deadlocks saving state when renderWeekGrid reuses an in-flight input during concurrent saves', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    const banners: Array<{ msg: string; kind?: string }> = [];

    let resolveMon!: () => void;
    let resolveTue!: () => void;
    const createSpy = vi
      .spyOn(api, 'createMyEntry')
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveMon = () => resolve({ id: 100 } as never);
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveTue = () => resolve({ id: 101 } as never);
          }),
      );
    const updateSpy = vi.spyOn(api, 'updateMyEntry').mockResolvedValue({ id: 101 } as never);

    let refreshCount = 0;
    const onRefreshWeek = vi.fn(async () => {
      refreshCount += 1;
      // Refresh 1 runs while Tuesday's save is still in-flight (reusing tueInput).
      // Refresh 2 runs after Tuesday's first save finishes (returning Tue = 7.50).
      // Refresh 3 runs after Tuesday's follow-up edit finishes (returning Tue = 6.00).
      const weekly =
        refreshCount === 1
          ? makeWeekly('8.00', '0.00')
          : refreshCount === 2
            ? makeWeekly('8.00', '7.50')
            : makeWeekly('8.00', '6.00');
      renderWeekGrid({
        companyId: 7,
        weekly,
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

    // Start Monday and Tuesday saves concurrently.
    monInput.value = '8';
    const monBlur = monInput.dispatch('blur');
    tueInput.value = '7,5';
    const tueBlur = tueInput.dispatch('blur');

    // Monday resolves first and re-renders the grid while Tuesday is still saving.
    resolveMon();
    await monBlur;
    expect(tueInput.value).toBe('7,5');

    // Now Tuesday resolves: its saving lock MUST clear on the reused input!
    resolveTue();
    await tueBlur;
    expect(createSpy).toHaveBeenCalledTimes(2);
    expect(tueInput.value).toBe('7,50');

    // A subsequent edit on the reused Tuesday input MUST save (not deadlock).
    tueInput.value = '6';
    await tueInput.dispatch('blur');
    expect(updateSpy).toHaveBeenCalledTimes(1);
    expect(tueInput.value).toBe('6,00');
    expect(banners).toEqual([]);
  });

  it('commits returned SelfTimeEntry immediately so follow-up edit or delete after failed refresh updates or deletes instead of duplicating or 404ing', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    doc.body.appendChild(bodyEl);
    const banners: Array<{ msg: string; kind?: string }> = [];

    const createSpy = vi
      .spyOn(api, 'createMyEntry')
      .mockResolvedValueOnce({ id: 501, hours: '8.00', duration_seconds: 28800 } as never)
      .mockResolvedValueOnce({ id: 502, hours: '4.00', duration_seconds: 14400 } as never);
    const updateSpy = vi
      .spyOn(api, 'updateMyEntry')
      .mockResolvedValueOnce({ id: 501, hours: '6.00', duration_seconds: 21600 } as never);
    const deleteSpy = vi.spyOn(api, 'deleteMyEntry').mockResolvedValue(undefined);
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

    // 1. Create 8h -> refresh fails, but binding now holds [entry 501]
    monInput.value = '8';
    await monInput.dispatch('blur');
    expect(createSpy).toHaveBeenCalledTimes(1);

    // 2. Re-edit to 6h while still degraded -> MUST update 501 (not create a duplicate!)
    monInput.value = '6';
    await monInput.dispatch('blur');
    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy).toHaveBeenCalledWith(7, 501, { hours: '6.00' });

    // 3. Clear to empty while still degraded -> MUST delete 501 (not silent no-op!)
    monInput.value = '';
    await monInput.dispatch('blur');
    expect(deleteSpy).toHaveBeenCalledWith(7, 501);

    // 4. Enter 4h after delete while still degraded -> MUST create new entry (not update deleted 501!)
    monInput.value = '4';
    await monInput.dispatch('blur');
    expect(createSpy).toHaveBeenCalledTimes(2);
    expect(updateSpy).toHaveBeenCalledTimes(1);
  });

  it('re-runs save for a rapid blurred edit made while the first save is still in flight', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    doc.body.appendChild(bodyEl);
    const banners: Array<{ msg: string; kind?: string }> = [];

    let resolveCreate!: () => void;
    const createSpy = vi.spyOn(api, 'createMyEntry').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCreate = () =>
            resolve({ id: 701, hours: '8.00', duration_seconds: 28800 } as never);
        }),
    );
    const updateSpy = vi
      .spyOn(api, 'updateMyEntry')
      .mockResolvedValue({ id: 701, hours: '6.00', duration_seconds: 21600 } as never);

    const onRefreshWeek = vi.fn(async () => {
      renderWeekGrid({
        companyId: 7,
        weekly: makeWeekly('6.00', '0.00'),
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

    const monInput = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input')[0]!;

    // 1. User types "8" and blurs -> createMyEntry in flight
    monInput.value = '8';
    const firstBlur = monInput.dispatch('blur');

    // 2. Before "8" resolves, user re-focuses, changes to "6", and blurs again
    monInput.focus();
    monInput.value = '6';
    monInput.blur();

    // 3. "8" resolves -> MUST immediately follow up with updateMyEntry(701, "6")
    resolveCreate();
    await firstBlur;

    expect(createSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy).toHaveBeenCalledWith(7, 701, { hours: '6.00' });
    expect(onRefreshWeek).toHaveBeenCalledTimes(1);
    expect(monInput.value).toBe('6,00');
    expect(banners).toEqual([]);
  });

  it('preserves newer blurred edit when an earlier in-flight save fails and retries saving the newer value', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    doc.body.appendChild(bodyEl);
    const banners: Array<{ msg: string; kind?: string }> = [];

    let rejectFirst!: (err: Error) => void;
    const createSpy = vi
      .spyOn(api, 'createMyEntry')
      .mockImplementationOnce(
        () =>
          new Promise((_, reject) => {
            rejectFirst = reject;
          }),
      )
      .mockResolvedValueOnce({ id: 801, hours: '6.00', duration_seconds: 21600 } as never);

    const onRefreshWeek = vi.fn(async () => {
      renderWeekGrid({
        companyId: 7,
        weekly: makeWeekly('6.00', '0.00'),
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

    const monInput = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input')[0]!;

    // 1. User types "8" and blurs -> first createMyEntry in flight
    monInput.value = '8';
    const firstBlur = monInput.dispatch('blur');

    // 2. While "8" is in flight, user changes to "6" and blurs
    monInput.focus();
    monInput.value = '6';
    monInput.blur();

    // 3. First save fails -> MUST NOT overwrite "6" back to "", and MUST save "6"
    rejectFirst(new Error('Midlertidig nettverksfeil'));
    await firstBlur;

    expect(createSpy).toHaveBeenCalledTimes(2);
    expect(createSpy).toHaveBeenNthCalledWith(
      2,
      7,
      expect.objectContaining({ hours: '6.00' }),
    );
    expect(onRefreshWeek).toHaveBeenCalledTimes(1);
    expect(monInput.value).toBe('6,00');
    expect(banners).toHaveLength(1);
    expect(banners[0]?.kind).toBe('err');
  });

  it('guards focus and prevents premature blur-save when row count changes during active typing', () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    doc.body.appendChild(bodyEl);
    const banners: Array<{ msg: string; kind?: string }> = [];
    const createSpy = vi.spyOn(api, 'createMyEntry');
    const onRefreshWeek = vi.fn().mockResolvedValue(undefined);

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

    const tueInput = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input')[1]!;
    tueInput.focus();
    // Half-typed HH:MM value that would trigger an invalid-duration error if blur fired
    tueInput.value = '1:';

    // Re-render with an additional draft row (forces !canPatchInPlace row rebuild)
    renderWeekGrid({
      companyId: 7,
      weekly: makeWeekly('0.00', '0.00'),
      projects: PROJECTS,
      draftRows: [
        {
          key: '1|Kundemøte|normal|true',
          project_id: 1,
          project_code: 'P1',
          project_name: 'Kundeprosjekt',
          activity: 'Kundemøte',
          entry_kind: 'normal',
          billable: true,
          byDate: {},
        },
      ],
      lockedWeek: false,
      headRow: headRow as unknown as HTMLElement,
      bodyEl: bodyEl as unknown as HTMLElement,
      footRow: footRow as unknown as HTMLElement,
      onShowBanner: (msg, kind) => banners.push({ msg, kind }),
      onRefreshWeek,
    });

    expect(createSpy).not.toHaveBeenCalled();
    expect(banners).toEqual([]);
    expect(doc.activeElement).toBe(tueInput);
    expect(tueInput.value).toBe('1:');
  });

  it('respects default_billable=false on the starter project activity preset', async () => {
    const doc = new FakeDocument();
    vi.stubGlobal('document', doc);

    const headRow = doc.createElement('tr');
    const bodyEl = doc.createElement('tbody');
    const footRow = doc.createElement('tr');
    doc.body.appendChild(bodyEl);

    const createSpy = vi
      .spyOn(api, 'createMyEntry')
      .mockResolvedValue({ id: 901, hours: '2.00', duration_seconds: 7200 } as never);

    renderWeekGrid({
      companyId: 7,
      weekly: makeWeekly('0.00', '0.00'),
      projects: [
        {
          id: 1,
          company_id: 7,
          code: 'P1',
          name: 'Intern',
          active: true,
          activities: [
            { id: 1, project_id: 1, name: 'Internmøte', default_billable: false, sort_order: 0 },
          ],
        },
      ],
      draftRows: [],
      lockedWeek: false,
      headRow: headRow as unknown as HTMLElement,
      bodyEl: bodyEl as unknown as HTMLElement,
      footRow: footRow as unknown as HTMLElement,
      onShowBanner: vi.fn(),
      onRefreshWeek: vi.fn().mockResolvedValue(undefined),
    });

    const monInput = bodyEl.querySelectorAll<FakeEl>('input.grid-cell-input')[0]!;
    monInput.value = '2';
    await monInput.dispatch('blur');
    expect(createSpy).toHaveBeenCalledWith(
      7,
      expect.objectContaining({ activity: 'Internmøte', billable: false }),
    );
  });
});
