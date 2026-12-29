/**
 * Connected bank accounts, AIS balance/transaction syncing, and PSD2 fee agreement panel.
 */

import {
  acceptPsd2FeeAgreement,
  fetchConnectedAccountBalance,
  listConnectedBankAccounts,
  registerConnectedBankAccount,
  revokePsd2FeeAgreement,
  syncAllOpenBankingAccounts,
  syncConnectedAccountTransactions,
  type ConnectedBankAccount,
  type Psd2FeeStatus,
} from '../api_bank_payments';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import { formatSingleAccountSyncSummary, formatSyncAllSummary } from '../bank_payments';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDate, kontonummer, kroner } from '../format';
import { t } from '../i18n';
import { parseOre } from '../meldinger';
import {
  errorMessage,
  feeAccrualMeterValues,
  feeEntryKindLabel,
  formatAmount,
  formatFeeRateLabel,
  openAdvancedSection,
  setSummaryPill,
  type OrgBankContext,
} from './state';

export async function handleSyncAll(
  ctx: OrgBankContext,
  btn: HTMLButtonElement,
  statusNode: HTMLElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (
    company === null ||
    !ctx.mayWrite() ||
    !ctx.state.latestStatus?.plan_allowed ||
    ctx.state.syncAllInFlight
  ) {
    return;
  }
  const companyId = company.id;
  ctx.state.syncAllInFlight = true;
  clearStatus(statusNode);
  const topBtn = document.getElementById('bank-sync-all-top') as HTMLButtonElement | null;
  const panelBtn = document.getElementById('bank-accounts-sync-all') as HTMLButtonElement | null;
  const buttons = [topBtn, panelBtn, btn].filter(
    (b, idx, arr): b is HTMLButtonElement => b !== null && arr.indexOf(b) === idx,
  );
  const origLabel = btn.textContent || 'Synkroniser alle kontoer';
  for (const b of buttons) b.disabled = true;
  btn.textContent = 'Synkroniserer alle …';
  try {
    const fromDate = el<HTMLInputElement>('#bank-sync-from').value || null;
    const toDate = el<HTMLInputElement>('#bank-sync-to').value || null;
    const res = await syncAllOpenBankingAccounts(companyId, {
      from_date: fromDate,
      to_date: toDate,
    });
    if (ctx.currentCompany()?.id !== companyId) return;
    const summary = formatSyncAllSummary(res, { includeKnown: true });
    const tone: 'ok' | 'error' =
      res.accounts_failed > 0 && res.accounts_synced === 0 ? 'error' : 'ok';
    setStatus(statusNode, summary, tone);
    await refreshSafely(
      () => ctx.actions.reload(true),
      () => {
        if (ctx.currentCompany()?.id !== companyId) return;
        setStatus(statusNode, refreshFailedNotice(summary), tone);
      },
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke synkronisert alle bankkontoene.'));
  } finally {
    ctx.state.syncAllInFlight = false;
    for (const b of buttons) b.disabled = false;
    btn.textContent = origLabel;
  }
}

export async function handleRegisterConnectedAccount(
  ctx: OrgBankContext,
  connectedAccountId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayManage() || !ctx.state.latestStatus?.plan_allowed || btn.disabled) {
    return;
  }
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-accounts-status');
  clearStatus(statusNode);
  btn.disabled = true;
  btn.textContent = 'Registrerer …';
  try {
    const res = await registerConnectedBankAccount(companyId, connectedAccountId);
    if (ctx.currentCompany()?.id !== companyId) return;
    let msg = res.created
      ? `Bankkonto ${kontonummer(res.account_number)} ble registrert i selskapet (hovedbokskonto ${res.ledger_account_number || '1920'}).`
      : `Bankkonto ${kontonummer(res.account_number)} ble koblet til eksisterende konto i selskapet.`;
    if (
      ctx.mayWrite() &&
      res.connected_account.last_synced_at === null &&
      (res.connected_account.consent_status === 'aktiv' ||
        res.connected_account.consent_status === 'utlop_snart')
    ) {
      btn.textContent = t('Synkroniserer …', 'Syncing …');
      setStatus(
        statusNode,
        `${msg} ${t('Henter saldo og transaksjoner …', 'Fetching balance and transactions …')}`,
        'ok',
      );
      try {
        const syncRes = await syncConnectedAccountTransactions(
          companyId,
          connectedAccountId,
          {},
        );
        if (ctx.currentCompany()?.id !== companyId) return;
        msg = `${msg} ${formatSingleAccountSyncSummary(syncRes)}`;
      } catch {
        if (ctx.currentCompany()?.id !== companyId) return;
        // Account registration succeeded; keep the success message if initial sync fails.
      }
    }
    btn.textContent = t('Registrert', 'Registered');
    await refreshAfterWrite(() => ctx.actions.reload(true), statusNode, msg);
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke registrert bankkontoen i selskapet.'));
    btn.disabled = false;
    btn.textContent = 'Registrer i selskapet';
  }
}

