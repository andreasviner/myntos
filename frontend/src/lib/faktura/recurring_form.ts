/**
 * 3-part collapsible recurring invoice setup form (accordion, no wizard tabs):
 *   1. Plan og utsending (name, interval, dates, 2-mode delivery)
 *   2. Kunder (delegated to `recurring_customers.ts`)
 *   3. Fakturaoppsett (Fritekst, Avansert incl. payment terms, line editor & totals)
 */
import type {
  InvoiceLanguage,
  PdfStyle,
  RecurringAutomationMode,
  RecurringDeliveryChannel,
  RecurringInterval,
  RecurringInvoice,
  RecurringPreviewPayload,
} from '../api';
import {
  bankAccountDisplayName,
  bankAccountKindOf,
  formatAccountReference,
  invoiceEligibleBankAccounts,
} from '../bank_account_kinds';
import { el, setStatus, show } from '../dom';
import { formatDecimalInput, formatPriceInput, todayIso } from '../format';
import { t } from '../i18n';
import { normalizeNorwegianDecimal } from '../number_parse';
import { normalizePdfStyle, pdfStyleLabel } from '../pdfstyle';
import { productToInvoiceLine } from '../produkter';
import { focusLineField, value } from './dom';
import { localizedIntervalLabel, localizedLanguageLabel } from './labels';
import {
  clearRecurringAiState,
  notifyRecurringCustomersUpdated,
} from './recurring_ai';
import {
  bindRecurringCustomersEvents,
  commitPendingDropdownCustomer,
  getSelectedRecurringCustomers,
  populateRecurringParties,
  resetSelectedRecurringCustomers,
  setRecurringEmailVisible,
  setSelectedRecurringCustomers,
} from './recurring_customers';
import { channelUsesEmail, insertPlaceholderToken } from './recurring_helpers';
import {
  addRecurringLineRow,
  getTargetRecurringLineDesc,
  readRecurringLines,
  recalculateRecurringTotals,
  resetFocusedRecurringLineDesc,
} from './recurring_lines';
import { clearRecurringPreview } from './recurring_preview';
import {
  companyRecurringDefaultChannel,
  isRecurringSetupReady,
  openRecurringSettingsSection,
} from './recurring_settings';
import type { FakturaContext } from './state';

export { populateRecurringParties };

export interface BuiltRecurringCustomerPayload {
  label: string;
  payload: RecurringPreviewPayload & {
    title: string;
    interval: RecurringInterval;
  };
}

export type RecurringSetupPart = 1 | 2 | 3;

export type BuiltRecurringPayloadsResult =
  | { ok: false; part: RecurringSetupPart; message: string; focus?: () => void }
  | { ok: true; items: BuiltRecurringCustomerPayload[] };

function recurringInput<T extends HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(
  ctx: FakturaContext,
  name: string,
): T | null {
  return ctx.dom.recurringForm.querySelector<T>(`[name="${name}"]`);
}

function selectedAutomationMode(ctx: FakturaContext): RecurringAutomationMode {
  const checked = ctx.dom.recurringForm.querySelector<HTMLInputElement>(
    'input[name="automation_mode"]:checked',
  );
  return checked?.value === 'auto_send' ? 'auto_send' : 'auto_utkast';
}

function selectedDeliveryChannel(ctx: FakturaContext): RecurringDeliveryChannel {
  const val = value(ctx.dom.recurringForm, 'delivery_channel');
  if (val === 'ehf' || val === 'epost' || val === 'ehf_og_epost' || val === 'ingen') return val;
  return 'auto';
}

function selectedRecurringPdfStyle(ctx: FakturaContext): PdfStyle {
  const checked = ctx.dom.recurringForm.querySelector<HTMLInputElement>(
    'input[name="recurring_pdf_style"]:checked',
  );
  return normalizePdfStyle(checked?.value);
}

export function setRecurringPdfStyle(ctx: FakturaContext, style: PdfStyle): void {
  const normalized = normalizePdfStyle(style);
  for (const radio of ctx.dom.recurringForm.querySelectorAll<HTMLInputElement>(
    'input[name="recurring_pdf_style"]',
  )) {
    radio.checked = radio.value === normalized;
  }
}

function recurringBankAccountForDefault(ctx: FakturaContext) {
  const eligible = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  if (eligible.length === 0) return undefined;
  const chosenId = value(ctx.dom.recurringForm, 'bank_account_id');
  if (chosenId !== '') {
    const found = eligible.find((k) => String(k.id) === chosenId);
    if (found) return found;
  }
  return eligible.find((k) => k.is_primary) ?? eligible[0];
}

