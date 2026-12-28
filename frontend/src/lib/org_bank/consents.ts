/**
 * Supported bank selector, BankID user-ID guide, and ZTL consent CRUD handlers.
 */

import {
  getOpenBankingConsent,
  initiateOpenBankingConsent,
  listSupportedBanks,
  revokeOpenBankingConsent,
  syncAllOpenBankingAccounts,
  updateConsentAutoSync,
} from '../api_bank_payments';
import {
  formatSyncAllSummary,
  getBankUserIdGuide,
  needsInitialConsentSync,
  normaliseAndValidateBankUserId,
} from '../bank_payments';
import { clearStatus, el, maybe, setStatus, show } from '../dom';
import { t } from '../i18n';
import {
  errorMessage,
  setUserIdHelpOpen,
  showScaChallenge,
  type OrgBankContext,
} from './state';

export function syncBankUserIdHelp(ctx: OrgBankContext): void {
  const bankSel = maybe<HTMLSelectElement>('#bank-tilgang-bank');
  const countryEl = maybe<HTMLSelectElement>('#bank-tilgang-country');
  const branchField = maybe<HTMLElement>('#bank-tilgang-branch-field');
  const branchEl = maybe<HTMLSelectElement>('#bank-tilgang-branch');
  const usageEl = maybe<HTMLSelectElement>('#bank-tilgang-usage');
  if (bankSel === null) return;
  const country = countryEl?.value || 'NO';
  const branch = branchField === null || branchField.hidden ? null : branchEl?.value || null;
  const usage = usageEl?.value || 'BUSINESS';
  const chosen = ctx.state.loadedBanks.find((b) => b.bic === bankSel.value);

  const guide = getBankUserIdGuide({
    bic: chosen?.bic ?? bankSel.value,
    platform: chosen?.platform ?? null,
    country,
    branch,
    usage,
  });

  const userIdLabel = maybe<HTMLLabelElement>('#bank-tilgang-user-id-label');
  if (userIdLabel !== null) userIdLabel.textContent = guide.label;
  const userIdInput = maybe<HTMLInputElement>('#bank-tilgang-user-id');
  if (userIdInput !== null) userIdInput.placeholder = guide.placeholder;
  el<HTMLElement>('#bank-userid-help-title').textContent = guide.title;
  el<HTMLElement>('#bank-userid-help-summary').textContent = guide.summary;
  const stepsEl = el<HTMLOListElement>('#bank-userid-help-steps');
  stepsEl.replaceChildren();
  for (const stepText of guide.steps) {
    const li = document.createElement('li');
    li.textContent = stepText;
    stepsEl.append(li);
  }
}

export function syncSelectedBankDetails(ctx: OrgBankContext): void {
  const bankSel = maybe<HTMLSelectElement>('#bank-tilgang-bank');
  const branchField = maybe<HTMLElement>('#bank-tilgang-branch-field');
  const branchSel = maybe<HTMLSelectElement>('#bank-tilgang-branch');
  const constraintsEl = maybe<HTMLElement>('#bank-tilgang-constraints');
  if (bankSel === null || branchField === null || branchSel === null || constraintsEl === null) {
    return;
  }
  const chosen = ctx.state.loadedBanks.find((b) => b.bic === bankSel.value);
  if (!chosen) {
    show(branchField, false);
    show(constraintsEl, false);
    return;
  }
  if (chosen.branches.length > 0) {
    branchSel.replaceChildren();
    for (const br of chosen.branches) {
      const opt = document.createElement('option');
      opt.value = br.branch;
      opt.textContent = `${br.name} (${br.branch})`;
      branchSel.append(opt);
    }
    show(branchField, true);
  } else {
    show(branchField, false);
  }
  const c = chosen.constraints;
  if (c) {
    const bits = [
      `Produkter: ${chosen.supported_products.join(', ')}`,
      c.max_basket_size > 0 ? `Maks kurv: ${c.max_basket_size}` : 'Kurv ikke støttet',
      c.ais_max_date_range_months ? `Historikk: ${c.ais_max_date_range_months} mnd` : null,
      c.ais_max_date_range_note ? c.ais_max_date_range_note : null,
    ].filter(Boolean);
    constraintsEl.textContent = bits.join(' · ');
    show(constraintsEl, true);
  } else {
    show(constraintsEl, false);
  }
  syncBankUserIdHelp(ctx);
}

