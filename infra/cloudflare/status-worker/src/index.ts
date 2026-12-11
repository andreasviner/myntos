/**
 * Independent Cloudflare Edge Status Monitor (`myntos-status-monitor`).
 *
 * Why this worker exists:
 * A status page that depends exclusively on the backend server goes dark during
 * the exact outage customers need it for. This worker runs on Cloudflare's edge
 * on a 5-minute Cron trigger, probing `api.myntos.no` and `myntos.no` from
 * outside the origin server and persisting 90 days of daily availability rollups
 * in Workers KV (`STATUS_KV`).
 *
 * `myntos.no/status/` reads `GET /api/v1/status` directly and falls back to (or
 * merges with) this worker's `/status.json` whenever `PUBLIC_STATUS_EDGE_URL` is
 * set in the frontend build. Zero PII or customer data is ever collected.
 */

interface KVNamespace {
  get(key: string, type?: 'text'): Promise<string | null>;
  put(key: string, value: string, options?: { expirationTtl?: number }): Promise<void>;
}

export interface Env {
  STATUS_KV?: KVNamespace;
  API_STATUS_URL: string;
  API_HEALTH_URL: string;
  WEB_URL: string;
  CORS_ORIGIN?: string;
}

type ServiceHealth = 'operational' | 'degraded' | 'outage' | 'maintenance';
type DailyHealth = ServiceHealth | 'no_data';

interface ComponentStatus {
  id: string;
  status: ServiceHealth;
  latency_ms: number | null;
}

interface DailyBucket {
  date: string;
  checks_total: number;
  checks_ok: number;
  latency_sum_ms: number;
  latency_count: number;
  worst_status: ServiceHealth;
}

interface LatestSnapshot {
  source: 'edge_monitor';
  status: ServiceHealth;
  checked_at: string;
  components: ComponentStatus[];
  active_incidents: unknown[];
  recent_incidents: unknown[];
  encryption: Record<string, boolean> | null;
}

const HISTORY_DAYS = 90;
const KV_DAILY_TTL_SECONDS = 95 * 24 * 60 * 60;
const SEVERITY: Record<ServiceHealth, number> = {
  operational: 0,
  maintenance: 1,
  degraded: 2,
  outage: 3,
};

function worst(a: ServiceHealth, b: ServiceHealth): ServiceHealth {
  return SEVERITY[b] > SEVERITY[a] ? b : a;
}

function osloDateString(date: Date): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Oslo',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date);
  const year = parts.find((p) => p.type === 'year')?.value ?? '2026';
  const month = parts.find((p) => p.type === 'month')?.value ?? '01';
  const day = parts.find((p) => p.type === 'day')?.value ?? '01';
  return `${year}-${month}-${day}`;
}

function recentOsloDates(now: Date, days: number): string[] {
  const result: string[] = [];
  for (let offset = days - 1; offset >= 0; offset -= 1) {
    result.push(osloDateString(new Date(now.getTime() - offset * 86_400_000)));
  }
  return result;
}

