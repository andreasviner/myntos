/**
 * Pure presentation and resilient fetch helpers for the public `/status/`
 * (Driftsstatus) and `/sikkerhet/` (Sikkerhet og kryptering) pages.
 *
 * Kept in `lib/` so every label, uptime calculation, and dual-source fallback
 * path is covered by Vitest (`lib/status.test.ts`).
 */

import {
  getPublicStatus,
  type DailyHealth,
  type DailyUptimeView,
  type PublicStatusResponse,
  type ServiceHealth,
  type StatusIncidentImpact,
  type StatusIncidentState,
} from './api';
import { currentLanguage, type AppLanguage } from './i18n';

export type StatusLoadResult =
  | {
      ok: true;
      data: PublicStatusResponse;
      source: 'origin' | 'edge_monitor';
      originUnreachable: boolean;
    }
  | {
      ok: false;
      checkedAt: string;
    };

export interface ComponentMeta {
  nameNb: string;
  nameEn: string;
  detailNb: string;
  detailEn: string;
}

export const COMPONENT_META: Readonly<Record<string, ComponentMeta>> = {
  api: {
    nameNb: 'Myntos API',
    nameEn: 'Myntos API',
    detailNb: 'Kjerne-API for bokføring, faktura, lønn og regnskap (Norge)',
    detailEn: 'Core API for bookkeeping, invoicing, payroll, and accounting (Norway)',
  },
  database: {
    nameNb: 'Database (EU)',
    nameEn: 'Database (EU)',
    detailNb: 'PostgreSQL i Frankfurt (EØS) med løpende sikkerhetskopi',
    detailEn: 'PostgreSQL in Frankfurt (EEA) with continuous point-in-time backup',
  },
  storage: {
    nameNb: 'Dokumentlager (EU)',
    nameEn: 'Document storage (EU)',
    detailNb: 'Kryptert arkiv for bilag, vedlegg og arbeidskopier (EØS)',
    detailEn: 'Encrypted archive for receipts, attachments, and working copies (EEA)',
  },
  auth: {
    nameNb: 'Innlogging og økter',
    nameEn: 'Sign-in and sessions',
    detailNb: 'E-post, Google, Microsoft, BankID og totrinnsbekreftelse (TOTP)',
    detailEn: 'Email, Google, Microsoft, BankID, and two-factor authentication (TOTP)',
  },
  peppol: {
    nameNb: 'EHF og Peppol',
    nameEn: 'EHF and Peppol',
    detailNb: 'Sending og mottak av elektroniske fakturaer gjennom EØS-aksesspunkt',
    detailEn: 'Sending and receiving electronic invoices via EEA access point',
  },
  government: {
    nameNb: 'Altinn og Skatteetaten',
    nameEn: 'Altinn and Skatteetaten',
    detailNb: 'ID-porten, Maskinporten, MVA-melding, a-melding, skattemelding og årsregnskap',
    detailEn: 'ID-porten, Maskinporten, VAT return, A-melding, tax return, and annual accounts',
  },
  ki: {
    nameNb: 'Innebygd KI (EØS)',
    nameEn: 'Built-in AI (EEA)',
    detailNb: 'Bilagslesing, fakturautkast og regnskapshjelp i Norge og EØS',
    detailEn: 'Receipt reading, invoice drafting, and accounting assistance in Norway and EEA',
  },
  web: {
    nameNb: 'Nettside og portaler',
    nameEn: 'Web app and portals',
    detailNb: 'myntos.no, ansatt.myntos.no og timelister.myntos.no',
    detailEn: 'myntos.no, ansatt.myntos.no, and timelister.myntos.no',
  },
};

export function componentMeta(id: string): ComponentMeta {
  return (
    COMPONENT_META[id] ?? {
      nameNb: id,
      nameEn: id,
      detailNb: 'Tjenestekomponent',
      detailEn: 'Service component',
    }
  );
}

export function healthLabel(status: DailyHealth, lang: AppLanguage = currentLanguage()): string {
  if (lang === 'en') {
    switch (status) {
      case 'operational':
        return 'Operational';
      case 'degraded':
        return 'Degraded performance';
      case 'outage':
        return 'Service outage';
      case 'maintenance':
        return 'Planned maintenance';
      case 'no_data':
        return 'No checks recorded';
    }
  }
  switch (status) {
    case 'operational':
      return 'Normal drift';
    case 'degraded':
      return 'Redusert ytelse';
    case 'outage':
      return 'Driftsavbrudd';
    case 'maintenance':
      return 'Planlagt vedlikehold';
    case 'no_data':
      return 'Ingen måling ennå';
  }
}

export function overallHeadline(status: ServiceHealth, lang: AppLanguage = currentLanguage()): string {
  if (lang === 'en') {
    switch (status) {
      case 'operational':
        return 'All systems operational';
      case 'degraded':
        return 'Degraded performance on parts of the service';
      case 'outage':
        return 'Ongoing service disruption';
      case 'maintenance':
        return 'Planned maintenance in progress';
    }
  }
  switch (status) {
    case 'operational':
      return 'Alle systemer fungerer normalt';
    case 'degraded':
      return 'Redusert ytelse på deler av tjenesten';
    case 'outage':
      return 'Pågående driftsavbrudd';
    case 'maintenance':
      return 'Planlagt vedlikehold pågår';
  }
}

