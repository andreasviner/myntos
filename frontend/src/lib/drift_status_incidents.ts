/**
 * Status-page incident management controller extracted from `/drift/`.
 *
 * Keeps `drift.astro` modular, renders all DOM with `textContent` (zero
 * `innerHTML`), and uses an inline two-step confirmation instead of
 * `window.confirm()` when deleting an incident from `/status/`.
 */

import {
  createOperatorStatusIncident,
  deleteOperatorStatusIncident,
  listOperatorStatusIncidents,
  updateOperatorStatusIncident,
  type OperatorStatusIncident,
  type StatusIncidentImpact,
  type StatusIncidentState,
} from './api';
import { createStyledNode as node, el, setStatus, show } from './dom';
import { moment } from './drift';
import type { DriftKiHost } from './drift_ki_controller';
import { t } from './i18n';

export interface DriftStatusIncidentsController {
  load(): void;
  reset(): void;
}

const INCIDENT_STATUS_OPTIONS: readonly [StatusIncidentState, string, string][] = [
  ['investigating', 'Undersøker', 'Investigating'],
  ['identified', 'Identifisert', 'Identified'],
  ['monitoring', 'Overvåker', 'Monitoring'],
  ['scheduled', 'Planlagt', 'Scheduled'],
  ['resolved', 'Løst', 'Resolved'],
];

