/**
 * «Dyp analyse» and «KI-revisor»: a card each, with its own period, level,
 * start button and progress. They run side by side without knowing of each
 * other; what they share is the list of finished reports below.
 */

import {
  cancelAnalysisRun,
  getAnalysisRun,
  startAnalysis,
  type AnalysisPeriod,
  type AnalysisReport,
  type AnalysisRun,
} from '../api';
import { costText } from '../analyse_levels';
import { levelNames } from '../analyse_progress';
import { choiceOf, datesOf, dayText, olderYears, wholeYear, yearOf, type Dates } from '../analyse_period';
import { DEEP_POLL_MS, runErrorText, type HelperKind } from '../analyse_reports';
import { isGoing, watchReading } from '../analyse_watch';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { isAvailable, KI_LEVELS, type KiInputs } from '../kiinput';
import { errorText, h, linkTo, pressable, reportProblem, type PageContext } from './build';
import { mountProgress, type ProgressBar } from './progress_bar';

/** Parts in either run, so that the card has its size before the server has named them. */
const PARTS = 4;
/** A report that was made before comes at once, and then there is nothing to follow. */
const STARTING_SHOWS_MS = 400;
/** The full bar is seen before the report takes its place. */
const FINISHED_STAYS_MS = 900;

export interface HelperHandlers {
  /** A report is ready: fetched already when it was made before, otherwise by its id. */
  onReport(report: AnalysisReport | number): void;
  /** Somebody pressed «Gå til rapporten». */
  onShow(report: AnalysisReport | number): void;
  /** A run ended, so what is left of the plan may have changed. */
  onSpent(): void;
}

export interface Helper {
  readonly kind: HelperKind;
  /** The page's period, which the card follows until somebody picks another in it. */
  setPeriod(dates: Dates, years: number[]): void;
  setKi(on: boolean, inputs: KiInputs | null): void;
  start(period?: AnalysisPeriod): Promise<void>;
  /** Pick up a run that was already going when the page was opened. */
  follow(run: AnalysisRun): void;
  /** Forget a run that was stopped elsewhere. */
  stop(): void;
}

