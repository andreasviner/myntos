/**
 * Dashboard live open-banking (PSD2) card rendering and sync wiring.
 *
 * Extracted from `index.astro` so the overview page stays modular while keeping
 * every DOM element, status tone, and i18n string intact.
 */

import { ApiError, type Company } from './api';
import {
  getOpenBankingOverview,
  syncAllOpenBankingAccounts,
  type OpenBankingOverviewResponse,
} from './api_bank_payments';
import { formatSyncAllSummary } from './bank_payments';
import { el, setStatus, show } from './dom';
import { isoDate, kontonummer, kroner } from './format';
import { currentLanguage, t } from './i18n';
import { canInCompany } from './session';

export function formatPsd2AccountAmount(amount: string | null, currency: string): string {
  if (amount === null) return '–';
  const ccy = currency.trim().toUpperCase();
  if (ccy === 'NOK' || ccy === '') return kroner(amount);
  const num = Number(amount);
  if (!Number.isFinite(num)) return `${amount} ${ccy}`;
  return new Intl.NumberFormat(currentLanguage() === 'en' ? 'en-GB' : 'nb-NO', {
    style: 'currency',
    currency: ccy,
    minimumFractionDigits: 2,
  }).format(num);
}

export function renderPsd2LiveCard(company: Company, data: OpenBankingOverviewResponse): void {
  const card = el<HTMLElement>('#psd2-live-card');
  const hasAlerts =
    data.partly_signed_count > 0 ||
    data.pending_approvals_count > 0 ||
    data.completed_unbooked_count > 0 ||
    data.expiring_consents.length > 0 ||
    data.unmatched_bank_lines_count > 0;
  const shouldShow = data.connected_accounts.length > 0 || hasAlerts;
  show(card, shouldShow);
  if (!shouldShow) return;

  const summaryEl = el<HTMLParagraphElement>('#psd2-live-summary');
  if (data.total_booked_nok !== null || data.total_available_nok !== null) {
    const parts: string[] = [];
    if (data.total_booked_nok !== null) {
      parts.push(`${t('Bokført', 'Booked')}: ${kroner(data.total_booked_nok)}`);
    }
    if (data.total_available_nok !== null) {
      parts.push(`${t('Disponibelt', 'Available')}: ${kroner(data.total_available_nok)}`);
    }
    summaryEl.textContent = parts.join(' · ');
    show(summaryEl, true);
  } else {
    show(summaryEl, false);
  }

  const syncBtn = el<HTMLButtonElement>('#psd2-sync-btn');
  show(syncBtn, data.connected_accounts.length > 0 && canInCompany(company, 'ledger:write'));

  const accountsList = el<HTMLUListElement>('#psd2-accounts-list');
  if (data.connected_accounts.length > 0) {
    accountsList.replaceChildren(
      ...data.connected_accounts.map((acct) => {
        const li = document.createElement('li');

        const idWrap = document.createElement('div');
        idWrap.className = 'psd2-acct-id';
        const nameEl = document.createElement('span');
        nameEl.className = 'psd2-acct-name';
        nameEl.textContent = acct.name ?? t('Bankkonto', 'Bank account');

        const metaParts: string[] = [];
        const rawAcctNo = acct.company_bank_account ?? acct.bban ?? acct.iban;
        if (rawAcctNo !== null && rawAcctNo !== '') {
          metaParts.push(kontonummer(rawAcctNo));
        }
        metaParts.push(
          acct.last_synced_at !== null
            ? `${t('Sist synkronisert', 'Last synced')} ${isoDate(acct.last_synced_at)}`
            : t('Ikke synkronisert ennå', 'Not synced yet'),
        );
        const metaEl = document.createElement('span');
        metaEl.className = 'psd2-acct-meta';
        metaEl.textContent = metaParts.join(' · ');
        idWrap.append(nameEl, metaEl);

        const ccy = acct.balance_currency ?? acct.currency ?? 'NOK';
        const balancesWrap = document.createElement('div');
        balancesWrap.className = 'psd2-acct-balances';

        const bookedBox = document.createElement('span');
        bookedBox.className = 'psd2-acct-balance';
        const bookedLbl = document.createElement('span');
        bookedLbl.className = 'psd2-acct-bal-label';
        bookedLbl.textContent = t('Bokført', 'Booked');
        const bookedVal = document.createElement('span');
        bookedVal.className = 'psd2-acct-bal-val';
        bookedVal.textContent = formatPsd2AccountAmount(acct.booked_balance, ccy);
        bookedBox.append(bookedLbl, bookedVal);

        const availBox = document.createElement('span');
        availBox.className = 'psd2-acct-balance';
        const availLbl = document.createElement('span');
        availLbl.className = 'psd2-acct-bal-label';
        availLbl.textContent = t('Disponibelt', 'Available');
        const availVal = document.createElement('span');
        availVal.className = 'psd2-acct-bal-val';
        availVal.textContent = formatPsd2AccountAmount(acct.available_balance, ccy);
        availBox.append(availLbl, availVal);

        balancesWrap.append(bookedBox, availBox);
        li.append(idWrap, balancesWrap);
        return li;
      }),
    );
    show(accountsList, true);
  } else {
    accountsList.replaceChildren();
    show(accountsList, false);
  }

  const alerts: Array<{ text: string; href: string; tone?: 'warn' }> = [];
  if (data.partly_signed_count > 0) {
    const n = data.partly_signed_count;
    alerts.push({
      text: t(
        `${n} ${n === 1 ? 'betaling' : 'betalinger'} venter på 2. BankID-signatur (fire øyne)`,
        `${n} ${n === 1 ? 'payment' : 'payments'} awaiting 2nd BankID signature (four-eyes)`,
      ),
      href: '/organisasjon/#bankintegrasjon',
      tone: 'warn',
    });
  }
  if (data.pending_approvals_count > 0) {
    const n = data.pending_approvals_count;
    alerts.push({
      text: t(
        `${n} ${n === 1 ? 'betaling' : 'betalinger'} venter på BankID-godkjenning`,
        `${n} ${n === 1 ? 'payment' : 'payments'} awaiting BankID approval`,
      ),
      href: '/organisasjon/#bankintegrasjon',
      tone: 'warn',
    });
  }
  if (data.completed_unbooked_count > 0) {
    const n = data.completed_unbooked_count;
    alerts.push({
      text: t(
        `${n} ${n === 1 ? 'fullført bankbetaling' : 'fullførte bankbetalinger'} klar til bokføring`,
        `${n} completed bank ${n === 1 ? 'payment' : 'payments'} ready to book`,
      ),
      href: '/organisasjon/#bankintegrasjon',
    });
  }
  if (data.expiring_consents.length > 0) {
    alerts.push({
      text: t(
        'Banksamtykke utløper snart. Forny med BankID',
        'Bank consent expiring soon. Renew with BankID',
      ),
      href: '/organisasjon/#bankintegrasjon',
      tone: 'warn',
    });
  }
  if (data.unmatched_bank_lines_count > 0) {
    const n = data.unmatched_bank_lines_count;
    alerts.push({
      text: t(
        `${n} ${n === 1 ? 'uavstemt banklinje' : 'uavstemte banklinjer'}`,
        `${n} unmatched bank ${n === 1 ? 'line' : 'lines'}`,
      ),
      href: '/bank/',
    });
  }

  const alertsList = el<HTMLUListElement>('#psd2-alerts-list');
  if (alerts.length > 0) {
    alertsList.replaceChildren(
      ...alerts.map((item) => {
        const li = document.createElement('li');
        const link = document.createElement('a');
        link.className = 'psd2-alert-link';
        link.href = item.href;
        if (item.tone !== undefined) link.dataset.tone = item.tone;
        const span = document.createElement('span');
        span.textContent = item.text;
        const arrow = document.createElement('span');
        arrow.setAttribute('aria-hidden', 'true');
        arrow.textContent = '→';
        link.append(span, arrow);
        li.append(link);
        return li;
      }),
    );
    show(alertsList, true);
  } else {
    alertsList.replaceChildren();
    show(alertsList, false);
  }
}

