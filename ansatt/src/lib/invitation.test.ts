import { afterEach, describe, expect, it, vi } from 'vitest';
import { initPortalInvitation, type InvitationLookupLike } from '../../../portal-shared/invitation';

interface FakeElement {
  id: string;
  tagName: string;
  hidden: boolean;
  disabled: boolean;
  textContent: string;
  href: string;
  className: string;
  value: string;
  minLength: number;
  children: FakeElement[];
  onclick: (() => unknown) | null;
  onsubmit: ((ev: { preventDefault: () => void }) => unknown) | null;
  appendChild: (child: FakeElement) => FakeElement;
  replaceChildren: (...nodes: FakeElement[]) => void;
}

function makeEl(id = '', tagName = 'DIV'): FakeElement {
  return {
    id,
    tagName,
    hidden: false,
    disabled: false,
    textContent: '',
    href: '',
    className: '',
    value: '',
    minLength: 0,
    children: [],
    onclick: null,
    onsubmit: null,
    appendChild(child: FakeElement) {
      this.children.push(child);
      return child;
    },
    replaceChildren(...nodes: FakeElement[]) {
      this.children = [...nodes];
    },
  };
}

function buildInvitationDom(opts: { search?: string; hash?: string } = {}) {
  const ids = [
    'inv-loading',
    'inv-error',
    'inv-error-msg',
    'inv-card',
    'inv-title',
    'inv-intro',
    'inv-company',
    'inv-role',
    'inv-email',
    'inv-expires',
    'inv-privacy-note',
    'inv-action-err',
    'inv-signed-in',
    'inv-signed-in-msg',
    'btn-accept-now',
    'btn-switch-account',
    'inv-auth-box',
    'inv-oauth',
    'inv-signup-form',
    'su-name',
    'su-password-label',
    'su-password',
    'btn-signup-submit',
    'inv-existing-login',
  ];
  const elements = new Map<string, FakeElement>();
  for (const id of ids) elements.set(id, makeEl(id));
  elements.get('inv-error')!.hidden = true;
  elements.get('inv-card')!.hidden = true;
  elements.get('inv-action-err')!.hidden = true;
  elements.get('inv-signed-in')!.hidden = true;
  elements.get('inv-auth-box')!.hidden = true;
  elements.get('btn-accept-now')!.textContent = 'Godta invitasjonen';
  elements.get('btn-signup-submit')!.textContent = 'Opprett konto og godta';

  const listeners = new Map<string, (() => void)[]>();
  const storage = new Map<string, string>();
  const replaceState = vi.fn();
  const replace = vi.fn();
  const reload = vi.fn();
  const docEl = { dataset: {} as Record<string, string> };

  vi.stubGlobal('window', {
    location: {
      origin: 'https://ansatt.myntos.no',
      pathname: '/invitasjon/',
      search: opts.search ?? '',
      hash: opts.hash ?? '',
      replace,
      reload,
    },
    history: { replaceState },
    sessionStorage: {
      getItem: (k: string) => storage.get(k) ?? null,
      setItem: (k: string, v: string) => {
        storage.set(k, v);
      },
      removeItem: (k: string) => {
        storage.delete(k);
      },
    },
  });
  vi.stubGlobal('document', {
    documentElement: docEl,
    getElementById: (id: string) => elements.get(id) ?? null,
    createElement: (tag: string) => makeEl('', tag.toUpperCase()),
    addEventListener: (name: string, fn: () => void) => {
      const arr = listeners.get(name) ?? [];
      arr.push(fn);
      listeners.set(name, arr);
    },
  });

  return { elements, listeners, storage, replaceState, replace, reload, docEl };
}

