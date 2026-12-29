/**
 * Inline native `<dialog>` Quick-Edit modal for unexecuted KI chat proposals
 * (`utkast_faktura`, `utkast_tilbud`, `produkt`) plus re-exports for live
 * preview (`openProposalPreviewDialog`) and local-edit payload tracking.
 *
 * Recalculates VAT & totals via exact BigInt øre arithmetic (`proposal_math.ts`),
 * marks edited proposals in `EDITED_CHAT_PROPOSALS`, and provides 1-click manual
 * handoff to `/faktura/` or `/tilbud/`.
 */

import type { Company } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { setStatus, show } from '../dom';
import { formatDecimalInput, formatPriceInput } from '../format';
import { t } from '../i18n';
import { storeKiHandoff } from '../kirouter';
import { activeCompanyId } from '../tenant';
import { extractPreviewCard } from './preview_card_types';
import {
  applyInvoiceQuickEdit,
  applyProductQuickEdit,
  applyQuoteQuickEdit,
  buildExecuteActionBase,
  buildFakturaHandoffFromProposal,
  buildTilbudHandoffFromProposal,
  calculateDocumentTotals,
  calculateProductPrices,
  canQuickEditProposal,
  EDITED_CHAT_PROPOSALS,
  formatProposalAmount,
  getSalesVatSelectOptions,
  isProductProposal,
  isProposalExecuting,
  isProposalLocallyEdited,
  markProposalLocallyEdited,
  proposalCurrencyCode,
  readDueDays,
  readValidDays,
  strVal,
  type EditableLineDraft,
} from './proposal_math';
import {
  closeModalSafe,
  openProposalPreviewDialog,
  showModalSafe,
  type ProposalPreviewOptions,
} from './proposal_preview_dialog';

export {
  buildExecuteActionBase,
  canQuickEditProposal,
  EDITED_CHAT_PROPOSALS,
  isProposalLocallyEdited,
  markProposalLocallyEdited,
  openProposalPreviewDialog,
  type ProposalPreviewOptions,
};

export interface ProposalEditOptions {
  onUpdated: () => void;
}

let editDialogEl: HTMLDialogElement | null = null;

function makeCloseSvg(): SVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const mk = (tag: string, attrs: Record<string, string>): SVGElement => {
    const node =
      typeof document.createElementNS === 'function'
        ? document.createElementNS(ns, tag)
        : (document.createElement(tag) as unknown as SVGElement);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const svg = mk('svg', { viewBox: '0 0 16 16', width: '15', height: '15', fill: 'none', 'aria-hidden': 'true' });
  svg.append(
    mk('path', { d: 'M4 4l8 8M12 4l-8 8', stroke: 'currentColor', 'stroke-width': '1.65', 'stroke-linecap': 'round' }),
  );
  return svg;
}

function makeInput(
  type: string,
  name: string,
  value: string,
  opts: { inputMode?: string; min?: string; max?: string; placeholder?: string; ariaLabel?: string } = {},
): HTMLInputElement {
  const inp = document.createElement('input');
  inp.type = type;
  inp.name = name;
  inp.value = value;
  if (opts.inputMode) inp.inputMode = opts.inputMode;
  if (opts.min !== undefined) inp.min = opts.min;
  if (opts.max !== undefined) inp.max = opts.max;
  if (opts.placeholder) inp.placeholder = opts.placeholder;
  if (opts.ariaLabel) inp.setAttribute('aria-label', opts.ariaLabel);
  return inp;
}

function makeTextarea(name: string, value: string, rows = 2): HTMLTextAreaElement {
  const area = document.createElement('textarea');
  area.name = name;
  area.rows = rows;
  area.value = value;
  return area;
}

function ensureEditDialog(): HTMLDialogElement {
  if (editDialogEl !== null && editDialogEl.isConnected) return editDialogEl;
  const dialog = document.createElement('dialog');
  dialog.className = 'compact-edit-dialog';
  dialog.setAttribute('aria-labelledby', 'proposal-edit-title');
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) closeModalSafe(dialog);
  });
  dialog.addEventListener('close', () => {
    dialog.replaceChildren();
  });
  if (document.body && typeof document.body.append === 'function') document.body.append(dialog);
  editDialogEl = dialog;
  return dialog;
}

