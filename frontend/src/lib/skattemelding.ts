/**
 * What /skattemelding/ says, and which step it offers, for one income year.
 *
 * The page is the person's last look before a skattemelding goes to
 * Skatteetaten, so what decides the step it offers lives here and is tested:
 * a «Send inn» shown for a check the books have moved past would file figures
 * nobody looked at (the backend refuses it too, with
 * `skattemelding_changed`, but the page should not offer it), and a finding
 * that says «rett det under Kontoplan» without a link to Kontoplan is a dead
 * end (docs/frontend-conventions.md, «The company's own details live in one
 * place»).
 */

import {
  createVisibilityPollController,
  latestSentFilingToAutoPoll,
  type VisibilityPollController,
} from './async_guards';
import { isZeroDecimal } from './amount';
import { el, show, tableCell as cell } from './dom';
import { sanitizeDownloadFilename } from './faktura/downloads';
import { companyFileSlug, formatDecimalInput, kroner } from './format';
import { t } from './i18n';
import { parseNorwegianAmount } from './number_parse';
import {
  ApiError,
  WrongCompanyError,
  type EnkCheckAnswers,
  type SkattemeldingAvvik,
  type SkattemeldingFiling,
  type SkattemeldingInnsendingstype,
  type SkattemeldingPost,
  type SkattemeldingStatus,
  type SkattemeldingTemporaryDifference,
  type SkattemeldingValidationJob,
  type SkattemeldingYear,
} from './api';

export const INNSENDINGSTYPE_LABELS: Record<SkattemeldingInnsendingstype, string> = {
  ikkeKomplett: 'Næringsdel (fullføres på skatteetaten.no)',
  komplett: 'Komplett skattemelding',
};

export const STATUS_LABELS: Record<SkattemeldingStatus, string> = {
  validert: 'Kontrollert, ikke sendt',
  avvist: 'Avvist i kontrollen',
  sendt: 'Sendt, venter på svar',
  hos_revisor: 'Sendt, venter på revisor',
  mottatt: 'Sendt og mottatt',
  feilet: 'Stoppet underveis',
};

export const STATUS_TONES: Partial<Record<SkattemeldingStatus, 'ok' | 'error'>> = {
  sendt: 'ok',
  hos_revisor: 'ok',
  mottatt: 'ok',
  avvist: 'error',
  feilet: 'error',
};

/** Sent from Myntos: there is an Altinn instance, and Skatteetaten's answer to fetch. */
export function isFiled(status: SkattemeldingStatus): boolean {
  return status === 'sendt' || status === 'hos_revisor' || status === 'mottatt';
}

// Where each finding the review can raise is put right. The message says it in
// words; the page adds the link, because a message cannot carry one
// (setStatus writes text, never markup).
const FIX_LINKS: Record<string, { href: string; label: string }> = {
  aret_er_apent: { href: '/arsavslutning/', label: 'Årsavslutning' },
  balansen_gar_ikke_opp: { href: '/arsavslutning/', label: 'Årsavslutning' },
  konto_uten_post: { href: '/kontoplan/', label: 'Kontoplan' },
  ukjent_post: { href: '/kontoplan/', label: 'Kontoplan' },
  post_ikke_tillatt: { href: '/kontoplan/', label: 'Kontoplan' },
  post_ikke_stottet: { href: '/kontoplan/', label: 'Kontoplan' },
  revisor_ukjent: { href: '/organisasjon/#selskap', label: 'Selskapet' },
  avskrivning_ikke_fort: { href: '/anlegg/', label: 'Anlegg og avskrivning' },
  anlegg_ikke_stottet: { href: '/anlegg/', label: 'Anlegg og avskrivning' },
};

/** The page where a finding is put right, or null when it is only for reading. */
export function fixLink(code: string): { href: string; label: string } | null {
  return FIX_LINKS[code] ?? null;
}

