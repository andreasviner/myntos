import { afterEach, describe, expect, it, vi } from 'vitest';
import type { OrgSearchMatch } from '../orgsearch';
import { isWebhookOnlyProvider } from './commerce_connectors_dialog';
import { rememberConfirm, takeConfirm } from './state';
import { filterVisibleOrgSearchMatches } from './tabs_oppsett';

function fakeStorage() {
  const map = new Map<string, string>();
  return {
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
    clear: () => map.clear(),
    key: (index: number) => [...map.keys()][index] ?? null,
    get length() {
      return map.size;
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('rememberConfirm / takeConfirm', () => {
  it('reads a positive integer once and clears storage afterwards', () => {
    const sessionStorage = fakeStorage();
    vi.stubGlobal('window', { sessionStorage });

    rememberConfirm(42);
    expect(takeConfirm()).toBe(42);
    expect(takeConfirm()).toBeNull();
  });

  it('rejects malformed, empty, zero, or negative sessionStorage values', () => {
    const sessionStorage = fakeStorage();
    vi.stubGlobal('window', { sessionStorage });

    for (const bad of ['', 'abc', '0', '-5', '3.14']) {
      sessionStorage.setItem('myntos.bekreft-selskap', bad);
      expect(takeConfirm()).toBeNull();
      expect(sessionStorage.getItem('myntos.bekreft-selskap')).toBeNull();
    }
  });
});

describe('isWebhookOnlyProvider', () => {
  it('identifies webhook-only connectors by capability rather than hardcoded slug names', () => {
    expect(isWebhookOnlyProvider({ category: 'webhook', auth_modes: ['webhook'] })).toBe(true);
    expect(isWebhookOnlyProvider({ category: 'kassasystem', auth_modes: ['webhook'] })).toBe(true);
    expect(
      isWebhookOnlyProvider({ category: 'nettbutikk', auth_modes: ['api_key', 'webhook'] }),
    ).toBe(false);
    expect(
      isWebhookOnlyProvider({ category: 'betaling', auth_modes: ['oauth2', 'api_key'] }),
    ).toBe(false);
  });
});

describe('filterVisibleOrgSearchMatches', () => {
  const makeMatch = (
    id: string,
    tab: OrgSearchMatch['item']['tab'],
    anchorId?: string,
  ): OrgSearchMatch => ({
    item: {
      id,
      titleNb: id,
      titleEn: id,
      subtitleNb: id,
      subtitleEn: id,
      tab,
      anchorId,
      keywordsNb: id,
      keywordsEn: id,
    },
    title: id,
    subtitle: id,
    badge: id,
    isExternal: tab === null,
  });

  const sample: OrgSearchMatch[] = [
    makeMatch('selskap-detaljer', 'selskap', 'selskap'),
    makeMatch('register', 'selskap', 'register'),
    makeMatch('datadeling', 'selskap', 'datadeling'),
    makeMatch('agenter', 'tilgang', 'agenter'),
    makeMatch('tredjepart-koblinger', 'tilkoblinger', 'tredjepart'),
    makeMatch('ki-epost', 'tilkoblinger', 'ki-epost'),
  ];

  it('hides tilkoblinger, register, and datadeling results for test companies', () => {
    const visible = filterVisibleOrgSearchMatches(sample, { isTest: true, canSeeAgents: true });
    expect(visible.map((m) => m.item.id)).toEqual(['selskap-detaljer', 'agenter']);
  });

  it('hides agenter result when caller lacks agent_key:create and member:manage (e.g. revisor)', () => {
    const visible = filterVisibleOrgSearchMatches(sample, { isTest: false, canSeeAgents: false });
    expect(visible.map((m) => m.item.id)).toEqual([
      'selskap-detaljer',
      'register',
      'datadeling',
      'tredjepart-koblinger',
      'ki-epost',
    ]);
  });
});

function makeDomElement() {
  const attrs = new Map<string, string>();
  const listeners = new Map<string, Array<(...args: unknown[]) => void>>();
  let children: unknown[] = [];
  return {
    hidden: false,
    disabled: false,
    open: false,
    checked: false,
    value: '',
    src: '',
    alt: '',
    textContent: '',
    title: '',
    href: '',
    className: '',
    type: '',
    dataset: {} as Record<string, string | undefined>,
    hasAttribute: (k: string) => attrs.has(k),
    getAttribute: (k: string) => attrs.get(k) ?? null,
    setAttribute: (k: string, v: string) => void attrs.set(k, v),
    removeAttribute: (k: string) => void attrs.delete(k),
    classList: {
      toggle: vi.fn(),
      add: vi.fn(),
      remove: vi.fn(),
    },
    addEventListener: vi.fn((event: string, fn: (...args: unknown[]) => void) => {
      const list = listeners.get(event) ?? [];
      list.push(fn);
      listeners.set(event, list);
    }),
    dispatch: (event: string, payload?: unknown) => {
      for (const fn of listeners.get(event) ?? []) fn(payload);
    },
    showModal: vi.fn(function (this: { open: boolean }) {
      this.open = true;
    }),
    close: vi.fn(function (this: { open: boolean; dispatch: (e: string) => void }) {
      if (!this.open) return;
      this.open = false;
      this.dispatch('close');
    }),
    reset: vi.fn(),
    focus: vi.fn(),
    select: vi.fn(),
    scrollIntoView: vi.fn(),
    replaceChildren: vi.fn((...nodes: unknown[]) => {
      children = nodes;
    }),
    append: vi.fn((...nodes: unknown[]) => {
      children.push(...nodes);
    }),
    querySelector: vi.fn(() => null),
    querySelectorAll: vi.fn(() => []),
    get _children() {
      return children;
    },
  };
}

function makeCompany(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    organization_id: 1,
    name: 'Testbedrift AS',
    orgnr: '912345678',
    verified: false,
    verified_at: null,
    is_test: false,
    role: 'owner',
    permissions: ['organization:manage', 'member:read', 'member:manage', 'ledger:read', 'ledger:write'],
    bank_accounts: [],
    data_sharing: 'none',
    plan: 'free',
    ...overrides,
  };
}

describe('company_ownership guards (test company, private profile, resumeConfirm)', () => {
  afterEach(() => {
    vi.doUnmock('../api');
    vi.doUnmock('../company');
    vi.doUnmock('../companylogo');
    vi.doUnmock('../ownership');
    vi.doUnmock('../logolayout');
    vi.doUnmock('../emailstyle');
    vi.doUnmock('../pdfstyle');
    vi.doUnmock('../tenant');
    vi.resetModules();
    vi.clearAllMocks();
  });

  function installOrgDom() {
    const nodes = new Map<string, ReturnType<typeof makeDomElement>>();
    const getNode = (sel: string) => {
      let node = nodes.get(sel);
      if (!node) {
        node = makeDomElement();
        nodes.set(sel, node);
      }
      return node;
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      getElementById: (id: string) => getNode(`#${id}`),
      querySelector: (sel: string) => getNode(sel),
      querySelectorAll: () => [],
      createElement: () => makeDomElement(),
      createElementNS: () => makeDomElement(),
    });
    return { getNode };
  }

  it('hides the unverified top banner for test companies and hides ownership block for private profiles', async () => {
    const { getNode } = installOrgDom();
    const sessionStorage = fakeStorage();
    const localStorage = fakeStorage();
    vi.stubGlobal('window', { sessionStorage, localStorage });

    vi.doMock('../ownership', () => ({
      confirmOwnership: vi.fn(),
    }));

    const { createCompanyOwnership } = await import('./company_ownership');
    const ctx = {
      state: {
        selskap: makeCompany({ id: 9, orgnr: '999123456', is_test: true, verified: false }),
        companies: [],
        altinnSvar: null,
        governmentStatusCache: new Map(),
      },
      actions: {
        syncOrgTabs: vi.fn(),
        loadStoredRegister: vi.fn(),
      },
      mayAdmin: () => true,
      loadGovernmentStatus: vi.fn(),
    } as never;

    const ctrl = createCompanyOwnership(ctx);
    ctrl.showEierskap();
    expect(getNode('#ubekreftet-varsel').hidden).toBe(true);
    expect(getNode('#eierskap').hidden).toBe(false);

    // Private profile (orgnr: null): both #eierskap and #ubekreftet-varsel stay hidden.
    (ctx as { state: { selskap: unknown } }).state.selskap = makeCompany({
      id: 10,
      orgnr: null,
      is_test: false,
      verified: false,
    });
    ctrl.showEierskap();
    expect(getNode('#eierskap').hidden).toBe(true);
    expect(getNode('#ubekreftet-varsel').hidden).toBe(true);
  });

  it('checks organization:manage on the pending company in resumeConfirm and honours skipConfirm', async () => {
    installOrgDom();
    const sessionStorage = fakeStorage();
    const localStorage = fakeStorage();
    vi.stubGlobal('window', { sessionStorage, localStorage });

    const confirmOwnershipMock = vi.fn().mockResolvedValue(null);
    vi.doMock('../company', () => ({
      currentCompany: (list: unknown[]) => list[0],
      mountChromeCompanyMenu: vi.fn(),
      refreshSetupBadge: vi.fn(),
    }));
    vi.doMock('../ownership', () => ({
      confirmOwnership: confirmOwnershipMock,
    }));

    const { createCompanyOwnership } = await import('./company_ownership');
    const { rememberConfirm: savePending } = await import('./state');

    const adminCompany = makeCompany({ id: 1, permissions: ['organization:manage'] });
    const viewerCompany = makeCompany({ id: 2, permissions: ['ledger:read'], role: 'viewer' });

    const ctx = {
      state: {
        selskap: adminCompany,
        companies: [adminCompany, viewerCompany],
        altinnSvar: null,
        governmentStatusCache: new Map(),
        bankIntegration: null,
      },
      actions: {
        syncOrgTabs: vi.fn(),
        loadOppsett: vi.fn(),
        renderSelskapFields: vi.fn(),
        showKontoer: vi.fn(),
        loadConnectedPsd2Accounts: vi.fn(),
        showLogo: vi.fn(),
        syncTilpasningFromCompany: vi.fn(),
        showKi: vi.fn(),
        showDatadeling: vi.fn(),
        showRegisterAge: vi.fn(),
        showAltinn: vi.fn(() => Promise.resolve()),
        showEfaktura: vi.fn(() => Promise.resolve()),
        loadStoredRegister: vi.fn(() => Promise.resolve()),
      },
      mayAdmin: () => (ctx.state.selskap.permissions as string[]).includes('organization:manage'),
      loadGovernmentStatus: vi.fn(() => Promise.resolve({ available: true, logged_in: true })),
    };

    const ctrl = createCompanyOwnership(ctx as never);

    // Active is admin (#1), pending is viewer (#2): must refuse to switch or confirm.
    savePending(2);
    expect(ctrl.resumeConfirm()).toBe(false);
    expect(ctx.state.selskap.id).toBe(1);
    expect(confirmOwnershipMock).not.toHaveBeenCalled();

    // Active is viewer (#2), pending is admin (#1): must switch to #1 and confirm.
    ctx.state.selskap = viewerCompany;
    savePending(1);
    expect(ctrl.resumeConfirm()).toBe(true);
    expect(ctx.state.selskap.id).toBe(1);
    expect(confirmOwnershipMock).toHaveBeenCalledWith(adminCompany);

    // When ID-porten returned ?error= (skipConfirm: true), consume marker without confirming.
    confirmOwnershipMock.mockClear();
    savePending(1);
    expect(ctrl.resumeConfirm({ skipConfirm: true })).toBe(false);
    expect(confirmOwnershipMock).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('myntos.bekreft-selskap')).toBeNull();
  });

  it('does not crash in members.refresh when the user has zero companies (selskap === null)', async () => {
    const { getNode } = installOrgDom();
    const listMembersMock = vi.fn();
    vi.doMock('../api', () => ({
      ApiError: class ApiError extends Error {},
      listMembers: listMembersMock,
      listInvitations: vi.fn(),
    }));
    const { createMembers } = await import('./members');
    const ctx = {
      state: { selskap: null },
      actions: { loadStoredRegister: vi.fn() },
      mayManage: () => false,
      bokene: () => {
        throw new Error('ingen bøker valgt');
      },
      pageStatus: getNode('#page-status'),
      report: vi.fn(),
    };
    const membersCtrl = createMembers(ctx as never);
    await expect(membersCtrl.refresh()).resolves.toBeUndefined();
    expect(listMembersMock).not.toHaveBeenCalled();
    expect(getNode('#invitations-card').hidden).toBe(true);
  });

  it('skips listMembers when caller lacks member:read and scrubs #invite-link on cancel and pagehide', async () => {
    const { getNode } = installOrgDom();
    const winListeners = new Map<string, Array<() => void>>();
    vi.stubGlobal('window', {
      location: { href: 'https://myntos.no/organisasjon/#tilgang' },
      addEventListener: (event: string, fn: () => void) => {
        const list = winListeners.get(event) ?? [];
        list.push(fn);
        winListeners.set(event, list);
      },
    });
    const listMembersMock = vi.fn();
    vi.doMock('../api', () => ({
      ApiError: class ApiError extends Error {},
      listMembers: listMembersMock,
      listInvitations: vi.fn(),
      removeMember: vi.fn(),
    }));
    const { createMembers } = await import('./members');

    const ctx = {
      state: { selskap: makeCompany({ id: 5, permissions: ['time:self:read'] }) },
      actions: { loadStoredRegister: vi.fn(), setActiveOrgTab: vi.fn() },
      mayManage: () => false,
      pageStatus: getNode('#page-status'),
      report: vi.fn(),
    };
    const membersCtrl = createMembers(ctx as never);
    membersCtrl.wireInviteForm();

    const inviteLink = getNode('#invite-link');
    const inviteLinkBox = getNode('#invite-link-box');
    expect(inviteLink.getAttribute('aria-label')).toBe('Invitasjonslenke');

    // Simulate a raw invite token sitting in #invite-link; cancel and pagehide must wipe it.
    inviteLink.value = 'https://myntos.no/invitasjon/#token=secret-abc';
    inviteLinkBox.hidden = false;
    getNode('#invite-avbryt').dispatch('click');
    expect(inviteLink.value).toBe('');
    expect(inviteLinkBox.hidden).toBe(true);

    inviteLink.value = 'https://myntos.no/invitasjon/#token=secret-def';
    inviteLinkBox.hidden = false;
    for (const fn of winListeners.get('pagehide') ?? []) fn();
    expect(inviteLink.value).toBe('');
    expect(inviteLinkBox.hidden).toBe(true);

    // Caller without member:read must never call listMembers (avoids 403 crash).
    await membersCtrl.refresh();
    expect(listMembersMock).not.toHaveBeenCalled();
  });

  it('rejects unsafe logo data URLs in tilpasning_logo.showLogo (defense-in-depth)', async () => {
    const { getNode } = installOrgDom();
    const createdImgs: ReturnType<typeof makeDomElement>[] = [];
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      getElementById: (id: string) => getNode(`#${id}`),
      querySelector: (sel: string) => getNode(sel),
      querySelectorAll: () => [],
      createElement: (tag: string) => {
        const node = makeDomElement();
        if (tag === 'img') createdImgs.push(node);
        return node;
      },
    });
    const sessionStorage = fakeStorage();
    vi.stubGlobal('window', { sessionStorage, localStorage: fakeStorage() });

    const syncPdfLayout = vi.fn();
    const syncEmailLayout = vi.fn();
    vi.doMock('../logolayout', async () => {
      const actual = await vi.importActual<typeof import('../logolayout')>('../logolayout');
      return { ...actual, mountLogoLayoutPicker: () => ({ sync: syncPdfLayout }) };
    });
    vi.doMock('../emailstyle', () => ({
      mountCompanyEmailLogoPicker: () => ({ sync: syncEmailLayout }),
      mountCompanyEmailStylePicker: () => ({ sync: vi.fn() }),
    }));
    vi.doMock('../pdfstyle', async () => {
      const actual = await vi.importActual<typeof import('../pdfstyle')>('../pdfstyle');
      return { ...actual, mountCompanyPdfStylePicker: () => ({ sync: vi.fn() }) };
    });
    vi.doMock('../api', () => ({
      ApiError: class ApiError extends Error {},
      fetchFakturaLogo: vi.fn(async () => new Blob(['<svg/>'], { type: 'image/svg+xml' })),
      uploadFakturaLogo: vi.fn(),
      deleteFakturaLogo: vi.fn(),
    }));
    vi.doMock('../companylogo', async () => {
      const actual = await vi.importActual<typeof import('../companylogo')>('../companylogo');
      return {
        ...actual,
        // Simulate a compromised/untrusted blob converter returning an SVG data URL.
        blobToLogoDataUrl: vi.fn(async () => 'data:image/svg+xml;base64,PHN2Zy8+'),
        readCachedCompanyLogo: vi.fn(() => 'javascript:alert(1)'),
      };
    });

    const { createTilpasningLogo } = await import('./tilpasning_logo');
    const company = makeCompany({ id: 7, has_logo: true, logo_version: 'v1' });
    const ctx = {
      state: { selskap: company, companies: [company], orgKidController: null, orgCurrentSeries: null },
      actions: { loadOppsett: vi.fn(), showKontoer: vi.fn(), loadOrgNumberSeries: vi.fn() },
      mayWrite: () => true,
      nyttSelskap: vi.fn(),
    };

    const ctrl = createTilpasningLogo(ctx as never);
    ctrl.showLogo(company as never);
    await Promise.resolve();
    await Promise.resolve();

    // Neither cached `javascript:` nor `data:image/svg+xml` may ever be assigned to <img src>.
    expect(createdImgs).toHaveLength(0);
    expect(getNode('#org-logo-preview').hidden).toBe(true);
    expect(syncPdfLayout).toHaveBeenLastCalledWith(expect.objectContaining({ dataUrl: null }));
    expect(syncEmailLayout).toHaveBeenLastCalledWith(expect.objectContaining({ dataUrl: null }));
  });

  it('scrubs agent and integration one-time secrets on pagehide before bfcache', async () => {
    const { getNode } = installOrgDom();
    const winListeners = new Map<string, Array<() => void>>();
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no' },
      addEventListener: (event: string, fn: () => void) => {
        const list = winListeners.get(event) ?? [];
        list.push(fn);
        winListeners.set(event, list);
      },
    });
    vi.doMock('../api', () => ({
      API_BASE_URL: 'https://api.myntos.no',
      ApiError: class ApiError extends Error {},
    }));

    const { createAgentsIntegrations } = await import('./agents_integrations');
    const ctx = {
      state: { selskap: makeCompany({ id: 3 }), currentUser: null },
      actions: { syncOrgTabs: vi.fn() },
      mayManage: () => true,
      bokene: () => makeCompany({ id: 3 }),
      nyttSelskap: vi.fn(),
    };
    const ctrl = createAgentsIntegrations(ctx as never);
    ctrl.wireAgents();
    ctrl.wireIntegrations();

    const agentDialog = getNode('#agent-dialog');
    const paste = getNode('#agent-lim');
    agentDialog.open = true;
    paste.value = 'one-time-agent-secret';

    const intDialog = getNode('#integrasjon-dialog');
    const hemmelighet = getNode('#integrasjon-hemmelighet');
    intDialog.open = true;
    hemmelighet.value = 'one-time-server-secret';

    for (const fn of winListeners.get('pagehide') ?? []) fn();

    expect(paste.value).toBe('');
    expect(agentDialog.open).toBe(false);
    expect(hemmelighet.value).toBe('');
    expect(intDialog.open).toBe(false);
  });

  it('upgrades in-flight Altinn load check to return trigger and hides EHF confirm button for non-admins', async () => {
    const { getNode } = installOrgDom();
    vi.stubGlobal('window', { localStorage: fakeStorage() });

    let resolveRefresh!: (val: unknown) => void;
    const refreshSystemUserStatus = vi.fn(
      () => new Promise((resolve) => {
        resolveRefresh = resolve;
      }),
    );
    const getSystemUserStatus = vi.fn(async () => ({
      company_id: 1,
      available: true,
      approved: false,
      company_verified: false,
      default_resources: ['ske-innrapportering-aksjonaerregisteroppgave'],
      resource_labels: {},
      system_user: { id: 99, status: 'new', confirm_url: 'https://altinn.no/confirm', resources: [] },
    }));
    const getPeppol = vi.fn(async () => ({
      available: true,
      company_confirmed: false,
      can_send: false,
      can_receive: false,
    }));

    vi.doMock('../api', () => ({
      ALREADY_CLAIMED: 'company_already_claimed',
      ApiError: class ApiError extends Error {},
      getSystemUserStatus,
      refreshSystemUserStatus,
      getPeppol,
      createSystemUserRequest: vi.fn(),
      registerPeppol: vi.fn(),
      setPeppolReceiving: vi.fn(),
    }));

    const { createAltinnEfaktura } = await import('./altinn_efaktura');
    const adminCompany = makeCompany({ id: 1, verified: false, permissions: ['organization:manage', 'ledger:read', 'invoices:read'] });
    const ctx = {
      state: {
        selskap: adminCompany,
        companies: [adminCompany],
        altinnSvar: null,
        altinnSettled: false,
        altinnTilgjengelig: false,
        efakturaSettled: false,
        efakturaTilgjengelig: false,
      },
      actions: {
        syncEierskapAltinnLink: vi.fn(),
        syncOrgTabs: vi.fn(),
        loadOppsett: vi.fn(),
        showSelskapDetaljer: vi.fn(),
        showEierskap: vi.fn(),
        showVarsel: vi.fn(),
        showRegisterAge: vi.fn(),
        loadStoredRegister: vi.fn(),
      },
      mayAdmin: () => (ctx.state.selskap.permissions as string[]).includes('organization:manage'),
    };

    const ctrl = createAltinnEfaktura(ctx as never);
    // showAltinn starts a quiet 'load' check while pending; immediate 'return' upgrades it instead of dropping.
    await ctrl.showAltinn(adminCompany as never);
    expect(refreshSystemUserStatus).toHaveBeenCalledTimes(1);

    await ctrl.sjekkAltinnStatus('return');
    expect(refreshSystemUserStatus).toHaveBeenCalledTimes(1);

    resolveRefresh({
      company_id: 1,
      available: true,
      approved: true,
      company_verified: false,
      default_resources: [],
      resource_labels: {},
      system_user: { id: 99, status: 'accepted', confirm_url: null, resources: [] },
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(getNode('#altinn-status').textContent).toContain('Systembrukeren er godkjent i Altinn');

    // Non-admin viewing unconfirmed EHF: hide #efaktura-bekreft and show #efaktura-les.
    ctx.state.selskap = makeCompany({ id: 1, verified: false, permissions: ['ledger:read', 'invoices:read'] });
    await ctrl.showEfaktura(ctx.state.selskap as never);
    expect(getNode('#efaktura-les').hidden).toBe(false);
    expect(getNode('#efaktura-bekreft').hidden).toBe(true);
  });

  it('prevents cross-connection state overwrite when #commerce-dialog is closed and reopened mid-request', async () => {
    const { getNode } = installOrgDom();
    const winListeners = new Map<string, Array<() => void>>();
    vi.stubGlobal('window', {
      addEventListener: (event: string, fn: () => void) => {
        const list = winListeners.get(event) ?? [];
        list.push(fn);
        winListeners.set(event, list);
      },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => getNode(sel),
      querySelectorAll: () => [],
      createElement: () => makeDomElement(),
      createElementNS: () => makeDomElement(),
    });

    let resolvePauseA!: (val: unknown) => void;
    const updateCommerceConnection = vi.fn(
      () => new Promise((resolve) => {
        resolvePauseA = resolve;
      }),
    );
    vi.doMock('../api', () => ({
      ApiError: class ApiError extends Error {},
      createCommerceConnection: vi.fn(),
      updateCommerceConnection,
      deleteCommerceConnection: vi.fn(),
      rotateCommerceWebhookSecret: vi.fn(),
      startCommerceOAuth: vi.fn(),
      testCommerceConnection: vi.fn(),
    }));

    const { createCommerceConnectorDialog } = await import('./commerce_connectors_dialog');
    const company = makeCompany({ id: 1 });
    const ctx = { state: { selskap: company }, mayAdmin: () => true };
    const reload = vi.fn(async () => undefined);

    const dialogCtrl = createCommerceConnectorDialog({
      ctx: ctx as never,
      statusEl: getNode('#commerce-status') as never,
      reload,
    });
    dialogCtrl.wire();

    const provider = {
      slug: 'shop',
      name: 'Shop',
      category: 'nettbutikk',
      description: 'desc',
      setup_steps: [],
      oauth_available: false,
      config_fields: [],
      credential_fields: [],
      supports_webhooks: false,
      supports_polling: true,
      auth_modes: ['api_key'],
      default_event_kind: 'settlement',
    };
    const connA = { id: 101, display_name: 'Shop A', status: 'active', config: {}, sync_interval_minutes: 360, auto_post: false };
    const connB = { id: 202, display_name: 'Shop B', status: 'active', config: {}, sync_interval_minutes: 360, auto_post: false };

    dialogCtrl.open(provider as never, connA as never);
    getNode('#commerce-toggle-pause').dispatch('click');

    // User closes Connection A's dialog and opens Connection B while pause A is still in flight.
    getNode('#commerce-dialog').close();
    dialogCtrl.open(provider as never, connB as never);
    expect(getNode('#commerce-toggle-pause').disabled).toBe(false);

    // Pause A finishes; it must NOT overwrite Connection B's dialog status or button text.
    resolvePauseA({ ...connA, status: 'paused' });
    await new Promise((r) => setTimeout(r, 0));
    expect(getNode('#commerce-toggle-pause').textContent).toBe('Pause');
    expect(getNode('#commerce-dialog-status').textContent).toBe('');

    // pagehide scrubs secrets and closes open dialog.
    getNode('#commerce-secret-val').value = 'whsec_test_123';
    for (const fn of winListeners.get('pagehide') ?? []) fn();
    expect(getNode('#commerce-secret-val').value).toBe('');
    expect(getNode('#commerce-dialog').open).toBe(false);
  });

  it('preserves 409 error in #eierskap-status during government-status refresh and deduplicates concurrent confirm clicks', async () => {
    const { getNode } = installOrgDom();
    vi.stubGlobal('window', { sessionStorage: fakeStorage(), localStorage: fakeStorage() });

    class FakeApiError extends Error {
      status: number;
      constructor(message: string, status: number) {
        super(message);
        this.status = status;
      }
    }

    let rejectConfirm!: (err: unknown) => void;
    const confirmOwnershipMock = vi.fn(
      () => new Promise((_, reject) => {
        rejectConfirm = reject;
      }),
    );
    vi.doMock('../api', () => ({
      ApiError: FakeApiError,
      governmentLoginStartUrl: () => '/idporten',
    }));
    vi.doMock('../ownership', () => ({
      confirmOwnership: confirmOwnershipMock,
    }));

    const { createCompanyOwnership } = await import('./company_ownership');
    const company = makeCompany({ id: 1, verified: false });
    const ctx = {
      state: {
        selskap: company,
        companies: [company],
        altinnSvar: null,
        governmentStatusCache: new Map(),
      },
      actions: {
        syncOrgTabs: vi.fn(),
        loadStoredRegister: vi.fn(),
      },
      mayAdmin: () => true,
      loadGovernmentStatus: vi.fn(async () => ({ available: true, logged_in: false })),
    };

    const ctrl = createCompanyOwnership(ctx as never);
    ctrl.wireEierskap();
    ctrl.wireVarsel();

    // First click on #eierskap-bekreft starts confirm; concurrent click on #varsel-fiks is ignored.
    getNode('#eierskap-bekreft').dispatch('click');
    getNode('#varsel-fiks').dispatch('click');
    expect(confirmOwnershipMock).toHaveBeenCalledTimes(1);

    rejectConfirm(new FakeApiError('ID-porten-innloggingen er utløpt.', 409));
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    expect(getNode('#eierskap-status').textContent).toBe('ID-porten-innloggingen er utløpt.');
    expect(getNode('#eierskap-bekreft').hidden).toBe(true);
  });

  it('clears active company from localStorage when the user gives up their own access (leave is_self)', async () => {
    const { getNode } = installOrgDom();
    const createdNodes: Array<{ tag: string; el: ReturnType<typeof makeDomElement> }> = [];
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      getElementById: (id: string) => getNode(`#${id}`),
      querySelector: (sel: string) => getNode(sel),
      querySelectorAll: () => [],
      createElement: (tag: string) => {
        const node = makeDomElement();
        createdNodes.push({ tag, el: node });
        return node;
      },
    });
    const fakeLocation = { href: 'https://myntos.no/organisasjon/#tilgang' };
    vi.stubGlobal('window', {
      location: fakeLocation,
      confirm: vi.fn(() => true),
      addEventListener: vi.fn(),
    });

    const clearActiveCompanyMock = vi.fn();
    const removeMemberMock = vi.fn(async () => undefined);
    vi.doMock('../tenant', () => ({
      clearActiveCompany: clearActiveCompanyMock,
    }));
    vi.doMock('../api', () => ({
      ApiError: class ApiError extends Error {},
      listMembers: vi.fn(async () => [
        {
          user_id: 77,
          full_name: 'Kari Nordmann',
          email: 'kari@example.no',
          role: 'admin',
          is_self: true,
          government_linked: false,
          government_verified_at: null,
          government_name: null,
        },
      ]),
      listInvitations: vi.fn(async () => []),
      removeMember: removeMemberMock,
      governmentLoginStartUrl: () => '/idporten',
    }));

    const { createMembers } = await import('./members');
    const ctx = {
      state: { selskap: makeCompany({ id: 42 }) },
      actions: { loadStoredRegister: vi.fn(async () => undefined), setActiveOrgTab: vi.fn() },
      mayManage: () => true,
      pageStatus: getNode('#page-status'),
      report: vi.fn(),
    };
    const membersCtrl = createMembers(ctx as never);
    await membersCtrl.refresh();

    // Verify role select has an accessible label naming the member.
    const roleSelect = createdNodes.find((n) => n.tag === 'select')?.el;
    expect(roleSelect?.getAttribute('aria-label')).toBe('Rolle for Kari Nordmann');

    const leaveBtn = createdNodes.find(
      (n) => n.tag === 'button' && n.el.textContent === 'Gi fra deg tilgangen',
    )?.el;
    expect(leaveBtn).toBeDefined();
    leaveBtn?.dispatch('click');
    await new Promise((r) => setTimeout(r, 0));

    expect(removeMemberMock).toHaveBeenCalledWith(42, 77);
    expect(clearActiveCompanyMock).toHaveBeenCalledTimes(1);
    expect(fakeLocation.href).toBe('/');
  });
});
