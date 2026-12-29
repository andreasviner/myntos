/**
 * Bank account selector and automatic/manual KID payment reference management.
 */
import { getNextFakturaNumber, type Company } from '../api';
import { createRequestSequence, type RequestSequence } from '../async_guards';
import {
  bankAccountDisplayName,
  formatAccountReference,
  invoiceEligibleBankAccounts,
  bankAccountKindOf,
} from '../bank_account_kinds';
import { el, show } from '../dom';
import { isoDate, todayIso } from '../format';
import { t } from '../i18n';
import {
  applySettingsSummaryBadge,
  invoiceKidSummaryBadge,
} from '../invoice-settings-summary';
import { describeKidRule } from '../kid';
import { mountKidSettingsEditor, openKidSettingsDialog } from '../ocr_kid_settings';
import { getBuyerField } from './buyer_fields';
import { blank, kidWanted, setChecked, value } from './dom';
import { populateRecurringBankAccounts } from './recurring';
import type { FakturaContext } from './state';

/** The bank account currently chosen on the form (or the company's primary invoice account). */
export function selectedBankAccount(ctx: FakturaContext) {
  const eligible = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  if (eligible.length === 0) return undefined;
  const chosenId = value(ctx.dom.form, 'bank_account_id');
  if (chosenId !== '') {
    const found = eligible.find((konto) => String(konto.id) === chosenId);
    if (found) return found;
  }
  return eligible.find((konto) => konto.is_primary) ?? eligible[0];
}

/** Whether the current invoice draft is a domestic Norwegian NOK invoice (compatible with KID). */
export function isDomesticNokForm(ctx: FakturaContext): boolean {
  const currency = (value(ctx.dom.form, 'currency_code') || 'NOK').trim().toUpperCase();
  if (currency !== 'NOK') return false;
  const partyVal = ctx.dom.partySelect.value;
  let buyerCountry = 'NO';
  if (partyVal !== '') {
    const party = ctx.state.parties.find((p) => String(p.id) === partyVal);
    buyerCountry = (party?.country || 'NO').trim().toUpperCase();
  } else {
    buyerCountry = (getBuyerField(ctx, 'buyer_country') || 'NO').trim().toUpperCase();
  }
  return buyerCountry === 'NO';
}

/** Sync automatic KID checkbox with OCR state + domestic NOK eligibility unless user touched it. */
export function syncAutoKidForPaymentContext(ctx: FakturaContext): void {
  if (!ctx.state.kidTouchedByUser && !ctx.state.kidManual) {
    const shouldUseKid =
      isDomesticNokForm(ctx) && Boolean(selectedBankAccount(ctx)?.ocr_enabled);
    setChecked(ctx.dom, 'payment_reference_auto', shouldUseKid);
  }
  renderKid(ctx);
}

/** Draw the KID field for whichever of the three states is current. */
export function renderKid(ctx: FakturaContext): void {
  const field = ctx.dom.form.querySelector<HTMLInputElement>('[name="payment_reference"]');
  const edit = el<HTMLButtonElement>('#kid-edit');
  const hint = el('#kid-hint');
  if (field === null) return;

  show(el('#kid-box'), kidWanted(ctx.dom));
  if (!kidWanted(ctx.dom)) return;

  const chosenAccount = selectedBankAccount(ctx);
  const domesticNok = isDomesticNokForm(ctx);
  const missingOcrNote =
    chosenAccount !== undefined && !chosenAccount.ocr_enabled
      ? t(
          ' Merk: KID krever OCR-avtale på mottakerkontoen i banken (kan aktiveres under KID-innstillinger). Uten OCR-avtale avviser kundens bank betalinger med KID.',
          ' Note: KID requires an OCR agreement on the receiving bank account (enable under KID settings). Without one, the buyer bank rejects KID payments.',
        )
      : '';
  const internationalNote = !domesticNok
    ? t(
        ' Merk: KID er ikke kompatibelt med IBAN, utenlandsk valuta eller utenlandsbetalinger. Skru av KID hvis kunden betaler fra utlandet eller i annen valuta.',
        ' Note: KID is not compatible with IBAN, foreign currency, or international transfers. Turn off KID if the customer pays from abroad or in another currency.',
      )
    : '';
  const extraNotes = missingOcrNote + internationalNote;

  field.readOnly = !ctx.state.kidManual;
  edit.textContent = ctx.state.kidManual
    ? t('Bruk automatisk KID', 'Use automatic KID')
    : t('Endre selv', 'Edit manually');
  if (ctx.state.kidManual) {
    hint.textContent =
      t(
        'Din egen KID. Kontrollsifferet kontrolleres mot mod10 og mod11 når du lagrer.',
        'Your own KID number. The check digit is validated against mod10 and mod11 when you save.',
      ) + extraNotes;
    return;
  }
  field.value = ctx.state.nextKid;
  const ruleText = describeKidRule({
    format: chosenAccount?.ocr_kid_format,
    length: chosenAccount?.ocr_kid_length,
    modulus: chosenAccount?.ocr_kid_modulus,
  });
  if (ctx.state.nextKid === '') {
    hint.textContent =
      t(
        `Settes automatisk når fakturaen utstedes: ${ruleText}.`,
        `Assigned automatically when the invoice is issued: ${ruleText}.`,
      ) + extraNotes;
    return;
  }
  if (chosenAccount?.ocr_kid_format === 'unik') {
    hint.textContent =
      t(
        `Ny, unik KID uten mønster genereres når fakturaen utstedes (eksempel: ${ctx.state.nextKid}): ${ruleText}.`,
        `A new unique non-pattern KID is generated when the invoice is issued (sample: ${ctx.state.nextKid}): ${ruleText}.`,
      ) + extraNotes;
    return;
  }
  const chosenDate = blank(ctx.dom, 'issue_date');
  const whenTextNb =
    chosenDate !== null && chosenDate !== todayIso()
      ? `med fakturadato ${isoDate(chosenDate)}`
      : 'i dag';
  const whenTextEn =
    chosenDate !== null && chosenDate !== todayIso()
      ? `with invoice date ${isoDate(chosenDate)}`
      : 'today';
  hint.textContent =
    t(
      `Settes når fakturaen utstedes. Blir ${ctx.state.nextKid} hvis den utstedes ${whenTextNb} ` +
        `før en annen faktura: ${ruleText}.`,
      `Set when the invoice is issued. Will be ${ctx.state.nextKid} if issued ${whenTextEn} ` +
        `before another invoice: ${ruleText}.`,
    ) + extraNotes;
}

