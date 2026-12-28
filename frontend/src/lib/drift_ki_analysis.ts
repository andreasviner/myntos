// The KI analysis figures on /drift/: runs by kind and status, tokens and failure codes.

import type { OperatorKiAnalysisStats, OperatorKiAnalysisWindowStats } from './api';
import { formatCount, formatCountBreakdown, type ActivityFact } from './drift_facts';

export const KI_KIND_LABELS: Record<string, string> = {
  merking: 'Merking',
  dyp: 'Dyp',
  revisor: 'KI-revisor',
  rydding: 'Rydding',
  lesing: 'Lesing',
};

export const KI_STATUS_LABELS: Record<string, string> = {
  done: 'ferdig',
  failed: 'feilet',
  cancelled: 'avbrutt',
  running: 'kjører',
  queued: 'i kø',
};

export const KI_ERROR_CODE_LABELS: Record<string, string> = {
  ki_turned_off: 'ki_turned_off',
  ki_unavailable: 'ki_unavailable',
  internal_error: 'internal_error',
};

export interface KiWindowRow {
  period: string;
  total: string;
  kinds: string;
  statuses: string;
}

export function kiWindowKinds(window: OperatorKiAnalysisWindowStats): string {
  return formatCountBreakdown(
    window.by_kind,
    ['merking', 'dyp', 'revisor', 'rydding', 'lesing'],
    KI_KIND_LABELS,
  );
}

export function kiWindowStatuses(window: OperatorKiAnalysisWindowStats): string {
  return formatCountBreakdown(
    window.by_status,
    ['done', 'running', 'queued', 'failed', 'cancelled'],
    KI_STATUS_LABELS,
  );
}

export function kiWindowRows(stats: OperatorKiAnalysisStats): KiWindowRow[] {
  const entries: readonly [string, OperatorKiAnalysisWindowStats][] = [
    ['Siste 24 timer', stats.last_24h],
    ['Siste 7 dager', stats.last_7d],
    ['Siste 30 dager', stats.last_30d],
  ];
  return entries.map(([period, win]) => ({
    period,
    total: formatCount(win.total),
    kinds: kiWindowKinds(win),
    statuses: kiWindowStatuses(win),
  }));
}

export function kiFailuresSummary(failures: Record<string, number>): string {
  const entries = Object.entries(failures)
    .filter(([, count]) => count > 0)
    .sort(([a], [b]) => a.localeCompare(b));
  if (entries.length === 0) return 'Ingen feil';
  return entries
    .map(([code, count]) => `${KI_ERROR_CODE_LABELS[code] ?? code}: ${formatCount(count)}`)
    .join(' · ');
}

export function kiAnalysisRows(stats: OperatorKiAnalysisStats): ActivityFact[] {
  return [
    { label: 'Tokens rapportert (totalt)', value: formatCount(stats.tokens_total) },
    { label: 'Tokens belastet KI-plan', value: formatCount(stats.tokens_charged) },
    {
      label: 'Lagrede rapporter',
      value: `${formatCount(stats.dyp_reports)} dyp · ${formatCount(stats.revisor_reports)} KI-revisor`,
    },
    { label: 'Utelatte avsnitt i dype rapporter', value: formatCount(stats.dropped_paragraphs) },
    { label: 'Feil etter feilkode', value: kiFailuresSummary(stats.failures_by_code) },
  ];
}