export function incidentStatusLabel(
  status: StatusIncidentState,
  lang: AppLanguage = currentLanguage(),
): string {
  if (lang === 'en') {
    switch (status) {
      case 'investigating':
        return 'Investigating';
      case 'identified':
        return 'Identified';
      case 'monitoring':
        return 'Monitoring';
      case 'resolved':
        return 'Resolved';
      case 'scheduled':
        return 'Scheduled';
    }
  }
  switch (status) {
    case 'investigating':
      return 'Undersøker';
    case 'identified':
      return 'Identifisert';
    case 'monitoring':
      return 'Overvåker';
    case 'resolved':
      return 'Løst';
    case 'scheduled':
      return 'Planlagt';
  }
}

export function incidentImpactLabel(
  impact: StatusIncidentImpact,
  lang: AppLanguage = currentLanguage(),
): string {
  if (lang === 'en') {
    switch (impact) {
      case 'none':
        return 'Notice';
      case 'minor':
        return 'Minor impact';
      case 'major':
        return 'Major outage';
      case 'maintenance':
        return 'Maintenance';
    }
  }
  switch (impact) {
    case 'none':
      return 'Melding';
    case 'minor':
      return 'Mindre påvirkning';
    case 'major':
      return 'Større avbrudd';
    case 'maintenance':
      return 'Vedlikehold';
  }
}

export function formatUptimePercent(
  value: number | null,
  lang: AppLanguage = currentLanguage(),
): string {
  if (value === null || !Number.isFinite(value)) {
    return lang === 'en' ? 'Monitoring started' : 'Måling pågår';
  }
  const formatted = value.toLocaleString(lang === 'en' ? 'en-GB' : 'nb-NO', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return lang === 'en' ? `${formatted}%` : `${formatted} %`;
}

export function formatLatencyMs(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms)) return '–';
  return `${Math.round(ms)} ms`;
}

export function formatIsoTimestamp(iso: string, lang: AppLanguage = currentLanguage()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(lang === 'en' ? 'en-GB' : 'nb-NO', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'Europe/Oslo',
  }).format(date);
}

export function formatDayDate(isoDate: string, lang: AppLanguage = currentLanguage()): string {
  const [y, m, d] = isoDate.split('-').map((n) => Number.parseInt(n, 10));
  if (!y || !m || !d) return isoDate;
  const dt = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
  return new Intl.DateTimeFormat(lang === 'en' ? 'en-GB' : 'nb-NO', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(dt);
}

export function describeDailyBucket(
  day: DailyUptimeView,
  lang: AppLanguage = currentLanguage(),
): string {
  const dateLabel = formatDayDate(day.date, lang);
  const state = healthLabel(day.status, lang);
  if (day.status === 'no_data' || day.checks_total === 0) {
    return `${dateLabel}: ${state}`;
  }
  const pct = formatUptimePercent(day.uptime_percent, lang);
  const latency =
    day.avg_latency_ms !== null
      ? lang === 'en'
        ? `, avg DB ${day.avg_latency_ms} ms`
        : `, snitt DB ${day.avg_latency_ms} ms`
      : '';
  const checks =
    lang === 'en'
      ? `${day.checks_ok}/${day.checks_total} checks ok`
      : `${day.checks_ok}/${day.checks_total} målinger ok`;
  return `${dateLabel}: ${state} · ${pct} (${checks}${latency})`;
}

/**
 * Fetch live status from the backend API, with automatic fallback to an
 * independent Cloudflare Edge status monitor (`PUBLIC_STATUS_EDGE_URL`) when
 * configured. Never throws on network outage so `/status/` can render an honest
 * outage banner even if the origin server is completely unreachable.
 */
export async function fetchResilientStatus(options: {
  fetchOrigin?: () => Promise<PublicStatusResponse>;
  edgeUrl?: string | null;
  fetchEdge?: (url: string) => Promise<PublicStatusResponse>;
} = {}): Promise<StatusLoadResult> {
  const fetchOrigin = options.fetchOrigin ?? getPublicStatus;
  const edgeUrl = (
    options.edgeUrl ?? (import.meta.env.PUBLIC_STATUS_EDGE_URL as string | undefined) ?? ''
  ).trim();
  const fetchEdge =
    options.fetchEdge ??
    (async (url: string): Promise<PublicStatusResponse> => {
      const response = await fetch(url, {
        method: 'GET',
        credentials: 'omit',
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) {
        throw new Error(`Edge status HTTP ${response.status}`);
      }
      return (await response.json()) as PublicStatusResponse;
    });

  try {
    const data = await fetchOrigin();
    return { ok: true, data, source: 'origin', originUnreachable: false };
  } catch {
    if (edgeUrl !== '') {
      try {
        const edgeData = await fetchEdge(edgeUrl);
        return { ok: true, data: edgeData, source: 'edge_monitor', originUnreachable: true };
      } catch {
        // Both origin and edge failed.
      }
    }
    return { ok: false, checkedAt: new Date().toISOString() };
  }
}
