/**
 * Table rendering helpers extracted from `/anlegg/` to keep the page thin and
 * modular.
 */

import type { TemporaryDifferencesReport } from './api';
import { describeTemporaryDifference } from './anlegg';
import { el, show } from './dom';
import { isoDate, kroner } from './format';

function cell(text: string, numeric = false): HTMLTableCellElement {
  const td = document.createElement('td');
  td.textContent = text;
  if (numeric) td.className = 'num';
  return td;
}

function button(label: string, onClick: () => void): HTMLButtonElement {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = 'btn btn-ghost btn-small';
  node.textContent = label;
  node.addEventListener('click', onClick);
  return node;
}

export function renderTemporaryDifferencesSection(
  report: TemporaryDifferencesReport,
  options: {
    mayWrite: boolean;
    onReverseWritedown: (ev: TemporaryDifferencesReport['writedowns'][number]) => void;
  },
): void {
  el('#diff-title').textContent = `Regnskapsmessige og skattemessige forskjeller ${report.year}`;
  const hasItems = report.items.length > 0;
  show(el('#diff-empty'), !hasItems);
  show(el('#diff-table'), hasItems);

  el('#diff-rows').replaceChildren(
    ...report.items.map((item) => {
      const tr = document.createElement('tr');
      tr.append(
        cell(item.description),
        cell(item.saldogruppe),
        cell(item.accounting_method === 'linear_monthly' ? 'Lineær mnd.' : 'Saldo'),
        cell(kroner(item.accounting_value), true),
        cell(kroner(item.tax_value), true),
        cell(kroner(item.temporary_difference), true),
        cell(kroner(item.accounting_depreciation_year), true),
        cell(kroner(item.tax_depreciation_year), true),
        cell(kroner(item.writedowns_year), true),
      );
      return tr;
    }),
  );

  if (hasItems) {
    const footRow = document.createElement('tr');
    footRow.append(
      cell('Sum'),
      cell(''),
      cell(''),
      cell(kroner(report.total_accounting_value), true),
      cell(kroner(report.total_tax_value), true),
      cell(kroner(report.total_temporary_difference), true),
      cell(kroner(report.total_accounting_depreciation_year), true),
      cell(kroner(report.total_tax_depreciation_year), true),
      cell(kroner(report.total_writedowns_year), true),
    );
    el('#diff-totals').replaceChildren(footRow);

    const info = describeTemporaryDifference(report.total_temporary_difference);
    const taxNote =
      info.kind === 'none'
        ? 'Regnskapsmessige og skattemessige verdier stemmer overens.'
        : `${info.label}: ${kroner(report.total_temporary_difference)}. Beregnet utsatt skatt (22 %): ${kroner(report.estimated_deferred_tax)}.`;
    const postedNote = report.tax_posted
      ? ''
      : ' Skattemessig saldo bygger på årets forslag (ikke ført ennå).';
    el('#diff-tax-summary').textContent = `${taxNote}${postedNote}`;
  } else {
    el('#diff-totals').replaceChildren();
    el('#diff-tax-summary').textContent = '';
  }

  show(el('#writedown-history-wrap'), report.writedowns.length > 0);
  el('#writedown-history').replaceChildren(
    ...report.writedowns.map((ev) => {
      const li = document.createElement('li');
      const row = document.createElement('div');
      row.className = 'history-row';
      const reasonPart = ev.reason ? ` (${ev.reason})` : '';
      const revPart = ev.reversed
        ? ` [reversert med bilag ${ev.reversal_voucher_no ?? ''}]`
        : '';
      const span = document.createElement('span');
      span.textContent =
        `Bilag ${ev.voucher_no}, ${isoDate(ev.event_date)}: ${ev.asset_description}, ` +
        `${kroner(ev.amount)}${reasonPart}${revPart}`;
      row.append(span);
      if (!ev.reversed && options.mayWrite) {
        row.append(button('Reverser nedskrivning', () => options.onReverseWritedown(ev)));
      }
      li.append(row);
      return li;
    }),
  );
}
