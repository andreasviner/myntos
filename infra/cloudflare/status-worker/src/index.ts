/**
 * Independent Cloudflare Edge Status Monitor (`myntos-status-monitor`).
 *
 * Why this worker exists:
 * A status page that depends exclusively on the backend server goes dark during
 * the exact outage customers need it for. This worker runs on Cloudflare's edge
 * on a 30-minute Cron trigger, probing `api.myntos.no` and `myntos.no` from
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
const MAX_STATUS_RESPONSE_BYTES = 512 * 1024;
const KV_HISTORY_KEY = 'history_90d';
const KV_PAYLOAD_KEY = 'status_payload_v1';
const SEVERITY: Record<ServiceHealth, number> = {
  operational: 0,
  maintenance: 1,
  degraded: 2,
  outage: 3,
};

function isAllowedProbeUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === 'https:' && parsed.username === '' && parsed.password === '';
  } catch {
    return false;
  }
}

async function readBoundedText(response: Response, maxBytes: number): Promise<string | null> {
  if (!response.body) {
    const text = await response.text();
    return new TextEncoder().encode(text).byteLength <= maxBytes ? text : null;
  }
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(merged);
}

function parseServiceHealth(value: unknown, fallback: ServiceHealth): ServiceHealth {
  return value === 'operational' ||
    value === 'degraded' ||
    value === 'outage' ||
    value === 'maintenance'
    ? value
    : fallback;
}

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
      redirect: 'error',
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

async function runEdgeProbe(env: Env): Promise<LatestSnapshot> {
  if (!isAllowedProbeUrl(env.API_STATUS_URL) || !isAllowedProbeUrl(env.WEB_URL)) {
    throw new Error('myntos-status-monitor: API_STATUS_URL and WEB_URL must use https:// without credentials');
  }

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
      const rawText = await readBoundedText(res, MAX_STATUS_RESPONSE_BYTES);
      if (rawText === null) {
        overall = 'degraded';
        components = [{ id: 'api', status: 'degraded', latency_ms: apiLatencyMs }];
      } else {
        const payload = JSON.parse(rawText) as {
          status?: unknown;
          components?: unknown;
          active_incidents?: unknown;
          recent_incidents?: unknown;
          encryption?: unknown;
        };
        overall = parseServiceHealth(payload.status, 'degraded');
        const rawComponents = Array.isArray(payload.components) ? payload.components : [];
        components = rawComponents
          .filter((c): c is Record<string, unknown> => typeof c === 'object' && c !== null && typeof (c as { id?: unknown }).id === 'string')
          .map((c) => {
            const id = c.id as string;
            const status = parseServiceHealth(c.status, 'degraded');
            const latency =
              id === 'api'
                ? apiLatencyMs
                : typeof c.latency_ms === 'number' && Number.isFinite(c.latency_ms)
                  ? c.latency_ms
                  : null;
            return { id, status, latency_ms: latency };
          });
        activeIncidents = Array.isArray(payload.active_incidents) ? payload.active_incidents : [];
        recentIncidents = Array.isArray(payload.recent_incidents) ? payload.recent_incidents : [];
        encryption =
          payload.encryption && typeof payload.encryption === 'object' && !Array.isArray(payload.encryption)
            ? (payload.encryption as Record<string, boolean>)
            : null;
      }
    } else {
      overall = res.status >= 500 ? 'outage' : 'degraded';
      components = [{ id: 'api', status: overall, latency_ms: apiLatencyMs }];
      await res.body?.cancel();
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
    try {
      const webLatency = Math.max(1, Date.now() - webStart);
      const webStatus: ServiceHealth = webRes.ok ? 'operational' : 'degraded';
      components.push({ id: 'web', status: webStatus, latency_ms: webLatency });
      if (webStatus !== 'operational') {
        overall = worst(overall, webStatus);
      }
    } finally {
      await webRes.body?.cancel();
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

    // Store all 90 daily buckets inside a single KV document (`history_90d`)
    // and pre-render the public response into `status_payload_v1`. That keeps
    // both the Cron trigger and unauthenticated GET requests to O(1) KV
    // subrequests (well within Cloudflare Workers' Free-tier 50-subrequest cap
    // and immune to KV read-amplification attacks).
    const dates = recentOsloDates(now, HISTORY_DAYS);
    const keepDates = new Set(dates);
    const dayKey = dates[dates.length - 1] ?? osloDateString(now);

    let historyMap: Record<string, DailyBucket> = {};
    const existingHistoryRaw = await env.STATUS_KV.get(KV_HISTORY_KEY);
    if (existingHistoryRaw) {
      try {
        const parsed = JSON.parse(existingHistoryRaw) as unknown;
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
          for (const [key, value] of Object.entries(parsed as Record<string, DailyBucket>)) {
            if (keepDates.has(key) && value && typeof value === 'object') {
              historyMap[key] = value;
            }
          }
        }
      } catch {
        historyMap = {};
      }
    }

    const bucket: DailyBucket = historyMap[dayKey] ?? {
      date: dayKey,
      checks_total: 0,
      checks_ok: 0,
      latency_sum_ms: 0,
      latency_count: 0,
      worst_status: 'operational',
    };
    bucket.checks_total += 1;
    if (overall !== 'outage') {
      bucket.checks_ok += 1;
    }
    if (apiLatencyMs !== null) {
      bucket.latency_sum_ms += apiLatencyMs;
      bucket.latency_count += 1;
    }
    bucket.worst_status = worst(bucket.worst_status, overall);
    historyMap[dayKey] = bucket;

    const payload = assembleStatusPayload(snapshot, dates, historyMap);
    await Promise.all([
      env.STATUS_KV.put(KV_HISTORY_KEY, JSON.stringify(historyMap)),
      env.STATUS_KV.put(KV_PAYLOAD_KEY, JSON.stringify(payload)),
    ]);
  }

  return snapshot;
}

function assembleStatusPayload(
  latest: LatestSnapshot | null,
  dates: string[],
  historyMap: Record<string, DailyBucket>,
): Record<string, unknown> {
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

  for (const date of dates) {
    const b = historyMap[date];
    if (!b || typeof b.checks_total !== 'number' || typeof b.checks_ok !== 'number') {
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
    totalChecks += b.checks_total;
    totalOk += b.checks_ok;
    dailyHistory.push({
      date,
      status: parseServiceHealth(b.worst_status, 'degraded'),
      uptime_percent:
        b.checks_total > 0 ? Math.round((10000 * b.checks_ok) / b.checks_total) / 100 : null,
      checks_total: b.checks_total,
      checks_ok: b.checks_ok,
      avg_latency_ms:
        b.latency_count > 0 ? Math.round(b.latency_sum_ms / b.latency_count) : null,
    });
  }

  const uptime90d = totalChecks > 0 ? Math.round((10000 * totalOk) / totalChecks) / 100 : null;
  if (!latest) {
    return {
      source: 'edge_monitor',
      status: 'no_data',
      checked_at: null,
      uptime_90d_percent: uptime90d,
      checks_90d_total: totalChecks,
      components: [],
      daily_history: dailyHistory,
      active_incidents: [],
      recent_incidents: [],
      encryption: null,
    };
  }

  return {
    source: 'edge_monitor',
    status: latest.status,
    checked_at: latest.checked_at,
    uptime_90d_percent: uptime90d,
    checks_90d_total: totalChecks,
    components: latest.components,
    daily_history: dailyHistory,
    active_incidents: latest.active_incidents,
    recent_incidents: latest.recent_incidents,
    encryption: latest.encryption,
  };
}

async function buildStatusPayload(
  env: Env,
): Promise<{ hasData: boolean; body: string }> {
  // Never trigger an outbound origin probe or 90-key fan-out from unauthenticated
  // HTTP traffic: only the Cron trigger (`scheduled`) probes origin and writes
  // the pre-rolled `status_payload_v1` snapshot, so GET stays at 1 KV read.
  if (env.STATUS_KV) {
    const prebuilt = await env.STATUS_KV.get(KV_PAYLOAD_KEY);
    if (prebuilt) {
      return { hasData: true, body: prebuilt };
    }
  }

  const dates = recentOsloDates(new Date(), HISTORY_DAYS);
  const emptyPayload = assembleStatusPayload(null, dates, {});
  return { hasData: false, body: JSON.stringify(emptyPayload) };
}

function corsHeaders(env: Env): Record<string, string> {
  const origin = env.CORS_ORIGIN || '*';
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
    'Access-Control-Max-Age': '600',
    'Strict-Transport-Security': 'max-age=31536000',
    'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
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
    const headers = corsHeaders(env);
    let url: URL;
    try {
      url = new URL(request.url);
    } catch {
      return new Response('Bad Request', { status: 400, headers });
    }

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers });
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', {
        status: 405,
        headers: { ...headers, Allow: 'GET, HEAD, OPTIONS' },
      });
    }
    if (url.pathname === '/healthz') {
      return new Response(request.method === 'HEAD' ? null : 'ok', {
        status: 200,
        headers: { ...headers, 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' },
      });
    }
    if (url.pathname === '/' || url.pathname === '/status.json') {
      const { hasData, body: payloadBody } = await buildStatusPayload(env);
      const body = request.method === 'HEAD' ? null : payloadBody;
      return new Response(body, {
        status: hasData ? 200 : 503,
        headers: {
          ...headers,
          'Content-Type': 'application/json; charset=utf-8',
          'Cache-Control': hasData ? 'public, max-age=30' : 'no-store',
        },
      });
    }
    return new Response('Not Found', { status: 404, headers });
  },
};