export function wirePsd2LiveSync(getActiveCompany: () => Company | null): void {
  const syncBtn = el<HTMLButtonElement>('#psd2-sync-btn');
  const syncStatus = el<HTMLParagraphElement>('#psd2-live-status');
  syncBtn.addEventListener('click', () => {
    const company = getActiveCompany();
    if (company === null || !canInCompany(company, 'ledger:write')) return;
    const targetCompanyId = company.id;
    syncBtn.disabled = true;
    syncBtn.textContent = t('Synkroniserer …', 'Syncing …');
    setStatus(syncStatus, '');
    void syncAllOpenBankingAccounts(targetCompanyId)
      .then(async (res) => {
        if (getActiveCompany()?.id !== targetCompanyId) return;
        setStatus(
          syncStatus,
          formatSyncAllSummary(res),
          res.accounts_failed > 0 && res.accounts_synced === 0 ? 'error' : 'ok',
        );
        try {
          const refreshed = await getOpenBankingOverview(targetCompanyId);
          const current = getActiveCompany();
          if (current?.id === targetCompanyId) {
            renderPsd2LiveCard(current, refreshed);
          }
        } catch {
          // Synkroniseringen lyktes; behold meldingen selv om oversikten ikke ble hentet på nytt.
        }
      })
      .catch((error: unknown) => {
        if (getActiveCompany()?.id !== targetCompanyId) return;
        setStatus(
          syncStatus,
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke synkronisert bankkontoene akkurat nå.',
                'Could not sync the bank accounts right now.',
              ),
        );
      })
      .finally(() => {
        syncBtn.disabled = false;
        syncBtn.textContent = t('Synkroniser bank', 'Sync bank');
      });
  });
}