// --- Sammenleggbare deler (kun aktiv del åpen) -----------------------------------

const RECURRING_PART_SELECTORS: readonly [RecurringSetupPart, string][] = [
  [1, '#recurring-part-1'],
  [2, '#recurring-part-2'],
  [3, '#recurring-part-3'],
];

export function openRecurringPart(part: RecurringSetupPart): void {
  for (const [idx, selector] of RECURRING_PART_SELECTORS) {
    const details = document.querySelector<HTMLDetailsElement>(selector);
    if (details) details.open = idx === part;
  }
}

export function closeAllRecurringParts(): void {
  for (const [, selector] of RECURRING_PART_SELECTORS) {
    const details = document.querySelector<HTMLDetailsElement>(selector);
    if (details) details.open = false;
  }
}

export function updateRecurringPart1Summary(ctx: FakturaContext): void {
  const summaryEl = document.querySelector<HTMLElement>('#recurring-part-1-summary');
  const partEl = document.querySelector<HTMLDetailsElement>('#recurring-part-1');
  if (!summaryEl) return;

  const title = value(ctx.dom.recurringForm, 'title').trim();
  const interval = (value(ctx.dom.recurringForm, 'interval') || 'maanedlig') as RecurringInterval;
  const intervalText = localizedIntervalLabel(interval);
  const modeText =
    selectedAutomationMode(ctx) === 'auto_send'
      ? t('Send automatisk', 'Send automatically')
      : t('Godkjenn først', 'Approve first');
  const nextDate = value(ctx.dom.recurringForm, 'next_issue_date');

  summaryEl.textContent = title
    ? `${title} · ${intervalText} · ${modeText}`
    : `${intervalText} · ${modeText}`;

  if (partEl) {
    if (title !== '' && nextDate !== '') {
      partEl.dataset.done = 'true';
    } else {
      delete partEl.dataset.done;
    }
  }
}

// --- Åpne / lukke skjemaet øverst ------------------------------------------------

export function openNewRecurringForm(ctx: FakturaContext): void {
  if (!ctx.state.mayWrite) return;
  if (!isRecurringSetupReady(ctx.state.company)) {
    openRecurringSettingsSection(ctx, { focusEmail: true });
    return;
  }
  clearRecurringPreview();
  resetRecurringForm(ctx);
  const fillCard = document.querySelector<HTMLDetailsElement>('#recurring-fill-card');
  if (fillCard) {
    show(fillCard, ctx.state.kiOffered);
    fillCard.open = true;
  }
  show(el('#recurring-form-card'), true);
  el('#recurring-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  if (ctx.state.kiOffered) {
    document.querySelector<HTMLTextAreaElement>('#recurring-fill-text')?.focus();
  } else {
    recurringInput<HTMLInputElement>(ctx, 'title')?.focus();
  }
}

export function closeRecurringForm(ctx: FakturaContext): void {
  resetRecurringForm(ctx);
  show(el('#recurring-form-card'), false);
}

// --- Bankkontoer, automatisering og disclosures ----------------------------------

export function populateRecurringBankAccounts(ctx: FakturaContext): void {
  const wrap = document.querySelector<HTMLElement>('#recurring-bank-wrap');
  const select = document.querySelector<HTMLSelectElement>('#recurring-bank-account');
  if (wrap === null || select === null) return;
  const accounts = invoiceEligibleBankAccounts(ctx.state.company.bank_accounts);
  show(wrap, accounts.length > 1);
  const previous = select.value;
  select.replaceChildren();
  const defaultOpt = document.createElement('option');
  defaultOpt.value = '';
  defaultOpt.textContent = t('Selskapets hovedkonto', 'Company primary account');
  select.append(defaultOpt);
  for (const konto of accounts) {
    const opt = document.createElement('option');
    opt.value = String(konto.id);
    const ref = formatAccountReference(konto.account, bankAccountKindOf(konto));
    const displayName = bankAccountDisplayName(konto);
    opt.textContent = displayName === null ? ref : `${ref} · ${displayName}`;
    select.append(opt);
  }
  if (previous && accounts.some((k) => String(k.id) === previous)) {
    select.value = previous;
  }
}

