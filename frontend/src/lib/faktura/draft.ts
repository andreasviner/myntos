/**
 * Invoice form lifecycle, defaults, copy-previous, AI draft proposal fill, load draft, save, and discard.
 */
import {
  ApiError,
  copyFaktura,
  createFaktura,
  deleteFaktura,
  draftFaktura,
  getFaktura,
  updateFaktura,
  type Faktura,
  type FakturaDraft,
  type KiLevel,
  type RegisterBuyerSuggestion,
} from '../api';
import { uploadInvoiceExtraAttachment } from '../api_portal';
import { populateCountrySelect } from '../countries';
import { el, setStatus, show } from '../dom';
import { formatBuyerAddressLine, formatBuyerOrgnr } from '../faktura-buyer';
import { isoDate, todayIso } from '../format';
import { t } from '../i18n';
import {
  acceptRegisterBuyerSuggestion,
  describeFill,
  dismissRegisterBuyerSuggestion,
  FILLABLE_FIELDS,
  planFill,
  shouldAskRegisterBuyerSuggestion,
  type FillableField,
  type FillPlan,
  type FormState,
} from '../invoice-proposal';
import { normalizePdfStyle } from '../pdfstyle';
import { blank, setChecked, setField, value } from './dom';
import { ORGNR_HINT, addIsoDays, digitsOf } from './labels';
import type { FakturaContext } from './state';

/**
 * Show the full invoice form underneath the KI box, one-way until reset.
 *
 * Mirrors /kontantstrom/: once KI has produced a proposal or the user chose
 * manual entry, all invoice fields stay visible so nothing folds away while
 * they are editing.
 */
export function revealFormFields(ctx: FakturaContext): void {
  ctx.dom.fakturaFields.hidden = false;
  ctx.dom.manualRow.hidden = true;
}

export function resetFormFieldsVisibility(ctx: FakturaContext): void {
  if (ctx.state.kiOffered) {
    ctx.dom.fakturaFields.hidden = true;
    ctx.dom.manualRow.hidden = false;
  } else {
    revealFormFields(ctx);
  }
}

export function resetForm(ctx: FakturaContext): void {
  ctx.state.editing = null;
  ctx.dom.form.reset();
  ctx.state.inheritedReference = null;
  ctx.state.inheritedOrderReference = null;
  ctx.state.buyerEditOpen = false;
  ctx.state.buyerSearchOpen = false;
  ctx.state.buyerEditedFromSaved = false;
  ctx.dom.buyerSearchInput.value = '';
  ctx.actions.closeBuyerResults();
  delete ctx.dom.partyNote.dataset.saveError;
  ctx.dom.fillCard.open = true;
  resetFormFieldsVisibility(ctx);
  ctx.dom.noteDetails.open = false;
  ctx.dom.advancedDetails.open = false;
  ctx.dom.advancedLogoDisclosure.open = false;
  setStatus(ctx.dom.advancedLogoStatus, '');
  ctx.dom.linesBox.replaceChildren();
  ctx.state.registered = null;
  el('#form-title').textContent = t('Ny faktura', 'New invoice');
  el<HTMLTextAreaElement>('#fill-text').value = '';
  clearPendingBuyerSuggestion(ctx);
  setStatus(el('#fill-status'), '');
  clearKiMarks(ctx);
  ctx.dom.orgnrHint.textContent = ORGNR_HINT;
  setDefaults(ctx);
  populateCountrySelect(el<HTMLSelectElement>('#buyer-country'), 'NO');
  setField(ctx.dom, 'currency_code', 'NOK');
  setField(ctx.dom, 'exchange_rate', '');
  setField(ctx.dom, 'exchange_rate_date', '');
  ctx.actions.syncFxUI();
  setField(ctx.dom, 'language', 'nb');
  ctx.actions.setFormPdfStyle(normalizePdfStyle(ctx.state.company.invoice_pdf_style));
  ctx.widgets.syncSpellcheck();
  setField(ctx.dom, 'document_discount_mode', 'none');
  setField(ctx.dom, 'document_discount_value', '');
  ctx.actions.syncDocumentDiscountUI();
  ctx.actions.selectKonto(null);
  show(el('#vat-note'), ctx.state.mayWrite && !ctx.actions.invoiceVatActive());
  ctx.actions.addLine();
  ctx.actions.updateBuyerContext();
  ctx.state.kidManual = false;
  ctx.state.kidTouchedByUser = false;
  setChecked(ctx.dom, 'payment_reference_auto', Boolean(ctx.actions.selectedBankAccount()?.ocr_enabled));
  ctx.actions.renderKid();
  ctx.actions.updateNoteSummary();
  ctx.actions.updateAdvancedSummary();
  ctx.state.draftAttachments = [];
  ctx.state.pendingAttachments = [];
  ctx.dom.vedleggInput.value = '';
  setStatus(ctx.dom.vedleggStatus, '');
  ctx.actions.renderDraftAttachments();
  ctx.actions.showStep('form');
  el('#issue-hint').textContent = t(
    'Ingenting utstedes før du har sett fakturaen over. Utkastet lagres i det du gjør det.',
    'Nothing is issued until you have reviewed the invoice. The draft is saved when you do.',
  );
}