// The næringsspesifikasjon's sections, in the order Skatteetaten's own form
// shows them, with the headings a person reads.
const SECTIONS: [string, string][] = [
  ['salgsinntekt', 'Driftsinntekter'],
  ['annenDriftsinntekt', 'Driftsinntekter'],
  ['varekostnad', 'Driftskostnader'],
  ['loennskostnad', 'Driftskostnader'],
  ['annenDriftskostnad', 'Driftskostnader'],
  ['finansinntekt', 'Finansinntekter'],
  ['finanskostnad', 'Finanskostnader'],
  ['skattekostnad', 'Skattekostnad'],
  ['balanseverdiForAnleggsmiddel', 'Anleggsmidler'],
  ['balanseverdiForOmloepsmiddel', 'Omløpsmidler'],
  ['egenkapital', 'Egenkapital'],
  ['langsiktigGjeld', 'Langsiktig gjeld'],
  ['kortsiktigGjeld', 'Kortsiktig gjeld'],
];

const RESULT_SIDE = new Set(SECTIONS.slice(0, 8).map(([category]) => category));

export interface PostGroup {
  title: string;
  /** On the result side; otherwise the balance. */
  result: boolean;
  posts: SkattemeldingPost[];
}

/** The posts under their section headings, in the form's order; empty sections left out. */
export function postGroups(posts: SkattemeldingPost[]): PostGroup[] {
  const groups: PostGroup[] = [];
  for (const [category, title] of SECTIONS) {
    const found = posts.filter((post) => post.category === category);
    if (found.length === 0) continue;
    const last = groups[groups.length - 1];
    if (last !== undefined && last.title === title) last.posts.push(...found);
    else groups.push({ title, result: RESULT_SIDE.has(category), posts: [...found] });
  }
  return groups;
}

/**
 * True when Skattemelding validation and prior-year fetch can run through
 * Maskinporten systembruker without an ID-porten login (AS with approved
 * `app_skd_formueinntekt-skattemelding-v2` systembruker). ENK always uses
 * personal ID-porten, and final submission always uses personal ID-porten.
 */
export function canValidateWithoutIdPorten(
  year: Pick<SkattemeldingYear, 'er_enk' | 'systembruker_approved'>,
): boolean {
  return year.er_enk !== true && year.systembruker_approved === true;
}

/**
 * What the action area offers for the year.
 *
 * - `not_over`: the year is still running; Skatteetaten has no melding for it.
 * - `blocked`: the review has a feil; the findings say what, with links.
 * - `read_only`: the person may read the books but not file for them.
 * - `not_configured`: this installation cannot check or file at all.
 * - `check`: the form and «Kontroller hos Skatteetaten». When ID-porten is
 *   needed and not yet logged in, pressing the button routes through ID-porten
 *   and resumes on return (lib/errand.ts).
 */
export type NextStep = 'not_over' | 'blocked' | 'read_only' | 'not_configured' | 'check';

export function nextStep(
  year: Pick<
    SkattemeldingYear,
    'is_over' | 'blocked' | 'submission_available' | 'er_enk' | 'systembruker_approved'
  >,
  government: { available: boolean; logged_in: boolean },
  mayWrite: boolean,
): NextStep {
  if (!year.is_over) return 'not_over';
  if (year.blocked) return 'blocked';
  if (!mayWrite) return 'read_only';
  if (!year.submission_available) return 'not_configured';
  if (!government.available && !canValidateWithoutIdPorten(year)) return 'not_configured';
  return 'check';
}

/**
 * Decide whether smart background pre-validation should run for an AS with an
 * approved systembruker, and return the known `ytelser_til_aksjonaerer` answer
 * to send. Never guesses `ytelser_til_aksjonaerer` or dissolved-company answers.
 */
export function autoPreValidateAnswer(
  year: Pick<
    SkattemeldingYear,
    | 'er_enk'
    | 'systembruker_approved'
    | 'submission_available'
    | 'is_over'
    | 'blocked'
    | 'forhaandsfastsetting'
    | 'revisor_unknown'
    | 'filings'
  >,
  mayWrite: boolean,
  selectedYtelser: boolean | null,
): boolean | null {
  if (!mayWrite || !canValidateWithoutIdPorten(year)) return null;
  if (!year.submission_available || !year.is_over || year.blocked) return null;
  if (year.forhaandsfastsetting || year.revisor_unknown) return null;
  if (year.filings.some((item) => isFiled(item.status))) return null;

  const latest = year.filings[0];
  const answer =
    selectedYtelser !== null
      ? selectedYtelser
      : typeof latest?.ytelser_til_aksjonaerer === 'boolean'
        ? latest.ytelser_til_aksjonaerer
        : null;
  if (answer === null) return null;

  // Already checked for the current books with the exact same ytelser answer.
  if (
    latest !== undefined &&
    latest.matches_books === true &&
    latest.ytelser_til_aksjonaerer === answer &&
    (latest.status === 'validert' || latest.status === 'avvist')
  ) {
    return null;
  }
  return answer;
}

