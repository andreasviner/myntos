/**
 * Approval queue sorting, pagination, and rendering for `timelister/src/pages/godkjenning.astro`.
 *
 * Waiting-for-approval (`innsendt`) periods are always sorted ahead of
 * historical rows and included in full so managers never miss pending
 * timesheets even when historical rows exceed the default 40-row page size.
 */

import { api, errorMessage, type ManagerTimesheetPeriod } from './api';
import { refreshAfterWrite } from './async_guards';
import { fmtDateNo, fmtDurationOrHours, periodStatusLabel } from './format';
import { t } from './i18n';

export const QUEUE_PAGE_SIZE = 40;

const approvingPeriodKeys = new Set<string>();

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
  selectAllCheckboxEl.indeterminate = false;
  selectAllCheckboxEl.disabled = slice.pendingCount === 0;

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
    if (bulkBtnEl.dataset?.busy !== 'true') {
      bulkBtnEl.textContent = t('Godkjenn valgte', 'Approve selected');
    }
    return;
  }

  const updateBulkBtn = () => {
    const allChecks = Array.from(bodyEl.querySelectorAll<HTMLInputElement>('.chk-period'));
    const checkedCount = allChecks.filter((c) => c.checked).length;
    selectAllCheckboxEl.disabled = allChecks.length === 0;
    selectAllCheckboxEl.checked = allChecks.length > 0 && checkedCount === allChecks.length;
    selectAllCheckboxEl.indeterminate = checkedCount > 0 && checkedCount < allChecks.length;
    if (bulkBtnEl.dataset?.busy === 'true') {
      bulkBtnEl.disabled = true;
      bulkBtnEl.textContent = t('Godkjenner …', 'Approving …');
      return;
    }
    bulkBtnEl.disabled = checkedCount === 0;
    bulkBtnEl.textContent =
      checkedCount > 0
        ? t(`Godkjenn valgte (${checkedCount})`, `Approve selected (${checkedCount})`)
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
        const approveKey = `${companyId}:${p.id}`;
        const isApproving = approvingPeriodKeys.has(approveKey);
        const appBtn = document.createElement('button');
        appBtn.className = 'btn btn-primary btn-sm';
        appBtn.type = 'button';
        appBtn.setAttribute('data-no-translate', '');
        appBtn.disabled = isApproving;
        appBtn.textContent = isApproving
          ? t('Godkjenner …', 'Approving …')
          : t('Godkjenn', 'Approve');
        appBtn.onclick = async () => {
          if (appBtn.disabled || approvingPeriodKeys.has(approveKey)) return;
          approvingPeriodKeys.add(approveKey);
          appBtn.disabled = true;
          appBtn.textContent = t('Godkjenner …', 'Approving …');
          try {
            await api.approvePeriod(companyId, p.id);
          } catch (err) {
            approvingPeriodKeys.delete(approveKey);
            params.onShowBanner(
              errorMessage(err, t('Kunne ikke godkjenne timelisten.', 'Could not approve timesheet.')),
              'err',
            );
            appBtn.disabled = false;
            appBtn.textContent = t('Godkjenn', 'Approve');
            return;
          }
          appBtn.textContent = t('Godkjent', 'Approved');
          const okMsg = t('Timelisten ble godkjent.', 'The timesheet was approved.');
          params.onShowBanner(okMsg);
          try {
            await refreshAfterWrite(params.onReloadQueueAndWeek, params.onShowBanner, okMsg);
          } finally {
            approvingPeriodKeys.delete(approveKey);
          }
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

export interface ApprovalDialogsController {
  openRejectDialog: (period: ManagerTimesheetPeriod) => void;
  openPayrollDialog: (period: ManagerTimesheetPeriod) => void;
  syncIdleLabels: () => void;
}

/** Wire the manager reject and payroll-transfer confirmation `<dialog>` modals. */
export function createApprovalDialogsController(params: {
  getCompanyId: () => number | null;
  onShowBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void;
  onReloadQueueAndWeek: () => Promise<void>;
}): ApprovalDialogsController {
  const byId = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
  let pendingRejectPeriod: ManagerTimesheetPeriod | null = null;
  let pendingPayrollPeriod: ManagerTimesheetPeriod | null = null;
  let rejectSubmitting = false;
  let payrollSubmitting = false;

  const rejectDialog = byId<HTMLDialogElement>('reject-dialog');
  const payrollDialog = byId<HTMLDialogElement>('payroll-dialog');

  rejectDialog.addEventListener('close', () => {
    pendingRejectPeriod = null;
  });
  byId('btn-reject-cancel').onclick = () => rejectDialog.close();
  byId('reject-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const cid = params.getCompanyId();
    if (cid === null || !pendingRejectPeriod || rejectSubmitting) return;
    const reason = byId<HTMLTextAreaElement>('reject-reason').value.trim();
    if (reason.length < 3) {
      const errEl = byId('reject-dialog-err');
      errEl.textContent = t(
        'Skriv en kort begrunnelse på minst 3 tegn så den ansatte vet hva som må rettes.',
        'Enter a brief reason of at least 3 characters so the employee knows what to fix.',
      );
      errEl.hidden = false;
      byId<HTMLTextAreaElement>('reject-reason').focus();
      return;
    }
    const btn = byId<HTMLButtonElement>('btn-reject-confirm');
    if (btn.disabled) return;
    const periodId = pendingRejectPeriod.id;
    rejectSubmitting = true;
    btn.disabled = true;
    btn.textContent = t('Avviser …', 'Rejecting …');
    try {
      await api.rejectPeriod(cid, periodId, reason);
    } catch (err) {
      const msg = errorMessage(
        err,
        t('Kunne ikke avvise timelisten.', 'Could not reject timesheet.'),
      );
      if (rejectDialog.open) {
        const errEl = byId('reject-dialog-err');
        errEl.textContent = msg;
        errEl.hidden = false;
      } else {
        params.onShowBanner(msg, 'err');
      }
      rejectSubmitting = false;
      btn.disabled = false;
      btn.textContent = t('Avvis timeliste', 'Reject timesheet');
      return;
    }
    rejectSubmitting = false;
    if (rejectDialog.open) rejectDialog.close();
    btn.disabled = false;
    btn.textContent = t('Avvis timeliste', 'Reject timesheet');
    const okMsg = t('Timelisten ble avvist.', 'The timesheet was rejected.');
    params.onShowBanner(okMsg, 'warn');
    await refreshAfterWrite(params.onReloadQueueAndWeek, params.onShowBanner, okMsg, 'warn');
  };

  payrollDialog.addEventListener('close', () => {
    pendingPayrollPeriod = null;
  });
  byId('btn-payroll-cancel').onclick = () => payrollDialog.close();
  byId('payroll-form').onsubmit = async (ev) => {
    ev.preventDefault();
    const cid = params.getCompanyId();
    if (cid === null || !pendingPayrollPeriod || payrollSubmitting) return;
    const btn = byId<HTMLButtonElement>('btn-payroll-confirm');
    if (btn.disabled) return;
    const periodId = pendingPayrollPeriod.id;
    payrollSubmitting = true;
    btn.disabled = true;
    btn.textContent = t('Overfører …', 'Transferring …');
    let payrollPeriodLabel = '';
    try {
      const res = await api.transferPeriodToPayroll(cid, periodId);
      payrollPeriodLabel = res.payroll_period;
    } catch (err) {
      payrollSubmitting = false;
      if (payrollDialog.open) payrollDialog.close();
      params.onShowBanner(
        errorMessage(err, t('Kunne ikke overføre til lønn.', 'Could not transfer to payroll.')),
        'err',
      );
      btn.disabled = false;
      btn.textContent = t('Overfør til lønn', 'Transfer to payroll');
      return;
    }
    payrollSubmitting = false;
    if (payrollDialog.open) payrollDialog.close();
    btn.disabled = false;
    btn.textContent = t('Overfør til lønn', 'Transfer to payroll');
    const okMsg = t(
      `Overført til lønnskjøring ${payrollPeriodLabel}.`,
      `Transferred to payroll run ${payrollPeriodLabel}.`,
    );
    params.onShowBanner(okMsg);
    await refreshAfterWrite(params.onReloadQueueAndWeek, params.onShowBanner, okMsg);
  };

  return {
    openRejectDialog(p) {
      if (rejectSubmitting || rejectDialog.open) return;
      pendingRejectPeriod = p;
      const dur = fmtDurationOrHours(
        p.hours.total_worked_duration_seconds,
        p.hours.total_worked_hours,
      );
      byId('reject-dialog-meta').textContent =
        `${p.employee_name} · ${fmtDateNo(p.period_start)}–${fmtDateNo(p.period_end)} · ${dur}`;
      byId('reject-dialog-err').hidden = true;
      byId<HTMLTextAreaElement>('reject-reason').value = '';
      rejectDialog.showModal();
      byId<HTMLTextAreaElement>('reject-reason').focus();
    },
    openPayrollDialog(p) {
      if (payrollSubmitting || payrollDialog.open) return;
      pendingPayrollPeriod = p;
      const dur = fmtDurationOrHours(
        p.hours.total_worked_duration_seconds,
        p.hours.total_worked_hours,
      );
      byId('payroll-dialog-meta').textContent = t(
        `Overfør godkjent timeliste for ${p.employee_name} (${fmtDateNo(p.period_start)}–${fmtDateNo(p.period_end)}, totalt ${dur}) til lønnskjøring?`,
        `Transfer approved timesheet for ${p.employee_name} (${fmtDateNo(p.period_start)}–${fmtDateNo(p.period_end)}, total ${dur}) to payroll?`,
      );
      payrollDialog.showModal();
    },
    syncIdleLabels() {
      const rejBtn = byId<HTMLButtonElement>('btn-reject-confirm');
      if (!rejBtn.disabled) rejBtn.textContent = t('Avvis timeliste', 'Reject timesheet');
      const payBtn = byId<HTMLButtonElement>('btn-payroll-confirm');
      if (!payBtn.disabled) payBtn.textContent = t('Overfør til lønn', 'Transfer to payroll');
    },
  };
}
