/**
 * Booking-mode UI synchronization for `/innkommende/` (EHF and e-mail/uploaded
 * documents), including private outlay (eier-/ansattutlegg) mode.
 *
 * Extracted from `pages/innkommende.astro` so mode toggles, private-outlay
 * contra-account hints, and EHF currency-mode rules stay concise and testable.
 */

import type { CashFlowType, CompanyCatalogue, IncomingEhfDetail } from './api';
import { el, setStatus, show } from './dom';
import { t, translateText } from './i18n';
import {
  allCatalogueDirectAccounts,
  booksAsForDirectAccount,
  defaultTaxCodeForDirectAccount,
  eligibleDirectAccounts,
  type CatalogueAccount,
  type MottakAccountPickerController,
} from './mottak_account_picker';
import { describePrepaidInvoice, SUPPORTED_EHF_FX_CURRENCIES } from './mottak_prepaid';
import {
  resolvePrivateOutlayContra,
  type MailPaymentMethod,
  type PaidByRole,
} from './mottak_posting_preview';
import { narrowTaxSelect } from './taxcodes';

export type MailBookingMode = 'paid' | 'supplier_invoice' | 'private_outlay';

export function parseMailBookingMode(raw: string): MailBookingMode {
  if (raw === 'supplier_invoice') return 'supplier_invoice';
  if (raw === 'private_outlay') return 'private_outlay';
  return 'paid';
}

export function parseMailPaymentMethod(raw: unknown): MailPaymentMethod {
  if (raw === 'kontant') return 'kontant';
  if (raw === 'kredittkort') return 'kredittkort';
  return 'bank';
}

export function parsePaidByRole(raw: string): PaidByRole {
  return raw === 'ansatt' ? 'ansatt' : 'eier';
}

export function privateOutlayHintText(
  organisationForm: string | null | undefined,
  paidByRole: PaidByRole,
): string {
  const contra = resolvePrivateOutlayContra(organisationForm, paidByRole);
  return t(
    `Føres mot ${contra.label} i stedet for bedriftens bankkonto.`,
    `Posted against ${contra.label} instead of the company bank account.`,
  );
}

export interface SyncEhfModeOptions {
  selectedEhf: IncomingEhfDetail | null;
  canPayViaPsd2: boolean;
  syncMoreDetailsBadges: () => void;
  updatePostingPreview: () => void;
}

