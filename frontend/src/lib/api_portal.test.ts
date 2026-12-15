import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from './api';
import {
  fetchPublicDocumentPdf,
  fetchPublicExtraAttachment,
  getPublicDocument,
  respondToPublicQuote,
} from './api_portal';
import { resetClientErrorReporting, setClientErrorReportingEnabled } from './clienterrors';
import { LANG_STORAGE_KEY } from './i18n';

afterEach(() => {
  resetClientErrorReporting();
  vi.unstubAllGlobals();
});

describe('api_portal public customer portal client', () => {
  it('throws ApiError invalid_json on non-JSON 200 and reports unexpected 5xx', async () => {
    setClientErrorReportingEnabled(true);
    vi.stubGlobal('window', {
      location: { origin: 'https://myntos.no', pathname: '/vis-dokument/' },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/v1/klientfeil')) return new Response(null, { status: 204 });
      if (url.includes('null-token')) {
        return new Response('null', {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('html-token')) {
        return new Response('<html>proxy page</html>', { status: 200 });
      }
      return new Response('gateway error', { status: 502 });
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(getPublicDocument('null-token')).resolves.toBeNull();

    await expect(getPublicDocument('html-token')).rejects.toMatchObject({
      name: 'ApiError',
      status: 200,
      code: 'invalid_json',
    });

    await expect(getPublicDocument('err-token')).rejects.toBeInstanceOf(ApiError);

    const reportedKinds = fetchMock.mock.calls
      .filter(([u]) => String(u).endsWith('/api/v1/klientfeil'))
      .map(([, init]) => JSON.parse(String(init?.body)).kind);
    expect(reportedKinds).toContain('api_invalid_json');
    expect(reportedKinds).toContain('api_unexpected_5xx');
  });

  it('forces application/octet-stream MIME type on public extra attachments', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response('<svg onload="alert(1)"/>', {
          status: 200,
          headers: { 'Content-Type': 'image/svg+xml' },
        }),
      ),
    );

    const blob = await fetchPublicExtraAttachment('valid-token', 42);
    expect(blob.type).toBe('application/octet-stream');
    expect(blob.size).toBeGreaterThan(0);
  });

  it('decodes FastAPI 422 validation error arrays in publicFetch', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            detail: [
              { loc: ['body', 'signer_name'], msg: 'Signer name is required' },
              { loc: ['body', 'comment'], msg: 'Comment is too long' },
            ],
          }),
          { status: 422, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    );

    await expect(
      respondToPublicQuote('tok-422', { action: 'aksepter', signer_name: '' }),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 422,
      message: 'Signer name is required. Comment is too long',
    });
  });

  it('sends Accept-Language and localizes download and network errors on PDF and attachment fetches', async () => {
    const store = new Map<string, string>([[LANG_STORAGE_KEY, 'en']]);
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, val: string) => void store.set(key, val),
        removeItem: (key: string) => void store.delete(key),
        clear: () => store.clear(),
        key: (idx: number) => [...store.keys()][idx] ?? null,
        get length() {
          return store.size;
        },
      },
    });

    const okFetch = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).endsWith('/pdf')) {
        return new Response('%PDF-1.7', {
          status: 200,
          headers: { 'Content-Type': 'application/pdf' },
        });
      }
      return new Response('DATA', {
        status: 200,
        headers: { 'Content-Type': 'application/octet-stream' },
      });
    });
    vi.stubGlobal('fetch', okFetch);

    await fetchPublicDocumentPdf('tok-en');
    await fetchPublicExtraAttachment('tok-en', 7);
    expect((okFetch.mock.calls[0]?.[1]?.headers as Record<string, string>)['Accept-Language']).toBe(
      'en',
    );
    expect((okFetch.mock.calls[1]?.[1]?.headers as Record<string, string>)['Accept-Language']).toBe(
      'en',
    );

    // Non-OK HTTP errors localize in English.
    vi.stubGlobal('fetch', vi.fn(async () => new Response('not found', { status: 404 })));
    await expect(fetchPublicDocumentPdf('tok-404')).rejects.toMatchObject({
      status: 404,
      message: 'Could not download the PDF document.',
    });
    await expect(fetchPublicExtraAttachment('tok-404', 7)).rejects.toMatchObject({
      status: 404,
      message: 'Could not download the attachment.',
    });

    // Network failures localize in English.
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))));
    await expect(fetchPublicDocumentPdf('tok-net')).rejects.toMatchObject({
      status: 0,
      code: 'network',
      message: 'Could not reach the server.',
    });
    await expect(fetchPublicExtraAttachment('tok-net', 7)).rejects.toMatchObject({
      status: 0,
      code: 'network',
      message: 'Could not reach the server.',
    });

    // Switching back to Norwegian sends Accept-Language: nb and Norwegian error copy.
    store.set(LANG_STORAGE_KEY, 'nb');
    const nbFetch = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response('not found', { status: 404 }),
    );
    vi.stubGlobal('fetch', nbFetch);
    await expect(fetchPublicDocumentPdf('tok-nb')).rejects.toMatchObject({
      status: 404,
      message: 'Kunne ikke laste ned PDF-dokumentet.',
    });
    expect((nbFetch.mock.calls[0]?.[1]?.headers as Record<string, string>)['Accept-Language']).toBe(
      'nb',
    );
  });
});
