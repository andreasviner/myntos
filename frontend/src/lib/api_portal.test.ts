import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from './api';
import { fetchPublicExtraAttachment, getPublicDocument } from './api_portal';
import { resetClientErrorReporting, setClientErrorReportingEnabled } from './clienterrors';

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
});
