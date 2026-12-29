/**
 * The panel for background KI runs on `/drift/`: look one up by the number the
 * customer reads out, or open the list of those with a problem. Everything is
 * set with `textContent`, and the list is not fetched until it is opened.
 */
import {
  ApiError,
  getOperatorKiRun,
  listOperatorKiRunProblems,
  type OperatorKiRun,
  type OperatorKiRunDetail,
} from './api';
import { createStyledNode as node, el, setStatus, show } from './dom';
import { formatCount, kiPaginationSummary, moment } from './drift';
import type { DriftKiController, DriftKiHost } from './drift_ki_controller';
import {
  kiRunClock,
  kiRunEvent,
  kiRunFacts,
  kiRunKind,
  kiRunLineIsProblem,
  kiRunMillis,
  kiRunNumber,
  kiRunStatus,
  kiRunSummary,
} from './drift_ki_runs';
import { isKiAvailable } from './features';
import { t } from './i18n';
import { KI_LEVEL_NAMES } from './kiinput';

const PAGE_SIZE = 20;

type Cell = string | HTMLElement;

function badge(text: string, wrong = false): HTMLSpanElement {
  const made = node('span', 'badge', text);
  if (wrong) made.dataset.tone = 'open';
  return made;
}

function table(caption: string, heads: readonly string[], rows: readonly Cell[][]): HTMLElement {
  const made = node('table', 'data ki-run-table');
  made.append(node('caption', '', caption));
  const top = made.createTHead().insertRow();
  for (const head of heads) {
    const cell = node('th', '', head);
    cell.scope = 'col';
    top.append(cell);
  }
  const body = made.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) line.insertCell().append(value);
  }
  const scroll = node('div', 'table-scroll ki-run-scroll');
  scroll.append(made);
  return scroll;
}

function trail(run: OperatorKiRunDetail): HTMLElement {
  if (run.trail.length === 0) {
    return node(
      'p',
      'row-line',
      t(
        'Ingen linjer i loggen. De slettes etter 30 dager.',
        'No lines in the log. They are deleted after 30 days.',
      ),
    );
  }
  return table(
    t('Forløp', 'Timeline'),
    [
      t('Tid', 'Time'),
      t('Hva', 'What'),
      t('Resultat', 'Result'),
      t('Ventet', 'Waited'),
      t('Tok', 'Took'),
      t('Detaljer', 'Details'),
    ],
    run.trail.map((line) => [
      kiRunClock(line.at),
      kiRunEvent(line.event, line.ref),
      kiRunLineIsProblem(line) ? badge(line.outcome, true) : line.outcome,
      kiRunMillis(line.waited_ms),
      kiRunMillis(line.took_ms),
      kiRunFacts(line.facts),
    ]),
  );
}

function documents(run: OperatorKiRunDetail): HTMLElement[] {
  if (run.documents.length === 0) return [];
  return [
    table(
      t('Dokumenter lest i denne kjøringen', 'Documents read in this run'),
      [
        t('Vedlegg', 'Attachment'),
        t('Resultat', 'Result'),
        t('Sikkerhet', 'Certainty'),
        t('Kilde', 'Source'),
        t('Sider', 'Pages'),
        t('Mislykkede forsøk', 'Failed attempts'),
      ],
      run.documents.map((one) => [
        String(one.attachment_id),
        one.status === 'ok' ? one.status : badge(one.status, true),
        [one.certainty, ...one.reasons].join(' · '),
        one.source,
        one.pages === null ? '' : formatCount(one.pages),
        formatCount(one.failures),
      ]),
    ),
  ];
}