export function createDriftStatusIncidentsController(
  host: DriftKiHost,
): DriftStatusIncidentsController {
  const incidentsForm = el<HTMLFormElement>('#status-incident-form');
  const incidentsStatus = el<HTMLElement>('#status-incidents-status');
  const incidentsList = el<HTMLUListElement>('#status-incidents-list');
  const incidentsTally = el<HTMLElement>('#status-incidents-tally');
  const incidentsEmpty = el<HTMLElement>('#status-incidents-empty');
  const incidentSubmit = el<HTMLButtonElement>('#incident-submit');

  function statusIncidentRow(item: OperatorStatusIncident): HTMLLIElement {
    const row = document.createElement('li');
    row.className = 'card row';

    const head = node('div', 'row-head');
    head.append(node('strong', 'row-title', `#${item.id} · ${item.title}`));

    const controls = node('div', 'row-controls');
    const select = document.createElement('select');
    select.setAttribute(
      'aria-label',
      t(`Status for driftsmelding ${item.id}`, `Status for status notice ${item.id}`),
    );
    for (const [val, nbLabel, enLabel] of INCIDENT_STATUS_OPTIONS) {
      const opt = document.createElement('option');
      opt.value = val;
      opt.textContent = t(nbLabel, enLabel);
      opt.selected = item.status === val;
      select.append(opt);
    }

    const rowMsg = node('p', 'status row-status');
    rowMsg.hidden = true;

    select.addEventListener('change', () => {
      const key = host.getKey();
      if (key === null) return;
      const seq = loadSeq;
      const session = sessionSeq;
      const nextStatus = select.value as StatusIncidentState;
      select.disabled = true;
      void updateOperatorStatusIncident(key, item.id, {
        status: nextStatus,
      })
        .then(() => {
          if (seq !== loadSeq || host.getKey() === null) return;
          item.status = nextStatus;
          setStatus(rowMsg, t('Oppdatert.', 'Updated.'), 'ok');
          load();
        })
        .catch((error: unknown) => {
          if (seq !== loadSeq || host.getKey() === null) return;
          select.value = item.status;
          host.failed(
            rowMsg,
            error,
            t('Kunne ikke oppdatere driftsmeldingen.', 'Could not update the status notice.'),
          );
        })
        .finally(() => {
          if (session === sessionSeq) select.disabled = false;
        });
    });

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'btn btn-ghost btn-small';
    delBtn.textContent = t('Slett', 'Delete');

    const confirmWrap = node('span', 'row-controls');
    confirmWrap.hidden = true;
    const confirmLabel = node(
      'span',
      'row-meta',
      t('Slette fra /status/?', 'Delete from /status/?'),
    );
    const confirmDelBtn = document.createElement('button');
    confirmDelBtn.type = 'button';
    confirmDelBtn.className = 'btn btn-primary btn-small';
    confirmDelBtn.textContent = t('Bekreft sletting', 'Confirm deletion');
    const cancelDelBtn = document.createElement('button');
    cancelDelBtn.type = 'button';
    cancelDelBtn.className = 'btn btn-ghost btn-small';
    cancelDelBtn.textContent = t('Avbryt', 'Cancel');
    confirmWrap.append(confirmLabel, confirmDelBtn, cancelDelBtn);

    delBtn.addEventListener('click', () => {
      show(delBtn, false);
      show(confirmWrap, true);
      cancelDelBtn.focus();
    });

    cancelDelBtn.addEventListener('click', () => {
      show(confirmWrap, false);
      show(delBtn, true);
      delBtn.focus();
    });

    confirmDelBtn.addEventListener('click', () => {
      const key = host.getKey();
      if (key === null) return;
      const seq = loadSeq;
      confirmDelBtn.disabled = true;
      cancelDelBtn.disabled = true;
      void deleteOperatorStatusIncident(key, item.id)
        .then(() => {
          if (seq !== loadSeq || host.getKey() === null) return;
          load();
        })
        .catch((error: unknown) => {
          if (seq !== loadSeq || host.getKey() === null) return;
          confirmDelBtn.disabled = false;
          cancelDelBtn.disabled = false;
          show(confirmWrap, false);
          show(delBtn, true);
          host.failed(
            rowMsg,
            error,
            t('Kunne ikke slette driftsmeldingen.', 'Could not delete the status notice.'),
          );
        });
    });

    controls.append(select, delBtn, confirmWrap);
    head.append(controls);

    const body = node('p', 'row-text', item.body);
    const comps =
      item.affected_components.length > 0
        ? item.affected_components.join(', ')
        : t('generell', 'general');
    const started = moment(item.started_at);
    const meta = node(
      'p',
      'row-meta',
      t(
        `Påvirkning: ${item.impact} · Komponenter: ${comps} · Startet: ${started}`,
        `Impact: ${item.impact} · Components: ${comps} · Started: ${started}`,
      ),
    );

    row.append(head, body, meta, rowMsg);
    return row;
  }

  let loadSeq = 0;
  let submitSeq = 0;
  let sessionSeq = 0;

  function load(): void {
    const key = host.getKey();
    if (key === null) return;
    const seq = ++loadSeq;
    void listOperatorStatusIncidents(key)
      .then((items) => {
        if (seq !== loadSeq || host.getKey() === null) return;
        setStatus(incidentsStatus, '');
        incidentsList.replaceChildren(...items.map(statusIncidentRow));
        incidentsTally.textContent = `(${items.length})`;
        show(incidentsEmpty, items.length === 0);
      })
      .catch((error: unknown) => {
        if (seq !== loadSeq || host.getKey() === null) return;
        host.failed(
          incidentsStatus,
          error,
          t('Fikk ikke hentet driftsmeldingene.', 'Could not fetch the status notices.'),
        );
      });
  }

  incidentsForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (incidentSubmit.disabled) return;
    const key = host.getKey();
    if (key === null) return;
    const title = el<HTMLInputElement>('#incident-title').value.trim();
    const body = el<HTMLTextAreaElement>('#incident-body').value.trim();
    const incStatus = el<HTMLSelectElement>('#incident-status').value as StatusIncidentState;
    const impact = el<HTMLSelectElement>('#incident-impact').value as StatusIncidentImpact;
    const checked = Array.from(
      incidentsForm.querySelectorAll<HTMLInputElement>('input[name="components"]:checked'),
    ).map((input) => input.value);

    if (!title || !body) {
      setStatus(
        incidentsStatus,
        t('Fyll inn både tittel og meldingstekst.', 'Enter both a title and a message.'),
        'error',
      );
      return;
    }

    const seq = ++submitSeq;
    incidentSubmit.disabled = true;
    setStatus(incidentsStatus, t('Publiserer driftsmelding …', 'Publishing status notice …'), 'ok');
    void createOperatorStatusIncident(key, {
      title,
      body,
      status: incStatus,
      impact,
      affected_components: checked,
    })
      .then(() => {
        if (seq !== submitSeq || host.getKey() === null) return;
        incidentsForm.reset();
        setStatus(
          incidentsStatus,
          t('Driftsmeldingen er publisert på /status/.', 'The status notice is published on /status/.'),
          'ok',
        );
        load();
      })
      .catch((error: unknown) => {
        if (seq !== submitSeq || host.getKey() === null) return;
        host.failed(
          incidentsStatus,
          error,
          t('Kunne ikke publisere driftsmeldingen.', 'Could not publish the status notice.'),
        );
      })
      .finally(() => {
        if (seq === submitSeq) incidentSubmit.disabled = false;
      });
  });

  function reset(): void {
    loadSeq += 1;
    submitSeq += 1;
    sessionSeq += 1;
    incidentSubmit.disabled = false;
    incidentsList.replaceChildren();
    incidentsTally.textContent = '';
    setStatus(incidentsStatus, '');
    show(incidentsEmpty, false);
    incidentsForm.reset();
  }

  return { load, reset };
}
