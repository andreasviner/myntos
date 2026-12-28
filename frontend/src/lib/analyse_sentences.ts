/**
 * An answer in one sentence, and what has to be said beside it.
 *
 * Fixed templates over the backend's figures, in both languages; no model
 * writes any of it. A figure that may lack something says so itself («Så langt
 * finner vi …»), because a sentence is what people quote on.
 */

import type { AnalysisAnswer, AnalysisHit, AnalysisHours, AnalysisSide, AnalysisUnderstood } from './api';
import { amountSize, amountText, countText, isNegative, isZero, percentChange, percentText } from './analyse_figures';
import { periodPhrase, yearBeforePhrase } from './analyse_period';
import { formatDecimalDisplay } from './format';
import { t } from './i18n';

/** More names than this in one sentence stop being a sentence. */
const MAX_NAMES = 3;

function listed(names: string[], joiner: 'and' | 'or'): string {
  const shown = names.slice(0, MAX_NAMES);
  const more = names.length - shown.length;
  const word = joiner === 'and' ? t('og', 'and') : t('eller', 'or');
  if (more > 0) return `${shown.join(', ')} ${word} ${t(`${more} til`, `${more} more`)}`;
  const last = shown.pop() ?? '';
  return shown.length === 0 ? last : `${shown.join(', ')} ${word} ${last}`;
}

/** «Papir» in the middle of a sentence is «papir», but «IT-utstyr» keeps its capitals. */
function inSentence(name: string): string {
  return /^[A-ZÆØÅ][a-zæøå]/.test(name) ? name.charAt(0).toLowerCase() + name.slice(1) : name;
}

function withoutNumber(account: string): string {
  return account.replace(/^\d{4}\s+/, '');
}

interface Subject {
  /** «papir eller a4», «strøm»: the words and topics, or the category or account. */
  what: string | null;
  /** Whether `what` is words, which are found on the vouchers, or a name in the books. */
  byWords: boolean;
  who: string | null;
  project: string | null;
  /** «Avdeling: Bergen», and the category or account when words are asked for too. */
  within: string | null;
}

function subjectOf(said: AnalysisUnderstood): Subject {
  const words = [...said.temaer.map((topic) => inSentence(topic.navn)), ...said.ord];
  const named = [
    ...said.kategorier.map((one) => inSentence(one.label)),
    ...said.kontoer.map((one) => inSentence(withoutNumber(one.label))),
  ];
  const who = said.motparter.length > 0 ? said.motparter.map((one) => one.label) : [said.motpart_navn ?? ''];
  const what = words.length > 0 ? words : named;
  const within = [...said.dimensjoner.map((one) => one.label), ...(words.length > 0 ? named : [])];
  return {
    what: what.length > 0 ? listed(what, 'or') : null,
    byWords: words.length > 0,
    who: who[0] === '' ? null : listed(who, 'and'),
    project: said.prosjekter.length > 0 ? listed(said.prosjekter.map((one) => one.label), 'and') : null,
    within: within.length > 0 ? listed(within, 'or') : null,
  };
}

/** The side an answer is about: the one asked for, or the only one with money on it. Null for both. */
export function sideOf(answer: Pick<AnalysisAnswer, 'forstatt' | 'nokkeltall'>): AnalysisSide | null {
  if (answer.forstatt.side !== null) return answer.forstatt.side;
  const { inntekter, kostnader } = answer.nokkeltall;
  if (isZero(inntekter) && !isZero(kostnader)) return 'kostnader';
  if (isZero(kostnader) && !isZero(inntekter)) return 'inntekter';
  return null;
}

/** Whether vouchers were left out because nobody has read their document. */
export function mayLack(answer: Pick<AnalysisAnswer, 'dekning'>): boolean {
  return (answer.dekning?.ikke_lest.bilag ?? 0) > 0;
}

function acrossVouchers(count: number): string {
  if (count === 1) return t('på ett bilag', 'on one voucher');
  return t(`fordelt på ${countText(count)} bilag`, `across ${countText(count)} vouchers`);
}

/** Where a sentence says the project and department: « på prosjektet Hytta (Avdeling: Bergen)». */
function place(subject: Subject): string {
  const project =
    subject.project === null ? '' : t(` på prosjektet ${subject.project}`, ` on the project ${subject.project}`);
  return `${project}${subject.within === null ? '' : ` (${subject.within})`}`;
}

/** Every filter named, for the sentence about finding nothing: «papir fra Staples på prosjektet Hytta». */
function everything(subject: Subject, side: AnalysisSide | null): string {
  const what =
    subject.what ??
    (side === 'inntekter' ? t('inntekter', 'revenue') : side === 'kostnader' ? t('kostnader', 'expenses') : t('noe', 'anything'));
  const who =
    subject.who === null
      ? ''
      : side === 'inntekter'
        ? t(` til ${subject.who}`, ` to ${subject.who}`)
        : t(` fra ${subject.who}`, ` from ${subject.who}`);
  return `${what}${who}${place(subject)}`;
}

