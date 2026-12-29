/**
 * Top-level bank integration card, consents list, and status synchronization renderer.
 */

import type { OpenBankingStatusResponse, Psd2FeeStatus } from '../api_bank_payments';
import { consentStatusBadge } from '../bank_payments';
import { el, maybe, show } from '../dom';
import { kontonummer } from '../format';
import { t } from '../i18n';
import { safeExternalHttpsUrl } from '../links';
import { renderConnectedAccounts, renderFeePanel } from './accounts_fees';
import {
  handleRefreshConsent,
  handleRevokeConsent,
  handleToggleAutoSync,
  loadBanksForConsent,
} from './consents';
import { checkCompanyTypeEligibility, renderOnboardingDetails } from './onboarding';
import { renderBatchOptions, renderPayments } from './payments_view';
import {
  makePill,
  resolveConfiguredOpenBankingProvider,
  setSummaryPill,
  type OrgBankContext,
} from './state';

export function renderAll(
  ctx: OrgBankContext,
  data: OpenBankingStatusResponse,
  feeStatus?: Psd2FeeStatus | null,
): void {
  ctx.state.latestStatus = data;
  const company = ctx.currentCompany();
  const activeProvider = resolveConfiguredOpenBankingProvider(data);
  const providerConfigured = activeProvider !== null;

  ctx.callbacks.onAvailabilityChange(providerConfigured, true);
  if (!providerConfigured) return;

  const planAllowed = data.plan_allowed;
  const ob = data.onboarding;
  const paymentsOb =
    data.payments_onboarding !== undefined
      ? data.payments_onboarding
      : ob && !ob.ais_only
        ? ob
        : null;
  const paymentsEnabled =
    data.payments_enabled !== undefined
      ? data.payments_enabled
      : Boolean(paymentsOb && paymentsOb.status === 'Accepted');
  const aisReady =
    data.ais_ready !== undefined
      ? data.ais_ready
      : paymentsEnabled || Boolean(ob && ob.status === 'Accepted');
  const isAisOnlyActive = aisReady && !paymentsEnabled;
  const paymentsOnboardingActive = Boolean(
    !paymentsEnabled &&
      paymentsOb &&
      paymentsOb.status !== 'Accepted' &&
      paymentsOb.status !== 'Rejected' &&
      paymentsOb.status !== 'Cancelled',
  );
  const priorFullOnboardingBlocked = Boolean(
    !aisReady &&
      !paymentsOnboardingActive &&
      ((ob && !ob.ais_only && (ob.status === 'Rejected' || ob.status === 'Cancelled')) ||
        (company !== null && ctx.state.aisBlockedCompanyId === company.id)),
  );
  const activeConsents = data.consents.filter(
    (c) => c.effective_status === 'aktiv' || c.effective_status === 'utlop_snart',
  );
  const pendingConsents = data.consents.filter((c) => c.effective_status === 'venter');
  const hasExpiring = activeConsents.some(
    (c) => c.effective_status === 'utlop_snart' && c.needs_renewal_reminder,
  );
  const hasSyncableAccounts = data.connected_accounts.some(
    (a) =>
      a.company_bank_account_id !== null &&
      (a.consent_status === 'aktiv' || a.consent_status === 'utlop_snart'),
  );

  // Environment badge (only shown in sandbox so production stays clean).
  const envMerke = el<HTMLElement>('#bank-env-merke');
  if (data.ztl_environment === 'sandbox') {
    envMerke.textContent = 'Sandbox';
    show(envMerke, true);
  } else {
    show(envMerke, false);
  }

  // Status pill beside heading.
  const merke = el<HTMLElement>('#bank-merke');
  if (!planAllowed) {
    merke.textContent = 'Krever betalt plan';
    merke.setAttribute('data-tone', 'vent');
    show(merke, true);
  } else if (activeConsents.length > 0) {
    merke.textContent = hasExpiring ? 'Utløper snart' : 'Tilkoblet';
    if (hasExpiring) merke.setAttribute('data-tone', 'vent');
    else merke.removeAttribute('data-tone');
    show(merke, true);
  } else if (pendingConsents.length > 0 || paymentsOnboardingActive) {
    merke.textContent = 'Pågår';
    merke.setAttribute('data-tone', 'vent');
    show(merke, true);
  } else if (aisReady) {
    merke.textContent = 'Klar for bankkobling';
    merke.removeAttribute('data-tone');
    show(merke, true);
  } else {
    show(merke, false);
  }

  // Card locked state for free tier.
  const card = el<HTMLElement>('#bank-card');
  card.dataset.locked = planAllowed ? 'false' : 'true';

  // Intro copy adapts concisely to current state.
  const intro = el<HTMLElement>('#bank-intro');
  if (!planAllowed) {
    intro.textContent =
      'Koble selskapets bankkontoer til Myntos for sanntidssaldo og automatisk kontoutskriftssynk. Godkjennes direkte med BankID i banken.';
  } else if (activeConsents.length > 0) {
    intro.textContent = hasExpiring
      ? 'Bankintegrasjonen er aktiv, men et banksamtykke utløper snart og bør fornyes med BankID.'
      : isAisOnlyActive
        ? 'Bankintegrasjonen er aktiv med sanntidssaldo og automatisk kontoutskriftssynk.'
        : 'Bankintegrasjonen er aktiv med sanntidssaldo, automatisk kontoutskriftssynk og direkte BankID-betalinger.';
  } else if (isAisOnlyActive) {
    intro.textContent =
      'Kontoutskrifter og saldo er klart. Trykk «Koble til bank» for å koble til selskapets bankkonto med BankID.';
  } else if (paymentsEnabled) {
    intro.textContent =
      'Full bankintegrasjon er klar. Trykk «Koble til bank» for å koble til selskapets bankkonto med BankID.';
  } else if (paymentsOnboardingActive) {
    intro.textContent =
      'Selskapsgodkjenningen hos ZTL er startet. Fullfør kundekontroll og BankID-signering, og oppdater status.';
  } else if (priorFullOnboardingBlocked) {
    intro.textContent =
      'Selskapsgodkjenning hos ZTL er allerede påbegynt for dette organisasjonsnummeret. Fullfør oppsettet hos ZTL for å koble til selskapets bankkontoer og betalinger.';
  } else {
    intro.textContent =
      'Koble selskapets bankkontoer til Myntos for sanntidssaldo og automatisk kontoutskriftssynk. Godkjennes direkte med BankID i banken.';
  }

  const may = ctx.mayManage();
  show(el<HTMLElement>('#bank-les'), !may && planAllowed);

  const safeSignUrl = safeExternalHttpsUrl(paymentsOb?.onboarding_url);
  const lockedTitle = t(
    'Krever et aktivt betalt abonnement.',
    'Requires an active paid subscription.',
  );

  // Step 1 primary action (AIS-only connect) or ZTL fallback when full onboarding
  // was already started/cancelled for this org.nr.
  const startAisBtn = el<HTMLButtonElement>('#bank-start-ais-btn');
  const showStartAis =
    !aisReady && (!planAllowed || (may && !paymentsOnboardingActive && !priorFullOnboardingBlocked));
  show(startAisBtn, showStartAis);
  startAisBtn.disabled = !planAllowed || !may;
  if (!planAllowed) {
    startAisBtn.setAttribute('aria-disabled', 'true');
    startAisBtn.title = lockedTitle;
  } else {
    startAisBtn.removeAttribute('aria-disabled');
    startAisBtn.removeAttribute('title');
  }

  const startFullBtn = el<HTMLButtonElement>('#bank-start-full-btn');
  const showStartFull =
    !aisReady &&
    planAllowed &&
    may &&
    (priorFullOnboardingBlocked || (paymentsOnboardingActive && safeSignUrl === null));
  show(startFullBtn, showStartFull);
  startFullBtn.disabled = !showStartFull;
  startFullBtn.textContent = paymentsOnboardingActive
    ? 'Fortsett oppsett hos ZTL ↗'
    : 'Start oppsett hos ZTL ↗';

  const signLink = el<HTMLAnchorElement>('#bank-sign-link');
  const showTopSignLink =
    safeSignUrl !== null && !aisReady && paymentsOnboardingActive && planAllowed && may;
  if (showTopSignLink) {
    signLink.href = safeSignUrl;
    show(signLink, true);
  } else {
    signLink.href = '#';
    show(signLink, false);
  }

  const connectBtn = el<HTMLButtonElement>('#bank-connect-btn');
  const showConnectBtn = aisReady && planAllowed && may;
  show(connectBtn, showConnectBtn);
  connectBtn.disabled = !showConnectBtn;

  const showSyncTop = aisReady && ctx.mayWrite() && planAllowed && hasSyncableAccounts;
  show(el<HTMLButtonElement>('#bank-sync-all-top'), showSyncTop);

  const refreshTopBtn = el<HTMLButtonElement>('#bank-refresh-btn');
  const showRefreshTop =
    planAllowed &&
    may &&
    ((!aisReady && paymentsOnboardingActive) ||
      (aisReady && (pendingConsents.length > 0 || paymentsOnboardingActive)));
  show(refreshTopBtn, showRefreshTop);

  const cancelTopBtn = el<HTMLButtonElement>('#bank-cancel-onboarding-top');
  const showCancelTop = !aisReady && paymentsOnboardingActive && planAllowed && may;
  show(cancelTopBtn, showCancelTop);

  const planLink = el<HTMLAnchorElement>('#bank-plan-link');
  show(planLink, !planAllowed);

  show(
    el<HTMLElement>('#bank-primary-actions'),
    showStartAis ||
      showStartFull ||
      showTopSignLink ||
      showConnectBtn ||
      showSyncTop ||
      showRefreshTop ||
      showCancelTop ||
      !planAllowed,
  );

  // Step 2 guidance note shown before activation.
  const stepNote = el<HTMLElement>('#bank-step-note');
  if (planAllowed && may && !aisReady && !paymentsOnboardingActive) {
    stepNote.textContent = priorFullOnboardingBlocked
      ? 'Når selskapsgodkjenningen er fullført, kobler du til bankkontoen med BankID her i Myntos. Trenger du hjelp, kontakt kontakt@myntos.no.'
      : 'Vil du også sende betalinger direkte fra Myntos? Det aktiverer du i neste steg etter at banken er koblet til.';
    show(stepNote, true);
  } else {
    show(stepNote, false);
  }

  // Quiet Step 2 upgrade strip for companies currently using read-only bank feeds.
  const upgradeStrip = el<HTMLElement>('#bank-upgrade-strip');
  const showUpgradeStrip = isAisOnlyActive && planAllowed && may;
  show(upgradeStrip, showUpgradeStrip);
  if (showUpgradeStrip) {
    const stripTitle = el<HTMLElement>('#bank-upgrade-strip-title');
    const stripDesc = el<HTMLElement>('#bank-upgrade-strip-desc');
    const stripBtn = el<HTMLButtonElement>('#bank-upgrade-strip-btn');
    const stripSignLink = el<HTMLAnchorElement>('#bank-upgrade-sign-link');
    const stripRefreshBtn = el<HTMLButtonElement>('#bank-upgrade-refresh-btn');
    const stripCancelBtn = el<HTMLButtonElement>('#bank-upgrade-cancel-btn');

    if (paymentsOnboardingActive) {
      stripTitle.textContent = 'Direkte betalinger (pågår)';
      stripDesc.textContent =
        'Fullfør kundekontroll og BankID-signering hos ZTL. Kontoutskrifter og saldo fungerer som normalt i mellomtiden.';
      if (safeSignUrl !== null) {
        show(stripBtn, false);
        stripSignLink.href = safeSignUrl;
        show(stripSignLink, true);
      } else {
        stripBtn.textContent = 'Fortsett oppsett hos ZTL ↗';
        show(stripBtn, true);
        stripSignLink.href = '#';
        show(stripSignLink, false);
      }
      show(stripRefreshBtn, true);
      show(stripCancelBtn, true);
    } else {
      stripTitle.textContent = 'Vil du også betale fra Myntos?';
      stripDesc.textContent =
        'Aktiver direkte betaling av faktura, lønn og MVA. Eksisterende bankkoblinger og kontoer beholdes. Krever engangs kundekontroll hos vår betalingspartner ZTL (åpnes eksternt).';
      stripBtn.textContent = 'Start oppsett hos ZTL ↗';
      show(stripBtn, true);
      stripSignLink.href = '#';
      show(stripSignLink, false);
      show(stripRefreshBtn, false);
      show(stripCancelBtn, false);
    }
  }

  const planHint = el<HTMLElement>('#bank-plan-hint');
  if (!planAllowed) {
    planHint.textContent =
      data.plan_message ||
      'Automatisk bankintegrasjon krever et aktivt betalt abonnement. På gratisplanen og i prøveperiode kan du fortsatt bruke camt.053, OCR/camt.054 og pain.001 helt gratis.';
    show(planHint, true);
  } else {
    show(planHint, false);
  }

  // Inline consent form visibility (only when paid, manager, and opened).
  const consentForm = maybe<HTMLFormElement>('#bank-tilgang-form');
  if (!planAllowed || !may || !aisReady) {
    ctx.state.consentFormOpen = false;
  }
  if (consentForm !== null) {
    show(consentForm, ctx.state.consentFormOpen && planAllowed && may && aisReady);
  }
  const canOpenConsent = planAllowed && may && aisReady;
  const openBtn = maybe<HTMLButtonElement>('#bank-open-tilgang-btn');
  if (openBtn !== null) show(openBtn, canOpenConsent);
  const actionsEl = maybe<HTMLElement>('#bank-tilganger-actions');
  if (actionsEl !== null) show(actionsEl, canOpenConsent);

  if (hasExpiring) {
    setSummaryPill('bank-tilganger-summary-pill', 'Utløper snart', 'warn');
  } else if (activeConsents.length > 0) {
    setSummaryPill(
      'bank-tilganger-summary-pill',
      activeConsents.length === 1 ? '1 aktivt' : `${activeConsents.length} aktive`,
      'ok',
    );
  } else if (pendingConsents.length > 0) {
    setSummaryPill('bank-tilganger-summary-pill', 'Venter på BankID', 'warn');
  } else {
    setSummaryPill('bank-tilganger-summary-pill', 'Ingen aktive', 'neutral');
  }

  if (company !== null) {
    const acctSelect = maybe<HTMLSelectElement>('#bank-tilgang-account');
    if (acctSelect !== null) {
      acctSelect.replaceChildren();
      const allOpt = document.createElement('option');
      allOpt.value = '';
      allOpt.textContent = 'Alle registrerte kontoer';
      acctSelect.append(allOpt);
      for (const acct of company.bank_accounts) {
        const opt = document.createElement('option');
        opt.value = String(acct.id);
        opt.dataset.noTranslate = '';
        opt.textContent = `${kontonummer(acct.account)}${acct.label ? ` · ${acct.label}` : ''}`;
        acctSelect.append(opt);
      }
    }
    if (planAllowed && may && ctx.state.banksFetchedForCompanyId !== company.id) {
      ctx.state.banksFetchedForCompanyId = company.id;
      void loadBanksForConsent(
        ctx,
        (maybe<HTMLSelectElement>('#bank-tilgang-country')?.value as 'NO' | 'SE' | 'DK') || 'NO',
      );
    }
    if (ctx.state.companyTypeCheckedForId !== company.id) {
      ctx.state.companyTypeCheckedForId = company.id;
      void checkCompanyTypeEligibility(ctx, company.id);
    }
  }

  // Consents list (ZTL-only, never printing "ZTL:").
  const consentsList = maybe<HTMLElement>('#bank-tilganger-list');
  const consentsEmpty = maybe<HTMLElement>('#bank-tilganger-empty');
  if (consentsEmpty !== null) show(consentsEmpty, data.consents.length === 0);
  if (consentsList !== null) {
    consentsList.replaceChildren();
    for (const c of data.consents) {
    const item = document.createElement('article');
    item.className = 'org-bank-item';
    const head = document.createElement('div');
    head.className = 'org-bank-item-head';
    const left = document.createElement('div');
    const h = document.createElement('strong');
    h.dataset.noTranslate = '';
    const bankLabel = c.bank_name || c.bic || 'Bank';
    h.textContent = `${bankLabel}${c.bank_branch ? ` (${c.bank_branch})` : ''}${c.bank_account ? ` · ${kontonummer(c.bank_account)}` : ''}`;
    const sub = document.createElement('p');
    sub.className = 'org-bank-item-meta org-bank-mono';
    sub.textContent = `Gyldighet ${c.valid_days} dager${c.days_until_expiry !== null ? ` · ${c.days_until_expiry} dager igjen` : ''}${c.provider_status ? ` · Status: ${c.provider_status}` : ''}`;
    left.append(h, sub);
    const badge = consentStatusBadge(c.effective_status);
    head.append(left, makePill(badge.label, badge.tone));
    item.append(head);

    if (c.renewal_message) {
      const warn = document.createElement('p');
      warn.className = 'card-hint org-bank-small';
      warn.textContent = c.renewal_message;
      item.append(warn);
    }

    if (
      c.provider === activeProvider.code &&
      (c.effective_status === 'aktiv' || c.effective_status === 'utlop_snart')
    ) {
      const syncRow = document.createElement('div');
      syncRow.className = 'org-bank-autosync-row';

      const toggleLabel = document.createElement('label');
      toggleLabel.className = 'org-bank-autosync-label';

      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = c.auto_sync_enabled !== false;
      cb.disabled = !may || !planAllowed;
      cb.addEventListener('change', () => void handleToggleAutoSync(ctx, c.id, cb));

      const titleSpan = document.createElement('span');
      titleSpan.textContent = 'Automatisk synk';
      toggleLabel.append(cb, titleSpan);

      const hint = document.createElement('span');
      hint.className = 'card-hint org-bank-small';
      hint.textContent =
        'Henter bokførte transaksjoner automatisk to ganger i døgnet (kl. 00:15 og 12:15).';

      syncRow.append(toggleLabel, hint);
      item.append(syncRow);
    }

    const actions = document.createElement('div');
    actions.className = 'org-bank-item-actions';
    if (c.provider === activeProvider.code && c.external_consent_id) {
      if (planAllowed && may) {
        const refreshBtn = document.createElement('button');
        refreshBtn.type = 'button';
        refreshBtn.className = 'btn btn-ghost btn-small';
        refreshBtn.textContent = 'Oppdater status';
        refreshBtn.addEventListener('click', () => void handleRefreshConsent(ctx, c.id, refreshBtn));
        actions.append(refreshBtn);
      }
      if (planAllowed && may) {
        const safeConsentUrl = safeExternalHttpsUrl(c.consent_url);
        if (safeConsentUrl !== null && c.effective_status === 'venter') {
          const contLink = document.createElement('a');
          contLink.className = 'btn btn-primary btn-small';
          contLink.href = safeConsentUrl;
          contLink.target = '_blank';
          contLink.rel = 'noopener noreferrer';
          contLink.textContent = 'Fullfør BankID i banken';
          actions.append(contLink);
        }
      }
      if (may && c.effective_status !== 'tilbakekalt') {
        const revokeBtn = document.createElement('button');
        revokeBtn.type = 'button';
        revokeBtn.className = 'btn btn-ghost btn-small';
        revokeBtn.textContent = 'Tilbakekall';
        revokeBtn.addEventListener('click', () => void handleRevokeConsent(ctx, c.id, revokeBtn));
        actions.append(revokeBtn);
      }
    }
    if (actions.childElementCount > 0) item.append(actions);
    consentsList.append(item);
    }
  }

  renderOnboardingDetails(
    ctx,
    ob,
    paymentsOb,
    aisReady,
    paymentsEnabled,
    paymentsOnboardingActive,
    data.ztl_environment,
    planAllowed,
  );
  renderConnectedAccounts(ctx, data.connected_accounts, planAllowed, aisReady);
  if (feeStatus !== undefined) {
    renderFeePanel(ctx, feeStatus, planAllowed);
  } else if (ctx.state.latestFeeStatus !== null) {
    renderFeePanel(ctx, ctx.state.latestFeeStatus, planAllowed);
  }
  show(el<HTMLElement>('#bank-pay-ais-only-notice'), isAisOnlyActive);
  show(
    el<HTMLButtonElement>('#bank-pay-upgrade-btn'),
    isAisOnlyActive && planAllowed && may && !paymentsOnboardingActive,
  );
  show(el<HTMLElement>('#bank-pay-creator'), may && planAllowed && !isAisOnlyActive);
  renderBatchOptions(ctx);
  renderPayments(ctx, data.payments, planAllowed, isAisOnlyActive);
}