/**
 * Returns the latest filed skattemelding to auto-poll for Skatteetaten's answer
 * on page load, or null when polling should not run (never polls `hos_revisor`).
 */
export function skattemeldingAnswerToAutoPoll<T extends Pick<SkattemeldingFiling, 'id' | 'status'>>(
  filings: readonly T[],
  governmentLoggedIn: boolean,
  mayWrite: boolean,
): T | null {
  return latestSentFilingToAutoPoll(filings, governmentLoggedIn, mayWrite);
}

/**
 * The checked filing the review card offers to send, or null.
 *
 * Only the newest, only one Skatteetaten would take, and only while the books
 * still build what was checked: an older check is history, and a check the
 * books have moved past is one to make again.
 */
export function sendable(filings: SkattemeldingFiling[]): SkattemeldingFiling | null {
  const latest = filings[0];
  if (latest === undefined || latest.status !== 'validert' || latest.matches_books !== true) return null;
  return latest;
}

/**
 * Skatteetaten's avvik, split into what it filled in itself and the rest.
 *
 * Myntos never sends a value Skatteetaten derives (sums, the result, a
 * saldo's closing value), so an accepted melding comes back with a dozen
 * `mangler…` avvik that are Skatteetaten saying it computed them. They are
 * expected, and shown as a count; anything else is shown in full.
 */
export function splitAvvik(avvik: SkattemeldingAvvik[]): {
  derived: number;
  other: SkattemeldingAvvik[];
} {
  const other = avvik.filter((item) => !item.type.startsWith('mangler'));
  return { derived: avvik.length - other.length, other };
}

/** The year a visit lands on: the one in the address, else the API's own choice. */
export function yearFromHash(hash: string): number | null {
  const match = /^#(\d{4})$/.exec(hash.trim());
  if (match === null) return null;
  const yr = Number(match[1]);
  return yr >= 1980 && yr <= 2100 ? yr : null;
}

/**
 * The payout to the shareholders as the field shows it: whole kroner, from the
 * decimal string the API suggests, rounded half up as Skatteetaten rounds.
 * Worked on the string, never through a float (CLAUDE.md rule 4).
 */
export function payoutSuggestion(decimal: string | null): string {
  if (decimal === null) return '';
  const trimmed = decimal.trim();
  if (isZeroDecimal(trimmed)) return '0';
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (match === null) return '';
  const [, sign, whole, fraction = ''] = match;
  if (sign === '-') return '';
  const roundUp = Number((fraction + '0').charAt(0)) >= 5;
  if (!roundUp) return String(BigInt(whole ?? '0'));
  return String(BigInt(whole ?? '0') + 1n);
}

/** Format a whole-krone integer in active UI locale without trailing `,00` or `.00`. */
export function formatWholeKronerLabel(amount: number): string {
  return kroner(String(amount)).replace(/[.,]00(?=\s|$)/, '');
}

/** Build a sanitized download filename for a skattemelding filing document. */
export function skattemeldingDocumentFilename(
  company: { id: number; orgnr: string | null | undefined },
  filing: { id: number; year: number },
  type: string,
  storedFilename?: string | null,
): string {
  const safeType = type.replace(/[^A-Za-z0-9_-]+/g, '-') || 'dokument';
  const fallback = `${safeType}-${companyFileSlug(company)}-${filing.year}-${filing.id}.xml`;
  return sanitizeDownloadFilename(storedFilename, fallback);
}

/**
 * What the person typed as the payout, as whole kroner, or null when it is not one.
 *
 * Spaces (also the non-breaking ones a copied amount carries) are ignored, and
 * a trailing «,00» or «.00» is allowed, because that is how an amount is
 * written; anything with øre in it is refused rather than rounded, since the
 * person is stating a figure, not having one guessed.
 */
export function payoutKroner(text: string): number | null {
  const cleaned = text.replace(/[\s  ]/g, '').replace(/[.,]00$/, '');
  if (!/^\d{1,15}$/.test(cleaned)) return null;
  return Number(cleaned);
}

