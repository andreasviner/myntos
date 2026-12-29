/**
 * Step 1 target summary card builder for the PSD2 payment review dialog.
 */

import { isoDate, kontonummer } from '../format';
import { t } from '../i18n';
import { parseOre, sumDecimalStrings } from '../meldinger';
import { createEl, formatMoneyWithCurrency, type Psd2PayTarget } from './helpers';

export interface TargetSummaryCardResult {
  summaryCard: HTMLDivElement;
  reviewTotalAmount: string;
  reviewTotalCurrency: string;
}

export function buildTargetSummaryCard(target: Psd2PayTarget): TargetSummaryCardResult {
  const summaryCard = createEl('div', 'psd2-pay-summary');
  const summaryList = createEl('ul', 'psd2-pay-summary-list');

  let reviewTotalAmount = '0.00';
  let reviewTotalCurrency = 'NOK';

  if (target.kind === 'supplier_invoices') {
    const currencies = new Set(target.invoices.map((inv) => (inv.currency || 'NOK').toUpperCase()));
    const singleCcy = currencies.size === 1 ? [...currencies][0] : null;
    if (singleCcy) {
      reviewTotalCurrency = singleCcy;
      reviewTotalAmount = sumDecimalStrings(target.invoices.map((i) => i.amount));
    }

    for (const inv of target.invoices) {
      const li = createEl('li', 'psd2-pay-summary-item');
      const main = createEl('div', 'psd2-pay-summary-main');
      main.appendChild(createEl('strong', undefined, `${inv.supplier_name} · ${inv.invoice_number}`));
      const metaParts = [t(`Forfall ${isoDate(inv.due_date)}`, `Due ${isoDate(inv.due_date)}`)];
      if (inv.payment_reference) metaParts.push(`Ref/KID: ${inv.payment_reference}`);
      if (inv.supplier_bank_account) {
        metaParts.push(
          t(
            `Konto ${kontonummer(inv.supplier_bank_account)}`,
            `Account ${kontonummer(inv.supplier_bank_account)}`,
          ),
        );
      }
      main.appendChild(createEl('small', undefined, metaParts.join(' · ')));
      li.append(
        main,
        createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(inv.amount, inv.currency)),
      );
      summaryList.appendChild(li);
    }
    summaryCard.appendChild(summaryList);

    const totalRow = createEl('div', 'psd2-pay-total');
    totalRow.append(
      createEl('span', undefined, 'Totalt å betale'),
      createEl(
        'span',
        'psd2-pay-amount',
        singleCcy
          ? formatMoneyWithCurrency(reviewTotalAmount, singleCcy)
          : `${target.invoices.length} fakturaer (flere valutaer)`,
      ),
    );
    summaryCard.appendChild(totalRow);
  } else if (target.kind === 'payroll_run') {
    const hasTax = parseOre(target.totalForskuddstrekk) > 0n;
    const netItem = createEl('li', 'psd2-pay-summary-item');
    const netMain = createEl('div', 'psd2-pay-summary-main');
    netMain.append(
      createEl('strong', undefined, `Nettolønn (${target.employeeCount} ansatte)`),
      createEl(
        'small',
        undefined,
        `Lønnsperiode ${target.period} · Utbetalingsdato ${isoDate(target.payday)}`,
      ),
    );
    netItem.append(
      netMain,
      createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(target.totalNet)),
    );
    summaryList.appendChild(netItem);

    const taxItem = createEl('li', 'psd2-pay-summary-item');
    const taxMain = createEl('div', 'psd2-pay-summary-main');
    taxMain.append(
      createEl('strong', undefined, 'Forskuddstrekk til Skatteetaten'),
      createEl('small', undefined, 'Konto 7694.05.24802 · Forfall neste virkedag'),
    );
    taxItem.append(
      taxMain,
      createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(target.totalForskuddstrekk)),
    );
    taxItem.hidden = !hasTax;
    summaryList.appendChild(taxItem);
    summaryCard.appendChild(summaryList);

    reviewTotalAmount = hasTax
      ? sumDecimalStrings([target.totalNet, target.totalForskuddstrekk])
      : target.totalNet;

    const totalRow = createEl('div', 'psd2-pay-total');
    const totalAmtEl = createEl(
      'span',
      'psd2-pay-amount',
      formatMoneyWithCurrency(reviewTotalAmount),
    );
    totalRow.append(createEl('span', undefined, 'Totalt å utbetale'), totalAmtEl);
    summaryCard.appendChild(totalRow);
    // Keep reference for live toggle updates in pay_dialog.ts.
    summaryCard.dataset.payrollTotalTarget = '1';
    totalAmtEl.dataset.role = 'payroll-total-amount';
    taxItem.dataset.role = 'payroll-tax-row';
  } else if (target.kind === 'mva_filing') {
    reviewTotalAmount = target.amount;
    const li = createEl('li', 'psd2-pay-summary-item');
    const main = createEl('div', 'psd2-pay-summary-main');
    main.append(
      createEl('strong', undefined, `Skatteetaten · MVA ${target.periodLabel}`),
      createEl(
        'small',
        undefined,
        t(
          `Konto ${kontonummer(target.account)} · KID ${target.kid}${target.dueDate ? ` · Frist ${isoDate(target.dueDate)}` : ''}`,
          `Account ${kontonummer(target.account)} · KID ${target.kid}${target.dueDate ? ` · Due ${isoDate(target.dueDate)}` : ''}`,
        ),
      ),
    );
    li.append(main, createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(target.amount)));
    summaryList.appendChild(li);
    summaryCard.appendChild(summaryList);

    const totalRow = createEl('div', 'psd2-pay-total');
    totalRow.append(
      createEl('span', undefined, 'Totalt å betale'),
      createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(target.amount)),
    );
    summaryCard.appendChild(totalRow);
  } else {
    reviewTotalAmount = target.amount;
    const li = createEl('li', 'psd2-pay-summary-item');
    const main = createEl('div', 'psd2-pay-summary-main');
    const details = [
      t(`Konto ${kontonummer(target.account)}`, `Account ${kontonummer(target.account)}`),
    ];
    if (target.kid) details.push(`KID ${target.kid}`);
    if (target.dueDate) {
      details.push(t(`Forfall ${isoDate(target.dueDate)}`, `Due ${isoDate(target.dueDate)}`));
    }
    main.append(
      createEl('strong', undefined, `Skatteetaten · ${target.title}`),
      createEl('small', undefined, details.join(' · ')),
    );
    li.append(main, createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(target.amount)));
    summaryList.appendChild(li);
    summaryCard.appendChild(summaryList);

    const totalRow = createEl('div', 'psd2-pay-total');
    totalRow.append(
      createEl('span', undefined, 'Totalt å betale'),
      createEl('span', 'psd2-pay-amount', formatMoneyWithCurrency(target.amount)),
    );
    summaryCard.appendChild(totalRow);
  }

  return { summaryCard, reviewTotalAmount, reviewTotalCurrency };
}
