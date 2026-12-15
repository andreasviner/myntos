/**
 * What the operator's page, /drift/, needs that is worth a test (docs/operator.md):
 * keeping the operator key for the tab, telling the key from the digest pasted
 * by mistake, and writing a recorded failure so it reads at a glance.
 */

import type {
  AgentWorkState,
  Chart,
  ChartAxis,
  ChartSeries,
  KiQuestionSurface,
  KiQuestionTriageStatus,
  OperatorActivityStats,
  OperatorCompanyHistoryPoint,
  OperatorCompanyStats,
  OperatorEhfStats,
  OperatorInvoiceStats,
  OperatorKiAnalysisStats,
  OperatorKiAnalysisWindowStats,
  OperatorKiQuestionsView,
  OperatorLoginMethodCount,
  OperatorLoginMethodStats,
  OperatorOpenBankingStats,
  OperatorResolutionStats,
  OperatorTierStats,
  ServerErrorEntry,
  ServerErrorFrame,
  ServerErrorStatus,
} from './api';
import { dateLong } from './charts';
import type { FeedbackKind, FeedbackStatus } from './feedback';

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

export const AGENT_WORK_LABELS: Record<AgentWorkState, string> = {
  working: 'Modell jobber',
  queued: 'Modell starter',
  blocked: 'Modell stoppet',
  idle: 'Ingen modell jobber',
};

export const SOURCE_LABELS: Record<'person' | 'agent', string> = {
  person: 'Person',
  agent: 'KI-agent',
};

export interface FeedbackSplit<T extends { status: string }> {
  active: T[];
  done: T[];
}

/**
 * In the unfiltered «Alle» view, done («Ferdig») items are kept behind a
 * toggle so the operator can scroll straight past to the next section. When
 * filtered to a specific status (including «Ferdig»), matching items show
 * directly.
 */
export function splitFeedbackByDone<T extends { status: string }>(
  items: readonly T[],
  filter: string,
): FeedbackSplit<T> {
  if (filter !== 'all') return { active: [...items], done: [] };
  const active: T[] = [];
  const done: T[] = [];
  for (const item of items) {
    if (item.status === 'done') {
      done.push(item);
    } else {
      active.push(item);
    }
  }
  return { active, done };
}

export function feedbackTallyLabel(activeCount: number, doneCount: number): string {
  if (doneCount > 0) {
    return `(${formatCount(activeCount)} · ${formatCount(doneCount)} ferdig)`;
  }
  return `(${formatCount(activeCount)})`;
}

export function earlierFeedbackButtonLabel(doneCount: number, expanded: boolean): string {
  const verb = expanded ? 'Skjul' : 'Vis';
  return `${verb} tidligere tilbakemeldinger (${formatCount(doneCount)})`;
}

