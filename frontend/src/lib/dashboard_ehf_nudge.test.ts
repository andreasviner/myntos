import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Company, PeppolStanding } from './api';

const mockGetPeppol = vi.fn();
const mockActivateCompanyEhf = vi.fn();
const mockStartConfirmAndActivateEhf = vi.fn();
const mockCompleteConfirmAndActivateEhf = vi.fn();
const mockCheckCompanyExternalReceiving = vi.fn();

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    getPeppol: (...args: unknown[]) => mockGetPeppol(...args),
  };
});

vi.mock('./ehf-setup', () => ({
  activateCompanyEhf: (...args: unknown[]) => mockActivateCompanyEhf(...args),
  startConfirmAndActivateEhf: (...args: unknown[]) => mockStartConfirmAndActivateEhf(...args),
  completeConfirmAndActivateEhf: (...args: unknown[]) => mockCompleteConfirmAndActivateEhf(...args),
  checkCompanyExternalReceiving: (...args: unknown[]) => mockCheckCompanyExternalReceiving(...args),
}));

import { createDashboardEhfNudge } from './dashboard_ehf_nudge';

function makeCompany(id: number, overrides: Partial<Company> = {}): Company {
  return {
    id,
    organization_id: 1,
    name: `Selskap ${id} AS`,
    orgnr: `91234567${id}`,
    organisation_form: 'AS',
    vat_registered: true,
    vat_registered_from: '2025-01-01',
    vat_registered_confirmed: true,
    in_foretaksregisteret: true,
    is_private: false,
    is_test: false,
    verified: true,
    role: 'eier',
    permissions: ['ledger:read', 'ledger:write', 'organization:manage'],
    ...overrides,
  } as Company;
}

function makeStanding(overrides: Partial<PeppolStanding> = {}): PeppolStanding {
  return {
    available: true,
    company_confirmed: true,
    can_send: false,
    can_receive: false,
    registered_at: null,
    receiving_enabled_at: null,
    monthly_usage: null,
    ...overrides,
  } as PeppolStanding;
}

function makeFakeElement() {
  const listeners = new Map<string, Array<() => void>>();
  const attrs = new Map<string, string>();
  return {
    hidden: false,
    disabled: false,
    textContent: '',
    dataset: {} as Record<string, string>,
    setAttribute(k: string, v: string) {
      attrs.set(k, v);
    },
    getAttribute(k: string) {
      return attrs.get(k) ?? null;
    },
    removeAttribute(k: string) {
      attrs.delete(k);
    },
    addEventListener(ev: string, fn: () => void) {
      const list = listeners.get(ev) ?? [];
      list.push(fn);
      listeners.set(ev, list);
    },
    click() {
      for (const fn of listeners.get('click') ?? []) fn();
    },
  };
}

