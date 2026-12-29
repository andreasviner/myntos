/**
 * Editable Monday-Sunday weekly timesheet grid (`Ukesskjema`) extracted from
 * `timelister/src/pages/index.astro`.
 *
 * Accepts both decimal hours (`7,5`) and `H:MM` (`1:20`) directly in grid cells,
 * sends `duration_minutes` for `H:MM` inputs so non-terminating durations never
 * suffer 2-decimal drift, and renders exact durations in row, daily, and weekly
 * totals.
 *
 * Live-input preservation: when saving Monday finishes while the user is already
 * typing in Tuesday, existing `<input>` elements for the same week are patched in
 * place instead of torn down so focused, dirty, or in-flight cells never lose
 * typed characters or caret position.
 */

import {
  api,
  errorMessage,
  type EntryKind,
  type SelfProject,
  type SelfTimeEntry,
  type SelfWeeklyTimesheet,
} from './api';
import {
  entryKindLabel,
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

interface CellBinding {
  companyId: number;
  row: GridRow;
  workedOn: string;
  cellEntries: SelfTimeEntry[];
  cellSeconds: number;
  serverStr: string;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onRefreshWeek: () => Promise<void>;
}

const cellBindings = new WeakMap<HTMLInputElement, CellBinding>();
const savingInputs = new WeakSet<HTMLInputElement>();
let isPatchingGrid = false;

function cellCoordKey(rowKey: string, workedOn: string): string {
  return `${rowKey}\u0000${workedOn}`;
}

export function gridRowKey(
  projectId: number,
  activity: string,
  entryKind: EntryKind,
  billable: boolean,
): string {
  return `${projectId}|${activity}|${entryKind}|${billable}`;
}

/** Group weekly entries + pending draft rows into displayable project/activity rows. */
function buildGridRows(
  weekly: SelfWeeklyTimesheet,
  projects: readonly SelfProject[],
  draftRows: readonly GridRow[],
): GridRow[] {
  const map = new Map<string, GridRow>();
  for (const day of weekly.days) {
    for (const entry of day.entries) {
      const key = gridRowKey(entry.project_id, entry.activity, entry.entry_kind, entry.billable);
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
    const defaultBillable = first.activities[0]?.default_billable ?? true;
    const key = gridRowKey(first.id, defaultAct, 'normal', defaultBillable);
    map.set(key, {
      key,
      project_id: first.id,
      project_code: first.code,
      project_name: first.name,
      activity: defaultAct,
      entry_kind: 'normal',
      billable: defaultBillable,
      byDate: {},
    });
  }
  return Array.from(map.values());
}

function createGridInput(
  rowKey: string,
  workedOn: string,
  binding: CellBinding,
): HTMLInputElement {
  const input = document.createElement('input');
  input.type = 'text';
  input.inputMode = 'text';
  input.className = 'grid-cell-input num';
  input.dataset.rowKey = rowKey;
  input.dataset.workedOn = workedOn;
  input.placeholder = '0';
  cellBindings.set(input, binding);

  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') input.blur();
  });

  const saveCell = async (): Promise<void> => {
    if (isPatchingGrid) return;
    if (savingInputs.has(input)) return;

    let anyWriteSucceeded = false;
    let lastBinding: CellBinding | undefined;

    while (true) {
      const current = cellBindings.get(input);
      if (!current || savingInputs.has(input)) break;
      lastBinding = current;

      const raw = input.value.trim();
      if (raw === current.serverStr || (raw === '' && current.cellSeconds === 0)) break;
      const parsed =
        raw === ''
          ? ({ ok: true, kind: 'zero' } as const)
          : parseDurationInput(raw, { allowZero: true });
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
        current.onShowBanner(errMsg, 'err');
        input.value = current.serverStr;
        break;
      }
      if (current.cellEntries.length === 0 && parsed.kind === 'zero') {
        input.value = current.serverStr;
        break;
      }

      savingInputs.add(input);
      const prevServerStr = current.serverStr;
      let valueChangedDuringSave = false;
      try {
        let nextEntries: SelfTimeEntry[] = current.cellEntries;
        let nextSeconds = current.cellSeconds;
        const parsedSeconds = parsed.kind === 'zero' ? 0 : parsed.durationSeconds;

        if (current.cellEntries.length === 1) {
          if (parsed.kind === 'zero') {
            await api.deleteMyEntry(current.companyId, current.cellEntries[0].id);
            nextEntries = [];
            nextSeconds = 0;
          } else {
            const updated =
              parsed.kind === 'hhmm'
                ? await api.updateMyEntry(current.companyId, current.cellEntries[0].id, {
                    duration_minutes: parsed.durationMinutes,
                  })
                : await api.updateMyEntry(current.companyId, current.cellEntries[0].id, {
                    hours: parsed.hours,
                  });
            nextEntries = [updated];
            nextSeconds =
              updated?.duration_seconds != null || updated?.hours != null
                ? resolveDurationSeconds(updated.duration_seconds, updated.hours)
                : parsedSeconds;
          }
        } else if (current.cellEntries.length === 0 && parsed.kind !== 'zero') {
          const created = await api.createMyEntry(current.companyId, {
            project_id: current.row.project_id,
            worked_on: current.workedOn,
            ...(parsed.kind === 'hhmm'
              ? { duration_minutes: parsed.durationMinutes }
              : { hours: parsed.hours }),
            activity: current.row.activity || t('Arbeid', 'Work'),
            entry_kind: current.row.entry_kind,
            billable: current.row.billable,
          });
          nextEntries = [created];
          nextSeconds =
            created?.duration_seconds != null || created?.hours != null
              ? resolveDurationSeconds(created.duration_seconds, created.hours)
              : parsedSeconds;
        }

        // Write succeeded on the server: commit entries, duration, and serverStr on
        // the latest live binding BEFORE releasing savingInputs so immediate follow-up
        // edits (or edits after a failed refresh) never duplicate, no-op, or 404.
        const latest = cellBindings.get(input);
        if (latest) {
          latest.cellEntries = nextEntries;
          latest.cellSeconds = nextSeconds;
          latest.serverStr = raw;
          lastBinding = latest;
        }
        anyWriteSucceeded = true;
        valueChangedDuringSave = input.value.trim() !== raw;
      } catch (err) {
        current.onShowBanner(
          errorMessage(err, t('Kunne ikke lagre timer.', 'Could not save hours.')),
          'err',
        );
        valueChangedDuringSave = input.value.trim() !== raw;
        if (!valueChangedDuringSave && document.activeElement !== input) {
          const latest = cellBindings.get(input);
          input.value = latest ? latest.serverStr : prevServerStr;
        }
      } finally {
        savingInputs.delete(input);
      }

      if (
        valueChangedDuringSave &&
        input.isConnected &&
        document.activeElement !== input
      ) {
        continue;
      }
      break;
    }

    if (!anyWriteSucceeded) return;
    const refreshBinding = cellBindings.get(input) ?? lastBinding;
    if (!refreshBinding) return;

    try {
      await refreshBinding.onRefreshWeek();
    } catch {
      refreshBinding.onShowBanner(
        t(
          'Timene ble lagret, men ukesoversikten kunne ikke oppdateres. Last siden på nytt.',
          'Hours were saved, but the weekly view could not be refreshed. Reload the page.',
        ),
        'warn',
      );
    }
  };

  input.addEventListener('blur', () => saveCell());

  return input;
}