export function syncPrevMonthShortcut(ctx: FakturaContext, btn: HTMLButtonElement, onClick: (iso: string) => void): void {
  const lawful = ctx.state.catalogue.previous_month_end_lawful_date ?? null;
  show(btn, lawful !== null);
  if (lawful !== null) {
    btn.textContent = t(
      `Bruk ${isoDate(lawful)} (siste dag i forrige måned)`,
      `Use ${isoDate(lawful)} (last day of previous month)`,
    );
    btn.title = t(
      'Lovlig tilbakedatering innen 15 virkedager etter bokføringsforskriften § 5-1-3',
      'Permitted backdating within 15 working days under Bookkeeping Regulations § 5-1-3',
    );
    btn.onclick = () => onClick(lawful);
  }
}

export function setDefaults(ctx: FakturaContext): void {
  const issueInput = ctx.dom.form.querySelector<HTMLInputElement>('[name="issue_date"]');
  const delivery = ctx.dom.form.querySelector<HTMLInputElement>('[name="delivery_date"]');
  const due = ctx.dom.form.querySelector<HTMLInputElement>('[name="due_date"]');
  const today = todayIso();
  if (issueInput !== null) issueInput.value = today;
  if (delivery !== null) delivery.value = today;
  if (due !== null) {
    due.value = addIsoDays(today, ctx.state.catalogue.default_payment_term_days);
  }
  if (ctx.state.company.city !== null && ctx.state.company.city !== '') setField(ctx.dom, 'delivery_place', ctx.state.company.city);
  // Standardverdier og ikke svar, så en dato eller et sted den innlimte
  // teksten nevner, kan ta plassen deres.
  ctx.state.untouched = {
    delivery_date: value(ctx.dom.form, 'delivery_date'),
    due_date: value(ctx.dom.form, 'due_date'),
    delivery_place: value(ctx.dom.form, 'delivery_place'),
  };
}

/**
 * The most recent invoice to this same buyer, if there is one.
 *
 * `documents` comes back newest first, so the first match is the latest. A
 * draft counts: someone who wrote the lines once and did not issue them still
 * wrote them.
 */
export function previousDocument(ctx: FakturaContext): Faktura | null {
  const partyId = ctx.dom.partySelect.value === '' ? null : Number(ctx.dom.partySelect.value);
  const orgnr = digitsOf(value(ctx.dom.form, 'buyer_orgnr'));
  if (partyId === null && orgnr.length !== 9) return null;
  return (
    ctx.state.documents.find(
      (item) =>
        item.id !== ctx.state.editing?.id &&
        item.document_type === 'faktura' &&
        item.lines.length > 0 &&
        (partyId === null ? item.buyer_orgnr === orgnr : item.party_id === partyId),
    ) ?? null
  );
}

export function updateCopyPrevious(ctx: FakturaContext): void {
  const previous = previousDocument(ctx);
  show(ctx.dom.copyButton, ctx.state.mayWrite && previous !== null);
  if (previous !== null) {
    ctx.dom.copyButton.textContent =
      previous.document_number === null
        ? t('Kopier linjene fra forrige utkast', 'Copy lines from previous draft')
        : t(
            `Kopier linjene fra faktura ${previous.document_number}`,
            `Copy lines from invoice ${previous.document_number}`,
          );
  }
}

