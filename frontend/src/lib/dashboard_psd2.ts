/**
 * Dashboard live open-banking (PSD2) formatting and sync wiring.
 *
 * The overview card layout now lives in `dashboard_hub.ts` and
 * `dashboard_hub_data.ts`; this module keeps currency formatting and the
 * «Synkroniser» button handler focused and reusable.
 */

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

export function wirePsd2LiveSync(
  getActiveCompany: () => Company | null,
  onRefreshed: (company: Company, data: OpenBankingOverviewResponse) => void,
): void {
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
            onRefreshed(current, refreshed);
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
        syncBtn.textContent = t('Synkroniser', 'Sync');
      });
  });
}
