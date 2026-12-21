/**
 * Cached DOM element lookups and pure DOM construction helpers for /faktura/.
 */
import { el } from '../dom';

export interface FakturaDom {
  pageStatus: HTMLParagraphElement;
  formStatus: HTMLParagraphElement;
  bankSyncWrap: HTMLDivElement;
  bankSyncBtn: HTMLButtonElement;
  bankSyncLabel: HTMLSpanElement;
  bankSyncStatus: HTMLParagraphElement;
  form: HTMLFormElement;
  linesBox: HTMLDivElement;
  fillCard: HTMLDetailsElement;
  fillBuyerConfirm: HTMLDivElement;
  fillBuyerConfirmQuestion: HTMLParagraphElement;
  fillBuyerConfirmMeta: HTMLParagraphElement;
  fillBuyerConfirmYes: HTMLButtonElement;
  fillBuyerConfirmNo: HTMLButtonElement;
  fakturaFields: HTMLDivElement;
  manualRow: HTMLParagraphElement;
  noteDetails: HTMLDetailsElement;
  noteSummary: HTMLSpanElement;
  advancedDetails: HTMLDetailsElement;
  advancedActiveChips: HTMLSpanElement;
  advancedDefaultsSummary: HTMLSpanElement;
  buyerPill: HTMLDivElement;
  buyerSearchBar: HTMLDivElement;
  buyerSearchInput: HTMLInputElement;
  buyerResults: HTMLDivElement;
  buyerSummaryCard: HTMLDivElement;
  buyerStatusMark: HTMLSpanElement;
  buyerStatusSr: HTMLSpanElement;
  buyerPillName: HTMLElement;
  buyerPillOrgnr: HTMLSpanElement;
  buyerPillTag: HTMLSpanElement;
  buyerPillAddress: HTMLParagraphElement;
  buyerEditBtn: HTMLButtonElement;
  buyerChangeBtn: HTMLButtonElement;
  buyerManualOpenBtn: HTMLButtonElement;
  buyerDoneBtn: HTMLButtonElement;
  manualBuyerFields: HTMLFieldSetElement;
  buyerSaveWrap: HTMLDivElement;
  buyerManualNote: HTMLSpanElement;
  buyerRefOptional: HTMLSpanElement;
  buyerRefInput: HTMLInputElement;
  buyerRefHint: HTMLSpanElement;
  buyerContactPicks: HTMLDivElement;
  buyerContactChips: HTMLDivElement;
  listBody: HTMLTableSectionElement;
  partySelect: HTMLSelectElement;
  issueButton: HTMLButtonElement;
  issueOnlyButton: HTMLButtonElement;
  reviewButton: HTMLButtonElement;
  partyNote: HTMLParagraphElement;
  copyButton: HTMLButtonElement;
  orgnrHint: HTMLSpanElement;
  vedleggInput: HTMLInputElement;
  vedleggStatus: HTMLParagraphElement;
  vedleggList: HTMLUListElement;
  vedleggQuota: HTMLSpanElement;
  vedleggCard: HTMLDivElement;
  invoiceVedleggStatus: HTMLParagraphElement;
  invoiceVedleggInput: HTMLInputElement;
  detailCard: HTMLDivElement;
  detailStatus: HTMLParagraphElement;
  reviewKiRow: HTMLDivElement;
  reviewCompactAvatar: HTMLSpanElement;
  reviewCompactBuyer: HTMLHeadingElement;
  reviewCompactSub: HTMLParagraphElement;
  reviewCompactTotal: HTMLDivElement;
  reviewCompactLines: HTMLUListElement;
  reviewCompactRows: HTMLDListElement;
  reviewCompactCallout: HTMLDivElement;
  reviewCompactCalloutText: HTMLSpanElement;
  reviewMoreDetails: HTMLDetailsElement;
  reviewPreviewOpen: HTMLButtonElement;
  reviewPdfDialog: HTMLDialogElement;
  reviewDialogPdf: HTMLAnchorElement;
  reviewDialogEdit: HTMLButtonElement;
  reviewDialogClose: HTMLButtonElement;
  reviewPreviewFallback: HTMLParagraphElement;
  listTableWrap: HTMLDivElement;
  listSortStatus: HTMLParagraphElement;
  listSearchInput: HTMLInputElement;
  listTypeFilter: HTMLSelectElement;
  listYearFilter: HTMLSelectElement;
  listHideCreditedWrap: HTMLLabelElement;
  listHideCreditedInput: HTMLInputElement;
  listFilterReset: HTMLButtonElement;
  listFilterEmptyReset: HTMLButtonElement;
  listFilterSummary: HTMLParagraphElement;
  listStatusPills: HTMLButtonElement[];
  listSortHeaders: HTMLTableCellElement[];
  listSortButtons: HTMLButtonElement[];
  paymentCard: HTMLDivElement;
  paymentForm: HTMLFormElement;
  paymentStatus: HTMLParagraphElement;
  paymentSubmit: HTMLButtonElement;
  paymentUnpayBtn: HTMLButtonElement;
  refundCard: HTMLDivElement;
  refundForm: HTMLFormElement;
  refundStatus: HTMLParagraphElement;
  refundSubmit: HTMLButtonElement;
  reminderCard: HTMLDivElement;
  reminderForm: HTMLFormElement;
  reminderStatus: HTMLParagraphElement;
  reminderKindSelect: HTMLSelectElement;
  reminderSentInput: HTMLInputElement;
  reminderDueInput: HTMLInputElement;
  reminderFeeInput: HTMLInputElement;
  reminderInterestInput: HTMLInputElement;
  reminderNoteInput: HTMLInputElement;
  reminderSubmit: HTMLButtonElement;
  writeOffCard: HTMLDivElement;
  writeOffForm: HTMLFormElement;
  writeOffStatus: HTMLParagraphElement;
  writeOffDateInput: HTMLInputElement;
  writeOffVatInput: HTMLInputElement;
  writeOffReasonInput: HTMLInputElement;
  writeOffSubmit: HTMLButtonElement;
  creditCard: HTMLDivElement;
  creditForm: HTMLFormElement;
  creditStatus: HTMLParagraphElement;
  creditModeFull: HTMLInputElement;
  creditModePartial: HTMLInputElement;
  creditPartialBox: HTMLDivElement;
  creditLinesBody: HTMLTableSectionElement;
  creditPartialPreview: HTMLParagraphElement;
  creditNoteInput: HTMLTextAreaElement;
  creditEhfNotice: HTMLParagraphElement;
  creditSubmit: HTMLButtonElement;
  redateCard: HTMLDivElement;
  redateForm: HTMLFormElement;
  redateStatus: HTMLParagraphElement;
  redateIssueDateInput: HTMLInputElement;
  redateDueDateInput: HTMLInputElement;
  redateDeliveryDateInput: HTMLInputElement;
  redateNoteInput: HTMLInputElement;
  redatePrevMonthBtn: HTMLButtonElement;
  redateAdvanced: HTMLDetailsElement;
  redateConsequence: HTMLParagraphElement;
  redateFindingsWrap: HTMLDivElement;
  redatePreviewBox: HTMLDivElement;
  redatePreviewSummary: HTMLDListElement;
  redateBlockingList: HTMLUListElement;
  redateWarningsList: HTMLUListElement;
  redateSubmit: HTMLButtonElement;
  productPicker: HTMLSelectElement;
  recurringProductPicker: HTMLSelectElement;
  recurringPartySelect: HTMLSelectElement;
  recurringForm: HTMLFormElement;
  recurringStatus: HTMLParagraphElement;
  recurringFormStatus: HTMLParagraphElement;
  recurringLinesBody: HTMLTableSectionElement;
  recurringBody: HTMLTableSectionElement;
  recurringSubmitBtn: HTMLButtonElement;
  recurringCancelBtn: HTMLButtonElement;
  recurringGenerateDueBtn: HTMLButtonElement;
  logoStatus: HTMLParagraphElement;
  logoActions: HTMLDivElement;
  logoDropzone: HTMLDivElement;
  logoPreviewWrap: HTMLDivElement;
  logoPreviewBox: HTMLDivElement;
  logoSelectorAvatar: HTMLSpanElement;
  logoSelectorName: HTMLElement;
  logoSelectorOrgnr: HTMLElement;
  logoDropHint: HTMLSpanElement;
  logoEmptyDrop: HTMLButtonElement;
  logoEmptyHint: HTMLParagraphElement;
  logoFileInput: HTMLInputElement;
  logoUploadBtn: HTMLButtonElement;
  logoDeleteBtn: HTMLButtonElement;
  advancedLogoDisclosure: HTMLDetailsElement;
  advancedLogoCurrent: HTMLSpanElement;
  advancedLogoStatus: HTMLParagraphElement;
  advancedLogoDropzone: HTMLDivElement;
  advancedLogoBar: HTMLDivElement;
  advancedLogoThumb: HTMLDivElement;
  advancedLogoActions: HTMLDivElement;
  advancedLogoUploadBtn: HTMLButtonElement;
  advancedLogoDeleteBtn: HTMLButtonElement;
  advancedLogoEmptyDrop: HTMLButtonElement;
  advancedStylePickerRoot: HTMLDivElement;
  advancedStyleSetDefaultBtn: HTMLButtonElement;
  advancedStyleDefaultBadge: HTMLSpanElement;
  advancedStyleStatus: HTMLParagraphElement | null;
  seriesStatus: HTMLParagraphElement;
  seriesPreview: HTMLDivElement;
  seriesPreviewNumber: HTMLElement;
  seriesPreviewKid: HTMLElement;
  seriesForm: HTMLFormElement;
  seriesFmtYear: HTMLInputElement;
  seriesFmtSeq: HTMLInputElement;
  seriesExampleYear: HTMLElement;
  seriesExampleSeq: HTMLElement;
  seriesDigitsSelect: HTMLSelectElement;
  seriesSeparatorField: HTMLLabelElement;
  seriesSeparatorSelect: HTMLSelectElement;
  seriesNextLabel: HTMLElement;
  seriesNextInput: HTMLInputElement;
  seriesNextHint: HTMLParagraphElement;
  seriesActions: HTMLDivElement;
  seriesSubmit: HTMLButtonElement;
  fakturaTabButtons: HTMLButtonElement[];
}

