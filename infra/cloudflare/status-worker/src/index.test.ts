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
    expect(optRes.headers.get('X-Content-Type-Options')).toBe('nosniff');

    const postRes = await worker.fetch(new Request('https://status.myntos.no/status.json', { method: 'POST' }), env);
    expect(postRes.status).toBe(405);

    const healthRes = await worker.fetch(new Request('https://status.myntos.no/healthz'), env);
    expect(healthRes.status).toBe(200);
    expect(await healthRes.text()).toBe('ok');

    const notFound = await worker.fetch(new Request('https://status.myntos.no/unknown'), env);
    expect(notFound.status).toBe(404);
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
});
