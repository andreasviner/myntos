/**
 * Invoice form lifecycle, defaults, copy-previous, load draft, save, and discard.
 */
import {
  ApiError,
  copyFaktura,
  createFaktura,
  deleteFaktura,
  getFaktura,
  updateFaktura,
  type Faktura,
} from '../api';
import { uploadInvoiceExtraAttachment } from '../api_portal';
import { refreshAfterWrite, refreshFailedNotice, refreshSafely } from '../async_guards';
import { el, setStatus, show } from '../dom';
import {
  formatDecimalInput,
  formatExchangeRateValue,
  formatPriceInput,
  isoDate,
  todayIso,
} from '../format';
import { t } from '../i18n';
import { normalizePdfStyle } from '../pdfstyle';
import { parseScaledBigInt } from './decimal_math';
import {
  getBuyerField,
  resetBuyerDraft,
  setBuyerField,
  syncManualBuyerDom,
} from './buyer_fields';
import { cancelBuyerOrgnrLookup } from './customer';
import { blank, setChecked, setField, value } from './dom';
import {
  bindDraftAiEvents,
  clearKiMarks,
  clearPendingBuyerSuggestion,
  invalidateDraftAi,
  requestProposal,
  resetFormFieldsVisibility,
  revealFormFields,
  unmarkKi,
} from './draft_ai';
import { addIsoDays, decimalSign, digitsOf, localizedOrgnrHint } from './labels';
import type { FakturaContext } from './state';

export { requestProposal };

export function resetForm(ctx: FakturaContext): void {
  cancelBuyerOrgnrLookup();
  invalidateDraftAi(ctx);
  ctx.state.editing = null;
  ctx.state.lastAiProposal = null;
  ctx.state.lastAiPromptText = '';
  ctx.state.aiChoices = [];
  ctx.dom.form.reset();
  ctx.state.inheritedReference = null;
  ctx.state.inheritedOrderReference = null;
  ctx.state.untouchedPartyId = undefined;
  ctx.state.buyerEditOpen = false;
  ctx.state.buyerSearchOpen = false;
  ctx.state.buyerEditedFromSaved = false;
  ctx.dom.buyerSearchInput.value = '';
  ctx.actions.closeBuyerResults();
  delete ctx.dom.partyNote.dataset.saveError;
  ctx.dom.fillCard.open = true;
  resetFormFieldsVisibility(ctx);
  ctx.dom.noteDetails.open = false;
  ctx.dom.internalNoteDetails.open = false;
  ctx.dom.advancedDetails.open = false;
  ctx.dom.advancedLogoDisclosure.open = false;
  setStatus(ctx.dom.advancedLogoStatus, '');
  ctx.dom.linesBox.replaceChildren();
  ctx.state.registered = null;
  el('#form-title').textContent = t('Ny faktura', 'New invoice');
  el<HTMLTextAreaElement>('#fill-text').value = '';
  ctx.widgets.ki.clearAttachments('faktura-fyll');
  clearPendingBuyerSuggestion(ctx);
  setStatus(el('#fill-status'), '');
  clearKiMarks(ctx);
  ctx.dom.orgnrHint.textContent = localizedOrgnrHint();
  setDefaults(ctx);
  resetBuyerDraft(ctx);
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
  ctx.actions.updateInternalNoteSummary();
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

export function syncPrevMonthShortcut(
  ctx: FakturaContext,
  btn: HTMLButtonElement,
  onClick: (iso: string) => void,
): void {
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
  if (ctx.state.company.city !== null && ctx.state.company.city !== '') {
    setField(ctx.dom, 'delivery_place', ctx.state.company.city);
  }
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
  const orgnr = digitsOf(getBuyerField(ctx, 'buyer_orgnr'));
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
      income_account_number: line.income_account_number ?? null,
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
      (parseScaledBigInt(value(row, 'unit_price'), 4) ?? 0n) === 0n,
  );
}