export async function handleFetchBalance(
  ctx: OrgBankContext,
  connectedAccountId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite() || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-accounts-status');
  clearStatus(statusNode);
  btn.disabled = true;
  try {
    const updated = await fetchConnectedAccountBalance(companyId, connectedAccountId);
    if (ctx.currentCompany()?.id !== companyId) return;
    const ccy = updated.balance_currency || updated.currency;
    const booked = updated.booked_balance !== null ? formatAmount(updated.booked_balance, ccy) : '–';
    const avail =
      updated.available_balance !== null ? formatAmount(updated.available_balance, ccy) : '–';
    await refreshAfterWrite(
      () => ctx.actions.reload(true),
      statusNode,
      `Sanntidssaldo oppdatert: bokført ${booked}, disponibel ${avail}.`,
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(statusNode, errorMessage(error, 'Fikk ikke hentet kontosaldo.'));
  } finally {
    btn.disabled = false;
  }
}

export async function handleSyncTransactions(
  ctx: OrgBankContext,
  connectedAccountId: number,
  btn: HTMLButtonElement,
): Promise<void> {
  const company = ctx.currentCompany();
  if (company === null || !ctx.mayWrite() || btn.disabled) return;
  const companyId = company.id;
  const statusNode = el<HTMLElement>('#bank-accounts-status');
  clearStatus(statusNode);
  btn.disabled = true;
  btn.textContent = 'Synkroniserer …';
  try {
    const fromDate = el<HTMLInputElement>('#bank-sync-from').value || null;
    const toDate = el<HTMLInputElement>('#bank-sync-to').value || null;
    const res = await syncConnectedAccountTransactions(companyId, connectedAccountId, {
      from_date: fromDate,
      to_date: toDate,
    });
    if (ctx.currentCompany()?.id !== companyId) return;
    await refreshAfterWrite(
      () => ctx.actions.reload(true),
      statusNode,
      formatSingleAccountSyncSummary(res),
    );
  } catch (error) {
    if (ctx.currentCompany()?.id !== companyId) return;
    setStatus(
      statusNode,
      errorMessage(error, 'Fikk ikke synkronisert transaksjoner fra banken.'),
    );
  } finally {
    btn.disabled = false;
    btn.textContent = 'Synkroniser til bankavstemming';
  }
}

export function renderConnectedAccounts(
  ctx: OrgBankContext,
  accounts: ConnectedBankAccount[],
  planAllowed: boolean,
  aisReady = true,
): void {
  const list = el<HTMLElement>('#bank-accounts-list');
  list.replaceChildren();
  show(el<HTMLElement>('#bank-accounts-empty'), accounts.length === 0);

  const unregisteredCount = accounts.filter((a) => a.company_bank_account_id === null).length;
  if (accounts.length === 0) {
    setSummaryPill('bank-accounts-summary-pill', 'Ingen kontoer', 'neutral');
  } else if (unregisteredCount > 0) {
    setSummaryPill(
      'bank-accounts-summary-pill',
      unregisteredCount === 1 ? '1 ikke registrert' : `${unregisteredCount} ikke registrert`,
      'warn',
    );
  } else {
    setSummaryPill(
      'bank-accounts-summary-pill',
      accounts.length === 1 ? '1 konto' : `${accounts.length} kontoer`,
      'ok',
    );
  }

  const hasSyncableAccounts = accounts.some(
    (a) =>
      a.company_bank_account_id !== null &&
      (a.consent_status === 'aktiv' || a.consent_status === 'utlop_snart'),
  );
  show(
    el<HTMLButtonElement>('#bank-accounts-sync-all'),
    ctx.mayWrite() && planAllowed && hasSyncableAccounts,
  );
  show(
    el<HTMLButtonElement>('#bank-sync-all-top'),
    aisReady && ctx.mayWrite() && planAllowed && hasSyncableAccounts,
  );

  const summaryEl = el<HTMLElement>('#bank-summary');
  const activeAccounts = accounts.filter(
    (a) => a.consent_status === 'aktiv' || a.consent_status === 'utlop_snart',
  );
  summaryEl.replaceChildren();
  if (activeAccounts.length > 0) {
    const countText = document.createElement('span');
    countText.textContent =
      activeAccounts.length === 1
        ? '1 tilkoblet bankkonto'
        : `${activeAccounts.length} tilkoblede bankkontoer`;
    summaryEl.append(countText);
    for (const a of activeAccounts.slice(0, 3)) {
      const chip = document.createElement('span');
      chip.dataset.noTranslate = '';
      const num = a.bban ? kontonummer(a.bban) : a.iban ?? a.external_account_id;
      const ccy = a.balance_currency || a.currency;
      const bal = a.booked_balance !== null ? ` · ${formatAmount(a.booked_balance, ccy)}` : '';
      chip.textContent = `${a.name || num}${bal}`;
      summaryEl.append(chip);
    }
    show(summaryEl, true);
  } else {
    show(summaryEl, false);
  }

  const srcSel = el<HTMLSelectElement>('#bank-pay-source-account');
  const prevSrc = srcSel.value;
  srcSel.replaceChildren();
  const payableAccounts = accounts.filter((a) => a.consent_status === 'aktiv');
  if (payableAccounts.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = 'Ingen aktive tilkoblede kontoer ennå';
    srcSel.append(opt);
  } else {
    for (const a of payableAccounts) {
      const opt = document.createElement('option');
      opt.value = String(a.id);
      opt.dataset.noTranslate = '';
      const num = a.bban ? kontonummer(a.bban) : a.iban ?? a.external_account_id;
      const avail =
        a.available_balance !== null
          ? ` · ${t('Disp.', 'Avail.')} ${formatAmount(a.available_balance, a.balance_currency || a.currency)}`
          : '';
      opt.textContent = `${a.name || t('Bankkonto', 'Bank account')} (${num}, ${a.currency})${avail}`;
      srcSel.append(opt);
    }
    if (prevSrc && payableAccounts.some((a) => String(a.id) === prevSrc)) {
      srcSel.value = prevSrc;
    }
  }

  const refreshAcctsBtn = el<HTMLButtonElement>('#bank-accounts-refresh');
  refreshAcctsBtn.disabled = !planAllowed || !ctx.mayWrite();
  show(refreshAcctsBtn, ctx.mayWrite() && planAllowed);

  for (const acct of accounts) {
    const item = document.createElement('article');
    item.className = 'org-bank-item';
    const head = document.createElement('div');
    head.className = 'org-bank-item-head';
    const left = document.createElement('div');
    const title = document.createElement('strong');
    title.dataset.noTranslate = '';
    const num = acct.bban ? kontonummer(acct.bban) : acct.iban ?? acct.external_account_id;
    title.textContent = `${acct.name || t('Bankkonto', 'Bank account')} · ${num} (${acct.currency})`;
    const meta = document.createElement('p');
    meta.className = 'org-bank-item-meta org-bank-mono';
    const balParts: string[] = [];
    if (acct.booked_balance !== null) {
      balParts.push(
        `Bokført: ${formatAmount(acct.booked_balance, acct.balance_currency || acct.currency)}`,
      );
    }
    if (acct.available_balance !== null) {
      balParts.push(
        `Disponibel: ${formatAmount(acct.available_balance, acct.balance_currency || acct.currency)}`,
      );
    }
    if (acct.company_bank_account) {
      balParts.push(`Koblet til bankkonto ${kontonummer(acct.company_bank_account)}`);
    } else {
      balParts.push('Ikke registrert under Selskapet ennå');
    }
    if (acct.last_synced_at) {
      balParts.push(`Sist synkronisert ${isoDate(acct.last_synced_at)}`);
    }
    meta.textContent = balParts.join(' · ');
    left.append(title, meta);

    const actions = document.createElement('div');
    actions.className = 'org-bank-item-actions';

    if (acct.company_bank_account_id === null && ctx.mayManage() && planAllowed) {
      const regBtn = document.createElement('button');
      regBtn.type = 'button';
      regBtn.className = 'btn btn-primary btn-small';
      regBtn.textContent = 'Registrer i selskapet';
      regBtn.addEventListener('click', () =>
        void handleRegisterConnectedAccount(ctx, acct.id, regBtn),
      );
      actions.append(regBtn);
    }

    if (planAllowed && ctx.mayWrite()) {
      const balBtn = document.createElement('button');
      balBtn.type = 'button';
      balBtn.className = 'btn btn-ghost btn-small';
      balBtn.textContent = 'Oppdater saldo';
      balBtn.addEventListener('click', () => void handleFetchBalance(ctx, acct.id, balBtn));
      actions.append(balBtn);

      const syncBtn = document.createElement('button');
      syncBtn.type = 'button';
      syncBtn.className = 'btn btn-primary btn-small';
      syncBtn.textContent = 'Synkroniser til bankavstemming';
      syncBtn.addEventListener('click', () => void handleSyncTransactions(ctx, acct.id, syncBtn));
      actions.append(syncBtn);
    }

    head.append(left);
    item.append(head);
    if (actions.childElementCount > 0) item.append(actions);
    list.append(item);
  }
}

export function updatePayFeeEstimate(ctx: OrgBankContext): void {
  const elEst = el<HTMLElement>('#bank-pay-fee-estimate');
  const fs = ctx.state.latestFeeStatus;
  const domOre = parseOre(fs?.domestic_fee_nok ?? '2.50');
  const payOre = parseOre(fs?.payroll_fee_nok ?? '5.00');
  const intlOre = parseOre(fs?.international_fee_nok ?? '0.00');
  const domStr = formatFeeRateLabel(fs?.domestic_fee_nok ?? '2.50');
  const payStr = formatFeeRateLabel(fs?.payroll_fee_nok ?? '5.00');
  const intlStr = formatFeeRateLabel(fs?.international_fee_nok ?? '0.00');
  const thrStr = formatFeeRateLabel(fs?.billing_threshold_nok ?? '100.00');
  const formatOre = (ore: bigint): string => {
    const neg = ore < 0n;
    const abs = neg ? -ore : ore;
    return kroner(`${neg ? '-' : ''}${abs / 100n}.${(abs % 100n).toString().padStart(2, '0')}`);
  };

  if (ctx.state.activePayMode === 'domestic') {
    const stagedDom = ctx.state.stagedBasket.filter(
      (i) =>
        (i.currency || 'NOK').toUpperCase() === 'NOK' &&
        (i.creditor_country || 'NO').toUpperCase() === 'NO',
    ).length;
    const stagedIntl = ctx.state.stagedBasket.length - stagedDom;
    const domCount = stagedDom > 0 ? stagedDom : 1;
    const estOre = BigInt(domCount) * domOre + BigInt(stagedIntl) * intlOre;
    elEst.textContent =
      ctx.state.stagedBasket.length > 0
        ? `Estimert gebyr for kurven: ${formatOre(estOre)} eks. mva (${domCount} innenlands à ${domStr}${stagedIntl > 0 ? `, ${stagedIntl} utland à ${intlStr}` : ''}).`
        : `Pris: ${domStr} eks. mva per gjennomført innenlands betaling (fakturert månedlig ved ${thrStr}).`;
  } else if (ctx.state.activePayMode === 'cross_border') {
    elEst.textContent = `Pris: ${intlStr} per gjennomført utenlandsbetaling (kun bankens eventuelle valutakurs/gebyr gjelder).`;
  } else if (ctx.state.activePayMode === 'payroll') {
    const domCount = ctx.state.stagedPayroll.filter(
      (r) =>
        (r.currency || 'NOK').toUpperCase() === 'NOK' &&
        (r.country || 'NO').toUpperCase() === 'NO',
    ).length;
    const intlCount = ctx.state.stagedPayroll.length - domCount;
    if (ctx.state.stagedPayroll.length > 0) {
      const estOre = BigInt(domCount) * payOre + BigInt(intlCount) * intlOre;
      elEst.textContent = `Estimert gebyr: ${formatOre(estOre)} eks. mva (${domCount} innenlands lønn à ${payStr}${intlCount > 0 ? `, ${intlCount} utland à ${intlStr}` : ''}).`;
    } else {
      elEst.textContent = `Pris: ${payStr} eks. mva per gjennomført innenlands lønnstransaksjon og ${intlStr} for utenlandsk lønn.`;
    }
  } else {
    elEst.textContent = `Pris per gjennomført betaling i bunten: ${domStr} innenlands, ${intlStr} utland (eks. mva, fakturert månedlig ved ${thrStr}).`;
  }
}

export function renderFeePanel(
  ctx: OrgBankContext,
  fee: Psd2FeeStatus | null,
  planAllowed: boolean,
): void {
  ctx.state.latestFeeStatus = fee;
  const panel = el<HTMLElement>('#bank-fee-panel');
  show(panel, fee !== null);
  if (fee === null) {
    show(el<HTMLElement>('#bank-pay-fee-gate-notice'), false);
    el<HTMLElement>('#bank-fee-entries-list').replaceChildren();
    show(el<HTMLDetailsElement>('#bank-fee-entries-details'), false);
    updatePayFeeEstimate(ctx);
    return;
  }

  const badge = el<HTMLElement>('#bank-fee-badge');
  if (fee.accepted) {
    badge.textContent = 'Godkjent';
    badge.className = 'org-bank-pill org-bank-pill-ok';
  } else if (!fee.fee_agreement_required) {
    badge.textContent = 'Valgfritt i sandbox';
    badge.className = 'org-bank-pill org-bank-pill-neutral';
  } else if (fee.needs_reacceptance) {
    badge.textContent = 'Må godtas på nytt';
    badge.className = 'org-bank-pill org-bank-pill-warn';
  } else {
    badge.textContent = 'Ikke godkjent';
    badge.className = 'org-bank-pill org-bank-pill-warn';
  }

  el<HTMLElement>('#bank-fee-intro').textContent =
    `Gebyrer samles opp fra måned til måned og faktureres først når ufakturert beløp når ` +
    `${kroner(fee.billing_threshold_nok)} (eks. mva).`;

  el<HTMLElement>('#bank-fee-rate-domestic').textContent = formatFeeRateLabel(
    fee.domestic_fee_nok,
  );
  el<HTMLElement>('#bank-fee-rate-payroll').textContent = formatFeeRateLabel(fee.payroll_fee_nok);
  el<HTMLElement>('#bank-fee-rate-intl').textContent = formatFeeRateLabel(
    fee.international_fee_nok,
  );

  const meterValues = feeAccrualMeterValues(
    fee.unbilled_total_excl_vat,
    fee.billing_threshold_nok,
  );
  el<HTMLElement>('#bank-fee-summary-sub').textContent =
    fee.accepted && meterValues.hasAccrued
      ? `Påløpt ${kroner(fee.unbilled_total_excl_vat)} av ${kroner(fee.billing_threshold_nok)} eks. mva.`
      : 'Priser per betaling, påløpte gebyrer og godkjenning av vilkår.';

  el<HTMLElement>('#bank-fee-accrual-line').textContent =
    `Påløpt ufakturert: ${kroner(fee.unbilled_total_excl_vat)} av ${kroner(fee.billing_threshold_nok)} (eks. mva)`;
  el<HTMLElement>('#bank-fee-threshold-note').textContent = fee.threshold_reached
    ? 'Klar for neste månedlige faktura'
    : `${kroner(fee.remaining_to_threshold_nok)} igjen til fakturering`;

  const meter = el<HTMLMeterElement>('#bank-fee-meter');
  meter.max = meterValues.max;
  meter.value = meterValues.value;

  el<HTMLElement>('#bank-fee-breakdown').textContent =
    `${fee.unbilled_domestic_count} innenlands betalinger · ` +
    `${fee.unbilled_payroll_count} lønnstransaksjoner · ` +
    `${fee.unbilled_international_count} utenlandsbetalinger · ` +
    `Tidligere fakturert: ${kroner(fee.billed_total_excl_vat)} eks. mva`;

  const acceptBox = el<HTMLElement>('#bank-fee-agreement-accept-box');
  const roleNote = el<HTMLElement>('#bank-fee-role-note');
  const activeBox = el<HTMLElement>('#bank-fee-agreement-active-box');
  const revokeActions = el<HTMLElement>('#bank-fee-revoke-actions');
  const revokeConfirm = el<HTMLElement>('#bank-fee-revoke-confirm');
  const agreementHeading = el<HTMLElement>('#bank-fee-agreement-heading');

  if (fee.accepted) {
    agreementHeading.textContent = 'Aktiv gebyravtale';
    show(acceptBox, false);
    show(roleNote, false);
    show(activeBox, true);
    const acceptedDate = fee.accepted_at ? isoDate(fee.accepted_at.slice(0, 10)) : '';
    const emailPart = fee.billing_email ? ` · Faktura-e-post: ${fee.billing_email}` : '';
    el<HTMLElement>('#bank-fee-accepted-meta').textContent =
      `Gebyravtale godkjent ${acceptedDate} (versjon ${fee.accepted_terms_version ?? fee.terms_version})${emailPart}.`;
    show(revokeActions, ctx.mayManageBilling());
    show(revokeConfirm, false);
  } else {
    show(activeBox, false);
    if (ctx.mayManageBilling() && planAllowed) {
      agreementHeading.textContent = 'Godkjenn gebyravtale';
      show(acceptBox, true);
      show(roleNote, false);
      const domStr = formatFeeRateLabel(fee.domestic_fee_nok);
      const payStr = formatFeeRateLabel(fee.payroll_fee_nok);
      const intlStr = formatFeeRateLabel(fee.international_fee_nok);
      const thrStr = formatFeeRateLabel(fee.billing_threshold_nok);
      el<HTMLElement>('#bank-fee-accept-text').textContent =
        `Jeg bekrefter at jeg har fullmakt til å binde selskapet, og godtar at gjennomførte bankbetalinger faktureres med ${domStr} per innenlands betaling, ${payStr} per innenlands lønnstransaksjon og ${intlStr} for utenlandsbetaling (eks. mva), samlet månedlig når beløpet når ${thrStr}.`;
      const emailInput = el<HTMLInputElement>('#bank-fee-email');
      if (!emailInput.value && fee.billing_email) {
        emailInput.value = fee.billing_email;
      }
      const cb = el<HTMLInputElement>('#bank-fee-accept-checkbox');
      el<HTMLButtonElement>('#bank-fee-accept-btn').disabled = !cb.checked;
    } else {
      agreementHeading.textContent = 'Gebyravtale';
      show(acceptBox, false);
      roleNote.textContent = !planAllowed
        ? 'Aktiver et betalt abonnement under Planer før du kan godta gebyravtalen for bankbetalinger.'
        : 'Bare selskapets eier (faktureringstilgang) kan godta eller tilbakekalle gebyravtalen for bankbetalinger.';
      show(roleNote, true);
    }
  }

  const entriesDetails = el<HTMLDetailsElement>('#bank-fee-entries-details');
  const entriesList = el<HTMLElement>('#bank-fee-entries-list');
  entriesList.replaceChildren();
  show(entriesDetails, fee.recent_entries.length > 0);
  for (const entry of fee.recent_entries.slice(0, 25)) {
    const li = document.createElement('li');
    li.className = 'org-bank-staged-item';
    const left = document.createElement('span');
    const d = isoDate(entry.occurred_at.slice(0, 10));
    const statusText = entry.invoiced_at
      ? `Fakturert${entry.billing_invoice_ref ? ` (${entry.billing_invoice_ref})` : ''}`
      : 'Ufakturert';
    left.textContent = `${d} · ${feeEntryKindLabel(entry.kind)} · ${statusText}`;
    const right = document.createElement('strong');
    right.className = 'org-bank-mono';
    right.textContent = formatFeeRateLabel(entry.unit_price_excl_vat);
    li.append(left, right);
    entriesList.append(li);
  }

  show(
    el<HTMLElement>('#bank-pay-fee-gate-notice'),
    Boolean(fee.fee_agreement_required && !fee.accepted),
  );
  updatePayFeeEstimate(ctx);
}

export function bindAccountAndFeeEvents(ctx: OrgBankContext): void {
  el<HTMLButtonElement>('#bank-accounts-sync-all').addEventListener('click', () => {
    void handleSyncAll(
      ctx,
      el<HTMLButtonElement>('#bank-accounts-sync-all'),
      el<HTMLElement>('#bank-accounts-status'),
    );
  });

  el<HTMLButtonElement>('#bank-sync-all-top').addEventListener('click', () => {
    void handleSyncAll(
      ctx,
      el<HTMLButtonElement>('#bank-sync-all-top'),
      el<HTMLElement>('#bank-main-status'),
    );
  });

  el<HTMLButtonElement>('#bank-accounts-refresh').addEventListener('click', async () => {
    const company = ctx.currentCompany();
    const btn = el<HTMLButtonElement>('#bank-accounts-refresh');
    if (company === null || !ctx.mayWrite() || !ctx.state.latestStatus?.plan_allowed || btn.disabled) {
      return;
    }
    const companyId = company.id;
    const statusNode = el<HTMLElement>('#bank-accounts-status');
    clearStatus(statusNode);
    btn.disabled = true;
    try {
      const accts = await listConnectedBankAccounts(companyId, true);
      if (ctx.currentCompany()?.id !== companyId) return;
      await refreshAfterWrite(
        () => ctx.actions.reload(true),
        statusNode,
        `Fant ${accts.length} tilkoblede konto(er).`,
      );
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      setStatus(statusNode, errorMessage(error, 'Fikk ikke hentet bankkontoer fra banken.'));
    } finally {
      btn.disabled = false;
    }
  });

  el<HTMLInputElement>('#bank-fee-accept-checkbox').addEventListener('change', () => {
    const cb = el<HTMLInputElement>('#bank-fee-accept-checkbox');
    el<HTMLButtonElement>('#bank-fee-accept-btn').disabled = !cb.checked;
  });

  el<HTMLButtonElement>('#bank-fee-accept-btn').addEventListener('click', async () => {
    const company = ctx.currentCompany();
    const btn = el<HTMLButtonElement>('#bank-fee-accept-btn');
    if (
      company === null ||
      ctx.state.latestFeeStatus === null ||
      !ctx.state.latestStatus?.plan_allowed ||
      !ctx.mayManageBilling() ||
      btn.disabled
    ) {
      return;
    }
    const companyId = company.id;
    const cb = el<HTMLInputElement>('#bank-fee-accept-checkbox');
    const statusNode = el<HTMLElement>('#bank-fee-status');
    clearStatus(statusNode);
    if (!cb.checked) {
      setStatus(statusNode, 'Kryss av for å bekrefte prisene før du godtar gebyravtalen.');
      return;
    }
    const emailRaw = el<HTMLInputElement>('#bank-fee-email').value.trim();
    btn.disabled = true;
    try {
      const updated = await acceptPsd2FeeAgreement(
        companyId,
        ctx.state.latestFeeStatus.terms_version,
        emailRaw ? emailRaw : null,
      );
      if (ctx.currentCompany()?.id !== companyId) return;
      cb.checked = false;
      setStatus(
        statusNode,
        'Gebyravtale for bankbetalinger er lagret. Du kan nå sende og godkjenne bankbetalinger.',
        'ok',
      );
      renderFeePanel(ctx, updated, Boolean(ctx.state.latestStatus?.plan_allowed));
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      setStatus(statusNode, errorMessage(error, 'Fikk ikke lagret gebyravtalen.'));
    } finally {
      btn.disabled = !cb.checked;
    }
  });

  el<HTMLButtonElement>('#bank-fee-revoke-open').addEventListener('click', () => {
    show(el<HTMLElement>('#bank-fee-revoke-confirm'), true);
    show(el<HTMLElement>('#bank-fee-revoke-actions'), false);
  });

  el<HTMLButtonElement>('#bank-fee-revoke-cancel').addEventListener('click', () => {
    show(el<HTMLElement>('#bank-fee-revoke-confirm'), false);
    show(el<HTMLElement>('#bank-fee-revoke-actions'), true);
  });

  el<HTMLButtonElement>('#bank-fee-revoke-submit').addEventListener('click', async () => {
    const company = ctx.currentCompany();
    const btn = el<HTMLButtonElement>('#bank-fee-revoke-submit');
    if (company === null || !ctx.mayManageBilling() || btn.disabled) return;
    const companyId = company.id;
    const statusNode = el<HTMLElement>('#bank-fee-status');
    clearStatus(statusNode);
    btn.disabled = true;
    try {
      const updated = await revokePsd2FeeAgreement(companyId);
      if (ctx.currentCompany()?.id !== companyId) return;
      setStatus(
        statusNode,
        'Gebyravtalen er trukket tilbake. Nye utgående bankbetalinger krever nytt samtykke.',
        'ok',
      );
      renderFeePanel(ctx, updated, Boolean(ctx.state.latestStatus?.plan_allowed));
    } catch (error) {
      if (ctx.currentCompany()?.id !== companyId) return;
      setStatus(statusNode, errorMessage(error, 'Fikk ikke trukket tilbake gebyravtalen.'));
    } finally {
      btn.disabled = false;
    }
  });

  el<HTMLButtonElement>('#bank-pay-jump-fee').addEventListener('click', () => {
    openAdvancedSection('bank-fee-panel', { collapseOthers: true, scroll: true });
  });
}