const kidPreviewSequences = new WeakMap<FakturaContext, RequestSequence>();

function kidPreviewSequence(ctx: FakturaContext): RequestSequence {
  let seq = kidPreviewSequences.get(ctx);
  if (seq === undefined) {
    seq = createRequestSequence();
    kidPreviewSequences.set(ctx, seq);
  }
  return seq;
}

/** Refresh the preview. Quiet on failure: the field explains itself in words. */
export async function refreshKidPreview(ctx: FakturaContext): Promise<void> {
  const seq = kidPreviewSequence(ctx);
  const ticket = seq.next();
  const onDate = blank(ctx.dom, 'issue_date') ?? undefined;
  const bankAccountId = selectedBankAccount(ctx)?.id ?? null;
  try {
    const next = await getNextFakturaNumber(ctx.state.company.id, onDate, bankAccountId);
    if (!seq.isCurrent(ticket)) return;
    ctx.state.nextKid = next.payment_reference;
    ctx.state.nextDocNumber = next.document_number;
  } catch {
    if (!seq.isCurrent(ticket)) return;
    ctx.state.nextKid = '';
  }
  renderKid(ctx);
}

async function applySavedKidCompany(ctx: FakturaContext, saved: Company): Promise<void> {
  const prevSelected = selectedBankAccount(ctx);
  const prevOcrEnabled = Boolean(prevSelected?.ocr_enabled);
  const chosenIdBefore = value(ctx.dom.form, 'bank_account_id');
  ctx.state.company = saved;
  renderKontoer(ctx);
  if (chosenIdBefore !== '') {
    selectKonto(ctx, Number(chosenIdBefore));
  }
  const nowSelected = selectedBankAccount(ctx);
  const nowOcrEnabled = Boolean(nowSelected?.ocr_enabled);
  if (!ctx.state.kidManual) {
    const domesticNok = isDomesticNokForm(ctx);
    if (!prevOcrEnabled && nowOcrEnabled) {
      setChecked(ctx.dom, 'payment_reference_auto', domesticNok);
    } else if (!ctx.state.kidTouchedByUser) {
      setChecked(ctx.dom, 'payment_reference_auto', domesticNok && nowOcrEnabled);
    }
  }
  renderSeriesKidSummary(ctx);
  ctx.actions.updateAdvancedSummary();
  await Promise.all([refreshKidPreview(ctx), ctx.actions.refreshNumberSeries()]);
}

export function renderSeriesKidSummary(ctx: FakturaContext): void {
  applySettingsSummaryBadge('settings-summary-kid', invoiceKidSummaryBadge(ctx.state.company));
  const kidHost = document.querySelector<HTMLElement>('#faktura-kid-editor');
  if (kidHost === null) return;
  const nextDoc = ctx.state.nextDocNumber || ctx.state.currentSeries?.next_document_number || null;
  const seriesPrefix = ctx.state.currentSeries?.prefix ?? '';
  if (ctx.state.settingsKidController === null) {
    ctx.state.settingsKidController = mountKidSettingsEditor(kidHost, {
      company: ctx.state.company,
      nextDocumentNumber: nextDoc,
      prefix: seriesPrefix,
      issueDate: blank(ctx.dom, 'issue_date') ?? todayIso(),
      mode: 'inline',
      showGuideLink: true,
      showManageAccountsLink: true,
      onSaved: async (saved) => {
        await applySavedKidCompany(ctx, saved);
      },
    });
  } else {
    ctx.state.settingsKidController.updateCompany(ctx.state.company);
    ctx.state.settingsKidController.setNextDocumentNumber(nextDoc, seriesPrefix);
  }
}

