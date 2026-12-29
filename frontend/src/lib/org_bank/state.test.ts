import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Company } from '../api';
import type { Psd2PaymentInstruction, SupportedBank } from '../api_bank_payments';
import {
  createOrgBankState,
  feeAccrualMeterValues,
  formatFeeRateLabel,
  hasBankIntegrationCallbackParams,
  resolveConfiguredOpenBankingProvider,
  sanitizeDownloadSlug,
  type OrgBankContext,
} from './state';

function makeCompany(id: number): Company {
  return {
    id,
    organization_id: 1,
    orgnr: '912345678',
    name: `Company ${id}`,
    first_financial_year: 2026,
    vat_registered: true,
    in_foretaksregisteret: true,
    address_line: null,
    postal_code: null,
    city: null,
    organisation_form: 'AS',
    bank_accounts: [],
    verified: true,
    role: 'owner',
    permissions: ['ledger:read', 'ledger:write', 'organization:manage', 'billing:manage'],
  } as unknown as Company;
}

describe('org_bank/state helpers', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('resolves the configured open-banking provider from capability metadata', () => {
    expect(resolveConfiguredOpenBankingProvider(null)).toBeNull();
    expect(
      resolveConfiguredOpenBankingProvider({
        providers: [
          {
            code: 'aritma',
            display_name: 'Aritma',
            configured: false,
            default_valid_days: 180,
            required_env_vars: [],
            status_message: '',
          },
          {
            code: 'neonomics',
            display_name: 'Neonomics',
            configured: true,
            default_valid_days: 90,
            required_env_vars: [],
            status_message: '',
          },
        ],
      })?.code,
    ).toBe('neonomics');
  });

  it('formats zero and non-zero fee rates with exact decimal checks', () => {
    expect(formatFeeRateLabel('0')).toBe('0 kr');
    expect(formatFeeRateLabel('0.00')).toBe('0 kr');
    expect(formatFeeRateLabel('2.50')).toContain('2,50');
  });

  it('computes fee accrual meter bounds in exact integer øre without float parsing', () => {
    expect(feeAccrualMeterValues('0.00', '100.00')).toEqual({
      max: 10_000,
      value: 0,
      hasAccrued: false,
    });
    expect(feeAccrualMeterValues('2.50', '100.00')).toEqual({
      max: 10_000,
      value: 250,
      hasAccrued: true,
    });
    expect(feeAccrualMeterValues('150.75', '100.00')).toEqual({
      max: 10_000,
      value: 10_000,
      hasAccrued: true,
    });
    expect(feeAccrualMeterValues('-5.00', '0.00')).toEqual({
      max: 10_000,
      value: 0,
      hasAccrued: false,
    });
  });

  it('sanitizes external download identifiers against path traversal and control chars', () => {
    expect(sanitizeDownloadSlug('e2e-2026_01.ok')).toBe('e2e-2026_01.ok');
    expect(sanitizeDownloadSlug('../../evil\r\nname/here')).toBe('evil-name-here');
    expect(sanitizeDownloadSlug('   ...   ')).toBe('betaling');
    expect(sanitizeDownloadSlug(null)).toBe('betaling');
  });

  it('detects bank callback query params cleanly', () => {
    expect(hasBankIntegrationCallbackParams('?bank_flow=consent&status=success')).toBe(true);
    expect(hasBankIntegrationCallbackParams('?ztl_flow=onboarding')).toBe(true);
    expect(hasBankIntegrationCallbackParams('?other=1')).toBe(false);
  });
});

