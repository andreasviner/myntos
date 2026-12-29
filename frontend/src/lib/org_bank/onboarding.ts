/**
 * ZTL company onboarding, international-payments enablement, and deactivation flows.
 */

import { ApiError } from '../api';
import {
  cancelOpenBankingOnboarding,
  deactivateZtlSubscription,
  enableInternationalPayments,
  getOpenBankingConsent,
  getOpenBankingOnboarding,
  getSupportedCompanyTypes,
  startOpenBankingOnboarding,
  type BankOnboarding,
} from '../api_bank_payments';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import { onboardingStatusBadge } from '../bank_payments';
import { clearStatus, el, maybe, setStatus, show } from '../dom';
import { t } from '../i18n';
import { safeExternalHttpsUrl } from '../links';
import {
  errorMessage,
  keepDisabledWhileNavigating,
  scrollIntoViewRespectingMotion,
  type OrgBankContext,
} from './state';

export async function checkCompanyTypeEligibility(
  ctx: OrgBankContext,
  companyId: number,
): Promise<void> {
  const note = el<HTMLElement>('#bank-company-type-note');
  try {
    const info = await getSupportedCompanyTypes(companyId, 'NO');
    if (ctx.currentCompany()?.id !== companyId) return;
    if (info.company_supported === false && info.company_organisation_form) {
      const codes = info.company_types
        .map((item) => item.code)
        .sort()
        .join(', ');
      note.textContent = `Selskapsformen ${info.company_organisation_form} støttes ikke for automatisk bankintegrasjon i Norge. Støttede selskapsformer: ${codes}. Du kan fortsatt bruke manuell camt.053, OCR/camt.054 og pain.001.`;
      show(note, true);
    } else {
      show(note, false);
    }
  } catch {
    show(note, false);
  }
}

export function renderOnboardingDetails(
  ctx: OrgBankContext,
  ob: BankOnboarding | null,
  paymentsOb: BankOnboarding | null,
  aisReady: boolean,
  paymentsEnabled: boolean,
  paymentsOnboardingActive: boolean,
  ztlEnv: string,
  planAllowed: boolean,
): void {
  const effectiveOb = paymentsOb ?? ob;
  const badgeEl = el<HTMLElement>('#bank-onboarding-badge');
  const badge = paymentsEnabled
    ? { label: 'Full bankintegrasjon', tone: 'ok' as const }
    : aisReady && paymentsOnboardingActive
      ? { label: 'Pågår', tone: 'warn' as const }
      : aisReady
        ? { label: 'Kun kontoutskrifter og saldo', tone: 'ok' as const }
        : onboardingStatusBadge(effectiveOb?.status);
  badgeEl.textContent = badge.label;
  badgeEl.className = `org-bank-pill org-bank-pill-${badge.tone}`;

  const meta = el<HTMLElement>('#bank-onboarding-meta');
  if (effectiveOb) {
    const parts = [
      `Org.nr ${effectiveOb.organization_number} (${effectiveOb.country_code})`,
      aisReady && !paymentsEnabled ? 'Kun kontoutskrifter og saldo' : null,
      effectiveOb.signing_status ? `Signering: ${effectiveOb.signing_status}` : null,
      effectiveOb.international_payments_status
        ? `Utland: ${effectiveOb.international_payments_status}`
        : null,
    ].filter(Boolean);
    meta.textContent = parts.join(' · ');
    show(meta, true);
  } else {
    show(meta, false);
  }

  const signersList = el<HTMLElement>('#bank-signers-list');
  signersList.replaceChildren();
  if (paymentsOb && paymentsOb.signers.length > 0 && paymentsOb.status !== 'Accepted') {
    for (const signer of paymentsOb.signers) {
      const li = document.createElement('li');
      li.className = 'org-bank-staged-item';
      const left = document.createElement('span');
      const nameSpan = document.createElement('span');
      nameSpan.dataset.noTranslate = '';
      nameSpan.textContent = signer.name;
      left.append(
        nameSpan,
        ` · ${signer.status === 'Signed' ? t('Signert', 'Signed') : t('Venter på signering', 'Awaiting signature')}`,
      );
      li.append(left);
      const safeSignerUrl = safeExternalHttpsUrl(signer.signing_url);
      if (safeSignerUrl !== null && signer.status !== 'Signed' && planAllowed && ctx.mayManage()) {
        const a = document.createElement('a');
        a.className = 'btn btn-ghost btn-small';
        a.href = safeSignerUrl;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.textContent = 'Signer avtale';
        li.append(a);
      }
      signersList.append(li);
    }
    show(signersList, true);
  } else {
    show(signersList, false);
  }

  show(el<HTMLElement>('#bank-sandbox-opts'), ztlEnv === 'sandbox' && ctx.mayManage());

  const cancelBtn = el<HTMLButtonElement>('#bank-onboarding-cancel');
  const intlBtn = el<HTMLButtonElement>('#bank-onboarding-intl');
  const refreshBtn = el<HTMLButtonElement>('#bank-onboarding-refresh');
  const deactivateOpen = el<HTMLButtonElement>('#bank-sub-deactivate-open');
  const deactivateConfirm = el<HTMLElement>('#bank-sub-deactivate-confirm');

  refreshBtn.disabled = !planAllowed || !ctx.mayWrite();
  show(refreshBtn, ctx.mayWrite() && planAllowed);
  cancelBtn.disabled = !planAllowed;
  intlBtn.disabled = !planAllowed;

  show(cancelBtn, ctx.mayManage() && paymentsOnboardingActive && planAllowed);
  const crossBorderEnabled = paymentsOb?.international_payments_status === 'ENABLED';
  show(intlBtn, ctx.mayManage() && paymentsEnabled && !crossBorderEnabled && planAllowed);
  const hasActiveIntegration = aisReady || paymentsEnabled;
  show(deactivateOpen, ctx.mayManage() && hasActiveIntegration);
  if (!hasActiveIntegration) {
    show(deactivateConfirm, false);
  }
}

