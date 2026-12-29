/**
 * DOM rendering helpers for the Projects grid, Time Entries table, and Rebill
 * Expenses table on `/timer/`.
 *
 * Extracted from `timer.astro` so the page stays modular and exact duration
 * displays (`formatDuration` / `formatEntryDuration`) stay consistent across
 * every card and row.
 */

import type { RebillExpense, TimeEntry, TimeInvoiceGroupBy } from '../api';
import type { ExtendedTimeProject } from '../api_timelister';
import { show } from '../dom';
import { formatDecimalInput, isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  budgetProgress,
  durationSecondsFromHours,
  filterProjects,
  filterTimeEntries,
  formatDuration,
  formatEntryDuration,
} from '../timer';
import { PROJECT_BILLING_CURRENCIES } from './profitability';

export interface RenderProjectsParams {
  projects: readonly ExtendedTimeProject[];
  query: string;
  showInactive: boolean;
  writable: boolean;
  grid: HTMLElement;
  emptyBox: HTMLElement;
  onOpenMilestone: (proj: ExtendedTimeProject) => void;
  onOpenBilling: (
    proj: ExtendedTimeProject,
    options: { groupBy: TimeInvoiceGroupBy; currencyCode: string },
  ) => void;
  onOpenProfitability: (proj: ExtendedTimeProject) => void;
  onEditProject: (proj: ExtendedTimeProject) => void;
  onToggleProject: (proj: ExtendedTimeProject, trigger: HTMLButtonElement) => void;
  onDeleteProject: (proj: ExtendedTimeProject, trigger: HTMLButtonElement) => void;
}

function projectDurationSeconds(
  explicitSeconds: number | undefined,
  fallbackHours: string,
): number {
  if (typeof explicitSeconds === 'number' && Number.isFinite(explicitSeconds)) {
    return explicitSeconds;
  }
  return durationSecondsFromHours(fallbackHours) ?? 0;
}

