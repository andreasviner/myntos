/**
 * Table rendering helpers extracted from `/anlegg/` to keep the page thin and
 * modular.
 */

import { parseOreBigInt } from './amount';
import type {
  FixedAssetAccountingEvent,
  MonthlyDepreciationPreview,
  TemporaryDifferencesReport,
} from './api';
import { describeTemporaryDifference, monthName } from './anlegg';
import { createButton, el, show, tableCell as cell } from './dom';
import { isoDate, kroner } from './format';

export function renderMonthlyDepreciationSection(
  preview: MonthlyDepreciationPreview,
  options: {
    mayWrite: boolean;
    onReverseEvent: (ev: FixedAssetAccountingEvent, trigger: HTMLButtonElement) => void;
  },
): void {
  el('#monthly-title').textContent = `Månedlig regnskapsmessig avskrivning (${monthName(preview.month)} ${preview.year})`;
  const hasItems = preview.items.length > 0;
  show(el('#monthly-empty'), !hasItems);
  show(el('#monthly-table'), hasItems);
  el('#monthly-rows').replaceChildren(
    ...preview.items.map((item) => {
      const tr = document.createElement('tr');
      tr.append(
        cell(item.description),
        cell(`${item.expense_account_number} / ${item.account_number}`),
        cell(String(item.remaining_months), true),
        cell(kroner(item.carrying_value_before), true),
        cell(kroner(item.amount), true),
        cell(kroner(item.carrying_value_after), true),
        cell(
          item.already_posted
            ? `Ført (bilag ${item.posted_voucher_no ?? ''})`
            : 'Klar til føring',
        ),
      );
      return tr;
    }),
  );

  const toPostCount = preview.items.filter((i) => !i.already_posted).length;
  const summaryParts: string[] = [];
  if (toPostCount > 0) {
    summaryParts.push(
      `Klar til føring per ${isoDate(preview.voucher_date)}: ${kroner(preview.total_to_post)} (${toPostCount} driftsmidler).`,
    );
  }
  if (parseOreBigInt(preview.total_already_posted) > 0n) {
    summaryParts.push(`Allerede ført for måneden: ${kroner(preview.total_already_posted)}.`);
  }
  el('#monthly-summary').textContent = summaryParts.join(' ');

  const postBtn = el<HTMLButtonElement>('#monthly-post');
  show(el('#monthly-actions'), options.mayWrite && hasItems);
  postBtn.disabled = toPostCount === 0;

  el('#monthly-events').replaceChildren(
    ...preview.events.map((ev) => {
      const li = document.createElement('li');
      const row = document.createElement('div');
      row.className = 'history-row';
      const statusText = ev.reversed
        ? ` (reversert med bilag ${ev.reversal_voucher_no ?? ''})`
        : '';
      const text = document.createElement('span');
      text.textContent =
        `Bilag ${ev.voucher_no}, ${isoDate(ev.event_date)}: ${ev.asset_description}, ` +
        `${kroner(ev.amount)}${statusText}`;
      row.append(text);
      if (!ev.reversed && options.mayWrite) {
        const revBtn = createButton('Reverser', 'btn btn-ghost btn-small', () =>
          options.onReverseEvent(ev, revBtn),
        );
        row.append(revBtn);
      }
      li.append(row);
      return li;
    }),
  );
}

export function renderTemporaryDifferencesSection(
  report: TemporaryDifferencesReport,
  options: {
    mayWrite: boolean;
    onReverseWritedown: (
      ev: TemporaryDifferencesReport['writedowns'][number],
      trigger: HTMLButtonElement,
    ) => void;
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
        const revBtn = createButton('Reverser nedskrivning', 'btn btn-ghost btn-small', () =>
          options.onReverseWritedown(ev, revBtn),
        );
        row.append(revBtn);
      }
      li.append(row);
      return li;
    }),
  );
}
