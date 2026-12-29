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
  type EncryptionPostureView,
  type PublicIncidentView,
  type PublicStatusResponse,
  type ServiceHealth,
  type StatusComponentView,
  type StatusIncidentImpact,
  type StatusIncidentState,
} from './api';
import { el, show } from './dom';
import { currentLanguage, LANG_EVENT, t, type AppLanguage } from './i18n';
import { safePortalLinkUrl } from './links';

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
  return Object.hasOwn(COMPONENT_META, id)
    ? COMPONENT_META[id]!
    : {
        nameNb: id,
        nameEn: id,
        detailNb: 'Tjenestekomponent',
        detailEn: 'Service component',
      };
}

const HEALTH_LABELS: Readonly<Record<AppLanguage, Readonly<Record<DailyHealth, string>>>> = {
  en: {
    operational: 'Operational',
    degraded: 'Degraded performance',
    outage: 'Service outage',
    maintenance: 'Planned maintenance',
    no_data: 'No checks recorded',
  },
  nb: {
    operational: 'Normal drift',
    degraded: 'Redusert ytelse',
    outage: 'Driftsavbrudd',
    maintenance: 'Planlagt vedlikehold',
    no_data: 'Ingen måling ennå',
  },
};

const OVERALL_HEADLINES: Readonly<Record<AppLanguage, Readonly<Record<ServiceHealth, string>>>> = {
  en: {
    operational: 'All systems operational',
    degraded: 'Degraded performance on parts of the service',
    outage: 'Ongoing service disruption',
    maintenance: 'Planned maintenance in progress',
  },
  nb: {
    operational: 'Alle systemer fungerer normalt',
    degraded: 'Redusert ytelse på deler av tjenesten',
    outage: 'Pågående driftsavbrudd',
    maintenance: 'Planlagt vedlikehold pågår',
  },
};

const INCIDENT_STATUS_LABELS: Readonly<
  Record<AppLanguage, Readonly<Record<StatusIncidentState, string>>>
> = {
  en: {
    investigating: 'Investigating',
    identified: 'Identified',
    monitoring: 'Monitoring',
    resolved: 'Resolved',
    scheduled: 'Scheduled',
  },
  nb: {
    investigating: 'Undersøker',
    identified: 'Identifisert',
    monitoring: 'Overvåker',
    resolved: 'Løst',
    scheduled: 'Planlagt',
  },
};

const INCIDENT_IMPACT_LABELS: Readonly<
  Record<AppLanguage, Readonly<Record<StatusIncidentImpact, string>>>
> = {
  en: { none: 'Notice', minor: 'Minor impact', major: 'Major outage', maintenance: 'Maintenance' },
  nb: { none: 'Melding', minor: 'Mindre påvirkning', major: 'Større avbrudd', maintenance: 'Vedlikehold' },
};

export function healthLabel(status: DailyHealth, lang: AppLanguage = currentLanguage()): string {
  const dict = HEALTH_LABELS[lang];
  return Object.hasOwn(dict, status) ? dict[status] : lang === 'en' ? 'Unknown status' : 'Ukjent status';
}

export function overallHeadline(status: ServiceHealth, lang: AppLanguage = currentLanguage()): string {
  const dict = OVERALL_HEADLINES[lang];
  return Object.hasOwn(dict, status)
    ? dict[status]
    : lang === 'en'
      ? 'Service status unavailable'
      : 'Driftsstatus utilgjengelig';
}

export function incidentStatusLabel(
  status: StatusIncidentState,
  lang: AppLanguage = currentLanguage(),
): string {
  const dict = INCIDENT_STATUS_LABELS[lang];
  return Object.hasOwn(dict, status) ? dict[status] : lang === 'en' ? 'Notice' : 'Melding';
}