/** The first day the year can be checked: the day after its last day. */
export function checkableFrom(lastDay: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(lastDay.trim());
  if (match === null) return lastDay;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const base = new Date(Date.UTC(year, month - 1, day));
  if (
    Number.isNaN(base.getTime()) ||
    base.getUTCFullYear() !== year ||
    base.getUTCMonth() !== month - 1 ||
    base.getUTCDate() !== day
  ) {
    return lastDay;
  }
  const next = new Date(Date.UTC(year, month - 1, day + 1));
  return next.toISOString().slice(0, 10);
}

/**
 * Parse a 4-digit Norwegian kommunenummer. Returns empty string when omitted
 * (optional field), a 4-digit string when valid, or null when malformed.
 */
export function parseKommunenummer(text: string): string | null {
  const cleaned = text.trim();
  if (cleaned === '') return '';
  return /^\d{4}$/.test(cleaned) ? cleaned : null;
}

/**
 * Parse the owner's percentage share (0 to 100, up to two decimals) without floats.
 * Returns a normalized decimal string ("100" or "50.50") or null when invalid.
 */
export function parseOwnerShare(text: string): string | null {
  const cleaned = text.replace(/[\s\u00a0\u202f%]/g, '').replace(',', '.');
  const match = /^(\d{1,3})(?:\.(\d{1,2}))?$/.exec(cleaned);
  if (match === null) return null;
  const whole = Number(match[1]);
  const frac = match[2] ?? '';
  if (whole > 100 || (whole === 100 && frac !== '' && Number(frac) > 0)) return null;
  return frac === '' ? String(whole) : `${whole}.${frac}`;
}

/** True when a filed ENK return was sent as `ikkeKomplett` and awaits completion on skatteetaten.no. */
export function needsPersonalHandoff(
  filing: Pick<SkattemeldingFiling, 'status' | 'innsendingstype' | 'skatteetaten_portal_url'>,
): boolean {
  return (
    isFiled(filing.status) &&
    filing.innsendingstype === 'ikkeKomplett' &&
    typeof filing.skatteetaten_portal_url === 'string' &&
    filing.skatteetaten_portal_url.length > 0
  );
}

/**
 * Parse a prior-year or temporary-difference decimal input string:
 * blank -> `null`, valid 2-decimal amount -> canonical string (normalizing `-0` to `'0'`),
 * invalid non-empty text -> `undefined`.
 */
export function parseSkattemeldingDecimalInput(raw: string): string | null | undefined {
  if (!raw.trim()) return null;
  const parsed = parseNorwegianAmount(raw, { decimals: 2 });
  if (parsed === null) return undefined;
  return isZeroDecimal(parsed) ? '0' : parsed;
}

/** Pick the nearest existing financial year to jump to when the requested year is missing. */
export function pickJumpYear(
  missingYear: number,
  companyYears: readonly number[],
  currentYear = new Date().getFullYear(),
): number | null {
  const later = companyYears.find((y) => y > missingYear);
  if (later !== undefined) return later;
  const earlier = [...companyYears].reverse().find((y) => y < missingYear);
  if (earlier !== undefined) return earlier;
  if (missingYear < currentYear) return missingYear + 1;
  return null;
}

export function formatSkattemeldingErrorText(message: string): string {
  const trimmed = message.trim();
  return trimmed ? trimmed.charAt(0).toUpperCase() + trimmed.slice(1) : message;
}

/**
 * Strictly validate ENK check parameters restored from `sessionStorage` after ID-porten login.
 * Returns `null` if any required field is missing or malformed.
 */
export function parseResumedEnkErrand(
  data: Record<string, string | number | boolean | null>,
): EnkCheckAnswers | null {
  const naeringstype = typeof data.naeringstype === 'string' ? data.naeringstype.trim() : '';
  if (naeringstype === '') return null;
  const months = Number(data.antall_maaneder ?? 12);
  if (!Number.isInteger(months) || months < 1 || months > 12) return null;
  const share = parseOwnerShare(String(data.andel_innehaver ?? '100'));
  if (share === null) return null;
  const rawKommune = typeof data.kommunenummer === 'string' ? data.kommunenummer : '';
  const kommune = parseKommunenummer(rawKommune);
  if (kommune === null) return null;
  const innsendingstype: SkattemeldingInnsendingstype =
    data.innsendingstype === 'komplett' ? 'komplett' : 'ikkeKomplett';
  const desc = typeof data.naeringsbeskrivelse === 'string' ? data.naeringsbeskrivelse.trim() : '';
  return {
    naeringstype,
    innsendingstype,
    antall_maaneder: months,
    andel_innehaver: share,
    ...(kommune !== '' ? { kommunenummer: kommune } : {}),
    ...(desc !== '' ? { naeringsbeskrivelse: desc } : {}),
    ...(typeof data.revisor === 'boolean' ? { revisor: data.revisor } : {}),
  };
}