/**
 * Decide whether an existing cell input should keep its current live DOM value
 * instead of being overwritten by a background refresh response.
 */
function shouldPreserveLiveInputValue(
  input: HTMLInputElement,
  binding: CellBinding | undefined,
): boolean {
  if (!binding) return false;
  if (savingInputs.has(input)) return true;
  const isFocused = typeof document !== 'undefined' && document.activeElement === input;
  const isDirty = input.value.trim() !== binding.serverStr;
  return isFocused || isDirty;
}

function populateRowLabelCell(td: HTMLTableCellElement, row: GridRow): void {
  const projDiv = document.createElement('div');
  projDiv.className = 'row-proj';
  projDiv.setAttribute('data-no-translate', '');
  projDiv.textContent = `${row.project_code} · ${row.project_name}`;

  const metaDiv = document.createElement('div');
  metaDiv.className = 'row-meta';
  const actSpan = document.createElement('span');
  actSpan.setAttribute('data-no-translate', '');
  actSpan.textContent = row.activity;
  const suffix = `${entryKindLabel(row.entry_kind)}${row.billable ? '' : t(' · Ikke fakturerbar', ' · Non-billable')}`;
  metaDiv.appendChild(actSpan);
  metaDiv.appendChild(document.createTextNode(` · ${suffix}`));

  td.replaceChildren(projDiv, metaDiv);
}