export function mountHelper(ctx: PageContext, kind: HelperKind, handlers: HelperHandlers): Helper {
  const card = el(`#an-helper-${kind}`);
  const mascot = el('[data-mynt-scene]', card);
  const ready = el('[data-ready]', card);
  const working = el('[data-working]', card);
  const select = el<HTMLSelectElement>('select', card);
  const cost = el('[data-cost]', card);
  const start = el<HTMLButtonElement>('[data-start]', card);
  const cancel = el<HTMLButtonElement>('[data-cancel]', card);
  const placeholder = el('[data-placeholder]', card);
  const bar = el('[data-progress]', card);
  const notices = el('[data-notices]', card);
  const status = el('[data-status]', card);
  const levels = `analyse-${kind}`;

  let periods: Dates[] = [];
  let pickedPeriod = false;
  let pickedLevel = false;
  let kiOn = false;
  let inputs: KiInputs | null = null;
  let watching: { runId: number; stop: () => void } | null = null;
  /** The bar from the press of the button until the run is over. */
  let shown: ProgressBar | null = null;
  let starting = false;
  let slowTimer: number | undefined;
  let finishTimer: number | undefined;
  let runSeq = 0;

  function defaultStartLabel(): string {
    return kind === 'dyp' ? t('Start dyp analyse', 'Start deep analysis') : t('Start KI-revisor', 'Start AI auditor');
  }

  function drawState(): void {
    const busy = shown !== null;
    show(ready, kiOn && ctx.canWrite && !busy);
    show(working, busy);
    show(cancel, ctx.canWrite);
    cancel.disabled = watching === null;
    mascot.dataset.mynt = busy ? 'arbeider' : 'rolig';
    card.setAttribute('aria-busy', String(busy));
  }

  function mountBar(run: AnalysisRun | null): ProgressBar {
    const others = run?.niva === 'free' ? levelsInstead() : null;
    return mountProgress(bar, {
      note: [t('Du kan lukke siden. Rapporten blir liggende her.', 'You can close the page. The report will be here.')],
      parts: PARTS,
      // The vouchers are read with «Lite» whatever level was picked.
      ...(others === null ? {} : { instead: { levels: others, helps: (now) => now.teller === null } }),
    });
  }

  function endBar(): void {
    runSeq += 1;
    window.clearTimeout(slowTimer);
    slowTimer = undefined;
    window.clearTimeout(finishTimer);
    finishTimer = undefined;
    watching?.stop();
    watching = null;
    shown = null;
    drawState();
  }

  /** The levels without a queue, for a company that has them. */
  function levelsInstead(): string | null {
    const status = inputs?.status() ?? null;
    return status === null ? null : levelNames(KI_LEVELS.filter((level) => level !== 'free' && isAvailable(level, status)));
  }

  function drawCost(): void {
    const text = costText(inputs?.level(levels) ?? 'free', inputs?.status() ?? null);
    cost.textContent = text;
    show(cost, text !== '');
  }

  /**
   * «Lite» until somebody picks another here. The levels on the rest of the
   * site start at the best one there is, but these runs read a whole year.
   */
  function startAtFree(): void {
    if (pickedLevel) return;
    for (const radio of card.querySelectorAll<HTMLInputElement>('[data-ki-levels] input')) {
      radio.checked = radio.value === 'free';
    }
  }

  card.addEventListener('change', (event) => {
    if (event.target === select) {
      pickedPeriod = true;
    } else {
      pickedLevel = true;
      drawCost();
    }
  });

  function say(lines: string[]): void {
    notices.replaceChildren(
      ...lines.map((line) => h('p', {}, h('span', { own: true }, line), ' ', linkTo('/planer/', t('Se KI-planene', 'See the AI plans')))),
    );
    show(notices, lines.length > 0);
  }

  function follow(run: AnalysisRun): void {
    if (!isGoing(run.status) || watching?.runId === run.id) return;
    watching?.stop();
    clearStatus(status);
    const progress = mountBar(run);
    shown = progress;
    const drawProgress = (now: AnalysisRun): void => {
      progress.draw(now);
      if (now.notices.length > 0) say(now.notices);
    };
    const over = (ended: AnalysisRun['status'] | null, last?: AnalysisRun): void => {
      // Stopped elsewhere, or another run, while the full bar was up.
      if (shown !== progress) return;
      endBar();
      say(last?.notices ?? []);
      handlers.onSpent();
      if (ended === 'done' && last?.report_id !== undefined && last.report_id !== null) finished(last.report_id);
      else {
        setStatus(status, runErrorText(ended, last?.error_code ?? null, kind));
        if (ended === 'failed') status.append(' ', reportProblem(run.id));
      }
    };
    drawProgress(run);
    watching = {
      runId: run.id,
      stop: watchReading<AnalysisRun>({
        interval: DEEP_POLL_MS,
        fetchRun: () => getAnalysisRun(ctx.companyId, run.id),
        onProgress: drawProgress,
        onEnd: (ended, last) => {
          if (ended !== 'done') {
            over(ended, last);
            return;
          }
          watching = null;
          drawState();
          progress.finish();
          window.clearTimeout(finishTimer);
          finishTimer = window.setTimeout(() => {
            finishTimer = undefined;
            over(ended, last);
          }, FINISHED_STAYS_MS);
        },
      }),
    };
    drawState();
  }

  /** The page is not moved to it: somebody may be reading something else. */
  function finished(report: AnalysisReport | number): void {
    handlers.onReport(report);
    setStatus(status, t('Ferdig. Rapporten ligger under.', 'Done. The report is below.'), 'ok');
    status.append(
      ' ',
      pressable(t('Gå til rapporten', 'Go to the report'), 'btn-link', () => handlers.onShow(report)),
    );
  }

  async function begin(period?: AnalysisPeriod): Promise<void> {
    if (starting || shown !== null) return;
    const chosen: Dates = period ?? periods[select.selectedIndex] ?? { fra: null, til: null };
    const seq = ++runSeq;
    starting = true;
    start.disabled = true;
    start.textContent = t('Starter …', 'Starting …');
    clearStatus(status);
    say([]);
    window.clearTimeout(slowTimer);
    slowTimer = window.setTimeout(() => {
      slowTimer = undefined;
      if (seq !== runSeq) return;
      shown = mountBar(null);
      drawState();
    }, STARTING_SHOWS_MS);
    try {
      const { rapport, kjoring } = await startAnalysis(ctx.companyId, {
        type: kind,
        ...(chosen.fra !== null && chosen.til !== null
          ? { fra: chosen.fra, til: chosen.til }
          : chosen.allTid === true
            ? { all_tid: true }
            : {}),
        niva: inputs?.level(levels) ?? 'free',
      });
      window.clearTimeout(slowTimer);
      slowTimer = undefined;
      if (seq !== runSeq) return;
      if (kjoring === null || !isGoing(kjoring.status)) endBar();
      if (rapport !== null) finished(rapport);
      else if (kjoring !== null && isGoing(kjoring.status)) follow(kjoring);
      else if (kjoring?.report_id !== undefined && kjoring.report_id !== null) finished(kjoring.report_id);
      else setStatus(status, runErrorText(kjoring?.status ?? null, kjoring?.error_code ?? null, kind));
    } catch (error: unknown) {
      window.clearTimeout(slowTimer);
      slowTimer = undefined;
      if (seq !== runSeq) return;
      endBar();
      setStatus(status, errorText(error, t('Vi fikk ikke startet. Prøv igjen.', 'We could not start. Try again.')));
    } finally {
      starting = false;
      start.disabled = false;
      start.textContent = defaultStartLabel();
    }
  }

  start.addEventListener('click', () => void begin());
  cancel.addEventListener('click', () => {
    if (watching === null) return;
    const { runId } = watching;
    const seq = runSeq;
    cancel.disabled = true;
    void cancelAnalysisRun(ctx.companyId, runId)
      .then(() => {
        if (seq !== runSeq || watching?.runId !== runId) return;
        endBar();
        setStatus(status, runErrorText('cancelled', null, kind), 'ok');
      })
      .catch((error: unknown) => {
        if (seq !== runSeq || watching?.runId !== runId) return;
        setStatus(status, errorText(error, t('Vi fikk ikke avbrutt. Prøv igjen.', 'We could not cancel. Try again.')));
      })
      .finally(drawState);
  });

  return {
    kind,
    setPeriod: (dates, years) => {
      if (pickedPeriod) return;
      const { today } = ctx;
      const named: Array<[string, Dates]> = [[t('Hittil i år', 'Year to date'), datesOf('i-ar', today)]];
      if (years.includes(yearOf(today) - 1)) named.push([t('I fjor', 'Last year'), datesOf('i-fjor', today)]);
      named.push([t('Siste 12 måneder', 'Last 12 months'), datesOf('siste-12', today)]);
      named.push([t('All tid', 'All time'), datesOf('all-tid', today)]);
      for (const year of olderYears(years, today)) named.push([String(year), wholeYear(year)]);
      let at = named.findIndex(
        ([, one]) =>
          one.fra === dates.fra && one.til === dates.til && Boolean(one.allTid) === Boolean(dates.allTid),
      );
      if (at < 0 && choiceOf(dates, today) === 'egne' && dates.fra !== null && dates.til !== null) {
        at = named.push([t(`${dayText(dates.fra)} til ${dayText(dates.til)}`, `${dayText(dates.fra)} to ${dayText(dates.til)}`), dates]) - 1;
      }
      periods = named.map(([, one]) => one);
      select.replaceChildren(...named.map(([label]) => h('option', { own: true }, label)));
      select.selectedIndex = Math.max(0, at);
    },
    setKi: (on, next) => {
      show(placeholder, false);
      kiOn = on;
      inputs = next;
      startAtFree();
      drawCost();
      drawState();
    },
    start: begin,
    follow,
    stop: endBar,
  };
}