export function syncRecurringAutomationUI(ctx: FakturaContext): void {
  const mode = selectedAutomationMode(ctx);
  const channel = selectedDeliveryChannel(ctx);
  const isAutoSend = mode === 'auto_send';
  const usesEmail = isAutoSend && channelUsesEmail(channel);

  show(el('#recurring-auto-send-panel'), isAutoSend);
  show(el('#recurring-email-settings-strip'), usesEmail);
  show(el('#recurring-email-custom-details'), usesEmail);
  setRecurringEmailVisible(ctx, usesEmail);

  const companyEmail = (ctx.state.company?.email ?? '').trim();
  const companyBcc = (ctx.state.company?.invoice_bcc_email ?? '').trim();
  const customBcc = value(ctx.dom.recurringForm, 'bcc_email').trim();
  const effectiveBcc = customBcc || companyBcc;

  const summaryNode = document.querySelector<HTMLElement>('#recurring-email-settings-summary');
  if (summaryNode !== null) {
    const replyLabel = companyEmail
      ? t(`Svar til: ${companyEmail}`, `Reply-To: ${companyEmail}`)
      : t('Svar til: Ikke satt', 'Reply-To: Not set');
    const bccLabel = effectiveBcc
      ? t(`Blindkopi: ${effectiveBcc}`, `Blind copy: ${effectiveBcc}`)
      : t('Ingen blindkopi', 'No blind copy');
    summaryNode.textContent = `${replyLabel} · ${bccLabel}`;
  }

  const bccInput = recurringInput<HTMLInputElement>(ctx, 'bcc_email');
  if (bccInput !== null) {
    bccInput.placeholder = companyBcc
      ? t(
          `Standard fra Innstillinger (${companyBcc})`,
          `Default from Settings (${companyBcc})`,
        )
      : t('La stå tomt for ingen blindkopi', 'Leave blank for no blind copy');
  }

  const subject = value(ctx.dom.recurringForm, 'email_subject').trim();
  const message = value(ctx.dom.recurringForm, 'email_message').trim();
  const includeLink =
    recurringInput<HTMLInputElement>(ctx, 'include_share_link')?.checked ?? true;
  const parts: string[] = [];
  if (subject) parts.push(t('Eget emne', 'Custom subject'));
  if (message) parts.push(t('Egen melding', 'Custom message'));
  if (customBcc) parts.push(t('Egen blindkopi', 'Custom blind copy'));
  if (!includeLink) parts.push(t('Uten kundelenke', 'Without share link'));
  el('#recurring-email-custom-summary').textContent =
    parts.length > 0 ? parts.join(' · ') : t('Standardmelding', 'Default message');
  updateRecurringPart1Summary(ctx);
}

export function syncRecurringDiscountUI(ctx: FakturaContext): void {
  const mode = value(ctx.dom.recurringForm, 'document_discount_mode');
  const wrap = el('#recurring-discount-value-wrap');
  const label = el('#recurring-discount-value-label');
  const currency = value(ctx.dom.recurringForm, 'currency_code') || 'NOK';
  show(wrap, mode !== 'none');
  if (mode === 'percent') {
    label.textContent = t('Rabatt (%)', 'Discount (%)');
  } else if (mode === 'amount') {
    label.textContent = t(`Rabatt eks. mva (${currency})`, `Discount excl. VAT (${currency})`);
  }
}

export function updateRecurringDisclosuresSummary(ctx: FakturaContext): void {
  const noteVal = value(ctx.dom.recurringForm, 'note').trim();
  el('#recurring-note-summary').textContent =
    noteVal === ''
      ? t('Valgfritt', 'Optional')
      : noteVal.length > 48
        ? `${noteVal.slice(0, 48)}…`
        : noteVal;

  const chipsEl = el('#recurring-advanced-chips');
  chipsEl.replaceChildren();
  const chips: string[] = [];

  const defaultDays = ctx.state.catalogue?.default_payment_term_days ?? 14;
  const termDays = Number(value(ctx.dom.recurringForm, 'payment_terms_days') || defaultDays);
  if (Number.isFinite(termDays) && termDays !== defaultDays) {
    chips.push(t(`${termDays} dager`, `${termDays} days`));
  }

  const currency = value(ctx.dom.recurringForm, 'currency_code') || 'NOK';
  if (currency !== 'NOK') chips.push(currency);

  const lang = value(ctx.dom.recurringForm, 'language') || 'nb';
  if (lang !== 'nb') chips.push(localizedLanguageLabel(lang as InvoiceLanguage));

  const discMode = value(ctx.dom.recurringForm, 'document_discount_mode');
  const discVal = value(ctx.dom.recurringForm, 'document_discount_value').trim();
  if (discMode === 'percent' && discVal) chips.push(`-${discVal} %`);
  if (discMode === 'amount' && discVal) chips.push(`-${discVal} ${currency}`);

  const reverseCharge =
    recurringInput<HTMLInputElement>(ctx, 'reverse_charge')?.checked ?? false;
  if (reverseCharge) chips.push(t('Omvendt avgiftsplikt', 'Reverse charge'));

  const kidOn =
    recurringInput<HTMLInputElement>(ctx, 'payment_reference_auto')?.checked ?? false;
  if (kidOn) chips.push('KID');

  const style = selectedRecurringPdfStyle(ctx);
  const companyDefault = normalizePdfStyle(ctx.state.company?.invoice_pdf_style);
  if (style !== companyDefault) chips.push(pdfStyleLabel(style));

  for (const label of chips) {
    const span = document.createElement('span');
    span.className = 'adv-chip';
    span.textContent = label;
    chipsEl.append(span);
  }
  show(chipsEl, chips.length > 0);
  el('#recurring-advanced-defaults').textContent = `${currency} · ${pdfStyleLabel(style)}`;
}