/** Format an elapsed solve time in concise Norwegian Bokmål (`< 1 min`, `14 min`, `3 t 20 min`, `2 d 4 t`). */
export function formatResolveDuration(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return null;
  }
  const totalMinutes = Math.round(seconds / 60);
  if (totalMinutes < 1) return '< 1 min';
  if (totalMinutes < 60) return `${formatCount(totalMinutes)} min`;
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours < 24) {
    return minutes > 0 ? `${formatCount(hours)} t ${formatCount(minutes)} min` : `${formatCount(hours)} t`;
  }
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${formatCount(days)} d ${formatCount(remHours)} t` : `${formatCount(days)} d`;
}

export function errorsResolutionSummary(
  stats: Pick<OperatorResolutionStats, 'errors_resolved' | 'errors_avg_resolve_seconds'> | undefined,
): string | null {
  if (!stats || stats.errors_resolved <= 0) return null;
  const dur = formatResolveDuration(stats.errors_avg_resolve_seconds);
  if (dur === null) return null;
  return `Snitt løsningstid: ${dur} (${formatCount(stats.errors_resolved)} løst)`;
}

export function bugReportsResolutionSummary(
  stats:
    | Pick<OperatorResolutionStats, 'bug_reports_resolved' | 'bug_reports_avg_resolve_seconds'>
    | undefined,
): string | null {
  if (!stats || stats.bug_reports_resolved <= 0) return null;
  const dur = formatResolveDuration(stats.bug_reports_avg_resolve_seconds);
  if (dur === null) return null;
  return `Snitt tid til feilretting: ${dur} (${formatCount(stats.bug_reports_resolved)} løst)`;
}

// --- Thanking a sender ------------------------------------------------------------------
//
// A sender who left an address can be mailed from the page
// (POST /api/v1/drift/tilbakemeldinger/{number}/epost). The text is sent and
// never stored, and nothing is sent without it, so «Ferdig» with an empty box
// only changes the status (docs/feedback.md).

/** The backend's cap on the operator's text, as on the sender's. */
export const FEEDBACK_MAIL_MAX_LENGTH = 5000;

/**
 * Who the mail comes from before it is sent. The answer to a send names the
 * address the server actually used, which a self-hosted MAIL_FROM can change.
 */
export const FEEDBACK_MAIL_SENDER = 'kontakt@myntos.no';

/** Bokmål whatever language the page is in: it goes into a Bokmål e-mail. */
const THANK_YOU_OPENINGS: Readonly<Record<FeedbackKind, string>> = {
  bug: 'Tusen takk for at du meldte fra om feilen.',
  improvement: 'Tusen takk for forslaget ditt.',
  request: 'Tusen takk for ønsket ditt.',
};

export function defaultThankYouMessage(kind: FeedbackKind): string {
  return `${THANK_YOU_OPENINGS[kind]} Vi har lest det du skrev, og slike tilbakemeldinger hjelper oss å gjøre Myntos bedre.`;
}

/** Done and declined: the item is settled, so a mail no longer closes it. */
export function isSettledFeedback(status: FeedbackStatus): boolean {
  return status === 'done' || status === 'declined';
}

export function feedbackMailButtonLabel(status: FeedbackStatus): string {
  return isSettledFeedback(status) ? 'Send e-post' : 'Send og merk som ferdig';
}

export function feedbackMailHint(email: string, status: FeedbackStatus): string {
  const when = isSettledFeedback(status)
    ? ''
    : ' når du trykker på knappen eller setter status til Ferdig';
  return `Sendes fra ${FEEDBACK_MAIL_SENDER} til ${email}${when}. Teksten lagres ikke.`;
}

/** Choosing «Ferdig» with a message written sends it; without one it does not. */
export function sendsMailOnStatusChange(next: string, draft: string): boolean {
  return next === 'done' && draft.trim() !== '';
}

export function feedbackMailSentLabel(
  number: number,
  email: string,
  sender: string,
  markedDone: boolean,
): string {
  const sent = `sendt fra ${sender} til ${email}.`;
  return markedDone ? `#${number} er merket som ferdig, og e-posten er ${sent}` : `E-posten er ${sent}`;
}

export type ErrorSourceFilter = 'all' | 'server' | 'client';

const OWN_FRAME_PREFIXES = ['myntos/', '/_astro/', 'frontend/', 'timelister/', 'ansatt/'];

const FRONTEND_APP_LABELS: Record<string, string> = {
  'myntos.frontend.web': 'Nettleser (myntos.no)',
  'myntos.frontend.timelister': 'Nettleser (timelister)',
  'myntos.frontend.ansatt': 'Nettleser (ansatt)',
};

/** Whether a recorded error originated in one of Myntos's browser apps. */
export function isFrontendError(entry: Pick<ServerErrorEntry, 'logger'>): boolean {
  return entry.logger.startsWith('myntos.frontend.');
}

/** Human label distinguishing server-side failures from browser-side failures. */
export function errorSourceLabel(entry: Pick<ServerErrorEntry, 'logger'>): string {
  if (!isFrontendError(entry)) return 'Server';
  return FRONTEND_APP_LABELS[entry.logger] ?? 'Nettleser';
}

export function matchesErrorSource(
  entry: Pick<ServerErrorEntry, 'logger'>,
  source: ErrorSourceFilter,
): boolean {
  if (source === 'all') return true;
  return source === 'client' ? isFrontendError(entry) : !isFrontendError(entry);
}

/** `myntos.saft.jobs.ImportFailed` as `ImportFailed`: the module is in the frames anyway. */
export function shortType(qualified: string | null): string {
  if (qualified === null) return 'Logget uten unntak';
  return qualified.slice(qualified.lastIndexOf('.') + 1);
}

