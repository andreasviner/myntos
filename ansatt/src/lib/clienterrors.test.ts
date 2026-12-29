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
} from './clienterrors';

afterEach(() => {
  resetClientErrorReporting();
  vi.unstubAllGlobals();
});

describe('ansatt clienterrors', () => {
  it('sanitizes paths and reports with app=ansatt and credentials omit', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/lonn/2026/?ref=abc' },
    });
    vi.stubGlobal('fetch', fetchMock);

    expect(sanitizePagePath('/lonn/2026/?ref=abc')).toBe('/lonn/{id}/');
    expect(sanitizePagePath('/konto/user%40example.no')).toBe('/');
    expect(sanitizePagePath('/konto/user@example.no')).toBe('/');
    expect(extractExceptionName(new ReferenceError('hidden'))).toBe('ReferenceError');

    const err = new ReferenceError('hidden');
    err.stack =
      'ReferenceError: hidden\n    at loadPayslips (https://ansatt.myntos.no/_astro/lonn.1234ABCD.js:51:2)';
    expect(parseStackFrames(err.stack, 'https://ansatt.myntos.no', '/lonn/')).toEqual([
      { file: '/_astro/lonn.1234ABCD.js', line: 51, function: 'loadPayslips' },
    ]);

    reportClientError('unhandled_error', err);
    reportUnexpectedError({ name: 'ApiError', message: 'HTTP 403' });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.credentials).toBe('omit');
    expect(JSON.parse(String(init.body))).toMatchObject({
      app: 'ansatt',
      kind: 'unhandled_error',
      exception: 'ReferenceError',
      page: '/lonn/{id}/',
    });
  });

  it('holds errors on authenticated pages until data_sharing preference resolves', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/lonn/' },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: { auth: 'inn' } },
    });
    vi.stubGlobal('fetch', fetchMock);

    const err1 = new TypeError('before-optout');
    err1.stack = 'TypeError: x\n    at load (https://ansatt.myntos.no/_astro/lonn.1234ABCD.js:10:1)';
    reportClientError('unhandled_error', err1);
    expect(fetchMock).toHaveBeenCalledTimes(0);
    setClientErrorReportingEnabled(false);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    resetClientErrorReporting();
    const err2 = new RangeError('before-optin');
    err2.stack = 'RangeError: x\n    at load (https://ansatt.myntos.no/_astro/lonn.1234ABCD.js:12:1)';
    reportClientError('unhandled_error', err2);
    expect(fetchMock).toHaveBeenCalledTimes(0);
    setClientErrorReportingEnabled(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('drops unowned document-URL script injections while keeping myntosInline* errors', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    const injected = new TypeError('extension crash');
    injected.stack = 'TypeError: x\n    at https://ansatt.myntos.no/:56:10';
    reportClientError('unhandled_error', injected);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const frameless = new Error('webview bridge');
    frameless.stack = 'run@user-script:1:12';
    reportClientError('unhandled_error', frameless);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const owned = new TypeError('inline boot bug');
    owned.stack = 'TypeError: x\n    at myntosInlineEarlyErrors (https://ansatt.myntos.no/:42:5)';
    reportClientError('unhandled_error', owned);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('supports untranslated_en_ui reporting and explicit opts.frames override', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/lonn/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    reportUntranslatedUi('status');
    reportClientError(
      'caught_error',
      { name: 'CustomError' },
      { frames: [{ file: 'portal-shared/session.ts', line: 42, function: 'paintChrome' }] },
    );
    expect(fetchMock).toHaveBeenCalledTimes(2);

    const firstBody = JSON.parse(
      String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body),
    );
    expect(firstBody).toEqual({
      app: 'ansatt',
      kind: 'untranslated_en_ui',
      exception: 'I18nLeakError',
      page: '/lonn/',
      frames: [{ file: 'ansatt/src/lib/i18n.ts', line: 0, function: 'i18n.status' }],
    });

    const secondBody = JSON.parse(
      String((fetchMock.mock.calls[1] as unknown as [string, RequestInit])[1].body),
    );
    expect(secondBody.frames).toEqual([
      { file: 'portal-shared/session.ts', line: 42, function: 'paintChrome' },
    ]);
  });
});
