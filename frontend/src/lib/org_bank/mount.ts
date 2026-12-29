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
  clearQuoteCountdownTimer,
  collapseAllAdvancedSections,
  createOrgBankState,
  hasBankIntegrationCallbackParams,
  openAdvancedSection,
  resolveConfiguredOpenBankingProvider,
  scrollIntoViewRespectingMotion,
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

  /** Clear company-specific DOM lists, inputs, QR codes, and notices on company switch. */
  function scrubCompanyDomState(): void {
    state.consentFormOpen = false;
    setUserIdHelpOpen(false);
    const consentForm = maybe<HTMLFormElement>('#bank-tilgang-form');
    if (consentForm !== null) show(consentForm, false);
    const userIdInput = maybe<HTMLInputElement>('#bank-tilgang-user-id');
    if (userIdInput !== null) userIdInput.value = '';
    const sandboxOrgnr = maybe<HTMLInputElement>('#bank-onboarding-orgnr');
    if (sandboxOrgnr !== null) sandboxOrgnr.value = '';
    const feeEmail = maybe<HTMLInputElement>('#bank-fee-email');
    if (feeEmail !== null) feeEmail.value = '';
    const feeCb = maybe<HTMLInputElement>('#bank-fee-accept-checkbox');
    if (feeCb !== null) feeCb.checked = false;
    const feeAcceptBtn = maybe<HTMLButtonElement>('#bank-fee-accept-btn');
    if (feeAcceptBtn !== null) feeAcceptBtn.disabled = true;
    const fxTermsCb = maybe<HTMLInputElement>('#bank-fx-terms-check');
    if (fxTermsCb !== null) fxTermsCb.checked = false;

    const qrSlot = maybe<HTMLElement>('#bank-sca-qr-slot');
    if (qrSlot !== null) qrSlot.replaceChildren();
    const qrBox = maybe<HTMLElement>('#bank-sca-qr-box');
    if (qrBox !== null) show(qrBox, false);

    maybe<HTMLElement>('#bank-signers-list')?.replaceChildren();
    const signersList = maybe<HTMLElement>('#bank-signers-list');
    if (signersList !== null) show(signersList, false);
    maybe<HTMLElement>('#bank-summary')?.replaceChildren();
    const summaryEl = maybe<HTMLElement>('#bank-summary');
    if (summaryEl !== null) show(summaryEl, false);
    maybe<HTMLElement>('#bank-tilganger-list')?.replaceChildren();
    maybe<HTMLElement>('#bank-accounts-list')?.replaceChildren();
    maybe<HTMLElement>('#bank-payments-list')?.replaceChildren();
    maybe<HTMLElement>('#bank-fee-entries-list')?.replaceChildren();
    const feeEntriesDetails = maybe<HTMLDetailsElement>('#bank-fee-entries-details');
    if (feeEntriesDetails !== null) show(feeEntriesDetails, false);
    const feeGateNotice = maybe<HTMLElement>('#bank-pay-fee-gate-notice');
    if (feeGateNotice !== null) show(feeGateNotice, false);
    maybe<HTMLElement>('#bank-basket-list')?.replaceChildren();
    const basketList = maybe<HTMLElement>('#bank-basket-list');
    if (basketList !== null) show(basketList, false);
    maybe<HTMLElement>('#bank-sal-list')?.replaceChildren();
    const salList = maybe<HTMLElement>('#bank-sal-list');
    if (salList !== null) show(salList, false);
    maybe<HTMLElement>('#bank-pay-warnings')?.replaceChildren();
    const payWarnings = maybe<HTMLElement>('#bank-pay-warnings');
    if (payWarnings !== null) show(payWarnings, false);

    el<HTMLDetailsElement>('#bank-avansert').open = false;
    collapseAllAdvancedSections();

    for (const selector of [
      '#bank-main-status',
      '#bank-callback-notice',
      '#bank-tilgang-status',
      '#bank-tilganger-panel-status',
      '#bank-accounts-status',
      '#bank-fee-status',
      '#bank-pay-create-status',
      '#bank-payments-status',
      '#bank-onboarding-status',
    ]) {
      const node = maybe<HTMLElement>(selector);
      if (node !== null) clearStatus(node);
    }
  }

  async function loadForCompany(company: Company): Promise<void> {
    if (company.orgnr === null || isTestCompany(company) || !canInCompany(company, 'ledger:read')) {
      state.loadSeq += 1;
      state.banksLoadSeq += 1;
      clearQuoteCountdownTimer(state);
      state.loadedCompanyId = company.id;
      state.latestStatus = null;
      state.latestFeeStatus = null;
      state.cachedBatches = [];
      state.loadedBanks = [];
      state.stagedBasket = [];
      state.stagedPayroll = [];
      state.fxMetaLoaded = false;
      state.companyTypeCheckedForId = null;
      state.banksFetchedForCompanyId = null;
      state.aisBlockedCompanyId = null;
      scrubCompanyDomState();
      callbacks.onAvailabilityChange(false, true);
      return;
    }

    if (state.loadedCompanyId !== company.id) {
      state.banksLoadSeq += 1;
      clearQuoteCountdownTimer(state);
      state.loadedCompanyId = company.id;
      state.latestStatus = null;
      state.latestFeeStatus = null;
      state.cachedBatches = [];
      state.loadedBanks = [];
      state.stagedBasket = [];
      state.stagedPayroll = [];
      state.fxMetaLoaded = false;
      state.companyTypeCheckedForId = null;
      state.banksFetchedForCompanyId = null;
      state.aisBlockedCompanyId = null;
      scrubCompanyDomState();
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
    const params = new URLSearchParams(window.location.search);
    const flow = params.get('bank_flow') || params.get('ztl_flow');
    if (!flow) return false;
    const company = currentCompany();
    if (company === null || state.latestStatus === null) {
      // Still scrub transient callback/OAuth query parameters so tokens/codes never
      // linger in browser history or Referer headers when bank status is unavailable.
      window.history.replaceState({}, '', `${window.location.pathname}${window.location.hash}`);
      return false;
    }
    state.callbackHandled = true;
    const companyId = company.id;
    const cbStatus = params.get('status');
    // Scrub transient callback/OAuth query parameters immediately so sensitive
    // tokens/codes never linger in the URL bar or re-trigger on reload.
    window.history.replaceState({}, '', `${window.location.pathname}#bankintegrasjon`);
    callbacks.onOpenBankTab();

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
        await getOpenBankingOnboarding(companyId, mayWrite());
      } else if (flow === 'consent') {
        const activeProvider = resolveConfiguredOpenBankingProvider(state.latestStatus);
        const providerConsents = state.latestStatus.consents.filter(
          (c) =>
            Boolean(c.external_consent_id) &&
            (activeProvider === null || c.provider === activeProvider.code),
        );
        const pendingConsents = providerConsents.filter((c) => c.effective_status === 'venter');
        const toRefresh =
          pendingConsents.length > 0 ? pendingConsents.slice(0, 2) : providerConsents.slice(0, 1);
        const refreshedDetails = await Promise.all(
          toRefresh.map((c) => getOpenBankingConsent(companyId, c.id, mayWrite()).catch(() => null)),
        );
        if (currentCompany()?.id !== companyId) return true;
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
              const syncRes = await syncAllOpenBankingAccounts(companyId, {});
              if (currentCompany()?.id !== companyId) return true;
              callbackMessage = formatSyncAllSummary(syncRes, {
                prefix: t('Tilbake fra banken.', 'Back from the bank.'),
              });
              callbackTone =
                syncRes.accounts_failed > 0 && syncRes.accounts_synced === 0 ? 'error' : 'ok';
            } catch {
              if (currentCompany()?.id !== companyId) return true;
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
            .map((p) => getPsd2PaymentStatus(companyId, p.id, mayWrite()).catch(() => null)),
        );
      }
      if (currentCompany()?.id !== companyId) return true;
      await reload(true);
      if (currentCompany()?.id !== companyId) return true;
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

    scrollIntoViewRespectingMotion(el<HTMLElement>('#bankintegrasjon'), { block: 'start' });
    return true;
  }

  return {
    loadForCompany,
    handleCallbackQuery,
    hasCallbackQuery: hasBankIntegrationCallbackParams,
  };
}