export const DEFAULT_ASYNC_VALIDATION_MAX_POLLS = 120;
export const DEFAULT_ASYNC_VALIDATION_MAX_DURATION_MS = 10 * 60_000;

/** Auth, permission, conflict, missing-job, or tenant errors stop async validation polling immediately. */
export function isTerminalSkattemeldingPollError(error: unknown): boolean {
  if (error instanceof WrongCompanyError) return true;
  if (error instanceof ApiError) {
    return error.status === 401 || error.status === 403 || error.status === 404 || error.status === 409;
  }
  return false;
}

export interface AsyncJobPollerHost {
  mayWrite: () => boolean;
  getCompanyId: () => number;
  getActiveYear: () => number | null;
  pollJob: (companyId: number, year: number, jobId: string) => Promise<SkattemeldingValidationJob>;
  onBusyChange: (busy: boolean) => void;
  onRunning: (status: SkattemeldingValidationJob) => void;
  onCompleted: (status: SkattemeldingValidationJob) => Promise<void> | void;
  onFailed: (message: string) => void;
  onError: (error: unknown) => void;
  onStopped: (message: string) => void;
  baseIntervalMs?: number;
  maxPolls?: number;
  maxDurationMs?: number;
  now?: () => number;
}

export interface AsyncJobPoller {
  start(job: Pick<SkattemeldingValidationJob, 'year' | 'job_id'>): void;
  stop(): void;
  triggerNow(): void;
  destroy(): void;
  isActive(): boolean;
}

/**
 * Bounded, visibility-aware poller for large (>10 MB) asynchronous Skatteetaten
 * validation jobs. Pauses on hidden tabs, stops on terminal errors or year
 * switches, and enforces poll-count and wall-clock caps so a stuck job can
 * never keep Neon awake indefinitely.
 */
export function createSkattemeldingAsyncJobPoller(host: AsyncJobPollerHost): AsyncJobPoller {
  const maxPolls = host.maxPolls ?? DEFAULT_ASYNC_VALIDATION_MAX_POLLS;
  const maxDurationMs = host.maxDurationMs ?? DEFAULT_ASYNC_VALIDATION_MAX_DURATION_MS;
  const now = host.now ?? (() => Date.now());

  let activeJob: { year: number; jobId: string } | null = null;
  let pollCount = 0;
  let startedAt = 0;
  let pollSeq = 0;
  let controller!: VisibilityPollController;

  const isSameActiveJob = (jobYear: number, jobId: string): boolean =>
    activeJob !== null &&
    activeJob.year === jobYear &&
    activeJob.jobId === jobId &&
    host.getActiveYear() === jobYear;

  const stop = (): void => {
    pollSeq += 1;
    activeJob = null;
    pollCount = 0;
    startedAt = 0;
    controller.stop();
    host.onBusyChange(false);
  };

  controller = createVisibilityPollController({
    baseIntervalMs: host.baseIntervalMs ?? 3000,
    maxIntervalMs: 30_000,
    maxConsecutiveErrors: 5,
    hasWork: () => activeJob !== null,
    poll: async () => {
      if (activeJob === null || !host.mayWrite()) {
        stop();
        return;
      }
      const { year: jobYear, jobId } = activeJob;
      if (host.getActiveYear() !== jobYear) {
        stop();
        return;
      }
      if (pollCount >= maxPolls || now() - startedAt >= maxDurationMs) {
        controller.stop();
        host.onStopped(
          t(
            'Kontrollen hos Skatteetaten tar lengre tid enn vanlig. Trykk «Sjekk status nå» eller last siden på nytt om litt.',
            'Validation at Skatteetaten is taking longer than usual. Click "Check status now" or reload the page shortly.',
          ),
        );
        return;
      }
      pollCount += 1;
      const mySeq = ++pollSeq;
      host.onBusyChange(true);
      try {
        const status = await host.pollJob(host.getCompanyId(), jobYear, jobId);
        if (mySeq !== pollSeq || !isSameActiveJob(jobYear, jobId)) return;
        if (status.status === 'completed') {
          stop();
          await host.onCompleted(status);
          return;
        }
        if (status.status === 'failed') {
          stop();
          host.onFailed(
            status.error ??
              t(
                'Asynkron kontroll hos Skatteetaten feilet.',
                'Asynchronous validation at Skatteetaten failed.',
              ),
          );
          return;
        }
        host.onRunning(status);
      } catch (error: unknown) {
        if (mySeq !== pollSeq || !isSameActiveJob(jobYear, jobId)) return;
        host.onError(error);
        if (isTerminalSkattemeldingPollError(error)) {
          stop();
          return;
        }
        throw error;
      } finally {
        if (mySeq === pollSeq) host.onBusyChange(false);
      }
    },
    onStopped: () => {
      host.onStopped(
        t(
          'Automatisk statussjekk stoppet etter gjentatte feil. Trykk «Sjekk status nå» for å prøve igjen.',
          'Automatic status checks paused after repeated errors. Click "Check status now" to retry.',
        ),
      );
    },
  });

  return {
    start(job) {
      pollSeq += 1;
      activeJob = { year: job.year, jobId: job.job_id };
      pollCount = 0;
      startedAt = now();
      controller.schedule();
    },
    stop,
    triggerNow() {
      if (activeJob === null) return;
      pollSeq += 1;
      pollCount = 0;
      startedAt = now();
      controller.triggerNow();
    },
    destroy() {
      pollSeq += 1;
      activeJob = null;
      pollCount = 0;
      startedAt = 0;
      controller.destroy();
      host.onBusyChange(false);
    },
    isActive() {
      return activeJob !== null;
    },
  };
}

