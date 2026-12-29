import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
  WrongCompanyError,
  api,
  clearPendingIdempotencyKeys,
  errorMessage,
  json,
  request,
  requestBlob,
  streamEmployeeChat,
  type Company,
  type EmployeeChatTurnResponse,
} from './api';
import { resetClientErrorReporting, setClientErrorReportingEnabled } from './clienterrors';
import { clearActiveCompany, setActiveCompany } from './tenant';

function makeCompany(id: number): Company {
  return {
    id,
    name: `Firma ${id} AS`,
    orgnr: '910000004',
    verified: true,
    data_sharing: 'full',
  } as unknown as Company;
}

function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

afterEach(() => {
  clearActiveCompany();
  clearPendingIdempotencyKeys();
  resetClientErrorReporting();
  vi.unstubAllGlobals();
});

describe('ansatt api client', () => {
  it('enforces outward and inward WrongCompanyError wall and reports telemetry', async () => {
    setClientErrorReportingEnabled(true);
    setActiveCompany(makeCompany(10));

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/klientfeil')) {
        return new Response(null, { status: 204 });
      }
      return new Response(JSON.stringify({ id: 1, company_id: 99 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/lonn/' },
    });

    // Outward block: path company_id (20) != active (10)
    await expect(request('/api/v1/companies/20/ansatt/oversikt')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes('/companies/20/')),
    ).toBe(false);

    // Inward block: path company_id (10) == active (10), but response says company_id 99
    await expect(request('/api/v1/companies/10/ansatt/oversikt')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/api/v1/klientfeil'))).toBe(true);
  });

  it('rejects non-JSON 200 payloads as invalid_json and reports unexpected 5xx', async () => {
    setClientErrorReportingEnabled(true);
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/lonn/' },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      if (String(input).endsWith('/api/v1/klientfeil')) return new Response(null, { status: 204 });
      if (String(input).includes('null-json')) {
        return new Response('null', {
          status: 202,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (String(input).includes('bad-html')) {
        return new Response('<html>bad gateway</html>', { status: 200 });
      }
      if (String(input).includes('boom-502')) {
        return new Response('upstream failure', { status: 502 });
      }
      return new Response(null, { status: 204 });
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(request('/api/v1/auth/me?null-json=1')).resolves.toBeNull();
    await expect(request('/api/v1/auth/me?bad-html=1')).rejects.toMatchObject({
      name: 'ApiError',
      code: 'invalid_json',
    });
    await expect(request('/api/v1/auth/me?boom-502=1')).rejects.toMatchObject({
      name: 'ApiError',
      status: 502,
    });
    expect(await request('/api/v1/auth/me')).toBeUndefined();

    const reports = fetchMock.mock.calls
      .filter(([u]) => String(u).endsWith('/api/v1/klientfeil'))
      .map(([, init]) => JSON.parse(String(init?.body)).kind);
    expect(reports).toContain('api_invalid_json');
    expect(reports).toContain('api_unexpected_5xx');
  });

  it('blocks requestBlob on wrong company, validates expectedContentType, and coerces active MIME types', async () => {
    setActiveCompany(makeCompany(7));
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('html-mismatch')) {
          return new Response('<html>not a pdf</html>', {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          });
        }
        if (url.includes('svg-active')) {
          return new Response('<svg/>', {
            status: 200,
            headers: { 'Content-Type': 'image/svg+xml' },
          });
        }
        return new Response(new Uint8Array([37, 80, 68, 70]), {
          status: 200,
          headers: { 'Content-Type': 'application/pdf; charset=binary' },
        });
      }),
    );

    await expect(requestBlob('/api/v1/companies/8/min-lonn/slipp/1/pdf')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    await expect(
      requestBlob('/api/v1/companies/7/min-lonn/slipp/1/pdf?html-mismatch=1', {
        expectedContentType: 'application/pdf',
      }),
    ).rejects.toMatchObject({ name: 'ApiError', code: 'invalid_content_type' });
    const blob = await requestBlob('/api/v1/companies/7/min-lonn/slipp/1/pdf', {
      expectedContentType: 'application/pdf',
    });
    expect(blob.size).toBe(4);
    expect(blob.type).toBe('application/pdf');

    // Without expectedContentType, scriptable MIME types are downgraded to octet-stream
    const coercedHtml = await requestBlob('/api/v1/companies/7/min-lonn/slipp/1/pdf?html-mismatch=1');
    expect(coercedHtml.type).toBe('application/octet-stream');
    const coercedSvg = await requestBlob('/api/v1/companies/7/min-lonn/slipp/1/pdf?svg-active=1');
    expect(coercedSvg.type).toBe('application/octet-stream');
  });

  it('parses CRLF SSE streams, flushes trailing frames, handles corrupt JSON, and detects truncation', async () => {
    setClientErrorReportingEnabled(true);
    setActiveCompany(makeCompany(5));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/ki/' },
    });

    const deltas: string[] = [];
    let doneTurn: EmployeeChatTurnResponse | null = null;
    const reports: string[] = [];

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/v1/klientfeil')) {
          return new Response(null, { status: 204 });
        }
        return sseResponse([
          'event: delta\r\ndata: {"tekst":"Hei "}\r\n\r\n',
          'event: delta\ndata: {corrupt-json}\n\n',
          'event: delta\ndata: {"tekst":"verden"}\n\n',
          // Trailing ferdig frame with NO trailing \n\n to verify EOF flush!
          'event: ferdig\ndata: {"thread":{"id":1,"company_id":5},"messages":[]}',
        ]);
      }),
    );

    await streamEmployeeChat(5, 1, { content: 'Hei', level: 'free', surface: 'ansatt' }, {
      onDelta: (t) => deltas.push(t),
      onDone: (turn) => {
        doneTurn = turn;
      },
    });
    expect(deltas.join('')).toBe('Hei verden');
    expect(doneTurn).not.toBeNull();

    // Truncated stream (only delta, no ferdig/feil) -> ki_stream_incomplete
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => sseResponse(['event: delta\ndata: {"tekst":"Avbrutt"}\n\n'])),
    );
    await expect(
      streamEmployeeChat(5, 1, { content: 'Hei', level: 'free', surface: 'ansatt' }, {}),
    ).rejects.toMatchObject({
      status: 502,
      code: 'ki_stream_incomplete',
    });

    // Inward WrongCompanyError on ferdig.thread.company_id mismatch
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/v1/klientfeil')) {
          reports.push('reported');
          return new Response(null, { status: 204 });
        }
        return sseResponse([
          'event: ferdig\ndata: {"thread":{"id":1,"company_id":999},"messages":[]}\n\n',
        ]);
      }),
    );
    await expect(
      streamEmployeeChat(5, 1, { content: 'Hei', level: 'free', surface: 'ansatt' }, {}),
    ).rejects.toBeInstanceOf(WrongCompanyError);

    // AbortError propagates cleanly (not wrapped as network ApiError)
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new DOMException('Aborted', 'AbortError');
      }),
    );
    const ac = new AbortController();
    ac.abort();
    await expect(
      streamEmployeeChat(5, 1, { content: 'Hei', level: 'free', surface: 'ansatt' }, {}, ac.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('sends Idempotency-Key on POST, reuses on network failure retry, rotates after 2xx, and skips FormData/auth', async () => {
    setActiveCompany(makeCompany(5));
    const seen: Array<{ url: string; key: string | null }> = [];
    let attempt = 0;

    const readKey = (init?: RequestInit): string | null => {
      const h = init?.headers;
      if (!h) return null;
      if (h instanceof Headers) return h.get('Idempotency-Key');
      if (Array.isArray(h)) {
        const hit = h.find(([k]) => k.toLowerCase() === 'idempotency-key');
        return hit ? hit[1] : null;
      }
      const hit = Object.entries(h).find(([k]) => k.toLowerCase() === 'idempotency-key');
      return hit ? hit[1] : null;
    };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        seen.push({ url, key: readKey(init) });
        if (url.endsWith('/ansatt/fravaer')) {
          attempt += 1;
          if (attempt === 1) throw new TypeError('Failed to fetch');
          return new Response(JSON.stringify({ id: attempt, company_id: 5 }), {
            status: 201,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        return new Response(JSON.stringify({ id: 1, company_id: 5 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    const payload = {
      kind: 'ferie' as const,
      start_date: '2026-07-01',
      end_date: '2026-07-05',
    };
    // First POST fails transiently -> key cached
    await expect(api.createAbsence(5, payload)).rejects.toMatchObject({ code: 'network' });
    // Retry with identical payload -> same Idempotency-Key
    await expect(api.createAbsence(5, payload)).resolves.toMatchObject({ id: 2 });
    // New submission after 2xx -> rotated fresh key
    await expect(api.createAbsence(5, payload)).resolves.toMatchObject({ id: 3 });

    // Explicit idempotencyKey option honored verbatim
    await json('/api/v1/companies/5/ansatt/utlegg', 'POST', { title: 'Reise' }, {
      idempotencyKey: 'test-req-0001',
    });

    // Forbidden auth route and FormData multipart upload skip Idempotency-Key
    await api.login('a@b.no', 'pw');
    const file = new File(['%PDF'], 'kvittering.pdf', { type: 'application/pdf' });
    await api.attachReceipt(5, 1, file);

    expect(seen[0]?.key).toMatch(/^[!-~]{1,128}$/);
    expect(seen[1]?.key).toBe(seen[0]?.key);
    expect(seen[2]?.key).toMatch(/^[!-~]{1,128}$/);
    expect(seen[2]?.key).not.toBe(seen[0]?.key);
    expect(seen[3]?.key).toBe('test-req-0001');
    expect(seen[4]?.key).toBeNull();
    expect(seen[5]?.key).toBeNull();
  });

  it('rotates Idempotency-Key on toggle ON -> OFF -> ON even after a transient failure', async () => {
    setActiveCompany(makeCompany(5));
    const keys: Array<string | null> = [];
    let attempt = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const h = init?.headers as Record<string, string> | undefined;
        keys.push(h?.['Idempotency-Key'] ?? null);
        attempt += 1;
        if (attempt === 1) return new Response('Bad Gateway', { status: 502 });
        return new Response(JSON.stringify({ company_id: 5, ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await expect(
      json('/api/v1/companies/5/ansatt/innstillinger', 'PATCH', { enabled: true }),
    ).rejects.toMatchObject({ status: 502 });
    await json('/api/v1/companies/5/ansatt/innstillinger', 'PATCH', { enabled: false });
    await json('/api/v1/companies/5/ansatt/innstillinger', 'PATCH', { enabled: true });

    expect(keys[0]).toBeTruthy();
    expect(keys[2]).toBeTruthy();
    expect(keys[2]).not.toBe(keys[0]);
  });

  it('shows ApiError.message verbatim and falls back + reports unexpected runtime errors', () => {
    setClientErrorReportingEnabled(true);
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://ansatt.myntos.no', pathname: '/utlegg/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    expect(
      errorMessage(new ApiError(422, 'Ugyldig beløp.', 'invalid_data'), 'Kunne ikke lagre.'),
    ).toBe('Ugyldig beløp.');
    expect(fetchMock).toHaveBeenCalledTimes(0);

    const runtimeErr = new TypeError('Cannot read properties of null');
    runtimeErr.stack =
      'TypeError: Cannot read properties of null\n    at onSubmit (https://ansatt.myntos.no/_astro/utlegg.1234ABCD.js:12:4)';
    expect(errorMessage(runtimeErr, 'Kunne ikke lagre.')).toBe('Kunne ikke lagre.');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
