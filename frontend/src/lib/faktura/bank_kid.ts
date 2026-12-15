/**
 * Bank account selector and automatic/manual KID payment reference management.
 */
import { getNextFakturaNumber } from '../api';
import { el, show } from '../dom';
import { isoDate, kontonummer, todayIso } from '../format';
import { t } from '../i18n';
import { describeKidRule } from '../kid';
import { openKidSettingsDialog, summarizeAccountKidSettings } from '../ocr_kid_settings';
import { blank, kidWanted, setChecked, value } from './dom';
import type { FakturaContext } from './state';

/** The bank account currently chosen on the form (or the company's primary account). */
export function selectedBankAccount(ctx: FakturaContext) {
  if (ctx.state.company.bank_accounts.length === 0) return undefined;
  const chosenId = value(ctx.dom.form, 'bank_account_id');
  if (chosenId !== '') {
    const found = ctx.state.company.bank_accounts.find((konto) => String(konto.id) === chosenId);
    if (found) return found;
  }
  return ctx.state.company.bank_accounts.find((konto) => konto.is_primary) ?? ctx.state.company.bank_accounts[0];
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
  const missingOcrNote =
    chosenAccount !== undefined && !chosenAccount.ocr_enabled
      ? t(
          ' Merk: KID krever OCR-avtale på mottakerkontoen i banken (kan aktiveres under KID-innstillinger). Uten OCR-avtale avviser kundens bank betalinger med KID.',
          ' Note: KID requires an OCR agreement on the receiving bank account (enable under KID settings). Without one, the buyer bank rejects KID payments.',
        )
      : '';

  field.readOnly = !ctx.state.kidManual;
  edit.textContent = ctx.state.kidManual
    ? t('Bruk automatisk KID', 'Use automatic KID')
    : t('Endre selv', 'Edit manually');
  if (ctx.state.kidManual) {
    hint.textContent =
      t(
        'Din egen KID. Kontrollsifferet kontrolleres mot mod10 og mod11 når du lagrer.',
        'Your own KID number. The check digit is validated against mod10 and mod11 when you save.',
      ) + missingOcrNote;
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
      ) + missingOcrNote;
    return;
  }
  if (chosenAccount?.ocr_kid_format === 'unik') {
    hint.textContent =
      t(
        `Ny, unik KID uten mønster genereres når fakturaen utstedes (eksempel: ${ctx.state.nextKid}): ${ruleText}.`,
        `A new unique non-pattern KID is generated when the invoice is issued (sample: ${ctx.state.nextKid}): ${ruleText}.`,
      ) + missingOcrNote;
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
    ) + missingOcrNote;
}

/** Refresh the preview. Quiet on failure: the field explains itself in words. */
export async function refreshKidPreview(ctx: FakturaContext): Promise<void> {
  const onDate = blank(ctx.dom, 'issue_date') ?? undefined;
  const bankAccountId = selectedBankAccount(ctx)?.id ?? null;
  try {
    const next = await getNextFakturaNumber(ctx.state.company.id, onDate, bankAccountId);
    ctx.state.nextKid = next.payment_reference;
    ctx.state.nextDocNumber = next.document_number;
  } catch {
    ctx.state.nextKid = '';
  }
  renderKid(ctx);
}

export function renderSeriesKidSummary(ctx: FakturaContext): void {
  const summaryEl = document.querySelector<HTMLElement>('#series-kid-summary');
  if (summaryEl === null) return;
  const primary =
    ctx.state.company.bank_accounts.find((konto) => konto.is_primary) ?? ctx.state.company.bank_accounts[0] ?? null;
  summaryEl.textContent = summarizeAccountKidSettings(primary);
}

export function openFakturaKidSettings(ctx: FakturaContext, bankAccountId: number | null): void {
  const prevSelected = selectedBankAccount(ctx);
  const prevOcrEnabled = Boolean(prevSelected?.ocr_enabled);
  const chosenIdBefore = value(ctx.dom.form, 'bank_account_id');
  openKidSettingsDialog({
    company: ctx.state.company,
    bankAccountId,
    nextDocumentNumber: ctx.state.nextDocNumber || ctx.state.currentSeries?.next_document_number || null,
    issueDate: blank(ctx.dom, 'issue_date') ?? todayIso(),
    onSaved: async (saved) => {
      ctx.state.company = saved;
      renderKontoer(ctx);
      if (chosenIdBefore !== '') {
        selectKonto(ctx, Number(chosenIdBefore));
      }
      const nowSelected = selectedBankAccount(ctx);
      const nowOcrEnabled = Boolean(nowSelected?.ocr_enabled);
      if (!ctx.state.kidManual) {
        if (!prevOcrEnabled && nowOcrEnabled) {
          setChecked(ctx.dom, 'payment_reference_auto', true);
        } else if (!ctx.state.kidTouchedByUser) {
          setChecked(ctx.dom, 'payment_reference_auto', nowOcrEnabled);
        }
      }
      renderSeriesKidSummary(ctx);
      ctx.actions.updateAdvancedSummary();
      await Promise.all([refreshKidPreview(ctx), ctx.actions.refreshNumberSeries()]);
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
  if (ctx.state.company.bank_accounts.length < 2) return {};
  const chosen = value(ctx.dom.form, 'bank_account_id');
  return chosen === '' ? {} : { bank_account_id: Number(chosen) };
}

/** Fill the picker, and show it only where it is a question. */
export function renderKontoer(ctx: FakturaContext): void {
  const box = el('#konto-box');
  show(box, ctx.state.company.bank_accounts.length > 1);
  const select = ctx.dom.form.querySelector<HTMLSelectElement>('[name="bank_account_id"]');
  if (select === null) return;
  select.replaceChildren();
  for (const konto of ctx.state.company.bank_accounts) {
    const option = document.createElement('option');
    option.value = String(konto.id);
    // The number first, because that is what the customer will be told to
    // pay into; the name only helps the seller tell two of them apart.
    option.textContent =
      konto.label === null ? kontonummer(konto.account) : `${kontonummer(konto.account)} · ${konto.label}`;
    select.append(option);
  }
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
  const named =
    bankAccountId === null
      ? undefined
      : ctx.state.company.bank_accounts.find((konto) => konto.id === bankAccountId);
  select.value = String((named ?? ctx.state.company.bank_accounts[0])?.id ?? '');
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
    if (!ctx.state.kidTouchedByUser && !ctx.state.kidManual) {
      setChecked(ctx.dom, 'payment_reference_auto', Boolean(selectedBankAccount(ctx)?.ocr_enabled));
    }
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

  el('#series-kid-settings-open').addEventListener('click', () => {
    const primary =
      ctx.state.company.bank_accounts.find((konto) => konto.is_primary) ?? ctx.state.company.bank_accounts[0] ?? null;
    openFakturaKidSettings(ctx, primary?.id ?? null);
  });
}