// --- Reset, redigering og multi-kunde payload-bygging ----------------------------

export function resetRecurringForm(ctx: FakturaContext): void {
  ctx.state.editingRecurringId = null;
  clearRecurringAiState(ctx);
  resetFocusedRecurringLineDesc();
  ctx.dom.recurringForm.reset();
  el('#recurring-form-title').textContent = t('Ny fast faktura', 'New recurring invoice');
  ctx.dom.recurringSubmitBtn.textContent = t('Lagre direkte', 'Save directly');

  const nextInput = recurringInput<HTMLInputElement>(ctx, 'next_issue_date');
  if (nextInput) nextInput.value = todayIso();
  const termsInput = recurringInput<HTMLInputElement>(ctx, 'payment_terms_days');
  if (termsInput) termsInput.value = String(ctx.state.catalogue.default_payment_term_days);

  const modeApprove = ctx.dom.recurringForm.querySelector<HTMLInputElement>(
    'input[name="automation_mode"][value="auto_utkast"]',
  );
  if (modeApprove) modeApprove.checked = true;
  const channelSelect = recurringInput<HTMLSelectElement>(ctx, 'delivery_channel');
  if (channelSelect) channelSelect.value = companyRecurringDefaultChannel(ctx.state.company);
  const shareCheck = recurringInput<HTMLInputElement>(ctx, 'include_share_link');
  if (shareCheck) shareCheck.checked = true;

  const primaryAccount = recurringBankAccountForDefault(ctx);
  const kidCheck = recurringInput<HTMLInputElement>(ctx, 'payment_reference_auto');
  if (kidCheck) kidCheck.checked = Boolean(primaryAccount?.ocr_enabled);

  setRecurringPdfStyle(ctx, normalizePdfStyle(ctx.state.company?.invoice_pdf_style));

  el<HTMLDetailsElement>('#recurring-note-details').open = false;
  el<HTMLDetailsElement>('#recurring-advanced-details').open = false;
  el<HTMLDetailsElement>('#recurring-email-custom-details').open = false;
  if (ctx.state.kiOffered) {
    closeAllRecurringParts();
  } else {
    openRecurringPart(1);
  }

  resetSelectedRecurringCustomers(ctx);
  ctx.dom.recurringLinesBody.replaceChildren();
  addRecurringLineRow(ctx);
  ctx.widgets.syncRecurringSpellcheck();
  syncRecurringAutomationUI(ctx);
  syncRecurringDiscountUI(ctx);
  updateRecurringDisclosuresSummary(ctx);
  recalculateRecurringTotals(ctx);
  setStatus(ctx.dom.recurringFormStatus, '');
}

