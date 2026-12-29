import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, api, type ManagerTimesheetPeriod } from './api';
import {
  QUEUE_PAGE_SIZE,
  createApprovalDialogsController,
  renderApprovalQueue,
  selectApprovalQueueSlice,
} from './approval_queue';

function makePeriod(id: number, status: ManagerTimesheetPeriod['status']): ManagerTimesheetPeriod {
  return {
    id,
    company_id: 1,
    employee_id: id,
    employee_name: `Ansatt ${id}`,
    period_start: '2026-12-01',
    period_end: '2026-12-07',
    status,
    submitted_at: '2026-12-07T16:00:00Z',
    reviewed_at: null,
    reject_reason: null,
    hours: {
      total_worked_hours: '37.50',
      total_worked_duration_seconds: 135000,
      normal_hours: '37.50',
      overtime_50_hours: '0.00',
      overtime_100_hours: '0.00',
      billable_hours: '37.50',
      non_billable_hours: '0.00',
    },
  } as unknown as ManagerTimesheetPeriod;
}

describe('selectApprovalQueueSlice', () => {
  it('sorts waiting (innsendt) periods ahead of historical rows so none are cut off at 40', () => {
    const periods: ManagerTimesheetPeriod[] = [
      // 42 historical approved rows arriving first from the server
      ...Array.from({ length: 42 }, (_, i) => makePeriod(i + 1, 'godkjent')),
      // 5 older waiting periods that previously disappeared past index 40
      ...Array.from({ length: 5 }, (_, i) => makePeriod(100 + i, 'innsendt')),
    ];

    const slice = selectApprovalQueueSlice(periods, QUEUE_PAGE_SIZE);
    expect(slice.pendingCount).toBe(5);
    expect(slice.totalCount).toBe(47);
    expect(slice.visible).toHaveLength(40);
    expect(slice.hiddenCount).toBe(7);
    // All 5 waiting periods are at the very top of visible!
    expect(slice.visible.slice(0, 5).map((p) => p.status)).toEqual([
      'innsendt',
      'innsendt',
      'innsendt',
      'innsendt',
      'innsendt',
    ]);
  });

  it('always displays every pending timesheet even when more than 40 are waiting simultaneously', () => {
    const periods: ManagerTimesheetPeriod[] = [
      ...Array.from({ length: 45 }, (_, i) => makePeriod(i + 1, 'innsendt')),
      ...Array.from({ length: 10 }, (_, i) => makePeriod(200 + i, 'godkjent')),
    ];

    const slice = selectApprovalQueueSlice(periods, QUEUE_PAGE_SIZE);
    expect(slice.pendingCount).toBe(45);
    expect(slice.visible).toHaveLength(45);
    expect(slice.visible.every((p) => p.status === 'innsendt')).toBe(true);
    expect(slice.hiddenCount).toBe(10);

    const expanded = selectApprovalQueueSlice(periods, slice.totalCount);
    expect(expanded.visible).toHaveLength(55);
    expect(expanded.hiddenCount).toBe(0);
  });
});