export function syncEhfBookingModeDom(options: SyncEhfModeOptions): void {
  const { selectedEhf: doc, canPayViaPsd2, syncMoreDetailsBadges, updatePostingPreview } = options;
  const asAp = el<HTMLSelectElement>('#book-mode').value === 'supplier_invoice';
  show(el('#book-due-date-wrap'), asAp);
  show(el('#book-kid-wrap'), asAp);
  show(el('#book-method-wrap'), !asAp);
  show(el('#book-supplier-wrap'), !asAp);
  el('#book-date-label').textContent = asAp
    ? t('Fakturadato', 'Invoice date')
    : t('Betalingsdato', 'Payment date');
  const submitBtn = el<HTMLButtonElement>('#book-submit');
  submitBtn.textContent = asAp
    ? t('Bokfør som ubetalt leverandørfaktura', 'Post as unpaid supplier invoice')
    : t('Bokfør bilag', 'Post voucher');

  const isFullyPrepaid =
    doc !== null &&
    describePrepaidInvoice({
      gross_amount: doc.gross_amount,
      prepaid_amount: doc.prepaid_amount,
      payable_amount: doc.payable_amount,
      currency: doc.currency,
      isCreditNote: doc.document_type === 'kreditnota',
    }).isFullyPrepaid;
  const showPayNow =
    asAp && doc !== null && doc.document_type !== 'kreditnota' && !isFullyPrepaid && canPayViaPsd2;
  show(el('#book-pay-now-btn'), showPayNow);
  submitBtn.classList.toggle('btn-primary', !showPayNow);
  submitBtn.classList.toggle('btn-soft', showPayNow);

  const isForeign = doc !== null && doc.currency !== 'NOK';
  const isSupportedFx = isForeign && SUPPORTED_EHF_FX_CURRENCIES.has(doc.currency.toUpperCase());
  const amountInput = el<HTMLInputElement>('#book-amount');
  const amountLabel = el('#book-amount-label');
  const currencyHint = el('#book-currency-hint');
  const fxRow = el('#book-fx-row');

  if (asAp && isSupportedFx && doc !== null) {
    show(fxRow, true);
    amountInput.required = false;
    amountLabel.textContent = t('Beløp i NOK (valgfritt)', 'Amount in NOK (optional)');
    currencyHint.textContent = t(
      `Fakturaen er i ${doc.currency}. La beløp i NOK stå tomt for å bokføre på konto 2400 i ${doc.currency} med Norges Banks midkurs, eller oppgi valutakurs manuelt.`,
      `This invoice is in ${doc.currency}. Leave the NOK amount empty to post to account 2400 in ${doc.currency} using Norges Bank's exchange rate, or enter an exchange rate manually.`,
    );
    show(currencyHint, true);
  } else if (isForeign && doc !== null) {
    show(fxRow, false);
    amountInput.required = true;
    amountLabel.textContent = t('Beløp i NOK (inkl. mva)', 'Amount in NOK (incl. VAT)');
    currencyHint.textContent = t(
      `Fakturaen er i ${doc.currency}. Skriv inn beløpet i norske kroner (NOK) slik det ble betalt fra banken.`,
      `This invoice is in ${doc.currency}. Enter the amount in Norwegian kroner (NOK) as paid from the bank.`,
    );
    show(currencyHint, true);
  } else {
    show(fxRow, false);
    amountInput.required = true;
    amountLabel.textContent = t('Beløp i NOK (inkl. mva)', 'Amount in NOK (incl. VAT)');
    show(currencyHint, false);
  }
  syncMoreDetailsBadges();
  updatePostingPreview();
}

export interface SyncMailModeOptions {
  catalogue: CompanyCatalogue | null;
  organisationForm: string | null | undefined;
  directAccountMode: boolean;
  mailAccountPicker: MottakAccountPickerController | null;
  mailTaxSelect: HTMLSelectElement;
  mailMoreDetails: HTMLDetailsElement;
  mailDetailStatus: HTMLParagraphElement;
  canPayViaPsd2: boolean;
  syncMailReverseChargeHint: () => void;
  syncMailIncomeNote: () => void;
  syncMoreDetailsBadges: () => void;
  updatePostingPreview: () => void;
}

