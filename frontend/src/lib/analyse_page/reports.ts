/** Finished reports: the list, and the one that is open. */

import {
  getAnalysisReport,
  listAnalysisReports,
  type AnalysisReport,
  type AnalysisReportSummary,
  type AnalysisRun,
} from '../api';
import { dayText } from '../analyse_period';
import { kindLabel, staleText, stampText, type HelperKind } from '../analyse_reports';
import { isGoing } from '../analyse_watch';
import { reportUnexpectedError } from '../clienterrors';
import { el, show } from '../dom';
import { t } from '../i18n';
import { createLoaderElement } from '../mascot';
import { errorText, h, pressable, reportProblem, type PageContext } from './build';
import { deepBody } from './report_deep';
import { reviewBody, type ReviewViewState } from './report_revisor';

export interface Reports {
  /** Get the list, and give back the runs that are still going. */
  load(): Promise<AnalysisRun[]>;
  /** Open it if it is not, and go to it. */
  show(report: AnalysisReport | number): Promise<void>;
  /** A run is done. Its report opens by itself, unless somebody is reading one of the other kind. */
  arrived(report: AnalysisReport | number, kind: HelperKind): Promise<void>;
  /** Hidden with KI off, as the rest of what KI made is. */
  setKi(on: boolean): void;
  clear(): void;
}

export function mountReports(ctx: PageContext, onAgain: (report: AnalysisReport) => void): Reports {
  const section = el('#an-reports');
  const list = el('#an-report-list');
  const view = el('#an-report');

  let reports: AnalysisReportSummary[] = [];
  let openId: number | null = null;
  let kiOn = false;
  let loadSeq = 0;
  let openSeq = 0;
  let clearSeq = 0;

  function drawList(): void {
    show(section, kiOn && reports.length > 0);
    list.replaceChildren(
      ...reports.map((report) => {
        const button = h(
          'button',
          { class: 'an-report-row', attrs: { type: 'button', 'aria-expanded': String(report.id === openId) } },
          h('span', { class: 'an-report-name', own: true }, report.overskrift),
          h('span', { class: 'an-report-meta', own: true }, meta(report)),
          report.utdatert === null || report.utdatert.nye_bilag === 0
            ? null
            : h('span', { class: 'an-tag an-tag-quiet', own: true }, staleText(report.utdatert.nye_bilag)),
        );
        button.addEventListener('click', () => {
          if (report.id === openId) close();
          else void open(report.id);
        });
        return h('li', {}, button);
      }),
    );
  }

  function close(): void {
    openId = null;
    openSeq += 1;
    show(view, false);
    view.replaceChildren();
    drawList();
  }

  async function open(report: AnalysisReport | number): Promise<void> {
    const id = typeof report === 'number' ? report : report.id;
    openId = id;
    const seq = ++openSeq;
    drawList();
    show(view, true);
    if (typeof report !== 'number') {
      draw(report);
      return;
    }
    view.replaceChildren(
      createLoaderElement({ variant: 'inline', size: 32, shadow: false, label: t('Henter rapporten …', 'Getting the report …') }),
    );
    try {
      const fetched = await getAnalysisReport(ctx.companyId, id);
      if (openId === id && seq === openSeq) draw(fetched);
    } catch (error: unknown) {
      if (openId !== id || seq !== openSeq) return;
      view.replaceChildren(
        h('p', {}, errorText(error, t('Vi fikk ikke hentet rapporten. Prøv igjen.', 'We could not get the report. Try again.'))),
        pressable(t('Lukk', 'Close'), 'btn btn-ghost btn-small', close),
      );
    }
  }

  function draw(report: AnalysisReport, state?: ReviewViewState): void {
    const stale = report.utdatert?.nye_bilag ?? 0;
    view.replaceChildren(
      h(
        'header',
        { class: 'an-report-head' },
        h('div', {}, h('h3', { own: true }, report.overskrift), h('p', { class: 'an-report-meta', own: true }, meta(report))),
        pressable(t('Lukk', 'Close'), 'btn btn-ghost btn-small', close),
      ),
    );
    if (stale > 0) {
      view.append(
        h(
          'p',
          { class: 'an-stale' },
          h('span', { own: true }, `${staleText(stale)}.`),
          ctx.canWrite ? pressable(t('Lag ny', 'Make a new one'), 'btn btn-ghost btn-small', () => onAgain(report)) : null,
        ),
      );
    }
    view.append(
      ...(report.type === 'revisor'
        ? reviewBody(ctx, report, (nextState) => reopen(report.id, nextState), state)
        : deepBody(report)),
      h(
        'p',
        { class: 'an-report-foot card-hint' },
        t('Er noe feil i rapporten? ', 'Is something wrong in the report? '),
        reportProblem(report.run_id),
      ),
    );
  }

  /** After a finding was settled: the same report with what is left, keeping the active step and open folds. */
  async function reopen(id: number, nextState?: ReviewViewState): Promise<void> {
    const seq = ++openSeq;
    const openFolds = new Set(
      [...view.querySelectorAll<HTMLDetailsElement>('details')]
        .filter((fold) => fold.open)
        .map((fold) => fold.dataset.foldId ?? fold.className),
    );
    const fetched = await getAnalysisReport(ctx.companyId, id);
    if (openId !== id || seq !== openSeq) return;
    draw(fetched, nextState);
    for (const fold of view.querySelectorAll<HTMLDetailsElement>('details')) {
      const key = fold.dataset.foldId ?? fold.className;
      if (openFolds.has(key)) fold.open = true;
    }
  }

  async function load(): Promise<AnalysisRun[]> {
    const seq = ++loadSeq;
    try {
      const { rapporter, aktive_kjoringer, aktiv_kjoring } = await listAnalysisReports(ctx.companyId);
      if (seq !== loadSeq) return [];
      reports = rapporter;
      drawList();
      return (aktive_kjoringer ?? [aktiv_kjoring ?? null]).filter(
        (run): run is AnalysisRun => run !== null && isGoing(run.status),
      );
    } catch (error: unknown) {
      if (seq !== loadSeq) return [];
      // The figures above stand without them.
      reportUnexpectedError(error);
      return [];
    }
  }

  return {
    load,
    show: async (report) => {
      if (openId !== (typeof report === 'number' ? report : report.id)) await open(report);
      view.scrollIntoView({ block: 'start' });
      view.focus({ preventScroll: true });
    },
    arrived: async (report, kind) => {
      const seq = clearSeq;
      await load();
      if (!kiOn || seq !== clearSeq) return;
      const reading = reports.find((one) => one.id === openId);
      if (reading === undefined || reading.type === kind) await open(report);
    },
    setKi: (on) => {
      kiOn = on;
      if (!on) {
        clearSeq += 1;
        close();
      } else drawList();
    },
    clear: () => {
      loadSeq += 1;
      clearSeq += 1;
      reports = [];
      close();
    },
  };
}

function meta(report: AnalysisReportSummary): string {
  const { fra, til } = report.periode;
  const period = t(`${dayText(fra)} til ${dayText(til)}`, `${dayText(fra)} to ${dayText(til)}`);
  return `${kindLabel(report.type)} · ${period} · ${stampText(report.created_at, report.niva)}`;
}
