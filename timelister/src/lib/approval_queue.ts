/**
 * Approval queue sorting, pagination, and rendering for `timelister/src/pages/godkjenning.astro`.
 *
 * Waiting-for-approval (`innsendt`) periods are always sorted ahead of
 * historical rows and included in full so managers never miss pending
 * timesheets even when historical rows exceed the default 40-row page size.
 */

import { api, type ManagerTimesheetPeriod } from './api';
import { refreshAfterWrite } from './async_guards';
import { fmtDateNo, fmtDurationOrHours, periodStatusLabel } from './format';
import { t } from './i18n';

export const QUEUE_PAGE_SIZE = 40;

export interface QueueSliceResult {
  ordered: ManagerTimesheetPeriod[];
  visible: ManagerTimesheetPeriod[];
  pendingCount: number;
  totalCount: number;
  hiddenCount: number;
}

/**
 * Sort waiting (`innsendt`) periods first (preserving relative server order
 * within each group) and return the slice to render for `visibleLimit`.
 *
 * Every pending (`innsendt`) period is always included in `visible` even when
 * `pendingCount > visibleLimit`, so the badge count and visible waiting rows
 * never disagree.
 */
export function selectApprovalQueueSlice(
  periods: readonly ManagerTimesheetPeriod[],
  visibleLimit: number,
): QueueSliceResult {
  const pending: ManagerTimesheetPeriod[] = [];
  const other: ManagerTimesheetPeriod[] = [];
  for (const p of periods) {
    if (p.status === 'innsendt') pending.push(p);
    else other.push(p);
  }
  const ordered = [...pending, ...other];
  const effectiveLimit = Math.max(visibleLimit, pending.length);
  const visible = ordered.slice(0, effectiveLimit);
  return {
    ordered,
    visible,
    pendingCount: pending.length,
    totalCount: ordered.length,
    hiddenCount: Math.max(0, ordered.length - visible.length),
  };
}

export interface RenderApprovalQueueParams {
  companyId: number;
  periods: readonly ManagerTimesheetPeriod[];
  visibleLimit: number;
  bodyEl: HTMLElement;
  footerEl: HTMLElement;
  pendingBadgeEl: HTMLElement;
  bulkBtnEl: HTMLButtonElement;
  selectAllCheckboxEl: HTMLInputElement;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onReloadQueueAndWeek: () => Promise<void>;
  onOpenRejectDialog: (period: ManagerTimesheetPeriod) => void;
  onOpenPayrollDialog: (period: ManagerTimesheetPeriod) => void;
  onChangeVisibleLimit: (nextLimit: number) => void;
}

