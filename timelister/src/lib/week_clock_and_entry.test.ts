import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, type Company, type SelfActiveClock, type SelfTimeEntry } from './api';
import { createWeekClockAndEntryController } from './week_clock_and_entry';

interface FakeNode {
  textContent: string;
}

interface FakeElement {
  id: string;
  tagName: string;
  hidden: boolean;
  disabled: boolean;
  textContent: string;
  value: string;
  checked: boolean;
  children: FakeNode[];
  listeners: Map<string, Array<(ev: unknown) => unknown>>;
  attributes: Map<string, string>;
  setAttribute: (k: string, v: string) => void;
  addEventListener: (type: string, fn: (ev: unknown) => unknown) => void;
  click: () => Promise<void>;
  submit: () => Promise<void>;
  replaceChildren: (...nodes: FakeNode[]) => void;
  focus: ReturnType<typeof vi.fn>;
}

function makeEl(id = '', tagName = 'DIV'): FakeElement {
  return {
    id,
    tagName,
    hidden: false,
    disabled: false,
    textContent: '',
    value: '',
    checked: false,
    children: [],
    listeners: new Map(),
    attributes: new Map(),
    setAttribute(k: string, v: string) {
      this.attributes.set(k, v);
    },
    addEventListener(type: string, fn: (ev: unknown) => unknown) {
      const list = this.listeners.get(type) ?? [];
      list.push(fn);
      this.listeners.set(type, list);
    },
    async click() {
      for (const fn of this.listeners.get('click') ?? []) {
        await fn({});
      }
    },
    async submit() {
      for (const fn of this.listeners.get('submit') ?? []) {
        await fn({ preventDefault: vi.fn() });
      }
    },
    replaceChildren(...nodes: FakeNode[]) {
      this.children = [...nodes];
    },
    focus: vi.fn(),
  };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function buildClockDom() {
  const ids = [
    'clock-display',
    'clock-meta',
    'clock-start-controls',
    'clock-running-controls',
    'clock-project',
    'clock-activity',
    'clock-kind',
    'clock-stop-break',
    'btn-clock-start',
    'btn-clock-pause',
    'btn-clock-resume',
    'btn-clock-stop',
    'qe-project',
    'qe-date',
    'qe-activity',
    'qe-kind',
    'qe-hours',
    'qe-start',
    'qe-end',
    'qe-break',
    'qe-desc',
    'qe-billable',
    'qe-preview',
    'btn-qe-submit',
    'quick-entry-form',
    'sum-from',
    'sum-to',
    'btn-export-csv',
  ];
  const elements = new Map<string, FakeElement>();
  for (const id of ids) elements.set(id, makeEl(id));
  elements.get('btn-clock-start')!.textContent = '▶ Start';
  elements.get('btn-clock-pause')!.textContent = '⏸ Pause';
  elements.get('btn-clock-resume')!.textContent = '▶ Gjenoppta';
  elements.get('btn-clock-stop')!.textContent = '⏹ Stopp og lagre';
  elements.get('btn-qe-submit')!.textContent = 'Lagre timeregistrering';
  elements.get('clock-stop-break')!.value = '0';
  elements.get('qe-break')!.value = '30';
  elements.get('qe-kind')!.value = 'normal';
  elements.get('qe-billable')!.checked = true;

  const winListeners = new Map<string, Array<() => void>>();
  const docListeners = new Map<string, Array<() => void>>();
  const clearIntervalSpy = vi.fn();

  vi.stubGlobal('window', {
    setInterval: vi.fn(() => 99),
    clearInterval: clearIntervalSpy,
    setTimeout: vi.fn(() => 1),
    addEventListener: (type: string, fn: () => void) => {
      const list = winListeners.get(type) ?? [];
      list.push(fn);
      winListeners.set(type, list);
    },
  });
  vi.stubGlobal('document', {
    hidden: false,
    getElementById: (id: string) => elements.get(id) ?? null,
    createElement: (tag: string) => makeEl('', tag.toUpperCase()),
    createTextNode: (text: string): FakeNode => ({ textContent: text }),
    addEventListener: (type: string, fn: () => void) => {
      const list = docListeners.get(type) ?? [];
      list.push(fn);
      docListeners.set(type, list);
    },
  });

  return { elements, winListeners, docListeners, clearIntervalSpy };
}

const COMPANY: Company = {
  id: 42,
  organization_id: 1,
  orgnr: '999888777',
  name: 'Fjordbygg AS',
  verified: true,
  ki_enabled: false,
  agent_access_enabled: false,
  role: 'ansatt',
  permissions: ['time:self:read', 'time:self:write'],
};

const RUNNING_CLOCK: SelfActiveClock = {
  id: 7,
  company_id: 42,
  project_id: 10,
  project_code: 'P10',
  project_name: 'Prosjekt Nord',
  activity: 'Utvikling',
  description: '',
  billable: true,
  entry_kind: 'normal',
  started_at: '2026-07-01T08:00:00Z',
  paused_at: null,
  paused_seconds: 0,
  elapsed_seconds: 1800,
  is_paused: false,
};

const PAUSED_CLOCK: SelfActiveClock = {
  ...RUNNING_CLOCK,
  paused_at: '2026-07-01T08:30:00Z',
  is_paused: true,
};

const STOPPED_ENTRY: SelfTimeEntry = {
  id: 99,
  company_id: 42,
  project_id: 10,
  project_code: 'P10',
  project_name: 'Prosjekt Nord',
  worked_on: '2026-07-01',
  hours: '0.50',
  duration_seconds: 1800,
  started_at: '2026-07-01T08:00:00Z',
  ended_at: '2026-07-01T08:30:00Z',
  break_minutes: 0,
  activity: 'Utvikling',
  description: '',
  billable: true,
  entry_kind: 'normal',
  locked: false,
  timesheet_period_id: null,
  created_at: '2026-07-01T08:30:00Z',
};

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('week_clock_and_entry shared clock busy guard', () => {
  it('disables all clock buttons and blocks Stop while Pause is in flight', async () => {
    const { elements } = buildClockDom();
    const onShowBanner = vi.fn();
    const onRefreshWeek = vi.fn().mockResolvedValue(undefined);

    vi.spyOn(api, 'getMyClock').mockResolvedValue({ company_id: COMPANY.id, clock: RUNNING_CLOCK });
    const pauseDef = deferred<SelfActiveClock>();
    const pauseSpy = vi.spyOn(api, 'pauseMyClock').mockReturnValue(pauseDef.promise);
    const stopSpy = vi.spyOn(api, 'stopMyClock').mockResolvedValue(STOPPED_ENTRY);

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek,
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();
    await ctrl.refreshClock();

    // Trigger Pause (does not resolve yet).
    const pauseClick = elements.get('btn-clock-pause')!.click();

    expect(pauseSpy).toHaveBeenCalledTimes(1);
    expect(elements.get('btn-clock-start')!.disabled).toBe(true);
    expect(elements.get('btn-clock-pause')!.disabled).toBe(true);
    expect(elements.get('btn-clock-resume')!.disabled).toBe(true);
    expect(elements.get('btn-clock-stop')!.disabled).toBe(true);

    // Concurrent Stop click while Pause is in flight must be ignored.
    await elements.get('btn-clock-stop')!.click();
    expect(stopSpy).not.toHaveBeenCalled();

    pauseDef.resolve(PAUSED_CLOCK);
    await pauseClick;

    expect(elements.get('btn-clock-pause')!.hidden).toBe(true);
    expect(elements.get('btn-clock-resume')!.hidden).toBe(false);
    expect(elements.get('btn-clock-start')!.disabled).toBe(false);
    expect(elements.get('btn-clock-pause')!.disabled).toBe(false);
    expect(elements.get('btn-clock-resume')!.disabled).toBe(false);
    expect(elements.get('btn-clock-stop')!.disabled).toBe(false);
  });

  it('blocks Pause while Stop is in flight so stopped clock cannot be resurrected', async () => {
    const { elements } = buildClockDom();
    const onShowBanner = vi.fn();
    const onRefreshWeek = vi.fn().mockResolvedValue(undefined);

    vi.spyOn(api, 'getMyClock').mockResolvedValue({ company_id: COMPANY.id, clock: RUNNING_CLOCK });
    const stopDef = deferred<SelfTimeEntry>();
    const stopSpy = vi.spyOn(api, 'stopMyClock').mockReturnValue(stopDef.promise);
    const pauseSpy = vi.spyOn(api, 'pauseMyClock').mockResolvedValue(PAUSED_CLOCK);

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek,
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();
    await ctrl.refreshClock();

    elements.get('clock-stop-break')!.value = '15';
    const stopClick = elements.get('btn-clock-stop')!.click();
    expect(stopSpy).toHaveBeenCalledWith(COMPANY.id, { break_minutes: 15 });
    expect(elements.get('btn-clock-pause')!.disabled).toBe(true);

    // Clicking Pause while Stop is still pending must NOT fire pauseMyClock.
    await elements.get('btn-clock-pause')!.click();
    expect(pauseSpy).not.toHaveBeenCalled();

    stopDef.resolve(STOPPED_ENTRY);
    await stopClick;

    expect(elements.get('clock-display')!.textContent).toBe('00:00:00');
    expect(elements.get('clock-stop-break')!.value).toBe('0');
    expect(elements.get('clock-start-controls')!.hidden).toBe(false);
    expect(elements.get('clock-running-controls')!.hidden).toBe(true);
    expect(elements.get('btn-clock-stop')!.disabled).toBe(false);
    expect(elements.get('btn-clock-stop')!.textContent).toBe('⏹ Stopp og lagre');
    expect(onRefreshWeek).toHaveBeenCalledTimes(1);
  });

  it('re-enables all clock controls when a clock mutation fails', async () => {
    const { elements } = buildClockDom();
    const onShowBanner = vi.fn();

    vi.spyOn(api, 'getMyClock').mockResolvedValue({ company_id: COMPANY.id, clock: RUNNING_CLOCK });
    vi.spyOn(api, 'pauseMyClock').mockRejectedValue(
      new ApiError(503, 'Nettverksfeil', 'server_error'),
    );

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek: vi.fn().mockResolvedValue(undefined),
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();
    await ctrl.refreshClock();

    await elements.get('btn-clock-pause')!.click();

    expect(onShowBanner).toHaveBeenCalledWith('Nettverksfeil', 'err');
    expect(elements.get('btn-clock-start')!.disabled).toBe(false);
    expect(elements.get('btn-clock-pause')!.disabled).toBe(false);
    expect(elements.get('btn-clock-resume')!.disabled).toBe(false);
    expect(elements.get('btn-clock-stop')!.disabled).toBe(false);
  });

  it('validates clock-stop break minutes and cleans up the interval on pagehide', async () => {
    const { elements, winListeners, clearIntervalSpy } = buildClockDom();
    const onShowBanner = vi.fn();

    vi.spyOn(api, 'getMyClock').mockResolvedValue({ company_id: COMPANY.id, clock: RUNNING_CLOCK });
    const stopSpy = vi.spyOn(api, 'stopMyClock').mockResolvedValue(STOPPED_ENTRY);

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek: vi.fn().mockResolvedValue(undefined),
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();
    await ctrl.refreshClock();

    for (const invalid of ['15.5', '-5', '500', 'abc']) {
      elements.get('clock-stop-break')!.value = invalid;
      await elements.get('btn-clock-stop')!.click();
    }
    expect(stopSpy).not.toHaveBeenCalled();
    expect(onShowBanner).toHaveBeenCalledTimes(4);

    // pagehide stops the running clock interval
    for (const fn of winListeners.get('pagehide') ?? []) fn();
    expect(clearIntervalSpy).toHaveBeenCalledWith(99);
  });

  it('validates quick entry project/range, avoids phantom break_minutes on explicit hours, and clears from-to', async () => {
    const { elements } = buildClockDom();
    const onShowBanner = vi.fn();
    const createSpy = vi.spyOn(api, 'createMyEntry').mockResolvedValue(STOPPED_ENTRY);

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek: vi.fn().mockResolvedValue(undefined),
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();

    // Missing project must be rejected client-side
    elements.get('qe-project')!.value = '';
    elements.get('qe-date')!.value = '2026-07-01';
    elements.get('qe-hours')!.value = '7,5';
    await elements.get('quick-entry-form')!.submit();
    expect(createSpy).not.toHaveBeenCalled();

    // Explicit hours must send break_minutes: 0 even though qe-break defaults to 30
    elements.get('qe-project')!.value = '10';
    elements.get('qe-activity')!.value = 'Utvikling';
    elements.get('qe-break')!.value = '30';
    elements.get('qe-start')!.value = '08:00';
    elements.get('qe-end')!.value = '16:00';
    await elements.get('quick-entry-form')!.submit();
    expect(createSpy).toHaveBeenCalledWith(
      COMPANY.id,
      expect.objectContaining({ hours: '7.50', break_minutes: 0 }),
    );
    expect(elements.get('qe-start')!.value).toBe('');
    expect(elements.get('qe-end')!.value).toBe('');

    // Start/end range where break >= gross duration must be rejected before POST
    createSpy.mockClear();
    elements.get('qe-hours')!.value = '';
    elements.get('qe-start')!.value = '08:00';
    elements.get('qe-end')!.value = '08:20';
    elements.get('qe-break')!.value = '30';
    await elements.get('quick-entry-form')!.submit();
    expect(createSpy).not.toHaveBeenCalled();
  });

  it('rejects empty or inverted CSV export date ranges before calling the API', async () => {
    const { elements } = buildClockDom();
    const onShowBanner = vi.fn();
    const csvSpy = vi.spyOn(api, 'downloadMySummaryCsv');

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek: vi.fn().mockResolvedValue(undefined),
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();

    elements.get('sum-from')!.value = '';
    elements.get('sum-to')!.value = '2026-07-31';
    await elements.get('btn-export-csv')!.click();

    elements.get('sum-from')!.value = '2026-07-31';
    elements.get('sum-to')!.value = '2026-07-01';
    await elements.get('btn-export-csv')!.click();

    expect(csvSpy).not.toHaveBeenCalled();
    expect(onShowBanner).toHaveBeenCalledTimes(2);
  });

  it('shows localized fallback instead of raw JS Error text on unexpected runtime failure', async () => {
    const { elements } = buildClockDom();
    const onShowBanner = vi.fn();
    vi.spyOn(api, 'getMyClock').mockResolvedValue({ company_id: COMPANY.id, clock: RUNNING_CLOCK });
    vi.spyOn(api, 'pauseMyClock').mockRejectedValue(new TypeError('Cannot read internal secret'));

    const ctrl = createWeekClockAndEntryController({
      getCompany: () => COMPANY,
      onShowBanner,
      onRefreshWeek: vi.fn().mockResolvedValue(undefined),
      onSelectWorkedDate: vi.fn(),
    });
    ctrl.wireEvents();
    await ctrl.refreshClock();

    await elements.get('btn-clock-pause')!.click();
    expect(onShowBanner).toHaveBeenCalledWith('Kunne ikke pause.', 'err');
  });
});