export function renderBankDropdown(ctx: OrgBankContext): void {
  const bankSel = maybe<HTMLSelectElement>('#bank-tilgang-bank');
  const branchField = maybe<HTMLElement>('#bank-tilgang-branch-field');
  const constraintsEl = maybe<HTMLElement>('#bank-tilgang-constraints');
  if (bankSel === null) return;
  const prevVal = bankSel.value;

  bankSel.replaceChildren();
  if (ctx.state.loadedBanks.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = 'Ingen banker lastet ennå';
    bankSel.append(opt);
    if (branchField !== null) show(branchField, false);
    if (constraintsEl !== null) show(constraintsEl, false);
    return;
  }
  for (const bank of ctx.state.loadedBanks) {
    const opt = document.createElement('option');
    opt.value = bank.bic;
    opt.textContent = `${bank.name} (${bank.bic})`;
    bankSel.append(opt);
  }
  if (prevVal && ctx.state.loadedBanks.some((b) => b.bic === prevVal)) {
    bankSel.value = prevVal;
  } else {
    const dnb = ctx.state.loadedBanks.find((b) => b.bic === 'DNBANOKK');
    if (dnb) bankSel.value = dnb.bic;
  }
  syncSelectedBankDetails(ctx);
}

export async function loadBanksForConsent(
  ctx: OrgBankContext,
  country: 'NO' | 'SE' | 'DK',
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null) return;
  try {
    ctx.state.loadedBanks = await listSupportedBanks(company.id, country);
    if (ctx.currentCompany()?.id !== company.id) return;
    renderBankDropdown(ctx);
  } catch {
    if (ctx.currentCompany()?.id !== company.id) return;
    ctx.state.loadedBanks = [];
    renderBankDropdown(ctx);
  }
}

export function openConsentForm(ctx: OrgBankContext): void {
  ctx.state.consentFormOpen = true;
  const form = maybe<HTMLFormElement>('#bank-tilgang-form');
  if (form === null) return;
  show(form, true);
  syncBankUserIdHelp(ctx);
  if (ctx.state.loadedBanks.length === 0) {
    void loadBanksForConsent(
      ctx,
      (maybe<HTMLSelectElement>('#bank-tilgang-country')?.value as 'NO' | 'SE' | 'DK') || 'NO',
    );
  }
  form.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  maybe<HTMLSelectElement>('#bank-tilgang-bank')?.focus();
}

export async function handleRefreshConsent(
  ctx: OrgBankContext,
  consentId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite()) return;
  const statusNode = maybe<HTMLElement>('#bank-tilganger-panel-status');
  if (statusNode !== null) clearStatus(statusNode);
  btn.disabled = true;
  try {
    const detail = await getOpenBankingConsent(company.id, consentId, true);
    const acctCount = detail.connected_accounts.length;
    if (detail.sca?.sca_type === 'qr' && statusNode !== null) {
      showScaChallenge(detail.sca, statusNode, 'QR-kode oppdatert.');
    }
    if (
      (detail.effective_status === 'aktiv' || detail.effective_status === 'utlop_snart') &&
      ctx.mayWrite() &&
      needsInitialConsentSync(detail.connected_accounts)
    ) {
      if (statusNode !== null) {
        setStatus(
          statusNode,
          t(
            'Samtykket er aktivt. Henter saldo og transaksjoner fra banken …',
            'Consent is active. Fetching balance and transactions from the bank …',
          ),
          'ok',
        );
      }
      try {
        const syncRes = await syncAllOpenBankingAccounts(company.id, {});
        if (statusNode !== null) {
          setStatus(
            statusNode,
            formatSyncAllSummary(syncRes, {
              prefix: t('Samtykket er aktivt.', 'Consent is active.'),
            }),
            syncRes.accounts_failed > 0 && syncRes.accounts_synced === 0 ? 'error' : 'ok',
          );
        }
      } catch {
        if (statusNode !== null) {
          setStatus(
            statusNode,
            `Samtykkestatus: ${detail.provider_status || detail.effective_status}.${acctCount > 0 ? ` Fant ${acctCount} konto(er).` : ''}`,
            'ok',
          );
        }
      }
    } else if (statusNode !== null) {
      setStatus(
        statusNode,
        `Samtykkestatus: ${detail.provider_status || detail.effective_status}.${acctCount > 0 ? ` Fant ${acctCount} konto(er).` : ''}`,
        'ok',
      );
    }
    await ctx.actions.reload(true);
  } catch (error) {
    if (statusNode !== null) {
      setStatus(statusNode, errorMessage(error, 'Fikk ikke oppdatert samtykkestatus.'));
    }
  } finally {
    btn.disabled = false;
  }
}

