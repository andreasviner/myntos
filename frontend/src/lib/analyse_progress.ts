/**
 * How far a piece of KI's background work has come, in words. The server
 * counts and says what is being done; this adds the time, the place among the
 * parts, and why it stands still when it does.
 */

import type { AnalysisProgress, AnalysisRun, KiLevel } from './api';
import { countText } from './analyse_figures';
import { t } from './i18n';
import { KI_LEVEL_NAMES } from './kiinput';

export type RunProgress = Pick<AnalysisRun, 'step' | 'teller' | 'framdrift'>;

/** What is shown, also for the moments before the server has said anything. */
export interface Shown extends Omit<AnalysisProgress, 'prosent'> {
  /** Null when nothing is counted yet. */
  prosent: number | null;
}

export function shown(run: RunProgress | null): Shown {
  if (run?.framdrift) return run.framdrift;
  return {
    prosent: null,
    na: run?.step ?? t('Gjør klart', 'Getting ready'),
    deler: [],
    igjen_sekunder: null,
    venter: null,
  };
}

const MINUTE = 60;

/** «3 minutter», rounder the longer it is. */
function duration(seconds: number): string {
  const minutes = seconds / MINUTE;
  if (minutes < 55) {
    const rounded = Math.max(1, minutes < 10 ? Math.round(minutes) : Math.round(minutes / 5) * 5);
    return rounded === 1 ? t('et minutt', 'a minute') : t(`${rounded} minutter`, `${rounded} minutes`);
  }
  const hours = Math.round(minutes / 60);
  return hours === 1 ? t('en time', 'an hour') : t(`${countText(hours)} timer`, `${countText(hours)} hours`);
}

/** «omtrent 12 minutter igjen». */
export function timeLeftText(seconds: number): string {
  if (seconds < 0.75 * MINUTE) return t('under et minutt igjen', 'less than a minute left');
  return t(`omtrent ${duration(seconds)} igjen`, `about ${duration(seconds)} left`);
}

/** «har ventet i 40 sekunder». */
export function waitedText(seconds: number): string {
  if (seconds < MINUTE) {
    const rounded = Math.max(5, Math.floor(seconds / 5) * 5);
    return t(`har ventet i ${rounded} sekunder`, `has waited for ${rounded} seconds`);
  }
  return t(`har ventet i ${duration(seconds)}`, `has waited for ${duration(seconds)}`);
}

/** «Del 3 av 4, omtrent 2 minutter igjen», or how long it has waited while it waits. */
export function placeText({ deler, igjen_sekunder, venter }: Shown): string {
  const at = deler.findIndex((part) => part.status === 'na') + 1;
  const said = [
    deler.length > 1 && at > 0 ? t(`del ${at} av ${deler.length}`, `part ${at} of ${deler.length}`) : null,
    venter !== null ? waitedText(venter.sekunder) : igjen_sekunder !== null ? timeLeftText(igjen_sekunder) : null,
  ]
    .filter((text) => text !== null)
    .join(', ');
  return said.charAt(0).toUpperCase() + said.slice(1);
}

/**
 * Why it stands still, and that it goes on without anybody doing anything.
 * «Lite» is one machine shared by everybody, and the only level with a queue.
 * What is ahead may be this company's own, so «others» would be a guess.
 * `instead` names the levels somebody can choose rather than wait.
 */
export function waitingText(
  { grunn, foran }: Pick<NonNullable<AnalysisProgress['venter']>, 'grunn' | 'foran'>,
  instead: string | null = null,
): string {
  const why =
    grunn === 'i_bruk'
      ? t('Lite er gratis og deles av alle, og er i bruk akkurat nå.', 'Lite is free and shared by everyone, and is in use right now.')
      : foran === null || foran < 1
        ? t('Lite er gratis og deles av alle, så jobbene tas etter tur.', 'Lite is free and shared by everyone, so jobs are taken in turn.')
        : foran === 1
          ? t('Lite er gratis og deles av alle. En jobb er foran i køen.', 'Lite is free and shared by everyone. One job is ahead in the queue.')
          : t(
              `Lite er gratis og deles av alle. ${countText(foran)} jobber er foran i køen.`,
              `Lite is free and shared by everyone. ${countText(foran)} jobs are ahead in the queue.`,
            );
  const next =
    instead === null
      ? t('Vi fortsetter av oss selv, også om du lukker siden.', 'We continue by ourselves, even if you close the page.')
      : t(
          `Vi fortsetter av oss selv, eller du kan avbryte og velge ${instead}.`,
          `We continue by ourselves, or you can cancel and choose ${instead}.`,
        );
  return `${why} ${next}`;
}

/** «Medium, Smart eller Ultra», or null without another level to pick. */
export function levelNames(levels: readonly KiLevel[]): string | null {
  const [first, ...rest] = levels.map((level) => KI_LEVEL_NAMES[level]);
  if (first === undefined) return null;
  const last = rest.at(-1);
  return last === undefined ? first : `${[first, ...rest.slice(0, -1)].join(', ')} ${t('eller', 'or')} ${last}`;
}
