/**
 * Secondary panels (weekly entries table, submitted periods, and personal summary)
 * extracted from `timelister/src/pages/index.astro`.
 */

import {
  api,
  errorMessage,
  type SelfProject,
  type SelfSummary,
  type SelfTimeEntry,
  type SelfTimesheetPeriod,
} from './api';
import { refreshAfterWrite } from './async_guards';
import {
  entryKindLabel,
  fmtDateNo,
  formatDuration,
  periodStatusLabel,
  resolveDurationSeconds,
} from './format';
import { t } from './i18n';

const deletingEntryKeys = new Set<string>();

export function renderWeekEntriesPanel(params: {
  companyId: number;
  entries: readonly SelfTimeEntry[];
  lockedWeek: boolean;
  readOnly?: boolean;
  bodyEl: HTMLElement;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onRefreshWeek: () => Promise<void>;
}): void {
  const { companyId, entries, lockedWeek, readOnly = false, bodyEl, onShowBanner, onRefreshWeek } = params;
  if (entries.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 7;
    td.className = 'muted';
    td.textContent = t('Ingen timer registrert i denne uken ennå.', 'No hours logged this week yet.');
    tr.appendChild(td);
    bodyEl.replaceChildren(tr);
    return;
  }

  bodyEl.replaceChildren(
    ...entries.map((e) => {
      const tr = document.createElement('tr');

      const tdDate = document.createElement('td');
      tdDate.className = 'mono-cell';
      tdDate.textContent = fmtDateNo(e.worked_on);

      const tdProj = document.createElement('td');
      tdProj.setAttribute('data-no-translate', '');
      tdProj.textContent = `${e.project_code} · ${e.project_name}`;

      const tdAct = document.createElement('td');
      tdAct.setAttribute('data-no-translate', '');
      tdAct.textContent = e.activity;

      const tdKind = document.createElement('td');
      tdKind.textContent = entryKindLabel(e.entry_kind);

      const tdDur = document.createElement('td');
      tdDur.className = 'num';
      const durStrong = document.createElement('strong');
      durStrong.textContent = formatDuration(resolveDurationSeconds(e.duration_seconds, e.hours));
      tdDur.appendChild(durStrong);

      const tdDesc = document.createElement('td');
      tdDesc.className = 'muted-sm';
      tdDesc.setAttribute('data-no-translate', '');
      tdDesc.textContent = e.description || '–';

      const tdActions = document.createElement('td');
      tdActions.className = 'actions-col';
      if (e.locked || lockedWeek) {
        const badge = document.createElement('span');
        badge.className = 'badge';
        badge.textContent = t('Låst', 'Locked');
        tdActions.appendChild(badge);
      } else if (!readOnly) {
        const delKey = `${companyId}:${e.id}`;
        const isDeleting = deletingEntryKeys.has(delKey);
        const btn = document.createElement('button');
        btn.className = 'btn btn-ghost btn-sm';
        btn.type = 'button';
        btn.setAttribute('data-no-translate', '');
        btn.disabled = isDeleting;
        btn.textContent = isDeleting ? t('Sletter …', 'Deleting …') : t('Slett', 'Delete');
        btn.onclick = async () => {
          if (btn.disabled || deletingEntryKeys.has(delKey)) return;
          if (btn.dataset.armed !== 'true') {
            btn.dataset.armed = 'true';
            btn.className = 'btn btn-danger btn-sm';
            btn.textContent = t('Bekreft sletting', 'Confirm delete');
            window.setTimeout(() => {
              if (btn.isConnected && btn.dataset.armed === 'true') {
                delete btn.dataset.armed;
                btn.className = 'btn btn-ghost btn-sm';
                btn.textContent = t('Slett', 'Delete');
              }
            }, 5000);
            return;
          }
          deletingEntryKeys.add(delKey);
          btn.disabled = true;
          btn.textContent = t('Sletter …', 'Deleting …');
          let deleted = false;
          try {
            await api.deleteMyEntry(companyId, e.id);
            deleted = true;
          } catch (err) {
            deletingEntryKeys.delete(delKey);
            onShowBanner(errorMessage(err, t('Kunne ikke slette.', 'Could not delete.')), 'err');
            btn.disabled = false;
            delete btn.dataset.armed;
            btn.className = 'btn btn-ghost btn-sm';
            btn.textContent = t('Slett', 'Delete');
            return;
          }
          if (deleted) {
            btn.textContent = t('Slettet', 'Deleted');
            const delMsg = t('Timeregistreringen ble slettet.', 'The time entry was deleted.');
            onShowBanner(delMsg);
            try {
              await refreshAfterWrite(onRefreshWeek, onShowBanner, delMsg);
            } finally {
              deletingEntryKeys.delete(delKey);
            }
          }
        };
        tdActions.appendChild(btn);
      }

      tr.append(tdDate, tdProj, tdAct, tdKind, tdDur, tdDesc, tdActions);
      return tr;
    }),
  );
}

