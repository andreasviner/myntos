import { afterEach, describe, expect, it, vi } from 'vitest';

import { clearPendingIdempotencyKeys, json, request } from './api';
import { IDEMPOTENCY_HEADER } from './idempotency';

function readHeader(init: RequestInit | undefined, name: string): string | null {
  const headers = init?.headers;
  if (!headers) return null;
  if (headers instanceof Headers) return headers.get(name);
  if (Array.isArray(headers)) {
    const pair = headers.find(([k]) => k.toLowerCase() === name.toLowerCase());
    return pair ? pair[1] : null;
  }
  const hit = Object.entries(headers).find(([k]) => k.toLowerCase() === name.toLowerCase());
  return hit ? hit[1] : null;
}

afterEach(() => {
  clearPendingIdempotencyKeys();
  vi.unstubAllGlobals();
});

describe('ansatt Idempotency-Key handling', () => {
  it('preserves pending collection POST retry key A after another distinct POST B succeeds on the same collection', async () => {
    const keys: Array<string | null> = [];
    let attempt = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        attempt += 1;
        if (attempt === 1) throw new TypeError('Failed to fetch');
        return new Response(JSON.stringify({ id: attempt, company_id: 10 }), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await expect(
      json('/api/v1/companies/10/ansatt/utlegg', 'POST', { description: 'Tog', amount: '250.00' }),
    ).rejects.toMatchObject({ code: 'network' });

    await expect(
      json('/api/v1/companies/10/ansatt/utlegg', 'POST', { description: 'Buss', amount: '50.00' }),
    ).resolves.toMatchObject({ id: 2 });

    await expect(
      json('/api/v1/companies/10/ansatt/utlegg', 'POST', { description: 'Tog', amount: '250.00' }),
    ).resolves.toMatchObject({ id: 3 });

    expect(keys[0]).toMatch(/^[!-~]{1,128}$/);
    expect(keys[1]).not.toBe(keys[0]);
    expect(keys[2]).toBe(keys[0]);
  });

  it('rotates key on PATCH / toggle ON -> OFF -> ON sequences on the same resource', async () => {
    const keys: Array<string | null> = [];
    let attempt = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        attempt += 1;
        if (attempt === 1) return new Response('Bad Gateway', { status: 502 });
        return new Response(JSON.stringify({ company_id: 10, ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await expect(
      json('/api/v1/companies/10/ansatt/innstillinger', 'PATCH', { notify: true }),
    ).rejects.toMatchObject({ status: 502 });
    await json('/api/v1/companies/10/ansatt/innstillinger', 'PATCH', { notify: false });
    await json('/api/v1/companies/10/ansatt/innstillinger', 'PATCH', { notify: true });

    expect(keys[0]).toBeTruthy();
    expect(keys[2]).toBeTruthy();
    expect(keys[2]).not.toBe(keys[0]);

    // Action endpoints (/enable -> /disable -> /enable) also rotate.
    const actionKeys: Array<string | null> = [];
    let actionAttempt = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        actionKeys.push(readHeader(init, IDEMPOTENCY_HEADER));
        actionAttempt += 1;
        if (actionAttempt === 1) throw new TypeError('Failed to fetch');
        return new Response(JSON.stringify({ company_id: 10, ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
    await expect(
      request('/api/v1/companies/10/ansatt/item/1/enable', { method: 'POST' }),
    ).rejects.toMatchObject({ code: 'network' });
    await request('/api/v1/companies/10/ansatt/item/1/disable', { method: 'POST' });
    await request('/api/v1/companies/10/ansatt/item/1/enable', { method: 'POST' });
    expect(actionKeys[2]).not.toBe(actionKeys[0]);
  });

  it('skips Idempotency-Key on account erasure and email-change endpoints', async () => {
    const keys: Array<string | null> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        return new Response(null, { status: 204 });
      }),
    );

    await json('/api/v1/account/erasure', 'POST', { password: 'pw' });
    await json('/api/v1/account/email-change/request', 'POST', { new_email: 'ny@example.no' });
    await json('/api/v1/companies/10/godkjenninger/7/godkjenn', 'POST', {});

    expect(keys).toEqual([null, null, null]);
  });
});
