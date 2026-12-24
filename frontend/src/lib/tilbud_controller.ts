/**
 * Interactive page controller extracted from `tilbud.astro`.
 *
 * Handles quote and order confirmation drafting, product picking, live BigInt
 * totals, PDF preview, status transitions (including reopening declined or
 * expired quotes), and 1-click conversion to draft sales invoices.
 */

import {
  ApiError,
  convertQuoteToInvoice,
  createQuote,
  deleteQuote,
  fetchQuotePdf,
  getFakturaCatalogue,
  listParties,
  listProducts,
  listQuotes,
  quotePdfUrl,
  updateQuote,
  updateQuoteStatus,
  type Company,
  type FakturaCatalogue,
  type InvoiceLanguage,
  type Party,
  type Product,
  type QuoteKind,
  type QuoteResponse,
  type QuoteStatus,
  type QuoteStatusAction,
  type TilbudPrefill,
} from './api';
import { normaliseAmount } from './amount';
import { parseActionHashId } from './autopost';
import { currentCompany, loadCompanies } from './company';
import { populateCountrySelect } from './countries';
import { el, setStatus, show } from './dom';
import { formatDecimalInput, formatPriceInput, kroner, todayIso } from './format';
import { t } from './i18n';
import { consumeKiHandoff } from './kirouter';
import { isVatActiveOn } from './oppgjor';
import { canInCompany, loadSession, redirectToLogin } from './session';
import {
  QUOTE_KIND_LABELS,
  addDaysIso,
  canEditQuote,
  computeQuoteTotals,
  mapTilbudPrefillLines,
  productToQuoteLine,
  toQuoteLinePayload,
  type DocumentDiscountMode,
  type EditableQuoteLine,
} from './tilbud';
import { buildQuoteLineRow } from './tilbud_line_row';
import { localizedKindLabel, renderQuotesTableView } from './tilbud_list_render';