export function loadIntoForm(ctx: FakturaContext, document_: Faktura): void {
  cancelBuyerOrgnrLookup();
  invalidateDraftAi(ctx);
  ctx.actions.closeDetail();
  ctx.actions.closeRedate();
  ctx.state.editing = document_;
  ctx.state.lastAiProposal = null;
  ctx.state.lastAiPromptText = '';
  ctx.state.aiChoices = [];
  ctx.state.registered = null;
  // Det et lagret utkast sier, er utkastets, og boksen øverst fyller bare
  // inn tomme felt i det.
  ctx.state.untouched = {};
  ctx.state.untouchedPartyId = undefined;
  clearKiMarks(ctx);
  clearPendingBuyerSuggestion(ctx);
  setStatus(el('#fill-status'), '');
  ctx.dom.orgnrHint.textContent = localizedOrgnrHint();
  el('#form-title').textContent = t('Endre utkast', 'Edit draft');
  ctx.dom.partySelect.value = document_.party_id === null ? '' : String(document_.party_id);
  setBuyerField(ctx, 'buyer_name', document_.buyer_name);
  setBuyerField(ctx, 'buyer_orgnr', document_.buyer_orgnr ?? '');
  setBuyerField(ctx, 'buyer_address_line', document_.buyer_address_line ?? '');
  setBuyerField(ctx, 'buyer_postal_code', document_.buyer_postal_code ?? '');
  setBuyerField(ctx, 'buyer_city', document_.buyer_city ?? '');
  setBuyerField(ctx, 'buyer_country', document_.buyer_country || 'NO');
  setField(ctx.dom, 'issue_date', document_.issue_date ?? todayIso());
  setField(ctx.dom, 'delivery_date', document_.delivery_date ?? '');
  setField(ctx.dom, 'delivery_place', document_.delivery_place ?? '');
  setField(ctx.dom, 'due_date', document_.due_date ?? '');
  setField(ctx.dom, 'buyer_reference', document_.buyer_reference ?? '');
  setField(ctx.dom, 'order_reference', document_.order_reference ?? '');
  const projectSelect = document.getElementById('invoice-project') as HTMLSelectElement | null;
  const projectWrap = document.getElementById('invoice-project-wrap');
  if (projectSelect !== null) {
    const pid = document_.project_id != null ? String(document_.project_id) : '';
    if (pid && !Array.from(projectSelect.options).some((opt) => opt.value === pid)) {
      const legacyOpt = document.createElement('option');
      legacyOpt.value = pid;
      legacyOpt.textContent =
        document_.project_code && document_.project_name
          ? `${document_.project_code} – ${document_.project_name}`
          : (document_.project_reference ?? `#${pid}`);
      projectSelect.append(legacyOpt);
    }
    projectSelect.value = pid;
    if (projectWrap !== null && pid) show(projectWrap, true);
  }
  // What a saved draft says is the draft's, not the customer's default.
  ctx.state.inheritedReference = null;
  ctx.state.inheritedOrderReference = null;
  setField(ctx.dom, 'note', document_.note ?? '');
  ctx.dom.noteDetails.open = (document_.note ?? '').trim() !== '';
  setField(ctx.dom, 'internal_note', document_.internal_note ?? '');
  ctx.dom.internalNoteDetails.open = (document_.internal_note ?? '').trim() !== '';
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
  setField(
    ctx.dom,
    'exchange_rate',
    document_.currency_code !== 'NOK' && document_.exchange_rate
      ? formatExchangeRateValue(document_.exchange_rate)
      : '',
  );
  setField(ctx.dom, 'exchange_rate_date', document_.exchange_rate_date ?? '');
  ctx.actions.syncFxUI();
  setField(ctx.dom, 'language', document_.language ?? 'nb');
  ctx.actions.setFormPdfStyle(
    normalizePdfStyle(document_.pdf_style ?? ctx.state.company.invoice_pdf_style),
  );
  ctx.widgets.syncSpellcheck();
  const hasDocPct = decimalSign(document_.document_discount_percent) > 0;
  const hasDocAmt = decimalSign(document_.document_discount_amount) > 0;
  if (hasDocPct) {
    setField(ctx.dom, 'document_discount_mode', 'percent');
    setField(ctx.dom, 'document_discount_value', formatDecimalInput(document_.document_discount_percent));
  } else if (hasDocAmt) {
    setField(ctx.dom, 'document_discount_mode', 'amount');
    setField(ctx.dom, 'document_discount_value', formatPriceInput(document_.document_discount_amount));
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
  ctx.actions.updateInternalNoteSummary();
  ctx.actions.updateAdvancedSummary();
  ctx.actions.activateTab('ny');
  revealFormFields(ctx);
  ctx.actions.showStep('form');
  setStatus(ctx.dom.formStatus, '');
  el('#form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

export function openDraftReview(ctx: FakturaContext, document_: Faktura): void {
  loadIntoForm(ctx, document_);
  setStatus(el('#review-status'), '');
  ctx.actions.renderReview(document_, document_.violations);
}

export async function copyFromDocument(
  ctx: FakturaContext,
  item: Faktura,
  trigger: HTMLButtonElement,
  statusTarget: HTMLElement,
): Promise<void> {
  if (!ctx.state.mayWrite || trigger.disabled) return;
  const originalLabel = trigger.textContent ?? t('Kopier', 'Copy');
  trigger.disabled = true;
  trigger.textContent = t('Kopierer …', 'Copying …');
  setStatus(statusTarget, '');
  try {
    const copied = await copyFaktura(ctx.state.company.id, item.id);
    const refreshed = await refreshSafely(() => ctx.actions.refresh());
    loadIntoForm(ctx, copied);
    const sourceLabelNb =
      item.document_number !== null
        ? `${item.document_type === 'kreditnota' ? 'kreditnota' : 'faktura'} ${item.document_number}`
        : 'utkastet';
    const sourceLabelEn =
      item.document_number !== null
        ? `${item.document_type === 'kreditnota' ? 'credit note' : 'invoice'} ${item.document_number}`
        : 'the draft';
    const copiedMsg = t(
      `Kopi opprettet som nytt utkast fra ${sourceLabelNb}. Kontroller datoer, linjer og beløp før du utsteder.`,
      `Copy created as a new draft from ${sourceLabelEn}. Check dates, lines, and amounts before issuing.`,
    );
    setStatus(ctx.dom.formStatus, refreshed ? copiedMsg : refreshFailedNotice(copiedMsg), 'ok');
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

export async function save(
  ctx: FakturaContext,
  body: Parameters<typeof createFaktura>[1],
): Promise<Faktura> {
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
  await refreshSafely(
    () => ctx.actions.refresh(),
    () => setStatus(ctx.dom.pageStatus, refreshFailedNotice(), 'ok'),
  );
  return saved;
}

export async function discard(
  ctx: FakturaContext,
  item: Faktura,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  if (
    !window.confirm(
      t(
        `Slette utkastet til ${item.buyer_name || 'kjøperen'}?`,
        `Delete draft for ${item.buyer_name || 'the buyer'}?`,
      ),
    )
  )
    return;
  if (trigger) trigger.disabled = true;
  try {
    await deleteFaktura(ctx.state.company.id, item.id);
    if (ctx.state.editing?.id === item.id) resetForm(ctx);
    await refreshAfterWrite(
      () => ctx.actions.refresh(),
      ctx.dom.pageStatus,
      t('Utkastet er slettet.', 'Draft deleted.'),
    );
  } catch (error: unknown) {
    if (trigger) trigger.disabled = false;
    setStatus(
      ctx.dom.pageStatus,
      error instanceof ApiError ? error.message : t('Sletting feilet.', 'Deletion failed.'),
    );
  }
}

function submitDraft(ctx: FakturaContext): void {
  if (ctx.dom.reviewButton.disabled) return;
  setStatus(ctx.dom.formStatus, '');
  const built = ctx.actions.buildPayload();
  if (!built.ok) {
    setStatus(ctx.dom.formStatus, built.message);
    built.focus();
    return;
  }
  // Lukk, tøm og deaktiver manuelle adressefelt før utkastet lagres og skjules,
  // slik at nettleseren ikke tilbyr «Lagre adresse?» for kunden.
  ctx.state.buyerEditOpen = false;
  syncManualBuyerDom(ctx);
  ctx.dom.reviewButton.disabled = true;
  const defaultReviewLabel = t('Se over fakturaen', 'Review invoice');
  void save(ctx, built.body)
    .then(async (saved) => {
      let current = saved;
      if (ctx.state.editing?.id !== saved.id) return;
      if (ctx.state.pendingAttachments.length > 0) {
        ctx.dom.reviewButton.textContent = t('Laster opp vedlegg …', 'Uploading attachments …');
        const remaining: File[] = [];
        let uploadError: string | null = null;
        for (let i = 0; i < ctx.state.pendingAttachments.length; i += 1) {
          const file = ctx.state.pendingAttachments[i];
          if (ctx.state.editing?.id !== saved.id) return;
          if (uploadError !== null) {
            remaining.push(file);
            continue;
          }
          try {
            const uploaded = await uploadInvoiceExtraAttachment(
              ctx.state.company.id,
              current.id,
              file,
            );
            if (ctx.state.editing?.id !== saved.id) return;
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
            if (ctx.state.editing?.id !== saved.id) return;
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
        await refreshSafely(
          async () => {
            current = await getFaktura(ctx.state.company.id, current.id);
            if (ctx.state.editing?.id !== saved.id) return;
            ctx.state.editing = current;
            ctx.state.draftAttachments = [...(current.attachments ?? [])];
            ctx.actions.renderDraftAttachments();
            await ctx.actions.refresh();
          },
          () => setStatus(ctx.dom.pageStatus, refreshFailedNotice(), 'ok'),
        );
      }
      if (ctx.state.editing?.id !== saved.id) return;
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
}

export function bindDraftEvents(ctx: FakturaContext): void {
  // Submitting the form saves the draft and opens the review. Saving is not a
  // decision the user makes. It is what has to have happened before the
  // backend can check anything, since the checks run against the *stored*
  // document. Nothing is issued and nothing is numbered.
  ctx.dom.reviewButton.addEventListener('click', () => submitDraft(ctx));
  ctx.dom.form.addEventListener('submit', (event) => {
    event.preventDefault();
    submitDraft(ctx);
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

  bindDraftAiEvents(ctx);

  // Et felt eller en linje KI fylte inn, er personens straks det endres, og merket går med.
  for (const kind of ['input', 'change']) {
    ctx.dom.form.addEventListener(kind, (event) => {
      if (event.target instanceof Element) {
        unmarkKi(ctx, event.target);
        const name = event.target.getAttribute('data-buyer-field') ?? event.target.getAttribute('name');
        if (
          name &&
          ((name.startsWith('buyer_') && name !== 'buyer_reference') || name === 'buyer_is_business')
        ) {
          delete ctx.dom.partyNote.dataset.saveError;
          ctx.actions.updateBuyerContext();
        } else if (name === 'note') {
          ctx.actions.updateNoteSummary();
        } else if (name === 'internal_note') {
          ctx.actions.updateInternalNoteSummary();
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