/** Render the filtered project cards inside `#projects-grid`. */
export function renderProjectsGrid(params: RenderProjectsParams): void {
  const visible = filterProjects(
    params.projects,
    params.query,
    params.showInactive,
  ) as ExtendedTimeProject[];
  params.grid.replaceChildren();

  for (const proj of visible) {
    const card = document.createElement('article');
    card.className = proj.active ? 'proj-card' : 'proj-card proj-inactive';

    const head = document.createElement('div');
    head.className = 'proj-head';

    const titleWrap = document.createElement('div');
    const codeEl = document.createElement('span');
    codeEl.className = 'proj-code';
    if (proj.parent_project_code) {
      const codePart = document.createElement('span');
      codePart.dataset.noTranslate = '';
      codePart.textContent = proj.code;
      const parentPart = document.createElement('span');
      parentPart.dataset.noTranslate = '';
      parentPart.textContent = proj.parent_project_code;
      codeEl.append(
        codePart,
        document.createTextNode(t(' (under ', ' (under ')),
        parentPart,
        document.createTextNode(')'),
      );
    } else {
      codeEl.dataset.noTranslate = '';
      codeEl.textContent = proj.code;
    }
    const nameEl = document.createElement('h3');
    nameEl.className = 'proj-name';
    nameEl.dataset.noTranslate = '';
    nameEl.textContent = proj.name;
    titleWrap.append(codeEl, nameEl);

    const badges = document.createElement('div');
    badges.className = 'proj-badges';
    if (proj.billing_type === 'fastpris') {
      const typeBadge = document.createElement('span');
      typeBadge.className = 'badge badge-fastpris';
      typeBadge.textContent = t(
        `Fastpris · ${formatDecimalInput(proj.progress_percent)} %`,
        `Fixed price · ${formatDecimalInput(proj.progress_percent)}%`,
      );
      badges.append(typeBadge);
    }
    const statusBadge = document.createElement('span');
    statusBadge.className = proj.active ? 'badge' : 'badge badge-muted';
    statusBadge.textContent = proj.active
      ? t('Aktiv', 'Active')
      : t('Deaktivert', 'Disabled');
    badges.append(statusBadge);
    head.append(titleWrap, badges);

    const meta = document.createElement('p');
    meta.className = 'proj-meta';
    const custSpan = document.createElement('span');
    if (proj.party_name) {
      const partyNameSpan = document.createElement('span');
      partyNameSpan.dataset.noTranslate = '';
      partyNameSpan.textContent = proj.party_name;
      custSpan.append(document.createTextNode(t('Kunde: ', 'Customer: ')), partyNameSpan);
    } else {
      custSpan.textContent = t('Ingen kunde valgt', 'No customer selected');
    }
    const rateSpan = document.createElement('span');
    rateSpan.textContent =
      proj.billing_type === 'fastpris' && proj.fixed_price_amount
        ? t(
            `Fastpris ${kroner(proj.fixed_price_amount)}`,
            `Fixed price ${kroner(proj.fixed_price_amount)}`,
          )
        : t(
            `${kroner(proj.default_hourly_rate)}/t`,
            `${kroner(proj.default_hourly_rate)}/h`,
          );
    meta.append(custSpan, rateSpan);
    if (proj.dimension_label) {
      const dimSpan = document.createElement('span');
      const dimVal = document.createElement('span');
      dimVal.dataset.noTranslate = '';
      dimVal.textContent = proj.dimension_label;
      dimSpan.append(document.createTextNode(t('Dimensjon: ', 'Dimension: ')), dimVal);
      meta.append(dimSpan);
    }

    card.append(head, meta);

    const totalSec = projectDurationSeconds(
      proj.summary.total_duration_seconds,
      proj.summary.total_hours,
    );
    const progress = budgetProgress(proj.summary.total_hours, proj.budget_hours, totalSec);
    if (progress !== null && proj.budget_hours !== null) {
      const budgetSec = durationSecondsFromHours(proj.budget_hours) ?? 0;
      const wrap = document.createElement('div');
      wrap.className = 'budget-wrap';

      const row = document.createElement('div');
      row.className = progress.overBudget ? 'budget-row over' : 'budget-row';
      const usedLabel = document.createElement('span');
      usedLabel.textContent = t(
        `${formatDuration(totalSec, 'nb')} av ${formatDuration(budgetSec, 'nb')}`,
        `${formatDuration(totalSec, 'en')} of ${formatDuration(budgetSec, 'en')}`,
      );
      const pctLabel = document.createElement('span');
      pctLabel.textContent = progress.overBudget
        ? t(
            `${String(progress.percent).replace('.', ',')} % (over budsjett)`,
            `${progress.percent}% (over budget)`,
          )
        : t(`${String(progress.percent).replace('.', ',')} %`, `${progress.percent}%`);
      row.append(usedLabel, pctLabel);

      const track = document.createElement('div');
      track.className = 'budget-track';
      const fill = document.createElement('div');
      fill.className = progress.overBudget ? 'budget-fill over' : 'budget-fill';
      fill.style.width = `${progress.clampedPercent}%`;
      track.append(fill);

      wrap.append(row, track);
      card.append(wrap);
    }

    const unbilledSec = projectDurationSeconds(
      proj.summary.unbilled_duration_seconds,
      proj.summary.unbilled_hours,
    );
    const billedSec = projectDurationSeconds(
      proj.summary.billed_duration_seconds,
      proj.summary.billed_hours,
    );

    const metrics = document.createElement('div');
    metrics.className = 'proj-metrics';
    const metricItems: Array<[string, string]> = [
      [t('Ufakturerte timer', 'Unbilled hours'), formatDuration(unbilledSec)],
      [t('Ufakturert eks. mva', 'Unbilled excl. VAT'), kroner(proj.summary.unbilled_amount)],
      [t('Fakturerte timer', 'Invoiced hours'), formatDuration(billedSec)],
      [t('Ufakturerte utlegg', 'Unbilled expenses'), kroner(proj.summary.unbilled_expenses_total)],
    ];
    for (const [label, value] of metricItems) {
      const box = document.createElement('div');
      const lbl = document.createElement('span');
      lbl.className = 'proj-metric-label';
      lbl.textContent = label;
      const val = document.createElement('span');
      val.className = 'proj-metric-val';
      val.textContent = value;
      box.append(lbl, val);
      metrics.append(box);
    }
    card.append(metrics);

    if (params.writable) {
      if (proj.billing_type === 'fastpris') {
        const msRow = document.createElement('div');
        msRow.className = 'proj-bill-row';
        const msBtn = document.createElement('button');
        msBtn.type = 'button';
        msBtn.className = 'btn btn-primary btn-small';
        msBtn.textContent = t('Fakturer a-konto →', 'Invoice on account →');
        msBtn.disabled = proj.party_id === null || !proj.fixed_price_amount;
        msBtn.addEventListener('click', () => params.onOpenMilestone(proj));
        msRow.append(msBtn);
        card.append(msRow);
      }

      const hasUnbilled =
        proj.summary.unbilled_entry_count > 0 || proj.summary.unbilled_expense_count > 0;
      const canBill = hasUnbilled && proj.party_id !== null;

      const billRow = document.createElement('div');
      billRow.className = 'proj-bill-row';

      const groupSelect = document.createElement('select');
      groupSelect.className = 'proj-group-select';
      groupSelect.setAttribute(
        'aria-label',
        t(`Gruppering for faktura til ${proj.name}`, `Invoice grouping for ${proj.name}`),
      );
      const optActivity = document.createElement('option');
      optActivity.value = 'aktivitet';
      optActivity.textContent = t('Grupper per aktivitet', 'Group by activity');
      const optLine = document.createElement('option');
      optLine.value = 'linje';
      optLine.textContent = t('En linje per registrering', 'One line per entry');
      groupSelect.append(optActivity, optLine);

      const currencySelect = document.createElement('select');
      currencySelect.className = 'proj-currency-select';
      currencySelect.setAttribute(
        'aria-label',
        t(`Valuta for faktura til ${proj.name}`, `Currency for invoice to ${proj.name}`),
      );
      for (const ccy of PROJECT_BILLING_CURRENCIES) {
        const opt = document.createElement('option');
        opt.value = ccy;
        opt.textContent = ccy;
        currencySelect.append(opt);
      }

      const billBtn = document.createElement('button');
      billBtn.type = 'button';
      billBtn.className = 'btn btn-primary btn-small';
      billBtn.textContent = t('Opprett fakturautkast →', 'Create invoice draft →');
      billBtn.disabled = !canBill;
      billBtn.addEventListener('click', () => {
        params.onOpenBilling(proj, {
          groupBy: groupSelect.value as TimeInvoiceGroupBy,
          currencyCode: currencySelect.value || 'NOK',
        });
      });

      billRow.append(groupSelect, currencySelect, billBtn);
      card.append(billRow);

      if (hasUnbilled && proj.party_id === null) {
        const hint = document.createElement('p');
        hint.className = 'proj-hint';
        hint.textContent = t(
          'Velg kunde på prosjektet for å opprette fakturautkast.',
          'Select a customer on the project to create an invoice draft.',
        );
        card.append(hint);
      }
    }

    const actions = document.createElement('div');
    actions.className = 'proj-actions';

    const profBtn = document.createElement('button');
    profBtn.type = 'button';
    profBtn.className = 'btn-link';
    profBtn.textContent = t('Lønnsomhet', 'Profitability');
    profBtn.addEventListener('click', () => params.onOpenProfitability(proj));
    actions.append(profBtn);

    if (params.writable) {
      const editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'btn-link';
      editBtn.textContent = t('Rediger', 'Edit');
      editBtn.addEventListener('click', () => params.onEditProject(proj));

      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'btn-link';
      toggleBtn.textContent = proj.active
        ? t('Deaktiver', 'Disable')
        : t('Aktiver', 'Enable');
      toggleBtn.addEventListener('click', () => params.onToggleProject(proj, toggleBtn));

      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'btn-link';
      delBtn.textContent = t('Slett', 'Delete');
      delBtn.addEventListener('click', () => params.onDeleteProject(proj, delBtn));

      actions.append(editBtn, toggleBtn, delBtn);
    }
    card.append(actions);

    params.grid.append(card);
  }

  show(params.emptyBox, visible.length === 0);
}

