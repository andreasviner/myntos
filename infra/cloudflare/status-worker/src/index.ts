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
const MAX_COMPONENTS = 32;
const MAX_INCIDENTS = 50;
const KV_HISTORY_KEY = 'history_90d';
const KV_PAYLOAD_KEY = 'status_payload_v1';
const FORBIDDEN_KEYS = new Set(['__proto__', 'constructor', 'prototype']);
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

function parseProbeHealth(value: unknown, fallback: ServiceHealth): ServiceHealth {
  // Support DB-free `/api/v1/health` (`{"status": "ok"}`) alongside `/api/v1/status`.
  if (value === 'ok') {
    return 'operational';
  }
  return parseServiceHealth(value, fallback);
}

function sanitizeIncidents(raw: unknown): Record<string, unknown>[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const clean: Record<string, unknown>[] = [];
  for (const item of raw) {
    if (clean.length >= MAX_INCIDENTS) {
      break;
    }
    if (!item || typeof item !== 'object' || Array.isArray(item)) {
      continue;
    }
    const entry: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(item as Record<string, unknown>)) {
      if (!FORBIDDEN_KEYS.has(key)) {
        entry[key] = value;
      }
    }
    clean.push(entry);
  }
  return clean;
}

function sanitizeDailyBucket(date: string, raw: unknown): DailyBucket | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return null;
  }
  const record = raw as Record<string, unknown>;
  const checksTotal =
    typeof record.checks_total === 'number' &&
    Number.isFinite(record.checks_total) &&
    record.checks_total >= 0
      ? Math.floor(record.checks_total)
      : null;
  const checksOkRaw =
    typeof record.checks_ok === 'number' &&
    Number.isFinite(record.checks_ok) &&
    record.checks_ok >= 0
      ? Math.floor(record.checks_ok)
      : null;
  if (checksTotal === null || checksOkRaw === null) {
    return null;
  }
  const latencyCount =
    typeof record.latency_count === 'number' &&
    Number.isFinite(record.latency_count) &&
    record.latency_count >= 0
      ? Math.floor(record.latency_count)
      : 0;
  const latencySum =
    typeof record.latency_sum_ms === 'number' &&
    Number.isFinite(record.latency_sum_ms) &&
    record.latency_sum_ms >= 0 &&
    latencyCount > 0
      ? record.latency_sum_ms
      : 0;
  return {
    date,
    checks_total: checksTotal,
    checks_ok: Math.min(checksOkRaw, checksTotal),
    latency_sum_ms: latencySum,
    latency_count: latencySum > 0 ? latencyCount : 0,
    worst_status: parseServiceHealth(record.worst_status, 'degraded'),
  };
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
  // Step backward in UTC calendar days from today's Oslo date rather than
  // subtracting 86_400_000 ms increments, which skip or duplicate a day across
  // Europe/Oslo DST transitions.
  const [yearStr, monthStr, dayStr] = osloDateString(now).split('-');
  const year = Number.parseInt(yearStr ?? '2026', 10);
  const month = Number.parseInt(monthStr ?? '1', 10);
  const day = Number.parseInt(dayStr ?? '1', 10);
  const result: string[] = [];
  for (let offset = days - 1; offset >= 0; offset -= 1) {
    const dt = new Date(Date.UTC(year, month - 1, day - offset));
    const y = String(dt.getUTCFullYear()).padStart(4, '0');
    const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
    const d = String(dt.getUTCDate()).padStart(2, '0');
    result.push(`${y}-${m}-${d}`);
  }
  return result;
}

function sanitizeEncryption(raw: unknown): Record<string, boolean> | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return null;
  }
  const clean: Record<string, boolean> = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (!FORBIDDEN_KEYS.has(key) && typeof value === 'boolean') {
      clean[key] = value;
    }
  }
  return Object.keys(clean).length > 0 ? clean : null;
}

async function withTimeout<T>(
  timeoutMs: number,
  fn: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  // Keep the abort timer active across BOTH headers and body read/cancel so a
  // stalled upstream response body cannot hang the Cron worker.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fn(controller.signal);
  } finally {
    clearTimeout(timer);
  }
}

async function probeFetch(url: string, signal: AbortSignal): Promise<Response> {
  return await fetch(url, {
    method: 'GET',
    headers: { Accept: 'application/json', 'User-Agent': 'myntos-edge-status/1.0' },
    redirect: 'error',
    signal,
  });
}

