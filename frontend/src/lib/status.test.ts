import { describe, expect, it } from 'vitest';

import type { DailyUptimeView, PublicStatusResponse } from './api';
import {
  componentMeta,
  describeDailyBucket,
  fetchResilientStatus,
  formatDayDate,
  formatLatencyMs,
  formatUptimePercent,
  healthLabel,
  incidentImpactLabel,
  incidentStatusLabel,
  normalizePublicStatusResponse,
  overallHeadline,
} from './status';

const SAMPLE_STATUS: PublicStatusResponse = {
  status: 'operational',
  checked_at: '2026-12-11T12:00:00Z',
  uptime_90d_percent: 99.95,
  checks_90d_total: 2000,
  components: [
    { id: 'api', status: 'operational', latency_ms: null },
    { id: 'database', status: 'operational', latency_ms: 14 },
  ],
  daily_history: [],
  active_incidents: [],
  recent_incidents: [],
  encryption: {
    transport_tls: true,
    documents_at_rest: true,
    working_files_at_rest: true,
    sensitive_fields_at_rest: true,
    payroll_pii: true,
    government_tokens: true,
    totp_secrets: true,
    webhook_secrets: true,
  },
};

describe('status formatting helpers', () => {
  it('formats uptime honestly without fabricating numbers when null', () => {
    expect(formatUptimePercent(null, 'nb')).toBe('Måling pågår');
    expect(formatUptimePercent(null, 'en')).toBe('Monitoring started');
    expect(formatUptimePercent(99.95, 'en')).toBe('99.95%');
    expect(formatUptimePercent(100, 'nb')).toContain('100,00');
  });

  it('formats latency and labels in both nb and en', () => {
    expect(formatLatencyMs(null)).toBe('–');
    expect(formatLatencyMs(14.4)).toBe('14 ms');
    expect(healthLabel('operational', 'nb')).toBe('Normal drift');
    expect(healthLabel('operational', 'en')).toBe('Operational');
    expect(overallHeadline('outage', 'nb')).toBe('Pågående driftsavbrudd');
    expect(overallHeadline('outage', 'en')).toBe('Ongoing service disruption');
  });

  it('describes daily buckets for both populated and no_data days', () => {
    const empty: DailyUptimeView = {
      date: '2026-12-01',
      status: 'no_data',
      uptime_percent: null,
      checks_total: 0,
      checks_ok: 0,
      avg_latency_ms: null,
    };
    expect(describeDailyBucket(empty, 'en')).toContain('No checks recorded');

    const okDay: DailyUptimeView = {
      date: '2026-12-11',
      status: 'operational',
      uptime_percent: 100,
      checks_total: 288,
      checks_ok: 288,
      avg_latency_ms: 12,
    };
    const text = describeDailyBucket(okDay, 'nb');
    expect(text).toContain('Normal drift');
    expect(text).toContain('288/288 målinger ok');
    expect(text).toContain('snitt DB 12 ms');
  });
});

describe('fetchResilientStatus', () => {
  it('returns origin data when API is reachable', async () => {
    const result = await fetchResilientStatus({
      fetchOrigin: async () => SAMPLE_STATUS,
      edgeUrl: 'https://status-api.myntos.no/status.json',
    });
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.source).toBe('origin');
      expect(result.originUnreachable).toBe(false);
    }
  });

  it('falls back to edge monitor when origin fails', async () => {
    const edgeSnapshot: PublicStatusResponse = {
      ...SAMPLE_STATUS,
      source: 'edge_monitor',
      status: 'outage',
    };
    const result = await fetchResilientStatus({
      fetchOrigin: async () => {
        throw new Error('network down');
      },
      edgeUrl: 'https://status-api.myntos.no/status.json',
      fetchEdge: async () => edgeSnapshot,
    });
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.source).toBe('edge_monitor');
      expect(result.originUnreachable).toBe(true);
      expect(result.data.status).toBe('outage');
    }
  });

  it('returns an honest unreachable result when origin fails and no edge fallback succeeds', async () => {
    const result = await fetchResilientStatus({
      fetchOrigin: async () => {
        throw new Error('offline');
      },
      edgeUrl: '',
    });
    expect(result.ok).toBe(false);
  });

  it('rejects unsafe edgeUrl schemes and malformed status payloads without throwing', async () => {
    let edgeCalled = false;
    const badOrigin = await fetchResilientStatus({
      fetchOrigin: async () => ({ broken: true }) as unknown as PublicStatusResponse,
      edgeUrl: 'javascript:alert(1)',
      fetchEdge: async () => {
        edgeCalled = true;
        return SAMPLE_STATUS;
      },
    });
    expect(badOrigin.ok).toBe(false);
    expect(edgeCalled).toBe(false);

    const fallbackFromMalformedOrigin = await fetchResilientStatus({
      fetchOrigin: async () => null as unknown as PublicStatusResponse,
      edgeUrl: 'https://status-api.myntos.no/status.json',
      fetchEdge: async () => SAMPLE_STATUS,
    });
    expect(fallbackFromMalformedOrigin.ok).toBe(true);
    if (fallbackFromMalformedOrigin.ok) {
      expect(fallbackFromMalformedOrigin.source).toBe('edge_monitor');
    }
  });
});

