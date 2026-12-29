import { afterEach, describe, expect, it, vi } from 'vitest';
import type { NotificationPreferences } from './api';

interface FakeInput {
  checked: boolean;
  disabled: boolean;
  value: string;
  listeners: Record<string, Array<() => void>>;
  addEventListener: (type: string, fn: () => void) => void;
  trigger: (type: string) => void;
}

function makeInput(value = ''): FakeInput {
  const listeners: Record<string, Array<() => void>> = {};
  return {
    checked: false,
    disabled: false,
    value,
    listeners,
    addEventListener(type, fn) {
      (listeners[type] ??= []).push(fn);
    },
    trigger(type) {
      for (const fn of listeners[type] ?? []) fn();
    },
  };
}

function makeEl() {
  return {
    hidden: false,
    textContent: '',
    dataset: {} as Record<string, string>,
    hasAttribute: () => false,
    setAttribute: () => undefined,
  };
}

function makePrefs(overrides: Partial<NotificationPreferences> = {}): NotificationPreferences {
  return {
    enabled: true,
    incoming_invoices: true,
    deadlines: true,
    unpaid_invoices: true,
    supplier_due_reminders: true,
    approvals: true,
    mva_threshold: true,
    time_sensitive_enabled: false,
    supplier_due_hours: [24],
    deadline_stages: ['reminder_7d'],
    unpaid_invoice_stages: ['due_today'],
    deadline_email_enabled: true,
    deadline_email_stages: ['reminder_7d', 'reminder_24h'],
    deadline_email_configured: true,
    muted_company_ids: [],
    psd2_company_ids: [],
    has_active_psd2: false,
    active_device_count: 0,
    push_configured: false,
    ...overrides,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetModules();
  vi.clearAllMocks();
});

