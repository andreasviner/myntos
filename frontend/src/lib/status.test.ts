import { describe, expect, it } from 'vitest';

import type { DailyUptimeView, PublicStatusResponse } from './api';
import {
  describeDailyBucket,
  fetchResilientStatus,
  formatLatencyMs,
  formatUptimePercent,
  healthLabel,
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
});