export function mountTilbudPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const formStatus = el<HTMLParagraphElement>('#form-status');
  const formTitle = el<HTMLHeadingElement>('#form-title');
  const form = el<HTMLFormElement>('#quote-form');
  const submitBtn = el<HTMLButtonElement>('#quote-submit');
  const cancelEditBtn = el<HTMLButtonElement>('#cancel-edit');
  const resetFormBtn = el<HTMLButtonElement>('#reset-form');
  const kindSelect = el<HTMLSelectElement>('#quote-kind');
  const languageSelect = el<HTMLSelectElement>('#quote-language');
  const partySelect = el<HTMLSelectElement>('#party-select');
  const manualBuyerWrap = el<HTMLDivElement>('#manual-buyer');
  const issueDateInput = el<HTMLInputElement>('#issue-date');
  const validUntilWrap = el<HTMLLabelElement>('#valid-until-wrap');
  const validUntilInput = el<HTMLInputElement>('#valid-until');
  const deliveryDateInput = el<HTMLInputElement>('#delivery-date');
  const linesBody = el<HTMLTableSectionElement>('#quote-lines-body');
  const addLineBtn = el<HTMLButtonElement>('#add-line');
  const productPicker = el<HTMLSelectElement>('#product-picker');
  const docDiscountMode = el<HTMLSelectElement>('#doc-discount-mode');
  const docDiscountValueWrap = el<HTMLLabelElement>('#doc-discount-value-wrap');
  const docDiscountValueLabel = el<HTMLSpanElement>('#doc-discount-value-label');
  const docDiscountValueInput = el<HTMLInputElement>('#doc-discount-value');
  const liveLineTotalRow = el<HTMLDivElement>('#live-line-total-row');
  const liveDiscountRow = el<HTMLDivElement>('#live-discount-row');
  const liveLineTotal = el<HTMLElement>('#live-line-total');
  const liveDiscount = el<HTMLElement>('#live-discount');
  const liveNet = el<HTMLElement>('#live-net');
  const liveVat = el<HTMLElement>('#live-vat');
  const liveGross = el<HTMLElement>('#live-gross');
  const filterSearch = el<HTMLInputElement>('#filter-search');
  const filterKind = el<HTMLSelectElement>('#filter-kind');
  const filterStatus = el<HTMLSelectElement>('#filter-status');
  const quotesBody = el<HTMLTableSectionElement>('#quotes-body');
  const quotesEmpty = el<HTMLDivElement>('#quotes-empty');
  const convertedBanner = el<HTMLDivElement>('#converted-banner');
  const convertedText = el<HTMLParagraphElement>('#converted-text');
  const pdfPreviewCard = el<HTMLDivElement>('#pdf-preview-card');
  const pdfPreviewTitle = el<HTMLHeadingElement>('#pdf-preview-title');
  const pdfPreviewDownload = el<HTMLAnchorElement>('#pdf-preview-download');
  const pdfPreviewClose = el<HTMLButtonElement>('#pdf-preview-close');
  const pdfPreviewStatus = el<HTMLParagraphElement>('#pdf-preview-status');
  const pdfPreviewFrame = el<HTMLIFrameElement>('#pdf-preview-frame');

  let company: Company;
  let catalogue: FakturaCatalogue;
  let customers: Party[] = [];
  let activeProducts: Product[] = [];
  let allQuotes: QuoteResponse[] = [];
  let editingQuoteId: number | null = null;
  let expandedQuoteId: number | null = null;
  let focusedQuoteId: number | null = null;
  let confirmDeleteId: number | null = null;
  let previewObjectUrl: string | null = null;
  let editableLines: EditableQuoteLine[] = [];

  function mayWrite(): boolean {
    return canInCompany(company, 'ledger:write');
  }

  function quoteVatActive(): boolean {
    return isVatActiveOn(company, issueDateInput.value || todayIso());
  }

  function defaultTaxCode(): string {
    return quoteVatActive() ? '3' : '0';
  }

  function formControl(name: string): HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement {
    const control = form.elements.namedItem(name);
    if (
      control instanceof HTMLInputElement ||
      control instanceof HTMLTextAreaElement ||
      control instanceof HTMLSelectElement
    ) {
      return control;
    }
    throw new Error(`Missing field ${name}`);
  }

  function blankLine(): EditableQuoteLine {
    return {
      product_id: null,
      description: '',
      quantity: '1',
      unit: 'stk',
      unit_price: '',
      discount_percent: '0',
      tax_code: defaultTaxCode(),
      income_account_number: null,
    };
  }

  function populateCustomers(): void {
    partySelect.replaceChildren();
    const manualOpt = document.createElement('option');
    manualOpt.value = '';
    manualOpt.textContent = t('Skriv inn kunde manuelt', 'Enter customer manually');
    partySelect.append(manualOpt);

    for (const party of customers) {
      const opt = document.createElement('option');
      opt.value = String(party.id);
      opt.textContent = party.orgnr ? `${party.name} (${party.orgnr})` : party.name;
      partySelect.append(opt);
    }
    syncBuyerVisibility();
  }

  function populateProductPicker(): void {
    productPicker.replaceChildren();
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = t('Legg til produkt …', 'Add product …');
    productPicker.append(placeholder);

    for (const product of activeProducts) {
      const opt = document.createElement('option');
      opt.value = String(product.id);
      opt.textContent = `${product.product_number} ${product.name} (${kroner(product.unit_price)})`;
      productPicker.append(opt);
    }
    show(productPicker, activeProducts.length > 0);
  }

  function syncBuyerVisibility(): void {
    const isManual = partySelect.value === '';
    show(manualBuyerWrap, isManual);
    if (!isManual) {
      const chosen = customers.find((p) => String(p.id) === partySelect.value);
      if (chosen !== undefined) {
        if (editingQuoteId === null && chosen.invoice_language) {
          languageSelect.value = chosen.invoice_language;
        }
        const bizCheck = formControl('buyer_is_business');
        if (bizCheck instanceof HTMLInputElement) {
          bizCheck.checked = chosen.orgnr !== null ? true : (chosen.is_business ?? true);
        }
      }
    }
  }

  function syncKindVisibility(): void {
    const isQuote = kindSelect.value === 'tilbud';
    show(validUntilWrap, isQuote);
  }

  function syncDiscountVisibility(): void {
    const mode = docDiscountMode.value as DocumentDiscountMode;
    show(docDiscountValueWrap, mode !== 'none');
    docDiscountValueLabel.textContent =
      mode === 'percent'
        ? t('Dokumentrabatt (%)', 'Document discount (%)')
        : t('Dokumentrabatt eks. mva (kr)', 'Document discount excl. VAT (NOK)');
    recalculateLiveTotals();
  }

  function recalculateLiveTotals(): void {
    const mode = docDiscountMode.value as DocumentDiscountMode;
    const computed = computeQuoteTotals(
      editableLines,
      catalogue.tax_options,
      mode,
      docDiscountValueInput.value,
    );

    const netCells = linesBody.querySelectorAll<HTMLElement>('[data-line-net]');
    netCells.forEach((cell, idx) => {
      cell.textContent = kroner(computed.lineNets[idx] ?? '0.00');
    });

    const hasAllowance = computed.allowanceTotal !== '0.00';
    show(liveLineTotalRow, hasAllowance);
    show(liveDiscountRow, hasAllowance);
    liveLineTotal.textContent = kroner(computed.lineTotal);
    liveDiscount.textContent = `-${kroner(computed.allowanceTotal)}`;
    liveNet.textContent = kroner(computed.netTotal);
    liveVat.textContent = kroner(computed.vatTotal);
    liveGross.textContent = kroner(computed.grossTotal);
  }

  function renderLinesEditor(): void {
    linesBody.replaceChildren();
    const vatActive = quoteVatActive();
    editableLines.forEach((line, index) => {
      const tr = buildQuoteLineRow({
        line,
        index,
        canRemove: editableLines.length > 1,
        taxOptions: catalogue.tax_options,
        vatActive,
        onChange: recalculateLiveTotals,
        onRemove: () => {
          editableLines.splice(index, 1);
          if (editableLines.length === 0) editableLines.push(blankLine());
          renderLinesEditor();
        },
      });
      linesBody.append(tr);
    });
    recalculateLiveTotals();
  }

  function resetEditor(): void {
    editingQuoteId = null;
    form.reset();
    formTitle.textContent = t(
      'Nytt tilbud eller ordrebekreftelse',
      'New quote or order confirmation',
    );
    submitBtn.textContent = t('Lagre utkast', 'Save draft');
    show(cancelEditBtn, false);

    const today = todayIso();
    kindSelect.value = 'tilbud';
    languageSelect.value = 'nb';
    partySelect.value = '';
    populateCountrySelect(el<HTMLSelectElement>('#tilbud-buyer-country'), 'NO');
    issueDateInput.value = today;
    validUntilInput.value = addDaysIso(today, 14);
    deliveryDateInput.value = '';
    docDiscountMode.value = 'none';
    docDiscountValueInput.value = '';

    const bizCheck = formControl('buyer_is_business');
    if (bizCheck instanceof HTMLInputElement) bizCheck.checked = true;

    editableLines = [blankLine()];
    syncBuyerVisibility();
    syncKindVisibility();
    syncDiscountVisibility();
    renderLinesEditor();
    setStatus(formStatus, '');
  }

  function applyTilbudPrefill(prefill: TilbudPrefill): void {
    kindSelect.value = prefill.quote_kind;
    syncKindVisibility();

    const matchedParty =
      prefill.party_id !== null ? customers.find((c) => c.id === prefill.party_id) : undefined;
    if (matchedParty !== undefined) {
      partySelect.value = String(matchedParty.id);
    } else {
      partySelect.value = '';
      if (prefill.buyer_name) formControl('buyer_name').value = prefill.buyer_name;
      if (prefill.buyer_orgnr) formControl('buyer_orgnr').value = prefill.buyer_orgnr;
      if (prefill.buyer_address_line) {
        formControl('buyer_address_line').value = prefill.buyer_address_line;
      }
      if (prefill.buyer_postal_code) {
        formControl('buyer_postal_code').value = prefill.buyer_postal_code;
      }
      if (prefill.buyer_city) formControl('buyer_city').value = prefill.buyer_city;
      const bizCheck = formControl('buyer_is_business');
      if (bizCheck instanceof HTMLInputElement && prefill.buyer_is_business !== null) {
        bizCheck.checked = prefill.buyer_is_business;
      }
    }
    syncBuyerVisibility();

    if (prefill.buyer_reference) formControl('buyer_reference').value = prefill.buyer_reference;
    if (prefill.delivery_date) deliveryDateInput.value = prefill.delivery_date;
    if (prefill.quote_kind === 'tilbud' && prefill.valid_until) {
      validUntilInput.value = prefill.valid_until;
    }

    if (prefill.lines.length > 0) {
      editableLines = mapTilbudPrefillLines(
        prefill.lines,
        catalogue.tax_options,
        quoteVatActive(),
      );
      renderLinesEditor();
    }

    const notes = [
      t(
        'Utkastet er fylt ut fra forespørselen din. Kontroller feltene før du lagrer.',
        'The draft has been filled in from your request. Review the fields before saving.',
      ),
      ...prefill.warnings,
    ];
    setStatus(formStatus, notes.join(' '), 'ok');
    el('#form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function loadQuoteIntoEditor(quote: QuoteResponse): void {
    editingQuoteId = quote.id;
    const label =
      quote.kind === 'ordrebekreftelse'
        ? t('ordrebekreftelse', 'order confirmation')
        : t('tilbud', 'quote');
    formTitle.textContent = t(
      `Rediger ${label} ${quote.quote_number}`,
      `Edit ${label} ${quote.quote_number}`,
    );
    submitBtn.textContent = t('Lagre endringer', 'Save changes');
    show(cancelEditBtn, true);

    kindSelect.value = quote.kind;
    languageSelect.value = quote.language;
    partySelect.value = quote.party_id !== null ? String(quote.party_id) : '';
    formControl('buyer_name').value = quote.buyer_name;
    formControl('buyer_orgnr').value = quote.buyer_orgnr ?? '';
    formControl('buyer_address_line').value = quote.buyer_address_line ?? '';
    formControl('buyer_postal_code').value = quote.buyer_postal_code ?? '';
    formControl('buyer_city').value = quote.buyer_city ?? '';
    populateCountrySelect(
      el<HTMLSelectElement>('#tilbud-buyer-country'),
      quote.buyer_country || 'NO',
    );
    const bizCheck = formControl('buyer_is_business');
    if (bizCheck instanceof HTMLInputElement) bizCheck.checked = quote.buyer_is_business;
    formControl('buyer_reference').value = quote.buyer_reference ?? '';

    issueDateInput.value = quote.issue_date;
    validUntilInput.value = quote.valid_until ?? '';
    deliveryDateInput.value = quote.delivery_date ?? '';
    formControl('intro_text').value = quote.intro_text ?? '';
    formControl('terms_text').value = quote.terms_text ?? '';

    if (Number(quote.document_discount_percent) > 0) {
      docDiscountMode.value = 'percent';
      docDiscountValueInput.value = formatDecimalInput(quote.document_discount_percent);
    } else if (Number(quote.document_discount_amount) > 0) {
      docDiscountMode.value = 'amount';
      docDiscountValueInput.value = formatPriceInput(quote.document_discount_amount);
    } else {
      docDiscountMode.value = 'none';
      docDiscountValueInput.value = '';
    }

    editableLines =
      quote.lines.length > 0
        ? quote.lines.map((line) => ({
            product_id: line.product_id,
            description: line.description,
            quantity: formatDecimalInput(line.quantity),
            unit: line.unit,
            unit_price: formatPriceInput(line.unit_price),
            discount_percent: formatDecimalInput(line.discount_percent),
            tax_code: line.tax_code,
            income_account_number: line.income_account_number,
          }))
        : [blankLine()];

    syncBuyerVisibility();
    syncKindVisibility();
    syncDiscountVisibility();
    renderLinesEditor();
    setStatus(formStatus, '');
    form.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function closePdfPreview(): void {
    if (previewObjectUrl !== null) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }
    pdfPreviewFrame.src = 'about:blank';
    show(pdfPreviewFrame, false);
    show(pdfPreviewCard, false);
    setStatus(pdfPreviewStatus, '');
  }

  async function openPdfPreview(quote: QuoteResponse): Promise<void> {
    closePdfPreview();
    pdfPreviewTitle.textContent = `${localizedKindLabel(quote.kind)} ${quote.quote_number} (PDF)`;
    pdfPreviewDownload.href = quotePdfUrl(company.id, quote.id);
    show(pdfPreviewCard, true);

    if (!navigator.pdfViewerEnabled) {
      setStatus(
        pdfPreviewStatus,
        t(
          'Nettleseren din viser ikke PDF direkte inne på siden. Bruk «Last ned PDF» i stedet.',
          'Your browser does not display PDFs inline. Use "Download PDF" instead.',
        ),
      );
      return;
    }

    setStatus(pdfPreviewStatus, t('Henter PDF …', 'Loading PDF …'), 'ok');
    try {
      const blob = await fetchQuotePdf(company.id, quote.id);
      if (blob === null) {
        setStatus(
          pdfPreviewStatus,
          t(
            'Vi fikk ikke vist PDF-en her. Bruk «Last ned PDF» i stedet.',
            'Could not display the PDF here. Use "Download PDF" instead.',
          ),
        );
        return;
      }
      previewObjectUrl = URL.createObjectURL(blob);
      pdfPreviewFrame.src = previewObjectUrl;
      setStatus(pdfPreviewStatus, '');
      show(pdfPreviewFrame, true);
      pdfPreviewCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (error: unknown) {
      setStatus(
        pdfPreviewStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke hente PDF.', 'Could not load PDF.'),
      );
    }
  }

  async function runStatusAction(quote: QuoteResponse, action: QuoteStatusAction): Promise<void> {
    setStatus(pageStatus, '');
    try {
      await updateQuoteStatus(company.id, quote.id, action);
      await refreshQuotes();
    } catch (error: unknown) {
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke oppdatere status.', 'Could not update status.'),
      );
    }
  }

  async function runConvert(quote: QuoteResponse, trigger: HTMLButtonElement): Promise<void> {
    setStatus(pageStatus, '');
    trigger.disabled = true;
    const originalText = trigger.textContent;
    trigger.textContent = t('Oppretter fakturautkast …', 'Creating invoice draft …');
    try {
      const result = await convertQuoteToInvoice(company.id, quote.id);
      convertedText.textContent = t(
        `${QUOTE_KIND_LABELS[quote.kind]} ${quote.quote_number} er gjort om til fakturautkast (${kroner(result.invoice_gross_total)} inkl. mva). Ingenting er bokført ennå.`,
        `${localizedKindLabel(quote.kind)} ${quote.quote_number} was converted to an invoice draft (${kroner(result.invoice_gross_total)} incl. VAT). Nothing has been posted yet.`,
      );
      show(convertedBanner, true);
      if (editingQuoteId === quote.id) resetEditor();
      await refreshQuotes();
      convertedBanner.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (error: unknown) {
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Kunne ikke opprette fakturautkast fra tilbudet.',
              'Could not create invoice draft from quote.',
            ),
      );
    } finally {
      trigger.disabled = false;
      trigger.textContent = originalText;
    }
  }

  async function runDelete(quote: QuoteResponse): Promise<void> {
    setStatus(pageStatus, '');
    try {
      await deleteQuote(company.id, quote.id);
      if (editingQuoteId === quote.id) resetEditor();
      if (expandedQuoteId === quote.id) expandedQuoteId = null;
      confirmDeleteId = null;
      await refreshQuotes();
    } catch (error: unknown) {
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke slette utkastet.', 'Could not delete the draft.'),
      );
    }
  }

  function renderQuotesTable(): void {
    renderQuotesTableView({
      companyId: company.id,
      allQuotes,
      filterKind: filterKind.value as QuoteKind | '',
      filterStatus: filterStatus.value as QuoteStatus | '',
      filterQuery: filterSearch.value,
      canWrite: mayWrite(),
      expandedQuoteId,
      focusedQuoteId,
      confirmDeleteId,
      quotesBody,
      quotesEmpty,
      onToggleExpand: (quoteId) => {
        expandedQuoteId = expandedQuoteId === quoteId ? null : quoteId;
        confirmDeleteId = null;
        renderQuotesTable();
      },
      onOpenPdfPreview: (quote) => {
        void openPdfPreview(quote);
      },
      onEdit: (quote) => loadQuoteIntoEditor(quote),
      onStatusAction: (quote, action) => {
        void runStatusAction(quote, action);
      },
      onConvert: (quote, trigger) => {
        void runConvert(quote, trigger);
      },
      onRequestDelete: (quoteId) => {
        confirmDeleteId = quoteId;
        renderQuotesTable();
      },
      onConfirmDelete: (quote) => {
        void runDelete(quote);
      },
    });
  }

  async function refreshQuotes(): Promise<void> {
    allQuotes = await listQuotes(company.id);
    renderQuotesTable();
  }

  partySelect.addEventListener('change', syncBuyerVisibility);
  kindSelect.addEventListener('change', syncKindVisibility);
  issueDateInput.addEventListener('change', renderLinesEditor);
  docDiscountMode.addEventListener('change', syncDiscountVisibility);
  docDiscountValueInput.addEventListener('input', recalculateLiveTotals);
  pdfPreviewClose.addEventListener('click', closePdfPreview);
  cancelEditBtn.addEventListener('click', resetEditor);
  resetFormBtn.addEventListener('click', resetEditor);
  filterSearch.addEventListener('input', renderQuotesTable);
  filterKind.addEventListener('change', renderQuotesTable);
  filterStatus.addEventListener('change', renderQuotesTable);

  addLineBtn.addEventListener('click', () => {
    editableLines.push(blankLine());
    renderLinesEditor();
  });

  productPicker.addEventListener('change', () => {
    const selectedId = Number(productPicker.value);
    if (!selectedId) return;
    const product = activeProducts.find((item) => item.id === selectedId);
    if (product) {
      const nextLine = productToQuoteLine(product, quoteVatActive());
      const onlyEmptyLine =
        editableLines.length === 1 &&
        editableLines[0] !== undefined &&
        editableLines[0].description.trim() === '' &&
        editableLines[0].unit_price.trim() === '';
      if (onlyEmptyLine) editableLines[0] = nextLine;
      else editableLines.push(nextLine);
      renderLinesEditor();
    }
    productPicker.value = '';
  });

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    setStatus(formStatus, '');

    const kind = kindSelect.value as QuoteKind;
    const language = languageSelect.value as InvoiceLanguage;
    const rawPartyId = partySelect.value.trim();
    const partyId = rawPartyId ? Number(rawPartyId) : null;

    const buyerName = formControl('buyer_name').value.trim();
    if (partyId === null && !buyerName) {
      setStatus(
        formStatus,
        t(
          'Velg en registrert kunde eller fyll inn kundenavn.',
          'Select a registered customer or enter a customer name.',
        ),
      );
      return;
    }

    const linePayloads = [];
    for (let i = 0; i < editableLines.length; i += 1) {
      const item = editableLines[i];
      if (!item) continue;
      const converted = toQuoteLinePayload(item);
      if (converted === null) {
        setStatus(
          formStatus,
          t(
            `Sjekk linje ${i + 1}: fyll inn beskrivelse, gyldig antall over 0, pris, rabatt og mva-kode.`,
            `Check line ${i + 1}: enter description, valid quantity above 0, price, discount, and VAT code.`,
          ),
        );
        return;
      }
      linePayloads.push(converted);
    }

    const mode = docDiscountMode.value as DocumentDiscountMode;
    let docDiscountPercent = '0';
    let docDiscountAmount = '0.00';
    if (mode === 'percent') {
      const parsed = normaliseAmount(docDiscountValueInput.value.trim() || '0', 4);
      if (parsed === null || parsed.startsWith('-')) {
        setStatus(
          formStatus,
          t(
            'Skriv en gyldig prosentrabatt mellom 0 og 100.',
            'Enter a valid percentage discount between 0 and 100.',
          ),
        );
        return;
      }
      docDiscountPercent = parsed;
    } else if (mode === 'amount') {
      const parsed = normaliseAmount(docDiscountValueInput.value.trim() || '0', 2);
      if (parsed === null || parsed.startsWith('-')) {
        setStatus(
          formStatus,
          t(
            'Skriv et gyldig rabattbeløp i kroner eks. mva.',
            'Enter a valid discount amount in NOK excl. VAT.',
          ),
        );
        return;
      }
      docDiscountAmount = parsed;
    }

    const bizCheck = formControl('buyer_is_business');
    const buyerIsBusiness = bizCheck instanceof HTMLInputElement ? bizCheck.checked : true;

    const commonPayload = {
      kind,
      party_id: partyId,
      buyer_name: partyId === null ? buyerName : undefined,
      buyer_orgnr: partyId === null ? formControl('buyer_orgnr').value.trim() || null : undefined,
      buyer_address_line:
        partyId === null ? formControl('buyer_address_line').value.trim() || null : undefined,
      buyer_postal_code:
        partyId === null ? formControl('buyer_postal_code').value.trim() || null : undefined,
      buyer_city: partyId === null ? formControl('buyer_city').value.trim() || null : undefined,
      buyer_country:
        partyId === null ? el<HTMLSelectElement>('#tilbud-buyer-country').value || 'NO' : undefined,
      // For a registered customer, let the backend inherit buyer_is_business from
      // the customer record so private consumers are never forced to B2B.
      buyer_is_business: partyId === null ? buyerIsBusiness : undefined,
      buyer_reference: formControl('buyer_reference').value.trim() || null,
      issue_date: issueDateInput.value || todayIso(),
      valid_until: kind === 'tilbud' ? validUntilInput.value || null : null,
      delivery_date: deliveryDateInput.value || null,
      language,
      document_discount_percent: docDiscountPercent,
      document_discount_amount: docDiscountAmount,
      intro_text: formControl('intro_text').value.trim() || null,
      terms_text: formControl('terms_text').value.trim() || null,
      lines: linePayloads,
    };

    const wasEdit = editingQuoteId !== null;
    submitBtn.disabled = true;
    submitBtn.textContent = wasEdit
      ? t('Lagrer endringer …', 'Saving changes …')
      : t('Lagrer utkast …', 'Saving draft …');

    const requestPromise =
      editingQuoteId === null
        ? createQuote(company.id, commonPayload)
        : updateQuote(company.id, editingQuoteId, commonPayload);

    void requestPromise
      .then(async (saved) => {
        resetEditor();
        expandedQuoteId = saved.id;
        setStatus(
          formStatus,
          wasEdit
            ? t(
                `${QUOTE_KIND_LABELS[saved.kind]} ${saved.quote_number} er oppdatert.`,
                `${localizedKindLabel(saved.kind)} ${saved.quote_number} has been updated.`,
              )
            : t(
                `${QUOTE_KIND_LABELS[saved.kind]} ${saved.quote_number} er lagret som utkast.`,
                `${localizedKindLabel(saved.kind)} ${saved.quote_number} has been saved as a draft.`,
              ),
          'ok',
        );
        await refreshQuotes();
      })
      .catch((error: unknown) => {
        setStatus(
          formStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke lagre dokumentet.', 'Could not save the document.'),
        );
      })
      .finally(() => {
        submitBtn.disabled = false;
        submitBtn.textContent =
          editingQuoteId === null
            ? t('Lagre utkast', 'Save draft')
            : t('Lagre endringer', 'Save changes');
      });
  });

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const current = currentCompany(companies);
      if (current === undefined) return;
      company = current;

      el('#company-name').textContent = company.name;
      show(el('#form-card'), mayWrite());
      show(el('#readonly'), !mayWrite());

      const [loadedCatalogue, loadedParties, loadedProducts] = await Promise.all([
        getFakturaCatalogue(),
        listParties(company.id),
        listProducts(company.id, { activeOnly: true }),
      ]);
      catalogue = loadedCatalogue;
      customers = loadedParties.filter((party) => party.party_type === 'kunde');
      activeProducts = loadedProducts;

      populateCustomers();
      populateProductPicker();
      resetEditor();
      await refreshQuotes();

      show(el('#loading'), false);
      show(el('#tilbud-workspace'), true);

      const focusHashQuote = (): void => {
        const targetId = parseActionHashId(window.location.hash, 'tilbud');
        if (targetId === null) return;
        const found = allQuotes.find((item) => item.id === targetId);
        if (found === undefined) return;
        focusedQuoteId = found.id;
        expandedQuoteId = found.id;
        renderQuotesTable();
        if (mayWrite() && canEditQuote(found)) {
          loadQuoteIntoEditor(found);
        } else {
          document
            .getElementById(`tilbud-${found.id}`)
            ?.scrollIntoView({ behavior: 'auto', block: 'center' });
        }
      };

      const handoff = consumeKiHandoff('tilbud_fyll', company.id);
      if (handoff !== null && mayWrite()) {
        applyTilbudPrefill(handoff.tilbud);
      } else {
        focusHashQuote();
      }
      window.addEventListener('hashchange', focusHashQuote);
    } catch (error: unknown) {
      show(el('#loading'), false);
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke hente tilbud og ordrer.', 'Could not load quotes and orders.'),
      );
    }
  });
}
