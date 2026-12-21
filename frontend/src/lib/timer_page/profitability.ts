/**
 * Project profitability rendering and invoice banner formatting helpers extracted
 * from `timer.astro` so the page stays modular and FX billing banners are unit-tested.
 */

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
  metrics: HTMLElement;
  milestonesBody: HTMLElement;
  milestonesWrap: HTMLElement;
}

/** Populate the «Prosjektlønnsomhet og WIP» panel on `/timer/`. */
export function renderProfitabilityPanel(
  prof: ProjectProfitability,
  targets: ProfitabilityDomTargets,
): void {
  targets.title.textContent = t(
    `${prof.project_code} ${prof.project_name} – lønnsomhet og WIP`,
    `${prof.project_code} ${prof.project_name} – profitability and WIP`,
  );
  const subParts = [
    translateText(billingTypeLabel(prof.billing_type)),
    prof.party_name ? t(`Kunde: ${prof.party_name}`, `Customer: ${prof.party_name}`) : null,
    prof.billing_type === 'fastpris' && prof.fixed_price_amount
      ? t(
          `Fastpris: ${kroner(prof.fixed_price_amount)} (${formatDecimalInput(prof.progress_percent)} % fremdrift)`,
          `Fixed price: ${kroner(prof.fixed_price_amount)} (${formatDecimalInput(prof.progress_percent)}% progress)`,
        )
      : null,
    prof.parent_project_code
      ? t(
          `Underprosjekt av ${prof.parent_project_code}`,
          `Sub-project of ${prof.parent_project_code}`,
        )
      : null,
  ].filter((part): part is string => Boolean(part));
  targets.subtitle.textContent = subParts.join(' · ');
  show(targets.subWrap, prof.sub_project_count > 0);

  targets.metrics.replaceChildren();
  const marginVal = Number(prof.gross_margin_nok);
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
      sub:
        prof.draft_billed_nok !== '0.00'
          ? t(`Utkast: ${kroner(prof.draft_billed_nok)}`, `Drafts: ${kroner(prof.draft_billed_nok)}`)
          : undefined,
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

  targets.milestonesBody.replaceChildren();
  for (const ms of prof.milestone_invoices) {
    const tr = document.createElement('tr');
    const docTd = document.createElement('td');
    docTd.textContent = ms.document_number
      ? t(`Faktura ${ms.document_number}`, `Invoice ${ms.document_number}`)
      : t(`Utkast #${ms.sales_document_id}`, `Draft #${ms.sales_document_id}`);
    const descTd = document.createElement('td');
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