export function queryFakturaDom(): FakturaDom {
  const advancedStylePickerRoot = el<HTMLDivElement>('#advanced-style-picker');
  const advancedStyleStatus = advancedStylePickerRoot.querySelector<HTMLParagraphElement>(
  '[data-pdf-style-status]',
);
  return {
    pageStatus: el<HTMLParagraphElement>('#page-status'),
    formStatus: el<HTMLParagraphElement>('#form-status'),
    bankSyncWrap: el<HTMLDivElement>('#faktura-bank-sync-wrap'),
    bankSyncBtn: el<HTMLButtonElement>('#faktura-bank-sync-btn'),
    bankSyncLabel: el<HTMLSpanElement>('#faktura-bank-sync-label'),
    bankSyncStatus: el<HTMLParagraphElement>('#faktura-bank-sync-status'),
    form: el<HTMLFormElement>('#faktura-form'),
    linesBox: el<HTMLDivElement>('#lines'),
    fillCard: el<HTMLDetailsElement>('#fill-card'),
    fillBuyerConfirm: el<HTMLDivElement>('#fill-buyer-confirm'),
    fillBuyerConfirmQuestion: el<HTMLParagraphElement>('#fill-buyer-confirm-question'),
    fillBuyerConfirmMeta: el<HTMLParagraphElement>('#fill-buyer-confirm-meta'),
    fillBuyerConfirmYes: el<HTMLButtonElement>('#fill-buyer-confirm-yes'),
    fillBuyerConfirmNo: el<HTMLButtonElement>('#fill-buyer-confirm-no'),
    fakturaFields: el<HTMLDivElement>('#faktura-fields'),
    manualRow: el<HTMLParagraphElement>('#manual-row'),
    noteDetails: el<HTMLDetailsElement>('#note-details'),
    noteSummary: el<HTMLSpanElement>('#note-summary'),
    advancedDetails: el<HTMLDetailsElement>('#advanced-details'),
    advancedActiveChips: el<HTMLSpanElement>('#advanced-active-chips'),
    advancedDefaultsSummary: el<HTMLSpanElement>('#advanced-defaults-summary'),
    buyerPill: el<HTMLDivElement>('#buyer-pill'),
    buyerSearchBar: el<HTMLDivElement>('#buyer-search-bar'),
    buyerSearchInput: el<HTMLInputElement>('#buyer-search'),
    buyerResults: el<HTMLDivElement>('#buyer-results'),
    buyerSummaryCard: el<HTMLDivElement>('#buyer-summary-card'),
    buyerStatusMark: el<HTMLSpanElement>('#buyer-status-mark'),
    buyerStatusSr: el<HTMLSpanElement>('#buyer-status-sr'),
    buyerPillName: el<HTMLElement>('#buyer-pill-name'),
    buyerPillOrgnr: el<HTMLSpanElement>('#buyer-pill-orgnr'),
    buyerPillTag: el<HTMLSpanElement>('#buyer-pill-tag'),
    buyerPillAddress: el<HTMLParagraphElement>('#buyer-pill-address'),
    buyerEditBtn: el<HTMLButtonElement>('#buyer-edit-btn'),
    buyerChangeBtn: el<HTMLButtonElement>('#buyer-change-btn'),
    buyerManualOpenBtn: el<HTMLButtonElement>('#buyer-manual-open'),
    buyerDoneBtn: el<HTMLButtonElement>('#buyer-done-btn'),
    manualBuyerFields: el<HTMLFieldSetElement>('#manual-buyer-fields'),
    buyerSaveWrap: el<HTMLDivElement>('#buyer-save-wrap'),
    buyerManualNote: el<HTMLSpanElement>('#buyer-manual-note'),
    buyerRefOptional: el<HTMLSpanElement>('#buyer-ref-optional'),
    buyerRefInput: el<HTMLInputElement>('#buyer-reference-input'),
    buyerRefHint: el<HTMLSpanElement>('#buyer-reference-hint'),
    buyerContactPicks: el<HTMLDivElement>('#buyer-contact-picks'),
    buyerContactChips: el<HTMLDivElement>('#buyer-contact-chips'),
    listBody: el<HTMLTableSectionElement>('#faktura-list'),
    partySelect: el<HTMLSelectElement>('#party-select'),
    issueButton: el<HTMLButtonElement>('#issue'),
    issueOnlyButton: el<HTMLButtonElement>('#issue-only'),
    reviewButton: el<HTMLButtonElement>('#review'),
    partyNote: el<HTMLParagraphElement>('#party-note'),
    copyButton: el<HTMLButtonElement>('#copy-previous'),
    orgnrHint: el<HTMLSpanElement>('#orgnr-hint'),
    vedleggInput: el<HTMLInputElement>('#vedlegg-input'),
    vedleggStatus: el<HTMLParagraphElement>('#vedlegg-status'),
    vedleggList: el<HTMLUListElement>('#vedlegg-list'),
    vedleggQuota: el<HTMLSpanElement>('#vedlegg-quota'),
    vedleggCard: el<HTMLDivElement>('#vedlegg-card'),
    invoiceVedleggStatus: el<HTMLParagraphElement>('#invoice-vedlegg-status'),
    invoiceVedleggInput: el<HTMLInputElement>('#invoice-vedlegg-input'),
    detailCard: el<HTMLDivElement>('#detail-card'),
    detailStatus: el<HTMLParagraphElement>('#detail-status'),
    reviewKiRow: el<HTMLDivElement>('#review-ki-row'),
    reviewCompactAvatar: el<HTMLSpanElement>('#review-compact-avatar'),
    reviewCompactBuyer: el<HTMLHeadingElement>('#review-compact-buyer'),
    reviewCompactSub: el<HTMLParagraphElement>('#review-compact-sub'),
    reviewCompactTotal: el<HTMLDivElement>('#review-compact-total'),
    reviewCompactLines: el<HTMLUListElement>('#review-compact-lines'),
    reviewCompactRows: el<HTMLDListElement>('#review-compact-rows'),
    reviewCompactCallout: el<HTMLDivElement>('#review-compact-callout'),
    reviewCompactCalloutText: el<HTMLSpanElement>('#review-compact-callout-text'),
    reviewMoreDetails: el<HTMLDetailsElement>('#review-more-details'),
    reviewPreviewOpen: el<HTMLButtonElement>('#review-preview-open'),
    reviewPdfDialog: el<HTMLDialogElement>('#review-pdf-dialog'),
    reviewDialogPdf: el<HTMLAnchorElement>('#review-dialog-pdf'),
    reviewDialogEdit: el<HTMLButtonElement>('#review-dialog-edit'),
    reviewDialogClose: el<HTMLButtonElement>('#review-dialog-close'),
    reviewPreviewFallback: el<HTMLParagraphElement>('#review-preview-fallback'),
    listTableWrap: el<HTMLDivElement>('#list-table-wrap'),
    listSortStatus: el<HTMLParagraphElement>('#list-sort-status'),
    listSearchInput: el<HTMLInputElement>('#list-search'),
    listTypeFilter: el<HTMLSelectElement>('#list-type-filter'),
    listYearFilter: el<HTMLSelectElement>('#list-year-filter'),
    listHideCreditedWrap: el<HTMLLabelElement>('#list-hide-credited-wrap'),
    listHideCreditedInput: el<HTMLInputElement>('#list-hide-credited'),
    listFilterReset: el<HTMLButtonElement>('#list-filter-reset'),
    listFilterEmptyReset: el<HTMLButtonElement>('#list-filter-empty-reset'),
    listFilterSummary: el<HTMLParagraphElement>('#list-filter-summary'),
    listStatusPills: [...document.querySelectorAll<HTMLButtonElement>('[data-list-status]')],
    listSortHeaders: [...document.querySelectorAll<HTMLTableCellElement>('[data-sort-th]')],
    listSortButtons: [...document.querySelectorAll<HTMLButtonElement>('[data-sort-col]')],
    paymentCard: el<HTMLDivElement>('#payment-card'),
    paymentForm: el<HTMLFormElement>('#payment-form'),
    paymentStatus: el<HTMLParagraphElement>('#payment-status'),
    paymentSubmit: el<HTMLButtonElement>('#payment-submit'),
    paymentUnpayBtn: el<HTMLButtonElement>('#payment-unpay'),
    refundCard: el<HTMLDivElement>('#refund-card'),
    refundForm: el<HTMLFormElement>('#refund-form'),
    refundStatus: el<HTMLParagraphElement>('#refund-status'),
    refundSubmit: el<HTMLButtonElement>('#refund-submit'),
    reminderCard: el<HTMLDivElement>('#reminder-card'),
    reminderForm: el<HTMLFormElement>('#reminder-form'),
    reminderStatus: el<HTMLParagraphElement>('#reminder-status'),
    reminderKindSelect: el<HTMLSelectElement>('#reminder-kind'),
    reminderSentInput: el<HTMLInputElement>('#reminder-sent-date'),
    reminderDueInput: el<HTMLInputElement>('#reminder-due-date'),
    reminderFeeInput: el<HTMLInputElement>('#reminder-fee'),
    reminderInterestInput: el<HTMLInputElement>('#reminder-interest'),
    reminderNoteInput: el<HTMLInputElement>('#reminder-note'),
    reminderSubmit: el<HTMLButtonElement>('#reminder-submit'),
    writeOffCard: el<HTMLDivElement>('#writeoff-card'),
    writeOffForm: el<HTMLFormElement>('#writeoff-form'),
    writeOffStatus: el<HTMLParagraphElement>('#writeoff-status'),
    writeOffDateInput: el<HTMLInputElement>('#writeoff-date'),
    writeOffVatInput: el<HTMLInputElement>('#writeoff-reclaim-vat'),
    writeOffReasonInput: el<HTMLInputElement>('#writeoff-reason'),
    writeOffSubmit: el<HTMLButtonElement>('#writeoff-submit'),
    creditCard: el<HTMLDivElement>('#credit-card'),
    creditForm: el<HTMLFormElement>('#credit-form'),
    creditStatus: el<HTMLParagraphElement>('#credit-status'),
    creditModeFull: el<HTMLInputElement>('#credit-mode-full'),
    creditModePartial: el<HTMLInputElement>('#credit-mode-partial'),
    creditPartialBox: el<HTMLDivElement>('#credit-partial-box'),
    creditLinesBody: el<HTMLTableSectionElement>('#credit-lines-body'),
    creditPartialPreview: el<HTMLParagraphElement>('#credit-partial-preview'),
    creditNoteInput: el<HTMLTextAreaElement>('#credit-note'),
    creditEhfNotice: el<HTMLParagraphElement>('#credit-ehf-notice'),
    creditSubmit: el<HTMLButtonElement>('#credit-submit'),
    redateCard: el<HTMLDivElement>('#redate-card'),
    redateForm: el<HTMLFormElement>('#redate-form'),
    redateStatus: el<HTMLParagraphElement>('#redate-status'),
    redateIssueDateInput: el<HTMLInputElement>('#redate-issue-date'),
    redateDueDateInput: el<HTMLInputElement>('#redate-due-date'),
    redateDeliveryDateInput: el<HTMLInputElement>('#redate-delivery-date'),
    redateNoteInput: el<HTMLInputElement>('#redate-note'),
    redatePrevMonthBtn: el<HTMLButtonElement>('#redate-prev-month'),
    redateAdvanced: el<HTMLDetailsElement>('#redate-advanced'),
    redateConsequence: el<HTMLParagraphElement>('#redate-consequence'),
    redateFindingsWrap: el<HTMLDivElement>('#redate-findings-wrap'),
    redatePreviewBox: el<HTMLDivElement>('#redate-preview-box'),
    redatePreviewSummary: el<HTMLDListElement>('#redate-preview-summary'),
    redateBlockingList: el<HTMLUListElement>('#redate-blocking'),
    redateWarningsList: el<HTMLUListElement>('#redate-warnings'),
    redateSubmit: el<HTMLButtonElement>('#redate-submit'),
    productPicker: el<HTMLSelectElement>('#product-picker'),
    recurringProductPicker: el<HTMLSelectElement>('#recurring-product-picker'),
    recurringPartySelect: el<HTMLSelectElement>('#recurring-party'),
    recurringForm: el<HTMLFormElement>('#recurring-form'),
    recurringStatus: el<HTMLParagraphElement>('#recurring-status'),
    recurringFormStatus: el<HTMLParagraphElement>('#recurring-form-status'),
    recurringLinesBody: el<HTMLTableSectionElement>('#recurring-lines-body'),
    recurringBody: el<HTMLTableSectionElement>('#recurring-body'),
    recurringSubmitBtn: el<HTMLButtonElement>('#recurring-submit'),
    recurringCancelBtn: el<HTMLButtonElement>('#recurring-cancel'),
    recurringGenerateDueBtn: el<HTMLButtonElement>('#recurring-generate-due'),
    logoStatus: el<HTMLParagraphElement>('#logo-status'),
    logoActions: el<HTMLDivElement>('#logo-actions'),
    logoDropzone: el<HTMLDivElement>('#logo-dropzone'),
    logoPreviewWrap: el<HTMLDivElement>('#logo-preview-wrap'),
    logoPreviewBox: el<HTMLDivElement>('#logo-preview-box'),
    logoSelectorAvatar: el<HTMLSpanElement>('#logo-selector-avatar'),
    logoSelectorName: el<HTMLElement>('#logo-selector-name'),
    logoSelectorOrgnr: el<HTMLElement>('#logo-selector-orgnr'),
    logoDropHint: el<HTMLSpanElement>('#logo-drop-hint'),
    logoEmptyDrop: el<HTMLButtonElement>('#logo-empty-drop'),
    logoEmptyHint: el<HTMLParagraphElement>('#logo-empty-hint'),
    logoFileInput: el<HTMLInputElement>('#logo-file'),
    logoUploadBtn: el<HTMLButtonElement>('#logo-upload-btn'),
    logoDeleteBtn: el<HTMLButtonElement>('#logo-delete-btn'),
    advancedLogoDisclosure: el<HTMLDetailsElement>('#advanced-logo-disclosure'),
    advancedLogoCurrent: el<HTMLSpanElement>('#advanced-logo-current'),
    advancedLogoStatus: el<HTMLParagraphElement>('#advanced-logo-status'),
    advancedLogoDropzone: el<HTMLDivElement>('#advanced-logo-dropzone'),
    advancedLogoBar: el<HTMLDivElement>('#advanced-logo-bar'),
    advancedLogoThumb: el<HTMLDivElement>('#advanced-logo-thumb'),
    advancedLogoActions: el<HTMLDivElement>('#advanced-logo-actions'),
    advancedLogoUploadBtn: el<HTMLButtonElement>('#advanced-logo-upload-btn'),
    advancedLogoDeleteBtn: el<HTMLButtonElement>('#advanced-logo-delete-btn'),
    advancedLogoEmptyDrop: el<HTMLButtonElement>('#advanced-logo-empty-drop'),
    advancedStylePickerRoot,
    advancedStyleSetDefaultBtn: el<HTMLButtonElement>('#advanced-style-set-default'),
    advancedStyleDefaultBadge: el<HTMLSpanElement>('#advanced-style-default-badge'),
    advancedStyleStatus,
    seriesStatus: el<HTMLParagraphElement>('#series-status'),
    seriesPreview: el<HTMLDivElement>('#series-preview'),
    seriesPreviewNumber: el<HTMLElement>('#series-preview-number'),
    seriesPreviewKid: el<HTMLElement>('#series-preview-kid'),
    seriesForm: el<HTMLFormElement>('#series-form'),
    seriesFmtYear: el<HTMLInputElement>('#series-fmt-year'),
    seriesFmtSeq: el<HTMLInputElement>('#series-fmt-seq'),
    seriesExampleYear: el<HTMLElement>('#series-example-year'),
    seriesExampleSeq: el<HTMLElement>('#series-example-seq'),
    seriesDigitsSelect: el<HTMLSelectElement>('#series-digits-select'),
    seriesSeparatorField: el<HTMLLabelElement>('#series-separator-field'),
    seriesSeparatorSelect: el<HTMLSelectElement>('#series-separator-select'),
    seriesNextLabel: el<HTMLElement>('#series-next-label'),
    seriesNextInput: el<HTMLInputElement>('#series-next-input'),
    seriesNextHint: el<HTMLParagraphElement>('#series-next-hint'),
    seriesActions: el<HTMLDivElement>('#series-actions'),
    seriesSubmit: el<HTMLButtonElement>('#series-submit'),
    fakturaTabButtons: [
  ...document.querySelectorAll<HTMLButtonElement>('[data-faktura-tab]'),
],
  };
}