export async function handleRevokeConsent(
  ctx: OrgBankContext,
  consentId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite()) return;
  if (
    !window.confirm(
      t(
        'Tilbakekalle banksamtykket? Automatisk synkronisering og betalinger stoppes.',
        'Revoke bank consent? Automatic syncing and payments will stop.',
      ),
    )
  ) {
    return;
  }
  const statusNode = maybe<HTMLElement>('#bank-tilganger-panel-status');
  if (statusNode !== null) clearStatus(statusNode);
  btn.disabled = true;
  try {
    await revokeOpenBankingConsent(company.id, consentId);
    if (statusNode !== null) setStatus(statusNode, 'Banksamtykket er tilbakekalt.', 'ok');
    await ctx.actions.reload(true);
  } catch (error) {
    if (statusNode !== null) {
      setStatus(statusNode, errorMessage(error, 'Fikk ikke tilbakekalt samtykket.'));
    }
  } finally {
    btn.disabled = false;
  }
}

export async function handleToggleAutoSync(
  ctx: OrgBankContext,
  consentId: number,
  checkbox: HTMLInputElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite()) return;
  const statusNode = maybe<HTMLElement>('#bank-tilganger-panel-status');
  if (statusNode !== null) clearStatus(statusNode);
  const nextValue = checkbox.checked;
  checkbox.disabled = true;
  try {
    await updateConsentAutoSync(company.id, consentId, nextValue);
    if (statusNode !== null) {
      setStatus(
        statusNode,
        nextValue
          ? 'Automatisk synkronisering er skrudd på.'
          : 'Automatisk synkronisering er satt på pause.',
        'ok',
      );
    }
  } catch (error) {
    checkbox.checked = !nextValue;
    if (statusNode !== null) {
      setStatus(
        statusNode,
        errorMessage(error, 'Fikk ikke oppdatert innstillingen for automatisk synkronisering.'),
      );
    }
  } finally {
    checkbox.disabled = !ctx.mayManage() || !ctx.state.latestStatus?.plan_allowed;
  }
}