function makeLabeledField(labelText: string, control: HTMLElement, wide = false): HTMLLabelElement {
  const label = document.createElement('label');
  label.className = wide ? 'compact-edit-field compact-edit-field--wide' : 'compact-edit-field';
  const span = document.createElement('span');
  span.className = 'compact-edit-field__label';
  span.textContent = labelText;
  label.append(span, control);
  return label;
}

function makeVatSelect(
  currentCode: string,
  name: string,
  vatRegistered: boolean,
  ariaLabel?: string,
): HTMLSelectElement {
  const select = document.createElement('select');
  select.className = 'compact-edit-select';
  select.name = name;
  if (ariaLabel) select.setAttribute('aria-label', ariaLabel);
  const defaultCode = vatRegistered ? '3' : '0';
  const resolved = currentCode.trim() !== '' ? currentCode.trim() : defaultCode;
  const options = getSalesVatSelectOptions(vatRegistered);
  if (!options.some((opt) => opt.code === resolved)) {
    const extra = document.createElement('option');
    extra.value = resolved;
    extra.textContent = t(`Kode ${resolved}`, `Code ${resolved}`);
    select.append(extra);
  }
  for (const item of options) {
    const opt = document.createElement('option');
    opt.value = item.code;
    opt.textContent = item.label;
    select.append(opt);
  }
  select.value = resolved;
  return select;
}

/**
 * Open an inline native `<dialog>` to edit small details on a pending invoice,
 * quote, order confirmation, or product before creating it, with a 1-click
 * manual handoff to `/faktura/` or `/tilbud/`.
 */