export function focusLineField(root: ParentNode, selector: string, index: number, name: string): void {
  const row = root.querySelectorAll(selector)[index];
  row?.querySelector<HTMLInputElement>(`[name="${name}"]`)?.focus();
}

export function value(root: ParentNode, name: string): string {
  const node = root.querySelector<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(
    `[name="${name}"]`,
  );
  return (node?.value ?? '').trim();
}

/**
 * Rull bare forsiktig hvis detalj- eller handlingskortet ligger utenfor
 * synsfeltet, slik at kompakt tabell og kort står samlet på skjermen når man
 * klikker mellom flere fakturaer.
 */
export function revealPanelBelowList(panel: HTMLElement): void {
  const rect = panel.getBoundingClientRect();
  if (rect.top < 88 || rect.top > window.innerHeight * 0.72) {
    panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
}

/** Diskret pil ved fakturanummeret som roterer når detaljvisningen er åpen. */
export function createRowChevron(): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'invoice-open-chevron');
  svg.setAttribute('width', '12');
  svg.setAttribute('height', '12');
  svg.setAttribute('viewBox', '0 0 12 12');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M4.25 2.5L7.75 6l-3.5 3.5');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.6');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

export function cell(text: string, className?: string): HTMLTableCellElement {
  const td = document.createElement('td');
  if (className !== undefined) td.className = className;
  td.textContent = text;
  return td;
}

