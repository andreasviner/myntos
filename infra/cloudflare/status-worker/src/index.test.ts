import { afterEach, describe, expect, it, vi } from 'vitest';
import worker, { type Env } from './index';

function makeMemoryKv() {
  const store = new Map<string, string>();
  return {
    store,
    async get(key: string): Promise<string | null> {
      return store.get(key) ?? null;
    },
    async put(key: string, value: string): Promise<void> {
      store.set(key, value);
    },
  };
}

function makeEnv(kv = makeMemoryKv()): Env {
  return {
    STATUS_KV: kv,
    API_STATUS_URL: 'https://api.myntos.no/api/v1/status',
    WEB_URL: 'https://myntos.no/',
    CORS_ORIGIN: 'https://myntos.no',
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('myntos-status-monitor worker', () => {
  it('handles OPTIONS, HEAD, /healthz, 405, and 404 with security and CORS headers', async () => {
    const env = makeEnv();

    const optRes = await worker.fetch(new Request('https://status.myntos.no/status.json', { method: 'OPTIONS' }), env);
    expect(optRes.status).toBe(204);
    expect(optRes.headers.get('Access-Control-Allow-Origin')).toBe('https://myntos.no');
    expect(optRes.headers.get('Strict-Transport-Security')).toBe('max-age=31536000');
    expect(optRes.headers.get('X-Frame-Options')).toBe('DENY');
    expect(optRes.headers.get('X-Content-Type-Options')).toBe('nosniff');
    expect(optRes.headers.get('Content-Security-Policy')).toBe("default-src 'none'; frame-ancestors 'none'");

    const postRes = await worker.fetch(new Request('https://status.myntos.no/status.json', { method: 'POST' }), env);
    expect(postRes.status).toBe(405);
    expect(postRes.headers.get('Allow')).toBe('GET, HEAD, OPTIONS');
    expect(postRes.headers.get('Cache-Control')).toBe('no-store');
    expect(postRes.headers.get('Content-Type')).toBe('text/plain; charset=utf-8');

    const healthRes = await worker.fetch(new Request('https://status.myntos.no/healthz'), env);
    expect(healthRes.status).toBe(200);
    expect(await healthRes.text()).toBe('ok');

    const headHealth = await worker.fetch(new Request('https://status.myntos.no/healthz', { method: 'HEAD' }), env);
    expect(headHealth.status).toBe(200);
    expect(await headHealth.text()).toBe('');

    const notFound = await worker.fetch(new Request('https://status.myntos.no/unknown'), env);
    expect(notFound.status).toBe(404);
    expect(notFound.headers.get('Cache-Control')).toBe('no-store');
    expect(notFound.headers.get('Content-Type')).toBe('text/plain; charset=utf-8');
  });

  it('produces 90 unique consecutive Oslo dates across spring-forward and fall-back DST transitions', async () => {
    vi.useFakeTimers();
    for (const [isoUtc, expectedLast, expectedPrev] of [
      // 2026-03-30 00:15 CEST (day after spring-forward): must include 2026-03-29
      ['2026-03-29T22:15:00Z', '2026-03-30', '2026-03-29'],
      // 2026-10-25 23:15 CET (fall-back day): must NOT duplicate 2026-10-25
      ['2026-10-25T22:15:00Z', '2026-10-25', '2026-10-24'],
    ] as const) {
      vi.setSystemTime(new Date(isoUtc));
      const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), makeEnv());
      const body = (await res.json()) as { daily_history: Array<{ date: string }> };
      const dates = body.daily_history.map((d) => d.date);
      expect(dates).toHaveLength(90);
      expect(new Set(dates).size).toBe(90);
      expect(dates[89]).toBe(expectedLast);
      expect(dates[88]).toBe(expectedPrev);
    }
  });

  it('does not skew daily avg_latency_ms with timeout/network failures and sanitizes non-object/non-boolean JSON', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);

    // First probe fails on API (should leave avg_latency_ms null).
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          throw new Error('timeout');
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    const outageRes = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const outagePayload = (await outageRes.json()) as {
      daily_history: Array<{ date: string; avg_latency_ms: number | null }>;
    };
    expect(outagePayload.daily_history[89].avg_latency_ms).toBeNull();

    // Non-object JSON array degrades cleanly with api + web components.
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response('[]', { status: 200 });
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    const arrayRes = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const arrayPayload = (await arrayRes.json()) as {
      status: string;
      components: Array<{ id: string; status: string }>;
    };
    expect(arrayPayload.status).toBe('degraded');
    expect(arrayPayload.components.map((c) => c.id)).toEqual(['api', 'web']);

    // Non-boolean encryption values are stripped and duplicate `web` entries deduplicated.
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response(
            JSON.stringify({
              status: 'operational',
              components: [
                { id: 'api', status: 'operational', latency_ms: 3 },
                { id: 'web', status: 'outage', latency_ms: 999 },
              ],
              encryption: { tls: true, injected: 'bad', num: 1 },
            }),
            { status: 200 },
          );
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    const cleanRes = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const cleanPayload = (await cleanRes.json()) as {
      components: Array<{ id: string; status: string }>;
      encryption: Record<string, unknown>;
    };
    expect(cleanPayload.components.map((c) => c.id)).toEqual(['api', 'web']);
    expect(cleanPayload.components[1].status).toBe('operational');
    expect(cleanPayload.encryption).toEqual({ tls: true });
  });

  it('returns 503 with 90 empty daily buckets before the first cron probe runs', async () => {
    const env = makeEnv();
    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    expect(res.status).toBe(503);
    expect(res.headers.get('Cache-Control')).toBe('no-store');
    const body = (await res.json()) as {
      status: string;
      daily_history: Array<{ status: string }>;
      checks_90d_total: number;
    };
    expect(body.status).toBe('no_data');
    expect(body.checks_90d_total).toBe(0);
    expect(body.daily_history).toHaveLength(90);
    expect(body.daily_history.every((d) => d.status === 'no_data')).toBe(true);
  });

  it('records operational cron probe into KV and serves 200 JSON + HEAD without probing origin', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);

    const fetchMock = vi.fn(async (url: string) => {
      if (url === env.API_STATUS_URL) {
        return new Response(
          JSON.stringify({
            status: 'operational',
            components: [
              { id: 'api', status: 'operational', latency_ms: 5 },
              { id: 'db', status: 'operational', latency_ms: 2 },
            ],
            active_incidents: [],
            recent_incidents: [{ id: 'inc-1', title: 'Planned update' }],
            encryption: { tls: true, field_encryption: true },
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response('<html>ok</html>', { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    await worker.scheduled({}, env);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Subsequent HTTP GET must NOT call fetch (reads prebuilt KV payload in O(1)).
    fetchMock.mockClear();
    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(res.status).toBe(200);
    expect(res.headers.get('Cache-Control')).toBe('public, max-age=30');
    const payload = (await res.json()) as {
      status: string;
      uptime_90d_percent: number;
      checks_90d_total: number;
      components: Array<{ id: string; status: string }>;
      encryption: Record<string, boolean>;
    };
    expect(payload.status).toBe('operational');
    expect(payload.uptime_90d_percent).toBe(100);
    expect(payload.checks_90d_total).toBe(1);
    expect(payload.components.map((c) => c.id)).toEqual(['api', 'db', 'web']);
    expect(payload.encryption).toEqual({ tls: true, field_encryption: true });

    const headRes = await worker.fetch(new Request('https://status.myntos.no/', { method: 'HEAD' }), env);
    expect(headRes.status).toBe(200);
    expect(await headRes.text()).toBe('');
  });

  it('preserves last known incidents and encryption posture during an API outage', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);

    // First probe: healthy with known incidents & encryption flags.
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response(
            JSON.stringify({
              status: 'operational',
              components: [{ id: 'api', status: 'operational', latency_ms: 4 }],
              active_incidents: [{ id: 'a1' }],
              recent_incidents: [{ id: 'r1' }],
              encryption: { db_tls: true },
            }),
            { status: 200 },
          );
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    // Second probe: API fails with network error while static web stays up.
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          throw new Error('origin unreachable');
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    expect(res.status).toBe(200);
    const payload = (await res.json()) as {
      status: string;
      uptime_90d_percent: number;
      checks_90d_total: number;
      active_incidents: Array<{ id: string }>;
      recent_incidents: Array<{ id: string }>;
      encryption: Record<string, boolean> | null;
    };
    expect(payload.status).toBe('outage');
    expect(payload.checks_90d_total).toBe(2);
    expect(payload.uptime_90d_percent).toBe(50);
    expect(payload.active_incidents).toEqual([{ id: 'a1' }]);
    expect(payload.recent_incidents).toEqual([{ id: 'r1' }]);
    expect(payload.encryption).toEqual({ db_tls: true });
  });

  it('uses redirect: error and sanitizes invalid upstream status values before writing KV', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);
    const seenInits: Array<RequestInit | undefined> = [];

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        seenInits.push(init);
        if (url === env.API_STATUS_URL) {
          return new Response(
            JSON.stringify({
              status: 'bogus_status',
              components: [{ id: 'api', status: 'invalid', latency_ms: 5 }],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        return new Response('ok', { status: 200 });
      }),
    );

    await worker.scheduled({}, env);

    expect(seenInits.every((i) => i?.redirect === 'error')).toBe(true);
    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const payload = (await res.json()) as {
      status: string;
      components: Array<{ id: string; status: string }>;
    };
    expect(payload.status).toBe('degraded');
    expect(payload.components[0]).toMatchObject({ id: 'api', status: 'degraded' });
  });

  it('rejects non-HTTPS or credential-bearing probe URLs without fetching', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const base = makeEnv();
    for (const overrides of [
      { API_STATUS_URL: 'http://api.myntos.no/api/v1/status' },
      { API_STATUS_URL: 'https://user:pass@api.myntos.no/api/v1/status' },
      { WEB_URL: 'http://myntos.no/' },
    ]) {
      await expect(worker.scheduled({}, { ...base, ...overrides })).rejects.toThrow(
        /must use https/,
      );
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('caps oversized API status payloads as degraded without buffering unbounded memory', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);
    const hugeChunk = new Uint8Array(600 * 1024);

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response(hugeChunk, { status: 200 });
        }
        return new Response('ok', { status: 200 });
      }),
    );

    await worker.scheduled({}, env);

    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const payload = (await res.json()) as {
      status: string;
      components: Array<{ id: string; status: string }>;
    };
    expect(payload.status).toBe('degraded');
    expect(payload.components[0]).toMatchObject({ id: 'api', status: 'degraded' });
  });

  it('treats DB-free /api/v1/health status=ok as operational and does not resurrect resolved incidents when encryption is null', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);

    // First probe: active incident present.
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response(
            JSON.stringify({
              status: 'degraded',
              components: [{ id: 'api', status: 'degraded', latency_ms: 10 }],
              active_incidents: [{ id: 'old-inc', title: 'Old outage' }],
              recent_incidents: [],
              encryption: { tls: true },
            }),
            { status: 200 },
          );
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    // Second probe: live /api/v1/health-style response (`status: "ok"`, no encryption/incidents).
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response(
            JSON.stringify({ status: 'ok', version: '1.0.0', environment: 'production' }),
            { status: 200 },
          );
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const payload = (await res.json()) as {
      status: string;
      active_incidents: unknown[];
      components: Array<{ id: string; status: string }>;
    };
    expect(payload.status).toBe('operational');
    expect(payload.active_incidents).toEqual([]);
    expect(payload.components.map((c) => c.id)).toEqual(['api', 'web']);
  });

  it('deduplicates components, drops negative latencies, recovers from corrupt KV buckets, and sanitizes CORS_ORIGIN/KV errors', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    // Pre-seed corrupt history bucket for today (`checks_total` is a string).
    kv.store.set(
      'history_90d',
      JSON.stringify({
        '2026-12-23': {
          date: '2026-12-23',
          checks_total: 'corrupt',
          checks_ok: 99,
          latency_sum_ms: -5,
          latency_count: 1,
          worst_status: 'bogus',
        },
      }),
    );
    const env = { ...makeEnv(kv), CORS_ORIGIN: 'https://myntos.no\r\nX-Injected: 1' };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === env.API_STATUS_URL) {
          return new Response(
            JSON.stringify({
              status: 'operational',
              components: [
                { id: 'api', status: 'operational', latency_ms: 4 },
                { id: 'db', status: 'operational', latency_ms: -10 },
                { id: 'db', status: 'outage', latency_ms: 500 },
                { id: '   ', status: 'outage', latency_ms: 1 },
              ],
              active_incidents: ['bad-string', { id: 'i1', title: 'Valid' }],
            }),
            { status: 200 },
          );
        }
        return new Response('ok', { status: 200 });
      }),
    );
    await worker.scheduled({}, env);

    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    expect(res.status).toBe(200);
    expect(res.headers.get('Access-Control-Allow-Origin')).toBe('*');
    const payload = (await res.json()) as {
      checks_90d_total: number;
      components: Array<{ id: string; status: string; latency_ms: number | null }>;
      active_incidents: unknown[];
    };
    expect(payload.checks_90d_total).toBe(1);
    expect(payload.components.map((c) => c.id)).toEqual(['api', 'db', 'web']);
    expect(payload.components[1]).toEqual({ id: 'db', status: 'operational', latency_ms: null });
    expect(payload.active_incidents).toEqual([{ id: 'i1', title: 'Valid' }]);

    // Transient KV get error degrades cleanly to 503 with CORS headers instead of throwing.
    const failingEnv: Env = {
      ...makeEnv(),
      STATUS_KV: {
        async get() {
          throw new Error('KV unavailable');
        },
        async put() {},
      },
    };
    const kvErrRes = await worker.fetch(new Request('https://status.myntos.no/status.json'), failingEnv);
    expect(kvErrRes.status).toBe(503);
    expect(kvErrRes.headers.get('Access-Control-Allow-Origin')).toBe('https://myntos.no');
    expect(kvErrRes.headers.get('Cache-Control')).toBe('no-store');
  });

  it('aborts stalled API response bodies within the probe timeout', async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-23T12:00:00Z'));

    const kv = makeMemoryKv();
    const env = makeEnv(kv);

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === env.API_STATUS_URL) {
          const stalledStream = new ReadableStream<Uint8Array>({
            start(controller) {
              init?.signal?.addEventListener('abort', () => {
                controller.error(new DOMException('Aborted', 'AbortError'));
              });
            },
          });
          return new Response(stalledStream, { status: 200 });
        }
        return new Response('ok', { status: 200 });
      }),
    );

    const probePromise = worker.scheduled({}, env);
    await vi.advanceTimersByTimeAsync(8500);
    await probePromise;

    const res = await worker.fetch(new Request('https://status.myntos.no/status.json'), env);
    const payload = (await res.json()) as {
      status: string;
      components: Array<{ id: string; status: string }>;
    };
    expect(payload.status).toBe('outage');
    expect(payload.components[0]).toMatchObject({ id: 'api', status: 'outage' });
  });
});