export function copyPrevious(ctx: FakturaContext): void {
  const previous = previousDocument(ctx);
  if (previous === null) return;
  ctx.dom.linesBox.replaceChildren();
  for (const line of previous.lines) {
    ctx.actions.addLine({
      description: line.description,
      quantity: line.quantity,
      unit_price: line.unit_price,
      tax_code: line.tax_code,
      unit_code: line.unit_code,
      discount_percent: line.discount_percent,
    });
  }
  // References belong to the customer's own systems and rarely change between
  // invoices, so they are worth carrying, but never over something typed.
  if (blank(ctx.dom, 'buyer_reference') === null && previous.buyer_reference !== null) {
    setField(ctx.dom, 'buyer_reference', previous.buyer_reference);
  }
  ctx.actions.recalculate();
  setStatus(
    ctx.dom.formStatus,
    t(
      'Linjene er kopiert. Kontroller beskrivelse, antall og pris, og at leveringsdatoen gjelder denne leveransen.',
      'Lines copied. Check description, quantity, and price, and confirm that the delivery date applies to this delivery.',
    ),
    'ok',
  );
}

/** True while nothing in the line list would be lost by replacing it. */
export function linesAreBlank(ctx: FakturaContext): boolean {
  return [...ctx.dom.linesBox.querySelectorAll<HTMLDivElement>('.line')].every(
    (row) =>
      value(row, 'description') === '' &&
      Number(value(row, 'unit_price').replace(',', '.') || '0') === 0,
  );
}

// --- Skjemaet fra en innlimt tekst ------------------------------------------------
//
// Boksen øverst: kundens e-post med fakturaopplysningene, eller en setning om
// salget, inn; kjøper, datoer, referanse og linjer ut. Hva som får skrives
// hvor, avgjøres i lib/invoice-proposal.ts, der regelen er testet: bare felt
// som står slik skjemaet satte dem, og kjøperen helt eller ikke i det hele
// tatt. Hvilken registrert kunde teksten mener, har backend avgjort mot
// selskapets eget kunderegister.

export function markKi(ctx: FakturaContext, name: string): void {
  const field = ctx.dom.form.querySelector(`[name="${name}"]`)?.closest<HTMLElement>('.field');
  if (field !== null && field !== undefined) field.dataset.source = 'ki';
}

export function unmarkKi(_ctx: FakturaContext, node: Element): void {
  const field = node.closest<HTMLElement>('.field');
  if (field?.dataset.source === 'ki') delete field.dataset.source;
}

export function clearKiMarks(ctx: FakturaContext): void {
  for (const field of ctx.dom.form.querySelectorAll<HTMLElement>('.field[data-source="ki"]')) {
    delete field.dataset.source;
  }
}

export function formState(ctx: FakturaContext): FormState {
  const values = Object.fromEntries(
    FILLABLE_FIELDS.map((name) => [name, value(ctx.dom.form, name)]),
  ) as Record<FillableField, string>;
  return { partyId: ctx.dom.partySelect.value, values, untouched: ctx.state.untouched };
}

export function applyFill(ctx: FakturaContext, plan: FillPlan): void {
  if (plan.partyId !== null) {
    ctx.dom.partySelect.value = String(plan.partyId);
    markKi(ctx, 'party_id');
  }
  const filled = Object.entries(plan.fields) as [FillableField, string][];
  for (const [name, text] of filled) {
    setField(ctx.dom, name, text);
    ctx.state.untouched[name] = text;
  }
  if (plan.business !== null) setChecked(ctx.dom, 'buyer_is_business', plan.business);
  // Slått opp i Enhetsregisteret som om nummeret var skrevet: registeret
  // fyller bare felt som står tomme, og linjen under nummeret sier om
  // kjøperen er slettet eller konkurs. Nummeret kan stå i teksten, eller
  // backend kan ha funnet det i registeret på navnet alene
  // (buyer_orgnr_source), og adressen fylles likt for begge. Før merkingen,
  // fordi skrivingen tar merket av feltet den skjer i.
  if (plan.fields.buyer_orgnr !== undefined) {
    ctx.dom.form
      .querySelector('[name="buyer_orgnr"]')
      ?.dispatchEvent(new Event('input', { bubbles: true }));
  }
  for (const [name] of filled) markKi(ctx, name);
  if (plan.partyId !== null || Object.keys(plan.fields).some((f) => f.startsWith('buyer_'))) {
    ctx.state.buyerEditOpen = false;
    ctx.state.buyerSearchOpen = false;
  }
  if (plan.fields.delivery_date !== undefined) ctx.actions.syncInvoiceVatState();
  ctx.actions.updateBuyerContext();
  ctx.actions.updateNoteSummary();
  ctx.actions.updateAdvancedSummary();
}

