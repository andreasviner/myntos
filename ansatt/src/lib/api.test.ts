import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  WrongCompanyError,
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

  it('blocks requestBlob on wrong company and returns Blob on valid response', async () => {
    setActiveCompany(makeCompany(7));
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(new Uint8Array([37, 80, 68, 70]), { status: 200 })),
    );

    await expect(requestBlob('/api/v1/companies/8/min-lonn/slipp/1/pdf')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    const blob = await requestBlob('/api/v1/companies/7/min-lonn/slipp/1/pdf');
    expect(blob.size).toBe(4);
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
});
