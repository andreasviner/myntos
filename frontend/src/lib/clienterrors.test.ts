import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  extractExceptionName,
  parseStackFrames,
  reportClientError,
  reportUnexpectedError,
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
  });

  it('extracts only exception class names and never error messages', () => {
    const err = new TypeError('Cannot read properties of undefined (reading orgnr 910000004)');
    expect(extractExceptionName(err)).toBe('TypeError');
    expect(extractExceptionName({ name: 'Custom Err With Spaces' })).toBe('Error');
    expect(extractExceptionName('raw string containing PII')).toBe('Error');
  });

  it('parses V8 and Firefox stacks, drops extensions and foreign origins, and reverses order', () => {
    const v8Stack = [
      'TypeError: secret customer text',
      '    at renderRow (https://myntos.no/_astro/faktura.CPaoaM5R.js:120:14)',
      '    at https://myntos.no/_astro/api.AB12CD34.js:45:9',
      '    at inject (chrome-extension://abcdef/content.js:1:1)',
      '    at gtag (https://www.googletagmanager.com/gtag/js:10:2)',
    ].join('\n');
    const frames = parseStackFrames(v8Stack, 'https://myntos.no', '/faktura/');
    expect(frames).toEqual([
      { file: '/_astro/api.AB12CD34.js', line: 45, function: '<anonymous>' },
      { file: '/_astro/faktura.CPaoaM5R.js', line: 120, function: 'renderRow' },
    ]);

    const firefoxStack = [
      'handleClick@https://myntos.no/_astro/index.12345678.js:88:3',
      '@moz-extension://1234/script.js:2:1',
    ].join('\n');
    expect(parseStackFrames(firefoxStack, 'https://myntos.no', '/')).toEqual([
      { file: '/_astro/index.12345678.js', line: 88, function: 'handleClick' },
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
      shouldIgnoreEvent({ filename: 'https://www.googletagmanager.com/gtag/js', origin }),
    ).toBe(true);
    expect(
      shouldIgnoreEvent({ filename: 'https://myntos.no/_astro/siteprefs.ABCDEF12.js', origin }),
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
    reportClientError('unhandled_error', err1);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    setClientErrorReportingEnabled(false);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    resetClientErrorReporting();
    const err2 = new RangeError('early2');
    reportClientError('unhandled_error', err2);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    setClientErrorReportingEnabled(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