export function clearPendingBuyerSuggestion(ctx: FakturaContext): void {
  ctx.state.pendingProposal = null;
  ctx.dom.fillBuyerConfirm.hidden = true;
  ctx.dom.fillBuyerConfirmQuestion.textContent = '';
  ctx.dom.fillBuyerConfirmMeta.textContent = '';
  ctx.dom.fillBuyerConfirmMeta.hidden = true;
}

export function showPendingBuyerSuggestion(ctx: FakturaContext, proposal: FakturaDraft): void {
  const suggestion = proposal.buyer_register_suggestion;
  if (!suggestion) return;
  ctx.state.pendingProposal = proposal;
  const orgFmt = formatBuyerOrgnr(suggestion.orgnr);
  ctx.dom.fillBuyerConfirmQuestion.textContent = t(
    `Mente du «${suggestion.name}» (org.nr. ${orgFmt})?`,
    `Did you mean "${suggestion.name}" (org. no. ${orgFmt})?`,
  );
  const metaParts: string[] = [];
  const hasAddress = Boolean(
    suggestion.address_line?.trim() || suggestion.postal_code?.trim() || suggestion.city?.trim(),
  );
  if (hasAddress) {
    metaParts.push(
      formatBuyerAddressLine({
        addressLine: suggestion.address_line ?? '',
        postalCode: suggestion.postal_code ?? '',
        city: suggestion.city ?? '',
        country: suggestion.country || 'NO',
      }),
    );
  }
  if (suggestion.bankrupt) metaParts.push(t('Under konkurs', 'In bankruptcy'));
  else if (suggestion.under_liquidation) {
    metaParts.push(t('Under avvikling', 'Under liquidation'));
  }
  ctx.dom.fillBuyerConfirmMeta.textContent = metaParts.join(' · ');
  show(ctx.dom.fillBuyerConfirmMeta, metaParts.length > 0);
  ctx.dom.fillBuyerConfirmNo.textContent =
    proposal.buyer_name !== null && proposal.buyer_name.trim() !== ''
      ? t(`Nei, bruk «${proposal.buyer_name}»`, `No, keep "${proposal.buyer_name}"`)
      : t('Nei', 'No');
  setStatus(el('#fill-status'), '');
  ctx.dom.fillBuyerConfirm.hidden = false;
  ctx.dom.fillBuyerConfirmYes.focus();
}

export function completeProposalFill(ctx: FakturaContext, 
  proposal: FakturaDraft,
  confirmedSuggestion?: RegisterBuyerSuggestion | null,
): void {
  const status = el('#fill-status');
  const plan = planFill(proposal, formState(ctx), ctx.state.parties);
  applyFill(ctx, plan);
  if (plan.partyId === null && confirmedSuggestion && confirmedSuggestion.country) {
    populateCountrySelect(
      el<HTMLSelectElement>('#buyer-country'),
      confirmedSuggestion.country || 'NO',
    );
    ctx.actions.updateBuyerContext();
  }
  // Et skjema som alt har linjer, får de nye under, aldri i stedet.
  if (proposal.lines.length > 0) {
    if (linesAreBlank(ctx)) ctx.dom.linesBox.replaceChildren();
    for (const line of proposal.lines) ctx.actions.addLine({ ...line, discount_percent: '0' }, 'ki');
  }
  ctx.actions.recalculate();
  revealFormFields(ctx);

  const filledAny =
    plan.partyId !== null || Object.keys(plan.fields).length > 0 || proposal.lines.length > 0;
  const said = [
    describeFill(plan, proposal.lines.length),
    filledAny
      ? t(
          'Kontroller alt som er merket KI. Det er du som utsteder fakturaen.',
          'Review everything marked AI. You are the one issuing the invoice.',
        )
      : '',
    ...proposal.warnings,
    filledAny && proposal.lines.length === 0
      ? t('Skriv inn linjene under «Linjer».', 'Enter the lines under "Lines".')
      : '',
  ];
  setStatus(status, said.filter((part) => part !== '').join(' '), filledAny ? 'ok' : undefined);
}