/** The answer, in one sentence (two when both income and costs are in it). */
export function answerSentence(answer: AnalysisAnswer, today: string): string {
  const subject = subjectOf(answer.forstatt);
  const when = periodPhrase(answer.periode.fra, answer.periode.til, today);
  if (answer.antall_treff === 0) {
    const nothing = everything(subject, answer.forstatt.side);
    return mayLack(answer)
      ? t(`Vi har ikke funnet ${nothing} ${when} ennå.`, `We have not found ${nothing} ${when} yet.`)
      : t(`Vi fant ikke ${nothing} ${when}.`, `We did not find ${nothing} ${when}.`);
  }
  const across = acrossVouchers(answer.antall_bilag);
  const side = sideOf(answer);
  if (side === null) return bothSides(answer, subject, when, across);

  const amount = amountText(answer.nokkeltall[side]);
  const at = place(subject);
  if (side === 'inntekter') return incomeSentence(answer, subject, amount, `${at} ${when}, ${across}.`);

  const from = subject.who === null ? '' : t(` fra ${subject.who}`, ` from ${subject.who}`);
  const rest = `${from}${at} ${when}, ${across}.`;
  if (subject.what === null) {
    const spentAt = subject.who === null ? '' : t(` hos ${subject.who}`, ` with ${subject.who}`);
    return t(`Dere brukte ${amount}${spentAt}${at} ${when}, ${across}.`, `You spent ${amount}${spentAt}${at} ${when}, ${across}.`);
  }
  if (mayLack(answer)) {
    return t(`Så langt finner vi ${amount} til ${subject.what}${rest}`, `So far we find ${amount} spent on ${subject.what}${rest}`);
  }
  // «Kjøpte» only when goods with that name are on the documents: nobody buys «husleie» or «reise».
  return subject.byWords && answer.treff.length > 0 && answer.treff.every((hit) => hit.treff === 'varelinje')
    ? t(`Dere kjøpte ${subject.what} for ${amount}${rest}`, `You bought ${subject.what} for ${amount}${rest}`)
    : t(`Dere brukte ${amount} på ${subject.what}${rest}`, `You spent ${amount} on ${subject.what}${rest}`);
}

function incomeSentence(answer: AnalysisAnswer, subject: Subject, amount: string, end: string): string {
  if (subject.what !== null && subject.byWords) {
    const to = subject.who === null ? '' : t(` til ${subject.who}`, ` to ${subject.who}`);
    return mayLack(answer)
      ? t(`Så langt finner vi ${subject.what} solgt for ${amount}${to}${end}`, `So far we find ${subject.what} sold for ${amount}${to}${end}`)
      : t(`Dere solgte ${subject.what} for ${amount}${to}${end}`, `You sold ${subject.what} for ${amount}${to}${end}`);
  }
  const what = subject.what === null ? '' : t(` på ${subject.what}`, ` on ${subject.what}`);
  const who = subject.who === null ? '' : t(` fra ${subject.who}`, ` from ${subject.who}`);
  return t(`Dere hadde ${amount} i inntekter${what}${who}${end}`, `You had ${amount} in revenue${what}${who}${end}`);
}

function bothSides(answer: AnalysisAnswer, subject: Subject, when: string, across: string): string {
  const { inntekter, kostnader, resultat } = answer.nokkeltall;
  const named =
    subject.project !== null
      ? t(`Prosjektet ${subject.project}`, `The project ${subject.project}`)
      : (subject.who ?? (subject.what !== null ? `«${subject.what}»` : t('Regnskapet', 'The books')));
  const figures = t(
    `${named} hadde ${amountText(inntekter)} i inntekter og ${amountText(kostnader)} i kostnader ${when}, ${across}.`,
    `${named} had ${amountText(inntekter)} in revenue and ${amountText(kostnader)} in expenses ${when}, ${across}.`,
  );
  if (isZero(resultat)) return `${figures} ${t('Det går akkurat opp.', 'That breaks even.')}`;
  return isNegative(resultat)
    ? `${figures} ${t(`Det er ${amountSize(resultat)} i minus.`, `That is ${amountSize(resultat)} in the red.`)}`
    : `${figures} ${t(`Det er ${amountSize(resultat)} i pluss.`, `That is ${amountSize(resultat)} to the good.`)}`;
}

/** «Året før var det 3 900 kr. Det er 8 % mer nå.», or null when there is nothing to compare with. */
export function yearBeforeSentence(answer: AnalysisAnswer, today: string): string | null {
  const side = sideOf(answer);
  const before = answer.nokkeltall.forrige;
  if (side === null || before === null || answer.antall_treff === 0) return null;
  const start = yearBeforePhrase(answer.periode.fra, answer.periode.til, today);
  if (isZero(before[side])) return t(`${start} var det ingenting.`, `${start} there was nothing.`);
  const was = t(`${start} var det ${amountText(before[side])}.`, `${start} it was ${amountText(before[side])}.`);
  const percent = percentChange(answer.nokkeltall[side], before[side]);
  if (percent === null) return was;
  if (percent === 0n) return `${was} ${t('Det er omtrent det samme.', 'That is about the same.')}`;
  const size = percentText(percent);
  return `${was} ${percent > 0n ? t(`Det er ${size} mer nå.`, `It is ${size} more now.`) : t(`Det er ${size} mindre nå.`, `It is ${size} less now.`)}`;
}