export function incidentImpactLabel(
  impact: StatusIncidentImpact,
  lang: AppLanguage = currentLanguage(),
): string {
  const dict = INCIDENT_IMPACT_LABELS[lang];
  return Object.hasOwn(dict, impact) ? dict[impact] : lang === 'en' ? 'Notice' : 'Melding';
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

const ISO_DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

export function formatDayDate(isoDate: string, lang: AppLanguage = currentLanguage()): string {
  const match = ISO_DAY_RE.exec(isoDate.trim());
  if (!match) return isoDate;
  const y = Number.parseInt(match[1] ?? '', 10);
  const m = Number.parseInt(match[2] ?? '', 10);
  const d = Number.parseInt(match[3] ?? '', 10);
  if (m < 1 || m > 12 || d < 1 || d > 31) return isoDate;
  const dt = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
  if (
    Number.isNaN(dt.getTime()) ||
    dt.getUTCFullYear() !== y ||
    dt.getUTCMonth() !== m - 1 ||
    dt.getUTCDate() !== d
  ) {
    return isoDate;
  }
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
  const roundedLatency =
    typeof day.avg_latency_ms === 'number' && Number.isFinite(day.avg_latency_ms)
      ? Math.round(day.avg_latency_ms)
      : null;
  const latency =
    roundedLatency !== null
      ? lang === 'en'
        ? `, avg DB ${roundedLatency} ms`
        : `, snitt DB ${roundedLatency} ms`
      : '';
  const checks =
    lang === 'en'
      ? `${day.checks_ok}/${day.checks_total} checks ok`
      : `${day.checks_ok}/${day.checks_total} målinger ok`;
  return `${dateLabel}: ${state} · ${pct} (${checks}${latency})`;
}

const SERVICE_HEALTH_VALUES: ReadonlySet<string> = new Set(['operational', 'degraded', 'outage', 'maintenance']);
const DAILY_HEALTH_VALUES: ReadonlySet<string> = new Set(['operational', 'degraded', 'outage', 'maintenance', 'no_data']);
const INCIDENT_STATE_VALUES: ReadonlySet<string> = new Set(['investigating', 'identified', 'monitoring', 'resolved', 'scheduled']);
const INCIDENT_IMPACT_VALUES: ReadonlySet<string> = new Set(['none', 'minor', 'major', 'maintenance']);

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function asServiceHealth(value: unknown): ServiceHealth | null {
  return typeof value === 'string' && SERVICE_HEALTH_VALUES.has(value)
    ? (value as ServiceHealth)
    : null;
}

function asDailyHealth(value: unknown): DailyHealth {
  return typeof value === 'string' && DAILY_HEALTH_VALUES.has(value)
    ? (value as DailyHealth)
    : 'no_data';
}

function asIncidentState(value: unknown): StatusIncidentState {
  return typeof value === 'string' && INCIDENT_STATE_VALUES.has(value)
    ? (value as StatusIncidentState)
    : 'investigating';
}

function asIncidentImpact(value: unknown): StatusIncidentImpact {
  return typeof value === 'string' && INCIDENT_IMPACT_VALUES.has(value)
    ? (value as StatusIncidentImpact)
    : 'none';
}

function asNonNegativeNumberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

function asPercentOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
    ? value
    : null;
}