export function renderApprovalQueue(params: RenderApprovalQueueParams): void {
  const {
    companyId,
    periods,
    visibleLimit,
    bodyEl,
    footerEl,
    pendingBadgeEl,
    bulkBtnEl,
    selectAllCheckboxEl,
  } = params;
  const slice = selectApprovalQueueSlice(periods, visibleLimit);

  pendingBadgeEl.textContent = String(slice.pendingCount);
  pendingBadgeEl.hidden = slice.pendingCount === 0;
  selectAllCheckboxEl.checked = false;

  if (slice.totalCount === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 6;
    td.className = 'muted';
    td.textContent = t('Ingen innsendte timelister ennå.', 'No submitted timesheets yet.');
    tr.appendChild(td);
    bodyEl.replaceChildren(tr);
    footerEl.hidden = true;
    footerEl.replaceChildren();
    bulkBtnEl.disabled = true;
    bulkBtnEl.textContent = t('Godkjenn valgte', 'Approve selected');
    return;
  }

  const updateBulkBtn = () => {
    const checked = Array.from(bodyEl.querySelectorAll<HTMLInputElement>('.chk-period:checked'));
    bulkBtnEl.disabled = checked.length === 0;
    bulkBtnEl.textContent =
      checked.length > 0
        ? t(`Godkjenn valgte (${checked.length})`, `Approve selected (${checked.length})`)
        : t('Godkjenn valgte', 'Approve selected');
  };

  bodyEl.replaceChildren(
    ...slice.visible.map((p) => {
      const canApprove = p.status === 'innsendt';
      const canTransfer = p.status === 'godkjent' && p.employee_id !== null;
      const periodLabel = `${fmtDateNo(p.period_start)} – ${fmtDateNo(p.period_end)}`;

      const tr = document.createElement('tr');

      const tdChk = document.createElement('td');
      if (canApprove) {
        const chk = document.createElement('input');
        chk.type = 'checkbox';
        chk.className = 'chk-period';
        chk.value = String(p.id);
        chk.setAttribute(
          'aria-label',
          t(
            `Velg ${p.employee_name} (${periodLabel})`,
            `Select ${p.employee_name} (${periodLabel})`,
          ),
        );
        chk.onchange = updateBulkBtn;
        tdChk.appendChild(chk);
      }

      const tdPerson = document.createElement('td');
      const nameStrong = document.createElement('strong');
      nameStrong.setAttribute('data-no-translate', '');
      nameStrong.textContent = p.employee_name;
      tdPerson.appendChild(nameStrong);
      if (p.employee_id === null) {
        tdPerson.appendChild(document.createTextNode(' '));
        const ext = document.createElement('span');
        ext.className = 'badge';
        ext.textContent = t('Ekstern', 'External');
        tdPerson.appendChild(ext);
      }

      const tdPeriod = document.createElement('td');
      tdPeriod.className = 'mono-cell';
      tdPeriod.textContent = periodLabel;

      const tdHours = document.createElement('td');
      tdHours.className = 'num';
      const hrsStrong = document.createElement('strong');
      hrsStrong.textContent = fmtDurationOrHours(
        p.hours.total_worked_duration_seconds,
        p.hours.total_worked_hours,
      );
      tdHours.appendChild(hrsStrong);

      const tdStatus = document.createElement('td');
      const statusBadge = document.createElement('span');
      statusBadge.className = `badge ${
        p.status === 'godkjent' || p.status === 'overfort_lonn'
          ? 'badge-ok'
          : p.status === 'avvist'
            ? 'badge-err'
            : 'badge-warn'
      }`;
      statusBadge.textContent = periodStatusLabel(p.status);
      tdStatus.appendChild(statusBadge);

      const tdActions = document.createElement('td');
      tdActions.className = 'actions-col';
      const rowActions = document.createElement('div');
      rowActions.className = 'row-actions';

      if (canApprove) {
        const appBtn = document.createElement('button');
        appBtn.className = 'btn btn-primary btn-sm';
        appBtn.type = 'button';
        appBtn.textContent = t('Godkjenn', 'Approve');
        appBtn.onclick = async () => {
          const idle = appBtn.textContent ?? '';
          appBtn.disabled = true;
          appBtn.textContent = t('Godkjenner …', 'Approving …');
          try {
            await api.approvePeriod(companyId, p.id);
          } catch (err) {
            params.onShowBanner(
              err instanceof Error
                ? err.message
                : t('Kunne ikke godkjenne timelisten.', 'Could not approve timesheet.'),
              'err',
            );
            appBtn.disabled = false;
            appBtn.textContent = idle;
            return;
          }
          const okMsg = t('Timelisten ble godkjent.', 'The timesheet was approved.');
          params.onShowBanner(okMsg);
          await refreshAfterWrite(params.onReloadQueueAndWeek, params.onShowBanner, okMsg);
        };

        const rejBtn = document.createElement('button');
        rejBtn.className = 'btn btn-ghost btn-sm';
        rejBtn.type = 'button';
        rejBtn.textContent = t('Avvis', 'Reject');
        rejBtn.onclick = () => {
          params.onOpenRejectDialog(p);
        };

        rowActions.append(appBtn, rejBtn);
      }

      if (canTransfer) {
        const payBtn = document.createElement('button');
        payBtn.className = 'btn btn-gold btn-sm';
        payBtn.type = 'button';
        payBtn.textContent = t('Overfør til lønn', 'Transfer to payroll');
        payBtn.onclick = () => {
          params.onOpenPayrollDialog(p);
        };
        rowActions.appendChild(payBtn);
      }

      tdActions.appendChild(rowActions);
      tr.append(tdChk, tdPerson, tdPeriod, tdHours, tdStatus, tdActions);
      return tr;
    }),
  );

  if (slice.hiddenCount > 0) {
    footerEl.hidden = false;
    const summarySpan = document.createElement('span');
    summarySpan.className = 'muted-sm';
    summarySpan.textContent = t(
      `Viser ${slice.visible.length} av ${slice.totalCount} timelister (${slice.hiddenCount} eldre ikke vist ennå).`,
      `Showing ${slice.visible.length} of ${slice.totalCount} timesheets (${slice.hiddenCount} older not shown yet).`,
    );
    const nextChunk = Math.min(QUEUE_PAGE_SIZE, slice.hiddenCount);
    const actionsDiv = document.createElement('div');
    actionsDiv.className = 'row-actions';

    const moreBtn = document.createElement('button');
    moreBtn.type = 'button';
    moreBtn.className = 'btn btn-ghost btn-sm';
    moreBtn.textContent = t(`Vis ${nextChunk} flere`, `Show ${nextChunk} more`);
    moreBtn.onclick = () => {
      params.onChangeVisibleLimit(slice.visible.length + QUEUE_PAGE_SIZE);
    };

    const allBtn = document.createElement('button');
    allBtn.type = 'button';
    allBtn.className = 'btn btn-ghost btn-sm';
    allBtn.textContent = t(`Vis alle (${slice.totalCount})`, `Show all (${slice.totalCount})`);
    allBtn.onclick = () => {
      params.onChangeVisibleLimit(slice.totalCount);
    };

    actionsDiv.append(moreBtn, allBtn);
    footerEl.replaceChildren(summarySpan, actionsDiv);
  } else {
    footerEl.hidden = true;
    footerEl.replaceChildren();
  }

  updateBulkBtn();
}