/** The frame to read first: the innermost one in Myntos's own code, else the innermost. */
export function ownFrame(frames: ServerErrorFrame[]): ServerErrorFrame | null {
  for (let index = frames.length - 1; index >= 0; index -= 1) {
    const frame = frames[index];
    if (
      frame !== undefined &&
      OWN_FRAME_PREFIXES.some((prefix) => frame.file.startsWith(prefix))
    ) {
      return frame;
    }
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

// --- Login methods split by Altinn confirmation -------------------------------------

const ALWAYS_SHOWN_LOGIN_METHODS = new Set(['email', 'google', 'microsoft']);

export interface LoginMethodRow {
  code: string;
  name: string;
  confirmed: string;
  unconfirmed: string;
  total: string;
  confirmedRate: string;
}

export function visibleLoginMethods(
  stats: Pick<OperatorLoginMethodStats, 'methods'>,
): OperatorLoginMethodCount[] {
  return stats.methods.filter(
    (method) => ALWAYS_SHOWN_LOGIN_METHODS.has(method.code) || method.total > 0,
  );
}

export function loginMethodsSummary(
  stats: Pick<OperatorLoginMethodStats, 'total' | 'confirmed' | 'unconfirmed'>,
): string {
  if (stats.total <= 0) return 'Ingen brukere ennå';
  return [
    noun(stats.total, 'bruker', 'brukere'),
    `${formatCount(stats.confirmed)} bekreftet i Altinn`,
    `${formatCount(stats.unconfirmed)} ubekreftet`,
  ].join(' · ');
}

export function confirmedRateLabel(confirmed: number, total: number): string {
  if (total <= 0) return '–';
  return `${sharePercent(confirmed, total)} %`;
}

export function loginMethodRows(stats: OperatorLoginMethodStats): LoginMethodRow[] {
  return visibleLoginMethods(stats).map((method) => ({
    code: method.code,
    name: method.name,
    confirmed: formatCount(method.confirmed),
    unconfirmed: formatCount(method.unconfirmed),
    total:
      stats.total > 0
        ? `${formatCount(method.total)} (${sharePercent(method.total, stats.total)} %)`
        : formatCount(method.total),
    confirmedRate: confirmedRateLabel(method.confirmed, method.total),
  }));
}

export function loginMethodTotalRow(
  stats: Pick<OperatorLoginMethodStats, 'total' | 'confirmed' | 'unconfirmed'>,
): LoginMethodRow {
  return {
    code: 'total',
    name: 'Totalt (unike brukere)',
    confirmed: formatCount(stats.confirmed),
    unconfirmed: formatCount(stats.unconfirmed),
    total: formatCount(stats.total),
    confirmedRate: confirmedRateLabel(stats.confirmed, stats.total),
  };
}

export function loginMethodsMultiNote(
  stats: Pick<OperatorLoginMethodStats, 'multi_method'>,
): string | null {
  if (stats.multi_method <= 0) return null;
  return `${noun(stats.multi_method, 'bruker', 'brukere')} har flere innloggingsmetoder og telles under hver metode.`;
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

export function openBankingSummary(stats: OperatorOpenBankingStats): string {
  const envLabel = stats.environment === 'production' ? 'Produksjon' : 'Sandkasse';
  const apiLabel = stats.configured ? 'API konfigurert' : 'API ikke konfigurert';
  const hookLabel = stats.webhook_configured ? 'Webhook konfigurert' : 'Webhook mangler';
  return `${envLabel} · ${apiLabel} · ${hookLabel}`;
}

export function openBankingRows(stats: OperatorOpenBankingStats): ActivityFact[] {
  const expiringPart =
    stats.expiring_consents > 0 ? ` (${formatCount(stats.expiring_consents)} utløper snart)` : '';
  return [
    {
      label: 'Bedrifter godkjent (onboarding)',
      value: `${formatCount(stats.onboarded_companies_accepted)} godkjent · ${formatCount(stats.onboardings_in_progress)} pågår`,
    },
    {
      label: 'Aktive samtykker og kontoer',
      value: `${noun(stats.active_consents, 'samtykke', 'samtykker')}${expiringPart} · ${noun(stats.connected_accounts, 'konto', 'kontoer')}`,
    },
    {
      label: 'Betalinger (siste 30 dager)',
      value: `${formatCount(stats.payments_last_30d_total)} totalt · ${formatCount(stats.payments_last_30d_completed)} fullført · ${formatCount(stats.payments_last_30d_failed)} feilet`,
    },
    {
      label: 'Ventende betalinger nå',
      value: formatCount(stats.payments_pending_now),
    },
    {
      label: 'Innkommende ZTL-webhooks (siste 24 t)',
      value: formatCount(stats.inbound_webhooks_last_24h),
    },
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

// --- Anonymous AI question log (/drift/) --------------------------------------------

export const KI_SURFACE_LABELS: Readonly<Record<KiQuestionSurface, string>> = {
  frontpage: 'Forside',
  chat: 'KI-chat',
  help: 'Hjelp',
  timelister: 'Timelister',
  ansatt: 'Ansatt',
  faktura: 'Faktura',
  bilag: 'Bilag',
};

export const KI_OUTCOME_LABELS: Readonly<Record<string, string>> = {
  inline_answer: 'Direktesvar',
  ki_chat: 'KI-chat',
  navigate: 'Navigering',
  faktura_fyll: 'Fakturafyll',
  tilbud_fyll: 'Tilbudsfyll',
  kontantstrom_fyll: 'Kontantstrøm',
  manuelt_bilag_fyll: 'Manuelt bilag',
  answered: 'Besvart',
  chart: 'Diagram',
  action_proposal: 'Handlingsforslag',
  draft: 'Fakturautkast',
  lines: 'Fakturalinjer',
  forklaring: 'Bilagsforklaring',
  followup: 'Oppfølging',
  error: 'Feil',
};

const KI_SURFACE_ORDER: readonly KiQuestionSurface[] = [
  'frontpage',
  'chat',
  'help',
  'faktura',
  'bilag',
  'timelister',
  'ansatt',
];

export function kiSurfaceLabel(surface: string): string {
  return (KI_SURFACE_LABELS as Record<string, string>)[surface] ?? surface;
}

export function kiOutcomeLabel(outcome: string | null): string | null {
  if (outcome === null || outcome === '') return null;
  return KI_OUTCOME_LABELS[outcome] ?? outcome;
}

export const KI_TRIAGE_OPEN_ORDER: readonly KiQuestionTriageStatus[] = [
  0, 1, 2, 3, 4, 5, 6, 7, 8,
];

export const KI_TRIAGE_HANDLED_ORDER: readonly KiQuestionTriageStatus[] = [
  22, 23, 24, 26, 27, 28,
];

export const KI_TRIAGE_STATUS_ORDER: readonly KiQuestionTriageStatus[] = [
  ...KI_TRIAGE_OPEN_ORDER,
  ...KI_TRIAGE_HANDLED_ORDER,
];

const KI_TRIAGE_VALID_SET: ReadonlySet<number> = new Set<number>(KI_TRIAGE_STATUS_ORDER);

export function isValidKiTriageStatus(value: number): value is KiQuestionTriageStatus {
  return Number.isInteger(value) && KI_TRIAGE_VALID_SET.has(value);
}

export const KI_TRIAGE_STATUS_LABELS: Readonly<Record<KiQuestionTriageStatus, string>> = {
  0: '0 · Ubehandlet',
  1: '1 · OK',
  2: '2 · Teknisk feil',
  3: '3 · Mangler funksjon',
  4: '4 · Kunnskapshull',
  5: '5 · Spam / test',
  6: '6 · UX-friksjon',
  7: '7 · Trenger vurdering',
  8: '8 · Modell for svak',
  22: '22 · Teknisk feil (behandlet)',
  23: '23 · Mangler funksjon (behandlet)',
  24: '24 · Kunnskapshull (behandlet)',
  26: '26 · UX-friksjon (behandlet)',
  27: '27 · Trenger vurdering (behandlet)',
  28: '28 · Modell for svak (behandlet)',
};

export type KiTriageTone = 'neutral' | 'ok' | 'danger' | 'warn' | 'accent';

export function kiTriageStatusLabel(status: number): string {
  return (KI_TRIAGE_STATUS_LABELS as Record<number, string>)[status] ?? `Status ${status}`;
}

export function kiTriageStatusTone(status: number): KiTriageTone {
  switch (status) {
    case 1:
    case 22:
    case 23:
    case 24:
    case 26:
    case 27:
    case 28:
      return 'ok';
    case 2:
      return 'danger';
    case 3:
    case 7:
    case 8:
      return 'warn';
    case 4:
    case 6:
      return 'accent';
    default:
      return 'neutral';
  }
}

export function kiPaginationSummary(
  totalMatching: number,
  offset: number,
  shownCount: number,
): string {
  if (totalMatching <= 0 || shownCount <= 0) return 'Ingen treff';
  const start = offset + 1;
  const end = Math.min(offset + shownCount, totalMatching);
  return `Viser ${formatCount(start)}–${formatCount(end)} av ${formatCount(totalMatching)}`;
}

export function kiQuestionsSummary(
  view: Pick<OperatorKiQuestionsView, 'total_7d' | 'total_30d' | 'by_surface'>,
): string {
  const parts = [
    `${formatCount(view.total_7d)} siste 7 dager`,
    `${formatCount(view.total_30d)} siste 30 dager`,
  ];
  const bySurface = breakdown(view.by_surface, KI_SURFACE_ORDER, KI_SURFACE_LABELS);
  if (bySurface !== 'Ingen') parts.push(bySurface);
  return parts.join(' · ');
}

// --- Companies over time chart ------------------------------------------------------

export type CompaniesChartMode = 'total' | 'new';
export type CompaniesChartRange = 'all' | '90' | '30';

const MINUS = '−';

export function sliceCompanyHistory(
  points: readonly OperatorCompanyHistoryPoint[],
  range: CompaniesChartRange,
): OperatorCompanyHistoryPoint[] {
  if (range === 'all' || points.length === 0) return [...points];
  const days = range === '30' ? 30 : 90;
  return points.slice(-days);
}

export function companiesGrowthSummary(points: readonly OperatorCompanyHistoryPoint[]): string {
  if (points.length === 0) return 'Ingen selskaper ennå';
  const recent = points.slice(-30);
  const added = recent.reduce((sum, point) => sum + point.created, 0);
  const closed = recent.reduce((sum, point) => sum + point.closed, 0);
  if (added === 0 && closed === 0) return 'Ingen endring siste 30 dager';
  if (closed > 0) return `+${formatCount(added)} / ${MINUS}${formatCount(closed)} siste 30 dager`;
  return `+${formatCount(added)} siste 30 dager`;
}

function isoWeekOf(isoDate: string): { key: string; year: number; week: number } {
  const [y, m, d] = isoDate.split('-').map(Number);
  const dt = new Date(Date.UTC(y ?? 1970, (m ?? 1) - 1, d ?? 1));
  const dayNum = dt.getUTCDay() || 7;
  dt.setUTCDate(dt.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(dt.getUTCFullYear(), 0, 1));
  const week = Math.ceil(((dt.getTime() - yearStart.getTime()) / 86_400_000 + 1) / 7);
  const year = dt.getUTCFullYear();
  return { key: `${year}-W${String(week).padStart(2, '0')}`, year, week };
}

function spanText(firstDate: string, lastDate: string): string {
  return firstDate === lastDate
    ? dateLong(firstDate)
    : `fra ${dateLong(firstDate)} til ${dateLong(lastDate)}`;
}

/**
 * Build a `Chart` spec for `lib/charts.ts` from the deployment's daily company
 * history. `total` draws cumulative active (and Altinn-confirmed, once any are
 * verified) companies as a line; `new` draws newly created companies as columns,
 * automatically choosing day, ISO week, or month buckets to keep bars legible.
 */
export function buildCompaniesOverTimeChart(
  points: readonly OperatorCompanyHistoryPoint[],
  range: CompaniesChartRange = 'all',
  mode: CompaniesChartMode = 'total',
): Chart {
  const sliced = sliceCompanyHistory(points, range);
  if (sliced.length === 0) {
    return {
      id: `drift-selskaper-${mode}`,
      view: mode === 'total' ? 'linje' : 'kolonner',
      title: mode === 'total' ? 'Selskaper over tid' : 'Nye selskaper',
      caption: null,
      unit: 'antall',
      x: { kind: 'dato', labels: [] },
      series: [
        {
          key: mode === 'total' ? 'active' : 'created',
          label: mode === 'total' ? 'Aktive selskaper' : 'Nye selskaper',
          role: 'hoved',
          values: [],
        },
      ],
      slices: null,
      total: null,
      dataset: { name: 'drift_selskaper_over_tid', params: { periode: range, visning: mode } },
    };
  }

  const first = sliced[0]!;
  const latest = sliced[sliced.length - 1]!;
  const addedInRange = sliced.reduce((sum, point) => sum + point.created, 0);
  const closedInRange = sliced.reduce((sum, point) => sum + point.closed, 0);

  if (mode === 'total') {
    const hasVerified = sliced.some((point) => point.verified > 0);
    const series: ChartSeries[] = [
      {
        key: 'active',
        label: 'Aktive selskaper',
        role: 'hoved',
        values: sliced.map((point) => String(point.active)),
      },
    ];
    if (hasVerified) {
      series.push({
        key: 'verified',
        label: 'Bekreftet',
        role: 'serie',
        values: sliced.map((point) => String(point.verified)),
      });
    }
    const currentText = hasVerified
      ? `${noun(latest.active, 'aktivt selskap', 'aktive selskaper')} (${formatCount(latest.verified)} bekreftet) per ${dateLong(latest.date)}`
      : `${noun(latest.active, 'aktivt selskap', 'aktive selskaper')} per ${dateLong(latest.date)}`;
    const changes = [noun(addedInRange, 'nytt', 'nye')];
    if (closedInRange > 0) changes.push(`${formatCount(closedInRange)} stengt`);
    return {
      id: 'drift-selskaper-totalt',
      view: 'linje',
      title: 'Selskaper over tid',
      caption: `${currentText} · ${changes.join(', ')} ${spanText(first.date, latest.date)}.`,
      unit: 'antall',
      x: { kind: 'dato', labels: sliced.map((point) => point.date) },
      series,
      slices: null,
      total: null,
      dataset: { name: 'drift_selskaper_over_tid', params: { periode: range, visning: mode } },
    };
  }

  // `new`: bucket by day (<= 45d), ISO week (46-180d), or month (> 180d) so
  // columns never collapse into 1px slivers on long-running deployments.
  let axis: ChartAxis;
  let values: string[];
  let bucketNote: string;

  if (sliced.length <= 45) {
    axis = { kind: 'dato', labels: sliced.map((point) => point.date) };
    values = sliced.map((point) => String(point.created));
    bucketNote = 'per dag';
  } else if (sliced.length <= 180) {
    const buckets = new Map<string, { year: number; week: number; created: number }>();
    for (const point of sliced) {
      const info = isoWeekOf(point.date);
      const existing = buckets.get(info.key);
      if (existing !== undefined) {
        existing.created += point.created;
      } else {
        buckets.set(info.key, { year: info.year, week: info.week, created: point.created });
      }
    }
    const ordered = [...buckets.values()];
    const multiYear = new Set(ordered.map((b) => b.year)).size > 1;
    axis = {
      kind: 'kategori',
      labels: ordered.map((b) =>
        multiYear ? `${b.year}-U${String(b.week).padStart(2, '0')}` : `Uke ${b.week}`,
      ),
    };
    values = ordered.map((b) => String(b.created));
    bucketNote = 'per uke';
  } else {
    const buckets = new Map<string, number>();
    for (const point of sliced) {
      const month = point.date.slice(0, 7);
      buckets.set(month, (buckets.get(month) ?? 0) + point.created);
    }
    axis = { kind: 'maned', labels: [...buckets.keys()] };
    values = [...buckets.values()].map(String);
    bucketNote = 'per måned';
  }

  const closedSuffix = closedInRange > 0 ? `, ${formatCount(closedInRange)} stengt` : '';
  return {
    id: 'drift-selskaper-nye',
    view: 'kolonner',
    title: `Nye selskaper ${bucketNote}`,
    caption: `${noun(addedInRange, 'nytt selskap', 'nye selskaper')}${closedSuffix} ${spanText(first.date, latest.date)} (vist ${bucketNote}).`,
    unit: 'antall',
    x: axis,
    series: [{ key: 'created', label: 'Nye selskaper', role: 'hoved', values }],
    slices: null,
    total: null,
    dataset: { name: 'drift_selskaper_nye', params: { periode: range, visning: mode } },
  };
}
