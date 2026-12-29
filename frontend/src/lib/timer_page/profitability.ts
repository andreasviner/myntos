/**
 * Project profitability rendering and invoice banner formatting helpers extracted
 * from `timer.astro` so the page stays modular and FX billing banners are unit-tested.
 */

import { isZeroDecimal } from '../amount';
import type { InvoiceProjectResult } from '../api';
import type { ProjectProfitability } from '../api_timelister';
import { show } from '../dom';
import { formatDecimalInput, kroner } from '../format';
import { t, translateText } from '../i18n';
import { formatCurrencyAmount, formatExchangeRate } from '../leverandorfaktura';
import { formatDuration, formatHours } from '../timer';
import { billingTypeLabel, formatMarginPercent } from '../timelister';

export const PROJECT_BILLING_CURRENCIES: readonly string[] = [
  'NOK',
  'GBP',
  'EUR',
  'USD',
  'SEK',
  'DKK',
  'CHF',
];

/** Format the confirmation banner line after billing project hours/outlays into a draft invoice. */
export function formatProjectInvoiceBannerText(result: InvoiceProjectResult): string {
  const currency = (result.currency_code || 'NOK').toUpperCase();
  const parts = [`${result.project_code} ${result.project_name}`];
  if (result.billed_entry_count > 0 || result.billed_expense_count === 0) {
    const durNb =
      typeof result.billed_duration_seconds === 'number'
        ? formatDuration(result.billed_duration_seconds, 'nb')
        : formatHours(result.billed_hours);
    const durEn =
      typeof result.billed_duration_seconds === 'number'
        ? formatDuration(result.billed_duration_seconds, 'en')
        : `${result.billed_hours} h`;
    parts.push(
      t(
        `${result.billed_entry_count} timeregistrering${result.billed_entry_count === 1 ? '' : 'er'} (${durNb})`,
        `${result.billed_entry_count} time entr${result.billed_entry_count === 1 ? 'y' : 'ies'} (${durEn})`,
      ),
    );
  }
  if (result.billed_expense_count > 0) {
    parts.push(
      t(
        `${result.billed_expense_count} utlegg`,
        `${result.billed_expense_count} outlay${result.billed_expense_count === 1 ? '' : 's'}`,
      ),
    );
  }
  const netFmt = formatCurrencyAmount(result.net_total, currency);
  const grossFmt = formatCurrencyAmount(result.gross_total, currency);
  parts.push(
    t(`Netto ${netFmt} / inkl. mva ${grossFmt}`, `Net ${netFmt} / incl. VAT ${grossFmt}`),
  );
  if (currency !== 'NOK' && result.exchange_rate) {
    parts.push(
      t(
        `Kurs 1 ${currency} = ${formatExchangeRate(result.exchange_rate)} NOK`,
        `Rate 1 ${currency} = ${formatExchangeRate(result.exchange_rate)} NOK`,
      ),
    );
  }
  return parts.join(' · ');
}

export interface ProfitabilityDomTargets {
  title: HTMLElement;
  subtitle: HTMLElement;
  subWrap: HTMLElement;
  yearWrap?: HTMLElement;
  yearSelect?: HTMLSelectElement;
  metrics: HTMLElement;
  accountsWrap?: HTMLElement;
  accountsBody?: HTMLElement;
  milestonesBody: HTMLElement;
  milestonesWrap: HTMLElement;
}

