/**
 * What the operator's page, /drift/, needs that is worth a test (docs/operator.md):
 * keeping the operator key for the tab, telling the key from the digest pasted
 * by mistake, and writing a recorded failure so it reads at a glance.
 */

import type {
  OperatorActivityStats,
  OperatorCompanyStats,
  OperatorEhfStats,
  OperatorInvoiceStats,
  OperatorKiAnalysisStats,
  OperatorKiAnalysisWindowStats,
  OperatorTierStats,
  ServerErrorEntry,
  ServerErrorFrame,
  ServerErrorStatus,
} from './api';

export const OPERATOR_KEY_PREFIX = 'myntos_op_';

// sessionStorage and not localStorage: the key opens every stranger's words,
// so it is kept for as long as the tab is open and no longer. Closing the tab,
// or «Lås», is the whole of signing out.
const STORAGE_KEY = 'myntos.operator-key';

function session(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    // Blocked storage (a private window, a strict setting): the page still
    // works, it asks for the key on every load.
    return null;
  }
}

export function storedKey(storage: Storage | null = session()): string | null {
  try {
    return storage?.getItem(STORAGE_KEY) ?? null;
  } catch {
    return null;
  }
}

export function keepKey(key: string, storage: Storage | null = session()): void {
  try {
    storage?.setItem(STORAGE_KEY, key);
  } catch {
    // As above: kept in memory for this load only.
  }
}

export function forgetKey(storage: Storage | null = session()): void {
  try {
    storage?.removeItem(STORAGE_KEY);
  } catch {
    // Nothing was kept, so nothing is left.
  }
}

export type KeyProblem = 'empty' | 'digest' | 'not-a-key';

/**
 * What is wrong with what was pasted, before it is sent anywhere.
 *
 * The digest is the likely mistake: it is the line in `.env`, the one the
 * operator saw last, and it looks just as random. Sending it would only get a
 * 401, which says nothing about why.
 */
export function keyProblem(input: string): KeyProblem | null {
  const key = input.trim();
  if (key === '') return 'empty';
  if (/^[0-9a-f]{64}$/i.test(key)) return 'digest';
  if (!key.startsWith(OPERATOR_KEY_PREFIX)) return 'not-a-key';
  return null;
}

export const KEY_PROBLEMS: Record<KeyProblem, string> = {
  empty: 'Lim inn driftsnøkkelen.',
  digest:
    'Dette er sjekksummen fra .env. Siden trenger selve nøkkelen, den som begynner med myntos_op_.',
  'not-a-key': 'En driftsnøkkel begynner med myntos_op_.',
};

export const ERROR_STATUS_LABELS: Record<ServerErrorStatus, string> = {
  open: 'Åpen',
  resolved: 'Løst',
};

export const SOURCE_LABELS: Record<'person' | 'agent', string> = {
  person: 'Person',
  agent: 'KI-agent',
};

/** `myntos.saft.jobs.ImportFailed` as `ImportFailed`: the module is in the frames anyway. */
export function shortType(qualified: string | null): string {
  if (qualified === null) return 'Logget uten unntak';
  return qualified.slice(qualified.lastIndexOf('.') + 1);
}

/** The frame to read first: the innermost one in Myntos's own code, else the innermost. */
export function ownFrame(frames: ServerErrorFrame[]): ServerErrorFrame | null {
  for (let index = frames.length - 1; index >= 0; index -= 1) {
    const frame = frames[index];
    if (frame !== undefined && frame.file.startsWith('myntos/')) return frame;
  }
  return frames.at(-1) ?? null;
}

export function frameLine(frame: ServerErrorFrame): string {
  return `${frame.file}:${frame.line} i ${frame.function}`;
}

export function timesLabel(count: number): string {
  return count === 1 ? '1 gang' : `${count.toLocaleString('nb-NO')} ganger`;
}

const MOMENT = new Intl.DateTimeFormat('nb-NO', { dateStyle: 'medium', timeStyle: 'short' });

/** An instant from the API, in the browser's own time. */
export function moment(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : MOMENT.format(parsed);
}

function utcMinute(epochMs: number): string {
  return new Date(epochMs).toISOString().slice(0, 16).replace('T', ' ');
}

/**
 * The command that finds the whole of the latest occurrence in the journal.
 *
 * The error log keeps the code and leaves the data out; the journal on the
 * machine has the message, the values and the request, so this is the way from
 * one to the other. UTC with the zone named, so the machine's own time zone
 * cannot shift the window.
 */
export function journalCommand(entry: Pick<ServerErrorEntry, 'last_seen_at'>): string {
  const last = new Date(entry.last_seen_at).getTime();
  const since = utcMinute(last - 60_000);
  const until = utcMinute(last + 120_000);
  return `journalctl -u myntos-backend --since "${since} UTC" --until "${until} UTC"`;
}