async function fetchWithTimeout(url: string, timeoutMs: number): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {
      method: 'GET',
      headers: { Accept: 'application/json', 'User-Agent': 'myntos-edge-status/1.0' },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

async function runEdgeProbe(env: Env): Promise<LatestSnapshot> {
  const now = new Date();
  const checkedAt = now.toISOString();

  let overall: ServiceHealth = 'operational';
  let components: ComponentStatus[] = [];
  let activeIncidents: unknown[] = [];
  let recentIncidents: unknown[] = [];
  let encryption: Record<string, boolean> | null = null;
  let apiLatencyMs: number | null = null;

  const t0 = Date.now();
  try {
    const res = await fetchWithTimeout(env.API_STATUS_URL, 8000);
    apiLatencyMs = Math.max(1, Date.now() - t0);
    if (res.ok) {
      const payload = (await res.json()) as {
        status?: ServiceHealth;
        components?: ComponentStatus[];
        active_incidents?: unknown[];
        recent_incidents?: unknown[];
        encryption?: Record<string, boolean>;
      };
      overall = payload.status ?? 'operational';
      components = (payload.components ?? []).map((c) =>
        c.id === 'api' ? { ...c, latency_ms: apiLatencyMs } : c,
      );
      activeIncidents = payload.active_incidents ?? [];
      recentIncidents = payload.recent_incidents ?? [];
      encryption = payload.encryption ?? null;
    } else {
      overall = res.status >= 500 ? 'outage' : 'degraded';
      components = [{ id: 'api', status: overall, latency_ms: apiLatencyMs }];
    }
  } catch {
    apiLatencyMs = Math.max(1, Date.now() - t0);
    overall = 'outage';
    components = [{ id: 'api', status: 'outage', latency_ms: null }];
  }

  // Also probe the static web edge separately.
  const webStart = Date.now();
  try {
    const webRes = await fetchWithTimeout(env.WEB_URL, 5000);
    const webLatency = Math.max(1, Date.now() - webStart);
    const webStatus: ServiceHealth = webRes.ok ? 'operational' : 'degraded';
    components.push({ id: 'web', status: webStatus, latency_ms: webLatency });
    if (webStatus !== 'operational') {
      overall = worst(overall, webStatus);
    }
  } catch {
    components.push({ id: 'web', status: 'outage', latency_ms: null });
    overall = worst(overall, 'degraded');
  }

  const snapshot: LatestSnapshot = {
    source: 'edge_monitor',
    status: overall,
    checked_at: checkedAt,
    components,
    active_incidents: activeIncidents,
    recent_incidents: recentIncidents,
    encryption,
  };

  if (env.STATUS_KV) {
    // Preserve last known incidents and encryption posture if origin is temporarily down.
    if (encryption === null) {
      const prevRaw = await env.STATUS_KV.get('latest');
      if (prevRaw) {
        try {
          const prev = JSON.parse(prevRaw) as LatestSnapshot;
          snapshot.active_incidents = prev.active_incidents ?? [];
          snapshot.recent_incidents = prev.recent_incidents ?? [];
          snapshot.encryption = prev.encryption ?? null;
        } catch {
          // Ignore malformed cached snapshot.
        }
      }
    }

    await env.STATUS_KV.put('latest', JSON.stringify(snapshot));

    const dayKey = osloDateString(now);
    const kvKey = `daily:${dayKey}`;
    let bucket: DailyBucket = {
      date: dayKey,
      checks_total: 0,
      checks_ok: 0,
      latency_sum_ms: 0,
      latency_count: 0,
      worst_status: 'operational',
    };
    const existingRaw = await env.STATUS_KV.get(kvKey);
    if (existingRaw) {
      try {
        bucket = JSON.parse(existingRaw) as DailyBucket;
      } catch {
        // Reset corrupted bucket.
      }
    }
    bucket.checks_total += 1;
    if (overall !== 'outage') {
      bucket.checks_ok += 1;
    }
    if (apiLatencyMs !== null) {
      bucket.latency_sum_ms += apiLatencyMs;
      bucket.latency_count += 1;
    }
    bucket.worst_status = worst(bucket.worst_status, overall);

    await env.STATUS_KV.put(kvKey, JSON.stringify(bucket), {
      expirationTtl: KV_DAILY_TTL_SECONDS,
    });
  }

  return snapshot;
}

async function buildStatusPayload(env: Env): Promise<Record<string, unknown>> {
  const now = new Date();
  let latest: LatestSnapshot | null = null;
  if (env.STATUS_KV) {
    const raw = await env.STATUS_KV.get('latest');
    if (raw) {
      try {
        latest = JSON.parse(raw) as LatestSnapshot;
      } catch {
        latest = null;
      }
    }
  }
  if (!latest) {
    latest = await runEdgeProbe(env);
  }

  const dates = recentOsloDates(now, HISTORY_DAYS);
  const dailyHistory: Array<{
    date: string;
    status: DailyHealth;
    uptime_percent: number | null;
    checks_total: number;
    checks_ok: number;
    avg_latency_ms: number | null;
  }> = [];

  let totalChecks = 0;
  let totalOk = 0;

  if (env.STATUS_KV) {
    const values = await Promise.all(dates.map((d) => env.STATUS_KV!.get(`daily:${d}`)));
    for (let i = 0; i < dates.length; i += 1) {
      const date = dates[i]!;
      const raw = values[i];
      if (!raw) {
        dailyHistory.push({
          date,
          status: 'no_data',
          uptime_percent: null,
          checks_total: 0,
          checks_ok: 0,
          avg_latency_ms: null,
        });
        continue;
      }
      try {
        const b = JSON.parse(raw) as DailyBucket;
        totalChecks += b.checks_total;
        totalOk += b.checks_ok;
        dailyHistory.push({
          date,
          status: b.worst_status,
          uptime_percent:
            b.checks_total > 0 ? Math.round((10000 * b.checks_ok) / b.checks_total) / 100 : null,
          checks_total: b.checks_total,
          checks_ok: b.checks_ok,
          avg_latency_ms:
            b.latency_count > 0 ? Math.round(b.latency_sum_ms / b.latency_count) : null,
        });
      } catch {
        dailyHistory.push({
          date,
          status: 'no_data',
          uptime_percent: null,
          checks_total: 0,
          checks_ok: 0,
          avg_latency_ms: null,
        });
      }
    }
  } else {
    for (const date of dates) {
      dailyHistory.push({
        date,
        status: 'no_data',
        uptime_percent: null,
        checks_total: 0,
        checks_ok: 0,
        avg_latency_ms: null,
      });
    }
  }

  return {
    source: 'edge_monitor',
    status: latest.status,
    checked_at: latest.checked_at,
    uptime_90d_percent:
      totalChecks > 0 ? Math.round((10000 * totalOk) / totalChecks) / 100 : null,
    checks_90d_total: totalChecks,
    components: latest.components,
    daily_history: dailyHistory,
    active_incidents: latest.active_incidents,
    recent_incidents: latest.recent_incidents,
    encryption: latest.encryption,
  };
}

function corsHeaders(env: Env, request: Request): Record<string, string> {
  const allowed = env.CORS_ORIGIN || '*';
  const reqOrigin = request.headers.get('origin');
  const origin = allowed === '*' || reqOrigin === allowed ? reqOrigin || allowed : allowed;
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
    'Access-Control-Max-Age': '600',
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    Vary: 'Origin',
  };
}

export default {
  async scheduled(_event: unknown, env: Env): Promise<void> {
    await runEdgeProbe(env);
  },

  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const headers = corsHeaders(env, request);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers });
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', { status: 405, headers });
    }
    if (url.pathname === '/healthz') {
      return new Response('ok', {
        status: 200,
        headers: { ...headers, 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' },
      });
    }
    if (url.pathname === '/' || url.pathname === '/status.json') {
      const payload = await buildStatusPayload(env);
      const body = request.method === 'HEAD' ? null : JSON.stringify(payload);
      return new Response(body, {
        status: 200,
        headers: {
          ...headers,
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': 'public, max-age=30',
        },
      });
    }
    return new Response('Not Found', { status: 404, headers });
  },
};