/** Render the weekly grid header, editable day cells, row sums, and daily/weekly totals. */
export function renderWeekGrid(params: RenderWeekGridParams): void {
  const { companyId, weekly, projects, draftRows, lockedWeek } = params;

  const headCells: HTMLTableCellElement[] = [];
  const stickyTh = document.createElement('th');
  stickyTh.className = 'sticky-col';
  stickyTh.textContent = t('Prosjekt / aktivitet', 'Project / activity');
  headCells.push(stickyTh);

  weekly.days.forEach((d, idx) => {
    const th = document.createElement('th');
    th.className = `day-col${d.is_public_holiday ? ' is-holiday' : ''}`;
    th.title = d.holiday_name ?? '';
    const dayName = document.createElement('div');
    dayName.textContent = weekdayShort(idx);
    const daySub = document.createElement('div');
    daySub.className = 'day-sub';
    daySub.textContent = `${fmtShortDateNo(d.worked_on)}${d.is_public_holiday ? ' ★' : ''}`;
    th.appendChild(dayName);
    th.appendChild(daySub);
    headCells.push(th);
  });

  const sumTh = document.createElement('th');
  sumTh.className = 'num';
  sumTh.textContent = t('Sum', 'Total');
  headCells.push(sumTh);
  params.headRow.replaceChildren(...headCells);

  const rows = buildGridRows(weekly, projects, draftRows);
  const sameWeekContext =
    params.bodyEl.dataset.companyId === String(companyId) &&
    params.bodyEl.dataset.weekStart === weekly.week_start;

  // Reuse existing cell inputs for the same company + week so focused or
  // unsaved inputs are never destroyed or clobbered while another cell's save
  // finishes in the background.
  const existingInputs = new Map<string, HTMLInputElement>();
  const existingRows = new Map<string, HTMLTableRowElement>();
  if (sameWeekContext) {
    for (const tr of Array.from(params.bodyEl.querySelectorAll<HTMLTableRowElement>('tr[data-row-key]'))) {
      const rk = tr.dataset.rowKey;
      if (rk) existingRows.set(rk, tr);
    }
    for (const inp of Array.from(params.bodyEl.querySelectorAll<HTMLInputElement>('input.grid-cell-input'))) {
      const rk = inp.dataset.rowKey;
      const wo = inp.dataset.workedOn;
      if (rk && wo) existingInputs.set(cellCoordKey(rk, wo), inp);
    }
  }

  params.bodyEl.dataset.companyId = String(companyId);
  params.bodyEl.dataset.weekStart = weekly.week_start;

  const canPatchInPlace =
    sameWeekContext &&
    existingRows.size === rows.length &&
    rows.every((r, idx) => params.bodyEl.children[idx] === existingRows.get(r.key));

  // When rebuilding rows (`!canPatchInPlace`), capture active focus and guard
  // BEFORE relocating any reused `<input>` into detached `<td>` nodes. Moving a
  // focused input out of the live DOM synchronously blurs it in browsers, which
  // would otherwise fire a premature blur-save mid-keystroke and drop focus.
  const activeBefore =
    !canPatchInPlace && typeof document !== 'undefined'
      ? (document.activeElement as HTMLInputElement | null)
      : null;
  const selStart = activeBefore?.selectionStart ?? null;
  const selEnd = activeBefore?.selectionEnd ?? null;
  const nextTrs: HTMLTableRowElement[] = [];

  if (!canPatchInPlace) isPatchingGrid = true;
  try {
    for (const row of rows) {
      const existingTr = canPatchInPlace ? existingRows.get(row.key) : undefined;
      const tr = existingTr ?? document.createElement('tr');
      tr.dataset.rowKey = row.key;
      let rowTotalSeconds = 0;

      if (!existingTr) {
        const labelTd = document.createElement('td');
        labelTd.className = 'sticky-col';
        populateRowLabelCell(labelTd, row);
        tr.appendChild(labelTd);
      } else {
        const labelTd = existingTr.firstElementChild as HTMLTableCellElement | null;
        if (labelTd) populateRowLabelCell(labelTd, row);
      }

      for (const [dayIdx, day] of weekly.days.entries()) {
        const cellEntries = row.byDate[day.worked_on] ?? [];
        const cellSeconds = cellEntries.reduce(
          (acc, item) => acc + resolveDurationSeconds(item.duration_seconds, item.hours),
          0,
        );
        rowTotalSeconds += cellSeconds;
        const anyLocked = lockedWeek || cellEntries.some((item) => item.locked);
        const multiEntry = cellEntries.length > 1;
        const prevStr = formatGridCellDuration(cellSeconds);

        const coord = cellCoordKey(row.key, day.worked_on);
        const reusedInput = existingInputs.get(coord);
        const prevBinding = reusedInput ? cellBindings.get(reusedInput) : undefined;
        const preserveLive = reusedInput
          ? shouldPreserveLiveInputValue(reusedInput, prevBinding)
          : false;

        const binding: CellBinding = {
          companyId,
          row,
          workedOn: day.worked_on,
          cellEntries,
          cellSeconds,
          serverStr: prevStr,
          onShowBanner: params.onShowBanner,
          onRefreshWeek: params.onRefreshWeek,
        };

        const input = reusedInput ?? createGridInput(row.key, day.worked_on, binding);
        cellBindings.set(input, binding);

        input.setAttribute(
          'aria-label',
          `${row.project_name}, ${row.activity}, ${weekdayShort(dayIdx)} ${fmtShortDateNo(day.worked_on)}`,
        );
        if (!preserveLive || anyLocked || multiEntry) {
          input.value = prevStr;
        }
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
        } else {
          input.title = '';
        }

        if (!existingTr) {
          const td = document.createElement('td');
          td.className = `day-cell${day.is_public_holiday ? ' is-holiday' : ''}`;
          td.appendChild(input);
          tr.appendChild(td);
        }
      }

      if (!existingTr) {
        const sumTd = document.createElement('td');
        sumTd.className = 'num row-sum-cell';
        sumTd.textContent = formatDuration(rowTotalSeconds);
        tr.appendChild(sumTd);
        nextTrs.push(tr);
      } else {
        const sumTd = existingTr.lastElementChild as HTMLTableCellElement | null;
        if (sumTd) sumTd.textContent = formatDuration(rowTotalSeconds);
      }
    }

    if (!canPatchInPlace) {
      params.bodyEl.replaceChildren(...nextTrs);
      if (activeBefore && !activeBefore.disabled && params.bodyEl.contains(activeBefore)) {
        activeBefore.focus({ preventScroll: true });
        if (selStart !== null && selEnd !== null && typeof activeBefore.setSelectionRange === 'function') {
          try {
            activeBefore.setSelectionRange(selStart, selEnd);
          } catch {
            // Non-selectable input state
          }
        }
      }
    }
  } finally {
    if (!canPatchInPlace) isPatchingGrid = false;
  }

  const weekTotalSeconds = resolveDurationSeconds(
    weekly.total_worked_duration_seconds,
    weekly.total_worked_hours,
  );
  const footCells: HTMLTableCellElement[] = [];
  const footLabel = document.createElement('td');
  footLabel.className = 'sticky-col';
  const footLabelStrong = document.createElement('strong');
  footLabelStrong.textContent = t('Sum per dag', 'Daily total');
  footLabel.appendChild(footLabelStrong);
  footCells.push(footLabel);

  for (const d of weekly.days) {
    const daySec = resolveDurationSeconds(d.total_worked_duration_seconds, d.total_worked_hours);
    const td = document.createElement('td');
    td.className = 'day-total num';
    const strong = document.createElement('strong');
    strong.textContent = formatDuration(daySec);
    td.appendChild(strong);
    footCells.push(td);
  }

  const totalTd = document.createElement('td');
  totalTd.className = 'num row-sum-cell';
  const totalStrong = document.createElement('strong');
  totalStrong.textContent = formatDuration(weekTotalSeconds);
  totalTd.appendChild(totalStrong);
  footCells.push(totalTd);

  params.footRow.replaceChildren(...footCells);
}
