import { afterEach, describe, expect, it, vi } from 'vitest';
import { safeFeedbackUrl } from '../../../portal-shared/feedback_widget';
import { initPortalLogin } from '../../../portal-shared/login';

interface FakeElement {
  id: string;
  tagName: string;
  hidden: boolean;
  disabled: boolean;
  textContent: string;
  href: string;
  className: string;
  value: string;
  inputMode: string;
  children: FakeElement[];
  onclick: (() => unknown) | null;
  onsubmit: ((ev: { preventDefault: () => void }) => unknown) | null;
  focus: ReturnType<typeof vi.fn>;
  appendChild: (child: FakeElement) => FakeElement;
  replaceChildren: (...nodes: FakeElement[]) => void;
}

function makeEl(id = '', tagName = 'DIV'): FakeElement {
  const el: FakeElement = {
    id,
    tagName,
    hidden: false,
    disabled: false,
    textContent: '',
    href: '',
    className: '',
    value: '',
    inputMode: '',
    children: [],
    onclick: null,
    onsubmit: null,
    focus: vi.fn(),
    appendChild(child: FakeElement) {
      this.children.push(child);
      return child;
    },
    replaceChildren(...nodes: FakeElement[]) {
      this.children = [...nodes];
    },
  };
  return el;
}

function buildLoginDom(opts: { search?: string; hash?: string } = {}) {
  const ids = [
    'login-err',
    'provider-warn',
    'already-signed-in',
    'already-signed-in-user',
    'btn-already-continue',
    'btn-already-logout',
    'login-step',
    'oauth-providers',
    'login-form',
    'email',
    'password',
    'btn-login',
    'link-forgot',
    'totp-form',
    'totp-intro',
    'totp-label',
    'totp-code',
    'btn-totp',
    'btn-totp-back',
  ];
  const elements = new Map<string, FakeElement>();
  for (const id of ids) elements.set(id, makeEl(id));
  elements.get('login-err')!.hidden = true;
  elements.get('provider-warn')!.hidden = true;
  elements.get('already-signed-in')!.hidden = true;
  elements.get('oauth-providers')!.hidden = true;
  elements.get('totp-form')!.hidden = true;

  const listeners = new Map<string, (() => void)[]>();
  const replaceState = vi.fn();
  const replace = vi.fn();

  vi.stubGlobal('window', {
    location: {
      origin: 'https://ansatt.myntos.no',
      pathname: '/logg-inn/',
      search: opts.search ?? '',
      hash: opts.hash ?? '',
      replace,
    },
    history: { replaceState },
  });
  vi.stubGlobal('document', {
    getElementById: (id: string) => elements.get(id) ?? null,
    createElement: (tag: string) => makeEl('', tag.toUpperCase()),
    addEventListener: (name: string, fn: () => void) => {
      const arr = listeners.get(name) ?? [];
      arr.push(fn);
      listeners.set(name, arr);
    },
    dispatchEvent: (ev: { type: string }) => {
      for (const fn of listeners.get(ev.type) ?? []) fn();
    },
  });

  return { elements, listeners, replaceState, replace };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('portal-shared login controller', () => {
  it('re-renders OAuth provider buttons and forgot-password link on LANG_EVENT', async () => {
    const { elements, listeners } = buildLoginDom({ search: '?neste=%2Flonn%2F' });
    let lang: 'nb' | 'en' = 'nb';

    initPortalLogin({
      api: {
        providers: vi.fn().mockResolvedValue({
          providers: [
            { code: 'bankid', label: 'BankID' },
            { code: 'google', label: 'Google' },
          ],
        }),
        providerStartUrl: (code, redirectTo) =>
          `https://api.myntos.no/api/v1/auth/${code}/start?redirect_to=${encodeURIComponent(redirectTo)}&lang=${lang}`,
        me: vi.fn().mockRejectedValue(new Error('401')),
        login: vi.fn(),
        loginTotp: vi.fn(),
      },
      isApiError: (_e): _e is { code?: string | null; message: string } => false,
      myntosBaseUrl: 'https://myntos.no',
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb, en) => (lang === 'en' ? en : nb),
      withLangParam: (u) => (lang === 'en' ? `${u}?lang=en` : u),
      performPortalLogout: vi.fn().mockResolvedValue({ ok: true }),
      clearPortalSessionState: vi.fn(),
      safeLoginContinuePath: (raw) => raw ?? '/',
    });

    await vi.waitFor(() => {
      expect(elements.get('oauth-providers')!.children).toHaveLength(2);
    });
    expect(elements.get('oauth-providers')!.hidden).toBe(false);
    expect(elements.get('oauth-providers')!.children.map((c) => c.textContent)).toEqual([
      'Fortsett med BankID',
      'Fortsett med Google',
    ]);
    expect(elements.get('oauth-providers')!.children[0]!.href).toContain('&lang=nb');
    expect(elements.get('link-forgot')!.href).toBe('https://myntos.no/glemt-passord/');

    // Switch language to English and fire LANG_EVENT: OAuth buttons must re-render too!
    lang = 'en';
    for (const fn of listeners.get('myntos:language') ?? []) fn();

    expect(elements.get('oauth-providers')!.children.map((c) => c.textContent)).toEqual([
      'Continue with BankID',
      'Continue with Google',
    ]);
    expect(elements.get('oauth-providers')!.children[0]!.href).toContain('&lang=en');
    expect(elements.get('link-forgot')!.href).toBe('https://myntos.no/glemt-passord/?lang=en');
  });

  it('strips #totp_challenge from URL history and enters step-2 TOTP form (SEC-19)', () => {
    const { elements, replaceState } = buildLoginDom({
      search: '?neste=%2F',
      hash: '#totp_challenge=tok123',
    });

    initPortalLogin({
      api: {
        providers: vi.fn().mockResolvedValue({ providers: [] }),
        providerStartUrl: () => '',
        me: vi.fn().mockRejectedValue(new Error('401')),
        login: vi.fn(),
        loginTotp: vi.fn(),
      },
      isApiError: (_e): _e is { code?: string | null; message: string } => false,
      myntosBaseUrl: 'https://myntos.no',
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb) => nb,
      withLangParam: (u) => u,
      performPortalLogout: vi.fn().mockResolvedValue({ ok: true }),
      clearPortalSessionState: vi.fn(),
      safeLoginContinuePath: (raw) => raw ?? '/',
    });

    expect(replaceState).toHaveBeenCalledWith(null, '', '/logg-inn/?neste=%2F');
    expect(elements.get('login-step')!.hidden).toBe(true);
    expect(elements.get('totp-form')!.hidden).toBe(false);
    expect(elements.get('totp-code')!.focus).toHaveBeenCalled();
  });
});

describe('portal-shared feedback widget URL guard', () => {
  const defaultUrl = 'https://myntos.no/tilbakemelding/';

  it('allows same-origin receipt URLs and rejects cross-origin, script, control, or userinfo URLs', () => {
    expect(safeFeedbackUrl('/tilbakemelding/#ref=abc', defaultUrl)).toBe(
      'https://myntos.no/tilbakemelding/#ref=abc',
    );
    expect(safeFeedbackUrl('https://myntos.no/tilbakemelding/?id=1', defaultUrl)).toBe(
      'https://myntos.no/tilbakemelding/?id=1',
    );
    expect(safeFeedbackUrl('https://evil.example/tilbakemelding/', defaultUrl)).toBe(defaultUrl);
    expect(safeFeedbackUrl('javascript:alert(1)', defaultUrl)).toBe(defaultUrl);
    expect(safeFeedbackUrl('https://user:pass@myntos.no/tilbakemelding/', defaultUrl)).toBe(
      defaultUrl,
    );
    expect(safeFeedbackUrl('/tilbakemelding/\u0000evil', defaultUrl)).toBe(defaultUrl);
  });
});