export function renderSkattemeldingDefinitionList(
  target: HTMLElement,
  rows: readonly [string, string, boolean?][],
): void {
  target.replaceChildren(
    ...rows.flatMap(([label, value, grand]) => {
      const dt = document.createElement('dt');
      dt.textContent = label;
      const dd = document.createElement('dd');
      dd.textContent = value;
      if (grand) dd.className = 'grand';
      return [dt, dd];
    }),
  );
}

export function renderSkattemeldingPosts(current: SkattemeldingYear): void {
  const body = el<HTMLTableSectionElement>('#posts');
  body.replaceChildren();
  let side: boolean | null = null;
  for (const group of postGroups(current.posts)) {
    if (group.result !== side) {
      side = group.result;
      const row = document.createElement('tr');
      row.className = 'group side';
      const th = document.createElement('th');
      th.colSpan = 3;
      th.textContent = group.result
        ? t('Resultatregnskap', 'Income statement')
        : t('Balanse', 'Balance sheet');
      row.append(th);
      body.append(row);
    }
    const heading = document.createElement('tr');
    heading.className = 'group';
    const th = document.createElement('th');
    th.colSpan = 3;
    th.textContent = group.title;
    heading.append(th);
    body.append(heading);
    for (const post of group.posts) {
      const tr = document.createElement('tr');
      const name = cell(post.name);
      if (post.subtracted) {
        const note = document.createElement('span');
        note.className = 'muted';
        note.textContent = t(' (trekkes fra)', ' (deducted)');
        name.append(note);
      }
      const accounts = document.createElement('span');
      accounts.className = 'accounts';
      accounts.textContent = `${
        post.accounts.length === 1 ? t('Konto', 'Account') : t('Kontoer', 'Accounts')
      } ${post.accounts.join(', ')}`;
      name.append(accounts);
      tr.append(cell(post.code), name, cell(kroner(post.amount), 'num'));
      body.append(tr);
    }
  }
  show(el('#posts-empty'), current.posts.length === 0);

  el<HTMLTableSectionElement>('#saldi').replaceChildren(
    ...current.saldi.map((saldo) => {
      const tr = document.createElement('tr');
      tr.append(
        cell(saldo.label),
        cell(kroner(saldo.basis), 'num'),
        cell(kroner(saldo.depreciation), 'num'),
        cell(`${formatDecimalInput(saldo.rate_percent)} %`, 'num'),
        cell(kroner(saldo.closing), 'num'),
      );
      return tr;
    }),
  );
  show(el('#saldi-block'), current.saldi.length > 0);

  const linear = current.linear_assets ?? [];
  el<HTMLTableSectionElement>('#linear-assets').replaceChildren(
    ...linear.map((asset) => {
      const tr = document.createElement('tr');
      tr.append(
        cell(asset.label),
        cell(kroner(asset.cost), 'num'),
        cell(kroner(asset.basis), 'num'),
        cell(kroner(asset.depreciation), 'num'),
        cell(kroner(asset.closing), 'num'),
      );
      return tr;
    }),
  );
  show(el('#linear-assets-block'), linear.length > 0);

  const nonDep = current.non_depreciable_assets ?? [];
  el<HTMLTableSectionElement>('#non-depreciable-assets').replaceChildren(
    ...nonDep.map((asset) => {
      const tr = document.createElement('tr');
      tr.append(
        cell(asset.label),
        cell(kroner(asset.opening), 'num'),
        cell(kroner(asset.additions), 'num'),
        cell(kroner(asset.closing), 'num'),
      );
      return tr;
    }),
  );
  show(el('#non-depreciable-block'), nonDep.length > 0);

  const rows: [string, string][] = [
    [t('Inngående egenkapital', 'Opening equity'), kroner(current.equity_opening)],
  ];
  for (const change of current.equity_changes) {
    rows.push([change.name, `${change.adds ? '+' : '−'} ${kroner(change.amount)}`]);
  }
  rows.push([t('Utgående egenkapital', 'Closing equity'), kroner(current.equity_closing)]);
  renderSkattemeldingDefinitionList(el('#equity'), rows);
}

