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

import type {
  SkattemeldingAvvik,
  SkattemeldingFiling,
  SkattemeldingInnsendingstype,
  SkattemeldingPost,
  SkattemeldingStatus,
  SkattemeldingYear,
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
  if (!mayWrite || !governmentLoggedIn) return null;
  const latest = filings[0];
  if (latest === undefined || latest.status !== 'sendt') return null;
  return latest;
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
  const match = /^#(\d{4})$/.exec(hash);
  return match === null ? null : Number(match[1]);
}

/**
 * The payout to the shareholders as the field shows it: whole kroner, from the
 * decimal string the API suggests, rounded half up as Skatteetaten rounds.
 * Worked on the string, never through a float (CLAUDE.md rule 4).
 */
export function payoutSuggestion(decimal: string | null): string {
  if (decimal === null) return '';
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(decimal.trim());
  if (match === null) return '';
  const [, sign, whole, fraction = ''] = match;
  if (sign === '-') return '';
  const roundUp = Number((fraction + '0').charAt(0)) >= 5;
  if (!roundUp) return String(BigInt(whole ?? '0'));
  return String(BigInt(whole ?? '0') + 1n);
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
  const [year, month, day] = lastDay.split('-').map(Number);
  if (year === undefined || month === undefined || day === undefined) return lastDay;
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
