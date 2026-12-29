/**
 * Shared EHF (sending + receiving) setup orchestration tests.
 *
 * Covers the real `lib/api.ts` request paths (under the company consistency wall):
 * - Activating sending + receiving in one call (`PUT …/peppol/mottak`)
 * - Graceful send-only fallback when ELMA reports a conflict in another program
 * - Refusing fallback when the caller explicitly requested receiving-only
 * - Confirming ownership + activating EHF inline when already logged into ID-porten
 * - Saving tab-scoped resume state and redirecting when ID-porten login is needed
 *   (or when a short-lived token lapses with 409 before `/bekreft`)
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Company, PeppolStanding } from './api';

const COMPANY_ID = 14;
const ORGNR = '910000004';

function fakeStorage(initial: Record<string, string> = {}) {
  const items = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
    key: (index: number) => [...items.keys()][index] ?? null,
    get length() {
      return items.size;
    },
  };
}

const jsonResponse = (status: number, body: unknown): Response =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const STANDING_BOTH: PeppolStanding = {
  available: true,
  company_confirmed: true,
  registered: true,
  verified: true,
  can_send: true,
  can_receive: true,
};

const STANDING_SEND_ONLY: PeppolStanding = {
  ...STANDING_BOTH,
  can_receive: false,
};

async function load(...responses: Response[]) {
  const fetchMock = vi.fn(
    async (_input: RequestInfo | URL, _init?: RequestInit) =>
      responses.shift() ?? jsonResponse(500, {}),
  );
  const assignMock = vi.fn((_url: string) => undefined);
  const local = fakeStorage({
    'myntos.company': JSON.stringify({ id: COMPANY_ID, name: 'Nordlys AS', verified: false }),
  });
  const session = fakeStorage();
  vi.stubGlobal('window', {
    localStorage: local,
    sessionStorage: session,
    location: { assign: assignMock },
  });
  vi.stubGlobal('document', { querySelectorAll: () => [] });
  vi.stubGlobal('fetch', fetchMock);
  vi.resetModules();
  return {
    ehfSetup: await import('./ehf-setup'),
    peppol: await import('./peppol'),
    fetchMock,
    assignMock,
    session,
  };
}

const unconfirmedCompany = {
  id: COMPANY_ID,
  name: 'Nordlys AS',
  orgnr: ORGNR,
  verified: false,
} as Company;

beforeEach(() => {
  vi.unstubAllGlobals();
});

describe('activateCompanyEhf', () => {
  it('activates sending and receiving in one PUT call when mode is send_and_receive', async () => {
    const { ehfSetup, fetchMock } = await load(jsonResponse(200, STANDING_BOTH));
    const result = await ehfSetup.activateCompanyEhf(COMPANY_ID, 'send_and_receive', {
      fallbackToSendOnly: true,
    });
    expect(result.standing.can_send).toBe(true);
    expect(result.standing.can_receive).toBe(true);
    expect(result.receivingConflictFallback).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      `/api/v1/companies/${COMPANY_ID}/peppol/mottak`,
    );
  });

  it('falls back cleanly to send-only on ELMA receiving_conflict when fallbackToSendOnly is true', async () => {
    const { ehfSetup, fetchMock } = await load(
      jsonResponse(409, {
        detail: 'organisasjonsnummeret er allerede registrert for mottak hos et annet tilgangspunkt',
        code: 'receiving_conflict',
      }),
      jsonResponse(200, { ...STANDING_SEND_ONLY, verification_url: null }),
    );
    const result = await ehfSetup.activateCompanyEhf(COMPANY_ID, 'send_and_receive', {
      fallbackToSendOnly: true,
    });
    expect(result.standing.can_send).toBe(true);
    expect(result.standing.can_receive).toBe(false);
    expect(result.receivingConflictFallback).toBe(true);
    expect(result.conflictMessage).toContain('allerede registrert');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1]?.[0])).toMatch(
      new RegExp(`/api/v1/companies/${COMPANY_ID}/peppol$`),
    );
  });

  it('rethrows receiving_conflict when fallbackToSendOnly is false', async () => {
    const { ehfSetup } = await load(
      jsonResponse(409, {
        detail: 'allerede registrert for mottak',
        code: 'receiving_conflict',
      }),
    );
    await expect(
      ehfSetup.activateCompanyEhf(COMPANY_ID, 'send_and_receive', { fallbackToSendOnly: false }),
    ).rejects.toMatchObject({ status: 409, code: 'receiving_conflict' });
  });

  it('registers send-only directly when mode is send_only', async () => {
    const { ehfSetup, fetchMock } = await load(
      jsonResponse(200, { ...STANDING_SEND_ONLY, verification_url: null }),
    );
    const result = await ehfSetup.activateCompanyEhf(COMPANY_ID, 'send_only');
    expect(result.standing.can_send).toBe(true);
    expect(result.standing.can_receive).toBe(false);
    expect(result.receivingConflictFallback).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toMatch(
      new RegExp(`/api/v1/companies/${COMPANY_ID}/peppol$`),
    );
  });
});

describe('checkCompanyExternalReceiving', () => {
  it('returns taken, free, or unknown gracefully', async () => {
    const taken = await load(jsonResponse(200, { orgnr: ORGNR, can_receive: true }));
    expect(await taken.ehfSetup.checkCompanyExternalReceiving(COMPANY_ID, ORGNR)).toBe('taken');

    const free = await load(jsonResponse(200, { orgnr: ORGNR, can_receive: false }));
    expect(await free.ehfSetup.checkCompanyExternalReceiving(COMPANY_ID, ORGNR)).toBe('free');

    const failed = await load(jsonResponse(502, { detail: 'unavailable' }));
    expect(await failed.ehfSetup.checkCompanyExternalReceiving(COMPANY_ID, ORGNR)).toBe('unknown');
  });
});

describe('startConfirmAndActivateEhf', () => {
  it('saves pending state and redirects to ID-porten when not logged in', async () => {
    const { ehfSetup, peppol, fetchMock, assignMock } = await load(
      jsonResponse(200, { available: true, logged_in: false, purposes: [] }),
    );
    const result = await ehfSetup.startConfirmAndActivateEhf(
      unconfirmedCompany,
      'send_and_receive',
      '/nytt-selskap/',
    );
    expect(result.status).toBe('redirecting');
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/v1/skatt/status?purpose=bekreft');
    expect(assignMock).toHaveBeenCalledTimes(1);
    expect(String(assignMock.mock.calls[0]?.[0])).toContain(
      '/api/v1/skatt/idporten/start?redirect_to=%2Fnytt-selskap%2F&purpose=bekreft',
    );
    expect(peppol.takePendingEhfSetup('/nytt-selskap/', COMPANY_ID)).toEqual({
      companyId: COMPANY_ID,
      mode: 'send_and_receive',
      page: '/nytt-selskap/',
    });
  });

  it('confirms ownership and activates EHF inline when already logged into ID-porten', async () => {
    const confirmed = { ...unconfirmedCompany, verified: true };
    const onConfirmed = vi.fn();
    const { ehfSetup, fetchMock, assignMock } = await load(
      jsonResponse(200, { available: true, logged_in: true, purposes: ['bekreft'] }),
      jsonResponse(200, confirmed),
      jsonResponse(200, STANDING_BOTH),
    );
    const result = await ehfSetup.startConfirmAndActivateEhf(
      unconfirmedCompany,
      'send_and_receive',
      '/faktura/',
      { fallbackToSendOnly: true, onCompanyConfirmed: onConfirmed },
    );
    expect(result.status).toBe('done');
    expect(result.company.verified).toBe(true);
    expect(result.activation?.standing.can_receive).toBe(true);
    expect(onConfirmed).toHaveBeenCalledWith(confirmed);
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain('/api/v1/skatt/status?purpose=bekreft');
    expect(assignMock).not.toHaveBeenCalled();
  });

  it('redirects to ID-porten if the government login lapses with 409 before /bekreft', async () => {
    const { ehfSetup, assignMock } = await load(
      jsonResponse(200, { available: true, logged_in: true, purposes: ['bekreft'] }),
      jsonResponse(409, { detail: 'Ingen aktiv ID-porten-innlogging.' }),
    );
    const result = await ehfSetup.startConfirmAndActivateEhf(
      unconfirmedCompany,
      'send_and_receive',
      '/innkommende/',
    );
    expect(result.status).toBe('redirecting');
    expect(assignMock).toHaveBeenCalledTimes(1);
    expect(String(assignMock.mock.calls[0]?.[0])).toContain(
      '/api/v1/skatt/idporten/start?redirect_to=%2Finnkommende%2F&purpose=bekreft',
    );
  });

  it('throws idporten_not_configured when available is false, but propagates transient 5xx errors', async () => {
    const notConfigured = await load(
      jsonResponse(200, { available: false, logged_in: false, purposes: [] }),
    );
    await expect(
      notConfigured.ehfSetup.startConfirmAndActivateEhf(
        unconfirmedCompany,
        'send_and_receive',
        '/innkommende/',
      ),
    ).rejects.toMatchObject({ status: 503, code: 'idporten_not_configured' });

    const serverError = await load(jsonResponse(502, { detail: 'Bad gateway' }));
    await expect(
      serverError.ehfSetup.startConfirmAndActivateEhf(
        unconfirmedCompany,
        'send_and_receive',
        '/innkommende/',
      ),
    ).rejects.toMatchObject({ status: 502 });
  });
});