export function bindConsentEvents(ctx: OrgBankContext): void {
  el<HTMLButtonElement>('#bank-connect-btn').addEventListener('click', () => {
    if (!ctx.state.latestStatus?.plan_allowed || !ctx.mayManage()) return;
    const form = maybe<HTMLFormElement>('#bank-tilgang-form');
    if (ctx.state.consentFormOpen) {
      ctx.state.consentFormOpen = false;
      if (form !== null) show(form, false);
    } else {
      openConsentForm(ctx);
    }
  });

  maybe<HTMLButtonElement>('#bank-open-tilgang-btn')?.addEventListener('click', () => {
    if (!ctx.state.latestStatus?.plan_allowed || !ctx.mayManage()) return;
    openConsentForm(ctx);
  });

  maybe<HTMLButtonElement>('#bank-tilgang-close')?.addEventListener('click', () => {
    ctx.state.consentFormOpen = false;
    const form = maybe<HTMLFormElement>('#bank-tilgang-form');
    if (form !== null) show(form, false);
  });

  maybe<HTMLSelectElement>('#bank-tilgang-country')?.addEventListener('change', () => {
    const cc =
      (maybe<HTMLSelectElement>('#bank-tilgang-country')?.value as 'NO' | 'SE' | 'DK') || 'NO';
    void loadBanksForConsent(ctx, cc);
    syncBankUserIdHelp(ctx);
  });
  maybe<HTMLSelectElement>('#bank-tilgang-bank')?.addEventListener('change', () =>
    syncSelectedBankDetails(ctx),
  );
  maybe<HTMLSelectElement>('#bank-tilgang-branch')?.addEventListener('change', () =>
    syncBankUserIdHelp(ctx),
  );
  maybe<HTMLSelectElement>('#bank-tilgang-usage')?.addEventListener('change', () =>
    syncBankUserIdHelp(ctx),
  );
  maybe<HTMLButtonElement>('#bank-userid-help-btn')?.addEventListener('click', () => {
    const helpBox = maybe<HTMLElement>('#bank-userid-help-box');
    const isOpen = helpBox !== null && !helpBox.hidden;
    setUserIdHelpOpen(!isOpen);
  });
  maybe<HTMLButtonElement>('#bank-userid-help-close')?.addEventListener('click', () => {
    setUserIdHelpOpen(false);
    maybe<HTMLButtonElement>('#bank-userid-help-btn')?.focus();
  });

  maybe<HTMLFormElement>('#bank-tilgang-form')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = ctx.currentCompany();
    if (company === null || !ctx.mayWrite()) return;
    const statusNode = maybe<HTMLElement>('#bank-tilgang-status');
    const submitBtn = maybe<HTMLButtonElement>('#bank-tilgang-submit');
    if (statusNode === null || submitBtn === null) return;
    clearStatus(statusNode);

    const acctVal = maybe<HTMLSelectElement>('#bank-tilgang-account')?.value ?? '';
    const validDays = Number(
      maybe<HTMLSelectElement>('#bank-tilgang-valid-days')?.value ?? '180',
    ) as 90 | 180;
    const bic = maybe<HTMLSelectElement>('#bank-tilgang-bank')?.value || null;
    const country =
      (maybe<HTMLSelectElement>('#bank-tilgang-country')?.value as 'NO' | 'SE' | 'DK') || 'NO';
    const branchField = maybe<HTMLElement>('#bank-tilgang-branch-field');
    const branch =
      branchField === null || branchField.hidden
        ? null
        : maybe<HTMLSelectElement>('#bank-tilgang-branch')?.value || null;
    const userIdInput = maybe<HTMLInputElement>('#bank-tilgang-user-id');
    const rawUserId = userIdInput?.value ?? '';
    const usage =
      (maybe<HTMLSelectElement>('#bank-tilgang-usage')?.value as 'BUSINESS' | 'PRIVATE') ||
      'BUSINESS';
    const orgOverride = maybe<HTMLInputElement>('#bank-onboarding-orgnr')?.value.trim() || null;
    const chosen = ctx.state.loadedBanks.find((b) => b.bic === bic);
    const userIdCheck = normaliseAndValidateBankUserId({
      rawValue: rawUserId,
      bic,
      platform: chosen?.platform ?? null,
      usage,
      isSandbox: ctx.state.latestStatus?.ztl_environment === 'sandbox',
    });
    const bankUserId = userIdCheck.value || null;

    if (!bic || !bankUserId) {
      setStatus(statusNode, 'Velg bank og fyll inn bruker-ID i banken før du starter samtykke.');
      return;
    }
    if (userIdCheck.error) {
      setStatus(statusNode, userIdCheck.error);
      setUserIdHelpOpen(true);
      userIdInput?.focus();
      return;
    }
    if (userIdInput !== null) userIdInput.value = bankUserId;

    submitBtn.disabled = true;
    submitBtn.textContent = 'Starter samtykke …';
    try {
      const created = await initiateOpenBankingConsent(company.id, {
        provider: 'ztl',
        bank_account_id: acctVal ? Number(acctVal) : null,
        redirect_uri: `${window.location.origin}/organisasjon/?bank_flow=consent`,
        valid_days: validDays,
        bic,
        bank_user_id: bankUserId,
        country_code: country,
        bank_branch: branch,
        usage,
        organization_number_override: orgOverride,
      });
      const navigating = showScaChallenge(
        created.sca ??
          (created.consent_url
            ? {
                sca_type: 'redirect',
                url: created.consent_url,
                qr_image: null,
                qr_code: null,
                qr_type: null,
              }
            : null),
        statusNode,
        'Banksamtykke opprettet.',
      );
      if (!navigating) {
        if (
          (created.effective_status === 'aktiv' || created.effective_status === 'utlop_snart') &&
          ctx.mayWrite()
        ) {
          try {
            const detail = await getOpenBankingConsent(company.id, created.id, true);
            if (needsInitialConsentSync(detail.connected_accounts)) {
              setStatus(
                statusNode,
                t(
                  'Banksamtykke opprettet. Henter saldo og transaksjoner fra banken …',
                  'Bank consent created. Fetching balance and transactions from the bank …',
                ),
                'ok',
              );
              const syncRes = await syncAllOpenBankingAccounts(company.id, {});
              setStatus(
                statusNode,
                formatSyncAllSummary(syncRes, {
                  prefix: t('Banken er koblet til.', 'Bank connected.'),
                }),
                syncRes.accounts_failed > 0 && syncRes.accounts_synced === 0 ? 'error' : 'ok',
              );
            }
          } catch {
            // Non-fatal: consent succeeded; user can retry sync manually.
          }
        }
        await ctx.actions.reload(true);
      }
    } catch (error) {
      setStatus(statusNode, errorMessage(error, 'Fikk ikke startet bankkobling.'));
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Start bankkobling';
    }
  });
}
