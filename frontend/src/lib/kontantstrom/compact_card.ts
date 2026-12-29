/**
 * Compact "Bekreft og bokfør" confirmation card controller for /kontantstrom/.
 *
 * Keeps everyday receipt and payment booking in one scannable card that fits
 * cleanly on a phone screen while syncing live with the real #entry-form inputs
 * and preserving immediate one-click access to the full editor ("Rediger").
 */
import {
  compactDate,
  compactPaymentMethodLabel,
  counterpartyInitials,
  formatCompactBookingVat,
  formatSignedKroner,
  splitAccountLabel,
} from '../compact_card';
import { buildDocumentIconSvg, createCompactRow } from '../compact_card_dom';
import { renderCompactCompositeLines, summarizeCompositeLines } from '../composite_lines';
import { el, show } from '../dom';
import { t } from '../i18n';
import { parseNorwegianNumber } from '../number_parse';
import { activeDimensions, currentDirection, selectedType, type KontantstromContext } from './state';

const PREVIEWABLE_RASTER_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
  'image/heic',
  'image/heif',
]);

export type LocalPreviewSpec =
  | { kind: 'image'; blob: Blob }
  | { kind: 'pdf'; blob: Blob };

/**
 * Decide whether a locally chosen `File` is safe to preview through an
 * object URL on this origin, returning a type-pinned `Blob` or `null`.
 *
 * Refuses scriptable types (`image/svg+xml`, `text/html`, etc.) even if the
 * filename ends in `.pdf`, and pins PDF blobs strictly to `application/pdf`
 * so an unsandboxed PDF viewer `<iframe>` can never interpret active markup.
 */
export function buildSafeLocalPreview(file: File): LocalPreviewSpec | null {
  const mime = file.type.split(';', 1)[0]?.trim().toLowerCase() ?? '';
  if (PREVIEWABLE_RASTER_TYPES.has(mime)) {
    return { kind: 'image', blob: new Blob([file], { type: mime }) };
  }
  if (mime === 'application/pdf' || (mime === '' && file.name.toLowerCase().endsWith('.pdf'))) {
    return { kind: 'pdf', blob: new Blob([file], { type: 'application/pdf' }) };
  }
  return null;
}

export interface CompactBookingCardController {
  syncAfterSuggestion(): void;
  refresh(): void;
  openFullEditor(focusField?: boolean): void;
  hide(): void;
  setBusy(label: string | null): void;
  isShowing(): boolean;
}

export interface CompactCompositeEligibility {
  lineCount: number;
  allComplete: boolean;
  netDirection: 'inn' | 'ut' | null;
  netAmount: string;
}

/** Decide whether the current form holds a complete single-line or composite booking ready for compact view. */
export function canShowCompactBookingCard(options: {
  isEditingExisting: boolean;
  isSplitting: boolean;
  userOpenedEditor: boolean;
  direction: 'inn' | 'ut' | null;
  typeCode: string;
  occurredOn: string;
  grossAmount: string;
  composite?: CompactCompositeEligibility;
}): boolean {
  if (options.isEditingExisting || options.userOpenedEditor) return false;
  if (options.occurredOn.trim() === '') return false;
  if (options.isSplitting) {
    const comp = options.composite;
    if (comp === undefined || comp.lineCount < 2 || !comp.allComplete) return false;
    if (comp.netDirection === null) return false;
    const netNum = parseNorwegianNumber(comp.netAmount, { decimals: 2 });
    return netNum !== null && netNum > 0;
  }
  if (options.direction === null) return false;
  if (options.typeCode.trim() === '') return false;
  const numeric = parseNorwegianNumber(options.grossAmount, { decimals: 2 });
  return numeric !== null && numeric > 0;
}

/** Pick the clearest compact headline: counterparty name first, then description, then category. */
export function compactBookingTitle(
  partyName: string,
  description: string,
  categoryLabel: string,
): string {
  const party = partyName.trim();
  if (party !== '') return party;
  const desc = description.trim();
  if (desc !== '') return desc;
  const cat = categoryLabel.trim();
  return cat !== '' ? cat : t('Betaling', 'Payment');
}

