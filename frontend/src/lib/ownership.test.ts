/**
 * Confirming a company somebody else has confirmed: asked first, every time.
 *
 * The backend allows a second confirmed set of books for an orgnr only when
 * the request carries the person's yes. What is worth holding here is the
 * other half: that the yes is never sent without the question having been put,
 * and that «Avbryt» sends nothing at all.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Company } from './api';

const COMPANY_ID = 7;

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

const answer = (status: number, body: unknown): Response =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const claimed = (): Response =>
  answer(409, {
    detail: 'Selskapet har allerede et regnskap registrert hos noen andre.',
    code: 'company_already_claimed',
  });

const confirmed = (): Response =>
  answer(200, { id: COMPANY_ID, name: 'DIALGA AS', verified: true });

/** A fresh `lib/ownership.ts` whose `fetch` answers `responses` in turn. */
async function load(...responses: Response[]) {
  const fetchMock = vi.fn(async () => responses.shift() ?? answer(500, {}));
  const stored = {
    'myntos.company': JSON.stringify({ id: COMPANY_ID, name: 'DIALGA AS', verified: false }),
  };
  vi.stubGlobal('window', { localStorage: fakeStorage(stored) });
  vi.stubGlobal('fetch', fetchMock);
  vi.resetModules();
  return { ownership: await import('./ownership'), fetchMock };
}

const company = { id: COMPANY_ID, name: 'DIALGA AS' } as Company;

/** What each request said about the yes: true, or absent. */
const yeses = (fetchMock: ReturnType<typeof vi.fn>): (boolean | undefined)[] =>
  fetchMock.mock.calls.map((call) => {
    const init = (call as unknown[])[1] as RequestInit | undefined;
    return init?.body === undefined
      ? undefined
      : (JSON.parse(String(init.body)) as { even_if_claimed?: boolean }).even_if_claimed;
  });

beforeEach(() => {
  vi.unstubAllGlobals();
});

describe('confirming a company nobody else has confirmed', () => {
  it('asks nothing and sends no yes', async () => {
    const { ownership, fetchMock } = await load(confirmed());
    const ask = vi.fn(async () => true);
    const saved = await ownership.confirmOwnership(company, { ask });
    expect(saved?.verified).toBe(true);
    expect(ask).not.toHaveBeenCalled();
    expect(yeses(fetchMock)).toEqual([undefined]);
  });
});

