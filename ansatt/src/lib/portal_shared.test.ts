/**
 * Targeted regression tests for `portal-shared/` security, reliability, and i18n fixes.
 */

import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import ts from 'typescript';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  WrongCompanyError,
  createPortalApiCore,
} from '../../../portal-shared/api_core';
import {
  createClientErrorReporter,
  parseStackFrames,
  sanitizePagePath,
  shouldIgnoreEvent,
} from '../../../portal-shared/clienterrors';
import { initFeedbackWidget, safeFeedbackUrl } from '../../../portal-shared/feedback_widget';
import {
  createPortalI18n,
  currentLanguage,
  storedLanguage,
} from '../../../portal-shared/i18n';
import {
  IDEMPOTENCY_HEADER,
  createIdempotencyStore,
  isIdempotencyForbiddenPath,
} from '../../../portal-shared/idempotency';
import { initPortalInvitation, type InvitationLookupLike } from '../../../portal-shared/invitation';
import { createEmployeeChatStreamer } from '../../../portal-shared/ki_stream';
import { createEmployeeThinkingBlock } from '../../../portal-shared/ki_thinking';
import { initPortalLogin } from '../../../portal-shared/login';
import { findUnsafeRuntimeSinks } from '../../../portal-shared/sast_check';
import { createPortalSession } from '../../../portal-shared/session';
import { createTenantStore } from '../../../portal-shared/tenant';
import {
  IMMUTABLE_CACHE_CONTROL,
  NO_STORE_CACHE_CONTROL,
  handleRequest,
  isSafeSameOriginRedirectLocation,
  type WorkerEnv,
} from '../../../portal-shared/worker';

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('portal-shared idempotency parity and path normalization', () => {
  it('forbids BankID SCA pattern paths and normalized/encoded/hash bypasses', () => {
    for (const path of [
      '/api/v1/companies/10/bankkobling/betalinger/pay-42/avbryt',
      '/api/v1/companies/10/bankkobling/samtykke/c-9/oppdater',
      '/api/v1/companies/10/bankkobling/betalinger/pay-42/avbryt?x=1#frag',
      '/api/v1//auth/login',
      '/api/v1/foo/../auth/login',
      '/api/v1/%61uth/login',
      '/api/v1/account/erasure#frag',
    ]) {
      expect(isIdempotencyForbiddenPath(path), path).toBe(true);
      const store = createIdempotencyStore();
      const res = store.prepareIdempotency(path, { method: 'POST', body: '{}' });
      expect(res.key).toBeNull();
    }
  });

  it('fingerprints URLSearchParams distinctly and skips ReadableStream bodies', () => {
    const store = createIdempotencyStore();
    const a = store.prepareIdempotency('/api/v1/companies/1/items', {
      method: 'POST',
      body: new URLSearchParams({ name: 'a' }),
    });
    const b = store.prepareIdempotency('/api/v1/companies/1/items', {
      method: 'POST',
      body: new URLSearchParams({ name: 'b' }),
    });
    expect(a.key).toBeTruthy();
    expect(b.key).toBeTruthy();
    expect(b.key).not.toBe(a.key);

    const streamRes = store.prepareIdempotency('/api/v1/companies/1/items', {
      method: 'POST',
      body: new ReadableStream(),
    });
    expect(streamRes.key).toBeNull();
    expect(IDEMPOTENCY_HEADER).toBe('Idempotency-Key');
  });
});

