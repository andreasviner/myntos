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
      if (url.includes('html-mismatch')) {
        return new Response('<html>bad</html>', {
          status: 200,
          headers: { 'Content-Type': 'text/html; charset=utf-8' },
        });
      }
      return new Response(new Uint8Array([1, 2, 3]), {
        status: 200,
        headers: { 'Content-Type': 'text/csv; charset=utf-8' },
      });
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
    await expect(
      requestBlob('/api/v1/companies/4/timer/eksport?html-mismatch=1', {
        expectedContentType: 'text/csv',
      }),
    ).rejects.toMatchObject({ name: 'ApiError', code: 'invalid_content_type' });
    const csvBlob = await requestBlob('/api/v1/companies/4/timer/eksport', {
      expectedContentType: 'text/csv',
    });
    expect(csvBlob.size).toBe(3);
    expect(csvBlob.type).toBe('text/csv');

    // Without expectedContentType, active MIME types are downgraded to octet-stream
    const coercedHtml = await requestBlob('/api/v1/companies/4/timer/eksport?html-mismatch=1');
    expect(coercedHtml.type).toBe('application/octet-stream');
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

  it('forwards optional target payroll options in transferPeriodToPayroll', async () => {
    setActiveCompany(makeCompany(12));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/godkjenning/' },
    });

    const bodies: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        bodies.push(String(init?.body ?? ''));
        return new Response(
          JSON.stringify({
            company_id: 12,
            payroll_run_id: 44,
            payroll_period: '2026-05',
            created_new_draft: false,
            total_transferred_amount: '2400.00',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }),
    );

    const resDefault = await api.transferPeriodToPayroll(12, 7);
    expect(resDefault.payroll_run_id).toBe(44);
    expect(resDefault.created_new_draft).toBe(false);
    expect(JSON.parse(bodies[0])).toEqual({});

    const resTargeted = await api.transferPeriodToPayroll(12, 8, {
      payroll_run_id: 44,
      include_normal_hours: true,
    });
    expect(resTargeted.payroll_period).toBe('2026-05');
    expect(JSON.parse(bodies[1])).toEqual({ payroll_run_id: 44, include_normal_hours: true });
  });

  it('attaches Idempotency-Key on writes, reuses on network failure, and rotates after 2xx', async () => {
    setActiveCompany(makeCompany(12));
    clearPendingIdempotencyKeys();
    const seenKeys: (string | null)[] = [];
    let failFirst = true;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const hdrs = init?.headers as Record<string, string> | undefined;
        seenKeys.push(hdrs?.['Idempotency-Key'] ?? null);
        if (failFirst) {
          failFirst = false;
          throw new TypeError('Network failure');
        }
        return new Response(JSON.stringify({ company_id: 12, ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    const payload = { date: '2026-05-04', hours: '7.5' };
    await expect(json('/api/v1/companies/12/timelister/meg/registreringer', 'POST', payload)).rejects.toThrow();
    await json('/api/v1/companies/12/timelister/meg/registreringer', 'POST', payload);
    await json('/api/v1/companies/12/timelister/meg/registreringer', 'POST', payload);

    expect(seenKeys[0]).toBeTruthy();
    expect(seenKeys[1]).toBe(seenKeys[0]);
    expect(seenKeys[2]).toBeTruthy();
    expect(seenKeys[2]).not.toBe(seenKeys[0]);
  });

  it('rotates Idempotency-Key on toggle ON -> OFF -> ON even after a transient failure', async () => {
    setActiveCompany(makeCompany(12));
    clearPendingIdempotencyKeys();
    const seenKeys: (string | null)[] = [];
    let attempt = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const hdrs = init?.headers as Record<string, string> | undefined;
        seenKeys.push(hdrs?.['Idempotency-Key'] ?? null);
        attempt += 1;
        if (attempt === 1) return new Response('Bad Gateway', { status: 502 });
        return new Response(JSON.stringify({ company_id: 12, ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await expect(
      json('/api/v1/companies/12/timelister/innstillinger', 'PATCH', { active: true }),
    ).rejects.toMatchObject({ status: 502 });
    await json('/api/v1/companies/12/timelister/innstillinger', 'PATCH', { active: false });
    await json('/api/v1/companies/12/timelister/innstillinger', 'PATCH', { active: true });

    expect(seenKeys[0]).toBeTruthy();
    expect(seenKeys[2]).toBeTruthy();
    expect(seenKeys[2]).not.toBe(seenKeys[0]);
  });

  it('errorMessage returns ApiError text verbatim and masks raw runtime errors with localized fallback', () => {
    setClientErrorReportingEnabled(true);
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('window', {
      location: { origin: 'https://timelister.myntos.no', pathname: '/' },
    });
    vi.stubGlobal('fetch', fetchMock);

    expect(errorMessage(new ApiError(400, 'Ugyldig periode.', 'validation'), 'Fallback')).toBe(
      'Ugyldig periode.',
    );
    expect(errorMessage(new ApiError(500, '   ', 'server_error'), 'Fallback')).toBe('Fallback');
    expect(fetchMock).not.toHaveBeenCalled();

    const runtimeErr = new TypeError('Cannot read properties of undefined (reading foo)');
    runtimeErr.stack =
      'TypeError: x\n    at save (https://timelister.myntos.no/_astro/index.ABCD1234.js:12:4)';
    expect(errorMessage(runtimeErr, 'Kunne ikke lagre.')).toBe('Kunne ikke lagre.');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
