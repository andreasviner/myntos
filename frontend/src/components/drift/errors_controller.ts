/**
 * Runtime server & client error log controller for `/drift/`.
 *
 * Extracted from `pages/drift.astro` to keep the operator page modular while
 * rendering all untrusted/log strings strictly via `textContent`.
 */

import {
  listServerErrors,
  setServerErrorStatus,
  type ServerErrorEntry,
  type ServerErrorStatus,
} from '../../lib/api';
import { createStyledNode as node, el, setStatus, show } from '../../lib/dom';
import {
  AGENT_WORK_LABELS,
  ERROR_STATUS_LABELS,
  errorSourceLabel,
  frameLine,
  isFrontendError,
  journalCommand,
  matchesErrorSource,
  moment,
  ownFrame,
  shortType,
  timesLabel,
  type ErrorSourceFilter,
} from '../../lib/drift';
import type { DriftKiHost } from '../../lib/drift_ki_controller';
import { t } from '../../lib/i18n';

export interface DriftErrorsController {
  load(): void;
  reset(): void;
}

function line(label: string, value: string): HTMLParagraphElement {
  const row = node('p', 'row-line');
  row.append(node('span', 'label', `${label}: `), document.createTextNode(value));
  return row;
}

export function createDriftErrorsController(
  host: DriftKiHost,
  onChanged: () => void,
): DriftErrorsController {
  const errorsFilter = el<HTMLSelectElement>('#errors-filter');
  const errorsSource = el<HTMLSelectElement>('#errors-source');
  const errorsList = el<HTMLUListElement>('#errors');
  const errorsStatus = el<HTMLParagraphElement>('#errors-status');

  let errorsSeq = 0;
  let loadedErrors: ServerErrorEntry[] = [];

  function errorRow(entry: ServerErrorEntry): HTMLLIElement {
    const clientSide = isFrontendError(entry);
    const row = document.createElement('li');
    const head = node('div', 'row-head');
    head.append(node('span', 'row-title', shortType(entry.exception)));
    const sourceBadge = node('span', 'badge', errorSourceLabel(entry));
    sourceBadge.dataset.source = clientSide ? 'client' : 'server';
    const badge = node('span', 'badge', ERROR_STATUS_LABELS[entry.status]);
    badge.dataset.tone = entry.status;
    head.append(sourceBadge, badge);
    const agentState = entry.agent_status?.state ?? 'idle';
    if (entry.status === 'open') {
      const agentBadge = node('span', 'badge', AGENT_WORK_LABELS[agentState]);
      agentBadge.dataset.agent = agentState;
      if (entry.agent_status?.note) agentBadge.title = entry.agent_status.note;
      head.append(agentBadge);
    }
    head.append(node('span', 'badge', timesLabel(entry.count)));
    head.append(node('span', 'row-when', t(`Sist ${moment(entry.last_seen_at)}`, `Last ${moment(entry.last_seen_at)}`)));
    row.append(head);

    if (entry.status === 'open' && agentState !== 'idle') {
      const parts = [AGENT_WORK_LABELS[agentState]];
      if (entry.agent_status?.updated_at) {
        parts.push(t(`siden ${moment(entry.agent_status.updated_at)}`, `since ${moment(entry.agent_status.updated_at)}`));
      }
      if (entry.agent_status?.note) parts.push(entry.agent_status.note);
      row.append(line(t('Modellstatus', 'Model status'), parts.join(' · ')));
    }

    row.append(
      clientSide
        ? line(t('Side', 'Page'), entry.route ?? t('Ukjent side', 'Unknown page'))
        : line(t('Rute', 'Route'), entry.route ?? t('I bakgrunnen, ikke en forespørsel', 'In the background, not a request')),
    );
    row.append(line(t('Logget', 'Logged'), `${entry.logger}: ${entry.template}`));
    const own = ownFrame(entry.frames);
    if (own !== null) row.append(line(t('Der', 'Location'), frameLine(own)));
    if (entry.exception !== null) row.append(line(t('Type', 'Type'), entry.exception));
    if (entry.causes.length > 0) row.append(line(t('Utløst av', 'Caused by'), entry.causes.join(' ← ')));
    row.append(line(t('Først', 'First seen'), moment(entry.first_seen_at)));
    if (entry.resolved_at !== null) row.append(line(t('Løst', 'Resolved'), moment(entry.resolved_at)));

    if (entry.frames.length > 0) {
      const details = document.createElement('details');
      details.append(
        node(
          'summary',
          '',
          t(`Hele sporet (${entry.frames.length})`, `Full traceback (${entry.frames.length})`),
        ),
      );
      const trace = entry.frames
        .map((frame) => `${frameLine(frame)}${frame.code ? `\n    ${frame.code}` : ''}`)
        .join('\n');
      details.append(node('pre', '', trace));
      row.append(details);
    }

    const actions = node('div', 'row-actions');
    const rowStatus = node('p', 'status row-status');
    rowStatus.hidden = true;
    const next: ServerErrorStatus = entry.status === 'open' ? 'resolved' : 'open';
    const toggle = node(
      'button',
      'btn btn-soft btn-small',
      entry.status === 'open' ? t('Merk som løst', 'Mark as resolved') : t('Åpne igjen', 'Reopen'),
    );
    toggle.type = 'button';
    toggle.addEventListener('click', () => {
      const key = host.getKey();
      if (key === null) return;
      const seq = errorsSeq;
      toggle.disabled = true;
      void setServerErrorStatus(key, entry.number, next)
        .then(() => {
          if (seq !== errorsSeq || host.getKey() === null) return;
          load();
          onChanged();
        })
        .catch((error: unknown) => {
          if (seq !== errorsSeq || host.getKey() === null) return;
          toggle.disabled = false;
          host.failed(rowStatus, error, t('Fikk ikke endret statusen.', 'Could not update status.'));
        });
    });
    actions.append(toggle);
    if (!clientSide) {
      const journal = node('code', '', journalCommand(entry));
      const copy = node('button', 'btn btn-ghost btn-small', t('Kopier', 'Copy'));
      copy.type = 'button';
      copy.addEventListener('click', () => {
        if (!navigator.clipboard?.writeText) {
          window.getSelection()?.selectAllChildren(journal);
          return;
        }
        void navigator.clipboard.writeText(journal.textContent ?? '').then(
          () => setStatus(rowStatus, t('Kopiert.', 'Copied.'), 'ok'),
          // Utklippstavlen kan være sperret; kommandoen står der og kan markeres.
          () => window.getSelection()?.selectAllChildren(journal),
        );
      });
      actions.append(journal, copy);
    }
    row.append(actions, rowStatus);
    return row;
  }

  function renderErrors(): void {
    const source = errorsSource.value as ErrorSourceFilter;
    const visible = loadedErrors.filter((entry) => matchesErrorSource(entry, source));
    errorsList.replaceChildren(...visible.map(errorRow));
    el('#errors-tally').textContent = `(${visible.length})`;
    show(el('#errors-empty'), visible.length === 0);
  }

  function load(): void {
    const key = host.getKey();
    if (key === null) return;
    const seq = ++errorsSeq;
    const status = errorsFilter.value as ServerErrorStatus | 'all';
    void listServerErrors(key, status)
      .then((entries) => {
        if (seq !== errorsSeq || host.getKey() === null) return;
        setStatus(errorsStatus, '');
        loadedErrors = entries;
        renderErrors();
      })
      .catch((error: unknown) => {
        if (seq !== errorsSeq || host.getKey() === null) return;
        host.failed(errorsStatus, error, t('Fikk ikke hentet feilene.', 'Could not load server errors.'));
      });
  }

  function reset(): void {
    errorsSeq += 1;
    loadedErrors = [];
    errorsList.replaceChildren();
    el('#errors-tally').textContent = '';
    show(el('#errors-empty'), false);
    setStatus(errorsStatus, '');
  }

  errorsFilter.addEventListener('change', () => load());
  errorsSource.addEventListener('change', () => renderErrors());

  return { load, reset };
}