export function appendSkattemeldingTempDiffRow(
  current: SkattemeldingYear,
  writable: boolean,
  item?: Partial<SkattemeldingTemporaryDifference>,
): void {
  const tbody = el<HTMLTableSectionElement>('#temp-diffs-rows');
  const options = current.midlertidig_forskjellstyper ?? [];
  const tr = document.createElement('tr');

  const typeTd = document.createElement('td');
  const sel = document.createElement('select');
  sel.className = 'td-type';
  sel.setAttribute('aria-label', t('Forskjellstype', 'Difference type'));
  sel.disabled = !writable;
  for (const opt of options) {
    const o = document.createElement('option');
    o.value = opt.code;
    o.textContent = opt.name;
    sel.append(o);
  }
  if (item?.type) sel.value = item.type;
  typeTd.append(sel);
  tr.append(typeTd);

  const fields: [string, string | null | undefined, string][] = [
    ['regnskapsmessig_forrige', item?.regnskapsmessig_forrige, t('Regnskapsmessig fjorår', 'Accounting prior year')],
    ['skattemessig_forrige', item?.skattemessig_forrige, t('Skattemessig fjorår', 'Tax prior year')],
    ['regnskapsmessig', item?.regnskapsmessig, t('Regnskapsmessig i år', 'Accounting current year')],
    ['skattemessig', item?.skattemessig, t('Skattemessig i år', 'Tax current year')],
  ];
  for (const [name, val, ariaLabel] of fields) {
    const td = document.createElement('td');
    td.className = 'num';
    const inp = document.createElement('input');
    inp.type = 'text';
    inp.inputMode = 'decimal';
    inp.className = 'td-num';
    inp.dataset.field = name;
    inp.setAttribute('aria-label', ariaLabel);
    inp.disabled = !writable;
    inp.value = val !== null && val !== undefined ? formatDecimalInput(val) : '';
    td.append(inp);
    tr.append(td);
  }

  tr.append(cell(item?.endring !== undefined ? kroner(item.endring) : '0,00', 'num'));

  const actTd = document.createElement('td');
  if (writable) {
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'btn btn-ghost btn-small';
    rm.textContent = t('Fjern', 'Remove');
    rm.addEventListener('click', () => {
      tr.remove();
      const hasRows = tbody.children.length > 0;
      show(el('#temp-diffs-table-wrap'), hasRows);
      show(el('#temp-diffs-empty'), !hasRows);
    });
    actTd.append(rm);
  }
  tr.append(actTd);
  tbody.append(tr);
  show(el('#temp-diffs-table-wrap'), true);
  show(el('#temp-diffs-empty'), false);
}