export function syncMailBookingModeDom(options: SyncMailModeOptions): void {
  const {
    catalogue,
    organisationForm,
    directAccountMode,
    mailAccountPicker,
    mailTaxSelect,
    mailMoreDetails,
    mailDetailStatus,
    canPayViaPsd2,
    syncMailReverseChargeHint,
    syncMailIncomeNote,
    syncMoreDetailsBadges,
    updatePostingPreview,
  } = options;

  const mode = parseMailBookingMode(el<HTMLSelectElement>('#mail-book-mode').value);
  const asAp = mode === 'supplier_invoice';
  const isPrivate = mode === 'private_outlay';

  show(el('#mail-due-date-wrap'), asAp);
  show(el('#mail-invoice-number-wrap'), asAp);
  show(mailMoreDetails, asAp);
  show(el('#mail-book-method-wrap'), mode === 'paid');
  show(el('#mail-private-outlay-wrap'), isPrivate);

  if (isPrivate) {
    const role = parsePaidByRole(el<HTMLSelectElement>('#mail-book-paid-by-role').value);
    el('#mail-private-outlay-hint').textContent = privateOutlayHintText(organisationForm, role);
  }

  el('#mail-book-date-label').textContent = asAp
    ? t('Fakturadato', 'Invoice date')
    : t('Dato', 'Date');
  el('#mail-book-party-label').textContent = asAp
    ? t('Leverandør', 'Supplier')
    : t('Leverandør (valgfritt)', 'Supplier (optional)');

  const submitBtn = el<HTMLButtonElement>('#mail-book-submit');
  submitBtn.textContent = asAp
    ? t('Bokfør som ubetalt leverandørfaktura', 'Post as unpaid supplier invoice')
    : isPrivate
      ? t('Bokfør som privat utlegg', 'Post as private outlay')
      : t('Bokfør bilag', 'Post voucher');

  const showPayNow = asAp && canPayViaPsd2;
  show(el('#mail-book-pay-now-btn'), showPayNow);
  submitBtn.classList.toggle('btn-primary', !showPayNow);
  submitBtn.classList.toggle('btn-soft', showPayNow);

  if (catalogue !== null && mailAccountPicker !== null) {
    const allowIncome = mode === 'paid';
    const { clearedIncompatible } = mailAccountPicker.setAccounts(
      eligibleDirectAccounts(allCatalogueDirectAccounts(catalogue), { allowIncome }),
    );
    if (clearedIncompatible && directAccountMode) {
      narrowTaxSelect(mailTaxSelect, 'ut');
      syncMailReverseChargeHint();
      setStatus(
        mailDetailStatus,
        isPrivate
          ? t(
              'Inntektskonto kan ikke brukes på privat utlegg. Velg en kostnads- eller balansekonto.',
              'Income accounts cannot be used on a private outlay. Choose an expense or balance-sheet account.',
            )
          : t(
              'Inntektskonto kan ikke brukes på ubetalt leverandørfaktura (konto 2400). Velg en kostnads- eller balansekonto.',
              'Income accounts cannot be used on an unpaid supplier invoice (account 2400). Choose an expense or balance-sheet account.',
            ),
      );
    }
  }
  syncMailIncomeNote();
  syncMoreDetailsBadges();
  updatePostingPreview();
}

/** Populate an EHF or mail category `<select>` grouped by primary vs. other categories. */
export function populateMottakTypeSelect(
  select: HTMLSelectElement,
  catalogue: CompanyCatalogue | null,
  kind: 'faktura' | 'kreditnota',
): void {
  select.replaceChildren();
  if (catalogue === null) return;
  const wantedDirection = kind === 'kreditnota' ? 'inn' : 'ut';
  const matching = catalogue.types.filter((entry) =>
    kind === 'kreditnota'
      ? entry.direction === 'inn' && entry.reverses !== null
      : entry.direction === wantedDirection,
  );
  const ordered: CashFlowType[] =
    matching.length > 0
      ? matching
      : catalogue.types.filter((entry) => entry.direction === wantedDirection);
  const rest = catalogue.types.filter((entry) => !ordered.includes(entry));

  const addGroup = (label: string, groupTypes: CashFlowType[]): void => {
    if (groupTypes.length === 0) return;
    const group = document.createElement('optgroup');
    group.label = label;
    for (const item of groupTypes) {
      const option = document.createElement('option');
      option.value = item.code;
      option.textContent = `${translateText(item.label)} (${item.account_number})`;
      group.append(option);
    }
    select.append(group);
  };

  addGroup(
    kind === 'kreditnota'
      ? t('Kreditering / refusjon', 'Credit / refund')
      : t('Utgifter og kjøp', 'Expenses and purchases'),
    ordered,
  );
  addGroup(t('Andre kategorier', 'Other categories'), rest);
}