export interface RenderEntriesParams {
  entries: readonly TimeEntry[];
  projectId: number | null;
  unbilledOnly: boolean;
  writable: boolean;
  tbody: HTMLElement;
  emptyBox: HTMLElement;
  onDeleteEntry: (entry: TimeEntry, trigger: HTMLButtonElement) => void;
}

/** Render the filtered time entries table inside `#entries-body`. */
export function renderEntriesTable(params: RenderEntriesParams): void {
  const visible = filterTimeEntries(params.entries, {
    projectId: params.projectId,
    unbilledOnly: params.unbilledOnly,
  });
  params.tbody.replaceChildren();

  for (const entry of visible) {
    const row = document.createElement('tr');

    const dateCell = document.createElement('td');
    dateCell.textContent = isoDate(entry.worked_on);

    const projCell = document.createElement('td');
    projCell.dataset.noTranslate = '';
    projCell.textContent = `${entry.project_code} ${entry.project_name}`;

    const actCell = document.createElement('td');
    const actStrong = document.createElement('strong');
    actStrong.dataset.noTranslate = '';
    actStrong.textContent = entry.activity;
    actCell.append(actStrong);
    if (entry.description) {
      const desc = document.createElement('span');
      desc.className = 'entry-desc';
      desc.dataset.noTranslate = '';
      desc.textContent = entry.description;
      actCell.append(desc);
    }

    const hoursCell = document.createElement('td');
    hoursCell.className = 'num';
    hoursCell.textContent = formatEntryDuration(entry);

    const rateCell = document.createElement('td');
    rateCell.className = 'num';
    rateCell.textContent = kroner(entry.hourly_rate);

    const amountCell = document.createElement('td');
    amountCell.className = 'num';
    amountCell.textContent = kroner(entry.amount);

    const statusCell = document.createElement('td');
    const badge = document.createElement('span');
    if (entry.invoiced_document_id !== null) {
      badge.className = 'badge badge-ok';
      badge.textContent = t(
        `Fakturert (#${entry.invoiced_document_id})`,
        `Invoiced (#${entry.invoiced_document_id})`,
      );
    } else if (!entry.billable) {
      badge.className = 'badge badge-muted';
      badge.textContent = t('Ikke fakturerbar', 'Non-billable');
    } else {
      badge.className = 'badge';
      badge.textContent = t('Ufakturert', 'Unbilled');
    }
    statusCell.append(badge);

    const actionCell = document.createElement('td');
    if (params.writable && entry.invoiced_document_id === null) {
      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'btn-link';
      delBtn.textContent = t('Slett', 'Delete');
      delBtn.addEventListener('click', () => params.onDeleteEntry(entry, delBtn));
      actionCell.append(delBtn);
    }

    row.append(
      dateCell,
      projCell,
      actCell,
      hoursCell,
      rateCell,
      amountCell,
      statusCell,
      actionCell,
    );
    params.tbody.append(row);
  }

  show(params.emptyBox, visible.length === 0);
}