const SAMPLE_LOOKUP: InvitationLookupLike = {
  company_name: 'Fjordbygg AS',
  email: 'kari@fjordbygg.no',
  role: 'ansatt',
  expires_at: '2026-07-15T12:00:00Z',
  inviter_name: 'Ola Nordmann',
  full_name: 'Kari Nordmann',
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('portal-shared invitation controller', () => {
  it('transitions to signed-in accept view after register so transient accept failure never retries register (409 loop)', async () => {
    const { elements, storage, replaceState, replace, docEl } = buildInvitationDom({
      search: '?token=tok-secret-123',
    });

    const register = vi.fn().mockResolvedValue({ ok: true });
    const acceptInvitation = vi
      .fn()
      .mockRejectedValueOnce(new Error('Midlertidig serverfeil'))
      .mockResolvedValueOnce({ ok: true });

    await initPortalInvitation({
      api: {
        lookupInvitation: vi.fn().mockResolvedValue(SAMPLE_LOOKUP),
        me: vi.fn().mockRejectedValue(new Error('401')),
        providers: vi.fn().mockResolvedValue({ providers: [], password_min_length: 12 }),
        providerStartUrl: (code, redirectTo) => `https://api.myntos.no/${code}?r=${redirectTo}`,
        register,
        acceptInvitation,
      },
      isApiError: (_e): _e is { status: number; message: string } => false,
      fmtDateNo: () => '15. jul. 2026',
      roleLabel: () => 'Ansatt',
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb) => nb,
      performPortalLogout: vi.fn().mockResolvedValue({ ok: true }),
      clearPortalSessionState: vi.fn(),
    });

    // Token scrubbed from URL and stored in sessionStorage.
    expect(replaceState).toHaveBeenCalledWith(null, '', '/invitasjon/');
    expect(storage.get('myntos.pending-invite')).toBe('tok-secret-123');
    expect(elements.get('inv-auth-box')!.hidden).toBe(false);
    expect(elements.get('inv-signed-in')!.hidden).toBe(true);

    // Fill signup form and submit.
    elements.get('su-name')!.value = 'Kari Nordmann';
    elements.get('su-password')!.value = 'SikkertPassord123!';
    await elements.get('inv-signup-form')!.onsubmit!({ preventDefault: vi.fn() });

    expect(register).toHaveBeenCalledTimes(1);
    expect(acceptInvitation).toHaveBeenCalledTimes(1);
    // Registration succeeded -> UI must now show signed-in Accept view, NOT signup form.
    expect(docEl.dataset.auth).toBe('inn');
    expect(elements.get('inv-auth-box')!.hidden).toBe(true);
    expect(elements.get('inv-signed-in')!.hidden).toBe(false);
    expect(elements.get('inv-action-err')!.hidden).toBe(false);
    expect(elements.get('inv-action-err')!.textContent).toBe('Midlertidig serverfeil');
    expect(elements.get('btn-accept-now')!.hidden).toBe(false);
    expect(elements.get('btn-accept-now')!.disabled).toBe(false);
    expect(replace).not.toHaveBeenCalled();

    // Retrying via Accept button must ONLY call acceptInvitation, never register again.
    await elements.get('btn-accept-now')!.onclick!();
    expect(register).toHaveBeenCalledTimes(1);
    expect(acceptInvitation).toHaveBeenCalledTimes(2);
    expect(acceptInvitation).toHaveBeenLastCalledWith('tok-secret-123');
    expect(storage.has('myntos.pending-invite')).toBe(false);
    expect(replace).toHaveBeenCalledWith('/');
  });

  it('re-renders invitation details, OAuth buttons, and password hint on LANG_EVENT', async () => {
    const { elements, listeners } = buildInvitationDom({ hash: '#token=hash-tok-456' });
    let lang: 'nb' | 'en' = 'nb';

    await initPortalInvitation({
      api: {
        lookupInvitation: vi.fn().mockResolvedValue(SAMPLE_LOOKUP),
        me: vi.fn().mockRejectedValue(new Error('401')),
        providers: vi.fn().mockResolvedValue({
          providers: [{ code: 'google', label: 'Google' }],
          password_min_length: 12,
        }),
        providerStartUrl: (code, redirectTo) =>
          `https://api.myntos.no/auth/${code}?redirect_to=${encodeURIComponent(redirectTo)}&lang=${lang}`,
        register: vi.fn(),
        acceptInvitation: vi.fn(),
      },
      isApiError: (_e): _e is { status: number; message: string } => false,
      fmtDateNo: () => (lang === 'en' ? '15 Jul 2026' : '15. jul. 2026'),
      roleLabel: () => (lang === 'en' ? 'Employee' : 'Ansatt'),
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb, en) => (lang === 'en' ? en : nb),
      performPortalLogout: vi.fn().mockResolvedValue({ ok: true }),
      clearPortalSessionState: vi.fn(),
    });

    expect(elements.get('inv-title')!.textContent).toBe('Bli med i Fjordbygg AS');
    expect(elements.get('inv-role')!.textContent).toBe('Ansatt');
    expect(elements.get('inv-expires')!.textContent).toBe('15. jul. 2026');
    expect(elements.get('su-password-label')!.textContent).toBe('Velg passord (minst 12 tegn)');
    expect(elements.get('inv-oauth')!.children[0]!.textContent).toBe('Fortsett med Google');

    lang = 'en';
    for (const fn of listeners.get('myntos:language') ?? []) fn();

    expect(elements.get('inv-title')!.textContent).toBe('Join Fjordbygg AS');
    expect(elements.get('inv-intro')!.textContent).toBe(
      'Ola Nordmann has invited you to Fjordbygg AS.',
    );
    expect(elements.get('inv-role')!.textContent).toBe('Employee');
    expect(elements.get('inv-expires')!.textContent).toBe('15 Jul 2026');
    expect(elements.get('su-password-label')!.textContent).toBe(
      'Choose a password (at least 12 characters)',
    );
    expect(elements.get('inv-oauth')!.children[0]!.textContent).toBe('Continue with Google');
    expect(elements.get('inv-oauth')!.children[0]!.href).toContain('&lang=en');
  });

  it('prompts account switch when signed in with a different email and keeps pending invite', async () => {
    const { elements, reload } = buildInvitationDom({ search: '?token=tok-other' });
    const performPortalLogout = vi.fn().mockResolvedValue({ ok: true });
    const clearPortalSessionState = vi.fn();

    await initPortalInvitation({
      api: {
        lookupInvitation: vi.fn().mockResolvedValue(SAMPLE_LOOKUP),
        me: vi.fn().mockResolvedValue({ user: { email: 'other@example.no' } }),
        providers: vi.fn(),
        providerStartUrl: () => '',
        register: vi.fn(),
        acceptInvitation: vi.fn(),
      },
      isApiError: (_e): _e is { status: number; message: string } => false,
      fmtDateNo: () => '15. jul. 2026',
      roleLabel: () => 'Ansatt',
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb) => nb,
      performPortalLogout,
      clearPortalSessionState,
      employeeOnlyPrivacyNote: true,
    });

    expect(elements.get('inv-signed-in')!.hidden).toBe(false);
    expect(elements.get('btn-accept-now')!.hidden).toBe(true);
    expect(elements.get('btn-switch-account')!.hidden).toBe(false);
    expect(elements.get('inv-privacy-note')!.hidden).toBe(false);

    await elements.get('btn-switch-account')!.onclick!();
    expect(performPortalLogout).toHaveBeenCalledTimes(1);
    expect(clearPortalSessionState).toHaveBeenCalledWith({ keepPendingInvite: true });
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
