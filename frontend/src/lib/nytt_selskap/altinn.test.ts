import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Company, RegisteredUnit } from '../api';

function makeCompany(permissions: string[]): Company {
  return {
    id: 1,
    organization_id: 1,
    orgnr: '912345678',
    name: 'Test AS',
    first_financial_year: 2026,
    vat_registered: true,
    in_foretaksregisteret: true,
    address_line: null,
    postal_code: null,
    city: null,
    organisation_form: 'AS',
    bank_accounts: [],
    verified: true,
    role: 'member',
    permissions,
  } as unknown as Company;
}

function makeUnit(orgnr: string, name: string): RegisteredUnit {
  return {
    orgnr,
    name,
    organisation_form: 'AS',
    organisation_form_description: 'Aksjeselskap',
    city: 'Oslo',
    postal_code: '0150',
    address_line: 'Storgata 1',
    registered_in_vat_register: true,
    registered_in_foretaksregisteret: true,
    deleted_on: null,
    bankrupt: false,
    under_liquidation: false,
    under_compulsory_liquidation: false,
  } as unknown as RegisteredUnit;
}

interface FakeInput {
  value: string;
  listeners: Map<string, Array<() => void>>;
  addEventListener: (event: string, fn: () => void) => void;
  dispatchInput: () => void;
}

function createFakeInput(initial = ''): FakeInput {
  const listeners = new Map<string, Array<() => void>>();
  return {
    value: initial,
    listeners,
    addEventListener(event: string, fn: () => void) {
      const list = listeners.get(event) ?? [];
      list.push(fn);
      listeners.set(event, list);
    },
    dispatchInput() {
      for (const fn of listeners.get('input') ?? []) fn();
    },
  };
}

describe('nytt_selskap/altinn helpers', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('routes existing companies strictly via backend permissions (canInCompany)', async () => {
    const { existingCompanyEntryPath } = await import('./altinn');
    expect(existingCompanyEntryPath(makeCompany(['ledger:read', 'invoices:read']))).toBe('/');
    expect(existingCompanyEntryPath(makeCompany(['invoices:read', 'quotes:read']))).toBe(
      '/faktura/',
    );
    expect(existingCompanyEntryPath(makeCompany(['quotes:read']))).toBe('/tilbud/');
    expect(existingCompanyEntryPath(makeCompany(['time:self:read']))).toBe('/timelister/');
  });

  it('replaces the company name on choose() even when switching between Altinn parties', async () => {
    const orgnrInput = createFakeInput();
    const nameInput = createFakeInput();
    const hintNode = { textContent: '' };

    const form = {
      querySelector(sel: string) {
        if (sel === 'input[name="orgnr"]') return orgnrInput;
        if (sel === 'input[name="name"]') return nameInput;
        return null;
      },
    } as unknown as HTMLFormElement;

    vi.stubGlobal('document', {
      querySelector: (sel: string) => (sel === '#orgnr-hint' ? hintNode : null),
    });

    const pendingRequests: Array<{ orgnr: string; resolve: (u: RegisteredUnit) => void }> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        const orgnr = url.slice(url.lastIndexOf('/') + 1);
        const unit = await new Promise<RegisteredUnit>((resolve) => {
          pendingRequests.push({ orgnr, resolve });
        });
        return new Response(JSON.stringify(unit), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    vi.resetModules();
    const { wireOrgnrLookup } = await import('./altinn');
    const settled = vi.fn();
    const handle = wireOrgnrLookup(form, settled);

    // Pick Party A, then switch to Party B before Party A's lookup settles.
    handle.choose('911111111', 'Alpha AS');
    expect(orgnrInput.value).toBe('911111111');
    expect(nameInput.value).toBe('Alpha AS');

    handle.choose('922222222', 'Beta AS');
    expect(orgnrInput.value).toBe('922222222');
    expect(nameInput.value).toBe('Beta AS');

    // Slow Party A response arrives out of order and MUST be ignored.
    pendingRequests[0]!.resolve(makeUnit('911111111', 'Alpha AS'));
    await Promise.resolve();
    await Promise.resolve();
    expect(nameInput.value).toBe('Beta AS');
    expect(handle.registered()).toBeNull();

    // Party B response arrives and updates registered unit cleanly.
    pendingRequests[1]!.resolve(makeUnit('922222222', 'Beta Officielt AS'));
    await vi.waitFor(() => {
      expect(handle.registered()?.orgnr).toBe('922222222');
    });
    expect(nameInput.value).toBe('Beta Officielt AS');
  });

  it('cancels in-flight Brreg lookup on 9-digit paste and clears stale auto-filled names', async () => {
    const orgnrInput = createFakeInput();
    const nameInput = createFakeInput();
    const hintNode = { textContent: '' };

    const form = {
      querySelector(sel: string) {
        if (sel === 'input[name="orgnr"]') return orgnrInput;
        if (sel === 'input[name="name"]') return nameInput;
        return null;
      },
    } as unknown as HTMLFormElement;

    vi.stubGlobal('document', {
      querySelector: (sel: string) => (sel === '#orgnr-hint' ? hintNode : null),
    });

    const resolvers: Array<(res: Response) => void> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolvers.push(resolve);
          }),
      ),
    );

    vi.resetModules();
    const { wireOrgnrLookup } = await import('./altinn');
    const handle = wireOrgnrLookup(form, vi.fn());

    // Type first 9-digit orgnr and let debounce fire.
    orgnrInput.value = '911111111';
    orgnrInput.dispatchInput();
    vi.advanceTimersByTime(250);
    expect(resolvers).toHaveLength(1);

    // Immediately paste a second 9-digit orgnr BEFORE the first lookup returns.
    orgnrInput.value = '922222222';
    orgnrInput.dispatchInput();

    // Slow first lookup resolves during second orgnr's debounce window -> must be discarded!
    resolvers[0]!(
      new Response(JSON.stringify(makeUnit('911111111', 'Stale Old AS')), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(nameInput.value).toBe('');
    expect(handle.registered()).toBeNull();

    // Second debounce fires and resolves.
    vi.advanceTimersByTime(250);
    expect(resolvers).toHaveLength(2);
    resolvers[1]!(
      new Response(JSON.stringify(makeUnit('922222222', 'New Valid AS')), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await vi.waitFor(() => {
      expect(handle.registered()?.orgnr).toBe('922222222');
    });
    expect(nameInput.value).toBe('New Valid AS');

    // Editing orgnr to a shorter number clears stale registered() and stale auto-filled name.
    orgnrInput.value = '92222222';
    orgnrInput.dispatchInput();
    expect(handle.registered()).toBeNull();
    expect(nameInput.value).toBe('');
  });
});