export interface RenderExpensesParams {
  expenses: readonly RebillExpense[];
  writable: boolean;
  tbody: HTMLElement;
  emptyBox: HTMLElement;
  onDeleteExpense: (exp: RebillExpense, trigger: HTMLButtonElement) => void;
}

/** Render the rebill expenses table inside `#expenses-body`. */
export function renderExpensesTable(params: RenderExpensesParams): void {
  params.tbody.replaceChildren();

  for (const exp of params.expenses) {
    const row = document.createElement('tr');

    const projCell = document.createElement('td');
    projCell.dataset.noTranslate = '';
    projCell.textContent = `${exp.project_code} ${exp.project_name}`;

    const descCell = document.createElement('td');
    const descSpan = document.createElement('span');
    descSpan.dataset.noTranslate = '';
    descSpan.textContent = exp.description;
    descCell.append(descSpan);
    if (exp.transaction_pk !== null) {
      const ref = document.createElement('span');
      ref.className = 'entry-desc';
      ref.textContent = t(`Bilag #${exp.transaction_pk}`, `Voucher #${exp.transaction_pk}`);
      descCell.append(ref);
    }

    const costCell = document.createElement('td');
    costCell.className = 'num';
    costCell.textContent = kroner(exp.cost_amount);

    const markupCell = document.createElement('td');
    markupCell.className = 'num';
    markupCell.textContent = t(
      `${formatDecimalInput(exp.markup_percent)} %`,
      `${formatDecimalInput(exp.markup_percent)}%`,
    );

    const billCell = document.createElement('td');
    billCell.className = 'num';
    billCell.textContent = kroner(exp.billable_amount);

    const statusCell = document.createElement('td');
    const badge = document.createElement('span');
    if (exp.invoiced_document_id !== null) {
      badge.className = 'badge badge-ok';
      badge.textContent = t(
        `Fakturert (#${exp.invoiced_document_id})`,
        `Invoiced (#${exp.invoiced_document_id})`,
      );
    } else {
      badge.className = 'badge';
      badge.textContent = t('Ufakturert', 'Unbilled');
    }
    statusCell.append(badge);

    const actionCell = document.createElement('td');
    if (params.writable && exp.invoiced_document_id === null) {
      const delBtn = document.createElement('button');
      delBtn.type = 'button';
      delBtn.className = 'btn-link';
      delBtn.textContent = t('Slett', 'Delete');
      delBtn.addEventListener('click', () => params.onDeleteExpense(exp, delBtn));
      actionCell.append(delBtn);
    }

    row.append(projCell, descCell, costCell, markupCell, billCell, statusCell, actionCell);
    params.tbody.append(row);
  }

  show(params.emptyBox, params.expenses.length === 0);
}