describe('dashboard_ehf_nudge concurrency and stale-company guards', () => {
  const nodes = new Map<string, ReturnType<typeof makeFakeElement>>();

  beforeEach(() => {
    nodes.clear();
    for (const id of [
      'ehf-nudge',
      'ehf-nudge-title',
      'ehf-nudge-text',
      'ehf-nudge-conflict',
      'ehf-nudge-status',
      'ehf-nudge-activate',
      'ehf-nudge-send-only',
      'ehf-nudge-dismiss',
      'ehf-nudge-address',
    ]) {
      nodes.set(`#${id}`, makeFakeElement());
    }
    vi.stubGlobal('document', {
      querySelector: (sel: string) => nodes.get(sel) ?? null,
    });
    vi.stubGlobal('window', {
      localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
      sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    });
    mockGetPeppol.mockReset();
    mockActivateCompanyEhf.mockReset();
    mockStartConfirmAndActivateEhf.mockReset();
    mockCompleteConfirmAndActivateEhf.mockReset();
    mockCheckCompanyExternalReceiving.mockReset();
    mockCheckCompanyExternalReceiving.mockResolvedValue('taken');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('disables both EHF action buttons while in flight and ignores concurrent clicks', async () => {
    const company1 = makeCompany(1);
    const pageStatus = makeFakeElement();
    mockGetPeppol.mockResolvedValue(makeStanding());

    let resolveActivation!: (value: unknown) => void;
    mockActivateCompanyEhf.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveActivation = resolve;
        }),
    );

    const ctrl = createDashboardEhfNudge({
      getActiveCompany: () => company1,
      onCompanyConfirmed: vi.fn(),
      getPageStatus: () => pageStatus as unknown as HTMLParagraphElement,
    });
    ctrl.wire();
    ctrl.loadForCompany(company1, null);
    await Promise.resolve();
    await Promise.resolve();

    const activateBtn = nodes.get('#ehf-nudge-activate')!;
    const sendOnlyBtn = nodes.get('#ehf-nudge-send-only')!;

    activateBtn.click();
    expect(activateBtn.disabled).toBe(true);
    expect(sendOnlyBtn.disabled).toBe(true);

    // Clicking the second button while first activation is in flight must be ignored.
    sendOnlyBtn.click();
    expect(mockActivateCompanyEhf).toHaveBeenCalledTimes(1);

    resolveActivation({
      standing: makeStanding({ can_send: true, can_receive: true }),
      receivingConflictFallback: false,
      conflictMessage: null,
    });
    await new Promise((r) => setTimeout(r, 0));

    expect(activateBtn.disabled).toBe(false);
    expect(sendOnlyBtn.disabled).toBe(false);
  });

  it('drops stale activation response if active company changed while request was in flight', async () => {
    const company1 = makeCompany(1);
    const company2 = makeCompany(2);
    let active: Company = company1;
    const pageStatus = makeFakeElement();
    mockGetPeppol.mockResolvedValue(makeStanding());

    let resolveActivation!: (value: unknown) => void;
    mockActivateCompanyEhf.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveActivation = resolve;
        }),
    );

    const ctrl = createDashboardEhfNudge({
      getActiveCompany: () => active,
      onCompanyConfirmed: vi.fn(),
      getPageStatus: () => pageStatus as unknown as HTMLParagraphElement,
    });
    ctrl.wire();
    ctrl.loadForCompany(company1, null);
    await Promise.resolve();
    await Promise.resolve();

    nodes.get('#ehf-nudge-activate')!.click();

    // Switch company before activation resolves.
    active = company2;
    ctrl.reset();

    resolveActivation({
      standing: makeStanding({ can_send: true, can_receive: true }),
      receivingConflictFallback: false,
      conflictMessage: null,
    });
    await new Promise((r) => setTimeout(r, 0));

    // Page status for company 2 must never receive company 1's activation outcome.
    expect(pageStatus.textContent).toBe('');
    expect(nodes.get('#ehf-nudge')!.hidden).toBe(true);
  });

  it('keeps nudge hidden and ignores clicks while pending ID-porten completion is in flight', async () => {
    const company1 = makeCompany(1, { verified: false });
    const pageStatus = makeFakeElement();
    mockGetPeppol.mockResolvedValue(makeStanding({ company_confirmed: false }));

    let resolvePending!: (value: unknown) => void;
    mockCompleteConfirmAndActivateEhf.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvePending = resolve;
        }),
    );

    const sessionStore = new Map<string, string>([
      [
        'myntos.ehf-oppsett',
        JSON.stringify({ companyId: 1, mode: 'send_and_receive', page: '/' }),
      ],
    ]);
    vi.stubGlobal('window', {
      localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
      sessionStorage: {
        getItem: (k: string) => sessionStore.get(k) ?? null,
        setItem: (k: string, v: string) => sessionStore.set(k, v),
        removeItem: (k: string) => sessionStore.delete(k),
      },
    });

    const ctrl = createDashboardEhfNudge({
      getActiveCompany: () => company1,
      onCompanyConfirmed: vi.fn(),
      getPageStatus: () => pageStatus as unknown as HTMLParagraphElement,
    });
    ctrl.wire();
    ctrl.loadForCompany(company1, null);
    await Promise.resolve();
    await Promise.resolve();

    // First-run visibility update fires while ID-porten completion is still running:
    // the card must stay hidden and clicks must not start a duplicate activation.
    ctrl.setSuppressed(false);
    expect(nodes.get('#ehf-nudge')!.hidden).toBe(true);
    nodes.get('#ehf-nudge-activate')!.click();
    expect(mockStartConfirmAndActivateEhf).not.toHaveBeenCalled();
    expect(mockActivateCompanyEhf).not.toHaveBeenCalled();

    resolvePending({
      status: 'done',
      company: makeCompany(1, { verified: true }),
      activation: {
        standing: makeStanding({ company_confirmed: true, can_send: true, can_receive: true }),
        receivingConflictFallback: false,
        conflictMessage: null,
      },
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(nodes.get('#ehf-nudge')!.hidden).toBe(true);
  });

  it('clears inFlight on reset and prevents stale company finally from clobbering company 2', async () => {
    const company1 = makeCompany(1);
    const company2 = makeCompany(2);
    let active: Company = company1;
    const pageStatus = makeFakeElement();
    mockGetPeppol.mockResolvedValue(makeStanding());

    let resolveCompany1!: (value: unknown) => void;
    let resolveCompany2!: (value: unknown) => void;
    mockActivateCompanyEhf
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveCompany1 = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveCompany2 = resolve;
          }),
      );

    const ctrl = createDashboardEhfNudge({
      getActiveCompany: () => active,
      onCompanyConfirmed: vi.fn(),
      getPageStatus: () => pageStatus as unknown as HTMLParagraphElement,
    });
    ctrl.wire();
    ctrl.loadForCompany(company1, null);
    await Promise.resolve();
    await Promise.resolve();

    const activateBtn = nodes.get('#ehf-nudge-activate')!;
    activateBtn.click();
    expect(activateBtn.disabled).toBe(true);

    // Switch to company 2 while company 1 activation is still in flight.
    active = company2;
    ctrl.loadForCompany(company2, null);
    await Promise.resolve();
    await Promise.resolve();

    // Company 2 buttons must be re-enabled and interactive.
    expect(activateBtn.disabled).toBe(false);
    activateBtn.click();
    expect(mockActivateCompanyEhf).toHaveBeenCalledTimes(2);
    expect(activateBtn.disabled).toBe(true);

    // Stale company 1 activation resolves: must NOT re-enable company 2's disabled button.
    resolveCompany1({
      standing: makeStanding({ can_send: true, can_receive: true }),
      receivingConflictFallback: false,
      conflictMessage: null,
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(activateBtn.disabled).toBe(true);

    // Now resolve company 2 activation.
    resolveCompany2({
      standing: makeStanding({ can_send: true, can_receive: true }),
      receivingConflictFallback: false,
      conflictMessage: null,
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(activateBtn.disabled).toBe(false);
  });

  it('fails closed on click if active company lacks organization:manage', async () => {
    const manager = makeCompany(1);
    const reader = makeCompany(1, { role: 'leser', permissions: ['ledger:read'] });
    let active: Company = manager;
    const pageStatus = makeFakeElement();
    mockGetPeppol.mockResolvedValue(makeStanding());

    const ctrl = createDashboardEhfNudge({
      getActiveCompany: () => active,
      onCompanyConfirmed: vi.fn(),
      getPageStatus: () => pageStatus as unknown as HTMLParagraphElement,
    });
    ctrl.wire();
    ctrl.loadForCompany(manager, null);
    await Promise.resolve();
    await Promise.resolve();

    active = reader;
    nodes.get('#ehf-nudge-activate')!.click();
    expect(mockActivateCompanyEhf).not.toHaveBeenCalled();
  });
});