describe('mountDeadlineEmailPrefs', () => {
  it('keeps controls disabled if initial load fails so blank defaults never overwrite server preferences', async () => {
    const getPrefs = vi.fn().mockRejectedValue(new Error('network error'));
    const updatePrefs = vi.fn();

    vi.doMock('./api', () => ({
      ApiError: class ApiError extends Error {},
      getNotificationPreferences: getPrefs,
      updateNotificationPreferences: updatePrefs,
    }));

    const badge = makeEl();
    const unconfiguredNote = makeEl();
    const statusEl = makeEl();
    const enabledInput = makeInput();
    const stagesWrap = makeEl();
    const stageInputs = [makeInput('reminder_7d'), makeInput('reminder_24h')];

    const bySelector: Record<string, unknown> = {
      '#deadline-email-badge': badge,
      '#deadline-email-unconfigured': unconfiguredNote,
      '#deadline-email-status': statusEl,
      '#deadline-email-enabled': enabledInput,
      '#deadline-email-stages-wrap': stagesWrap,
    };

    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => bySelector[sel] ?? null,
      querySelectorAll: (sel: string) =>
        sel === 'input[name="deadline-email-stage"]' ? stageInputs : [],
    });

    const { mountDeadlineEmailPrefs } = await import('./deadline_email_prefs');
    const controller = mountDeadlineEmailPrefs();
    expect(enabledInput.disabled).toBe(true);

    await controller.refresh();
    expect(enabledInput.disabled).toBe(true);
    expect(stageInputs.every((i) => i.disabled)).toBe(true);

    enabledInput.checked = true;
    enabledInput.trigger('change');
    expect(updatePrefs).not.toHaveBeenCalled();
  });

  it('ignores stale concurrent refresh responses and enables controls after latest succeeds', async () => {
    let resolveFirst!: (prefs: NotificationPreferences) => void;
    let resolveSecond!: (prefs: NotificationPreferences) => void;
    const getPrefs = vi
      .fn()
      .mockImplementationOnce(() => new Promise<NotificationPreferences>((r) => (resolveFirst = r)))
      .mockImplementationOnce(() => new Promise<NotificationPreferences>((r) => (resolveSecond = r)));

    vi.doMock('./api', () => ({
      ApiError: class ApiError extends Error {},
      getNotificationPreferences: getPrefs,
      updateNotificationPreferences: vi.fn(),
    }));

    const badge = makeEl();
    const unconfiguredNote = makeEl();
    const statusEl = makeEl();
    const enabledInput = makeInput();
    const stagesWrap = makeEl();
    const stageInputs = [makeInput('reminder_7d'), makeInput('reminder_24h')];

    const bySelector: Record<string, unknown> = {
      '#deadline-email-badge': badge,
      '#deadline-email-unconfigured': unconfiguredNote,
      '#deadline-email-status': statusEl,
      '#deadline-email-enabled': enabledInput,
      '#deadline-email-stages-wrap': stagesWrap,
    };

    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => bySelector[sel] ?? null,
      querySelectorAll: (sel: string) =>
        sel === 'input[name="deadline-email-stage"]' ? stageInputs : [],
    });

    const { mountDeadlineEmailPrefs } = await import('./deadline_email_prefs');
    const controller = mountDeadlineEmailPrefs();
    const p1 = controller.refresh();
    const p2 = controller.refresh();

    // Latest finishes first with disabled=false, then stale first finishes with enabled=true.
    resolveSecond(makePrefs({ deadline_email_enabled: false, deadline_email_stages: [] }));
    await p2;
    expect(enabledInput.checked).toBe(false);
    expect(enabledInput.disabled).toBe(false);

    resolveFirst(makePrefs({ deadline_email_enabled: true, deadline_email_stages: ['reminder_7d'] }));
    await p1;
    // Stale response must NOT overwrite newer state!
    expect(enabledInput.checked).toBe(false);
    expect(enabledInput.disabled).toBe(false);
  });

  it('prevents an overlapping refresh from overwriting or unlocking controls during an in-flight save', async () => {
    let resolveUpdate!: (prefs: NotificationPreferences) => void;
    let resolveOverlapRefresh!: (prefs: NotificationPreferences) => void;
    const getPrefs = vi
      .fn()
      .mockResolvedValueOnce(makePrefs({ deadline_email_enabled: false, deadline_email_stages: [] }))
      .mockImplementationOnce(
        () => new Promise<NotificationPreferences>((r) => (resolveOverlapRefresh = r)),
      );
    const updatePrefs = vi.fn(
      () => new Promise<NotificationPreferences>((r) => (resolveUpdate = r)),
    );

    vi.doMock('./api', () => ({
      ApiError: class ApiError extends Error {},
      getNotificationPreferences: getPrefs,
      updateNotificationPreferences: updatePrefs,
    }));

    const badge = makeEl();
    const unconfiguredNote = makeEl();
    const statusEl = makeEl();
    const enabledInput = makeInput();
    const stagesWrap = makeEl();
    const stageInputs = [makeInput('reminder_7d'), makeInput('reminder_24h')];

    const bySelector: Record<string, unknown> = {
      '#deadline-email-badge': badge,
      '#deadline-email-unconfigured': unconfiguredNote,
      '#deadline-email-status': statusEl,
      '#deadline-email-enabled': enabledInput,
      '#deadline-email-stages-wrap': stagesWrap,
    };

    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => bySelector[sel] ?? null,
      querySelectorAll: (sel: string) =>
        sel === 'input[name="deadline-email-stage"]' ? stageInputs : [],
    });

    const { mountDeadlineEmailPrefs } = await import('./deadline_email_prefs');
    const controller = mountDeadlineEmailPrefs();
    await controller.refresh();
    expect(enabledInput.disabled).toBe(false);

    // Start saving enabled=true, then trigger a concurrent refresh while save is in flight.
    enabledInput.checked = true;
    enabledInput.trigger('change');
    expect(enabledInput.disabled).toBe(true);

    const overlap = controller.refresh();
    // Overlapping refresh resolves first with stale enabled=false: must NOT overwrite or unlock!
    resolveOverlapRefresh(makePrefs({ deadline_email_enabled: false, deadline_email_stages: [] }));
    await overlap;
    expect(enabledInput.disabled).toBe(true);
    expect(enabledInput.checked).toBe(true);

    // Save finishes with enabled=true: applies saved state and unlocks controls.
    resolveUpdate(
      makePrefs({ deadline_email_enabled: true, deadline_email_stages: ['reminder_7d', 'reminder_24h'] }),
    );
    await new Promise((r) => setTimeout(r, 0));
    expect(enabledInput.disabled).toBe(false);
    expect(enabledInput.checked).toBe(true);
  });
});