export function openFakturaKidSettings(ctx: FakturaContext, bankAccountId: number | null): void {
  openKidSettingsDialog({
    company: ctx.state.company,
    bankAccountId,
    nextDocumentNumber: ctx.state.nextDocNumber || ctx.state.currentSeries?.next_document_number || null,
    prefix: ctx.state.currentSeries?.prefix ?? '',
    issueDate: blank(ctx.dom, 'issue_date') ?? todayIso(),
    onSaved: async (saved) => {
      await applySavedKidCompany(ctx, saved);
    },
  });
}

/**
 * Which account the invoice is paid into, when there is a choice to make.
 *
 * Nothing is sent when the company has one account or none: omitting the key
 * leaves the draft following the company's primary, which is the same answer
 * and the honest one: the form asked nobody anything.
 */
export function kontoPayload(ctx: FakturaContext): { bank_account_id?: number } {
  const eligible = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  if (eligible.length < 2) return {};
  const chosen = value(ctx.dom.form, 'bank_account_id');
  return chosen === '' ? {} : { bank_account_id: Number(chosen) };
}

/** Fill the picker, and show it only where it is a question. */
export function renderKontoer(ctx: FakturaContext): void {
  const eligible = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  const box = el('#konto-box');
  show(box, eligible.length > 1);
  const select = ctx.dom.form.querySelector<HTMLSelectElement>('[name="bank_account_id"]');
  if (select === null) return;
  select.replaceChildren();
  for (const konto of eligible) {
    const option = document.createElement('option');
    option.value = String(konto.id);
    const ref = formatAccountReference(konto.account, bankAccountKindOf(konto));
    const displayName = bankAccountDisplayName(konto);
    // The number first, because that is what the customer will be told to
    // pay into; the name only helps the seller tell two of them apart.
    option.textContent = displayName === null ? ref : `${ref} · ${displayName}`;
    select.append(option);
  }
  populateRecurringBankAccounts(ctx);
}

/**
 * Point the picker at the account this draft names, or at the primary.
 *
 * A draft that names none follows whichever account is primary, and the list
 * comes back primary-first, so the first option is that answer already.
 */
export function selectKonto(ctx: FakturaContext, bankAccountId: number | null): void {
  const select = ctx.dom.form.querySelector<HTMLSelectElement>('[name="bank_account_id"]');
  if (select === null) return;
  const eligible = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  const named =
    bankAccountId === null
      ? undefined
      : eligible.find((konto) => konto.id === bankAccountId);
  select.value = String((named ?? eligible[0])?.id ?? '');
}

export function kidPayload(ctx: FakturaContext): { payment_reference: string; payment_reference_auto: boolean } {
  if (!kidWanted(ctx.dom)) return { payment_reference: '', payment_reference_auto: false };
  if (ctx.state.kidManual) {
    return { payment_reference: value(ctx.dom.form, 'payment_reference'), payment_reference_auto: false };
  }
  // Empty, not the preview: the number is the backend's to assign, and sending
  // ours back would freeze a guess made before anyone else's invoice was issued.
  return { payment_reference: '', payment_reference_auto: true };
}

export function bindBankKidEvents(ctx: FakturaContext): void {
  ctx.dom.form.querySelector('[name="payment_reference_auto"]')?.addEventListener('change', () => {
    // Turning the KID off and on again lands back on automatic, which is where
    // someone toggling a checkbox they did not mean to touch expects to be.
    ctx.state.kidTouchedByUser = true;
    if (!kidWanted(ctx.dom)) ctx.state.kidManual = false;
    renderKid(ctx);
    ctx.actions.updateAdvancedSummary();
  });

  ctx.dom.form.querySelector('[name="bank_account_id"]')?.addEventListener('change', () => {
    syncAutoKidForPaymentContext(ctx);
    void refreshKidPreview(ctx);
    ctx.actions.updateAdvancedSummary();
  });

  el('#kid-edit').addEventListener('click', () => {
    ctx.state.kidManual = !ctx.state.kidManual;
    renderKid(ctx);
    ctx.actions.updateAdvancedSummary();
    if (ctx.state.kidManual) ctx.dom.form.querySelector<HTMLInputElement>('[name="payment_reference"]')?.focus();
  });

  el('#kid-settings-open').addEventListener('click', () => {
    openFakturaKidSettings(ctx, selectedBankAccount(ctx)?.id ?? null);
  });
}