describe('org_bank/consents loadBanksForConsent race safety', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('ignores slower older country bank responses when country changes rapidly', async () => {
    const data = new Map<string, string>([
      ['myntos.company', JSON.stringify({ id: 42, name: 'Company 42', verified: true })],
    ]);
    vi.stubGlobal('window', {
      localStorage: {
        get length() {
          return data.size;
        },
        clear: () => data.clear(),
        getItem: (k: string) => data.get(k) ?? null,
        key: (i: number) => [...data.keys()][i] ?? null,
        removeItem: (k: string) => data.delete(k),
        setItem: (k: string, v: string) => data.set(k, v),
      },
    });
    vi.stubGlobal('document', {
      querySelector: () => null,
    });

    const resolvers = new Map<string, (banks: SupportedBank[]) => void>();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = new URL(String(input), 'https://api.myntos.invalid');
        const land = url.searchParams.get('land') ?? 'NO';
        const banks = await new Promise<SupportedBank[]>((resolve) => {
          resolvers.set(land, resolve);
        });
        return new Response(JSON.stringify(banks), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    vi.resetModules();
    const { loadBanksForConsent } = await import('./consents');
    const state = createOrgBankState();
    const company = makeCompany(42);
    const ctx = {
      state,
      currentCompany: () => company,
      mayManage: () => true,
      mayWrite: () => true,
      mayManageBilling: () => true,
    } as unknown as OrgBankContext;

    const noReq = loadBanksForConsent(ctx, 'NO');
    const seReq = loadBanksForConsent(ctx, 'SE');

    // Wait for both fetches to register.
    await vi.waitFor(() => {
      expect(resolvers.has('NO')).toBe(true);
      expect(resolvers.has('SE')).toBe(true);
    });

    // Newer SE request finishes first.
    resolvers.get('SE')!([
      {
        bic: 'ESSESESS',
        country_code: 'SE',
        name: 'SEB',
        supported_products: ['AIS'],
        constraints: null,
        platform: null,
        bank_alliance: null,
        branches: [],
      },
    ]);
    await seReq;
    expect(state.loadedBanks.map((b) => b.bic)).toEqual(['ESSESESS']);

    // Older slower NO request finishes later -> MUST NOT overwrite SE banks!
    resolvers.get('NO')!([
      {
        bic: 'DNBANOKK',
        country_code: 'NO',
        name: 'DNB',
        supported_products: ['AIS'],
        constraints: null,
        platform: 'DNB',
        bank_alliance: null,
        branches: [],
      },
    ]);
    await noReq;
    expect(state.loadedBanks.map((b) => b.bic)).toEqual(['ESSESESS']);
  });
});

describe('org_bank/payments_view PDF proof safety & company-switch guard', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function setupDomAndStorage(companyId: number) {
    const data = new Map<string, string>([
      ['myntos.company', JSON.stringify({ id: companyId, name: `Company ${companyId}`, verified: true })],
    ]);
    const statusNode = {
      textContent: '',
      hidden: true,
      dataset: {} as Record<string, string>,
      hasAttribute: () => true,
      setAttribute: vi.fn(),
    };
    const links: Array<{ href: string; download: string; rel: string; click: () => void; remove: () => void }> = [];
    vi.stubGlobal('window', {
      localStorage: {
        get length() {
          return data.size;
        },
        clear: () => data.clear(),
        getItem: (k: string) => data.get(k) ?? null,
        key: (i: number) => [...data.keys()][i] ?? null,
        removeItem: (k: string) => data.delete(k),
        setItem: (k: string, v: string) => data.set(k, v),
      },
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      setTimeout: vi.fn(() => 1),
      clearTimeout: vi.fn(),
    });
    vi.stubGlobal('document', {
      querySelector: (sel: string) => (sel === '#bank-payments-status' ? statusNode : null),
      createElement: () => {
        const a = { href: '', download: '', rel: '', click: vi.fn(), remove: vi.fn() };
        links.push(a);
        return a;
      },
      body: { append: vi.fn() },
    });
    return { statusNode, links };
  }

  it('rejects non-PDF blobs and accepts application/pdf with charset parameter via triggerBlobDownload', async () => {
    const { statusNode, links } = setupDomAndStorage(7);
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => 'blob:https://myntos.invalid/pdf-1');
    URL.revokeObjectURL = vi.fn();

    let nextContentType = 'text/html';
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('<html>evil</html>', { status: 200, headers: { 'Content-Type': nextContentType } })),
    );

    try {
      vi.resetModules();
      const { handleDownloadPaymentProof } = await import('./payments_view');
      const company = makeCompany(7);
      const ctx = {
        state: createOrgBankState(),
        currentCompany: () => company,
        mayManage: () => true,
        mayWrite: () => true,
        mayManageBilling: () => true,
      } as unknown as OrgBankContext;
      const instr = { id: 99, end_to_end_id: '../e2e/99' } as Psd2PaymentInstruction;
      const btn = { disabled: false, textContent: '' } as unknown as HTMLButtonElement;

      // 1. HTML response MUST be rejected before createObjectURL.
      await handleDownloadPaymentProof(ctx, instr, btn);
      expect(URL.createObjectURL).not.toHaveBeenCalled();
      expect(statusNode.textContent).toContain('gyldig PDF');
      expect(btn.disabled).toBe(false);

      // 2. application/pdf with charset parameter succeeds with sanitized filename and rel=noopener.
      nextContentType = 'application/pdf; charset=binary';
      await handleDownloadPaymentProof(ctx, instr, btn);
      expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
      expect(links[0]?.download).toBe('betalingsbevis-e2e-99.pdf');
      expect(links[0]?.rel).toBe('noopener');
      expect(links[0]?.click).toHaveBeenCalledTimes(1);
      expect(links[0]?.remove).toHaveBeenCalledTimes(1);
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
    }
  });

  it('aborts PDF download if the active company switches while the request is in flight', async () => {
    setupDomAndStorage(7);
    const origCreate = URL.createObjectURL;
    URL.createObjectURL = vi.fn(() => 'blob:https://myntos.invalid/pdf-stale');

    let active = makeCompany(7);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        active = makeCompany(8);
        return new Response('%PDF-1.4', { status: 200, headers: { 'Content-Type': 'application/pdf' } });
      }),
    );

    try {
      vi.resetModules();
      const { handleDownloadPaymentProof } = await import('./payments_view');
      const ctx = {
        state: createOrgBankState(),
        currentCompany: () => active,
        mayManage: () => true,
        mayWrite: () => true,
        mayManageBilling: () => true,
      } as unknown as OrgBankContext;
      const instr = { id: 99, end_to_end_id: 'e2e-99' } as Psd2PaymentInstruction;
      const btn = { disabled: false, textContent: '' } as unknown as HTMLButtonElement;

      await handleDownloadPaymentProof(ctx, instr, btn);
      expect(URL.createObjectURL).not.toHaveBeenCalled();
      expect(btn.disabled).toBe(false);
    } finally {
      URL.createObjectURL = origCreate;
    }
  });
});