export async function startOrResumeOnboarding(
  ctx: OrgBankContext,
  btn: HTMLButtonElement,
  options: { aisOnly: boolean; statusNode?: HTMLElement },
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayManage() || btn.disabled) return;
  const companyId = company.id;
  const { aisOnly } = options;
  const statusNode = options.statusNode ?? el<HTMLElement>('#bank-main-status');
  clearStatus(statusNode);
  btn.disabled = true;
  let navigating = false;
  try {
    const isSandbox = ctx.state.latestStatus?.ztl_environment === 'sandbox';
    const country = isSandbox
      ? ((el<HTMLSelectElement>('#bank-onboarding-country').value as 'NO' | 'SE' | 'DK') || 'NO')
      : 'NO';
    const orgOverride = isSandbox
      ? el<HTMLInputElement>('#bank-onboarding-orgnr').value.trim() || null
      : null;
    const ob = await startOpenBankingOnboarding(companyId, {
      redirect_url: aisOnly
        ? null
        : `${window.location.origin}/organisasjon/?bank_flow=onboarding`,
      country_code: country,
      organization_number_override: orgOverride,
      ais_only: aisOnly,
    });
    if (ctx.currentCompany()?.id !== companyId) return;
    const safeOnboardingUrl = safeExternalHttpsUrl(ob.onboarding_url);
    if (ob.status === 'Accepted' && ob.ais_only) {
      setStatus(
        statusNode,
        'Kontoutskrifter og saldo er aktivert. Koble til bankkontoen med BankID under.',
        'ok',
      );
      ctx.state.consentFormOpen = true;
    } else if (ob.status === 'Accepted') {
      setStatus(statusNode, 'Selskapet er allerede godkjent for bankintegrasjon.', 'ok');
      ctx.state.consentFormOpen = true;
    } else if (safeOnboardingUrl !== null) {
      navigating = true;
      keepDisabledWhileNavigating(btn, () => {
        btn.disabled = !ctx.state.latestStatus?.plan_allowed || !ctx.mayManage();
      });
      setStatus(statusNode, 'Selskapsgodkjenning startet. Sender deg videre til ZTL …', 'ok');
      window.location.assign(safeOnboardingUrl);
      return;
    } else {
      setStatus(statusNode, 'Selskapsgodkjenning oppdatert.', 'ok');
    }
    const okMsg = statusNode.textContent || 'Selskapsgodkjenning oppdatert.';
    await refreshSafely(
      () => ctx.actions.reload(true),
      () => {
        if (ctx.currentCompany()?.id !== companyId) return;
        setStatus(statusNode, refreshFailedNotice(okMsg), 'ok');
      },
    );
    if (ctx.currentCompany()?.id !== companyId) return;
    if (ctx.state.consentFormOpen) {
      ctx.actions.syncBankUserIdHelp();
      const form = maybe<HTMLFormElement>('#bank-tilgang-form');
      if (form !== null) scrollIntoViewRespectingMotion(form, { block: 'nearest' });
    }
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    if (aisOnly && error instanceof ApiError && error.status === 409) {
      // ZTL's welcome registry already holds a prior full onboarding for this
      // org.nr. (e.g. started externally or cancelled earlier). Switch this
      // company's view immediately to the «Start oppsett hos ZTL ↗» fallback so
      // the user has a direct working action instead of a dead button.
      ctx.state.aisBlockedCompanyId = companyId;
      if (ctx.state.latestStatus !== null) {
        ctx.actions.renderAll(ctx.state.latestStatus, ctx.state.latestFeeStatus);
      }
    }
    setStatus(statusNode, errorMessage(error, 'Fikk ikke startet selskapsgodkjenning.'));
  } finally {
    if (!navigating) {
      btn.disabled = !ctx.state.latestStatus?.plan_allowed || !ctx.mayManage();
    }
  }
}