export function link(text: string, href: string): HTMLAnchorElement {
  const anchor = document.createElement('a');
  anchor.className = 'btn-link';
  anchor.href = href;
  anchor.textContent = text;
  return anchor;
}

export function button(text: string, onClick: () => void): HTMLButtonElement {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = 'btn-link';
  node.textContent = text;
  node.addEventListener('click', onClick);
  return node;
}

export function appendDetailRow(
  box: HTMLDListElement,
  label: string,
  val: string | Node,
  options: { tone?: 'warn'; noTranslate?: boolean; mono?: boolean } = {},
): void {
  const dt = document.createElement('dt');
  dt.textContent = label;
  const dd = document.createElement('dd');
  if (typeof val === 'string') {
    dd.textContent = val;
  } else {
    dd.append(val);
  }
  if (options.tone !== undefined) dd.dataset.tone = options.tone;
  if (options.noTranslate) dd.setAttribute('data-no-translate', '');
  if (options.mono) dd.classList.add('mono');
  box.append(dt, dd);
}

export function appendTotalRow(
  box: HTMLDListElement,
  label: string,
  amount: string,
  options: { grand?: boolean; sep?: boolean; tone?: 'warn' } = {},
): void {
  const dt = document.createElement('dt');
  dt.textContent = label;
  const dd = document.createElement('dd');
  dd.textContent = amount;
  if (options.grand) {
    dt.classList.add('grand');
    dd.classList.add('grand');
  }
  if (options.sep) {
    dt.classList.add('sep');
    dd.classList.add('sep');
  }
  if (options.tone !== undefined) dd.dataset.tone = options.tone;
  box.append(dt, dd);
}

export function fillDefinitionList(
  box: HTMLDListElement,
  rows: [string, string, 'grand' | 'warn' | null][],
): void {
  box.replaceChildren();
  for (const [label, value, tone] of rows) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    if (tone === 'grand') dd.className = 'grand';
    if (tone === 'warn') dd.dataset.tone = 'warn';
    box.append(dt, dd);
  }
}

export function blank(dom: FakturaDom, name: string): string | null {
  const text = value(dom.form, name);
  return text === '' ? null : text;
}

export function setField(dom: FakturaDom, name: string, fieldValue: string): void {
  const node = dom.form.querySelector<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(
    `[name="${name}"]`,
  );
  if (node !== null) node.value = fieldValue;
}

export function setChecked(dom: FakturaDom, name: string, on: boolean): void {
  const node = dom.form.querySelector<HTMLInputElement>(`[name="${name}"]`);
  if (node !== null) node.checked = on;
}

export function kidWanted(dom: FakturaDom): boolean {
  return dom.form.querySelector<HTMLInputElement>('[name="payment_reference_auto"]')?.checked ?? false;
}