export async function requestProposal(ctx: FakturaContext, explicitLevel?: KiLevel): Promise<void> {
  const text = el<HTMLTextAreaElement>('#fill-text').value.trim();
  const status = el('#fill-status');
  const button = el<HTMLButtonElement>('#fill-draft');
  clearPendingBuyerSuggestion(ctx);
  if (text === '') {
    setStatus(
      status,
      t(
        'Lim inn e-posten fra kunden, eller skriv noen ord om salget.',
        'Paste the email from the customer, or write a few words about the sale.',
      ),
    );
    return;
  }
  button.disabled = true;
  const level = explicitLevel ?? ctx.widgets.ki.level('faktura-fyll');
  setStatus(status, t('Fyller ut fakturaen …', 'Filling in the invoice …'), 'ok');
  try {
    const proposal = await draftFaktura(ctx.state.company.id, text, level);
    ctx.widgets.ki.answered(level, proposal.ki_level);
    const previewPlan = planFill(proposal, formState(ctx), ctx.state.parties);
    if (shouldAskRegisterBuyerSuggestion(proposal, previewPlan)) {
      showPendingBuyerSuggestion(ctx, proposal);
      return;
    }
    completeProposalFill(ctx, proposal);
  } catch (error: unknown) {
    revealFormFields(ctx);
    setStatus(
      status,
      error instanceof ApiError
        ? error.message
        : t('Vi fikk ikke fylt ut fakturaen.', 'Could not fill in the invoice.'),
    );
  } finally {
    button.disabled = false;
  }
}

