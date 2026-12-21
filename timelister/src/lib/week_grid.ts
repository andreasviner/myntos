/**
 * Editable Monday-Sunday weekly timesheet grid (`Ukesskjema`) extracted from
 * `timelister/src/pages/index.astro`.
 *
 * Accepts both decimal hours (`7,5`) and `H:MM` (`1:20`) directly in grid cells,
 * sends `duration_minutes` for `H:MM` inputs so non-terminating durations never
 * suffer 2-decimal drift, and renders exact durations in row, daily, and weekly
 * totals.
 */

import {
  api,
  type EntryKind,
  type SelfProject,
  type SelfTimeEntry,
  type SelfWeeklyTimesheet,
} from './api';
import {
  entryKindLabel,
  escapeHtml,
  fmtShortDateNo,
  formatDuration,
  formatGridCellDuration,
  parseDurationInput,
  resolveDurationSeconds,
  weekdayShort,
} from './format';
import { t } from './i18n';

export interface GridRow {
  key: string;
  project_id: number;
  project_code: string;
  project_name: string;
  activity: string;
  entry_kind: EntryKind;
  billable: boolean;
  byDate: Record<string, SelfTimeEntry[]>;
}

export interface RenderWeekGridParams {
  companyId: number;
  weekly: SelfWeeklyTimesheet;
  projects: readonly SelfProject[];
  draftRows: readonly GridRow[];
  lockedWeek: boolean;
  headRow: HTMLElement;
  bodyEl: HTMLElement;
  footRow: HTMLElement;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onRefreshWeek: () => Promise<void>;
}

/** Group weekly entries + pending draft rows into displayable project/activity rows. */
export function buildGridRows(
  weekly: SelfWeeklyTimesheet,
  projects: readonly SelfProject[],
  draftRows: readonly GridRow[],
): GridRow[] {
  const map = new Map<string, GridRow>();
  for (const day of weekly.days) {
    for (const entry of day.entries) {
      const key = `${entry.project_id}|${entry.activity}|${entry.entry_kind}|${entry.billable}`;
      let row = map.get(key);
      if (!row) {
        row = {
          key,
          project_id: entry.project_id,
          project_code: entry.project_code,
          project_name: entry.project_name,
          activity: entry.activity,
          entry_kind: entry.entry_kind,
          billable: entry.billable,
          byDate: {},
        };
        map.set(key, row);
      }
      (row.byDate[day.worked_on] ??= []).push(entry);
    }
  }
  for (const dr of draftRows) {
    if (!map.has(dr.key)) map.set(dr.key, { ...dr, byDate: {} });
  }
  if (map.size === 0 && projects.length > 0) {
    const first = projects[0];
    const defaultAct = first.activities[0]?.name ?? t('Arbeid', 'Work');
    const key = `${first.id}|${defaultAct}|normal|true`;
    map.set(key, {
      key,
      project_id: first.id,
      project_code: first.code,
      project_name: first.name,
      activity: defaultAct,
      entry_kind: 'normal',
      billable: true,
      byDate: {},
    });
  }
  return Array.from(map.values());
}