describe('status payload validation and edge formatting', () => {
  it('validates and normalizes untrusted status responses defensively', () => {
    expect(normalizePublicStatusResponse(null)).toBeNull();
    expect(normalizePublicStatusResponse({ status: 'bogus', checked_at: '2026-12-11T12:00:00Z' })).toBeNull();
    expect(normalizePublicStatusResponse({ status: 'operational', checked_at: '' })).toBeNull();

    const normalized = normalizePublicStatusResponse({
      status: 'degraded',
      checked_at: '2026-12-11T12:00:00Z',
      uptime_90d_percent: Number.NaN,
      checks_90d_total: -5,
      components: [
        { id: 'api', status: 'operational', latency_ms: 12 },
        { id: 'bad', status: 'invalid-enum', latency_ms: 5 },
      ],
      daily_history: [
        { date: '2026-12-11', status: 'unknown-status', checks_total: 10, checks_ok: 10, avg_latency_ms: Number.POSITIVE_INFINITY },
      ],
      active_incidents: [
        { id: 1, title: 'Notice', body: 'Details', status: 'bogus', impact: 'bogus', affected_components: ['api', 123] },
        { missingTitle: true },
      ],
      recent_incidents: null,
      encryption: null,
    });
    expect(normalized).not.toBeNull();
    expect(normalized?.uptime_90d_percent).toBeNull();
    expect(normalized?.checks_90d_total).toBe(0);
    expect(normalized?.components).toEqual([{ id: 'api', status: 'operational', latency_ms: 12 }]);
    expect(normalized?.daily_history[0]?.status).toBe('no_data');
    expect(normalized?.daily_history[0]?.avg_latency_ms).toBeNull();
    expect(normalized?.active_incidents).toHaveLength(1);
    expect(normalized?.active_incidents[0]?.status).toBe('investigating');
    expect(normalized?.active_incidents[0]?.impact).toBe('none');
    expect(normalized?.active_incidents[0]?.affected_components).toEqual(['api']);
    expect(normalized?.recent_incidents).toEqual([]);
    expect(normalized?.encryption).toBeNull();
  });

  it('handles invalid day dates and unknown runtime enum labels safely', () => {
    expect(formatDayDate('2026-02-31', 'en')).toBe('2026-02-31');
    expect(formatDayDate('2026-99-99', 'nb')).toBe('2026-99-99');
    expect(formatDayDate('9999999-01-01', 'nb')).toBe('9999999-01-01');
    expect(healthLabel('unexpected' as never, 'nb')).toBe('Ukjent status');
    expect(healthLabel('unexpected' as never, 'en')).toBe('Unknown status');
    expect(overallHeadline('unexpected' as never, 'nb')).toBe('Driftsstatus utilgjengelig');
    expect(overallHeadline('unexpected' as never, 'en')).toBe('Service status unavailable');
    expect(incidentStatusLabel('unexpected' as never, 'en')).toBe('Notice');
    expect(incidentImpactLabel('unexpected' as never, 'nb')).toBe('Melding');

    const fracDay: DailyUptimeView = {
      date: '2026-12-11',
      status: 'operational',
      uptime_percent: 100,
      checks_total: 10,
      checks_ok: 10,
      avg_latency_ms: 12.6,
    };
    expect(describeDailyBucket(fracDay, 'en')).toContain('avg DB 13 ms');
    expect(
      describeDailyBucket({ ...fracDay, avg_latency_ms: Number.NaN }, 'en'),
    ).not.toContain('avg DB');
  });

  it('guards prototype keys in componentMeta/label lookups and clamps out-of-range status metrics', () => {
    expect(componentMeta('constructor')).toEqual({
      nameNb: 'constructor',
      nameEn: 'constructor',
      detailNb: 'Tjenestekomponent',
      detailEn: 'Service component',
    });
    expect(componentMeta('toString').nameEn).toBe('toString');
    expect(healthLabel('constructor' as never, 'en')).toBe('Unknown status');
    expect(overallHeadline('__proto__' as never, 'nb')).toBe('Driftsstatus utilgjengelig');
    expect(incidentStatusLabel('toString' as never, 'en')).toBe('Notice');
    expect(incidentImpactLabel('valueOf' as never, 'nb')).toBe('Melding');

    const clamped = normalizePublicStatusResponse({
      status: 'operational',
      checked_at: '2026-12-11T12:00:00Z',
      uptime_90d_percent: 150,
      checks_90d_total: 100,
      components: [{ id: 'database', status: 'operational', latency_ms: -4 }],
      daily_history: [
        {
          date: '2026-12-11',
          status: 'operational',
          uptime_percent: -1,
          checks_total: 10,
          checks_ok: 25,
          avg_latency_ms: -12,
        },
      ],
      active_incidents: [],
      recent_incidents: [],
      encryption: null,
    });
    expect(clamped?.uptime_90d_percent).toBeNull();
    expect(clamped?.components[0]?.latency_ms).toBeNull();
    expect(clamped?.daily_history[0]?.uptime_percent).toBeNull();
    expect(clamped?.daily_history[0]?.checks_ok).toBe(10);
    expect(clamped?.daily_history[0]?.avg_latency_ms).toBeNull();
  });
});