export async function refreshMainStatus(
  ctx: OrgBankContext,
  btn: HTMLButtonElement,
  statusNode: HTMLElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite() || btn.disabled) return;
  const companyId = company.id;
  clearStatus(statusNode);
  btn.disabled = true;
  try {
    const ob = await getOpenBankingOnboarding(companyId, true);
    if (ctx.currentCompany()?.id !== companyId) return;
    const pending = ctx.state.latestStatus?.consents.find(
      (c) => Boolean(c.external_consent_id) && c.effective_status === 'venter',
    );
    if (pending) {
      await getOpenBankingConsent(companyId, pending.id, true).catch(() => null);
      if (ctx.currentCompany()?.id !== companyId) return;
    }
    await refreshAfterWrite(
      () => ctx.actions.reload(true),
      statusNode,
      ob
        ? `Status for selskapsgodkjenning: ${onboardingStatusBadge(ob.status).label}.`
        : 'Ingen selskapsgodkjenning registrert ennå.',
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke oppdatert status for bankintegrasjon.'));
  } finally {
    btn.disabled = false;
  }
}

export async function cancelPendingOnboarding(
  ctx: OrgBankContext,
  btn: HTMLButtonElement,
  statusNode: HTMLElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayManage() || btn.disabled) return;
  const companyId = company.id;
  clearStatus(statusNode);
  btn.disabled = true;
  try {
    await cancelOpenBankingOnboarding(companyId);
    if (ctx.currentCompany()?.id !== companyId) return;
    await refreshAfterWrite(
      () => ctx.actions.reload(true),
      statusNode,
      'Selskapsgodkjenningen er avbrutt. Du kan starte på nytt ved behov.',
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke avbrutt selskapsgodkjenningen.'));
  } finally {
    btn.disabled = false;
  }
}