export function loadIntoForm(ctx: FakturaContext, document_: Faktura): void {
  ctx.actions.closeDetail();
  ctx.actions.closeRedate();
  ctx.state.editing = document_;
  ctx.state.registered = null;
  // Det et lagret utkast sier, er utkastets, og boksen øverst fyller bare
  // inn tomme felt i det.
  ctx.state.untouched = {};
  clearKiMarks(ctx);
  clearPendingBuyerSuggestion(ctx);
  setStatus(el('#fill-status'), '');
  ctx.dom.orgnrHint.textContent = ORGNR_HINT;
  el('#form-title').textContent = t('Endre utkast', 'Edit draft');
  ctx.dom.partySelect.value = document_.party_id === null ? '' : String(document_.party_id);
  setField(ctx.dom, 'buyer_name', document_.buyer_name);
  setField(ctx.dom, 'buyer_orgnr', document_.buyer_orgnr ?? '');
  setField(ctx.dom, 'buyer_address_line', document_.buyer_address_line ?? '');
  setField(ctx.dom, 'buyer_postal_code', document_.buyer_postal_code ?? '');
  setField(ctx.dom, 'buyer_city', document_.buyer_city ?? '');
  populateCountrySelect(
    el<HTMLSelectElement>('#buyer-country'),
    document_.buyer_country || 'NO',
  );
  setField(ctx.dom, 'issue_date', document_.issue_date ?? todayIso());
  setField(ctx.dom, 'delivery_date', document_.delivery_date ?? '');
  setField(ctx.dom, 'delivery_place', document_.delivery_place ?? '');
  setField(ctx.dom, 'due_date', document_.due_date ?? '');
  setField(ctx.dom, 'buyer_reference', document_.buyer_reference ?? '');
  setField(ctx.dom, 'order_reference', document_.order_reference ?? '');
  // What a saved draft says is the draft's, not the customer's default.
  ctx.state.inheritedReference = null;
  ctx.state.inheritedOrderReference = null;
  setField(ctx.dom, 'note', document_.note ?? '');
  ctx.dom.noteDetails.open = (document_.note ?? '').trim() !== '';
  ctx.dom.advancedDetails.open = false;
  ctx.state.buyerEditOpen = false;
  ctx.state.buyerSearchOpen = false;
  ctx.state.buyerEditedFromSaved = false;
  delete ctx.dom.partyNote.dataset.saveError;
  ctx.actions.selectKonto(document_.bank_account_id);
  // A draft says which of the three KID states it is in: automatic, a number
  // the seller typed, or none at all.
  ctx.state.kidManual = !document_.payment_reference_auto && document_.payment_reference !== null;
  ctx.state.kidTouchedByUser = true;
  setChecked(ctx.dom, 'payment_reference_auto', document_.payment_reference_auto || ctx.state.kidManual);
  setField(ctx.dom, 'payment_reference', document_.payment_reference ?? '');
  ctx.actions.renderKid();
  setChecked(ctx.dom, 'buyer_is_business', document_.buyer_is_business);
  setChecked(ctx.dom, 'reverse_charge', document_.reverse_charge);
  setField(ctx.dom, 'currency_code', document_.currency_code || 'NOK');
  setField(ctx.dom, 
    'exchange_rate',
    document_.currency_code !== 'NOK' && document_.exchange_rate
      ? document_.exchange_rate.replace('.', ',')
      : '',
  );
  setField(ctx.dom, 'exchange_rate_date', document_.exchange_rate_date ?? '');
  ctx.actions.syncFxUI();
  setField(ctx.dom, 'language', document_.language ?? 'nb');
  ctx.actions.setFormPdfStyle(normalizePdfStyle(document_.pdf_style ?? ctx.state.company.invoice_pdf_style));
  ctx.widgets.syncSpellcheck();
  const docPct = Number(document_.document_discount_percent ?? '0');
  const docAmt = Number(document_.document_discount_amount ?? '0');
  if (docPct > 0) {
    setField(ctx.dom, 'document_discount_mode', 'percent');
    setField(ctx.dom, 'document_discount_value', String(docPct).replace('.', ','));
  } else if (docAmt > 0) {
    setField(ctx.dom, 'document_discount_mode', 'amount');
    setField(ctx.dom, 'document_discount_value', String(docAmt).replace('.', ','));
  } else {
    setField(ctx.dom, 'document_discount_mode', 'none');
    setField(ctx.dom, 'document_discount_value', '');
  }
  ctx.actions.syncDocumentDiscountUI();
  // Belongs to the buyer that was being typed, not to the draft being opened.
  setChecked(ctx.dom, 'save_party', false);

  ctx.dom.linesBox.replaceChildren();
  for (const line of document_.lines) {
    ctx.actions.addLine({
      description: line.description,
      quantity: line.quantity,
      unit_price: line.unit_price,
      tax_code: line.tax_code,
      unit_code: line.unit_code,
      discount_percent: line.discount_percent,
      income_account_number: line.income_account_number ?? null,
    });
  }
  if (document_.lines.length === 0) ctx.actions.addLine();
  show(el('#vat-note'), ctx.state.mayWrite && !ctx.actions.invoiceVatActive());
  ctx.state.draftAttachments = [...(document_.attachments ?? [])];
  ctx.state.pendingAttachments = [];
  ctx.dom.vedleggInput.value = '';
  setStatus(ctx.dom.vedleggStatus, '');
  ctx.actions.renderDraftAttachments();
  ctx.actions.updateBuyerContext();
  ctx.actions.updateNoteSummary();
  ctx.actions.updateAdvancedSummary();
  ctx.actions.activateTab('ny');
  revealFormFields(ctx);
  ctx.actions.showStep('form');
  setStatus(ctx.dom.formStatus, '');
  el('#form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

export async function copyFromDocument(ctx: FakturaContext, 
  item: Faktura,
  trigger: HTMLButtonElement,
  statusTarget: HTMLElement,
): Promise<void> {
  if (!ctx.state.mayWrite) return;
  const originalLabel = trigger.textContent ?? t('Kopier', 'Copy');
  trigger.disabled = true;
  trigger.textContent = t('Kopierer …', 'Copying …');
  setStatus(statusTarget, '');
  try {
    const copied = await copyFaktura(ctx.state.company.id, item.id);
    await ctx.actions.refresh();
    loadIntoForm(ctx, copied);
    const sourceLabelNb =
      item.document_number !== null
        ? `${item.document_type === 'kreditnota' ? 'kreditnota' : 'faktura'} ${item.document_number}`
        : 'utkastet';
    const sourceLabelEn =
      item.document_number !== null
        ? `${item.document_type === 'kreditnota' ? 'credit note' : 'invoice'} ${item.document_number}`
        : 'the draft';
    setStatus(
      ctx.dom.formStatus,
      t(
        `Kopi opprettet som nytt utkast fra ${sourceLabelNb}. Kontroller datoer, linjer og beløp før du utsteder.`,
        `Copy created as a new draft from ${sourceLabelEn}. Check dates, lines, and amounts before issuing.`,
      ),
      'ok',
    );
  } catch (error: unknown) {
    setStatus(
      statusTarget,
      error instanceof ApiError
        ? error.message
        : t('Vi fikk ikke kopiert fakturaen.', 'Could not copy the invoice.'),
    );
  } finally {
    trigger.textContent = originalLabel;
    trigger.disabled = false;
  }
}

export async function save(ctx: FakturaContext, body: Parameters<typeof createFaktura>[1]): Promise<Faktura> {
  await ctx.actions.registerBuyer();
  const partyId = ctx.dom.partySelect.value === '' ? null : Number(ctx.dom.partySelect.value);
  const finalBody =
    partyId !== null && body.party_id === null
      ? {
          ...body,
          party_id: partyId,
          buyer_name: null,
          buyer_orgnr: null,
          buyer_address_line: null,
          buyer_postal_code: null,
          buyer_city: null,
          buyer_country: null,
        }
      : body;
  const saved =
    ctx.state.editing === null
      ? await createFaktura(ctx.state.company.id, finalBody)
      : await updateFaktura(ctx.state.company.id, ctx.state.editing.id, finalBody);
  ctx.state.editing = saved;
  await ctx.actions.refresh();
  return saved;
}

export async function discard(ctx: FakturaContext, item: Faktura): Promise<void> {
  if (
    !window.confirm(
      t(
        `Slette utkastet til ${item.buyer_name || 'kjøperen'}?`,
        `Delete draft for ${item.buyer_name || 'the buyer'}?`,
      ),
    )
  )
    return;
  try {
    await deleteFaktura(ctx.state.company.id, item.id);
    const wasEditing = ctx.state.editing?.id === item.id;
    await ctx.actions.refresh();
    if (wasEditing) {
      resetForm(ctx);
    }
  } catch (error: unknown) {
    setStatus(
      ctx.dom.pageStatus,
      error instanceof ApiError ? error.message : t('Sletting feilet.', 'Deletion failed.'),
    );
  }
}

export function bindDraftEvents(ctx: FakturaContext): void {
  // Submitting the form saves the draft and opens the review. Saving is not a
  // decision the user makes. It is what has to have happened before the
  // backend can check anything, since the checks run against the *stored*
  // document. Nothing is issued and nothing is numbered.
  ctx.dom.form.addEventListener('submit', (event) => {
    event.preventDefault();
    setStatus(ctx.dom.formStatus, '');
    const built = ctx.actions.buildPayload();
    if (!built.ok) {
      setStatus(ctx.dom.formStatus, built.message);
      built.focus();
      return;
    }
    ctx.dom.reviewButton.disabled = true;
    const defaultReviewLabel =
      ctx.dom.reviewButton.textContent ?? t('Se over fakturaen', 'Review invoice');
    void save(ctx, built.body)
      .then(async (saved) => {
        let current = saved;
        if (ctx.state.pendingAttachments.length > 0) {
          ctx.dom.reviewButton.textContent = t('Laster opp vedlegg …', 'Uploading attachments …');
          const remaining: File[] = [];
          let uploadError: string | null = null;
          for (let i = 0; i < ctx.state.pendingAttachments.length; i += 1) {
            const file = ctx.state.pendingAttachments[i];
            if (uploadError !== null) {
              remaining.push(file);
              continue;
            }
            try {
              const uploaded = await uploadInvoiceExtraAttachment(ctx.state.company.id, current.id, file);
              ctx.state.draftAttachments.push({
                id: uploaded.id,
                filename: uploaded.filename,
                content_type: uploaded.content_type,
                size_bytes: uploaded.size_bytes,
                description: uploaded.description ?? null,
                ehf_compatible: uploaded.ehf_compatible ?? true,
                included_in_ehf: uploaded.included_in_ehf ?? false,
                created_at: uploaded.created_at,
              });
            } catch (error: unknown) {
              remaining.push(file);
              uploadError =
                error instanceof ApiError
                  ? error.message
                  : t(
                      `Kunne ikke laste opp vedlegget «${file.name}».`,
                      `Could not upload attachment "${file.name}".`,
                    );
            }
          }
          ctx.state.pendingAttachments = remaining;
          ctx.actions.renderDraftAttachments();
          if (uploadError !== null) {
            setStatus(ctx.dom.vedleggStatus, uploadError);
            return;
          }
          current = await getFaktura(ctx.state.company.id, current.id);
          ctx.state.editing = current;
          ctx.state.draftAttachments = [...(current.attachments ?? [])];
          ctx.actions.renderDraftAttachments();
          await ctx.actions.refresh();
        }
        ctx.actions.renderReview(current, current.violations);
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.dom.formStatus,
          error instanceof ApiError ? error.message : t('Vi fikk ikke lagret.', 'Could not save.'),
        );
      })
      .finally(() => {
        ctx.dom.reviewButton.textContent = defaultReviewLabel;
        ctx.dom.reviewButton.disabled = false;
      });
  });

  el('#back-to-form').addEventListener('click', () => {
    ctx.actions.activateTab('ny');
    revealFormFields(ctx);
    ctx.actions.showStep('form');
    setStatus(
      ctx.dom.formStatus,
      t(
        'Utkastet er lagret. Endre det du vil, og se over på nytt.',
        'Draft saved. Make any changes you want and review again.',
      ),
      'ok',
    );
    el('#form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  });

  el('#cancel-edit-faktura').addEventListener('click', () => {
    resetForm(ctx);
    setStatus(ctx.dom.formStatus, '');
  });

  el('#list-empty-new').addEventListener('click', () => {
    resetForm(ctx);
    ctx.actions.activateTab('ny');
  });

  ctx.dom.copyButton.addEventListener('click', () => copyPrevious(ctx));

  el('#manual-entry').addEventListener('click', () => {
    clearPendingBuyerSuggestion(ctx);
    revealFormFields(ctx);
    ctx.dom.buyerSearchInput.focus();
  });

  ctx.dom.fillBuyerConfirmYes.addEventListener('click', () => {
    const proposal = ctx.state.pendingProposal;
    if (proposal === null) return;
    const suggestion = proposal.buyer_register_suggestion ?? null;
    clearPendingBuyerSuggestion(ctx);
    completeProposalFill(ctx, acceptRegisterBuyerSuggestion(proposal, ctx.state.parties), suggestion);
  });

  ctx.dom.fillBuyerConfirmNo.addEventListener('click', () => {
    const proposal = ctx.state.pendingProposal;
    if (proposal === null) return;
    clearPendingBuyerSuggestion(ctx);
    completeProposalFill(ctx, dismissRegisterBuyerSuggestion(proposal));
  });

  el('#fill-draft').addEventListener('click', () => void requestProposal(ctx));

  el<HTMLTextAreaElement>('#fill-text').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      if (!el<HTMLButtonElement>('#fill-draft').disabled) {
        event.preventDefault();
        void requestProposal(ctx);
      }
    }
  });

  // Et felt KI fylte inn, er personens straks det endres, og merket går med.
  for (const kind of ['input', 'change']) {
    ctx.dom.form.addEventListener(kind, (event) => {
      if (event.target instanceof Element) {
        unmarkKi(ctx, event.target);
        const name = event.target.getAttribute('name');
        if (
          name &&
          ((name.startsWith('buyer_') && name !== 'buyer_reference') || name === 'buyer_is_business')
        ) {
          delete ctx.dom.partyNote.dataset.saveError;
          ctx.actions.updateBuyerContext();
        } else if (name === 'note') {
          ctx.actions.updateNoteSummary();
        } else if (
          name === 'delivery_place' ||
          name === 'order_reference' ||
          name === 'language' ||
          name === 'currency_code' ||
          name === 'document_discount_mode' ||
          name === 'document_discount_value' ||
          name === 'reverse_charge' ||
          name === 'pdf_style'
        ) {
          if (name === 'pdf_style') {
            ctx.actions.syncAdvancedDefaultStyleAction();
            if (ctx.dom.advancedStyleStatus !== null) setStatus(ctx.dom.advancedStyleStatus, '');
          }
          ctx.actions.updateAdvancedSummary();
        }
      }
    });
  }
}