/** Narrow and default the VAT `<select>` when a direct NS 4102 account is selected. */
export function applyMottakDirectAccountTax(options: {
  catalogue: CompanyCatalogue | null;
  taxSelect: HTMLSelectElement;
  account: CatalogueAccount | null;
  userPicked: boolean;
  isCreditNote: boolean;
  preserveTax?: boolean;
}): void {
  const { catalogue, taxSelect, account, userPicked, isCreditNote, preserveTax } = options;
  if (catalogue === null) return;
  if (account === null) {
    narrowTaxSelect(taxSelect, 'ut');
    return;
  }
  const side = booksAsForDirectAccount(account);
  const prevValue = taxSelect.value;
  narrowTaxSelect(taxSelect, side);
  const currentOption = [...taxSelect.options].find((o) => o.value === prevValue);
  const prevStillValid = currentOption !== undefined && !currentOption.hidden;
  if ((!preserveTax && (!userPicked || !prevStillValid)) || !prevStillValid) {
    taxSelect.value = defaultTaxCodeForDirectAccount(account, catalogue, { isCreditNote });
  }
}

/** Toggle EHF and mail booking fields between category select and direct account picker. */
export function syncMottakDirectAccountModeDom(options: {
  directAccountMode: boolean;
  ehfTypeLabel: HTMLLabelElement;
  ehfAccountModeBtn: HTMLButtonElement;
  ehfTypeSelect: HTMLSelectElement;
  ehfAccountWrap: HTMLDivElement;
  mailTypeLabel: HTMLLabelElement;
  mailAccountModeBtn: HTMLButtonElement;
  mailTypeSelect: HTMLSelectElement;
  mailAccountWrap: HTMLDivElement;
  ehfAccountPicker: MottakAccountPickerController | null;
  mailAccountPicker: MottakAccountPickerController | null;
}): void {
  const {
    directAccountMode,
    ehfTypeLabel,
    ehfAccountModeBtn,
    ehfTypeSelect,
    ehfAccountWrap,
    mailTypeLabel,
    mailAccountModeBtn,
    mailTypeSelect,
    mailAccountWrap,
    ehfAccountPicker,
    mailAccountPicker,
  } = options;
  const toggleLabel = directAccountMode
    ? t('Bruk kategori', 'Use category')
    : t('Velg konto direkte', 'Choose account directly');
  const fieldLabel = directAccountMode
    ? t('Kontonummer', 'Account number')
    : t('Hva gjaldt fakturaen?', 'What was the invoice for?');

  ehfTypeLabel.textContent = fieldLabel;
  ehfTypeLabel.htmlFor = directAccountMode ? 'book-account-input' : 'book-type';
  ehfAccountModeBtn.textContent = toggleLabel;
  show(ehfTypeSelect, !directAccountMode);
  ehfTypeSelect.required = !directAccountMode;
  show(ehfAccountWrap, directAccountMode);

  mailTypeLabel.textContent = fieldLabel;
  mailTypeLabel.htmlFor = directAccountMode ? 'mail-book-account-input' : 'mail-book-type';
  mailAccountModeBtn.textContent = toggleLabel;
  show(mailTypeSelect, !directAccountMode);
  mailTypeSelect.required = !directAccountMode;
  show(mailAccountWrap, directAccountMode);

  if (!directAccountMode) {
    ehfAccountPicker?.close();
    mailAccountPicker?.close();
  }
}

/** Update the collapsed «Flere detaljer» / «Betalingsdetaljer» summary badges. */
export function syncMottakMoreDetailsBadgesDom(
  ehfMoreBadge: HTMLSpanElement,
  mailMoreBadge: HTMLSpanElement,
): void {
  const ehfKid = el<HTMLInputElement>('#book-kid').value.trim();
  const ehfAsAp = el<HTMLSelectElement>('#book-mode').value === 'supplier_invoice';
  ehfMoreBadge.textContent = ehfAsAp && ehfKid ? t('KID utfylt', 'KID filled') : '';
  show(ehfMoreBadge, Boolean(ehfMoreBadge.textContent));

  const mailKid = el<HTMLInputElement>('#mail-book-kid').value.trim();
  const mailBank = el<HTMLInputElement>('#mail-book-bank-account').value.trim();
  mailMoreBadge.textContent = mailKid || mailBank ? t('Utfylt', 'Filled') : '';
  show(mailMoreBadge, Boolean(mailMoreBadge.textContent));
}