export function createDriftKiRunsController(host: DriftKiHost): DriftKiController {
  const form = el<HTMLFormElement>('#ki-run-form');
  const field = el<HTMLInputElement>('#ki-run-number');
  const find = el<HTMLButtonElement>('#ki-run-find');
  const found = el<HTMLUListElement>('#ki-run-found');
  const status = el<HTMLParagraphElement>('#ki-runs-status');
  const toggle = el<HTMLButtonElement>('#ki-runs-toggle');
  const panel = el<HTMLDivElement>('#ki-runs-panel');
  const list = el<HTMLUListElement>('#ki-runs');
  const tally = el('#ki-runs-tally');
  const empty = el('#ki-runs-empty');
  const pager = el<HTMLDivElement>('#ki-runs-pager');
  const pagerInfo = el('#ki-runs-pager-info');
  const previous = el<HTMLButtonElement>('#ki-runs-prev');
  const next = el<HTMLButtonElement>('#ki-runs-next');

  let expanded = false;
  let offset = 0;
  // An answer that comes after a newer question, or after the page was locked, is dropped.
  let asked = 0;
  let listed = 0;
  let detailSeq = 0;

  function runRow(run: OperatorKiRun, detail?: OperatorKiRunDetail): HTMLLIElement {
    const row = document.createElement('li');
    const head = node('div', 'row-head');
    head.append(
      node('span', 'row-title', `#${run.number} · ${kiRunKind(run.kind)}`),
      badge(kiRunStatus(run.status), run.status === 'failed'),
    );
    if (run.stuck) {
      const since = moment(run.last_sign_at);
      head.append(badge(t(`Står stille siden ${since}`, `No progress since ${since}`), true));
    }
    if (run.error_code !== null) head.append(badge(run.error_code, true));
    head.append(
      badge((KI_LEVEL_NAMES as Record<string, string>)[run.level] ?? run.level),
      node('span', 'row-when', moment(run.created_at)),
    );
    row.append(head, node('p', 'row-line', kiRunSummary(run)));

    const more = document.createElement('details');
    const body = node('div', 'ki-run-body');
    more.append(node('summary', '', t('Vis forløpet', 'Show the timeline')), body);
    if (detail !== undefined) {
      body.append(trail(detail), ...documents(detail));
      more.open = true;
    } else {
      more.addEventListener('toggle', () => fillWhenOpened(more, body, run.number));
    }
    row.append(more);
    return row;
  }

  function fillWhenOpened(more: HTMLDetailsElement, body: HTMLElement, number: number): void {
    const key = host.getKey();
    if (!more.open || body.childElementCount > 0 || key === null) return;
    const seq = detailSeq;
    const waiting = node('p', 'status row-status');
    body.append(waiting);
    setStatus(waiting, t('Henter …', 'Loading …'), 'ok');
    void getOperatorKiRun(key, number)
      .then((detail) => {
        if (seq !== detailSeq || host.getKey() === null) return;
        body.replaceChildren(trail(detail), ...documents(detail));
      })
      .catch((error: unknown) => {
        if (seq !== detailSeq || host.getKey() === null) return;
        // Emptied, so opening it again tries again.
        body.replaceChildren();
        more.open = false;
        host.failed(status, error, t('Fikk ikke hentet kjøringen.', 'Could not load the run.'));
      });
  }

  function lookUp(): void {
    const key = host.getKey();
    if (key === null) return;
    const number = kiRunNumber(field.value);
    found.replaceChildren();
    if (number === null) {
      setStatus(status, t('Skriv nummeret på kjøringen.', 'Enter the run number.'));
      field.focus();
      return;
    }
    const mine = ++asked;
    find.disabled = true;
    setStatus(status, t('Henter …', 'Loading …'), 'ok');
    void getOperatorKiRun(key, number)
      .then((detail) => {
        if (mine !== asked || host.getKey() === null) return;
        setStatus(status, '');
        found.replaceChildren(runRow(detail, detail));
      })
      .catch((error: unknown) => {
        if (mine !== asked || host.getKey() === null) return;
        if (error instanceof ApiError && error.code === 'analysis_run_not_found') {
          setStatus(
            status,
            t(`Fant ingen kjøring med nummer ${number}.`, `Found no run with number ${number}.`),
          );
          return;
        }
        host.failed(status, error, t('Fikk ikke hentet kjøringen.', 'Could not load the run.'));
      })
      .finally(() => {
        if (mine === asked) find.disabled = false;
      });
  }

  function loadList(): void {
    const key = host.getKey();
    if (key === null || !isKiAvailable()) return;
    const mine = ++listed;
    void listOperatorKiRunProblems(key, { limit: PAGE_SIZE, offset })
      .then((view) => {
        if (mine !== listed || host.getKey() === null) return;
        tally.textContent = `(${formatCount(view.total)})`;
        list.replaceChildren(...view.items.map((run) => runRow(run)));
        pagerInfo.textContent = kiPaginationSummary(view.total, offset, view.items.length);
        previous.disabled = offset === 0;
        next.disabled = offset + PAGE_SIZE >= view.total;
        show(pager, view.total > PAGE_SIZE);
        show(empty, view.total === 0);
      })
      .catch((error: unknown) => {
        if (mine !== listed || host.getKey() === null) return;
        host.failed(status, error, t('Fikk ikke hentet kjøringene.', 'Could not load the runs.'));
      });
  }

  function setExpanded(open: boolean): void {
    expanded = open;
    toggle.setAttribute('aria-expanded', String(open));
    toggle.textContent = open
      ? t('Skjul kjøringer med problem', 'Hide runs with a problem')
      : t('Vis kjøringer med problem', 'Show runs with a problem');
    show(panel, open);
  }

  function step(delta: number): void {
    offset = Math.max(0, offset + delta * PAGE_SIZE);
    loadList();
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    lookUp();
  });
  toggle.addEventListener('click', () => {
    setExpanded(!expanded);
    if (expanded) loadList();
  });
  previous.addEventListener('click', () => step(-1));
  next.addEventListener('click', () => step(1));

  return {
    loadCurrent: () => {
      if (expanded) loadList();
    },
    reset: () => {
      asked += 1;
      listed += 1;
      detailSeq += 1;
      offset = 0;
      field.value = '';
      find.disabled = false;
      found.replaceChildren();
      list.replaceChildren();
      tally.textContent = '';
      pagerInfo.textContent = '';
      setStatus(status, '');
      show(pager, false);
      show(empty, false);
      setExpanded(false);
    },
  };
}