describe('renderApprovalQueue select-all checkbox state', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function makeNode(tag: string) {
    const node: Record<string, unknown> = {
      tagName: tag.toUpperCase(),
      className: '',
      textContent: '',
      hidden: false,
      disabled: false,
      checked: false,
      indeterminate: false,
      value: '',
      dataset: {} as Record<string, string>,
      children: [] as Record<string, unknown>[],
      appendChild(c: Record<string, unknown>) {
        (this.children as Record<string, unknown>[]).push(c);
        return c;
      },
      append(...nodes: Record<string, unknown>[]) {
        (this.children as Record<string, unknown>[]).push(...nodes);
      },
      replaceChildren(...nodes: Record<string, unknown>[]) {
        this.children = [...nodes];
      },
      setAttribute: vi.fn(),
      querySelectorAll(sel: string) {
        const out: Record<string, unknown>[] = [];
        const walk = (n: Record<string, unknown>) => {
          for (const c of (n.children as Record<string, unknown>[]) ?? []) {
            if (sel === '.chk-period' && c.className === 'chk-period') out.push(c);
            walk(c);
          }
        };
        walk(this);
        return out;
      },
    };
    return node;
  }

  it('disables select-all when no pending rows exist and syncs indeterminate/checked on row toggles', () => {
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeNode(tag),
      createTextNode: (text: string) => ({ textContent: text }),
    });

    const bodyEl = makeNode('tbody');
    const footerEl = makeNode('div');
    const pendingBadgeEl = makeNode('span');
    const bulkBtnEl = makeNode('button');
    const selectAllEl = makeNode('input');

    // Only approved rows -> select-all must be disabled
    renderApprovalQueue({
      companyId: 1,
      periods: [makePeriod(1, 'godkjent')],
      visibleLimit: QUEUE_PAGE_SIZE,
      bodyEl: bodyEl as unknown as HTMLElement,
      footerEl: footerEl as unknown as HTMLElement,
      pendingBadgeEl: pendingBadgeEl as unknown as HTMLElement,
      bulkBtnEl: bulkBtnEl as unknown as HTMLButtonElement,
      selectAllCheckboxEl: selectAllEl as unknown as HTMLInputElement,
      onShowBanner: vi.fn(),
      onReloadQueueAndWeek: vi.fn().mockResolvedValue(undefined),
      onOpenRejectDialog: vi.fn(),
      onOpenPayrollDialog: vi.fn(),
      onChangeVisibleLimit: vi.fn(),
    });
    expect(selectAllEl.disabled).toBe(true);
    expect(selectAllEl.checked).toBe(false);

    // Two pending rows -> partial selection sets indeterminate, full selection checks select-all
    renderApprovalQueue({
      companyId: 1,
      periods: [makePeriod(1, 'innsendt'), makePeriod(2, 'innsendt')],
      visibleLimit: QUEUE_PAGE_SIZE,
      bodyEl: bodyEl as unknown as HTMLElement,
      footerEl: footerEl as unknown as HTMLElement,
      pendingBadgeEl: pendingBadgeEl as unknown as HTMLElement,
      bulkBtnEl: bulkBtnEl as unknown as HTMLButtonElement,
      selectAllCheckboxEl: selectAllEl as unknown as HTMLInputElement,
      onShowBanner: vi.fn(),
      onReloadQueueAndWeek: vi.fn().mockResolvedValue(undefined),
      onOpenRejectDialog: vi.fn(),
      onOpenPayrollDialog: vi.fn(),
      onChangeVisibleLimit: vi.fn(),
    });
    expect(selectAllEl.disabled).toBe(false);
    const checks = (bodyEl.querySelectorAll as (s: string) => Record<string, unknown>[])('.chk-period');
    expect(checks).toHaveLength(2);

    checks[0]!.checked = true;
    (checks[0]!.onchange as () => void)();
    expect(selectAllEl.checked).toBe(false);
    expect(selectAllEl.indeterminate).toBe(true);

    checks[1]!.checked = true;
    (checks[1]!.onchange as () => void)();
    expect(selectAllEl.checked).toBe(true);
    expect(selectAllEl.indeterminate).toBe(false);
  });

  it('keeps bulk-approve disabled while dataset.busy is set and preserves in-flight row approval state across re-renders', async () => {
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeNode(tag),
      createTextNode: (text: string) => ({ textContent: text }),
    });

    let resolveApprove!: (p: ManagerTimesheetPeriod) => void;
    vi.spyOn(api, 'approvePeriod').mockImplementationOnce(
      () =>
        new Promise((res) => {
          resolveApprove = res;
        }),
    );

    const bodyEl = makeNode('tbody');
    const footerEl = makeNode('div');
    const pendingBadgeEl = makeNode('span');
    const bulkBtnEl = makeNode('button');
    (bulkBtnEl.dataset as Record<string, string>).busy = 'true';
    const selectAllEl = makeNode('input');

    const renderParams = {
      companyId: 7,
      periods: [makePeriod(10, 'innsendt')],
      visibleLimit: QUEUE_PAGE_SIZE,
      bodyEl: bodyEl as unknown as HTMLElement,
      footerEl: footerEl as unknown as HTMLElement,
      pendingBadgeEl: pendingBadgeEl as unknown as HTMLElement,
      bulkBtnEl: bulkBtnEl as unknown as HTMLButtonElement,
      selectAllCheckboxEl: selectAllEl as unknown as HTMLInputElement,
      onShowBanner: vi.fn(),
      onReloadQueueAndWeek: vi.fn().mockResolvedValue(undefined),
      onOpenRejectDialog: vi.fn(),
      onOpenPayrollDialog: vi.fn(),
      onChangeVisibleLimit: vi.fn(),
    };

    renderApprovalQueue(renderParams);
    expect(bulkBtnEl.disabled).toBe(true);
    expect(bulkBtnEl.textContent).toBe('Godkjenner …');

    // Toggling row checkbox while bulk-approve is in flight must not re-enable bulk button
    const chk = (bodyEl.querySelectorAll as (s: string) => Record<string, unknown>[])('.chk-period')[0]!;
    chk.checked = true;
    (chk.onchange as () => void)();
    expect(bulkBtnEl.disabled).toBe(true);
    expect(bulkBtnEl.textContent).toBe('Godkjenner …');

    // Find the Approve button and start an in-flight single-row approval
    const findButtons = (n: Record<string, unknown>): Record<string, unknown>[] => {
      const out: Record<string, unknown>[] = [];
      if (n.tagName === 'BUTTON') out.push(n);
      for (const c of (n.children as Record<string, unknown>[]) ?? []) out.push(...findButtons(c));
      return out;
    };
    const appBtn = findButtons(bodyEl)[0]!;
    const approvePromise = (appBtn.onclick as () => Promise<void>)();
    expect(appBtn.disabled).toBe(true);

    // Re-rendering (e.g. LANG_EVENT or pagination) must keep the row's Approve button disabled
    renderApprovalQueue(renderParams);
    const appBtnAfterRerender = findButtons(bodyEl)[0]!;
    expect(appBtnAfterRerender.disabled).toBe(true);

    resolveApprove(makePeriod(10, 'godkjent'));
    await approvePromise;
  });

  it('surfaces rejectPeriod failure on page banner when reject-dialog was closed with Escape mid-flight', async () => {
    const els = new Map<string, Record<string, unknown>>();
    const makeDialogEl = (id: string) => {
      const listeners = new Map<string, Array<() => void>>();
      const el: Record<string, unknown> = {
        id,
        open: false,
        hidden: false,
        disabled: false,
        value: '',
        textContent: '',
        focus: vi.fn(),
        addEventListener: (type: string, fn: () => void) => {
          const list = listeners.get(type) ?? [];
          list.push(fn);
          listeners.set(type, list);
        },
        showModal() {
          this.open = true;
        },
        close() {
          this.open = false;
          for (const fn of listeners.get('close') ?? []) fn();
        },
      };
      els.set(id, el);
      return el;
    };
    for (const id of [
      'reject-dialog',
      'payroll-dialog',
      'btn-reject-cancel',
      'reject-form',
      'reject-reason',
      'reject-dialog-err',
      'btn-reject-confirm',
      'reject-dialog-meta',
      'btn-payroll-cancel',
      'payroll-form',
      'btn-payroll-confirm',
      'payroll-dialog-meta',
    ]) {
      makeDialogEl(id);
    }
    vi.stubGlobal('document', {
      getElementById: (id: string) => els.get(id) ?? null,
    });

    let rejectApi!: (err: unknown) => void;
    vi.spyOn(api, 'rejectPeriod').mockImplementationOnce(
      () =>
        new Promise((_res, rej) => {
          rejectApi = rej;
        }),
    );

    const onShowBanner = vi.fn();
    const ctrl = createApprovalDialogsController({
      getCompanyId: () => 5,
      onShowBanner,
      onReloadQueueAndWeek: vi.fn().mockResolvedValue(undefined),
    });

    ctrl.openRejectDialog(makePeriod(21, 'innsendt'));
    els.get('reject-reason')!.value = 'Mangler timer tirsdag';
    const submitPromise = (
      els.get('reject-form')!.onsubmit as (ev: { preventDefault: () => void }) => Promise<void>
    )({ preventDefault: vi.fn() });

    // User presses Escape while request is in flight, closing the dialog
    (els.get('reject-dialog')!.close as () => void)();
    expect(els.get('reject-dialog')!.open).toBe(false);

    // Attempting to open another reject dialog while in flight must be ignored
    ctrl.openRejectDialog(makePeriod(22, 'innsendt'));
    expect(els.get('reject-dialog')!.open).toBe(false);

    rejectApi(new ApiError(409, 'Allerede behandlet.', 'conflict'));
    await submitPromise;

    expect(onShowBanner).toHaveBeenCalledWith('Allerede behandlet.', 'err');
    expect(els.get('btn-reject-confirm')!.disabled).toBe(false);
  });
});
