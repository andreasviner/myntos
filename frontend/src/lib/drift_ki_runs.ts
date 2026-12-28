/**
 * What `/drift/` says about one background KI run (Analyse, KI-revisor and
 * document reading): labels, times and the words for its trail. The page part
 * is `drift_ki_runs_controller.ts`.
 *
 * Outcomes, error codes and facts are shown as the codes they are, because
 * that is what the operator searches the code and the docs for.
 */
import type { OperatorKiRun, OperatorKiRunLine } from './api';
import { formatCount } from './drift_facts';
import { t } from './i18n';

/** The largest id the database can hold. */
const MAX_NUMBER = 2_147_483_647;

/** The number a customer reads out: «42», «nummer 42», «#42» or «myntos#42». */
export function kiRunNumber(raw: string): number | null {
  const found = /^(?:\D*\D)?(\d{1,10})$/.exec(raw.replace(/\s+/g, ''));
  const number = found === null ? 0 : Number(found[1]);
  return number > 0 && number <= MAX_NUMBER ? number : null;
}

export function kiRunKind(kind: string): string {
  switch (kind) {
    case 'merking':
      return t('Merking', 'Tagging');
    case 'dyp':
      return t('Dyp analyse', 'Deep analysis');
    case 'revisor':
      return t('KI-revisor', 'AI auditor');
    case 'rydding':
      return t('Rydding', 'Clean-up');
    case 'lesing':
      return t('Dokumentlesing', 'Document reading');
    default:
      return kind;
  }
}

export function kiRunStatus(status: string): string {
  switch (status) {
    case 'queued':
      return t('I kø', 'Queued');
    case 'running':
      return t('Kjører', 'Running');
    case 'done':
      return t('Ferdig', 'Done');
    case 'failed':
      return t('Feilet', 'Failed');
    case 'cancelled':
      return t('Avbrutt', 'Cancelled');
    default:
      return status;
  }
}

/** What a line of the trail is about, with the attachment or report it names. */
export function kiRunEvent(event: string, ref: number | null): string {
  const names: Record<string, string> = {
    started: t('Startet', 'Started'),
    asked: t('Spurte KI', 'Asked AI'),
    document: t('Dokument', 'Document'),
    vouchers: t('Bilag', 'Vouchers'),
    report: t('Rapport', 'Report'),
    ended: t('Avsluttet', 'Ended'),
  };
  const name = names[event] ?? event;
  return ref === null ? name : `${name} ${ref}`;
}

/** News and not trouble. The same list as `operator/runs.py` in myntos-ki. */
const FINE = ['ok', 'again', 'reused', 'cancelled'];

export function kiRunLineIsProblem(line: Pick<OperatorKiRunLine, 'event' | 'outcome'>): boolean {
  if (FINE.includes(line.outcome)) return false;
  return !(line.event === 'ended' && line.outcome === 'done');
}

const CLOCK = new Intl.DateTimeFormat('nb-NO', { dateStyle: 'short', timeStyle: 'medium' });

/** An instant to the second, in the browser's own time. */
export function kiRunClock(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : CLOCK.format(parsed);
}

/** `0,8 s`, `42 s`, `3 min 5 s` or `2 t 10 min`. */
export function kiRunSpan(seconds: number | null): string {
  if (seconds === null) return '';
  if (seconds < 10) {
    const short = seconds.toFixed(1);
    return `${t(short.replace('.', ','), short)} s`;
  }
  const whole = Math.round(seconds);
  if (whole < 60) return `${whole} s`;
  if (whole < 3600) return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  const hours = Math.floor(whole / 3600);
  return `${hours} ${t('t', 'h')} ${Math.floor((whole % 3600) / 60)} min`;
}

export function kiRunMillis(ms: number | null): string {
  return ms === null ? '' : kiRunSpan(ms / 1000);
}

function factText(value: unknown): string {
  if (Array.isArray(value)) return value.map(factText).join(', ');
  if (value !== null && typeof value === 'object') {
    return Object.entries(value)
      .map(([name, one]) => `${name}: ${factText(one)}`)
      .join(', ');
  }
  return String(value);
}

/** The facts of a line as `model=loynd-lite`, without those that hold nothing. */
export function kiRunFacts(facts: Record<string, unknown>): string {
  return Object.entries(facts)
    .filter(([, value]) => value !== null && value !== undefined && factText(value) !== '')
    .map(([name, value]) => `${name}=${factText(value)}`)
    .join(' · ');
}

/** How far it got, how long it took and how much went wrong, in one line. */
export function kiRunSummary(run: OperatorKiRun): string {
  const parts = [
    t(
      `${formatCount(run.done)} av ${formatCount(run.total)} gjort`,
      `${formatCount(run.done)} of ${formatCount(run.total)} done`,
    ),
  ];
  if (run.waited_seconds > 0) {
    const waited = kiRunSpan(run.waited_seconds);
    parts.push(t(`ventet på tur i ${waited}`, `waited its turn for ${waited}`));
  }
  if (run.worked_seconds > 0) {
    const worked = kiRunSpan(run.worked_seconds);
    parts.push(t(`modellen brukte ${worked}`, `the model took ${worked}`));
  }
  if (run.problem_lines > 0) {
    parts.push(
      t(
        `${formatCount(run.problem_lines)} av ${formatCount(run.lines)} linjer med problem`,
        `${formatCount(run.problem_lines)} of ${formatCount(run.lines)} lines with a problem`,
      ),
    );
  }
  return parts.join(' · ');
}
