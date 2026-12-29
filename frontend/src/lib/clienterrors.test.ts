import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  extractExceptionName,
  parseStackFrames,
  reportClientError,
  reportUnexpectedError,
  reportUntranslatedUi,
  resetClientErrorReporting,
  sanitizePagePath,
  setClientErrorReportingEnabled,
  shouldIgnoreEvent,
} from './clienterrors';

afterEach(() => {
  resetClientErrorReporting();
  vi.unstubAllGlobals();
});

describe('clienterrors sanitization', () => {
  it('strips query strings, hashes, numeric IDs, UUIDs, and long tokens from paths', () => {
    expect(sanitizePagePath('/faktura/?token=secret#hash')).toBe('/faktura/');
    expect(sanitizePagePath('/companies/42/bilag/999')).toBe('/companies/{id}/bilag/{id}');
    expect(
      sanitizePagePath('/vis-dokument/550e8400-e29b-41d4-a716-446655440000/pdf'),
    ).toBe('/vis-dokument/{id}/pdf');
    expect(sanitizePagePath('/vis-dokument/AbCdEfGhIjKlMnOpQrStUvWxYz123456')).toBe(
      '/vis-dokument/{id}',
    );
    expect(sanitizePagePath('/konto/person@example.no')).toBe('/');
    expect(sanitizePagePath('/konto/person%40example.no')).toBe('/');
    expect(sanitizePagePath('/konto/person%40example.no/innstillinger')).toBe('/');
    expect(sanitizePagePath('/konto/%2e%2e/secret')).toBe('/');
    expect(sanitizePagePath('/konto\\secret')).toBe('/');
    expect(sanitizePagePath('/konto/\u0000secret')).toBe('/');
  });

  it('extracts only exception class names and never error messages', () => {
    const err = new TypeError('Cannot read properties of undefined (reading orgnr 910000004)');
    expect(extractExceptionName(err)).toBe('TypeError');
    expect(extractExceptionName({ name: 'Custom Err With Spaces' })).toBe('Error');
    expect(extractExceptionName('raw string containing PII')).toBe('Error');
  });

  it('parses V8 (including async/new/alias) and Firefox stacks, drops extensions and foreign origins, and reverses order', () => {
    const v8Stack = [
      'TypeError: secret customer text',
      '    at async renderRow [as handle] (https://myntos.no/_astro/faktura.CPaoaM5R.js:120:14)',
      '    at new InvoiceCard (https://myntos.no/_astro/card.AA11BB22.js:18:5)',
      '    at https://myntos.no/_astro/api.AB12CD34.js:45:9',
      '    at inject (chrome-extension://abcdef/content.js:1:1)',
      '    at widget (https://thirdparty.example/script.js:10:2)',
    ].join('\n');
    const frames = parseStackFrames(v8Stack, 'https://myntos.no', '/faktura/');
    expect(frames).toEqual([
      { file: '/_astro/api.AB12CD34.js', line: 45, function: '<anonymous>' },
      { file: '/_astro/card.AA11BB22.js', line: 18, function: 'InvoiceCard' },
      { file: '/_astro/faktura.CPaoaM5R.js', line: 120, function: 'renderRow' },
    ]);

    const firefoxStack = [
      'handleClick@https://myntos.no/_astro/index.12345678.js:88:3',
      '@moz-extension://1234/script.js:2:1',
    ].join('\n');
    expect(parseStackFrames(firefoxStack, 'https://myntos.no', '/')).toEqual([
      { file: '/_astro/index.12345678.js', line: 88, function: 'handleClick' },
    ]);

    const encodedEmailStack = [
      'Error: boom',
      '    at leak (https://myntos.no/_astro/user%40example.no.js:12:4)',
      '    at leak2 (https://myntos.no/_astro/user%40example.no.js:13:4)',
      '    at safe (https://myntos.no/_astro/ok.12345678.js:14:4)',
    ].join('\n');
    expect(parseStackFrames(encodedEmailStack, 'https://myntos.no', '/')).toEqual([
      { file: '/_astro/ok.12345678.js', line: 14, function: 'safe' },
    ]);
  });

  it('ignores Script error, ResizeObserver, AbortError, and third-party/extension errors', () => {
    const origin = 'https://myntos.no';
    expect(shouldIgnoreEvent({ message: 'Script error.', origin })).toBe(true);
    expect(
      shouldIgnoreEvent({
        message: 'ResizeObserver loop completed with undelivered notifications.',
        origin,
      }),
    ).toBe(true);
    expect(shouldIgnoreEvent({ error: { name: 'AbortError' }, origin })).toBe(true);
    expect(
      shouldIgnoreEvent({ filename: 'chrome-extension://abc/inject.js', origin }),
    ).toBe(true);
    expect(
      shouldIgnoreEvent({ filename: 'https://thirdparty.example/script.js', origin }),
    ).toBe(true);
    expect(
      shouldIgnoreEvent({
        message: 'TypeError: boom',
        filename: 'https://myntos.no/_astro/faktura.ABCDEF12.js',
        origin,
      }),
    ).toBe(false);
  });

  it('sends deduplicated reports with credentials omit and ignores ApiError in reportUnexpectedError', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no', pathname: '/companies/12/faktura/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    const err = new TypeError('sensitive customer name');
    err.stack = 'TypeError: sensitive\n    at render (https://myntos.no/_astro/faktura.CPaoaM5R.js:12:4)';

    reportClientError('unhandled_error', err);
    reportClientError('unhandled_error', err); // deduplicated
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/api\/v1\/klientfeil$/);
    expect(init.credentials).toBe('omit');
    const body = JSON.parse(String(init.body));
    expect(body).toEqual({
      app: 'web',
      kind: 'unhandled_error',
      exception: 'TypeError',
      page: '/companies/{id}/faktura/',
      frames: [{ file: '/_astro/faktura.CPaoaM5R.js', line: 12, function: 'render' }],
    });
    expect(String(init.body)).not.toContain('sensitive');

    // ApiError & AbortError are ignored by reportUnexpectedError, while RangeError is reported.
    reportUnexpectedError({ name: 'ApiError', message: 'HTTP 422' });
    reportUnexpectedError({ name: 'WrongCompanyError', message: 'mismatch' });
    reportUnexpectedError({ name: 'AbortError', message: 'aborted' });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const bug = new RangeError('internal');
    bug.stack = 'RangeError: internal\n    at calc (https://myntos.no/_astro/plan.11223344.js:7:1)';
    reportUnexpectedError(bug);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('buffers errors while data-auth="inn" awaits company preference and flushes or discards on decision', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no', pathname: '/faktura/' },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: { auth: 'inn' } },
    });
    vi.stubGlobal('fetch', fetchMock);

    const err1 = new TypeError('early');
    err1.stack = 'TypeError: early\n    at boot (https://myntos.no/_astro/faktura.1111AAAA.js:10:2)';
    reportClientError('unhandled_error', err1);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    setClientErrorReportingEnabled(false);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    resetClientErrorReporting();
    const err2 = new RangeError('early2');
    err2.stack = 'RangeError: early2\n    at boot (https://myntos.no/_astro/faktura.1111AAAA.js:12:4)';
    reportClientError('unhandled_error', err2);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    setClientErrorReportingEnabled(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('ignores third-party stack rejections, WebView globals, transient fetch/import TypeErrors, and line-1 document injections', () => {
    const origin = 'https://myntos.no';

    // Third-party / extension unhandled rejections (no event.filename) must be dropped.
    const extRej = new TypeError('Cannot read properties of null');
    extRej.stack = 'TypeError: x\n    at run (chrome-extension://abcdef/content.js:12:4)';
    expect(shouldIgnoreEvent({ error: extRej, origin, page: '/funksjoner/' })).toBe(true);

    const thirdPartyRej = new TypeError('blocked');
    thirdPartyRej.stack = 'TypeError: blocked\n    at send (https://thirdparty.example/widget.js:10:5)';
    expect(shouldIgnoreEvent({ error: thirdPartyRej, origin, page: '/funksjoner/' })).toBe(true);

    // Mixed stack with a first-party frame is NOT ignored.
    const mixedErr = new TypeError('real bug');
    mixedErr.stack = [
      'TypeError: real bug',
      '    at handler (https://myntos.no/_astro/funksjoner.12345678.js:42:9)',
      '    at wrap (chrome-extension://abcdef/content.js:1:1)',
    ].join('\n');
    expect(shouldIgnoreEvent({ error: mixedErr, origin, page: '/funksjoner/' })).toBe(false);

    // Known WebView bridge ReferenceErrors.
    expect(
      shouldIgnoreEvent({
        message: "ReferenceError: Can't find variable: __gCrWeb",
        error: new ReferenceError("Can't find variable: __gCrWeb"),
        origin,
      }),
    ).toBe(true);

    // Transient browser fetch / dynamic-import TypeErrors are ignored, while real TypeErrors stay reported.
    expect(shouldIgnoreEvent({ error: new TypeError('Failed to fetch'), origin })).toBe(true);
    expect(shouldIgnoreEvent({ error: new TypeError('Load failed'), origin })).toBe(true);
    expect(
      shouldIgnoreEvent({
        error: new TypeError('Failed to fetch dynamically imported module: https://myntos.no/_astro/common.js'),
        origin,
      }),
    ).toBe(true);
    expect(
      shouldIgnoreEvent({ error: new TypeError('Importing a module script failed.'), origin }),
    ).toBe(true);
    expect(
      shouldIgnoreEvent({
        error: new TypeError("Cannot read properties of undefined (reading 'id')"),
        origin,
      }),
    ).toBe(false);

    // Unowned document-URL injections (WKWebView evaluateJavaScript / extension <script>,
    // whether single-line at :1 or multi-line at :56) are dropped, while real first-party
    // `myntosInline*` inline scripts and `/_astro/` bundles are still reported.
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no', pathname: '/priser/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    const injectedRef = new ReferenceError("Can't find variable: foo");
    injectedRef.stack = 'global code@https://myntos.no/priser/:1:12';
    reportClientError('unhandled_error', injectedRef);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const injectedMultiline = new TypeError("Cannot read properties of null (reading 'focus')");
    injectedMultiline.stack = 'TypeError: x\n    at https://myntos.no/priser/:56:12';
    reportClientError('unhandled_error', injectedMultiline);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const injectedNamed = new TypeError('extension helper failed');
    injectedNamed.stack = 'TypeError: x\n    at injectAutofill (https://myntos.no/priser/:56:12)';
    reportClientError('unhandled_error', injectedNamed);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    // Frameless WebView / WKUserScript / eval / extension unhandled_error reports
    // (zero first-party frames and no first-party filename) are dropped.
    const wkUserScriptErr = new Error('bridge error');
    wkUserScriptErr.stack = 'run@user-script:1:42';
    expect(shouldIgnoreEvent({ error: wkUserScriptErr, origin, page: '/' })).toBe(true);
    reportClientError('unhandled_error', wkUserScriptErr);
    reportClientError('unhandled_rejection', wkUserScriptErr);

    const evalInjectionErr = new Error('injected eval');
    evalInjectionErr.stack = 'eval code\neval@[native code]';
    expect(shouldIgnoreEvent({ error: evalInjectionErr, origin, page: '/' })).toBe(true);
    reportClientError('unhandled_error', evalInjectionErr);

    const anonVmErr = new Error('extension vm');
    anonVmErr.stack = 'Error: extension vm\n    at eval (<anonymous>:1:1)\n    at VM42:1:9';
    expect(shouldIgnoreEvent({ error: anonVmErr, origin, page: '/' })).toBe(true);
    reportClientError('unhandled_error', anonVmErr);

    const stacklessHostErr = new Error('opaque webview error');
    stacklessHostErr.stack = '';
    reportClientError('unhandled_error', stacklessHostErr, { filename: '', lineno: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(0);

    reportClientError('unhandled_rejection', extRej);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    reportUnexpectedError(new TypeError('Failed to fetch'));
    reportUnexpectedError(new TypeError('Load failed'));
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const realBundleLine1 = new ReferenceError('real bug');
    realBundleLine1.stack = 'ReferenceError: real bug\n    at https://myntos.no/_astro/BaseLayout.12345678.js:1:42';
    reportClientError('unhandled_error', realBundleLine1);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const realInlineBug = new TypeError('real inline bug');
    realInlineBug.stack =
      'TypeError: real inline bug\n    at myntosInlineHeader (https://myntos.no/priser/:115:15)';
    reportClientError('unhandled_error', realInlineBug);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Explicit first-party caught_error still reports even without parsed frames.
    const caughtErr = new Error('explicit catch');
    caughtErr.stack = '';
    reportUnexpectedError(caughtErr);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it('reports zero-PII untranslated_en_ui only when enabled and deduplicates per slot', () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no', pathname: '/aarsregnskap/' },
      addEventListener: vi.fn(),
    });
    vi.stubGlobal('fetch', fetchMock);

    // Fails closed when data sharing is disabled.
    setClientErrorReportingEnabled(false);
    reportUntranslatedUi('findings');
    expect(fetchMock).toHaveBeenCalledTimes(0);

    // Sends once when enabled, deduplicating repeated leaks in the same slot.
    setClientErrorReportingEnabled(true);
    reportUntranslatedUi('findings');
    reportUntranslatedUi('findings');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body ?? '{}')) as {
      kind?: string;
      exception?: string;
      page?: string;
      frames?: Array<{ file: string; line: number; function: string }>;
    };
    expect(body).toEqual({
      app: 'web',
      kind: 'untranslated_en_ui',
      exception: 'I18nLeakError',
      page: '/aarsregnskap/',
      frames: [{ file: 'frontend/src/lib/i18n.ts', line: 0, function: 'i18n.findings' }],
    });
  });

  it('does not misclassify first-party V8 error messages mentioning data:/blob: and sanitizes explicit frames', () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no', pathname: '/faktura/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    const err = new Error('Unexpected data: prefix in preview');
    err.stack = 'Error: Unexpected data: prefix in preview';
    expect(shouldIgnoreEvent({ error: err, origin: 'https://myntos.no', page: '/faktura/' })).toBe(
      false,
    );

    reportClientError('caught_error', err, {
      frames: [
        { file: 'user@example.no/secret.js', line: 10, function: 'bad' },
        { file: 'https://thirdparty.example/widget.js', line: 11, function: 'badOrigin' },
        { file: 'frontend/%2e%2e/secrets.ts', line: 12, function: 'badTraversal' },
        { file: 'portal-shared/i18n.ts?foo=bar', line: 15, function: 'sharedFn' },
        { file: 'frontend/src/lib/faktura.ts?token=secret', line: 42, function: 'okFn' },
      ],
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const payload = JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body ?? '{}'));
    expect(payload.frames).toEqual([
      { file: 'portal-shared/i18n.ts', line: 15, function: 'sharedFn' },
      { file: 'frontend/src/lib/faktura.ts', line: 42, function: 'okFn' },
    ]);

    // Repo-relative stack frames are accepted by normalizeScriptFile too.
    const repoStack = [
      'Error: boom',
      '    at ok (frontend/src/lib/session.ts:12:4)',
      '    at ok2 (portal-shared/api_core.ts:20:2)',
      '    at bad (frontend/%2e%2e/secret.ts:1:1)',
    ].join('\n');
    expect(parseStackFrames(repoStack, 'https://myntos.no', '/faktura/')).toEqual([
      { file: 'portal-shared/api_core.ts', line: 20, function: 'ok2' },
      { file: 'frontend/src/lib/session.ts', line: 12, function: 'ok' },
    ]);
  });
});