export function renderPeriodsPanel(
  box: HTMLElement,
  periods: readonly SelfTimesheetPeriod[],
): void {
  if (periods.length === 0) {
    box.textContent = t(
      'Du har ikke sendt inn noen timelister ennå.',
      'You have not submitted any timesheets yet.',
    );
    return;
  }

  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  const table = document.createElement('table');
  table.className = 'data-table';
  const thead = document.createElement('thead');
  const hRow = document.createElement('tr');
  for (const [heading, cls] of [
    [t('Periode', 'Period'), ''],
    [t('Timer', 'Hours'), 'num'],
    ['Status', ''],
  ]) {
    const th = document.createElement('th');
    if (cls) th.className = cls;
    th.textContent = heading;
    hRow.appendChild(th);
  }
  thead.appendChild(hRow);

  const tbody = document.createElement('tbody');
  for (const p of periods.slice(0, 12)) {
    const tr = document.createElement('tr');
    const tdPeriod = document.createElement('td');
    tdPeriod.className = 'mono-cell';
    tdPeriod.textContent = `${fmtDateNo(p.period_start)} – ${fmtDateNo(p.period_end)}`;

    const tdHours = document.createElement('td');
    tdHours.className = 'num';
    tdHours.textContent = formatDuration(
      resolveDurationSeconds(p.hours.total_worked_duration_seconds, p.hours.total_worked_hours),
    );

    const tdStatus = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = `badge ${
      p.status === 'godkjent' || p.status === 'overfort_lonn'
        ? 'badge-ok'
        : p.status === 'avvist'
          ? 'badge-err'
          : 'badge-warn'
    }`;
    badge.textContent = periodStatusLabel(p.status);
    tdStatus.appendChild(badge);

    tr.append(tdPeriod, tdHours, tdStatus);
    tbody.appendChild(tr);
  }

  table.append(thead, tbody);
  wrap.appendChild(table);
  box.replaceChildren(wrap);
}

