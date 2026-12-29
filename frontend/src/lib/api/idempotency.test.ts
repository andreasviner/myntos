import { afterEach, describe, expect, it, vi } from 'vitest';

import { clearPendingIdempotencyKeys, json, request } from './core';
import {
  IDEMPOTENCY_HEADER,
  isActionPath,
  isIdempotencyForbiddenPath,
  resourceKeyForPath,
} from './idempotency';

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

describe('Idempotency-Key in frontend request()', () => {
  it('attaches an ASCII Idempotency-Key on POST, reuses it after network failure, and rotates after 2xx', async () => {
    const keys: Array<string | null> = [];
    let callCount = 0;

    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      keys.push(readHeader(init, IDEMPOTENCY_HEADER));
      callCount += 1;
      if (callCount === 1) {
        throw new TypeError('Failed to fetch');
      }
      return new Response(JSON.stringify({ id: callCount, company_id: 12 }), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    // First attempt fails with a network drop.
    await expect(
      json('/api/v1/companies/12/faktura', 'POST', { buyer_name: 'Kunde AS' }),
    ).rejects.toMatchObject({ code: 'network' });

    // Second attempt with identical payload reuses the exact same Idempotency-Key.
    await expect(
      json('/api/v1/companies/12/faktura', 'POST', { buyer_name: 'Kunde AS' }),
    ).resolves.toMatchObject({ id: 2 });

    // Third intentional submission after 2xx success gets a fresh key.
    await expect(
      json('/api/v1/companies/12/faktura', 'POST', { buyer_name: 'Kunde AS' }),
    ).resolves.toMatchObject({ id: 3 });

    expect(keys[0]).toMatch(/^[!-~]{1,128}$/);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).toMatch(/^[!-~]{1,128}$/);
    expect(keys[2]).not.toBe(keys[0]);
  });

  it('reuses the same key across 503 and 409 idempotency_in_progress, but rotates on 400 validation error', async () => {
    const keys: Array<string | null> = [];
    const responses = [
      new Response('Service Unavailable', { status: 503 }),
      new Response(JSON.stringify({ detail: 'Pågår', code: 'idempotency_in_progress' }), {
        status: 409,
        headers: { 'Content-Type': 'application/json' },
      }),
      new Response(JSON.stringify({ detail: 'Ugyldig beløp', code: 'validation_error' }), {
        status: 400,
        headers: { 'Content-Type': 'application/json' },
      }),
      new Response(JSON.stringify({ id: 9, company_id: 12 }), {
        status: 201,
        headers: { 'Content-Type': 'application/json' },
      }),
    ];

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        return responses.shift()!;
      }),
    );

    await expect(json('/api/v1/companies/12/kontantstrom', 'POST', { a: 1 })).rejects.toMatchObject({
      status: 503,
    });
    await expect(json('/api/v1/companies/12/kontantstrom', 'POST', { a: 1 })).rejects.toMatchObject({
      status: 409,
      code: 'idempotency_in_progress',
    });
    await expect(json('/api/v1/companies/12/kontantstrom', 'POST', { a: 1 })).rejects.toMatchObject({
      status: 400,
    });
    await expect(json('/api/v1/companies/12/kontantstrom', 'POST', { a: 1 })).resolves.toMatchObject({
      id: 9,
    });

    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).toBe(keys[0]);
    // 400 cleared the cached key, so call 4 gets a fresh one.
    expect(keys[3]).not.toBe(keys[0]);
  });

  it('honors an explicit idempotencyKey option and skips GET, DELETE, FormData, omit-credentials, and forbidden paths', async () => {
    const seen: Array<{ url: string; key: string | null }> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        seen.push({ url: String(input), key: readHeader(init, IDEMPOTENCY_HEADER) });
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await json('/api/v1/companies/12/faktura', 'POST', { x: 1 }, { idempotencyKey: 'my-stable-key-1' });
    await request('/api/v1/companies/12/faktura');
    await request('/api/v1/companies/12/faktura/1', { method: 'DELETE' });
    const fd = new FormData();
    fd.append('file', new Blob(['pdf']), 'doc.pdf');
    await request('/api/v1/companies/12/bilag/1/dokumenter', { method: 'POST', body: fd });
    await json('/api/v1/auth/login', 'POST', { email: 'a@b.no', password: 'pw' });
    await json('/api/v1/companies/12/agent-keys', 'POST', { name: 'Bot' });
    await json('/api/v1/account/erasure', 'POST', { password: 'pw', totp_code: null });
    await json('/api/v1/companies/12/sletting', 'POST', {
      company_name: 'Test AS',
      password: null,
    });
    await request('/api/v1/tilbakemeldinger', {
      method: 'POST',
      credentials: 'omit',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: 'hello' }),
    });

    expect(seen[0]?.key).toBe('my-stable-key-1');
    expect(seen[1]?.key).toBeNull();
    expect(seen[2]?.key).toBeNull();
    expect(seen[3]?.key).toBeNull();
    expect(seen[4]?.key).toBeNull();
    expect(seen[5]?.key).toBeNull();
    expect(seen[6]?.key).toBeNull();
    expect(seen[7]?.key).toBeNull();
    expect(seen[8]?.key).toBeNull();
  });

  it('matches backend forbidden path list', () => {
    expect(isIdempotencyForbiddenPath('/api/v1/auth/login')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/account/erasure')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/account/email-change/request')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/klienter/api-nokler/opprett')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/klienter/api-nokler/stopp')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/agent-keys')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/invitations')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/ki/backend')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/sletting')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/koblinger/oauth/start')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/godkjenninger/42/godkjenn')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/godkjenninger/42/avvis')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/betalinger/bankkobling/onboarding')).toBe(
      true,
    );
    expect(
      isIdempotencyForbiddenPath('/api/v1/companies/5/betalinger/bankkobling/onboarding/avbryt'),
    ).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/betalinger/bankkobling/samtykke')).toBe(
      true,
    );
    expect(
      isIdempotencyForbiddenPath('/api/v1/companies/5/betalinger/bankkobling/betalinger/godkjenn'),
    ).toBe(true);
    expect(
      isIdempotencyForbiddenPath('/api/v1/companies/5/betalinger/bankkobling/betalinger/99/avbryt'),
    ).toBe(true);
    expect(
      isIdempotencyForbiddenPath('/api/v1/companies/5/betalinger/bankkobling/samtykke/14/oppdater'),
    ).toBe(true);
    expect(
      isIdempotencyForbiddenPath('/api/v1//companies/5/betalinger/bankkobling/samtykke/14/oppdater/#frag'),
    ).toBe(true);
    // Dot-segment, percent-encoding, encoded ?/#, backslash, and case bypass attempts.
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/agent-keys/.')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/sletting/tmp/..')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/%61gent-keys')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/%61uth/login')).toBe(true);
    expect(isIdempotencyForbiddenPath('/API/v1/Auth/Login')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/faktura/..\\agent-keys')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/%3f/agent-keys')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/%23/agent-keys')).toBe(true);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/%zz/%61gent-keys')).toBe(true);
    expect(isActionPath('/api/v1/companies/12/rules/7/%65nable/.')).toBe(true);
    expect(resourceKeyForPath('/api/v1/companies/12/rules/7/%65nable/.')).toBe(
      '/api/v1/companies/12/rules/7',
    );
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/faktura')).toBe(false);
    expect(isIdempotencyForbiddenPath('/api/v1/companies/5/leverandorfaktura')).toBe(false);
  });

  it('skips Idempotency-Key on ZTL pattern-forbidden routes and distinguishes URLSearchParams payloads', async () => {
    const seen: Array<{ url: string; key: string | null }> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        seen.push({ url: String(input), key: readHeader(init, IDEMPOTENCY_HEADER) });
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await json('/api/v1/companies/12/betalinger/bankkobling/betalinger/7/avbryt', 'POST', {});
    await json('/api/v1/companies/12/betalinger/bankkobling/samtykke/3/oppdater', 'POST', {});
    expect(seen[0]?.key).toBeNull();
    expect(seen[1]?.key).toBeNull();

    // Distinct URLSearchParams payloads must receive distinct fingerprints/keys.
    const keys: Array<string | null> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        return new Response('Bad Gateway', { status: 502 });
      }),
    );
    await expect(
      request('/api/v1/companies/12/custom-form', {
        method: 'POST',
        body: new URLSearchParams({ a: '1' }),
      }),
    ).rejects.toMatchObject({ status: 502 });
    await expect(
      request('/api/v1/companies/12/custom-form', {
        method: 'POST',
        body: new URLSearchParams({ a: '2' }),
      }),
    ).rejects.toMatchObject({ status: 502 });
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBeTruthy();
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('never replays a switch ON -> OFF -> ON sequence within 5 minutes (even after transient error or overlap)', async () => {
    const keys: Array<string | null> = [];
    let attempt = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        attempt += 1;
        // Call 1 (ON) drops response after server may have committed -> transient failure.
        if (attempt === 1) {
          return new Response('Bad Gateway', { status: 502 });
        }
        return new Response(JSON.stringify({ company_id: 12, enabled: attempt !== 2 }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    // 1. Switch ON fails transiently (server committed ON, response lost).
    await expect(
      json('/api/v1/companies/12/settings/toggle', 'PATCH', { enabled: true }),
    ).rejects.toMatchObject({ status: 502 });

    // 2. Switch OFF succeeds -> must invalidate the pending ON key for this resource.
    await expect(
      json('/api/v1/companies/12/settings/toggle', 'PATCH', { enabled: false }),
    ).resolves.toMatchObject({ enabled: false });

    // 3. Switch ON again within 5 minutes -> MUST get a fresh key, NEVER replay key[0]!
    await expect(
      json('/api/v1/companies/12/settings/toggle', 'PATCH', { enabled: true }),
    ).resolves.toMatchObject({ enabled: true });

    expect(keys[0]).toMatch(/^[!-~]{1,128}$/);
    expect(keys[1]).not.toBe(keys[0]);
    expect(keys[2]).toMatch(/^[!-~]{1,128}$/);
    expect(keys[2]).not.toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('invalidates sibling action endpoints (/enable -> /disable -> /enable) on the same resource', async () => {
    const keys: Array<string | null> = [];
    let attempt = 0;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        attempt += 1;
        if (attempt === 1) throw new TypeError('Failed to fetch');
        return new Response(JSON.stringify({ company_id: 12, ok: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    await expect(
      request('/api/v1/companies/12/rules/7/enable', { method: 'POST' }),
    ).rejects.toMatchObject({ code: 'network' });
    await request('/api/v1/companies/12/rules/7/disable', { method: 'POST' });
    await request('/api/v1/companies/12/rules/7/enable', { method: 'POST' });

    expect(keys[0]).toBeTruthy();
    expect(keys[2]).toBeTruthy();
    expect(keys[2]).not.toBe(keys[0]);
  });

  it('rotates key on overlapping in-flight ON -> OFF -> ON without letting slow ON clear newer ON', async () => {
    const keys: Array<string | null> = [];
    const resolvers: Array<() => void> = [];

    vi.stubGlobal(
      'fetch',
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        return new Promise<Response>((resolve) => {
          resolvers.push(() =>
            resolve(
              new Response(JSON.stringify({ company_id: 12, ok: true }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' },
              }),
            ),
          );
        });
      }),
    );

    const p1 = json('/api/v1/companies/12/feature', 'PATCH', { on: true });
    const p2 = json('/api/v1/companies/12/feature', 'PATCH', { on: false });
    const p3 = json('/api/v1/companies/12/feature', 'PATCH', { on: true });

    // Resolve all three
    for (const r of resolvers) r();
    await Promise.all([p1, p2, p3]);

    expect(keys[0]).toBeTruthy();
    expect(keys[1]).not.toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('preserves a failed collection POST retry key even after another distinct POST succeeds on the same collection', async () => {
    const keys: Array<string | null> = [];
    let attempt = 0;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        keys.push(readHeader(init, IDEMPOTENCY_HEADER));
        attempt += 1;
        // POST A drops response after server may have committed -> transient failure.
        if (attempt === 1) {
          throw new TypeError('Failed to fetch');
        }
        return new Response(JSON.stringify({ id: attempt, company_id: 12 }), {
          status: 201,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );

    // 1. Save entry A fails transiently.
    await expect(
      json('/api/v1/companies/12/faktura', 'POST', { buyer_name: 'Kunde A', total: '1000.00' }),
    ).rejects.toMatchObject({ code: 'network' });

    // 2. Save entry B to the SAME collection succeeds.
    await expect(
      json('/api/v1/companies/12/faktura', 'POST', { buyer_name: 'Kunde B', total: '2000.00' }),
    ).resolves.toMatchObject({ id: 2 });

    // 3. Retry entry A -> MUST still reuse key[0] so the server deduplicates A!
    await expect(
      json('/api/v1/companies/12/faktura', 'POST', { buyer_name: 'Kunde A', total: '1000.00' }),
    ).resolves.toMatchObject({ id: 3 });

    expect(keys[0]).toMatch(/^[!-~]{1,128}$/);
    expect(keys[1]).not.toBe(keys[0]);
    expect(keys[2]).toBe(keys[0]);
  });
});