/** Populate the «Prosjektlønnsomhet og WIP» panel on `/timer/`. */
export function renderProfitabilityPanel(
  prof: ProjectProfitability,
  targets: ProfitabilityDomTargets,
): void {
  const titleProj = document.createElement('span');
  titleProj.dataset.noTranslate = '';
  titleProj.textContent = `${prof.project_code} ${prof.project_name}`;
  targets.title.replaceChildren(
    titleProj,
    document.createTextNode(t(' – lønnsomhet og WIP', ' – profitability and WIP')),
  );

  const subNodes: Array<Node | string> = [translateText(billingTypeLabel(prof.billing_type))];
  if (prof.party_name) {
    const custSpan = document.createElement('span');
    custSpan.dataset.noTranslate = '';
    custSpan.textContent = prof.party_name;
    subNodes.push(t(' · Kunde: ', ' · Customer: '), custSpan);
  }
  if (prof.billing_type === 'fastpris' && prof.fixed_price_amount) {
    subNodes.push(
      ` · ${t(
        `Fastpris: ${kroner(prof.fixed_price_amount)} (${formatDecimalInput(prof.progress_percent)} % fremdrift)`,
        `Fixed price: ${kroner(prof.fixed_price_amount)} (${formatDecimalInput(prof.progress_percent)}% progress)`,
      )}`,
    );
  }
  if (prof.parent_project_code) {
    const parentSpan = document.createElement('span');
    parentSpan.dataset.noTranslate = '';
    parentSpan.textContent = prof.parent_project_code;
    subNodes.push(t(' · Underprosjekt av ', ' · Sub-project of '), parentSpan);
  }
  targets.subtitle.replaceChildren(...subNodes);
  show(targets.subWrap, prof.sub_project_count > 0);

  if (targets.yearWrap && targets.yearSelect) {
    const years = prof.available_years ?? [];
    const currentYearVal = prof.year != null ? String(prof.year) : '';
    targets.yearSelect.replaceChildren();
    const allOpt = document.createElement('option');
    allOpt.value = '';
    allOpt.textContent = t('Alle år', 'All years');
    targets.yearSelect.append(allOpt);
    for (const yr of years) {
      const opt = document.createElement('option');
      opt.value = String(yr);
      opt.textContent = String(yr);
      targets.yearSelect.append(opt);
    }
    targets.yearSelect.value = years.some((y) => String(y) === currentYearVal)
      ? currentYearVal
      : '';
    show(targets.yearWrap, years.length > 0);
  }

  targets.metrics.replaceChildren();
  const marginVal = Number(prof.gross_margin_nok);
  const extraGlRev = !isZeroDecimal(prof.gl_dimension_revenue_nok, { emptyIsZero: true })
    ? prof.gl_dimension_revenue_nok ?? null
    : null;
  const revSubParts: string[] = [];
  if (!isZeroDecimal(prof.draft_billed_nok, { emptyIsZero: true })) {
    revSubParts.push(
      t(`Utkast: ${kroner(prof.draft_billed_nok)}`, `Drafts: ${kroner(prof.draft_billed_nok)}`),
    );
  }
  if (extraGlRev !== null) {
    revSubParts.push(
      t(`Øvrig bokført: ${kroner(extraGlRev)}`, `Other GL income: ${kroner(extraGlRev)}`),
    );
  }
  const tiles: Array<{
    label: string;
    value: string;
    sub?: string;
    highlight?: boolean;
    tone?: 'pos' | 'neg';
  }> = [
    {
      label: t('Fakturert inntekt (utstedt)', 'Billed revenue (issued)'),
      value: kroner(prof.billed_revenue_nok),
      sub: revSubParts.length > 0 ? revSubParts.join(' · ') : undefined,
    },
    {
      label: t('Opptjent ikke fakturert (WIP)', 'Earned unbilled (WIP)'),
      value: kroner(prof.unbilled_wip_nok),
      sub: t(
        `Total inntekt: ${kroner(prof.total_revenue_nok)}`,
        `Total revenue: ${kroner(prof.total_revenue_nok)}`,
      ),
    },
    {
      label: t('Intern lønnskostnad', 'Internal labour cost'),
      value: kroner(prof.internal_labor_cost_nok),
      sub:
        typeof prof.total_duration_seconds === 'number'
          ? t(
              `${formatDuration(prof.total_duration_seconds, 'nb')} totalt`,
              `${formatDuration(prof.total_duration_seconds, 'en')} total`,
            )
          : t(`${formatHours(prof.total_hours)} totalt`, `${formatHours(prof.total_hours)} total`),
    },
    {
      label: t('Direkte kostnader', 'Direct expenses'),
      value: kroner(prof.direct_expenses_nok),
      sub: t(
        `Utlegg ${kroner(prof.rebill_expenses_cost_nok)} · Hovedbok ${kroner(prof.gl_dimension_expenses_nok)}`,
        `Outlays ${kroner(prof.rebill_expenses_cost_nok)} · General ledger ${kroner(prof.gl_dimension_expenses_nok)}`,
      ),
    },
    {
      label: t('Dekningsbidrag', 'Gross margin'),
      value: kroner(prof.gross_margin_nok),
      sub: t(
        `Dekningsgrad: ${formatMarginPercent(prof.gross_margin_percent)}`,
        `Gross margin %: ${formatMarginPercent(prof.gross_margin_percent)}`,
      ),
      highlight: true,
      tone: marginVal > 0 ? 'pos' : marginVal < 0 ? 'neg' : undefined,
    },
  ];
  if (prof.budget_amount_nok !== null && prof.budget_nok_remaining !== null) {
    const rem = Number(prof.budget_nok_remaining);
    tiles.push({
      label: t('Gjenstående kostnadsbudsjett', 'Remaining cost budget'),
      value: kroner(prof.budget_nok_remaining),
      sub: t(
        `Budsjett: ${kroner(prof.budget_amount_nok)}`,
        `Budget: ${kroner(prof.budget_amount_nok)}`,
      ),
      tone: rem < 0 ? 'neg' : undefined,
    });
  }
  if (prof.remaining_contract_value_nok !== null) {
    tiles.push({
      label: t('Gjenstående kontraktsverdi', 'Remaining contract value'),
      value: kroner(prof.remaining_contract_value_nok),
      sub: prof.fixed_price_amount
        ? t(
            `Kontrakt: ${kroner(prof.fixed_price_amount)}`,
            `Contract: ${kroner(prof.fixed_price_amount)}`,
          )
        : undefined,
    });
  }

  for (const tile of tiles) {
    const box = document.createElement('div');
    box.className = tile.highlight ? 'prof-tile prof-highlight' : 'prof-tile';
    const lbl = document.createElement('span');
    lbl.className = 'prof-label';
    lbl.textContent = tile.label;
    const val = document.createElement('span');
    val.className = tile.tone ? `prof-val ${tile.tone}` : 'prof-val';
    val.textContent = tile.value;
    box.append(lbl, val);
    if (tile.sub) {
      const sub = document.createElement('span');
      sub.className = 'prof-sub';
      sub.textContent = tile.sub;
      box.append(sub);
    }
    targets.metrics.append(box);
  }

  if (targets.accountsWrap && targets.accountsBody) {
    const accounts = prof.accounts ?? [];
    targets.accountsBody.replaceChildren();
    if (accounts.length > 0) {
      const revenueRows = accounts.filter((a) => a.account_type === 'inntekt');
      const costRows = accounts.filter((a) => a.account_type === 'kostnad');

      const appendGroupHeader = (label: string): void => {
        const tr = document.createElement('tr');
        tr.className = 'prof-acc-group';
        const td = document.createElement('td');
        td.colSpan = 4;
        td.textContent = label;
        tr.append(td);
        targets.accountsBody!.append(tr);
      };

      const appendAccountRow = (row: NonNullable<ProjectProfitability['accounts']>[number]): void => {
        const tr = document.createElement('tr');
        const numTd = document.createElement('td');
        numTd.className = 'num';
        numTd.textContent = row.account_number;
        const nameTd = document.createElement('td');
        nameTd.textContent = translateText(row.account_description);
        const countTd = document.createElement('td');
        countTd.className = 'num';
        countTd.textContent = String(row.voucher_count);
        const amtTd = document.createElement('td');
        amtTd.className = 'num';
        amtTd.textContent = kroner(row.amount_nok);
        tr.append(numTd, nameTd, countTd, amtTd);
        targets.accountsBody!.append(tr);
      };

      const appendSummaryRow = (label: string, amount: string, strong = false): void => {
        const tr = document.createElement('tr');
        tr.className = strong ? 'prof-acc-result' : 'prof-acc-subtotal';
        const lblTd = document.createElement('td');
        lblTd.colSpan = 3;
        lblTd.textContent = label;
        const amtTd = document.createElement('td');
        amtTd.className = 'num';
        const numeric = Number(amount);
        if (strong && numeric > 0) amtTd.classList.add('pos');
        else if (strong && numeric < 0) amtTd.classList.add('neg');
        amtTd.textContent = kroner(amount);
        tr.append(lblTd, amtTd);
        targets.accountsBody!.append(tr);
      };

      if (revenueRows.length > 0) {
        appendGroupHeader(t('Inntekter', 'Revenue'));
        for (const row of revenueRows) appendAccountRow(row);
        if (prof.gl_revenue_total_nok !== undefined) {
          appendSummaryRow(t('Sum bokførte inntekter', 'Total posted revenue'), prof.gl_revenue_total_nok);
        }
      }
      if (costRows.length > 0) {
        appendGroupHeader(t('Kostnader', 'Expenses'));
        for (const row of costRows) appendAccountRow(row);
        if (prof.gl_cost_total_nok !== undefined) {
          appendSummaryRow(t('Sum bokførte kostnader', 'Total posted expenses'), prof.gl_cost_total_nok);
        }
      }
      if (prof.gl_result_nok !== undefined) {
        appendSummaryRow(t('Bokført resultat (hovedbok)', 'Posted result (general ledger)'), prof.gl_result_nok, true);
      }
    }
    show(targets.accountsWrap, accounts.length > 0);
  }

  targets.milestonesBody.replaceChildren();
  for (const ms of prof.milestone_invoices) {
    const tr = document.createElement('tr');
    const docTd = document.createElement('td');
    docTd.textContent = ms.document_number
      ? t(`Faktura ${ms.document_number}`, `Invoice ${ms.document_number}`)
      : t(`Utkast #${ms.sales_document_id}`, `Draft #${ms.sales_document_id}`);
    const descTd = document.createElement('td');
    descTd.dataset.noTranslate = '';
    descTd.textContent = ms.description;
    const pctTd = document.createElement('td');
    pctTd.className = 'num';
    pctTd.textContent = ms.percent_billed ? `${formatDecimalInput(ms.percent_billed)} %` : '–';
    const amtTd = document.createElement('td');
    amtTd.className = 'num';
    amtTd.textContent = kroner(ms.amount_nok);
    const stTd = document.createElement('td');
    stTd.textContent = ms.status === 'utstedt' ? t('Utstedt', 'Issued') : t('Utkast', 'Draft');
    tr.append(docTd, descTd, pctTd, amtTd, stTd);
    targets.milestonesBody.append(tr);
  }
  show(targets.milestonesWrap, prof.milestone_invoices.length > 0);
}