export function createCompactBookingCard(ctx: KontantstromContext): CompactBookingCardController {
  const card = el<HTMLElement>('#ks-compact-card');
  const badgeRow = el<HTMLDivElement>('#ks-compact-badge-row');
  const badgeText = el<HTMLSpanElement>('#ks-compact-badge-text');
  const avatarEl = el<HTMLSpanElement>('#ks-compact-avatar');
  const titleEl = el<HTMLHeadingElement>('#ks-compact-title');
  const subEl = el<HTMLParagraphElement>('#ks-compact-sub');
  const amountEl = el<HTMLDivElement>('#ks-compact-amount');
  const linesEl = el<HTMLUListElement>('#ks-compact-lines');
  const rowsEl = el<HTMLDListElement>('#ks-compact-rows');
  const dimPickerEl = el<HTMLDivElement>('#ks-compact-dim-picker');
  const calloutEl = el<HTMLDivElement>('#ks-compact-callout');
  const calloutText = el<HTMLSpanElement>('#ks-compact-callout-text');
  const editBtn = el<HTMLButtonElement>('#ks-compact-edit');
  const submitBtn = el<HTMLButtonElement>('#ks-compact-submit');
  const returnRow = el<HTMLParagraphElement>('#ks-compact-return-row');
  const returnBtn = el<HTMLButtonElement>('#ks-compact-return');
  const previewDialog = el<HTMLDialogElement>('#ks-bilag-preview-dialog');
  const previewTitle = el<HTMLHeadingElement>('#ks-bilag-preview-title');
  const previewBody = el<HTMLDivElement>('#ks-bilag-preview-body');
  const previewClose = el<HTMLButtonElement>('#ks-bilag-preview-close');

  let openDimensionId: number | null = null;
  let busyLabel: string | null = null;
  let previewObjectUrls: string[] = [];

  function revokePreviewUrls(): void {
    for (const url of previewObjectUrls) URL.revokeObjectURL(url);
    previewObjectUrls = [];
  }

  function openAttachmentPreview(): void {
    if (ctx.chosen.length === 0) {
      ctx.fileInput.click();
      return;
    }
    revokePreviewUrls();
    previewBody.replaceChildren();
    previewTitle.textContent =
      ctx.chosen.length === 1
        ? ctx.chosen[0]!.name
        : t(`Vedlegg (${ctx.chosen.length} filer)`, `Attachments (${ctx.chosen.length} files)`);
    if (ctx.chosen.length === 1) previewTitle.dataset.noTranslate = '';
    else delete previewTitle.dataset.noTranslate;

    for (const file of ctx.chosen) {
      const preview = buildSafeLocalPreview(file);
      if (preview === null) continue;
      const url = URL.createObjectURL(preview.blob);
      previewObjectUrls.push(url);
      if (preview.kind === 'image') {
        const wrap = document.createElement('div');
        wrap.className = 'compact-preview-dialog__img-wrap';
        const img = document.createElement('img');
        img.src = url;
        img.alt = file.name;
        wrap.append(img);
        previewBody.append(wrap);
      } else {
        const canInline = typeof navigator !== 'undefined' && navigator.pdfViewerEnabled !== false;
        if (canInline) {
          const pane = document.createElement('div');
          pane.className = 'pdf-pane';
          const iframe = document.createElement('iframe');
          iframe.className = 'pdf-frame';
          iframe.src = `${url}#navpanes=0&view=FitH`;
          iframe.title = file.name;
          pane.append(iframe);
          previewBody.append(pane);
        } else {
          const fallback = document.createElement('p');
          fallback.className = 'pdf-text';
          const link = document.createElement('a');
          link.href = url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.className = 'btn btn-ghost btn-small';
          link.textContent = t(`Åpne ${file.name}`, `Open ${file.name}`);
          fallback.append(link);
          previewBody.append(fallback);
        }
      }
    }

    if (previewBody.childElementCount === 0) {
      const unsupported = document.createElement('p');
      unsupported.className = 'pdf-text';
      unsupported.textContent = t(
        'Forhåndsvisning støttes bare for PDF og vanlige bildeformater.',
        'Preview is only supported for PDF and standard image formats.',
      );
      previewBody.append(unsupported);
    }

    if (!previewDialog.open) previewDialog.showModal();
  }

  previewClose.addEventListener('click', () => previewDialog.close());
  previewDialog.addEventListener('close', () => {
    revokePreviewUrls();
    previewBody.replaceChildren();
  });
  previewDialog.addEventListener('click', (event) => {
    if (event.target === previewDialog) previewDialog.close();
  });
  window.addEventListener('pagehide', revokePreviewUrls);

  function hasPendingQuestions(): boolean {
    return (!ctx.askBox.hidden && !ctx.askTurn.hidden) || !ctx.directionConfirm.hidden;
  }

  function currentFormValues() {
    const direction = currentDirection(ctx);
    const amountInput = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
    const dateInput = el<HTMLInputElement>('#date-input');
    return {
      direction,
      typeCode: ctx.typeSelect.value,
      occurredOn: dateInput.value,
      grossAmount: amountInput?.value ?? '',
      partyName: ctx.partyInput.value,
      description: ctx.descriptionBox.value,
      taxCode: ctx.taxSelect.value,
      paymentMethod: ctx.paymentMethodSelect.value,
    };
  }

  function currentCompositeSummary() {
    if (!ctx.splitting || !ctx.catalogue) return null;
    return summarizeCompositeLines(
      ctx.actions.readCompositeLineValues(),
      ctx.catalogue,
      ctx.descriptionBox.value,
    );
  }

  function isEligible(ignoreEditorFlag = false): boolean {
    const vals = currentFormValues();
    const comp = currentCompositeSummary();
    return canShowCompactBookingCard({
      isEditingExisting: ctx.editing !== null,
      isSplitting: ctx.splitting,
      userOpenedEditor: ignoreEditorFlag ? false : ctx.compactEditorOpened,
      direction: vals.direction,
      typeCode: vals.typeCode,
      occurredOn: vals.occurredOn,
      grossAmount: vals.grossAmount,
      composite:
        comp === null
          ? undefined
          : {
              lineCount: comp.lines.length,
              allComplete: comp.allComplete,
              netDirection: comp.netDirection,
              netAmount: comp.netAmount,
            },
    });
  }

  function renderDimensionInlinePicker(): void {
    if (openDimensionId === null) {
      dimPickerEl.replaceChildren();
      show(dimPickerEl, false);
      return;
    }
    const dim = activeDimensions(ctx).find((d) => d.id === openDimensionId);
    const formSelect = ctx.dimensionFields.querySelector<HTMLSelectElement>(
      `select[data-dimension-id="${openDimensionId}"]`,
    );
    if (dim === undefined || formSelect === null) {
      openDimensionId = null;
      dimPickerEl.replaceChildren();
      show(dimPickerEl, false);
      return;
    }
    const picker = document.createElement('select');
    picker.setAttribute('aria-label', dim.description);
    for (const opt of [...formSelect.options]) {
      const clone = document.createElement('option');
      clone.value = opt.value;
      clone.textContent = opt.textContent ?? '';
      clone.selected = opt.selected;
      picker.append(clone);
    }
    picker.addEventListener('change', () => {
      formSelect.value = picker.value;
      formSelect.dispatchEvent(new Event('change', { bubbles: true }));
      openDimensionId = null;
      refresh();
    });
    const doneBtn = document.createElement('button');
    doneBtn.type = 'button';
    doneBtn.className = 'btn btn-ghost btn-small';
    doneBtn.textContent = t('Ferdig', 'Done');
    doneBtn.addEventListener('click', () => {
      openDimensionId = null;
      renderDimensionInlinePicker();
    });
    dimPickerEl.replaceChildren(picker, doneBtn);
    show(dimPickerEl, true);
    picker.focus();
  }

  function refresh(): void {
    const eligibleIgnoringFlag = isEligible(true);
    show(returnRow, eligibleIgnoringFlag && !ctx.formFields.hidden && ctx.editing === null);

    if (card.hidden) return;
    if (!isEligible(false)) {
      hide();
      return;
    }

    const vals = currentFormValues();
    const comp = currentCompositeSummary();
    const isComposite = ctx.splitting && comp !== null && comp.netDirection !== null;
    const dir = isComposite ? comp.netDirection! : vals.direction!;
    const type = isComposite ? undefined : selectedType(ctx);
    const accountNum = isComposite ? '' : ctx.accountSelect.value || type?.account_number || '';
    const categoryLabel = isComposite
      ? t(`Sammensatt bilag (${comp.lines.length} linjer)`, `Composite voucher (${comp.lines.length} lines)`)
      : (type?.label ?? '');
    const title = compactBookingTitle(vals.partyName, vals.description, categoryLabel);

    const usedKi = ctx.lastSuggestion?.ki_used === true;
    badgeText.textContent = usedKi
      ? ctx.chosen.length > 0
        ? t('Myntos KI leste bilaget', 'Myntos AI read the document')
        : t('Foreslått av Myntos KI', 'Suggested by Myntos AI')
      : t('Lest fra bilaget', 'Read from document');
    show(badgeRow, ctx.lastSuggestion !== null);

    avatarEl.textContent = counterpartyInitials(title, dir === 'inn' ? 'I' : 'U');
    avatarEl.classList.toggle('compact-avatar--in', dir === 'inn');
    titleEl.textContent = title;

    const subParts = [
      isComposite
        ? t(`Sammensatt bilag (${comp.lines.length} linjer)`, `Composite voucher (${comp.lines.length} lines)`)
        : ctx.lastSuggestion !== null
          ? t('Forslag', 'Suggestion')
          : null,
      compactDate(vals.occurredOn),
      compactPaymentMethodLabel(vals.paymentMethod),
    ].filter((part): part is string => part !== null && part !== '');
    subEl.textContent = subParts.join(' · ');

    const shownAmount = isComposite ? comp.netAmount : vals.grossAmount;
    amountEl.textContent = formatSignedKroner(shownAmount, dir);
    amountEl.classList.toggle('compact-card__amount--in', dir === 'inn');

    rowsEl.replaceChildren();

    if (isComposite) {
      renderCompactCompositeLines(linesEl, comp.lines);
      show(linesEl, true);
    } else {
      linesEl.replaceChildren();
      show(linesEl, false);

      // 1. Account & category
      const acct = splitAccountLabel(accountNum, categoryLabel);
      const acctWrap = document.createElement('span');
      acctWrap.className = 'compact-row__value';
      if (acct.code !== '') {
        const codeSpan = document.createElement('span');
        codeSpan.className = 'compact-row__code';
        codeSpan.textContent = acct.code;
        acctWrap.append(codeSpan);
      }
      acctWrap.append(document.createTextNode(acct.name));
      rowsEl.append(createCompactRow(t('Konto', 'Account'), acctWrap));

      // 2. VAT
      const vatText = formatCompactBookingVat({
        grossAmount: vals.grossAmount,
        taxCode: vals.taxCode,
        taxCodes: ctx.catalogue?.tax_codes ?? [],
        customVatAmount: ctx.vatAmountInput.value,
      });
      rowsEl.append(createCompactRow(t('MVA', 'VAT'), vatText));
    }

    // 3. Attachment(s)
    if (ctx.chosen.length > 0) {
      const fileBtn = document.createElement('button');
      fileBtn.type = 'button';
      fileBtn.className = 'compact-row__file';
      const iconWrap = document.createElement('span');
      iconWrap.className = 'compact-file-pill';
      iconWrap.append(buildDocumentIconSvg());
      const nameSpan = document.createElement('span');
      nameSpan.className = 'compact-file-name';
      nameSpan.textContent =
        ctx.chosen.length === 1
          ? ctx.chosen[0]!.name
          : t(`${ctx.chosen.length} vedlegg`, `${ctx.chosen.length} attachments`);
      if (ctx.chosen.length === 1) nameSpan.dataset.noTranslate = '';
      fileBtn.append(iconWrap, nameSpan);
      fileBtn.addEventListener('click', openAttachmentPreview);
      rowsEl.append(createCompactRow(t('Bilag', 'Document'), fileBtn));
    } else {
      const addFileBtn = document.createElement('button');
      addFileBtn.type = 'button';
      addFileBtn.className = 'compact-row__action';
      addFileBtn.textContent = t('Legg til bilag', 'Add document');
      addFileBtn.addEventListener('click', () => ctx.fileInput.click());
      rowsEl.append(createCompactRow(t('Bilag', 'Document'), addFileBtn));
    }

    // 4. Active company dimensions (Prosjekt, Avdeling, etc.) for single-line entries
    if (!isComposite) {
      for (const dim of activeDimensions(ctx)) {
        const formSelect = ctx.dimensionFields.querySelector<HTMLSelectElement>(
          `select[data-dimension-id="${dim.id}"]`,
        );
        const selectedOption = formSelect?.selectedOptions[0];
        const hasValue = Boolean(formSelect && formSelect.value !== '');
        const dimBtn = document.createElement('button');
        dimBtn.type = 'button';
        dimBtn.className = hasValue ? 'compact-row__file' : 'compact-row__action';
        dimBtn.textContent = hasValue
          ? (selectedOption?.textContent ?? '')
          : t('Legg til', 'Add');
        dimBtn.addEventListener('click', () => {
          openDimensionId = openDimensionId === dim.id ? null : dim.id;
          renderDimensionInlinePicker();
        });
        rowsEl.append(createCompactRow(dim.description, dimBtn));
      }
      renderDimensionInlinePicker();
    } else {
      openDimensionId = null;
      dimPickerEl.replaceChildren();
      show(dimPickerEl, false);
    }

    // 5. Contextual callout (reverse-charge hint or distinct description)
    const reverseHint =
      !isComposite && !ctx.taxReverseHint.hidden ? ctx.taxReverseHint.textContent?.trim() ?? '' : '';
    const descTrim = vals.description.trim();
    const callout =
      reverseHint !== ''
        ? reverseHint
        : descTrim !== '' && descTrim !== title
          ? descTrim
          : '';
    calloutText.textContent = callout;
    show(calloutEl, callout !== '');

    // 6. Primary action state
    const pendingQuestions = hasPendingQuestions();
    if (busyLabel !== null) {
      submitBtn.disabled = true;
      submitBtn.textContent = busyLabel;
    } else {
      submitBtn.disabled = pendingQuestions || ctx.submit.disabled;
      submitBtn.textContent = t('Bekreft og bokfør', 'Confirm and post');
    }
  }

  function showCompact(): void {
    ctx.compactEditorOpened = false;
    ctx.formFields.hidden = true;
    ctx.manualRow.hidden = true;
    card.hidden = false;
    show(returnRow, false);
    refresh();
  }

  function syncAfterSuggestion(): void {
    // Keep the manual form folded while follow-up questions are active so the
    // user answers calmly first; `#manual-row` («Fyll inn detaljer manuelt»)
    // stays visible right beneath the question card to unhide the form anytime.
    if (hasPendingQuestions() && !ctx.compactEditorOpened && ctx.editing === null) {
      card.hidden = true;
      ctx.formFields.hidden = true;
      ctx.manualRow.hidden = false;
      show(returnRow, false);
      return;
    }
    if (isEligible(false)) {
      showCompact();
      return;
    }
    if (!card.hidden) {
      refresh();
      return;
    }
    ctx.actions.revealFields();
  }

  function openFullEditor(focusField = false): void {
    ctx.compactEditorOpened = true;
    openDimensionId = null;
    card.hidden = true;
    ctx.actions.revealFields();
    show(returnRow, isEligible(true) && ctx.editing === null);
    if (focusField) {
      if (ctx.splitting) {
        ctx.lineList.querySelector<HTMLSelectElement>('select.line-type-select')?.focus();
      } else {
        ctx.typeSelect.focus();
      }
    }
  }

  function hide(): void {
    openDimensionId = null;
    busyLabel = null;
    card.hidden = true;
    show(returnRow, false);
    show(dimPickerEl, false);
  }

  function setBusy(label: string | null): void {
    busyLabel = label;
    if (!card.hidden) refresh();
  }

  function isShowing(): boolean {
    return !card.hidden;
  }

  editBtn.addEventListener('click', () => openFullEditor(true));
  returnBtn.addEventListener('click', () => {
    if (isEligible(true)) showCompact();
  });
  submitBtn.addEventListener('click', () => {
    if (submitBtn.disabled) return;
    ctx.actions.submitForm();
  });

  return {
    syncAfterSuggestion,
    refresh,
    openFullEditor,
    hide,
    setBusy,
    isShowing,
  };
}