// --- What the figure may lack ---------------------------------------------------------

export interface Caveat {
  kind: 'ikke_lest' | 'usikkert' | 'nevner_motpart';
  text: string;
}

function vouchers(count: number): string {
  return count === 1 ? t('1 bilag', '1 voucher') : t(`${countText(count)} bilag`, `${countText(count)} vouchers`);
}

/** What a person must know before trusting the figure, the most important first. */
export function caveatsOf(answer: AnalysisAnswer): Caveat[] {
  const found: Caveat[] = [];
  const unread = answer.dekning?.ikke_lest.bilag ?? 0;
  if (unread > 0) {
    const who = vouchers(unread);
    const reading = (answer.ki?.dokumenter ?? null) !== null;
    const text = reading
      ? t(`KI leser ${who} nå, så tallet kan bli høyere.`, `AI is reading ${who} now, so the figure may go up.`)
      : answer.ki === null
        ? t(
            `Dokumentet på ${who} er ikke lest, siden KI er av. Tallet kan derfor være for lavt.`,
            `The document on ${who} has not been read, since AI is off. The figure may therefore be too low.`,
          )
        : t(`${who} er ikke lest ennå, så tallet kan bli høyere.`, `${who} not read yet, so the figure may go up.`);
    found.push({ kind: 'ikke_lest', text });
  }
  if (answer.usikkert.bilag > 0) {
    const amount = amountText(answer.usikkert.belop);
    found.push({
      kind: 'usikkert',
      text: t(
        `${amount} av dette er vi ikke helt sikre på. Linjene er merket under.`,
        `We are not quite sure about ${amount} of this. The lines are marked below.`,
      ),
    });
  }
  if (answer.nevner_motpart.bilag > 0) {
    const name =
      answer.forstatt.motparter.map((one) => one.label).join(', ') || (answer.forstatt.motpart_navn ?? '');
    const amount = amountText(answer.nevner_motpart.belop);
    found.push({
      kind: 'nevner_motpart',
      text: t(
        `${vouchers(answer.nevner_motpart.bilag)} til (${amount}) nevner ${name} i teksten eller på dokumentet, men er ført på en annen eller uten navn. De er ikke regnet med.`,
        `${vouchers(answer.nevner_motpart.bilag)} more (${amount}) mention ${name} in the text or on the document, but were posted on someone else or without a name. They are not counted.`,
      ),
    });
  }
  return found;
}

/**
 * Hours on the project, beside the figures and never in them: pay is already
 * booked as pay, so adding what the hours cost would count it twice.
 */
export function hoursSentence(hours: AnalysisHours | null | undefined): string | null {
  if (hours === null || hours === undefined || isZero(hours.timer)) return null;
  const total = formatDecimalDisplay(hours.timer);
  const billable = isZero(hours.fakturerbare)
    ? ''
    : t(`, ${formatDecimalDisplay(hours.fakturerbare)} av dem fakturerbare`, `, ${formatDecimalDisplay(hours.fakturerbare)} of them billable`);
  const logged = t(`I tillegg er det ført ${total} timer på prosjektet${billable}.`, `In addition, ${total} hours are logged on the project${billable}.`);
  if (hours.intern_kostnad === null) return `${logged} ${t('Timene er ikke med i tallene over.', 'The hours are not part of the figures above.')}`;
  const cost = amountText(hours.intern_kostnad);
  return `${logged} ${t(
    `De har kostet ${cost} internt, som ikke er med i tallene over.`,
    `They cost ${cost} internally, which is not part of the figures above.`,
  )}`;
}

// --- Why a line counted --------------------------------------------------------------

export function whyText(hit: Pick<AnalysisHit, 'treff' | 'kilde' | 'kontonavn' | 'kategori'>): string | null {
  switch (hit.treff) {
    case 'filter':
      return null;
    case 'konto':
      return t(`Ført på ${hit.kontonavn}`, `Posted to ${hit.kontonavn}`);
    case 'kategori':
      return t(`Gjelder ${hit.kategori ?? ''}`.trim(), `Is about ${hit.kategori ?? ''}`.trim());
    case 'bilagstekst':
      return t('Står i teksten på bilaget', "Is in the voucher's text");
    case 'dokumenttekst':
      return t('Nevnt i dokumentet', 'Mentioned in the document');
    case 'varelinje':
      if (hit.kilde === 'faktura') return t('Linje på fakturaen dere sendte', 'Line on the invoice you sent');
      return hit.kilde === 'ehf'
        ? t('Linje på e-fakturaen', 'Line on the e-invoice')
        : t('Linje KI leste på dokumentet', 'Line AI read on the document');
  }
}

/** Whether the line rests on a reading nobody is sure of. */
export function isUnsure(hit: Pick<AnalysisHit, 'sikkerhet'>): boolean {
  return hit.sikkerhet === 'usikker' || hit.sikkerhet === 'trenger_menneske';
}
