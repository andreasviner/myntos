/**
 * Approval queue sorting, pagination, and rendering for `timelister/src/pages/godkjenning.astro`.
 *
 * Waiting-for-approval (`innsendt`) periods are always sorted ahead of
 * historical rows and included in full so managers never miss pending
 * timesheets even when historical rows exceed the default 40-row page size.
 */

import { api, type ManagerTimesheetPeriod } from './api';
import { refreshAfterWrite } from './async_guards';
import { escapeHtml, fmtDateNo, fmtDurationOrHours, periodStatusLabel } from './format';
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
    bodyEl.innerHTML = `<tr><td colspan="6" class="muted">${escapeHtml(t('Ingen innsendte timelister ennå.', 'No submitted timesheets yet.'))}</td></tr>`;
    footerEl.hidden = true;
    footerEl.replaceChildren();
    bulkBtnEl.disabled = true;
    bulkBtnEl.textContent = t('Godkjenn valgte', 'Approve selected');
    return;
  }

  bodyEl.innerHTML = slice.visible
    .map((p) => {
      const canApprove = p.status === 'innsendt';
      const canTransfer = p.status === 'godkjent' && p.employee_id !== null;
      const periodLabel = `${fmtDateNo(p.period_start)} – ${fmtDateNo(p.period_end)}`;
      return `
        <tr>
          <td>${canApprove ? `<input type="checkbox" class="chk-period" value="${p.id}" aria-label="${escapeHtml(t(`Velg ${p.employee_name} (${periodLabel})`, `Select ${p.employee_name} (${periodLabel})`))}" />` : ''}</td>
          <td><strong data-no-translate>${escapeHtml(p.employee_name)}</strong>${p.employee_id === null ? ` <span class="badge">${escapeHtml(t('Ekstern', 'External'))}</span>` : ''}</td>
          <td class="mono-cell">${periodLabel}</td>
          <td class="num"><strong>${escapeHtml(fmtDurationOrHours(p.hours.total_worked_duration_seconds, p.hours.total_worked_hours))}</strong></td>
          <td><span class="badge ${p.status === 'godkjent' || p.status === 'overfort_lonn' ? 'badge-ok' : p.status === 'avvist' ? 'badge-err' : 'badge-warn'}">${escapeHtml(periodStatusLabel(p.status))}</span></td>
          <td class="actions-col">
            <div class="row-actions">
              ${canApprove ? `<button class="btn btn-primary btn-sm" type="button" data-app="${p.id}">${escapeHtml(t('Godkjenn', 'Approve'))}</button> <button class="btn btn-ghost btn-sm" type="button" data-rej="${p.id}">${escapeHtml(t('Avvis', 'Reject'))}</button>` : ''}
              ${canTransfer ? `<button class="btn btn-gold btn-sm" type="button" data-pay="${p.id}">${escapeHtml(t('Overfør til lønn', 'Transfer to payroll'))}</button>` : ''}
            </div>
          </td>
        </tr>
      `;
    })
    .join('');

  if (slice.hiddenCount > 0) {
    footerEl.hidden = false;
    const summaryText = t(
      `Viser ${slice.visible.length} av ${slice.totalCount} timelister (${slice.hiddenCount} eldre ikke vist ennå).`,
      `Showing ${slice.visible.length} of ${slice.totalCount} timesheets (${slice.hiddenCount} older not shown yet).`,
    );
    const nextChunk = Math.min(QUEUE_PAGE_SIZE, slice.hiddenCount);
    footerEl.innerHTML =
      `<span class="muted-sm">${escapeHtml(summaryText)}</span>` +
      `<div class="row-actions">` +
      `<button type="button" class="btn btn-ghost btn-sm" data-queue-more>${escapeHtml(t(`Vis ${nextChunk} flere`, `Show ${nextChunk} more`))}</button>` +
      `<button type="button" class="btn btn-ghost btn-sm" data-queue-all>${escapeHtml(t(`Vis alle (${slice.totalCount})`, `Show all (${slice.totalCount})`))}</button>` +
      `</div>`;
    footerEl.querySelector<HTMLButtonElement>('[data-queue-more]')!.onclick = () => {
      params.onChangeVisibleLimit(slice.visible.length + QUEUE_PAGE_SIZE);
    };
    footerEl.querySelector<HTMLButtonElement>('[data-queue-all]')!.onclick = () => {
      params.onChangeVisibleLimit(slice.totalCount);
    };
  } else {
    footerEl.hidden = true;
    footerEl.replaceChildren();
  }

  const updateBulkBtn = () => {
    const checked = Array.from(bodyEl.querySelectorAll<HTMLInputElement>('.chk-period:checked'));
    bulkBtnEl.disabled = checked.length === 0;
    bulkBtnEl.textContent =
      checked.length > 0
        ? t(`Godkjenn valgte (${checked.length})`, `Approve selected (${checked.length})`)
        : t('Godkjenn valgte', 'Approve selected');
  };
  bodyEl.querySelectorAll<HTMLInputElement>('.chk-period').forEach((c) => {
    c.onchange = updateBulkBtn;
  });
  updateBulkBtn();

  bodyEl.querySelectorAll<HTMLButtonElement>('[data-app]').forEach((btn) => {
    btn.onclick = async () => {
      const idle = btn.textContent ?? '';
      btn.disabled = true;
      btn.textContent = t('Godkjenner …', 'Approving …');
      try {
        await api.approvePeriod(companyId, Number(btn.dataset.app));
      } catch (err) {
        params.onShowBanner(
          err instanceof Error
            ? err.message
            : t('Kunne ikke godkjenne timelisten.', 'Could not approve timesheet.'),
          'err',
        );
        btn.disabled = false;
        btn.textContent = idle;
        return;
      }
      const okMsg = t('Timelisten ble godkjent.', 'The timesheet was approved.');
      params.onShowBanner(okMsg);
      await refreshAfterWrite(params.onReloadQueueAndWeek, params.onShowBanner, okMsg);
    };
  });

  bodyEl.querySelectorAll<HTMLButtonElement>('[data-rej]').forEach((btn) => {
    btn.onclick = () => {
      const p = slice.ordered.find((item) => item.id === Number(btn.dataset.rej));
      if (p) params.onOpenRejectDialog(p);
    };
  });

  bodyEl.querySelectorAll<HTMLButtonElement>('[data-pay]').forEach((btn) => {
    btn.onclick = () => {
      const p = slice.ordered.find((item) => item.id === Number(btn.dataset.pay));
      if (p) params.onOpenPayrollDialog(p);
    };
  });
}
