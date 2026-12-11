import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ApiError,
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
    name: `Timeliste Firma ${id} AS`,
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

describe('timelister api client', () => {
  it('enforces outward and inward WrongCompanyError tenant wall', async () => {
    setClientErrorReportingEnabled(true);
    setActiveCompany(makeCompany(12));

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith('/api/v1/klientfeil')) {
        return new Response(null, { status: 204 });
      }
      return new Response(JSON.stringify([{ id: 1, company_id: 77 }]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/' },
    });

    await expect(request('/api/v1/companies/13/timelister/meg/oversikt')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    await expect(request('/api/v1/companies/12/timelister/meg/oversikt')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
  });

  it('rejects malformed 200 JSON, reports unexpected 5xx, and guards requestBlob', async () => {
    setClientErrorReportingEnabled(true);
    setActiveCompany(makeCompany(4));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/godkjenning/' },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/v1/klientfeil')) return new Response(null, { status: 204 });
      if (url.includes('null-json')) {
        return new Response('null', {
          status: 202,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('not-json')) return new Response('<!doctype html>', { status: 200 });
      if (url.includes('server-500')) return new Response('crash', { status: 500 });
      return new Response(new Uint8Array([1, 2, 3]), { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(request('/api/v1/auth/me?null-json=1')).resolves.toBeNull();
    await expect(request('/api/v1/auth/me?not-json=1')).rejects.toMatchObject({
      name: 'ApiError',
      code: 'invalid_json',
    });
    await expect(request('/api/v1/auth/me?server-500=1')).rejects.toBeInstanceOf(ApiError);
    await expect(requestBlob('/api/v1/companies/9/timer/eksport')).rejects.toBeInstanceOf(
      WrongCompanyError,
    );
    expect((await requestBlob('/api/v1/companies/4/timer/eksport')).size).toBe(3);
  });

  it('streams CRLF SSE frames, flushes EOF buffer, rejects incomplete streams, and checks scope', async () => {
    setClientErrorReportingEnabled(true);
    setActiveCompany(makeCompany(3));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/ki/' },
    });

    const deltas: string[] = [];
    let finished: EmployeeChatTurnResponse | null = null;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/v1/klientfeil')) return new Response(null, { status: 204 });
        return sseResponse([
          'event: delta\r\ndata: {"tekst":"Timer "}\r\n\r\n',
          'event: delta\ndata: {"tekst":"lagret"}\n\n',
          'event: ferdig\ndata: {"thread":{"id":9,"company_id":3},"messages":[]}',
        ]);
      }),
    );

    await streamEmployeeChat(3, 9, { content: 'Før 7.5t', level: 'free', surface: 'timelister' }, {
      onDelta: (t) => deltas.push(t),
      onDone: (turn) => {
        finished = turn;
      },
    });
    expect(deltas.join('')).toBe('Timer lagret');
    expect(finished).not.toBeNull();

    // Missing body -> ki_stream_incomplete
    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 200 })));
    await expect(
      streamEmployeeChat(3, 9, { content: 'Hei', level: 'free', surface: 'timelister' }, {}),
    ).rejects.toMatchObject({
      status: 502,
      code: 'ki_stream_incomplete',
    });

    // Cross-company ferdig payload -> WrongCompanyError
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith('/api/v1/klientfeil')) return new Response(null, { status: 204 });
        return sseResponse([
          'event: ferdig\ndata: {"thread":{"id":9,"company_id":888},"messages":[]}\n\n',
        ]);
      }),
    );
    await expect(
      streamEmployeeChat(3, 9, { content: 'Hei', level: 'free', surface: 'timelister' }, {}),
    ).rejects.toBeInstanceOf(
      WrongCompanyError,
    );

    // AbortError passes straight through
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new DOMException('Aborted', 'AbortError');
      }),
    );
    await expect(
      streamEmployeeChat(
        3,
        9,
        { content: 'Hei', level: 'free', surface: 'timelister' },
        {},
        new AbortController().signal,
      ),
    ).rejects.toMatchObject({ name: 'AbortError' });
  });
});