export function startEditRecurring(ctx: FakturaContext, tpl: RecurringInvoice): void {
  clearRecurringPreview();
  clearRecurringAiState(ctx);
  const fillCard = document.querySelector<HTMLDetailsElement>('#recurring-fill-card');
  if (fillCard) {
    fillCard.open = false;
    show(fillCard, false);
  }
  show(el('#recurring-form-card'), ctx.state.mayWrite);
  ctx.state.editingRecurringId = tpl.id;
  resetFocusedRecurringLineDesc();
  el('#recurring-form-title').textContent = t(
    `Rediger fast faktura: ${tpl.title}`,
    `Edit recurring invoice: ${tpl.title}`,
  );
  ctx.dom.recurringSubmitBtn.textContent = t('Lagre endringer', 'Save changes');

  const setRec = (name: string, val: string): void => {
    const node = recurringInput(ctx, name);
    if (node) node.value = val;
  };
  setRec('title', tpl.title);
  setRec('interval', tpl.interval);
  setRec('next_issue_date', tpl.next_issue_date);
  setRec('end_date', tpl.end_date ?? '');
  setRec('payment_terms_days', String(tpl.payment_terms_days));
  setRec('language', tpl.language);
  setRec('currency_code', tpl.currency_code ?? 'NOK');
  setRec('bank_account_id', tpl.bank_account_id ? String(tpl.bank_account_id) : '');
  setRec('delivery_place', tpl.delivery_place ?? '');
  setRec('buyer_reference', tpl.buyer_reference ?? '');
  setRec('order_reference', tpl.order_reference ?? '');
  setRec('project_reference', tpl.project_reference ?? '');
  setRec('note', tpl.note ?? '');
  setRec('delivery_channel', tpl.delivery_channel);
  setRec('bcc_email', tpl.bcc_email ?? '');
  setRec('email_subject', tpl.email_subject ?? '');
  setRec('email_message', tpl.email_message ?? '');

  const uiMode: RecurringAutomationMode =
    tpl.automation_mode === 'auto_send' ? 'auto_send' : 'auto_utkast';
  const modeRadio = ctx.dom.recurringForm.querySelector<HTMLInputElement>(
    `input[name="automation_mode"][value="${uiMode}"]`,
  );
  if (modeRadio) modeRadio.checked = true;

  const shareCheck = recurringInput<HTMLInputElement>(ctx, 'include_share_link');
  if (shareCheck) shareCheck.checked = tpl.include_share_link;

  const bizCheck = recurringInput<HTMLInputElement>(ctx, 'buyer_is_business');
  if (bizCheck) bizCheck.checked = tpl.buyer_is_business ?? true;

  const rcCheck = recurringInput<HTMLInputElement>(ctx, 'reverse_charge');
  if (rcCheck) rcCheck.checked = tpl.reverse_charge ?? false;

  const kidCheck = recurringInput<HTMLInputElement>(ctx, 'payment_reference_auto');
  if (kidCheck) {
    const account = recurringBankAccountForDefault(ctx);
    kidCheck.checked = tpl.payment_reference_auto ?? Boolean(account?.ocr_enabled);
  }

  const discPct = Number(tpl.document_discount_percent || '0');
  const discAmt = Number(tpl.document_discount_amount || '0');
  if (discPct > 0) {
    setRec('document_discount_mode', 'percent');
    setRec('document_discount_value', formatDecimalInput(tpl.document_discount_percent));
  } else if (discAmt > 0) {
    setRec('document_discount_mode', 'amount');
    setRec('document_discount_value', formatPriceInput(tpl.document_discount_amount));
  } else {
    setRec('document_discount_mode', 'none');
    setRec('document_discount_value', '');
  }

  setRecurringPdfStyle(
    ctx,
    normalizePdfStyle(tpl.pdf_style ?? ctx.state.company?.invoice_pdf_style),
  );
  ctx.widgets.syncRecurringSpellcheck();

  const partyObj = ctx.state.parties.find((p) => p.id === tpl.party_id);
  setSelectedRecurringCustomers(ctx, [
    {
      partyId: tpl.party_id,
      name: partyObj?.name ?? tpl.party_name,
      orgnr: partyObj?.orgnr ?? tpl.party_orgnr ?? null,
      recipientEmail: tpl.recipient_email ?? '',
    },
  ]);

  ctx.dom.recurringLinesBody.replaceChildren();
  for (const line of tpl.lines) addRecurringLineRow(ctx, line);
  if (tpl.lines.length === 0) addRecurringLineRow(ctx);

  el<HTMLDetailsElement>('#recurring-note-details').open = false;
  el<HTMLDetailsElement>('#recurring-advanced-details').open = false;
  el<HTMLDetailsElement>('#recurring-email-custom-details').open = false;
  if (ctx.state.kiOffered) {
    closeAllRecurringParts();
  } else {
    openRecurringPart(1);
  }

  syncRecurringAutomationUI(ctx);
  syncRecurringDiscountUI(ctx);
  updateRecurringDisclosuresSummary(ctx);
  recalculateRecurringTotals(ctx);
  setStatus(ctx.dom.recurringFormStatus, '');
  el('#recurring-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

export function buildRecurringPayloads(
  ctx: FakturaContext,
  options: { forPreview: boolean },
): BuiltRecurringPayloadsResult {
  const title = value(ctx.dom.recurringForm, 'title').trim();
  if (!options.forPreview && !title) {
    return {
      ok: false,
      part: 1,
      message: t('Skriv inn et navn på oppsettet.', 'Enter a name for the setup.'),
      focus: () => recurringInput(ctx, 'title')?.focus(),
    };
  }
  const nextDate = value(ctx.dom.recurringForm, 'next_issue_date');
  if (!nextDate) {
    return {
      ok: false,
      part: 1,
      message: t('Velg neste fakturadato.', 'Choose the next invoice date.'),
      focus: () => recurringInput(ctx, 'next_issue_date')?.focus(),
    };
  }
  const endDate = value(ctx.dom.recurringForm, 'end_date');
  if (endDate && endDate < nextDate) {
    return {
      ok: false,
      part: 1,
      message: t(
        'Sluttdato kan ikke være tidligere enn neste fakturadato.',
        'End date cannot be earlier than the next invoice date.',
      ),
      focus: () => recurringInput(ctx, 'end_date')?.focus(),
    };
  }

  commitPendingDropdownCustomer(ctx);
  const customers = getSelectedRecurringCustomers();
  if (customers.length === 0) {
    return {
      ok: false,
      part: 2,
      message: t(
        'Legg til minst en kunde under del 2.',
        'Add at least one customer in part 2.',
      ),
      focus: () => ctx.dom.recurringPartySelect.focus(),
    };
  }

  const parsedLines = readRecurringLines(ctx);
  if (!parsedLines.ok) {
    return {
      ok: false,
      part: 3,
      message: parsedLines.error.message,
      focus: () =>
        focusLineField(
          ctx.dom.recurringLinesBody,
          'tr',
          parsedLines.error.index,
          parsedLines.error.field,
        ),
    };
  }
  if (parsedLines.lines.length === 0) {
    return {
      ok: false,
      part: 3,
      message: t('Legg til minst en fakturalinje.', 'Add at least one invoice line.'),
      focus: () => getTargetRecurringLineDesc(ctx)?.focus(),
    };
  }

  const discMode = value(ctx.dom.recurringForm, 'document_discount_mode');
  const rawDiscVal = normalizeNorwegianDecimal(
    value(ctx.dom.recurringForm, 'document_discount_value'),
    { decimals: discMode === 'percent' ? 4 : 2, allowThousandsDot: discMode !== 'percent' },
  );
  let discountPercent = '0';
  let discountAmount = '0.00';
  if (discMode === 'percent' && rawDiscVal !== '') discountPercent = rawDiscVal;
  else if (discMode === 'amount' && rawDiscVal !== '') discountAmount = rawDiscVal;

  const bankIdRaw = value(ctx.dom.recurringForm, 'bank_account_id');
  const singleCustomer = customers.length === 1;
  const bizCheckbox = recurringInput<HTMLInputElement>(ctx, 'buyer_is_business')?.checked ?? true;

  const sharedBase = {
    title: title || t('Forhåndsvisning av fast faktura', 'Recurring invoice preview'),
    interval: (value(ctx.dom.recurringForm, 'interval') || 'maanedlig') as RecurringInterval,
    next_issue_date: nextDate,
    end_date: endDate || null,
    payment_terms_days: Number(value(ctx.dom.recurringForm, 'payment_terms_days') || 14),
    language: (value(ctx.dom.recurringForm, 'language') || 'nb') as InvoiceLanguage,
    pdf_style: selectedRecurringPdfStyle(ctx),
    currency_code: value(ctx.dom.recurringForm, 'currency_code') || 'NOK',
    bank_account_id: bankIdRaw ? Number(bankIdRaw) : null,
    payment_reference_auto:
      recurringInput<HTMLInputElement>(ctx, 'payment_reference_auto')?.checked ?? false,
    reverse_charge: recurringInput<HTMLInputElement>(ctx, 'reverse_charge')?.checked ?? false,
    delivery_place: value(ctx.dom.recurringForm, 'delivery_place').trim() || null,
    buyer_reference: value(ctx.dom.recurringForm, 'buyer_reference').trim() || null,
    order_reference: value(ctx.dom.recurringForm, 'order_reference').trim() || null,
    project_reference: value(ctx.dom.recurringForm, 'project_reference').trim() || null,
    note: value(ctx.dom.recurringForm, 'note').trim() || null,
    document_discount_percent: discountPercent,
    document_discount_amount: discountAmount,
    lines: parsedLines.lines,
    automation_mode: selectedAutomationMode(ctx),
    delivery_channel: selectedDeliveryChannel(ctx),
    bcc_email: value(ctx.dom.recurringForm, 'bcc_email').trim() || null,
    email_subject: value(ctx.dom.recurringForm, 'email_subject').trim() || null,
    email_message: value(ctx.dom.recurringForm, 'email_message').trim() || null,
    include_share_link:
      recurringInput<HTMLInputElement>(ctx, 'include_share_link')?.checked ?? true,
  };

  const items: BuiltRecurringCustomerPayload[] = customers.map((customer) => ({
    label: customer.orgnr ? `${customer.name} (${customer.orgnr})` : customer.name,
    payload: {
      ...sharedBase,
      party_id: customer.partyId,
      buyer_is_business: singleCustomer ? bizCheckbox : customer.orgnr !== null,
      recipient_email: customer.recipientEmail.trim() || null,
    },
  }));

  return { ok: true, items };
}

export function bindRecurringFormEvents(ctx: FakturaContext): void {
  const partNodes = RECURRING_PART_SELECTORS.map(([idx, selector]) => ({
    idx,
    node: document.querySelector<HTMLDetailsElement>(selector),
  })).filter((entry): entry is { idx: RecurringSetupPart; node: HTMLDetailsElement } => entry.node !== null);

  for (const { idx, node } of partNodes) {
    node.addEventListener('toggle', () => {
      if (!node.open) return;
      if (idx === 3) commitPendingDropdownCustomer(ctx);
      for (const other of partNodes) {
        if (other.node !== node && other.node.open) other.node.open = false;
      }
    });
  }

  document.querySelector('#recurring-goto-part-2')?.addEventListener('click', () => {
    openRecurringPart(2);
    const part2 = document.querySelector<HTMLDetailsElement>('#recurring-part-2');
    part2?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    if (ctx.state.parties.length > 0) {
      ctx.dom.recurringPartySelect.focus();
    } else {
      document.querySelector<HTMLButtonElement>('#recurring-new-customer-toggle')?.focus();
    }
  });

  document.querySelector('#recurring-goto-part-3')?.addEventListener('click', () => {
    commitPendingDropdownCustomer(ctx);
    openRecurringPart(3);
    const part3 = document.querySelector<HTMLDetailsElement>('#recurring-part-3');
    part3?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    const firstDesc = getTargetRecurringLineDesc(ctx);
    if (firstDesc && firstDesc.value.trim() === '') firstDesc.focus();
  });

  bindRecurringCustomersEvents(ctx, () => {
    const customers = getSelectedRecurringCustomers();
    if (customers.length === 1 && ctx.state.editingRecurringId === null) {
      const bizInput = recurringInput<HTMLInputElement>(ctx, 'buyer_is_business');
      if (bizInput) bizInput.checked = customers[0].orgnr !== null;
    }
    notifyRecurringCustomersUpdated(ctx);
  });

  el('#recurring-add-line').addEventListener('click', () => addRecurringLineRow(ctx));
  ctx.dom.recurringCancelBtn.addEventListener('click', () => closeRecurringForm(ctx));
  el('#recurring-cancel-bottom').addEventListener('click', () => closeRecurringForm(ctx));

  recurringInput<HTMLInputElement>(ctx, 'title')?.addEventListener('input', () =>
    updateRecurringPart1Summary(ctx),
  );
  recurringInput<HTMLSelectElement>(ctx, 'interval')?.addEventListener('change', () =>
    updateRecurringPart1Summary(ctx),
  );
  recurringInput<HTMLInputElement>(ctx, 'next_issue_date')?.addEventListener('change', () =>
    updateRecurringPart1Summary(ctx),
  );
  recurringInput<HTMLInputElement>(ctx, 'end_date')?.addEventListener('change', () =>
    updateRecurringPart1Summary(ctx),
  );

  for (const radio of ctx.dom.recurringForm.querySelectorAll<HTMLInputElement>(
    'input[name="automation_mode"]',
  )) {
    radio.addEventListener('change', () => syncRecurringAutomationUI(ctx));
  }

  recurringInput<HTMLSelectElement>(ctx, 'delivery_channel')?.addEventListener('change', () =>
    syncRecurringAutomationUI(ctx),
  );
  recurringInput<HTMLInputElement>(ctx, 'bcc_email')?.addEventListener('input', () =>
    syncRecurringAutomationUI(ctx),
  );
  document.querySelector<HTMLButtonElement>('#recurring-open-email-settings')?.addEventListener(
    'click',
    () => openRecurringSettingsSection(ctx),
  );
  recurringInput<HTMLInputElement>(ctx, 'email_subject')?.addEventListener('input', () =>
    syncRecurringAutomationUI(ctx),
  );
  recurringInput<HTMLTextAreaElement>(ctx, 'email_message')?.addEventListener('input', () =>
    syncRecurringAutomationUI(ctx),
  );
  recurringInput<HTMLInputElement>(ctx, 'include_share_link')?.addEventListener('change', () =>
    syncRecurringAutomationUI(ctx),
  );

  recurringInput<HTMLInputElement>(ctx, 'payment_terms_days')?.addEventListener('input', () =>
    updateRecurringDisclosuresSummary(ctx),
  );
  recurringInput<HTMLTextAreaElement>(ctx, 'note')?.addEventListener('input', () =>
    updateRecurringDisclosuresSummary(ctx),
  );
  recurringInput<HTMLSelectElement>(ctx, 'currency_code')?.addEventListener('change', () => {
    syncRecurringDiscountUI(ctx);
    updateRecurringDisclosuresSummary(ctx);
    recalculateRecurringTotals(ctx);
  });
  recurringInput<HTMLSelectElement>(ctx, 'language')?.addEventListener('change', () => {
    ctx.widgets.syncRecurringSpellcheck();
    updateRecurringDisclosuresSummary(ctx);
  });
  recurringInput<HTMLSelectElement>(ctx, 'document_discount_mode')?.addEventListener('change', () => {
    syncRecurringDiscountUI(ctx);
    updateRecurringDisclosuresSummary(ctx);
    recalculateRecurringTotals(ctx);
  });
  recurringInput<HTMLInputElement>(ctx, 'document_discount_value')?.addEventListener('input', () => {
    updateRecurringDisclosuresSummary(ctx);
    recalculateRecurringTotals(ctx);
  });
  recurringInput<HTMLInputElement>(ctx, 'reverse_charge')?.addEventListener('change', () => {
    updateRecurringDisclosuresSummary(ctx);
    recalculateRecurringTotals(ctx);
  });
  recurringInput<HTMLInputElement>(ctx, 'payment_reference_auto')?.addEventListener('change', () =>
    updateRecurringDisclosuresSummary(ctx),
  );
  for (const radio of ctx.dom.recurringForm.querySelectorAll<HTMLInputElement>(
    'input[name="recurring_pdf_style"]',
  )) {
    radio.addEventListener('change', () => updateRecurringDisclosuresSummary(ctx));
  }

  for (const chip of ctx.dom.recurringForm.querySelectorAll<HTMLButtonElement>('.rec-token-chip')) {
    chip.addEventListener('click', () => {
      const token = (chip.textContent ?? '').trim();
      if (!token) return;
      const targetKind = chip.dataset.recTarget;
      let field: HTMLInputElement | HTMLTextAreaElement | null = null;
      if (targetKind === 'note') {
        field = recurringInput<HTMLTextAreaElement>(ctx, 'note');
      } else if (targetKind === 'email_message') {
        field = recurringInput<HTMLTextAreaElement>(ctx, 'email_message');
      } else if (targetKind === 'line') {
        field = getTargetRecurringLineDesc(ctx);
      }
      if (field === null) return;
      const updated = insertPlaceholderToken(
        field.value,
        field.selectionStart,
        field.selectionEnd,
        token,
      );
      field.value = updated.value;
      field.focus();
      field.setSelectionRange(updated.cursor, updated.cursor);
      if (targetKind === 'note') updateRecurringDisclosuresSummary(ctx);
      if (targetKind === 'email_message') syncRecurringAutomationUI(ctx);
      if (targetKind === 'line') recalculateRecurringTotals(ctx);
    });
  }

  ctx.dom.recurringProductPicker.addEventListener('change', () => {
    const id = Number(ctx.dom.recurringProductPicker.value);
    ctx.dom.recurringProductPicker.value = '';
    const product = ctx.state.activeProducts.find((p) => p.id === id);
    if (!product) return;
    addRecurringLineRow(ctx, productToInvoiceLine(product));
  });
}