describe('portal-shared api_core tenant wall hardening', () => {
  function makeCore(activeId: number | null) {
    const reports: string[] = [];
    const core = createPortalApiCore({
      apiBaseUrl: 'https://api.myntos.no',
      activeCompanyId: () => activeId,
      applyLanguageHeader: (h) => h,
      t: (nb) => nb,
      idempotency: createIdempotencyStore(),
      reportClientError: (kind) => reports.push(kind),
    });
    return { core, reports };
  }

  it('blocks double-slash, dot-segment, encoded, signed-int, backslash, and hash company path bypasses', async () => {
    const { core, reports } = makeCore(10);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    for (const bypassPath of [
      '//api/v1/companies/20/ansatt/oversikt',
      '/api/v1//companies/20/ansatt/oversikt',
      '/api/v1/companies//20/ansatt/oversikt',
      '/api/v1/other/../companies/20/ansatt/oversikt',
      '/api/v1/other/%2e%2e/companies/20/ansatt/oversikt',
      '/api/v1/companies/%32%30/ansatt/oversikt',
      '/api/v1/%63ompanies/20/ansatt/oversikt',
      '/api/v1/companies/+20/ansatt/oversikt',
      '/api/v1/companies/020/ansatt/oversikt',
      '/api/v1/companies/20\\ansatt/oversikt',
      '/api/v1/companies/20#frag',
    ]) {
      await expect(core.request(bypassPath), bypassPath).rejects.toBeInstanceOf(WrongCompanyError);
    }
    expect(fetchMock).not.toHaveBeenCalled();
    expect(reports.length).toBeGreaterThanOrEqual(11);
  });

  it('rejects non-relative and protocol-relative API paths before calling fetch', async () => {
    const { core } = makeCore(10);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    for (const badPath of ['@evil.example/steal', '//evil.example/steal', 'https://evil.example/x']) {
      await expect(core.request(badPath), badPath).rejects.toMatchObject({
        name: 'ApiError',
        code: 'invalid_path',
      });
      await expect(core.requestBlob(badPath), badPath).rejects.toMatchObject({
        name: 'ApiError',
        code: 'invalid_path',
      });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('recursively enforces company_id on nested objects, arrays, and numeric strings', () => {
    const { core } = makeCore(10);
    expect(() =>
      core.assertCompanyScope(10, {
        company_id: 10,
        key: { id: 1, company_id: 10 },
        days: [{ entries: [{ id: 2, company_id: 10 }] }],
      }),
    ).not.toThrow();

    expect(() =>
      core.assertCompanyScope(10, { key: { id: 1, company_id: 99 }, connection_key: 'sec' }),
    ).toThrow(WrongCompanyError);

    expect(() =>
      core.assertCompanyScope(10, {
        company_id: 10,
        days: [{ entries: [{ id: 2, company_id: 99 }] }],
      }),
    ).toThrow(WrongCompanyError);

    expect(() => core.assertCompanyScope(10, { company_id: '99' })).toThrow(WrongCompanyError);
  });

  it('propagates AbortError cleanly from request and requestBlob', async () => {
    const { core } = makeCore(10);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new DOMException('Aborted', 'AbortError');
      }),
    );
    const ac = new AbortController();
    ac.abort();
    await expect(
      core.request('/api/v1/companies/10/ansatt/oversikt', { signal: ac.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    await expect(
      core.requestBlob('/api/v1/companies/10/min-lonn/slipp/1/pdf', { signal: ac.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
});

describe('portal-shared tenant store resilience', () => {
  it('handles throwing localStorage.getItem safely and freezes active company objects', () => {
    const throwingStorage = {
      getItem: () => {
        throw new DOMException('Blocked', 'SecurityError');
      },
      setItem: () => {
        throw new DOMException('Blocked', 'SecurityError');
      },
      removeItem: () => {
        throw new DOMException('Blocked', 'SecurityError');
      },
    } as unknown as Storage;
    vi.stubGlobal('window', { localStorage: throwingStorage });

    const store = createTenantStore('myntos.test.company');
    expect(store.activeCompany()).toBeNull();
    expect(store.companyChangedInOtherTab()).toBe(false);

    const active = store.setActiveCompany({ id: 5, name: 'Test AS', verified: true });
    expect(Object.isFrozen(active)).toBe(true);
    expect(store.companyChangedInOtherTab()).toBe(false);
  });
});

describe('portal-shared worker hardening', () => {
  it('rejects control chars before trimming, dot-segment encoded slashes, backslashes, and userinfo in redirect Location', () => {
    const reqUrl = 'https://ansatt.myntos.no/ferie';
    for (const bad of [
      '/ferie/\r\n',
      '\t/ferie/',
      '/a/../%2fevil.example',
      '/foo/%5cbar',
      'https://user:pass@ansatt.myntos.no/ferie/',
      '/ferie/%0aheader',
    ]) {
      expect(isSafeSameOriginRedirectLocation(bad, reqUrl), bad).toBe(false);
    }
  });

  it('blocks encoded control chars, encoded backslashes, XHTML immutable caching, and cancels HEAD streams', async () => {
    const cancelSpy = vi.fn().mockResolvedValue(undefined);
    const env: WorkerEnv = {
      ASSETS: {
        async fetch(request: Request) {
          const pathname = new URL(request.url).pathname;
          if (pathname === '/_astro/doc.xhtml') {
            return new Response('<html/>', {
              status: 200,
              headers: { 'Content-Type': 'application/xhtml+xml; charset=utf-8' },
            });
          }
          const body = new ReadableStream({
            cancel() {
              return cancelSpy();
            },
          });
          return new Response(body, {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          });
        },
      },
    };

    for (const badUrl of [
      'https://ansatt.myntos.no/foo%00bar',
      'https://ansatt.myntos.no/foo%0abar',
      'https://ansatt.myntos.no/foo/%5cbar',
      'https://ansatt.myntos.no/foo\tbar',
    ]) {
      const res = await handleRequest({ method: 'GET', url: badUrl } as Request, env);
      expect(res.status, badUrl).toBe(404);
      expect(res.headers.get('Cache-Control')).toBe(NO_STORE_CACHE_CONTROL);
    }

    const xhtml = await handleRequest(new Request('https://ansatt.myntos.no/_astro/doc.xhtml'), env);
    expect(xhtml.headers.get('Cache-Control')).not.toBe(IMMUTABLE_CACHE_CONTROL);

    const headRes = await handleRequest(new Request('https://ansatt.myntos.no/', { method: 'HEAD' }), env);
    expect(headRes.status).toBe(200);
    expect(headRes.body).toBeNull();
    expect(cancelSpy).toHaveBeenCalledTimes(1);
  });
});

describe('portal-shared ki_stream and ki_thinking hardening', () => {
  it('handles null JSON frames, cross-chunk CRLF boundaries, forslag company scope, and cancels early streams', async () => {
    const encoder = new TextEncoder();
    const cancelSpy = vi.fn();

    const makeStream = (chunks: string[]) =>
      new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            for (const c of chunks) controller.enqueue(encoder.encode(c));
            controller.close();
          },
          cancel() {
            cancelSpy();
          },
        }),
        { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
      );

    const core = createPortalApiCore({
      apiBaseUrl: 'https://api.myntos.no',
      activeCompanyId: () => 5,
      applyLanguageHeader: (h) => h,
      t: (nb) => nb,
      idempotency: createIdempotencyStore(),
      reportClientError: () => undefined,
    });
    const stream = createEmployeeChatStreamer<'free', Record<string, unknown>, Record<string, unknown>>({
      apiBaseUrl: 'https://api.myntos.no',
      activeCompanyId: () => 5,
      applyLanguageHeader: (h) => h,
      t: (nb) => nb,
      assertCompanyScope: core.assertCompanyScope,
      messageFrom: core.messageFrom,
      reportClientError: () => undefined,
    });

    // Cross-chunk CRLF separator (`\r\n\r` + `\n`) plus `data: null` frames must not throw
    const deltas: string[] = [];
    let errMsg = '';
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        makeStream([
          'event: thinking\r\ndata: null\r\n\r',
          '\nevent: delta\r\ndata: null\r\n\r',
          '\nevent: delta\r\ndata: {"tekst":"OK"}\r\n\r',
          '\nevent: feil\r\ndata: null\r\n\r\n',
        ]),
      ),
    );
    await stream(5, 1, { content: 'hi', level: 'free', surface: 'ansatt' }, {
      onDelta: (txt) => deltas.push(txt),
      onError: (m) => {
        errMsg = m;
      },
    });
    expect(deltas).toEqual(['OK']);
    expect(errMsg).toBe('KI svarte ikke akkurat nå.');

    // Foreign company_id inside a `forslag` frame throws WrongCompanyError and cancels reader
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          new ReadableStream<Uint8Array>({
            pull(controller) {
              controller.enqueue(
                encoder.encode('event: forslag\ndata: {"company_id":999,"title":"Leak"}\n\n'),
              );
            },
            cancel() {
              cancelSpy();
            },
          }),
          { status: 200, headers: { 'Content-Type': 'text/event-stream' } },
        ),
      ),
    );
    await expect(
      stream(5, 1, { content: 'hi', level: 'free', surface: 'ansatt' }, {}),
    ).rejects.toBeInstanceOf(WrongCompanyError);
    expect(cancelSpy).toHaveBeenCalled();

    // Non-positive threadId rejected cleanly
    await expect(
      stream(5, 0, { content: 'hi', level: 'free', surface: 'ansatt' }, {}),
    ).rejects.toMatchObject({ name: 'ApiError', code: 'invalid_id' });
  });

  it('uses demand-driven setTimeout in ki_thinking with zero idle timers', () => {
    vi.useFakeTimers();
    const makeDomNode = (tag: string) => {
      const node: Record<string, unknown> = {
        tagName: tag.toUpperCase(),
        className: '',
        dataset: {} as Record<string, string>,
        textContent: '',
        hidden: false,
        children: [] as unknown[],
        setAttribute: () => undefined,
        append(...items: unknown[]) {
          (this.children as unknown[]).push(...items);
        },
        appendChild(item: unknown) {
          (this.children as unknown[]).push(item);
          return item;
        },
        replaceChildren(...items: unknown[]) {
          this.children = [...items];
        },
      };
      return node;
    };
    vi.stubGlobal('document', {
      createElement: (tag: string) => makeDomNode(tag),
      createElementNS: (_ns: string, tag: string) => makeDomNode(tag),
    });

    const block = createEmployeeThinkingBlock((nb) => nb);
    expect(vi.getTimerCount()).toBe(0);

    block.pushStatus('Leser timer');
    expect(vi.getTimerCount()).toBe(0);

    block.pushStatus('Beregner saldo');
    expect(vi.getTimerCount()).toBe(1);

    vi.advanceTimersByTime(2000);
    expect(vi.getTimerCount()).toBe(0);

    block.finish();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('portal-shared login, invitation, feedback, and session fixes', () => {
  it('guards login double-submit and re-renders email-OTP copy on LANG_EVENT', async () => {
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
    const els = new Map<string, Record<string, unknown>>();
    for (const id of ids) {
      els.set(id, {
        id,
        hidden: id === 'login-err' || id === 'totp-form' || id === 'already-signed-in',
        disabled: false,
        textContent: '',
        value: '',
        href: '',
        inputMode: 'text',
        focus: vi.fn(),
        replaceChildren: vi.fn(),
        appendChild: vi.fn(),
      });
    }
    const listeners = new Map<string, (() => void)[]>();
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/logg-inn/', search: '', hash: '', replace: vi.fn() },
      history: { replaceState: vi.fn() },
    });
    vi.stubGlobal('document', {
      getElementById: (id: string) => els.get(id) ?? null,
      createElement: () => ({ className: '', href: '', textContent: '' }),
      addEventListener: (ev: string, fn: () => void) => {
        listeners.set(ev, [...(listeners.get(ev) ?? []), fn]);
      },
    });

    let lang: 'nb' | 'en' = 'nb';
    let resolveLogin!: (v: unknown) => void;
    const login = vi.fn(() => new Promise((r) => {
      resolveLogin = r;
    }));
    initPortalLogin({
      api: {
        providers: vi.fn().mockResolvedValue({ providers: [] }),
        providerStartUrl: () => '',
        me: vi.fn().mockRejectedValue(new Error('401')),
        login: login as never,
        loginTotp: vi.fn(),
      },
      isApiError: (_e): _e is { code?: string | null; message: string } => false,
      myntosBaseUrl: 'https://myntos.no',
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb, en) => (lang === 'en' ? en : nb),
      withLangParam: (u) => u,
      performPortalLogout: vi.fn().mockResolvedValue({ ok: true }),
      clearPortalSessionState: vi.fn(),
      safeLoginContinuePath: () => '/',
    });

    els.get('email')!.value = 'u@example.no';
    els.get('password')!.value = 'secret';
    const onsubmit = els.get('login-form')!.onsubmit as (ev: { preventDefault: () => void }) => Promise<void>;
    const first = onsubmit({ preventDefault: vi.fn() });
    // Second submit while first is in flight must be ignored
    const second = onsubmit({ preventDefault: vi.fn() });
    resolveLogin({ totp_required: true, challenge_token: 'ch-1', expires_at: '', method: 'email' });
    await Promise.all([first, second]);

    expect(login).toHaveBeenCalledTimes(1);
    expect(els.get('totp-label')!.textContent).toBe('Engangskode fra e-post');
    expect(els.get('totp-code')!.inputMode).toBe('numeric');

    lang = 'en';
    for (const fn of listeners.get('myntos:language') ?? []) fn();
    expect(els.get('totp-label')!.textContent).toBe('One-time code from email');
    expect(els.get('btn-login')!.textContent).toBe('Logg inn');
  });

  it('clears signup password after register and maps CALLBACK_ERRORS on invitation page', async () => {
    const ids = [
      'inv-loading', 'inv-error', 'inv-error-msg', 'inv-card', 'inv-title', 'inv-intro',
      'inv-company', 'inv-role', 'inv-email', 'inv-expires', 'inv-privacy-note',
      'inv-action-err', 'inv-signed-in', 'inv-signed-in-msg', 'btn-accept-now',
      'btn-switch-account', 'inv-auth-box', 'inv-oauth', 'inv-signup-form',
      'su-name', 'su-password-label', 'su-password', 'btn-signup-submit', 'inv-existing-login',
    ];
    const els = new Map<string, Record<string, unknown>>();
    for (const id of ids) {
      els.set(id, {
        id, hidden: false, disabled: false, textContent: '', value: '', href: '', minLength: 0,
        replaceChildren: vi.fn(), appendChild: vi.fn(),
      });
    }
    vi.stubGlobal('window', {
      location: {
        origin: 'https://ansatt.myntos.no',
        pathname: '/invitasjon/',
        search: '?token=tok-1&error=bankid_account',
        hash: '',
        replace: vi.fn(),
        reload: vi.fn(),
      },
      history: { replaceState: vi.fn() },
      sessionStorage: { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      getElementById: (id: string) => els.get(id) ?? null,
      createElement: () => ({ className: '', href: '', textContent: '' }),
      addEventListener: vi.fn(),
    });

    const lookup: InvitationLookupLike = {
      company_name: 'Fjord AS',
      email: 'kari@fjord.no',
      role: 'ansatt',
      expires_at: '2026-07-15T12:00:00Z',
      inviter_name: null,
      full_name: 'Kari',
    };
    await initPortalInvitation({
      api: {
        lookupInvitation: vi.fn().mockResolvedValue(lookup),
        me: vi.fn().mockRejectedValue(new Error('401')),
        providers: vi.fn().mockResolvedValue({ providers: [] }),
        providerStartUrl: () => '',
        register: vi.fn().mockResolvedValue({}),
        acceptInvitation: vi.fn().mockRejectedValue(new Error('temp')),
      },
      isApiError: (_e): _e is { status: number; message: string } => false,
      fmtDateNo: () => '15.07.2026',
      roleLabel: () => 'Ansatt',
      langEvent: 'myntos:language',
      syncLanguageFromSession: vi.fn(),
      t: (nb) => nb,
      performPortalLogout: vi.fn().mockResolvedValue({ ok: true }),
      clearPortalSessionState: vi.fn(),
    });

    expect(els.get('inv-action-err')!.textContent).toBe(
      'Kontoen logger inn med BankID, og bare med BankID.',
    );

    els.get('su-name')!.value = 'Kari';
    els.get('su-password')!.value = 'TopSecretPass123!';
    const onsubmit = els.get('inv-signup-form')!.onsubmit as (ev: { preventDefault: () => void }) => Promise<void>;
    await onsubmit({ preventDefault: vi.fn() });
    expect(els.get('su-password')!.value).toBe('');
  });

  it('rejects backslash/control feedback URLs and prevents duplicate feedback submits', async () => {
    const def = 'https://myntos.no/tilbakemelding/';
    expect(safeFeedbackUrl('/tilbakemelding/\r\n', def)).toBe(def);
    expect(safeFeedbackUrl('/\\evil.example', def)).toBe(def);
    expect(safeFeedbackUrl('/%5cevil.example', def)).toBe(def);

    let submitListener: ((ev: { preventDefault: () => void }) => void) | null = null;
    const sendBtn = { disabled: false, textContent: 'Send tilbakemelding' };
    const textArea = { value: 'Dette er en lang nok testmelding.', focus: vi.fn() };
    const emailInput = { value: '', focus: vi.fn() };
    const pageInput = { value: '/lonn/', dataset: {} as Record<string, string>, addEventListener: vi.fn() };
    const statusEl = { textContent: '', className: '', hidden: true, scrollIntoView: vi.fn() };
    const sentBox = { hidden: true };
    const sentNoteAnon = { hidden: true };
    const sentNoteEmail = { hidden: true };
    const sentLink = { href: def, textContent: '' };
    const copyBtn = { focus: vi.fn(), addEventListener: vi.fn() };
    const anotherBtn = { addEventListener: vi.fn() };
    const form = {
      hidden: false,
      reset: vi.fn(),
      querySelector: () => ({ value: 'bug' }),
      addEventListener: (ev: string, fn: (e: { preventDefault: () => void }) => void) => {
        if (ev === 'submit') submitListener = fn;
      },
    };
    const dialog = {
      open: true,
      dataset: { portalHost: 'ansatt.myntos.no', feedbackUrl: def },
      querySelector: (sel: string) =>
        ({
          '[data-fb-form]': form,
          '[data-fb-status]': statusEl,
          '[data-fb-send]': sendBtn,
          'textarea[name="text"]': textArea,
          'input[name="contact_email"]': emailInput,
          'input[name="page"]': pageInput,
          '[data-fb-sent]': sentBox,
          '[data-fb-note-anon]': sentNoteAnon,
          '[data-fb-note-email]': sentNoteEmail,
          '[data-fb-link]': sentLink,
          '[data-fb-copy]': copyBtn,
          '[data-fb-another]': anotherBtn,
        })[sel] ?? null,
      querySelectorAll: () => [],
      addEventListener: vi.fn(),
    };
    vi.stubGlobal('window', { location: { pathname: '/lonn/' } });
    vi.stubGlobal('document', {
      getElementById: (id: string) => (id === 'tilbakemelding-dialog' ? dialog : null),
      querySelectorAll: () => [],
    });

    let resolveSend!: (v: unknown) => void;
    const sendFeedback = vi.fn(() => new Promise((r) => {
      resolveSend = r;
    }));
    initFeedbackWidget({
      sendFeedback: sendFeedback as never,
      isApiError: (e): e is Error => e instanceof Error,
    });

    submitListener!({ preventDefault: vi.fn() });
    submitListener!({ preventDefault: vi.fn() });
    expect(sendFeedback).toHaveBeenCalledTimes(1);
    resolveSend({ reference: 'r', number: 1, status: 'new', created_at: '', url: '/tilbakemelding/#ref=r' });
    await Promise.resolve();
  });

  it('redirects to /logg-inn/ when listCompanies returns 401 after me() succeeded', async () => {
    const replace = vi.fn();
    const dataset: Record<string, string> = { auth: 'inn' };
    vi.stubGlobal('window', {
      localStorage: { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() },
      sessionStorage: { length: 0, key: () => null, getItem: () => null, removeItem: vi.fn() },
      location: { pathname: '/vakter/', search: '', replace },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('document', {
      documentElement: { dataset },
      getElementById: () => null,
      addEventListener: vi.fn(),
    });

    const mgr = createPortalSession({
      preferredPermission: 'employee:self:read',
      myntosBaseUrl: 'https://myntos.no',
      langEvent: 'myntos:language',
      t: (nb) => nb,
      withLangParam: (u) => u,
      syncLanguageFromSession: vi.fn(),
      api: {
        me: vi.fn().mockResolvedValue({ user: { full_name: 'A', email: 'a@b.no' } }),
        listCompanies: vi.fn().mockRejectedValue(new ApiError(401, 'Ikke innlogget', 'unauthenticated')),
        getCompanyLogos: vi.fn(),
      },
      tenant: createTenantStore('myntos.test.company'),
      clearPendingIdempotencyKeys: vi.fn(),
      setClientErrorReportingEnabled: vi.fn(),
      logout: {
        hidePortalLogoutError: vi.fn(),
        performPortalLogout: vi.fn(),
        showPortalLogoutError: vi.fn(),
      },
    });

    await expect(mgr.requirePortalContext()).resolves.toBeNull();
    expect(replace).toHaveBeenCalledWith('/logg-inn/?neste=%2Fvakter%2F');
    expect(dataset.auth).toBeUndefined();
  });
});

describe('portal-shared i18n, clienterrors, and sast_check hardening', () => {
  it('resets stateful /g pattern regexes in translateText and translates optgroup label', () => {
    const runtime = createPortalI18n({
      bundle: {
        exact: { Vanlige: 'Common' },
        patterns: [{ pattern: /^(\d+) dager$/g, replace: '$1 days' }],
      },
      protectedTextIds: new Set(),
      portalHosts: new Set(),
      reportUnexpectedError: () => undefined,
    });
    expect(runtime.translateText('3 dager')).toBe('3 days');
    expect(runtime.translateText('5 dager')).toBe('5 days');

    const attrs = new Map<string, string>([['label', 'Vanlige']]);
    const optgroup = {
      nodeType: 1,
      tagName: 'OPTGROUP',
      id: '',
      parentElement: null,
      hasAttribute: (k: string) => attrs.has(k),
      getAttribute: (k: string) => attrs.get(k) ?? null,
      setAttribute: (k: string, v: string) => {
        attrs.set(k, v);
      },
    };
    vi.stubGlobal('Node', { ELEMENT_NODE: 1, TEXT_NODE: 3 });
    vi.stubGlobal('NodeFilter', { SHOW_ELEMENT: 1, SHOW_TEXT: 4 });
    vi.stubGlobal('document', {
      documentElement: { dataset: {}, lang: 'nb' },
      title: 'Tittel',
      body: optgroup,
      createTreeWalker: () => ({ nextNode: () => null }),
      querySelectorAll: () => [],
      dispatchEvent: () => true,
    });
    void runtime.setLanguage('en', { persist: false, syncAccount: false });
    expect(attrs.get('label')).toBe('Common');
    void runtime.setLanguage('nb', { persist: false, syncAccount: false });
    expect(attrs.get('label')).toBe('Vanlige');
  });

  it('normalizes repo-relative stack frames and sanitizes explicit opts.frames', () => {
    expect(
      parseStackFrames('Error: x\n    at fn (portal-shared/session.ts:12:3)', 'https://ansatt.myntos.no', '/'),
    ).toEqual([{ file: 'portal-shared/session.ts', line: 12, function: 'fn' }]);

    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', { location: { origin: 'https://ansatt.myntos.no', pathname: '/' } });
    vi.stubGlobal('fetch', fetchMock);

    const reporter = createClientErrorReporter({
      app: 'ansatt',
      defaultApiBaseUrl: 'https://api.myntos.no',
    });
    reporter.reportClientError(
      'caught_error',
      { name: 'CustomError' },
      {
        frames: [
          { file: 'https://evil.example/a.js', line: 1, function: 'bad' },
          { file: 'portal-shared/session.ts?tok=secret', line: -5, function: 'user@example.no' },
        ],
      },
    );
    const body = JSON.parse(String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body));
    expect(body.frames).toEqual([
      { file: 'portal-shared/session.ts', line: 0, function: '<anonymous>' },
    ]);
  });

  it('catches bracket-access HTML sinks, bare Function(), window.eval(), srcdoc, and createContextualFragment', () => {
    const dir = mkdtempSync(join(tmpdir(), 'portal-sast-'));
    try {
      writeFileSync(
        join(dir, 'bad.ts'),
        [
          "el['innerHTML'] = 'x';",
          "document['write']('x');",
          "Function('return 1')();",
          "window.eval('1');",
          "globalThis['eval']('1');",
          "iframe.srcdoc = '<p>x</p>';",
          "range.createContextualFragment('<p>x</p>');",
        ].join('\n'),
      );
      const hits = findUnsafeRuntimeSinks(ts, [{ dir, baseDir: dir }]);
      expect(hits).toHaveLength(7);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe('portal-shared Pass 2 regression coverage', () => {
  function makeMemoryStorage(initial: Record<string, string> = {}) {
    const map = new Map(Object.entries(initial));
    const storage: Storage = {
      get length() {
        return map.size;
      },
      clear: () => map.clear(),
      getItem: (k) => map.get(k) ?? null,
      key: (i) => [...map.keys()][i] ?? null,
      removeItem: (k) => void map.delete(k),
      setItem: (k, v) => void map.set(k, v),
    };
    return { map, storage };
  }

  it('scrubs myntos_hide_agent_invite_warning:* from localStorage on 401 from me() or listCompanies()', async () => {
    for (const failStage of ['me', 'listCompanies'] as const) {
      const local = makeMemoryStorage({
        'myntos.test.company': JSON.stringify({ id: 9, name: 'Test AS', verified: true }),
        'myntos_hide_agent_invite_warning:42': '1',
        'myntos_hide_agent_invite_warning:99': '1',
        'myntos.theme': 'dark',
      });
      const sess = makeMemoryStorage({
        'myntos.logo.9': '{"v":"1","d":"data:image/png;base64,AA=="}',
      });
      const replace = vi.fn();
      const dataset: Record<string, string> = { auth: 'inn' };
      vi.stubGlobal('window', {
        localStorage: local.storage,
        sessionStorage: sess.storage,
        location: { pathname: '/konto/', search: '', replace },
        addEventListener: vi.fn(),
      });
      vi.stubGlobal('document', {
        documentElement: { dataset },
        getElementById: () => null,
        addEventListener: vi.fn(),
      });

      const err401 = new ApiError(401, 'Ikke innlogget', 'unauthenticated');
      const mgr = createPortalSession({
        preferredPermission: 'employee:self:read',
        myntosBaseUrl: 'https://myntos.no',
        langEvent: 'myntos:language',
        t: (nb) => nb,
        withLangParam: (u) => u,
        syncLanguageFromSession: vi.fn(),
        api: {
          me:
            failStage === 'me'
              ? vi.fn().mockRejectedValue(err401)
              : vi.fn().mockResolvedValue({ user: { full_name: 'A', email: 'a@b.no' } }),
          listCompanies: vi.fn().mockRejectedValue(err401),
          getCompanyLogos: vi.fn(),
        },
        tenant: createTenantStore('myntos.test.company'),
        clearPendingIdempotencyKeys: vi.fn(),
        setClientErrorReportingEnabled: vi.fn(),
        logout: {
          hidePortalLogoutError: vi.fn(),
          performPortalLogout: vi.fn(),
          showPortalLogoutError: vi.fn(),
        },
      });

      await expect(mgr.requirePortalContext(), failStage).resolves.toBeNull();
      expect(local.map.has('myntos_hide_agent_invite_warning:42'), failStage).toBe(false);
      expect(local.map.has('myntos_hide_agent_invite_warning:99'), failStage).toBe(false);
      expect(local.map.get('myntos.theme'), failStage).toBe('dark');
      expect(sess.map.has('myntos.logo.9'), failStage).toBe(false);
      expect(JSON.parse(local.map.get('myntos.test.company') ?? '{}')).toEqual({
        id: 9,
        name: '',
        verified: false,
      });
      expect(dataset.auth).toBeUndefined();
      expect(replace).toHaveBeenCalledWith('/logg-inn/?neste=%2Fkonto%2F');
    }
  });

  it('drops response body on worker 304/204 and overrides upstream HTML Cache-Control', async () => {
    const cancel304 = vi.fn().mockResolvedValue(undefined);
    const cancel204 = vi.fn().mockResolvedValue(undefined);
    const env: WorkerEnv = {
      ASSETS: {
        async fetch(request: Request) {
          const pathname = new URL(request.url).pathname;
          if (pathname === '/_astro/app.ABC123.js') {
            return {
              status: 304,
              statusText: 'Not Modified',
              headers: new Headers({
                'Content-Type': 'application/javascript; charset=utf-8',
                ETag: '"v1"',
              }),
              body: new ReadableStream({
                cancel() {
                  return cancel304();
                },
              }),
            } as unknown as Response;
          }
          if (pathname === '/empty') {
            return {
              status: 204,
              statusText: 'No Content',
              headers: new Headers(),
              body: new ReadableStream({
                cancel() {
                  return cancel204();
                },
              }),
            } as unknown as Response;
          }
          if (pathname === '/_astro/fallback.html' || pathname === '/') {
            return new Response('<!doctype html><html><body>OK</body></html>', {
              status: 200,
              headers: {
                'Content-Type':
                  pathname === '/'
                    ? 'text/html; charset=utf-8'
                    : 'application/xhtml+xml; charset=utf-8',
                'Cache-Control': IMMUTABLE_CACHE_CONTROL,
              },
            });
          }
          return new Response(null, { status: 404 });
        },
      },
    };

    const res304 = await handleRequest(
      new Request('https://ansatt.myntos.no/_astro/app.ABC123.js'),
      env,
    );
    expect(res304.status).toBe(304);
    expect(res304.body).toBeNull();
    expect(res304.headers.get('Cache-Control')).toBe(IMMUTABLE_CACHE_CONTROL);
    expect(cancel304).toHaveBeenCalledTimes(1);

    const res204 = await handleRequest(new Request('https://ansatt.myntos.no/empty'), env);
    expect(res204.status).toBe(204);
    expect(res204.body).toBeNull();
    expect(cancel204).toHaveBeenCalledTimes(1);

    for (const url of [
      'https://ansatt.myntos.no/',
      'https://ansatt.myntos.no/_astro/fallback.html',
    ]) {
      const htmlRes = await handleRequest(new Request(url), env);
      expect(htmlRes.status, url).toBe(200);
      expect(htmlRes.headers.get('Cache-Control'), url).toBe(
        'public, max-age=0, must-revalidate',
      );
    }
  });

  it('blocks %23/%3f + %2e%2e path bypasses and handles mid-body read failures in api_core', async () => {
    const idempotency = createIdempotencyStore();
    const core = createPortalApiCore({
      apiBaseUrl: 'https://api.myntos.no',
      activeCompanyId: () => 10,
      applyLanguageHeader: (h) => h,
      t: (nb) => nb,
      idempotency,
      reportClientError: () => undefined,
    });

    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    for (const bypassPath of [
      '/api/v1/foo%23/%2e%2e/companies/20/ansatt/oversikt',
      '/api/v1/foo%23/../companies/20/ansatt/oversikt',
      '/api/v1/foo%3f/%2e%2e/companies/20/ansatt/oversikt',
    ]) {
      await expect(core.request(bypassPath), bypassPath).rejects.toBeInstanceOf(WrongCompanyError);
    }
    expect(fetchSpy).not.toHaveBeenCalled();

    // Mid-body read failure on request() converts TypeError to network ApiError and preserves retry key
    const seenKeys: Array<string | null> = [];
    let attempt = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
        const hdrs = init?.headers as Record<string, string> | undefined;
        seenKeys.push(hdrs?.[IDEMPOTENCY_HEADER] ?? null);
        attempt += 1;
        if (attempt === 1) {
          return {
            ok: true,
            status: 200,
            headers: new Headers({ 'Content-Type': 'application/json' }),
            text: async () => {
              throw new TypeError('connection reset mid-body');
            },
          } as unknown as Response;
        }
        return new Response(JSON.stringify({ id: 1, company_id: 10 }), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await expect(
      core.json('/api/v1/companies/10/ansatt/utlegg', 'POST', { title: 'Tog' }),
    ).rejects.toMatchObject({ status: 0, code: 'network' });
    await expect(
      core.json('/api/v1/companies/10/ansatt/utlegg', 'POST', { title: 'Tog' }),
    ).resolves.toMatchObject({ id: 1 });
    expect(seenKeys[0]).toBeTruthy();
    expect(seenKeys[1]).toBe(seenKeys[0]);

    // Mid-body AbortError propagates cleanly from request() and requestBlob()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        headers: new Headers({ 'Content-Type': 'application/pdf' }),
        text: async () => {
          throw new DOMException('Aborted', 'AbortError');
        },
        arrayBuffer: async () => {
          throw new DOMException('Aborted', 'AbortError');
        },
      })),
    );
    await expect(
      core.request('/api/v1/companies/10/ansatt/oversikt'),
    ).rejects.toMatchObject({ name: 'AbortError' });
    await expect(
      core.requestBlob('/api/v1/companies/10/min-lonn/slipp/1/pdf', {
        expectedContentType: 'application/pdf',
      }),
    ).rejects.toMatchObject({ name: 'AbortError' });

    // Mid-body TypeError in requestBlob() maps to network ApiError
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        headers: new Headers({ 'Content-Type': 'application/pdf' }),
        arrayBuffer: async () => {
          throw new TypeError('truncated stream');
        },
      })),
    );
    await expect(
      core.requestBlob('/api/v1/companies/10/min-lonn/slipp/1/pdf', {
        expectedContentType: 'application/pdf',
      }),
    ).rejects.toMatchObject({ status: 0, code: 'network' });
  });

  it('hardens idempotency against %zz malformed escapes, encoded ?/# traversals, >512 lengths, and control chars', () => {
    const store = createIdempotencyStore();

    // Malformed %zz must not throw URIError and still catches forbidden auth routes
    expect(isIdempotencyForbiddenPath('/api/v1/auth/login%zz')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/foo%zz/../auth/login')).toBe(true);
    const okMalformed = store.prepareIdempotency('/api/v1/companies/1/items/%zz', {
      method: 'POST',
      body: '{}',
    });
    expect(okMalformed.key).toBeTruthy();

    // Encoded # / ? before dot-segment traversal cannot hide forbidden auth routes
    for (const bypass of [
      '/api/v1/foo%23/../auth/login',
      '/api/v1/foo%23/%2e%2e/auth/login',
      '/api/v1/foo%3f/../auth/login',
      '/api/v1/foo%3f/%2e%2e/auth/login',
    ]) {
      expect(isIdempotencyForbiddenPath(bypass), bypass).toBe(true);
      expect(store.prepareIdempotency(bypass, { method: 'POST', body: '{}' }).key).toBeNull();
    }

    // Over-long (>512) paths and raw/encoded control characters are rejected
    const tooLong = `/api/v1/companies/1/${'a'.repeat(500)}`;
    for (const bad of [
      tooLong,
      '/api/v1/companies/1/item\u0000x',
      '/api/v1/companies/1/item\nx',
      '/api/v1/companies/1/item\tx',
      '/api/v1/companies/1/item%00x',
      '/api/v1/companies/1/item%1fx',
      '/api/v1/companies/1/item%7fx',
      '/api/v1/companies/1/item%85x',
    ]) {
      expect(isIdempotencyForbiddenPath(bad), bad).toBe(true);
      expect(store.prepareIdempotency(bad, { method: 'POST', body: '{}' }).key).toBeNull();
    }
  });

  it('skips V8 line-0 error header in clienterrors and strips %2e%2e, backslashes, and control chars', () => {
    // V8 line-0 message mentioning `data:` or `blob:` must not be misclassified as a foreign stack
    const firstPartyErr = new TypeError('Invalid data:image/png or blob:https://ansatt.myntos.no/1');
    firstPartyErr.stack =
      'TypeError: Invalid data:image/png or blob:https://ansatt.myntos.no/1\n    at load (https://ansatt.myntos.no/_astro/app.js:12:3)';
    expect(
      shouldIgnoreEvent({
        error: firstPartyErr,
        origin: 'https://ansatt.myntos.no',
        page: '/utlegg/',
      }),
    ).toBe(false);

    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/utlegg/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    const framelessDataErr = new TypeError('Unexpected blob: value');
    framelessDataErr.stack = 'TypeError: Unexpected blob: value';
    const reporter = createClientErrorReporter({
      app: 'ansatt',
      defaultApiBaseUrl: 'https://api.myntos.no',
    });
    reporter.reportClientError('unhandled_rejection', framelessDataErr);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Genuine foreign stack frame on line 1 is still dropped
    const foreignErr = new TypeError('extension crash');
    foreignErr.stack = 'TypeError: extension crash\n    at run (chrome-extension://abc/content.js:1:1)';
    expect(
      shouldIgnoreEvent({
        error: foreignErr,
        origin: 'https://ansatt.myntos.no',
        page: '/utlegg/',
      }),
    ).toBe(true);

    // %2e%2e, backslashes, and control characters sanitized in page paths and script frames
    for (const badPage of [
      '/lonn/%2e%2e/secret',
      '/lonn/%2E%2E/secret',
      '/lonn/a\\b',
      '/lonn/a\u0000b',
      '/lonn/a\nb',
    ]) {
      expect(sanitizePagePath(badPage), badPage).toBe('/');
    }

    for (const badFile of [
      'portal-shared/%2e%2e/secret.ts',
      '/_astro/a\\b.js',
      '/_astro/a\u0000b.js',
      '/_astro/a\nb.js',
    ]) {
      expect(
        parseStackFrames(`Error: x\n    at fn (${badFile}:10:2)`, 'https://ansatt.myntos.no', '/'),
        badFile,
      ).toEqual([]);
    }
    reporter.reportClientError(
      'caught_error',
      { name: 'SanitizeCheckError' },
      {
        frames: [
          { file: 'portal-shared/%2e%2e/secret.ts', line: 1, function: 'bad1' },
          { file: '/_astro/a\\b.js', line: 2, function: 'bad2' },
          { file: '/_astro/a\u0000b.js', line: 3, function: 'bad3' },
        ],
      },
    );
    const body = JSON.parse(String((fetchMock.mock.calls[1] as unknown as [string, RequestInit])[1].body));
    expect(body.frames).toEqual([]);
  });

  it('survives throwing localStorage.getItem in i18n and keeps <template>.content pristine in Norwegian', () => {
    const throwingStorage = {
      getItem: () => {
        throw new DOMException('Blocked', 'SecurityError');
      },
      setItem: () => {
        throw new DOMException('Blocked', 'SecurityError');
      },
      removeItem: () => {
        throw new DOMException('Blocked', 'SecurityError');
      },
    } as unknown as Storage;

    const liveText = {
      nodeType: 3,
      nodeValue: 'Oversikt',
      parentElement: {
        tagName: 'P',
        id: '',
        parentElement: null,
        hasAttribute: () => false,
      },
    };
    const templateText = {
      nodeType: 3,
      nodeValue: 'Oversikt',
      parentElement: null,
    };
    const templateEl = {
      nodeType: 1,
      tagName: 'TEMPLATE',
      id: '',
      parentElement: null,
      content: { childNodes: [templateText] },
      hasAttribute: () => false,
      getAttribute: () => null,
      setAttribute: vi.fn(),
    };
    const body = {
      nodeType: 1,
      tagName: 'BODY',
      id: '',
      parentElement: null,
      hasAttribute: () => false,
      getAttribute: () => null,
      setAttribute: vi.fn(),
    };
    const walkedNodes = [liveText, templateEl];

    const docEl = { dataset: {} as Record<string, string>, lang: 'nb' };
    vi.stubGlobal('Node', { ELEMENT_NODE: 1, TEXT_NODE: 3 });
    vi.stubGlobal('NodeFilter', { SHOW_ELEMENT: 1, SHOW_TEXT: 4 });
    vi.stubGlobal('window', {
      localStorage: throwingStorage,
      location: { origin: 'https://ansatt.myntos.no', search: '' },
    });
    vi.stubGlobal('document', {
      documentElement: docEl,
      title: 'Oversikt',
      body,
      createTreeWalker: () => {
        let idx = 0;
        return {
          nextNode: () => (idx < walkedNodes.length ? walkedNodes[idx++] : null),
        };
      },
      querySelectorAll: () => [],
      dispatchEvent: () => true,
    });

    expect(currentLanguage()).toBe('nb');
    expect(storedLanguage()).toBeNull();

    const runtime = createPortalI18n({
      bundle: { exact: { Oversikt: 'Overview' } },
      protectedTextIds: new Set(),
      portalHosts: new Set(),
      reportUnexpectedError: () => undefined,
    });
    expect(() => runtime.initI18n()).not.toThrow();
    expect(() => runtime.syncLanguageFromSession('en')).not.toThrow();
    expect(docEl.dataset.lang).toBe('en');
    expect(liveText.nodeValue).toBe('Overview');
    expect(templateText.nodeValue).toBe('Oversikt');
  });

  it('flags setHTMLUnsafe and parseHTMLUnsafe in sast_check (dot and bracket access)', () => {
    const dir = mkdtempSync(join(tmpdir(), 'portal-sast-pass2-'));
    try {
      writeFileSync(
        join(dir, 'unsafe_html.ts'),
        [
          "el.setHTMLUnsafe('<p>x</p>');",
          "el['setHTMLUnsafe']('<p>x</p>');",
          "Document.parseHTMLUnsafe('<p>x</p>');",
          "Document['parseHTMLUnsafe']('<p>x</p>');",
        ].join('\n'),
      );
      const hits = findUnsafeRuntimeSinks(ts, [{ dir, baseDir: dir }]);
      expect(hits).toHaveLength(4);
      expect(hits.some((h) => h.includes('.setHTMLUnsafe'))).toBe(true);
      expect(hits.some((h) => h.includes('.parseHTMLUnsafe'))).toBe(true);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