async function runEdgeProbe(env: Env): Promise<LatestSnapshot> {
  const apiStatusUrl = env.API_STATUS_URL?.trim() ?? '';
  const webUrl = env.WEB_URL?.trim() ?? '';
  if (!isAllowedProbeUrl(apiStatusUrl) || !isAllowedProbeUrl(webUrl)) {
    throw new Error('myntos-status-monitor: API_STATUS_URL and WEB_URL must use https:// without credentials');
  }

  const now = new Date();
  const checkedAt = now.toISOString();

  let overall: ServiceHealth = 'operational';
  let components: ComponentStatus[] = [];
  let activeIncidents: Record<string, unknown>[] = [];
  let recentIncidents: Record<string, unknown>[] = [];
  let encryption: Record<string, boolean> | null = null;
  let apiLatencyMs: number | null = null;
  let apiPayloadParsed = false;

  const t0 = Date.now();
  try {
    await withTimeout(8000, async (signal) => {
      const res = await probeFetch(apiStatusUrl, signal);
      apiLatencyMs = Math.max(1, Date.now() - t0);
      if (res.ok) {
        const rawText = await readBoundedText(res, MAX_STATUS_RESPONSE_BYTES);
        if (rawText === null) {
          overall = 'degraded';
          components = [{ id: 'api', status: 'degraded', latency_ms: apiLatencyMs }];
        } else {
          const parsed = JSON.parse(rawText) as unknown;
          if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            overall = 'degraded';
            components = [{ id: 'api', status: 'degraded', latency_ms: apiLatencyMs }];
          } else {
            apiPayloadParsed = true;
            const payload = parsed as {
              status?: unknown;
              components?: unknown;
              active_incidents?: unknown;
              recent_incidents?: unknown;
              encryption?: unknown;
            };
            overall = parseProbeHealth(payload.status, 'degraded');
            const rawComponents = Array.isArray(payload.components) ? payload.components : [];
            const seenIds = new Set<string>();
            components = [];
            for (const item of rawComponents) {
              if (components.length >= MAX_COMPONENTS) {
                break;
              }
              if (typeof item !== 'object' || item === null || Array.isArray(item)) {
                continue;
              }
              const c = item as Record<string, unknown>;
              const rawId = typeof c.id === 'string' ? c.id.trim() : '';
              if (!rawId || rawId === 'web' || FORBIDDEN_KEYS.has(rawId) || seenIds.has(rawId)) {
                continue;
              }
              seenIds.add(rawId);
              const status = parseServiceHealth(c.status, 'degraded');
              const latency =
                rawId === 'api'
                  ? apiLatencyMs
                  : typeof c.latency_ms === 'number' &&
                      Number.isFinite(c.latency_ms) &&
                      c.latency_ms >= 0
                    ? c.latency_ms
                    : null;
              components.push({ id: rawId, status, latency_ms: latency });
            }
            if (!seenIds.has('api')) {
              components.unshift({ id: 'api', status: overall, latency_ms: apiLatencyMs });
            }
            activeIncidents = sanitizeIncidents(payload.active_incidents);
            recentIncidents = sanitizeIncidents(payload.recent_incidents);
            encryption = sanitizeEncryption(payload.encryption);
          }
        }
      } else {
        overall = res.status >= 500 ? 'outage' : 'degraded';
        components = [{ id: 'api', status: overall, latency_ms: apiLatencyMs }];
        await res.body?.cancel().catch(() => {});
      }
    });
  } catch {
    // Keep apiLatencyMs null on network/timeout failure so abort timeouts do
    // not skew the daily avg_latency_ms metric.
    apiLatencyMs = null;
    overall = 'outage';
    components = [{ id: 'api', status: 'outage', latency_ms: null }];
  }

  // Also probe the static web edge separately.
  const webStart = Date.now();
  try {
    await withTimeout(5000, async (signal) => {
      const webRes = await probeFetch(webUrl, signal);
      try {
        const webLatency = Math.max(1, Date.now() - webStart);
        const webStatus: ServiceHealth = webRes.ok ? 'operational' : 'degraded';
        components.push({ id: 'web', status: webStatus, latency_ms: webLatency });
        if (webStatus !== 'operational') {
          overall = worst(overall, webStatus);
        }
      } finally {
        await webRes.body?.cancel().catch(() => {});
      }
    });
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
    // Preserve last known incidents and encryption posture only when origin failed
    // to return a valid JSON payload, so resolved incidents are never resurrected.
    if (!apiPayloadParsed) {
      const prevRaw = await env.STATUS_KV.get('latest');
      if (prevRaw) {
        try {
          const prev = JSON.parse(prevRaw) as Partial<LatestSnapshot> | null;
          if (prev && typeof prev === 'object' && !Array.isArray(prev)) {
            snapshot.active_incidents = sanitizeIncidents(prev.active_incidents);
            snapshot.recent_incidents = sanitizeIncidents(prev.recent_incidents);
            snapshot.encryption = sanitizeEncryption(prev.encryption);
          }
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
          for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
            if (!keepDates.has(key)) {
              continue;
            }
            const cleanBucket = sanitizeDailyBucket(key, value);
            if (cleanBucket !== null) {
              historyMap[key] = cleanBucket;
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
    try {
      const prebuilt = await env.STATUS_KV.get(KV_PAYLOAD_KEY);
      if (prebuilt) {
        return { hasData: true, body: prebuilt };
      }
    } catch {
      // Fall through to 503 no_data with CORS headers instead of a CORS-less 1101 error.
    }
  }

  const dates = recentOsloDates(new Date(), HISTORY_DAYS);
  const emptyPayload = assembleStatusPayload(null, dates, {});
  return { hasData: false, body: JSON.stringify(emptyPayload) };
}

function resolveCorsOrigin(rawOrigin: string | undefined): string {
  const trimmed = rawOrigin?.trim() ?? '';
  if (!trimmed || trimmed === '*') {
    return '*';
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.origin;
    }
  } catch {
    // Fall back to wildcard if misconfigured so malformed headers never crash responses.
  }
  return '*';
}

function corsHeaders(env: Env): Record<string, string> {
  const origin = resolveCorsOrigin(env.CORS_ORIGIN);
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
    'Access-Control-Allow-Headers': 'Accept',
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
    const plainNoStore = {
      ...headers,
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'no-store',
    };
    let url: URL;
    try {
      url = new URL(request.url);
    } catch {
      return new Response('Bad Request', { status: 400, headers: plainNoStore });
    }

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers });
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', {
        status: 405,
        headers: { ...plainNoStore, Allow: 'GET, HEAD, OPTIONS' },
      });
    }
    if (url.pathname === '/healthz') {
      return new Response(request.method === 'HEAD' ? null : 'ok', {
        status: 200,
        headers: plainNoStore,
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
    return new Response('Not Found', { status: 404, headers: plainNoStore });
  },
};