// --- Deployment statistics ----------------------------------------------------------

export function formatCount(value: number): string {
  return value.toLocaleString('nb-NO');
}

export function sharePercent(part: number, total: number): number {
  if (total <= 0 || part <= 0) return 0;
  return Math.round((part / total) * 100);
}

function noun(count: number, singular: string, plural: string): string {
  return `${formatCount(count)} ${count === 1 ? singular : plural}`;
}

export function companiesNote(stats: OperatorCompanyStats): string {
  const parts = [
    `${formatCount(stats.verified)} bekreftet`,
    `${formatCount(stats.with_books)} med føringer`,
    noun(stats.users, 'bruker', 'brukere'),
  ];
  if (stats.closed > 0) parts.push(`${formatCount(stats.closed)} stengt`);
  return parts.join(' · ');
}

export function invoicesNote(stats: OperatorInvoiceStats): string {
  return [
    `${formatCount(stats.issued_last_30_days)} siste 30 dager`,
    noun(stats.credit_notes, 'kreditnota', 'kreditnotaer'),
    `${formatCount(stats.drafts)} utkast`,
  ].join(' · ');
}

export function ehfSentNote(stats: OperatorEhfStats): string {
  const parts = [
    `${formatCount(stats.delivered)} levert`,
    `${formatCount(stats.sent_last_30_days)} siste 30 dager`,
  ];
  if (stats.pending > 0) parts.push(`${formatCount(stats.pending)} venter`);
  if (stats.failed > 0) parts.push(`${formatCount(stats.failed)} feilet`);
  return parts.join(' · ');
}

export function ehfReceivedNote(stats: OperatorEhfStats): string {
  return [
    `${noun(stats.companies_sending, 'selskap', 'selskaper')} sender`,
    `${formatCount(stats.companies_receiving)} mottar i ELMA`,
  ].join(' · ');
}

export function paidTiersSummary(
  tiers: readonly OperatorTierStats[],
  totalCompanies: number,
): string {
  const paid = tiers.reduce((sum, tier) => (tier.code === 'free' ? sum : sum + tier.companies), 0);
  if (paid === 0) return 'Ingen betalte';
  const word = paid === 1 ? 'betalt' : 'betalte';
  return `${formatCount(paid)} ${word} (${sharePercent(paid, totalCompanies)} %)`;
}

export function tierCountLabel(tier: OperatorTierStats, totalCompanies: number): string {
  if (totalCompanies <= 0) return formatCount(tier.companies);
  return `${formatCount(tier.companies)} (${sharePercent(tier.companies, totalCompanies)} %)`;
}

export function cancelingLabel(count: number): string | null {
  return count > 0 ? `${formatCount(count)} sagt opp` : null;
}

export interface ActivityFact {
  label: string;
  value: string;
}

export function activityRows(stats: OperatorActivityStats): ActivityFact[] {
  return [
    { label: 'Førte bilag', value: formatCount(stats.vouchers) },
    { label: 'Arkiverte vedlegg', value: formatCount(stats.bilag) },
    { label: 'Mva-meldinger levert', value: formatCount(stats.mva_filings) },
    { label: 'Skattemeldinger levert', value: formatCount(stats.skattemelding_filings) },
    { label: 'Aksjonærregisteroppgaver', value: formatCount(stats.aksjonaer_filings) },
    { label: 'Årsregnskap levert', value: formatCount(stats.aarsregnskap_filings) },
  ];
}

// --- KI analysis deployment metrics (WP8) -------------------------------------------

export const KI_KIND_LABELS: Record<string, string> = {
  merking: 'Merking',
  dyp: 'Dyp',
  revisor: 'KI-revisor',
  rydding: 'Rydding',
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

function breakdown(counts: Record<string, number>, order: readonly string[], labels: Record<string, string>): string {
  const keys = [...order, ...Object.keys(counts).filter((k) => !order.includes(k)).sort()];
  const parts: string[] = [];
  for (const key of keys) {
    const count = counts[key] ?? 0;
    if (count > 0) parts.push(`${formatCount(count)} ${labels[key] ?? key}`);
  }
  return parts.length > 0 ? parts.join(' · ') : 'Ingen';
}

export function kiWindowKinds(window: OperatorKiAnalysisWindowStats): string {
  return breakdown(window.by_kind, ['merking', 'dyp', 'revisor', 'rydding'], KI_KIND_LABELS);
}

export function kiWindowStatuses(window: OperatorKiAnalysisWindowStats): string {
  return breakdown(window.by_status, ['done', 'running', 'queued', 'failed', 'cancelled'], KI_STATUS_LABELS);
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
