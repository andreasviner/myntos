/**
 * Execution history card controller (`Kjørehistorikk`) for recurring invoices.
 */
import { ApiError, listRecurringRuns, type RecurringInvoice } from '../api';
import { el, setStatus, show } from '../dom';
import { isoDate } from '../format';
import { t } from '../i18n';
import { cell } from './dom';
import { recurringRunStatusLabel, recurringRunTriggerLabel } from './recurring_helpers';
import type { FakturaContext } from './state';

let historyTicket = 0;

export function closeRecurringHistory(): void {
  historyTicket += 1;
  show(el('#recurring-history-card'), false);
  setStatus(el('#recurring-history-status'), '');
}

export async function openRecurringHistory(
  ctx: FakturaContext,
  tpl: RecurringInvoice,
): Promise<void> {
  const ticket = ++historyTicket;
  const companyId = ctx.state.company.id;
  const card = el('#recurring-history-card');
  const tbody = el<HTMLTableSectionElement>('#recurring-history-body');
  const statusEl = el('#recurring-history-status');
  const emptyEl = el('#recurring-history-empty');
  const tableWrap = el('#recurring-history-table-wrap');

  el('#recurring-history-title').textContent = t(
    `Historikk: ${tpl.title}`,
    `History: ${tpl.title}`,
  );
  const subtitleEl = el('#recurring-history-subtitle');
  subtitleEl.textContent = tpl.party_name;
  subtitleEl.setAttribute('data-no-translate', '');
  tbody.replaceChildren();
  show(emptyEl, false);
  show(tableWrap, false);
  setStatus(statusEl, t('Henter utsendingshistorikk …', 'Loading execution history …'), 'ok');
  show(card, true);
  card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  try {
    const runs = await listRecurringRuns(companyId, tpl.id, 50);
    if (ticket !== historyTicket || ctx.state.company.id !== companyId) return;
    tbody.replaceChildren();
    setStatus(statusEl, '');
    if (runs.length === 0) {
      show(emptyEl, true);
      return;
    }
    for (const run of runs) {
      const tr = document.createElement('tr');
      const schedTd = cell(isoDate(run.scheduled_for));
      schedTd.className = 'rec-date-cell';

      const execDate = run.executed_at.slice(0, 10);
      const execTime = run.executed_at.length >= 16 ? run.executed_at.slice(11, 16) : '';
      const execTd = cell(execTime ? `${isoDate(execDate)} ${execTime}` : isoDate(execDate));
      execTd.className = 'rec-date-cell';

      const triggerTd = cell(recurringRunTriggerLabel(run.trigger));

      const statusTd = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = recurringRunStatusLabel(run.status);
      statusTd.append(badge);

      const docTd = document.createElement('td');
      if (run.sales_document_id !== null) {
        const link = document.createElement('a');
        link.href = `#faktura-${run.sales_document_id}`;
        link.textContent =
          run.document_number ?? t(`Utkast #${run.sales_document_id}`, `Draft #${run.sales_document_id}`);
        docTd.append(link);
      } else {
        docTd.textContent = '-';
      }

      const detailTd = cell(run.error_message ?? run.delivery_summary ?? '-');

      tr.append(schedTd, execTd, triggerTd, statusTd, docTd, detailTd);
      tbody.append(tr);
    }
    show(tableWrap, true);
  } catch (error: unknown) {
    if (ticket !== historyTicket || ctx.state.company.id !== companyId) return;
    setStatus(
      statusEl,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke hente historikken.', 'Could not load execution history.'),
    );
  }
}