describe('org_bank/consents capability & double-submit guards', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('ignores double-clicks on handleRefreshConsent when the button is already disabled', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    vi.stubGlobal('document', { querySelector: () => null });

    vi.resetModules();
    const { handleRefreshConsent } = await import('./consents');
    const ctx = {
      state: createOrgBankState(),
      currentCompany: () => makeCompany(42),
      mayManage: () => true,
      mayWrite: () => true,
      mayManageBilling: () => true,
    } as unknown as OrgBankContext;
    const btn = { disabled: true } as unknown as HTMLButtonElement;

    await handleRefreshConsent(ctx, 11, btn);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('refuses consent initiation instead of hardcoding a provider when none is configured', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);

    const statusNode = {
      textContent: '',
      hidden: true,
      dataset: {} as Record<string, string>,
      hasAttribute: () => true,
      setAttribute: vi.fn(),
    };
    const submitBtn = { disabled: false, textContent: 'Start bankkobling' };
    let submitListener: ((ev: { preventDefault: () => void }) => Promise<void>) | null = null;
    const formNode = {
      addEventListener: (ev: string, fn: (e: { preventDefault: () => void }) => Promise<void>) => {
        if (ev === 'submit') submitListener = fn;
      },
    };
    const noopBtn = { addEventListener: vi.fn() };
    const nodes: Record<string, unknown> = {
      '#bank-connect-btn': noopBtn,
      '#bank-tilgang-form': formNode,
      '#bank-tilgang-status': statusNode,
      '#bank-tilgang-submit': submitBtn,
      '#bank-tilgang-bank': { value: 'DNBANOKK', addEventListener: vi.fn() },
      '#bank-tilgang-country': { value: 'NO', addEventListener: vi.fn() },
      '#bank-tilgang-branch-field': { hidden: true },
      '#bank-tilgang-user-id': { value: 'TB12345', focus: vi.fn() },
      '#bank-tilgang-usage': { value: 'BUSINESS', addEventListener: vi.fn() },
      '#bank-tilgang-valid-days': { value: '180' },
      '#bank-tilgang-account': { value: '' },
    };
    vi.stubGlobal('document', {
      querySelector: (sel: string) => nodes[sel] ?? null,
    });

    vi.resetModules();
    const { bindConsentEvents } = await import('./consents');
    const state = createOrgBankState();
    state.latestStatus = {
      company_id: 42,
      any_configured: false,
      ztl_environment: 'production',
      plan_allowed: true,
      paid_plan_required: true,
      plan_message: null,
      providers: [],
      onboarding: null,
      consents: [],
      connected_accounts: [],
      payments: [],
    };
    const ctx = {
      state,
      currentCompany: () => makeCompany(42),
      mayManage: () => true,
      mayWrite: () => true,
      mayManageBilling: () => true,
    } as unknown as OrgBankContext;

    bindConsentEvents(ctx);
    expect(submitListener).not.toBeNull();
    await submitListener!({ preventDefault: vi.fn() });
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(statusNode.textContent).toContain('konfigurert');
  });
});