function asNonNegativeInt(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

function normalizeIncident(raw: unknown): PublicIncidentView | null {
  if (!isRecord(raw)) return null;
  if (typeof raw.title !== 'string' || typeof raw.body !== 'string') return null;
  const affected = Array.isArray(raw.affected_components)
    ? raw.affected_components.filter((c): c is string => typeof c === 'string')
    : [];
  return {
    id: asNonNegativeInt(raw.id),
    title: raw.title,
    body: raw.body,
    status: asIncidentState(raw.status),
    impact: asIncidentImpact(raw.impact),
    affected_components: affected,
    started_at: typeof raw.started_at === 'string' ? raw.started_at : '',
    resolved_at: typeof raw.resolved_at === 'string' ? raw.resolved_at : null,
    updated_at: typeof raw.updated_at === 'string' ? raw.updated_at : '',
  };
}

function normalizeEncryption(raw: unknown): EncryptionPostureView | null {
  if (!isRecord(raw)) return null;
  return {
    transport_tls: Boolean(raw.transport_tls),
    documents_at_rest: Boolean(raw.documents_at_rest),
    working_files_at_rest: Boolean(raw.working_files_at_rest),
    sensitive_fields_at_rest: Boolean(raw.sensitive_fields_at_rest),
    payroll_pii: Boolean(raw.payroll_pii),
    government_tokens: Boolean(raw.government_tokens),
    totp_secrets: Boolean(raw.totp_secrets),
    webhook_secrets: Boolean(raw.webhook_secrets),
  };
}

/**
 * Validate and normalize an untrusted JSON payload from `/api/v1/status` or an
 * independent edge status monitor so malformed responses never crash `/status/`
 * or `/sikkerhet/` or inject invalid enum tokens into `dataset.*`.
 */
export function normalizePublicStatusResponse(raw: unknown): PublicStatusResponse | null {
  if (!isRecord(raw)) return null;
  const status = asServiceHealth(raw.status);
  if (status === null || typeof raw.checked_at !== 'string' || raw.checked_at.trim() === '') {
    return null;
  }

  const components: StatusComponentView[] = Array.isArray(raw.components)
    ? raw.components.flatMap((entry) => {
        if (!isRecord(entry) || typeof entry.id !== 'string' || entry.id.trim() === '') return [];
        const compStatus = asServiceHealth(entry.status);
        if (compStatus === null) return [];
        return [{ id: entry.id, status: compStatus, latency_ms: asNonNegativeNumberOrNull(entry.latency_ms) }];
      })
    : [];

  const daily_history: DailyUptimeView[] = Array.isArray(raw.daily_history)
    ? raw.daily_history.flatMap((entry) => {
        if (!isRecord(entry) || typeof entry.date !== 'string') return [];
        const checks_total = asNonNegativeInt(entry.checks_total);
        const checks_ok = Math.min(asNonNegativeInt(entry.checks_ok), checks_total);
        return [
          {
            date: entry.date,
            status: asDailyHealth(entry.status),
            uptime_percent: asPercentOrNull(entry.uptime_percent),
            checks_total,
            checks_ok,
            avg_latency_ms: asNonNegativeNumberOrNull(entry.avg_latency_ms),
          },
        ];
      })
    : [];

  const active_incidents = Array.isArray(raw.active_incidents)
    ? raw.active_incidents.map(normalizeIncident).filter((i): i is PublicIncidentView => i !== null)
    : [];

  const recent_incidents = Array.isArray(raw.recent_incidents)
    ? raw.recent_incidents.map(normalizeIncident).filter((i): i is PublicIncidentView => i !== null)
    : [];

  return {
    status,
    checked_at: raw.checked_at,
    uptime_90d_percent: asPercentOrNull(raw.uptime_90d_percent),
    checks_90d_total: asNonNegativeInt(raw.checks_90d_total),
    components,
    daily_history,
    active_incidents,
    recent_incidents,
    encryption: normalizeEncryption(raw.encryption),
    ...(raw.source === 'origin' || raw.source === 'edge_monitor' ? { source: raw.source } : {}),
  };
}

const EDGE_FETCH_TIMEOUT_MS = 10_000;

/**
 * Fetch live status from the backend API, with automatic fallback to an
 * independent Cloudflare Edge status monitor (`PUBLIC_STATUS_EDGE_URL`) when
 * configured. Never throws on network outage or malformed JSON so `/status/`
 * can render an honest outage banner even if the origin server is unreachable.
 */
export async function fetchResilientStatus(options: {
  fetchOrigin?: () => Promise<PublicStatusResponse>;
  edgeUrl?: string | null;
  fetchEdge?: (url: string) => Promise<PublicStatusResponse>;
} = {}): Promise<StatusLoadResult> {
  const fetchOrigin = options.fetchOrigin ?? getPublicStatus;
  const rawEdgeUrl = (
    options.edgeUrl ?? (import.meta.env.PUBLIC_STATUS_EDGE_URL as string | undefined) ?? ''
  ).trim();
  const safeEdgeUrl = rawEdgeUrl !== '' ? safePortalLinkUrl(rawEdgeUrl) : null;
  const fetchEdge =
    options.fetchEdge ??
    (async (url: string): Promise<PublicStatusResponse> => {
      const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
      const timer =
        controller !== null
          ? globalThis.setTimeout(() => controller.abort(), EDGE_FETCH_TIMEOUT_MS)
          : undefined;
      try {
        const response = await fetch(url, {
          method: 'GET',
          credentials: 'omit',
          headers: { Accept: 'application/json' },
          ...(controller !== null ? { signal: controller.signal } : {}),
        });
        if (!response.ok) {
          throw new Error(`Edge status HTTP ${response.status}`);
        }
        return (await response.json()) as PublicStatusResponse;
      } finally {
        if (timer !== undefined) globalThis.clearTimeout(timer);
      }
    });

  try {
    const rawOrigin = await fetchOrigin();
    const data = normalizePublicStatusResponse(rawOrigin);
    if (data !== null) {
      return { ok: true, data, source: 'origin', originUnreachable: false };
    }
  } catch {
    // Fall through to independent edge monitor when configured.
  }

  if (safeEdgeUrl !== null) {
    try {
      const rawEdge = await fetchEdge(safeEdgeUrl);
      const edgeData = normalizePublicStatusResponse(rawEdge);
      if (edgeData !== null) {
        return { ok: true, data: edgeData, source: 'edge_monitor', originUnreachable: true };
      }
    } catch {
      // Both origin and edge failed.
    }
  }

  return { ok: false, checkedAt: new Date().toISOString() };
}

function renderComponentRow(comp: StatusComponentView, lang: AppLanguage): HTMLElement {
  const meta = componentMeta(comp.id);

  const row = document.createElement('div');
  row.className = 'component-row';
  row.setAttribute('role', 'listitem');

  const info = document.createElement('div');
  info.className = 'component-info';

  const name = document.createElement('strong');
  name.className = 'component-name';
  name.textContent = lang === 'en' ? meta.nameEn : meta.nameNb;

  const detail = document.createElement('span');
  detail.className = 'component-detail';
  detail.textContent = lang === 'en' ? meta.detailEn : meta.detailNb;

  info.append(name, detail);

  const right = document.createElement('div');
  right.className = 'component-right';

  if (comp.latency_ms !== null) {
    const latency = document.createElement('span');
    latency.className = 'component-latency';
    latency.textContent = formatLatencyMs(comp.latency_ms);
    right.append(latency);
  }

  const badge = document.createElement('span');
  badge.className = 'state-badge';
  badge.dataset.state = comp.status;
  badge.textContent = healthLabel(comp.status, lang);

  right.append(badge);
  row.append(info, right);
  return row;
}

function renderIncidentCard(inc: PublicIncidentView, lang: AppLanguage): HTMLElement {
  const article = document.createElement('article');
  article.className = 'incident-item';
  article.dataset.impact = inc.impact;

  const head = document.createElement('div');
  head.className = 'incident-head';

  const title = document.createElement('h3');
  title.className = 'incident-title';
  title.textContent = inc.title;

  const badges = document.createElement('div');
  badges.className = 'incident-badges';

  const statusBadge = document.createElement('span');
  statusBadge.className = 'incident-badge';
  statusBadge.dataset.kind = inc.status;
  statusBadge.textContent = incidentStatusLabel(inc.status, lang);

  const impactBadge = document.createElement('span');
  impactBadge.className = 'incident-badge';
  impactBadge.dataset.impact = inc.impact;
  impactBadge.textContent = incidentImpactLabel(inc.impact, lang);

  badges.append(statusBadge, impactBadge);
  head.append(title, badges);

  const body = document.createElement('p');
  body.className = 'incident-body';
  body.textContent = inc.body;

  const meta = document.createElement('p');
  meta.className = 'incident-meta';
  const started = formatIsoTimestamp(inc.started_at, lang);
  const compNames = inc.affected_components
    .map((cid) => {
      const m = componentMeta(cid);
      return lang === 'en' ? m.nameEn : m.nameNb;
    })
    .join(', ');
  const parts: string[] = [lang === 'en' ? `Started ${started}` : `Startet ${started}`];
  if (inc.resolved_at) {
    const resolved = formatIsoTimestamp(inc.resolved_at, lang);
    parts.push(lang === 'en' ? `Resolved ${resolved}` : `Løst ${resolved}`);
  }
  if (compNames) {
    parts.push(compNames);
  }
  meta.textContent = parts.join(' · ');

  article.append(head, body, meta);
  return article;
}

/**
 * Mount the interactive `/status/` page controller.
 *
 * Uses one-shot manual/initial fetches (never a background polling loop, so
 * Neon PostgreSQL still scales to zero), deduplicates concurrent refreshes,
 * and re-renders from the last result on `LANG_EVENT` without refetching.
 */
export function mountStatusPage(
  fetchStatus: () => Promise<StatusLoadResult> = fetchResilientStatus,
): () => void {
  const banner = el<HTMLElement>('#status-banner');
  const headline = el<HTMLElement>('#status-headline');
  const checkedEl = el<HTMLElement>('#status-checked');
  const uptime90dEl = el<HTMLElement>('#status-uptime-90d');
  const refreshBtn = el<HTMLButtonElement>('#status-refresh');

  const activeSection = el<HTMLElement>('#active-incidents-section');
  const activeList = el<HTMLElement>('#active-incidents-list');
  const uptimeSection = el<HTMLElement>('#uptime-section');
  const uptimeStrip = el<HTMLElement>('#uptime-strip');
  const uptimeStartLabel = el<HTMLElement>('#uptime-start-label');
  const uptimeMidLabel = el<HTMLElement>('#uptime-mid-label');
  const uptimeDetail = el<HTMLElement>('#uptime-detail');
  const componentsSection = el<HTMLElement>('#components-section');
  const componentsList = el<HTMLElement>('#components-list');
  const historySection = el<HTMLElement>('#history-section');
  const historyEmpty = el<HTMLElement>('#history-empty');
  const recentList = el<HTMLElement>('#recent-incidents-list');

  let lastResult: StatusLoadResult | null = null;
  let requestSeq = 0;
  let inFlight = false;
  let activeDetailSummary = '';

  const onStripLeave = (): void => {
    if (activeDetailSummary !== '') uptimeDetail.textContent = activeDetailSummary;
  };

  function renderUptimeStrip(days: DailyUptimeView[], lang: AppLanguage): void {
    uptimeStrip.replaceChildren();
    if (days.length === 0) {
      activeDetailSummary = '';
      show(uptimeSection, false);
      return;
    }

    uptimeStrip.style.setProperty('--uptime-days', String(days.length));

    let selectedButton: HTMLButtonElement | null = null;
    const selectDay = (day: DailyUptimeView, button: HTMLButtonElement): void => {
      if (selectedButton) selectedButton.setAttribute('aria-pressed', 'false');
      selectedButton = button;
      button.setAttribute('aria-pressed', 'true');
      activeDetailSummary = describeDailyBucket(day, lang);
      uptimeDetail.textContent = activeDetailSummary;
    };

    for (const day of days) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'uptime-bar';
      button.dataset.state = day.status;
      button.setAttribute('aria-pressed', 'false');
      const summary = describeDailyBucket(day, lang);
      button.setAttribute('aria-label', summary);
      button.title = summary;
      button.addEventListener('click', () => selectDay(day, button));
      button.addEventListener('mouseenter', () => { uptimeDetail.textContent = summary; });
      button.addEventListener('focus', () => { uptimeDetail.textContent = summary; });
      uptimeStrip.append(button);
    }

    const first = days[0];
    const last = days[days.length - 1];
    if (first) uptimeStartLabel.textContent = formatDayDate(first.date, lang);
    const recordedDays = days.filter((d) => d.checks_total > 0).length;
    uptimeMidLabel.textContent =
      recordedDays > 0
        ? lang === 'en'
          ? `${recordedDays} of ${days.length} days with recorded checks`
          : `${recordedDays} av ${days.length} dager med målinger`
        : lang === 'en'
          ? 'Automatic checks run every 5 minutes'
          : 'Automatiske målinger lagres hvert 5. minutt';
    if (last) {
      activeDetailSummary = describeDailyBucket(last, lang);
      uptimeDetail.textContent = activeDetailSummary;
    }
    show(uptimeSection, true);
  }

  function renderResult(result: StatusLoadResult): void {
    const lang = currentLanguage();
    if (!result.ok) {
      banner.dataset.tone = 'outage';
      headline.textContent =
        lang === 'en'
          ? 'Myntos API is currently unreachable'
          : 'Myntos API svarer ikke akkurat nå';
      checkedEl.textContent =
        lang === 'en'
          ? `Checked ${formatIsoTimestamp(result.checkedAt, lang)}. Try again in a moment.`
          : `Sjekket ${formatIsoTimestamp(result.checkedAt, lang)}. Prøv igjen om et øyeblikk.`;
      uptime90dEl.textContent = '–';
      show(activeSection, false);
      show(uptimeSection, false);
      show(componentsSection, false);
      show(historySection, false);
      return;
    }

    const { data, source, originUnreachable } = result;
    banner.dataset.tone = data.status;
    headline.textContent = overallHeadline(data.status, lang);

    const ts = formatIsoTimestamp(data.checked_at, lang);
    if (originUnreachable || source === 'edge_monitor') {
      checkedEl.textContent =
        lang === 'en'
          ? `Last edge check: ${ts} (independent Cloudflare monitor)`
          : `Siste eksterne måling: ${ts} (uavhengig Cloudflare-overvåking)`;
    } else {
      checkedEl.textContent =
        lang === 'en'
          ? `Last live check: ${ts} (Europe/Oslo)`
          : `Sist sjekket: ${ts} (norsk tid)`;
    }

    uptime90dEl.textContent = formatUptimePercent(data.uptime_90d_percent, lang);

    if (data.active_incidents.length > 0) {
      activeList.replaceChildren(...data.active_incidents.map((inc) => renderIncidentCard(inc, lang)));
      show(activeSection, true);
    } else {
      activeList.replaceChildren();
      show(activeSection, false);
    }

    renderUptimeStrip(data.daily_history, lang);

    componentsList.replaceChildren(...data.components.map((comp) => renderComponentRow(comp, lang)));
    show(componentsSection, data.components.length > 0);

    if (data.recent_incidents.length > 0) {
      recentList.replaceChildren(...data.recent_incidents.map((inc) => renderIncidentCard(inc, lang)));
      show(historyEmpty, false);
    } else {
      recentList.replaceChildren();
      show(historyEmpty, true);
    }
    show(historySection, true);
  }

  function syncRefreshLabel(): void {
    refreshBtn.textContent = inFlight
      ? t('Sjekker …', 'Checking …')
      : t('Oppdater nå', 'Refresh now');
  }

  async function loadStatus(): Promise<void> {
    const seq = ++requestSeq;
    inFlight = true;
    refreshBtn.disabled = true;
    banner.setAttribute('aria-busy', 'true');
    syncRefreshLabel();

    let result: StatusLoadResult;
    try {
      result = await fetchStatus();
    } catch {
      result = { ok: false, checkedAt: new Date().toISOString() };
    }
    if (seq !== requestSeq) return;

    inFlight = false;
    lastResult = result;
    banner.setAttribute('aria-busy', 'false');
    refreshBtn.disabled = false;
    syncRefreshLabel();
    renderResult(result);
  }

  const onRefresh = (): void => { void loadStatus(); };
  const onLanguageChange = (): void => {
    syncRefreshLabel();
    if (lastResult !== null) renderResult(lastResult);
  };

  refreshBtn.addEventListener('click', onRefresh);
  uptimeStrip.addEventListener('mouseleave', onStripLeave);
  document.addEventListener(LANG_EVENT, onLanguageChange);
  void loadStatus();

  return () => {
    requestSeq += 1;
    refreshBtn.removeEventListener('click', onRefresh);
    uptimeStrip.removeEventListener('mouseleave', onStripLeave);
    document.removeEventListener(LANG_EVENT, onLanguageChange);
  };
}