export function bindOnboardingEvents(ctx: OrgBankContext): void {
  el<HTMLButtonElement>('#bank-start-ais-btn').addEventListener('click', () => {
    if (!ctx.state.latestStatus?.plan_allowed || !ctx.mayManage()) return;
    void startOrResumeOnboarding(ctx, el<HTMLButtonElement>('#bank-start-ais-btn'), {
      aisOnly: true,
    });
  });

  el<HTMLButtonElement>('#bank-start-full-btn').addEventListener('click', () => {
    if (!ctx.state.latestStatus?.plan_allowed || !ctx.mayManage()) return;
    void startOrResumeOnboarding(ctx, el<HTMLButtonElement>('#bank-start-full-btn'), {
      aisOnly: false,
    });
  });

  el<HTMLButtonElement>('#bank-upgrade-strip-btn').addEventListener('click', () => {
    if (!ctx.state.latestStatus?.plan_allowed || !ctx.mayManage()) return;
    void startOrResumeOnboarding(ctx, el<HTMLButtonElement>('#bank-upgrade-strip-btn'), {
      aisOnly: false,
    });
  });

  el<HTMLButtonElement>('#bank-pay-upgrade-btn').addEventListener('click', () => {
    if (!ctx.state.latestStatus?.plan_allowed || !ctx.mayManage()) return;
    void startOrResumeOnboarding(ctx, el<HTMLButtonElement>('#bank-pay-upgrade-btn'), {
      aisOnly: false,
      statusNode: el<HTMLElement>('#bank-payments-status'),
    });
  });

  el<HTMLButtonElement>('#bank-refresh-btn').addEventListener('click', () => {
    void refreshMainStatus(
      ctx,
      el<HTMLButtonElement>('#bank-refresh-btn'),
      el<HTMLElement>('#bank-main-status'),
    );
  });

  el<HTMLButtonElement>('#bank-upgrade-refresh-btn').addEventListener('click', () => {
    void refreshMainStatus(
      ctx,
      el<HTMLButtonElement>('#bank-upgrade-refresh-btn'),
      el<HTMLElement>('#bank-main-status'),
    );
  });

  el<HTMLButtonElement>('#bank-onboarding-refresh').addEventListener('click', () => {
    void refreshMainStatus(
      ctx,
      el<HTMLButtonElement>('#bank-onboarding-refresh'),
      el<HTMLElement>('#bank-onboarding-status'),
    );
  });

  el<HTMLButtonElement>('#bank-cancel-onboarding-top').addEventListener('click', () => {
    void cancelPendingOnboarding(
      ctx,
      el<HTMLButtonElement>('#bank-cancel-onboarding-top'),
      el<HTMLElement>('#bank-main-status'),
    );
  });

  el<HTMLButtonElement>('#bank-upgrade-cancel-btn').addEventListener('click', () => {
    void cancelPendingOnboarding(
      ctx,
      el<HTMLButtonElement>('#bank-upgrade-cancel-btn'),
      el<HTMLElement>('#bank-main-status'),
    );
  });

  el<HTMLButtonElement>('#bank-onboarding-cancel').addEventListener('click', () => {
    void cancelPendingOnboarding(
      ctx,
      el<HTMLButtonElement>('#bank-onboarding-cancel'),
      el<HTMLElement>('#bank-onboarding-status'),
    );
  });

  el<HTMLButtonElement>('#bank-onboarding-intl').addEventListener('click', async () => {
    const company = ctx.currentCompany();
    const btn = el<HTMLButtonElement>('#bank-onboarding-intl');
    if (company === null || !ctx.mayManage() || !ctx.state.latestStatus?.plan_allowed || btn.disabled) {
      return;
    }
    const companyId = company.id;
    const statusNode = el<HTMLElement>('#bank-onboarding-status');
    clearStatus(statusNode);
    btn.disabled = true;
    let navigating = false;
    try {
      const ob = await enableInternationalPayments(
        companyId,
        `${window.location.origin}/organisasjon/?bank_flow=onboarding`,
      );
      if (ctx.currentCompany()?.id !== companyId) return;
      const safeIntlUrl = safeExternalHttpsUrl(ob.international_payments_url);
      if (safeIntlUrl !== null) {
        navigating = true;
        keepDisabledWhileNavigating(btn);
        setStatus(
          statusNode,
          'Aktivering av utenlandsbetalinger er startet. Sender deg videre til ZTL …',
          'ok',
        );
        window.location.assign(safeIntlUrl);
        return;
      }
      await refreshAfterWrite(
        () => ctx.actions.reload(false),
        statusNode,
        'Aktivering av utenlandsbetalinger er startet.',
      );
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      setStatus(
        statusNode,
        errorMessage(error, 'Fikk ikke startet aktivering av utenlandsbetalinger.'),
      );
    } finally {
      if (!navigating) btn.disabled = false;
    }
  });

  el<HTMLButtonElement>('#bank-sub-deactivate-open').addEventListener('click', () => {
    show(el<HTMLElement>('#bank-sub-deactivate-confirm'), true);
    show(el<HTMLButtonElement>('#bank-sub-deactivate-open'), false);
  });

  el<HTMLButtonElement>('#bank-sub-deactivate-cancel').addEventListener('click', () => {
    show(el<HTMLElement>('#bank-sub-deactivate-confirm'), false);
    show(el<HTMLButtonElement>('#bank-sub-deactivate-open'), true);
  });

  el<HTMLButtonElement>('#bank-sub-deactivate-submit').addEventListener('click', async () => {
    const company = ctx.currentCompany();
    const submitBtn = el<HTMLButtonElement>('#bank-sub-deactivate-submit');
    if (company === null || !ctx.mayManage() || submitBtn.disabled) return;
    const companyId = company.id;
    const statusNode = el<HTMLElement>('#bank-onboarding-status');
    const cancelBtn = el<HTMLButtonElement>('#bank-sub-deactivate-cancel');
    clearStatus(statusNode);
    submitBtn.disabled = true;
    cancelBtn.disabled = true;
    submitBtn.textContent = 'Avslutter …';
    try {
      const rawCountry = ctx.state.latestStatus?.onboarding?.country_code;
      const countryCode: 'NO' | 'SE' | 'DK' =
        rawCountry === 'SE' || rawCountry === 'DK' ? rawCountry : 'NO';
      const res = await deactivateZtlSubscription(companyId, countryCode);
      if (ctx.currentCompany()?.id !== companyId) return;
      const revokedNote =
        res.consents_revoked > 0
          ? ` ${res.consents_revoked} banksamtykke(r) ble tilbakekalt.`
          : '';
      show(el<HTMLElement>('#bank-sub-deactivate-confirm'), false);
      show(el<HTMLButtonElement>('#bank-sub-deactivate-open'), true);
      ctx.state.consentFormOpen = false;
      await refreshAfterWrite(
        () => ctx.actions.reload(true),
        statusNode,
        `Bankintegrasjonen er avsluttet for selskapet.${revokedNote}`,
      );
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      setStatus(statusNode, errorMessage(error, 'Fikk ikke avsluttet bankintegrasjonen.'));
    } finally {
      submitBtn.disabled = false;
      cancelBtn.disabled = false;
      submitBtn.textContent = 'Bekreft avslutning';
    }
  });
}
