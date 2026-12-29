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

describe('timelister clienterrors', () => {
  it('sanitizes paths and reports with app=timelister and credentials omit', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/godkjenning/77/?x=1' },
    });
    vi.stubGlobal('fetch', fetchMock);

    expect(sanitizePagePath('/godkjenning/77/?x=1')).toBe('/godkjenning/{id}/');
    expect(sanitizePagePath('/konto/user%40example.no')).toBe('/');
    expect(sanitizePagePath('/konto/user@example.no')).toBe('/');
    expect(extractExceptionName(new TypeError('hidden'))).toBe('TypeError');

    const err = new TypeError('hidden');
    err.stack =
      'TypeError: hidden\n    at submitWeek (https://timelister.myntos.no/_astro/index.ABCD1234.js:19:4)';
    expect(parseStackFrames(err.stack, 'https://timelister.myntos.no', '/')).toEqual([
      { file: '/_astro/index.ABCD1234.js', line: 19, function: 'submitWeek' },
    ]);

    reportClientError('unhandled_error', err);
    reportUnexpectedError({ name: 'ApiError', message: 'HTTP 400' });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.credentials).toBe('omit');
    expect(JSON.parse(String(init.body))).toMatchObject({
      app: 'timelister',
      kind: 'unhandled_error',
      exception: 'TypeError',
      page: '/godkjenning/{id}/',
    });
  });

  it('holds errors on authenticated pages until data_sharing preference resolves', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/godkjenning/' },
    });
    vi.stubGlobal('document', {
      documentElement: { dataset: { auth: 'inn' } },
    });
    vi.stubGlobal('fetch', fetchMock);

    const err1 = new TypeError('before-optout');
    err1.stack =
      'TypeError: x\n    at load (https://timelister.myntos.no/_astro/index.ABCD1234.js:10:1)';
    reportClientError('unhandled_error', err1);
    expect(fetchMock).toHaveBeenCalledTimes(0);
    setClientErrorReportingEnabled(false);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    resetClientErrorReporting();
    const err2 = new RangeError('before-optin');
    err2.stack =
      'RangeError: x\n    at load (https://timelister.myntos.no/_astro/index.ABCD1234.js:12:1)';
    reportClientError('unhandled_error', err2);
    expect(fetchMock).toHaveBeenCalledTimes(0);
    setClientErrorReportingEnabled(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('drops unowned document-URL script injections while keeping myntosInline* errors', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    const injected = new TypeError('extension crash');
    injected.stack = 'TypeError: x\n    at https://timelister.myntos.no/:56:10';
    reportClientError('unhandled_error', injected);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const frameless = new Error('webview bridge');
    frameless.stack = 'run@user-script:1:12';
    reportClientError('unhandled_error', frameless);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const owned = new TypeError('inline boot bug');
    owned.stack = 'TypeError: x\n    at myntosInlineEarlyErrors (https://timelister.myntos.no/:42:5)';
    reportClientError('unhandled_error', owned);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('supports untranslated_en_ui reporting and explicit opts.frames override', () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/godkjenning/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    reportUntranslatedUi('alert');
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
      app: 'timelister',
      kind: 'untranslated_en_ui',
      exception: 'I18nLeakError',
      page: '/godkjenning/',
      frames: [{ file: 'timelister/src/lib/i18n.ts', line: 0, function: 'i18n.alert' }],
    });

    const secondBody = JSON.parse(
      String((fetchMock.mock.calls[1] as unknown as [string, RequestInit])[1].body),
    );
    expect(secondBody.frames).toEqual([
      { file: 'portal-shared/session.ts', line: 42, function: 'paintChrome' },
    ]);
  });
});