export function openProposalQuickEditDialog(
  proposal: ChatActionProposal,
  company: Company,
  options: ProposalEditOptions,
): HTMLDialogElement {
  const dialog = ensureEditDialog();
  const initialActiveId = activeCompanyId();
  if (
    proposal.executed ||
    isProposalExecuting(proposal) ||
    (initialActiveId !== null && initialActiveId !== company.id)
  ) {
    return dialog;
  }
  const payload = proposal.payload ?? {};
  const vatRegistered = company.vat_registered === true;
  const defaultTaxCode = vatRegistered ? '3' : '0';
  const isInvoice = proposal.action_type === 'utkast_faktura';
  const isQuote = proposal.action_type === 'utkast_tilbud';
  const isOrder = isQuote && payload.kind === 'ordrebekreftelse';
  const isProduct = isProductProposal(proposal);

  const head = document.createElement('header');
  head.className = 'compact-edit-dialog__head';
  const title = document.createElement('h2');
  title.className = 'compact-edit-dialog__title';
  title.id = 'proposal-edit-title';
  title.textContent = isInvoice
    ? t('Rediger fakturautkast', 'Edit invoice draft')
    : isOrder
      ? t('Rediger ordrebekreftelse', 'Edit order confirmation')
      : isQuote
        ? t('Rediger tilbudsutkast', 'Edit quote draft')
        : t('Rediger produkt', 'Edit product');

  const closeIconBtn = document.createElement('button');
  closeIconBtn.type = 'button';
  closeIconBtn.className = 'compact-edit-dialog__close';
  const closeLabel = t('Lukk', 'Close');
  closeIconBtn.setAttribute('aria-label', closeLabel);
  closeIconBtn.title = closeLabel;
  closeIconBtn.append(makeCloseSvg());
  closeIconBtn.addEventListener('click', () => closeModalSafe(dialog));
  head.append(title, closeIconBtn);

  const form = document.createElement('form');
  form.className = 'compact-edit-dialog__form';
  form.noValidate = true;

  const body = document.createElement('div');
  body.className = 'compact-edit-dialog__body';

  const errBox = document.createElement('p');
  errBox.className = 'status compact-edit-dialog__error';
  errBox.dataset.role = 'edit-error';
  errBox.hidden = true;

  const summaryBar = document.createElement('div');
  summaryBar.className = 'compact-edit-summary';
  summaryBar.dataset.role = 'edit-live-summary';

  const currency = proposalCurrencyCode(proposal);
  let submitHandler: () => { ok: boolean; error?: string };

  if (isProduct) {
    const prodBody =
      typeof payload.body === 'object' && payload.body !== null && !Array.isArray(payload.body)
        ? (payload.body as Record<string, unknown>)
        : {};
    const nameInput = makeInput('text', 'name', strVal(prodBody.name) || extractPreviewCard(proposal)?.title || '');
    const rawUnitPrice = strVal(prodBody.unit_price) || proposal.preview_total || '0.00';
    const priceInput = makeInput('text', 'unit_price', formatPriceInput(rawUnitPrice) || rawUnitPrice, {
      inputMode: 'decimal',
    });
    const unitInput = makeInput('text', 'unit', strVal(prodBody.unit) || 'stk');
    const vatSelect = makeVatSelect(strVal(prodBody.tax_code) || defaultTaxCode, 'tax_code', vatRegistered);
    const descInput = makeTextarea('description', strVal(prodBody.description));

    const grid = document.createElement('div');
    grid.className = 'compact-edit-grid';
    grid.append(
      makeLabeledField(t('Produktnavn', 'Product name'), nameInput, true),
      makeLabeledField(t('Pris eks. mva', 'Price excl. VAT'), priceInput),
      makeLabeledField(t('Enhet', 'Unit'), unitInput),
      makeLabeledField(t('Mva-kode', 'VAT code'), vatSelect, true),
      makeLabeledField(t('Beskrivelse (valgfritt)', 'Description (optional)'), descInput, true),
    );

    const syncProdSummary = (): void => {
      const calc = calculateProductPrices(priceInput.value, vatSelect.value);
      summaryBar.textContent = calc
        ? t(
            `Eks. mva: ${formatProposalAmount(calc.net, currency)} · Inkl. mva: ${formatProposalAmount(calc.gross, currency)}`,
            `Excl. VAT: ${formatProposalAmount(calc.net, currency)} · Incl. VAT: ${formatProposalAmount(calc.gross, currency)}`,
          )
        : '';
    };
    priceInput.addEventListener('input', syncProdSummary);
    vatSelect.addEventListener('change', syncProdSummary);
    syncProdSummary();

    body.append(errBox, grid, summaryBar);
    submitHandler = () =>
      applyProductQuickEdit(proposal, {
        name: nameInput.value,
        unitPrice: priceInput.value,
        unit: unitInput.value,
        taxCode: vatSelect.value,
        description: descInput.value,
        defaultTaxCode,
      });
  } else {
    const buyerInput = makeInput('text', 'buyer_name', strVal(payload.buyer_name));
    const dueOrValidInput = isInvoice
      ? makeInput('number', 'due_days', String(readDueDays(payload.due_days, 14)), { min: '0', max: '365' })
      : isOrder
        ? makeInput('date', 'delivery_date', strVal(payload.delivery_date))
        : makeInput('number', 'valid_days', String(readValidDays(payload.valid_days, 30)), { min: '1', max: '365' });
    const noteInput = makeTextarea(isInvoice ? 'note' : 'intro_text', isInvoice ? strVal(payload.note) : strVal(payload.intro_text));
    const termsInput = makeTextarea('terms_text', strVal(payload.terms_text));

    const grid = document.createElement('div');
    grid.className = 'compact-edit-grid';
    grid.append(
      makeLabeledField(t('Kunde', 'Customer'), buyerInput),
      makeLabeledField(
        isInvoice
          ? t('Forfall (dager)', 'Due in (days)')
          : isOrder
            ? t('Leveringsdato', 'Delivery date')
            : t('Gyldig i (dager)', 'Valid for (days)'),
        dueOrValidInput,
      ),
    );
    if (isInvoice) {
      grid.append(makeLabeledField(t('Merknad (valgfritt)', 'Note (optional)'), noteInput, true));
    } else {
      grid.append(
        makeLabeledField(t('Innledning (valgfritt)', 'Introduction (optional)'), noteInput, true),
        makeLabeledField(t('Betingelser (valgfritt)', 'Terms (optional)'), termsInput, true),
      );
    }

    const linesHeading = document.createElement('div');
    linesHeading.className = 'compact-edit-lines-head';
    const linesTitle = document.createElement('span');
    linesTitle.textContent = t('Linjer', 'Lines');
    const addLineBtn = document.createElement('button');
    addLineBtn.type = 'button';
    addLineBtn.className = 'btn btn-ghost btn-small';
    addLineBtn.dataset.role = 'edit-add-line';
    addLineBtn.textContent = t('+ Legg til linje', '+ Add line');
    linesHeading.append(linesTitle, addLineBtn);

    const linesWrap = document.createElement('div');
    linesWrap.className = 'compact-edit-lines';

    const rawLines = Array.isArray(payload.lines) ? payload.lines : [];
    const lineState: EditableLineDraft[] =
      rawLines.length > 0
        ? rawLines
            .map((item, rawIdx) => ({ item, rawIdx }))
            .filter(
              (entry): entry is { item: Record<string, unknown>; rawIdx: number } =>
                typeof entry.item === 'object' && entry.item !== null,
            )
            .map(({ item: ln, rawIdx }) => {
              const rawQty = strVal(ln.quantity) || '1';
              const rawPrice = strVal(ln.unit_price) || '0.00';
              return {
                description: strVal(ln.description),
                quantity: formatDecimalInput(rawQty) || rawQty,
                unit_price: formatPriceInput(rawPrice) || rawPrice,
                tax_code: strVal(ln.tax_code) || defaultTaxCode,
                unit: strVal(ln.unit) || undefined,
                unit_code: strVal(ln.unit_code) || undefined,
                discount_percent: strVal(ln.discount_percent) || undefined,
                sourceIndex: rawIdx,
              };
            })
        : [{ description: '', quantity: '1', unit_price: '0.00', tax_code: defaultTaxCode, sourceIndex: null }];

    const syncDocSummary = (): void => {
      const calc = calculateDocumentTotals(
        lineState.map((ln) => ({
          description: ln.description,
          quantity: ln.quantity,
          unit_price: ln.unit_price,
          tax_code: ln.tax_code,
          discount_percent: ln.discount_percent ?? '0',
        })),
        { allowThousandsDot: true, defaultTaxCode },
      );
      summaryBar.textContent = t(
        `Sum eks. mva: ${formatProposalAmount(calc.totalEksMva, currency)} · Mva: ${formatProposalAmount(calc.totalMva, currency)} · Totalt: ${formatProposalAmount(calc.totalInklMva, currency)}`,
        `Excl. VAT: ${formatProposalAmount(calc.totalEksMva, currency)} · VAT: ${formatProposalAmount(calc.totalMva, currency)} · Total: ${formatProposalAmount(calc.totalInklMva, currency)}`,
      );
    };

    const renderLines = (): void => {
      linesWrap.replaceChildren();
      lineState.forEach((ln, idx) => {
        const row = document.createElement('div');
        row.className = 'compact-edit-line';
        row.dataset.lineIndex = String(idx);

        const descInp = makeInput('text', `line_desc_${idx}`, ln.description, {
          placeholder: t('Beskrivelse', 'Description'),
          ariaLabel: t(`Beskrivelse linje ${idx + 1}`, `Line ${idx + 1} description`),
        });
        descInp.addEventListener('input', () => {
          ln.description = descInp.value;
        });

        const qtyInp = makeInput('text', `line_qty_${idx}`, ln.quantity, {
          inputMode: 'decimal',
          placeholder: t('Antall', 'Qty'),
          ariaLabel: t(`Antall linje ${idx + 1}`, `Line ${idx + 1} quantity`),
        });
        qtyInp.addEventListener('input', () => {
          ln.quantity = qtyInp.value;
          syncDocSummary();
        });

        const priceInp = makeInput('text', `line_price_${idx}`, ln.unit_price, {
          inputMode: 'decimal',
          placeholder: t('Enhetspris', 'Unit price'),
          ariaLabel: t(`Enhetspris linje ${idx + 1}`, `Line ${idx + 1} unit price`),
        });
        priceInp.addEventListener('input', () => {
          ln.unit_price = priceInp.value;
          syncDocSummary();
        });

        const vatSel = makeVatSelect(
          ln.tax_code,
          `line_vat_${idx}`,
          vatRegistered,
          t(`Mva-kode linje ${idx + 1}`, `Line ${idx + 1} VAT code`),
        );
        vatSel.addEventListener('change', () => {
          ln.tax_code = vatSel.value;
          syncDocSummary();
        });

        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.className = 'btn btn-ghost btn-small compact-edit-line__remove';
        removeBtn.textContent = t('Fjern', 'Remove');
        show(removeBtn, lineState.length > 1);
        removeBtn.addEventListener('click', () => {
          if (lineState.length <= 1) return;
          lineState.splice(idx, 1);
          renderLines();
          syncDocSummary();
        });

        const numsRow = document.createElement('div');
        numsRow.className = 'compact-edit-line__nums';
        numsRow.append(
          makeLabeledField(t('Antall', 'Qty'), qtyInp),
          makeLabeledField(t('Pris eks. mva', 'Price excl. VAT'), priceInp),
          makeLabeledField(t('Mva', 'VAT'), vatSel),
          removeBtn,
        );
        row.append(makeLabeledField(t('Beskrivelse', 'Description'), descInp, true), numsRow);
        linesWrap.append(row);
      });
    };

    addLineBtn.addEventListener('click', () => {
      lineState.push({
        description: '',
        quantity: '1',
        unit_price: '0.00',
        tax_code: defaultTaxCode,
        sourceIndex: null,
      });
      renderLines();
      syncDocSummary();
      const addedDesc = linesWrap.querySelector?.<HTMLInputElement>(
        `input[name="line_desc_${lineState.length - 1}"]`,
      );
      if (addedDesc && typeof addedDesc.focus === 'function') addedDesc.focus();
    });

    renderLines();
    syncDocSummary();
    body.append(errBox, grid, linesHeading, linesWrap, summaryBar);

    submitHandler = () =>
      isInvoice
        ? applyInvoiceQuickEdit(proposal, {
            buyerName: buyerInput.value,
            dueDays: dueOrValidInput.value,
            note: noteInput.value,
            lines: lineState,
            defaultTaxCode,
          })
        : applyQuoteQuickEdit(proposal, {
            buyerName: buyerInput.value,
            validDays: isOrder ? '' : dueOrValidInput.value,
            deliveryDate: isOrder ? dueOrValidInput.value : '',
            introText: noteInput.value,
            termsText: termsInput.value,
            lines: lineState,
            defaultTaxCode,
          });
  }

  const footer = document.createElement('footer');
  footer.className = 'compact-edit-dialog__footer';
  const footLeft = document.createElement('div');
  footLeft.className = 'compact-edit-dialog__foot-left';
  if (isInvoice || isQuote) {
    const manualBtn = document.createElement('button');
    manualBtn.type = 'button';
    manualBtn.className = 'btn-link';
    manualBtn.dataset.role = 'edit-open-manual';
    manualBtn.textContent = isInvoice
      ? t('Rediger manuelt i Faktura', 'Edit manually in Invoices')
      : t('Rediger manuelt i Tilbud og ordre', 'Edit manually in Quotes & orders');
    manualBtn.addEventListener('click', () => {
      const activeId = activeCompanyId();
      if (
        (activeId !== null && activeId !== company.id) ||
        proposal.executed ||
        isProposalExecuting(proposal)
      ) {
        closeModalSafe(dialog);
        return;
      }
      submitHandler();
      const handoff = isInvoice
        ? buildFakturaHandoffFromProposal(company.id, proposal, defaultTaxCode)
        : buildTilbudHandoffFromProposal(company.id, proposal, defaultTaxCode);
      if (handoff !== null) storeKiHandoff(handoff);
      closeModalSafe(dialog);
      window.location.href = isInvoice ? '/faktura/' : '/tilbud/';
    });
    footLeft.append(manualBtn);
  }

  const footRight = document.createElement('div');
  footRight.className = 'compact-edit-dialog__foot-right';
  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost btn-small';
  cancelBtn.dataset.role = 'edit-cancel';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', () => closeModalSafe(dialog));

  const saveBtn = document.createElement('button');
  saveBtn.type = 'submit';
  saveBtn.className = 'btn btn-primary btn-small';
  saveBtn.dataset.role = 'edit-save';
  saveBtn.textContent = t('Lagre endringer', 'Save changes');
  footRight.append(cancelBtn, saveBtn);
  footer.append(footLeft, footRight);

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    show(errBox, false);
    const currentActiveId = activeCompanyId();
    if (
      (currentActiveId !== null && currentActiveId !== company.id) ||
      proposal.executed ||
      isProposalExecuting(proposal)
    ) {
      closeModalSafe(dialog);
      return;
    }
    const result = submitHandler();
    if (!result.ok) {
      setStatus(errBox, result.error ?? t('Kontroller feltene.', 'Check the fields.'));
      return;
    }
    closeModalSafe(dialog);
    options.onUpdated();
  });

  form.append(body, footer);
  dialog.replaceChildren(head, form);
  showModalSafe(dialog);
  return dialog;
}