describe('confirming a company somebody else has confirmed', () => {
  it('asks, and «Ja» confirms with the yes', async () => {
    const { ownership, fetchMock } = await load(claimed(), confirmed());
    const ask = vi.fn(async () => true);
    const saved = await ownership.confirmOwnership(company, { ask });
    expect(ask).toHaveBeenCalledWith('DIALGA AS');
    expect(saved?.verified).toBe(true);
    expect(yeses(fetchMock)).toEqual([undefined, true]);
  });

  it('asks, and «Avbryt» sends nothing more', async () => {
    const { ownership, fetchMock } = await load(claimed());
    const saved = await ownership.confirmOwnership(company, { ask: async () => false });
    expect(saved).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('is not asked twice when the page asked already', async () => {
    const { ownership, fetchMock } = await load(confirmed());
    const ask = vi.fn(async () => false);
    const saved = await ownership.confirmOwnership(company, { agreed: true, ask });
    expect(saved?.verified).toBe(true);
    expect(ask).not.toHaveBeenCalled();
    expect(yeses(fetchMock)).toEqual([true]);
  });
});

describe('every other refusal', () => {
  it('is thrown as it came, without asking', async () => {
    const { ownership } = await load(
      answer(403, {
        detail: 'Altinn viser ikke at du kan opptre for dette selskapet.',
        code: 'not_authorized_for_party',
      }),
    );
    const ask = vi.fn(async () => true);
    await expect(ownership.confirmOwnership(company, { ask })).rejects.toMatchObject({
      status: 403,
      code: 'not_authorized_for_party',
    });
    expect(ask).not.toHaveBeenCalled();
  });
});

describe('formatPartyAccess', () => {
  it('condenses an owner with dozens of derived Altinn 2 roles and 100+ access packages into their registered role', async () => {
    const { ownership } = await load();
    expect(
      ownership.formatPartyAccess({
        roles: [
          'a0212',
          'a0236',
          'a0278',
          'admai',
          'apiadm',
          'hadm',
          'innehaver',
          'innh',
          'loper',
          'regna',
          'signe',
          'utinn',
        ],
        access_packages: [
          'a-ordning',
          'aksjer-og-eierforhold',
          'akvakultur',
          'barnehageeier',
          'hovedadministrator',
          'merverdiavgift',
          'reindrift',
          'skatt-naering',
          'yrkesskade',
        ],
      }),
    ).toBe('Innehaver');
  });

  it('formats primary registered roles in human-readable Norwegian and caps overflow', async () => {
    const { ownership } = await load();
    expect(ownership.formatPartyAccess({ roles: ['DAGL', 'REGN'], access_packages: [] })).toBe(
      'Daglig leder, Regnskapsfører',
    );
    expect(ownership.formatPartyAccess({ roles: ['DAGL'] })).toBe('Daglig leder');
    expect(
      ownership.formatPartyAccess({
        roles: ['styrets-leder', 'daglig-leder', 'DAGL', 'urn:altinn:external-role:ccr:styrets-leder'],
        access_packages: ['merverdiavgift', 'skatt-naering'],
      }),
    ).toBe('Daglig leder, Styrets leder');
    expect(
      ownership.formatPartyAccess({
        roles: ['DAGL', 'LEDE', 'SIGN', 'PROK'],
        access_packages: [],
      }),
    ).toBe('Daglig leder, Styrets leder, Signatur + 1 til');
  });

  it('uses headline Altinn 3 access packages when no registered role is present', async () => {
    const { ownership } = await load();
    expect(
      ownership.formatPartyAccess({
        roles: [],
        access_packages: [
          'a-ordning',
          'akvakultur',
          'hovedadministrator',
          'merverdiavgift',
          'reindrift',
          'skatt-naering',
        ],
      }),
    ).toBe('Hovedadministrator');
    expect(
      ownership.formatPartyAccess({
        roles: [],
        access_packages: [
          'urn:altinn:accesspackage:regnskapsforer-med-signeringsrettighet',
          'merverdiavgift',
          'skatt-naering',
        ],
      }),
    ).toBe('Regnskapsfører med signeringsrettighet');
  });

  it('shows accounting packages first and caps at three when only specific packages are delegated', async () => {
    const { ownership } = await load();
    expect(
      ownership.formatPartyAccess({
        roles: [],
        access_packages: [
          'urn:altinn:accesspackage:merverdiavgift',
          'merverdiavgift',
          'skatt-naering',
        ],
      }),
    ).toBe('Merverdiavgift, Skatt næring');
    expect(
      ownership.formatPartyAccess({
        roles: ['merverdiavgift'],
        access_packages: [
          'byggesoknad',
          'dyrehold',
          'merverdiavgift',
          'skatt-naering',
          'lonn',
          'a-ordning',
        ],
      }),
    ).toBe('Merverdiavgift, Skatt næring, Lønn + 3 til');
    expect(
      ownership.formatPartyAccess({
        roles: [],
        access_packages: ['byggesoknad', 'dyrehold', 'fiske', 'toll'],
      }),
    ).toBe('byggesoknad, dyrehold, fiske + 1 til');
  });

  it('falls back to delegated legacy roles when no ER role or access package exists', async () => {
    const { ownership } = await load();
    expect(
      ownership.formatPartyAccess({
        roles: ['a0212', 'hadm', 'regna', 'loper'],
        access_packages: [],
      }),
    ).toBe('Hovedadministrator');
    expect(
      ownership.formatPartyAccess({
        roles: ['a0212', 'regna', 'loper', 'utinn'],
        access_packages: [],
      }),
    ).toBe('Regnskapsmedarbeider, Lønn og personalmedarbeider, Utfyller/innsender + 1 til');
    expect(ownership.formatPartyAccess({ roles: ['CUSTOM1'], access_packages: [] })).toBe(
      'CUSTOM1',
    );
  });

  it('returns an empty string when neither roles nor access packages are present', async () => {
    const { ownership } = await load();
    expect(ownership.formatPartyAccess({ roles: [], access_packages: [] })).toBe('');
    expect(ownership.formatPartyAccess({ roles: ['  '], access_packages: [''] })).toBe('');
  });
});

describe('askClaimedAnyway', () => {
  it('fails closed without calling showModal when the dialog is already open', async () => {
    const { ownership } = await load();
    const showModal = vi.fn();
    const fakeName = { textContent: 'Selskapet', dataset: {} as Record<string, string> };
    const fakeDialog = {
      open: true,
      returnValue: '',
      showModal,
      addEventListener: vi.fn(),
      querySelector: (selector: string) => (selector === '#likevel-navn' ? fakeName : null),
    };
    vi.stubGlobal('document', {
      querySelector: (selector: string) => (selector === '#likevel-dialog' ? fakeDialog : null),
    });

    await expect(ownership.askClaimedAnyway('DIALGA AS')).resolves.toBe(false);
    expect(showModal).not.toHaveBeenCalled();
  });

  it('marks the company name slot data-no-translate and resolves from dialog returnValue', async () => {
    const { ownership } = await load();
    let onClose: (() => void) | undefined;
    const fakeName = { textContent: 'Selskapet', dataset: {} as Record<string, string> };
    const fakeDialog = {
      open: false,
      returnValue: 'stale',
      showModal: vi.fn(() => {
        fakeDialog.open = true;
      }),
      addEventListener: vi.fn((event: string, listener: () => void) => {
        if (event === 'close') onClose = listener;
      }),
      querySelector: (selector: string) => (selector === '#likevel-navn' ? fakeName : null),
    };
    vi.stubGlobal('document', {
      querySelector: (selector: string) => (selector === '#likevel-dialog' ? fakeDialog : null),
    });

    const pending = ownership.askClaimedAnyway('Standard AS');
    expect(fakeName.textContent).toBe('Standard AS');
    expect(fakeName.dataset.noTranslate).toBe('true');
    expect(fakeDialog.returnValue).toBe('');
    expect(fakeDialog.showModal).toHaveBeenCalledTimes(1);

    fakeDialog.returnValue = 'ja';
    fakeDialog.open = false;
    onClose?.();
    await expect(pending).resolves.toBe(true);
  });
});
