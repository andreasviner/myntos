/**
 * Lifecycle orchestrator for the `/organisasjon/#bankintegrasjon` controller.
 */

import type { Company } from '../api';
import {
  getOpenBankingConsent,
  getOpenBankingOnboarding,
  getOpenBankingStatus,
  getPsd2FeeStatus,
  getPsd2PaymentStatus,
  listPaymentBatches,
  syncAllOpenBankingAccounts,
} from '../api_bank_payments';
import { formatSyncAllSummary, needsInitialConsentSync } from '../bank_payments';
import { clearStatus, el, maybe, setStatus, show } from '../dom';
import { todayIso } from '../format';
import { t } from '../i18n';
import { canInCompany, isTestCompany } from '../session';
import { bindAccountAndFeeEvents, updatePayFeeEstimate } from './accounts_fees';
import {
  bindConsentEvents,
  loadBanksForConsent,
  openConsentForm,
  syncBankUserIdHelp,
} from './consents';
import { bindOnboardingEvents, startOrResumeOnboarding } from './onboarding';
import { renderAll } from './overview';
import { bindPaymentFormEvents } from './payments_forms';
import {
  bindPaymentListEvents,
  renderStagedBasket,
  renderStagedPayroll,
} from './payments_view';
import {
  collapseAllAdvancedSections,
  createOrgBankState,
  hasBankIntegrationCallbackParams,
  openAdvancedSection,
  setUserIdHelpOpen,
  type OrgBankActions,
  type OrgBankContext,
  type OrgBankIntegrationCallbacks,
  type OrgBankIntegrationController,
} from './state';