/** Render the weekly grid header, editable day cells, row sums, and daily/weekly totals. */
export function renderWeekGrid(params: RenderWeekGridParams): void {
  const { companyId, weekly, projects, draftRows, lockedWeek } = params;

  params.headRow.innerHTML =
    `<th class="sticky-col">${escapeHtml(t('Prosjekt / aktivitet', 'Project / activity'))}</th>` +
    weekly.days
      .map(
        (d, idx) =>
          `<th class="day-col ${d.is_public_holiday ? 'is-holiday' : ''}" title="${escapeHtml(d.holiday_name ?? '')}">
            <div>${weekdayShort(idx)}</div>
            <div class="day-sub">${fmtShortDateNo(d.worked_on)}${d.is_public_holiday ? ' ★' : ''}</div>
          </th>`,
      )
      .join('') +
    `<th class="num">${escapeHtml(t('Sum', 'Total'))}</th>`;

  const rows = buildGridRows(weekly, projects, draftRows);
  params.bodyEl.replaceChildren();

  for (const row of rows) {
    const tr = document.createElement('tr');
    let rowTotalSeconds = 0;

    const labelTd = document.createElement('td');
    labelTd.className = 'sticky-col';
    labelTd.innerHTML = `
      <div class="row-proj" data-no-translate>${escapeHtml(row.project_code)} · ${escapeHtml(row.project_name)}</div>
      <div class="row-meta"><span data-no-translate>${escapeHtml(row.activity)}</span> · ${escapeHtml(entryKindLabel(row.entry_kind))}${row.billable ? '' : escapeHtml(t(' · Ikke fakturerbar', ' · Non-billable'))}</div>
    `;
    tr.appendChild(labelTd);

    for (const [dayIdx, day] of weekly.days.entries()) {
      const cellEntries = row.byDate[day.worked_on] ?? [];
      const cellSeconds = cellEntries.reduce(
        (acc, item) => acc + resolveDurationSeconds(item.duration_seconds, item.hours),
        0,
      );
      rowTotalSeconds += cellSeconds;
      const anyLocked = lockedWeek || cellEntries.some((item) => item.locked);
      const multiEntry = cellEntries.length > 1;

      const td = document.createElement('td');
      td.className = `day-cell${day.is_public_holiday ? ' is-holiday' : ''}`;

      const input = document.createElement('input');
      input.type = 'text';
      input.inputMode = 'text';
      input.className = 'grid-cell-input num';
      input.dataset.rowKey = row.key;
      input.dataset.workedOn = day.worked_on;
      input.setAttribute(
        'aria-label',
        `${row.project_name}, ${row.activity}, ${weekdayShort(dayIdx)} ${fmtShortDateNo(day.worked_on)}`,
      );
      const prevStr = formatGridCellDuration(cellSeconds);
      input.value = prevStr;
      input.placeholder = '0';
      input.disabled = anyLocked || multiEntry;
      if (anyLocked) {
        input.title = t('Låst (godkjent eller fakturert)', 'Locked (approved or invoiced)');
      } else if (multiEntry) {
        input.title = t(
          'Flere registreringer denne dagen. Rediger i listen under',
          'Multiple entries on this day. Edit in the list below',
        );
      } else if (cellSeconds > 0) {
        input.title = formatDuration(cellSeconds);
      }

      input.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter') input.blur();
      });

      input.addEventListener('blur', async () => {
        const raw = input.value.trim();
        if (raw === prevStr || (raw === '' && cellSeconds === 0)) return;
        const parsed =
          raw === '' ? ({ ok: true, kind: 'zero' } as const) : parseDurationInput(raw, { allowZero: true });
        if (!parsed.ok) {
          const errMsg =
            parsed.reason === 'minutes_range'
              ? t(
                  'Minutter i varighet (TT:MM) må være mellom 00 og 59.',
                  'Minutes in duration (HH:MM) must be between 00 and 59.',
                )
              : t(
                  'Ugyldig varighet. Skriv desimaltimer eller TT:MM mellom 0 og 24 (f.eks. 7,5 eller 1:20).',
                  'Invalid duration. Enter decimal hours or HH:MM between 0 and 24 (e.g. 7.5 or 1:20).',
                );
          params.onShowBanner(errMsg, 'err');
          input.value = prevStr;
          return;
        }
        try {
          if (cellEntries.length === 1) {
            if (parsed.kind === 'zero') {
              await api.deleteMyEntry(companyId, cellEntries[0].id);
            } else if (parsed.kind === 'hhmm') {
              await api.updateMyEntry(companyId, cellEntries[0].id, {
                duration_minutes: parsed.durationMinutes,
              });
            } else {
              await api.updateMyEntry(companyId, cellEntries[0].id, { hours: parsed.hours });
            }
          } else if (cellEntries.length === 0 && parsed.kind !== 'zero') {
            await api.createMyEntry(companyId, {
              project_id: row.project_id,
              worked_on: day.worked_on,
              ...(parsed.kind === 'hhmm'
                ? { duration_minutes: parsed.durationMinutes }
                : { hours: parsed.hours }),
              activity: row.activity || t('Arbeid', 'Work'),
              entry_kind: row.entry_kind,
              billable: row.billable,
            });
          }
          await params.onRefreshWeek();
        } catch (err) {
          params.onShowBanner(
            err instanceof Error ? err.message : t('Kunne ikke lagre timer.', 'Could not save hours.'),
            'err',
          );
          input.value = prevStr;
        }
      });

      td.appendChild(input);
      tr.appendChild(td);
    }

    const sumTd = document.createElement('td');
    sumTd.className = 'num row-sum-cell';
    sumTd.textContent = formatDuration(rowTotalSeconds);
    tr.appendChild(sumTd);
    params.bodyEl.appendChild(tr);
  }

  const weekTotalSeconds = resolveDurationSeconds(
    weekly.total_worked_duration_seconds,
    weekly.total_worked_hours,
  );
  params.footRow.innerHTML =
    `<td class="sticky-col"><strong>${escapeHtml(t('Sum per dag', 'Daily total'))}</strong></td>` +
    weekly.days
      .map((d) => {
        const daySec = resolveDurationSeconds(d.total_worked_duration_seconds, d.total_worked_hours);
        return `<td class="day-total num"><strong>${escapeHtml(formatDuration(daySec))}</strong></td>`;
      })
      .join('') +
    `<td class="num row-sum-cell"><strong>${escapeHtml(formatDuration(weekTotalSeconds))}</strong></td>`;
}
