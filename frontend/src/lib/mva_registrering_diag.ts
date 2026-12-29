/**
 * Controller for GAP-P15 on `/mva-registrering/`:
 * - Excluded-income breakdown («Ikke-medregnet omsetning (siste 12 mnd.)»)
 * - External prior-system turnover («Ekstern omsetning før oppstart»)
 */

import { formatOreBigInt, parseDecimalToOreBigInt, parseOreBigInt } from './amount';
import {
  ApiError,
  updateMvaExternalPriorTurnover,
  type Company,
  type MvaRegistrationOverview,
} from './api';
import { el, setStatus, show } from './dom';
import { formatDecimalInput, kroner } from './format';
import { t } from './i18n';
import { canInCompany } from './session';

export interface MvaRegDiagController {
  render(company: Company, data: MvaRegistrationOverview): void;
  wire(): void;
}

export function createMvaRegDiagController(
  getCompany: () => Company | null,
  onUpdated: (data: MvaRegistrationOverview) => void,
): MvaRegDiagController {
  const breakdownDetails = el<HTMLDetailsElement>('#excluded-breakdown-details');
  const breakdownCount = el<HTMLSpanElement>('#excluded-breakdown-count');
  const breakdownTbody = el<HTMLTableSectionElement>('#excluded-breakdown-tbody');

  const expiredBadge = el<HTMLSpanElement>('#ext-turnover-expired-badge');
  const metricBooked = el<HTMLElement>('#ext-metric-booked');
  const metricApplied = el<HTMLElement>('#ext-metric-applied');
  const metricTotal = el<HTMLElement>('#ext-metric-total');
  const disclaimerEl = el<HTMLParagraphElement>('#ext-turnover-disclaimer');
  const form = el<HTMLFormElement>('#ext-turnover-form');
  const amountInput = el<HTMLInputElement>('#ext-turnover-amount');
  const asOfInput = el<HTMLInputElement>('#ext-turnover-as-of');
  const noteInput = el<HTMLInputElement>('#ext-turnover-note');
  const saveBtn = el<HTMLButtonElement>('#ext-turnover-save');
  const clearBtn = el<HTMLButtonElement>('#ext-turnover-clear');
  const statusEl = el<HTMLParagraphElement>('#ext-turnover-status');

  function renderBreakdown(data: MvaRegistrationOverview): void {
    const items = data.excluded_income_breakdown ?? [];
    if (items.length === 0) {
      breakdownTbody.replaceChildren();
      show(breakdownDetails, false);
      return;
    }

    breakdownCount.textContent =
      items.length === 1
        ? t('(1 post)', '(1 bucket)')
        : t(`(${items.length} poster)`, `(${items.length} buckets)`);

    breakdownTbody.replaceChildren(
      ...items.map((bucket) => {
        const tr = document.createElement('tr');

        const accTd = document.createElement('td');
        const accStrong = document.createElement('strong');
        accStrong.textContent = bucket.account_number;
        accTd.append(accStrong, document.createTextNode(` ${bucket.account_name}`));

        const taxTd = document.createElement('td');
        taxTd.textContent = bucket.tax_code ?? '–';

        const journalTd = document.createElement('td');
        journalTd.textContent = bucket.journal_code;

        const countTd = document.createElement('td');
        countTd.className = 'num';
        countTd.textContent = String(bucket.entry_count);

        const amtTd = document.createElement('td');
        amtTd.className = 'num';
        amtTd.textContent = kroner(bucket.amount);

        const infoTd = document.createElement('td');
        if (bucket.voucher_numbers.length > 0) {
          const vouchersDiv = document.createElement('div');
          vouchersDiv.className = 'excluded-vouchers';
          vouchersDiv.textContent = t(
            `Bilag: ${bucket.voucher_numbers.join(', ')}`,
            `Vouchers: ${bucket.voucher_numbers.join(', ')}`,
          );
          infoTd.append(vouchersDiv);
        }
        const hintDiv = document.createElement('div');
        hintDiv.className = 'excluded-hint';
        hintDiv.textContent = bucket.reclassify_hint;
        infoTd.append(hintDiv);

        const link = document.createElement('a');
        link.href = '/manuelt-bilag/';
        link.className = 'inline-link';
        link.textContent = t('Omklassifiser via Manuelt bilag →', 'Reclassify via Manual voucher →');
        infoTd.append(link);

        tr.append(accTd, taxTd, journalTd, countTd, amtTd, infoTd);
        return tr;
      }),
    );

    show(breakdownDetails, true);
  }

  function renderExternalTurnover(company: Company, data: MvaRegistrationOverview): void {
    const booked = data.booked_taxable_turnover_12m ?? data.rolling_12m_turnover;
    const applied = data.external_prior_turnover_applied ?? '0.00';
    const total = data.total_taxable_turnover_12m ?? data.rolling_12m_turnover;

    metricBooked.textContent = kroner(booked);
    metricApplied.textContent = kroner(applied);
    metricTotal.textContent = kroner(total);

    show(expiredBadge, data.external_prior_turnover_expired === true);

    const disclaimer = data.external_prior_turnover_disclaimer;
    if (data.includes_external_prior_turnover && disclaimer) {
      disclaimerEl.textContent = disclaimer;
      show(disclaimerEl, true);
    } else {
      show(disclaimerEl, false);
    }

    const canWrite = canInCompany(company, 'ledger:write');
    show(form, canWrite);

    const hasStored =
      data.external_prior_turnover_amount !== null &&
      data.external_prior_turnover_amount !== undefined &&
      parseOreBigInt(data.external_prior_turnover_amount) > 0n;
    show(clearBtn, canWrite && hasStored);

    if (document.activeElement !== amountInput) {
      amountInput.value = hasStored
        ? formatDecimalInput(data.external_prior_turnover_amount!)
        : '';
    }
    if (document.activeElement !== asOfInput) {
      asOfInput.value = data.external_prior_turnover_as_of ?? '';
    }
    if (document.activeElement !== noteInput) {
      noteInput.value = data.external_prior_turnover_note ?? '';
    }
  }

  function render(company: Company, data: MvaRegistrationOverview): void {
    renderBreakdown(data);
    renderExternalTurnover(company, data);
  }

  function wire(): void {
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      const company = getCompany();
      if (company === null || !canInCompany(company, 'ledger:write')) return;
      setStatus(statusEl, '');

      const rawAmount = amountInput.value.trim();
      const ore =
        rawAmount === ''
          ? 0n
          : parseDecimalToOreBigInt(rawAmount, { emptyAsZero: false });
      if (ore === null || ore < 0n) {
        setStatus(
          statusEl,
          t('Oppgi et gyldig kronebeløp (f.eks. 32 500,00).', 'Enter a valid amount (e.g. 32,500.00).'),
        );
        amountInput.focus();
        return;
      }
      const isClearing = ore === 0n;
      const cleanedAmount = formatOreBigInt(ore);
      const asOfVal = asOfInput.value.trim() || null;
      if (!isClearing && asOfVal === null) {
        setStatus(
          statusEl,
          t('Velg dato som den eksterne omsetningen gjelder per.', 'Choose the as-of date for the external turnover.'),
        );
        asOfInput.focus();
        return;
      }

      saveBtn.disabled = true;
      clearBtn.disabled = true;
      void updateMvaExternalPriorTurnover(company.id, {
        amount: isClearing ? null : cleanedAmount,
        as_of: isClearing ? null : asOfVal,
        note: isClearing ? null : noteInput.value.trim() || null,
      })
        .then((updated) => {
          onUpdated(updated);
          setStatus(
            statusEl,
            isClearing
              ? t('Ekstern omsetning er nullstilt.', 'External prior turnover cleared.')
              : t(
                  'Ekstern omsetning før oppstart er lagret og tatt med i 12-måneders beregningen.',
                  'External prior turnover saved and included in the 12-month calculation.',
                ),
            'ok',
          );
        })
        .catch((error: unknown) => {
          setStatus(
            statusEl,
            error instanceof ApiError
              ? error.message
              : t(
                  'Kunne ikke lagre ekstern omsetning.',
                  'Could not save external prior turnover.',
                ),
          );
        })
        .finally(() => {
          saveBtn.disabled = false;
          clearBtn.disabled = false;
        });
    });

    clearBtn.addEventListener('click', () => {
      const company = getCompany();
      if (company === null || !canInCompany(company, 'ledger:write')) return;
      setStatus(statusEl, '');
      saveBtn.disabled = true;
      clearBtn.disabled = true;
      void updateMvaExternalPriorTurnover(company.id, {
        amount: null,
        as_of: null,
        note: null,
      })
        .then((updated) => {
          amountInput.value = '';
          asOfInput.value = '';
          noteInput.value = '';
          onUpdated(updated);
          setStatus(
            statusEl,
            t('Ekstern omsetning er nullstilt.', 'External prior turnover cleared.'),
            'ok',
          );
        })
        .catch((error: unknown) => {
          setStatus(
            statusEl,
            error instanceof ApiError
              ? error.message
              : t(
                  'Kunne ikke nullstille ekstern omsetning.',
                  'Could not clear external prior turnover.',
                ),
          );
        })
        .finally(() => {
          saveBtn.disabled = false;
          clearBtn.disabled = false;
        });
    });
  }

  return { render, wire };
}