export function mountOrgBankIntegration(
  callbacks: OrgBankIntegrationCallbacks,
): OrgBankIntegrationController {
  const state = createOrgBankState();

  const currentCompany = (): Company | null => callbacks.getCompany();
  const mayManage = (): boolean => canInCompany(currentCompany(), 'organization:manage');
  const mayWrite = (): boolean => canInCompany(currentCompany(), 'ledger:write');
  const mayManageBilling = (): boolean => canInCompany(currentCompany(), 'billing:manage');

  // Default payment dates to today.
  el<HTMLInputElement>('#bank-dom-due').value = todayIso();
  el<HTMLInputElement>('#bank-intl-due').value = todayIso();
  el<HTMLInputElement>('#bank-pay-sal-due').value = todayIso();

  const actions = {} as OrgBankActions;
  const ctx: OrgBankContext = {
    callbacks,
    state,
    currentCompany,
    mayManage,
    mayWrite,
    mayManageBilling,
    actions,
  };

  async function reload(notifyParent = false): Promise<void> {
    const company = currentCompany();
    if (company === null) return;
    const targetId = company.id;
    const [refreshed, feeStatus, batches] = await Promise.all([
      getOpenBankingStatus(targetId),
      getPsd2FeeStatus(targetId).catch(() => null),
      listPaymentBatches(targetId).catch(() => []),
    ]);
    if (currentCompany()?.id !== targetId) return;
    state.cachedBatches = batches;
    renderAll(ctx, refreshed, feeStatus);
    if (notifyParent) {
      await callbacks.onCompanyDataChanged();
    }
  }

  actions.renderAll = (data, feeStatus) => renderAll(ctx, data, feeStatus);
  actions.reload = reload;
  actions.openConsentForm = () => openConsentForm(ctx);
  actions.syncBankUserIdHelp = () => syncBankUserIdHelp(ctx);
  actions.loadBanksForConsent = (country) => loadBanksForConsent(ctx, country);
  actions.updatePayFeeEstimate = () => updatePayFeeEstimate(ctx);
  actions.renderStagedBasket = () => renderStagedBasket(ctx);
  actions.renderStagedPayroll = () => renderStagedPayroll(ctx);
  actions.startOrResumeOnboarding = (btn, options) => startOrResumeOnboarding(ctx, btn, options);

  bindOnboardingEvents(ctx);
  bindConsentEvents(ctx);
  bindAccountAndFeeEvents(ctx);
  bindPaymentFormEvents(ctx);
  bindPaymentListEvents(ctx);

  async function loadForCompany(company: Company): Promise<void> {
    if (company.orgnr === null || isTestCompany(company) || !canInCompany(company, 'ledger:read')) {
      state.loadedCompanyId = company.id;
      state.latestStatus = null;
      state.latestFeeStatus = null;
      state.cachedBatches = [];
      state.loadedBanks = [];
      state.consentFormOpen = false;
      el<HTMLDetailsElement>('#bank-avansert').open = false;
      collapseAllAdvancedSections();
      callbacks.onAvailabilityChange(false, true);
      return;
    }

    if (state.loadedCompanyId !== company.id) {
      state.loadedCompanyId = company.id;
      state.latestStatus = null;
      state.latestFeeStatus = null;
      state.cachedBatches = [];
      state.loadedBanks = [];
      state.stagedBasket = [];
      state.stagedPayroll = [];
      state.fxMetaLoaded = false;
      state.companyTypeCheckedForId = null;
      state.aisBlockedCompanyId = null;
      state.consentFormOpen = false;
      setUserIdHelpOpen(false);
      el<HTMLDetailsElement>('#bank-avansert').open = false;
      collapseAllAdvancedSections();
      clearStatus(el<HTMLElement>('#bank-main-status'));
      clearStatus(el<HTMLElement>('#bank-callback-notice'));
      const tilgangStatus = maybe<HTMLElement>('#bank-tilgang-status');
      if (tilgangStatus !== null) clearStatus(tilgangStatus);
      const tilgangerPanelStatus = maybe<HTMLElement>('#bank-tilganger-panel-status');
      if (tilgangerPanelStatus !== null) clearStatus(tilgangerPanelStatus);
      clearStatus(el<HTMLElement>('#bank-accounts-status'));
      clearStatus(el<HTMLElement>('#bank-fee-status'));
      clearStatus(el<HTMLElement>('#bank-payments-status'));
      clearStatus(el<HTMLElement>('#bank-onboarding-status'));
    }

    const seq = ++state.loadSeq;
    const targetId = company.id;
    try {
      const [statusData, feeStatus, batches] = await Promise.all([
        getOpenBankingStatus(targetId),
        getPsd2FeeStatus(targetId).catch(() => null),
        listPaymentBatches(targetId).catch(() => []),
      ]);
      if (seq !== state.loadSeq || currentCompany()?.id !== targetId) return;
      state.cachedBatches = batches;
      renderAll(ctx, statusData, feeStatus);
    } catch {
      if (seq !== state.loadSeq || currentCompany()?.id !== targetId) return;
      callbacks.onAvailabilityChange(false, true);
    }
  }

  async function handleCallbackQuery(): Promise<boolean> {
    if (state.callbackHandled) return false;
    const company = currentCompany();
    if (company === null || state.latestStatus === null) return false;
    const params = new URLSearchParams(window.location.search);
    const flow = params.get('bank_flow') || params.get('ztl_flow');
    if (!flow) return false;
    state.callbackHandled = true;
    callbacks.onOpenBankTab();

    const cbStatus = params.get('status');
    const notice = el<HTMLElement>('#bank-callback-notice');
    if (cbStatus === 'cancelled' || cbStatus === 'rejected') {
      setStatus(
        notice,
        'BankID-steget ble avbrutt eller avvist. Eventuelle ugodkjente betalinger eller påbegynte steg ligger fortsatt klare her i Myntos.',
      );
      show(notice, true);
    }
    try {
      let callbackMessage: string | null = null;
      let callbackTone: 'ok' | 'error' = 'ok';
      if (flow === 'onboarding') {
        await getOpenBankingOnboarding(company.id, mayWrite());
      } else if (flow === 'consent') {
        const pendingConsents = state.latestStatus.consents.filter(
          (c) =>
            c.provider === 'ztl' && c.external_consent_id && c.effective_status === 'venter',
        );
        const toRefresh =
          pendingConsents.length > 0
            ? pendingConsents.slice(0, 2)
            : state.latestStatus.consents
                .filter((c) => c.provider === 'ztl' && c.external_consent_id)
                .slice(0, 1);
        const refreshedDetails = await Promise.all(
          toRefresh.map((c) => getOpenBankingConsent(company.id, c.id, mayWrite()).catch(() => null)),
        );
        const activeDetail = refreshedDetails.find(
          (d) =>
            d !== null && (d.effective_status === 'aktiv' || d.effective_status === 'utlop_snart'),
        );
        if (activeDetail && (!cbStatus || cbStatus === 'success')) {
          if (mayWrite() && needsInitialConsentSync(activeDetail.connected_accounts)) {
            setStatus(
              notice,
              t(
                'Tilbake fra banken. Henter saldo og transaksjoner …',
                'Back from the bank. Fetching balance and transactions …',
              ),
              'ok',
            );
            show(notice, true);
            try {
              const syncRes = await syncAllOpenBankingAccounts(company.id, {});
              callbackMessage = formatSyncAllSummary(syncRes, {
                prefix: t('Tilbake fra banken.', 'Back from the bank.'),
              });
              callbackTone =
                syncRes.accounts_failed > 0 && syncRes.accounts_synced === 0 ? 'error' : 'ok';
            } catch {
              callbackMessage = t(
                'Tilbake fra banken. Samtykket er aktivt, men førstegangssynk feilet. Trykk «Synkroniser alle kontoer» for å prøve igjen.',
                'Back from the bank. Consent is active, but the initial sync failed. Press "Sync all accounts" to try again.',
              );
              callbackTone = 'error';
            }
          } else if (activeDetail.connected_accounts.some((a) => a.company_bank_account_id === null)) {
            openAdvancedSection('bank-accounts-panel', { collapseOthers: true });
            callbackMessage = t(
              'Tilbake fra banken. Samtykket er aktivt. Trykk «Registrer i selskapet» på bankkontoen under for å synkronisere transaksjoner.',
              'Back from the bank. Consent is active. Press "Register in company" on the bank account below to sync transactions.',
            );
          }
        }
      } else if (flow === 'approve' || flow === 'cancel') {
        openAdvancedSection('bank-payments-panel', { collapseOthers: true });
        const activePays = state.latestStatus.payments.filter(
          (p) =>
            p.external_payment_id &&
            p.status !== 'Completed' &&
            p.status !== 'Cancelled' &&
            p.status !== 'Rejected',
        );
        await Promise.all(
          activePays
            .slice(0, 10)
            .map((p) => getPsd2PaymentStatus(company.id, p.id, mayWrite()).catch(() => null)),
        );
      }
      await reload(true);
      if (!cbStatus || cbStatus === 'success') {
        setStatus(
          notice,
          callbackMessage ??
            t(
              'Tilbake fra banken – status er oppdatert.',
              'Back from the bank – status updated.',
            ),
          callbackTone,
        );
        show(notice, true);
      }
    } catch {
      // Non-fatal: user can press «Oppdater status» manually.
    }

    // Strip transient callback query parameters while staying on #bankintegrasjon.
    window.history.replaceState({}, '', `${window.location.pathname}#bankintegrasjon`);
    el<HTMLElement>('#bankintegrasjon').scrollIntoView({ behavior: 'smooth', block: 'start' });
    return true;
  }

  return {
    loadForCompany,
    handleCallbackQuery,
    hasCallbackQuery: hasBankIntegrationCallbackParams,
  };
}
