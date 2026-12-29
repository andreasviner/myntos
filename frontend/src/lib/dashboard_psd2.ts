/**
 * Dashboard live open-banking (PSD2) formatting and sync wiring.
 *
 * The overview card layout now lives in `dashboard_hub.ts` and
 * `dashboard_hub_data.ts`; this module keeps currency formatting and the
 * «Synkroniser» button handler focused and reusable.
 */

import { isZeroDecimal } from './amount';
import { ApiError, type Company } from './api';
import {
  getOpenBankingOverview,
  syncAllOpenBankingAccounts,
  type OpenBankingOverviewResponse,
} from './api_bank_payments';
import { formatSyncAllSummary } from './bank_payments';
import { el, setStatus } from './dom';
import { kroner } from './format';
import { currentLanguage, t } from './i18n';
import { canInCompany } from './session';

const DECIMAL_STRING_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;

export function formatPsd2AccountAmount(amount: string | null, currency: string): string {
  if (amount === null) return '–';
  const trimmed = amount.trim();
  if (trimmed === '') return '–';
  const ccy = currency.trim().toUpperCase();
  const normalized = isZeroDecimal(trimmed) ? '0.00' : trimmed;
  if (ccy === 'NOK' || ccy === '') return kroner(normalized);
  if (!/^[A-Z]{3}$/.test(ccy)) return `${trimmed} ${ccy}`;
  const isPlainDecimal = DECIMAL_STRING_RE.test(normalized);
  const num = Number(normalized);
  if (!isPlainDecimal && !Number.isFinite(num)) return `${trimmed} ${ccy}`;
  try {
    const formatter = new Intl.NumberFormat(currentLanguage() === 'en' ? 'en-GB' : 'nb-NO', {
      style: 'currency',
      currency: ccy,
      minimumFractionDigits: 2,
    });
    if (isPlainDecimal) {
      // Pass the exact decimal string (ECMA-402 v3) so large foreign balances never suffer float drift.
      return formatter.format(normalized as `${number}`);
    }
    return formatter.format(num === 0 ? 0 : num);
  } catch {
    return `${trimmed} ${ccy}`;
  }
}

export function wirePsd2LiveSync(
  getActiveCompany: () => Company | null,
  onRefreshed: (company: Company, data: OpenBankingOverviewResponse) => void,
): void {
  const syncBtn = el<HTMLButtonElement>('#psd2-sync-btn');
  const syncStatus = el<HTMLParagraphElement>('#psd2-live-status');
  let syncTicket = 0;
  syncBtn.addEventListener('click', () => {
    const company = getActiveCompany();
    if (company === null || !canInCompany(company, 'ledger:write')) return;
    const targetCompanyId = company.id;
    const ticket = ++syncTicket;
    syncBtn.disabled = true;
    syncBtn.textContent = t('Synkroniserer …', 'Syncing …');
    setStatus(syncStatus, '');
    void syncAllOpenBankingAccounts(targetCompanyId)
      .then(async (res) => {
        if (ticket !== syncTicket || getActiveCompany()?.id !== targetCompanyId) return;
        setStatus(
          syncStatus,
          formatSyncAllSummary(res),
          res.accounts_failed > 0 && res.accounts_synced === 0 ? 'error' : 'ok',
        );
        try {
          const refreshed = await getOpenBankingOverview(targetCompanyId);
          const current = getActiveCompany();
          if (ticket === syncTicket && current?.id === targetCompanyId) {
            onRefreshed(current, refreshed);
          }
        } catch {
          // Synkroniseringen lyktes; behold meldingen selv om oversikten ikke ble hentet på nytt.
        }
      })
      .catch((error: unknown) => {
        if (ticket !== syncTicket || getActiveCompany()?.id !== targetCompanyId) return;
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
        if (ticket !== syncTicket) return;
        syncBtn.disabled = false;
        syncBtn.textContent = t('Synkroniser', 'Sync');
      });
  });
}