export function renderSummaryPanel(box: HTMLElement, sum: SelfSummary): void {
  if (sum.entry_count === 0) {
    box.textContent = t(
      'Ingen registrerte timer i valgt tidsrom.',
      'No logged hours in the selected period.',
    );
    return;
  }
  const entryWord = sum.entry_count === 1 ? t('føring', 'entry') : t('føringer', 'entries');
  const sumTotalDur = formatDuration(
    resolveDurationSeconds(sum.total_worked_duration_seconds, sum.total_worked_hours),
  );
  const sumBillableDur = formatDuration(
    resolveDurationSeconds(sum.billable_duration_seconds, sum.billable_hours),
  );

  const totalLine = document.createElement('div');
  totalLine.className = 'summary-total-line';
  const totalStrong = document.createElement('strong');
  totalStrong.textContent = `${t('Totalt', 'Total')} ${sumTotalDur}`;
  totalLine.append(
    totalStrong,
    document.createTextNode(
      ` (${sum.entry_count} ${entryWord} · ${sumBillableDur} ${t('fakturerbar', 'billable')})`,
    ),
  );

  const wrap = document.createElement('div');
  wrap.className = 'table-wrap';
  const table = document.createElement('table');
  table.className = 'data-table';
  const thead = document.createElement('thead');
  const hRow = document.createElement('tr');
  for (const [heading, cls] of [
    [t('Prosjekt', 'Project'), ''],
    [t('Timer', 'Hours'), 'num'],
    [t('Fakturerbar', 'Billable'), 'num'],
  ]) {
    const th = document.createElement('th');
    if (cls) th.className = cls;
    th.textContent = heading;
    hRow.appendChild(th);
  }
  thead.appendChild(hRow);

  const tbody = document.createElement('tbody');
  for (const r of sum.by_project) {
    const tr = document.createElement('tr');
    const tdProj = document.createElement('td');
    tdProj.setAttribute('data-no-translate', '');
    tdProj.textContent = `${r.project_code} · ${r.project_name}`;

    const tdTot = document.createElement('td');
    tdTot.className = 'num';
    tdTot.textContent = formatDuration(
      resolveDurationSeconds(r.total_duration_seconds, r.total_hours),
    );

    const tdBill = document.createElement('td');
    tdBill.className = 'num';
    tdBill.textContent = formatDuration(
      resolveDurationSeconds(r.billable_duration_seconds, r.billable_hours),
    );

    tr.append(tdProj, tdTot, tdBill);
    tbody.appendChild(tr);
  }
  table.append(thead, tbody);
  wrap.appendChild(table);
  box.replaceChildren(totalLine, wrap);
}

/** Populate the clock, grid-add, and detailed-entry project selects and sync preset chips. */
export function populateWeekProjectSelects(projects: readonly SelfProject[]): void {
  const ids = ['clock-project', 'grid-add-project', 'qe-project'];
  for (const id of ids) {
    const sel = document.getElementById(id) as HTMLSelectElement | null;
    if (!sel) continue;
    const prev = sel.value;
    sel.replaceChildren();
    for (const p of projects) {
      const opt = document.createElement('option');
      opt.value = String(p.id);
      opt.setAttribute('data-no-translate', '');
      opt.textContent = `${p.code} · ${p.name}`;
      sel.appendChild(opt);
    }
    if (prev && projects.some((p) => String(p.id) === prev)) {
      sel.value = prev;
    }
  }
  const hint = document.getElementById('no-projects-hint');
  if (hint) hint.hidden = projects.length > 0;
  renderWeekPresetChips(projects, 'clock-project', 'clock-presets', 'clock-activity');
  renderWeekPresetChips(projects, 'qe-project', 'entry-presets', 'qe-activity', 'qe-billable');
}

/** Render clickable activity preset chips for the currently selected project. */
export function renderWeekPresetChips(
  projects: readonly SelfProject[],
  projectSelectId: string,
  containerId: string,
  activityInputId: string,
  billableId?: string,
): void {
  const sel = document.getElementById(projectSelectId) as HTMLSelectElement | null;
  const box = document.getElementById(containerId);
  if (!sel || !box) return;
  const proj = projects.find((p) => String(p.id) === sel.value);
  box.replaceChildren();
  if (!proj || proj.activities.length === 0) return;
  for (const act of proj.activities) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'chip';
    btn.setAttribute('data-no-translate', '');
    btn.textContent = act.name;
    btn.onclick = () => {
      const actInput = document.getElementById(activityInputId) as HTMLInputElement | null;
      if (actInput) actInput.value = act.name;
      if (billableId) {
        const billInput = document.getElementById(billableId) as HTMLInputElement | null;
        if (billInput) billInput.checked = act.default_billable;
      }
    };
    box.appendChild(btn);
  }
}
