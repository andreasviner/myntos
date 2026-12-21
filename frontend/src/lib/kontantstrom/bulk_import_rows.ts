import type { Direction } from '../api';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  fillTaxSelect,
  isDeductibleReverseCharge,
  isNonDeductibleReverseCharge,
  narrowTaxSelect,
  reverseChargeHint,
} from '../taxcodes';
import {
  bulkCell,
  fillBulkCategorySelect,
  filteredBulkDrafts,
  isBulkPreviewMode,
  renderBulkSummaryAndActions,
  type BulkDom,
  type BulkDraftRow,
  type BulkState,
} from './bulk_import_summary';
import {
  option,
  parsePaymentMethod,
  paymentMethodOptionLabel,
  supportsPartialVatOverride,
  type KontantstromContext,
} from './state';

export function renderBulkRows(
  ctx: KontantstromContext,
  dom: BulkDom,
  state: BulkState,
  recheckBulkDrafts: (nextEditingKey: number | null) => Promise<void>,
): void {
  function buildBulkEditRow(draft: BulkDraftRow, visibleList: BulkDraftRow[]): HTMLTableRowElement {
    const tr = document.createElement('tr');
    tr.className = 'bulk-edit-row';
    const td = document.createElement('td');
    td.colSpan = 9;

    const grid = document.createElement('div');
    grid.className = 'bulk-edit-grid';

    // 1. Dato
    const dateField = document.createElement('label');
    dateField.className = 'bulk-edit-field';
    dateField.textContent = 'Dato';
    const dateInput = document.createElement('input');
    dateInput.type = 'date';
    dateInput.value = draft.occurred_on;
    dateInput.addEventListener('change', () => {
      draft.occurred_on = dateInput.value;
    });
    dateField.append(dateInput);

    // 2. Retning
    const dirField = document.createElement('label');
    dirField.className = 'bulk-edit-field';
    dirField.textContent = 'Retning';
    const dirSelect = document.createElement('select');
    dirSelect.append(option('ut', 'Penger ut'), option('inn', 'Penger inn'));
    dirSelect.value = draft.direction === 'inn' ? 'inn' : 'ut';
    dirField.append(dirSelect);

    // 3. Kategori
    const catField = document.createElement('label');
    catField.className = 'bulk-edit-field bulk-edit-field-wide';
    catField.textContent = 'Kategori';
    const catSelect = document.createElement('select');
    fillBulkCategorySelect(ctx.catalogue, catSelect, draft.direction === 'inn' ? 'inn' : 'ut');
    catSelect.value = draft.type_code;
    catField.append(catSelect);

    // 4. Beskrivelse
    const descField = document.createElement('label');
    descField.className = 'bulk-edit-field bulk-edit-field-wide';
    descField.textContent = 'Beskrivelse';
    const descInput = document.createElement('input');
    descInput.type = 'text';
    descInput.maxLength = 255;
    descInput.value = draft.description;
    descInput.addEventListener('input', () => {
      draft.description = descInput.value;
    });
    descField.append(descInput);

    // 5. Beløp inkl. mva
    const amountField = document.createElement('label');
    amountField.className = 'bulk-edit-field';
    amountField.textContent = 'Beløp inkl. mva';
    const amountInput = document.createElement('input');
    amountInput.type = 'text';
    amountInput.inputMode = 'decimal';
    amountInput.placeholder = '1250.00';
    amountInput.value = draft.gross_amount;
    amountInput.addEventListener('input', () => {
      draft.gross_amount = amountInput.value;
    });
    amountField.append(amountInput);

    // 6. MVA-kode
    const vatCodeField = document.createElement('label');
    vatCodeField.className = 'bulk-edit-field';
    vatCodeField.textContent = 'MVA-kode';
    const vatCodeSelect = document.createElement('select');
    if (ctx.catalogue) {
      fillTaxSelect(vatCodeSelect, ctx.catalogue.tax_codes);
    }
    const chosenType = ctx.catalogue?.types.find((entry) => entry.code === draft.type_code);
    const chosenNoVatOnly =
      chosenType?.account_number === '1500' || chosenType?.account_number === '2400';
    narrowTaxSelect(vatCodeSelect, chosenType?.books_as ?? null, chosenNoVatOnly);
    vatCodeSelect.value = draft.tax_code || chosenType?.default_tax_code || '0';
    vatCodeField.append(vatCodeSelect);

    const isVatRounding = (grossStr: string, vatFreeStr: string): boolean => {
      const absFree = Math.abs(Number(vatFreeStr));
      const grossVal = Math.abs(Number(grossStr));
      return absFree > 0 && absFree <= 1 && absFree < grossVal * 0.1;
    };

    // 7. MVA-beløp (valgfritt, ved delvis mva, øresavrunding eller avgiftsfritt fradrag)
    const vatAmtField = document.createElement('label');
    vatAmtField.className = 'bulk-edit-field';
    vatAmtField.textContent = 'MVA-beløp (valgfritt)';
    const vatAmtInput = document.createElement('input');
    vatAmtInput.type = 'text';
    vatAmtInput.inputMode = 'decimal';
    vatAmtInput.placeholder = 'Beregnes automatisk';
    vatAmtInput.value = draft.explicit_vat_amount;
    const vatAmtHint = document.createElement('span');
    vatAmtHint.className = 'bulk-edit-hint';
    const updateVatAmtHint = (): void => {
      const code = vatCodeSelect.value;
      const canOverride = supportsPartialVatOverride(ctx.catalogue, code);
      vatAmtInput.disabled = !canOverride;
      if (!canOverride) {
        if (draft.explicit_vat_amount !== '') {
          draft.explicit_vat_amount = '';
          vatAmtInput.value = '';
        }
        const rcHint = reverseChargeHint(code);
        vatAmtHint.textContent =
          rcHint ??
          t(
            'Mva beregnes automatisk for denne koden og kan ikke overstyres.',
            'VAT is calculated automatically for this code and cannot be overridden.',
          );
        return;
      }
      const hasExplicit = draft.explicit_vat_amount.trim() !== '';
      const freeNum = Number(draft.outcome.vat_free_amount);
      if (hasExplicit && draft.outcome.high_vat_warning) {
        const absFreeStr = draft.outcome.vat_free_amount.replace(/^-/, '');
        vatAmtHint.textContent = t(
          `Høy mva: ${kroner(draft.outcome.vat_amount)} mva og ${kroner(absFreeStr)} avgiftsfritt fradrag. Sjekk mot fakturaen.`,
          `High VAT: ${kroner(draft.outcome.vat_amount)} VAT and ${kroner(absFreeStr)} VAT-free deduction. Check against the invoice.`,
        );
      } else if (
        hasExplicit &&
        isVatRounding(draft.outcome.gross_amount, draft.outcome.vat_free_amount)
      ) {
        vatAmtHint.textContent = t(
          `Øresavrunding: ${kroner(draft.outcome.vat_amount)} mva og ${kroner(draft.outcome.vat_free_amount)} uten mva.`,
          `Rounding adjustment: ${kroner(draft.outcome.vat_amount)} VAT and ${kroner(draft.outcome.vat_free_amount)} without VAT.`,
        );
      } else if (hasExplicit && freeNum > 0) {
        vatAmtHint.textContent = t(
          `Delvis mva: ${kroner(draft.outcome.vat_amount)} mva og ${kroner(draft.outcome.vat_free_amount)} uten mva.`,
          `Partial VAT: ${kroner(draft.outcome.vat_amount)} VAT and ${kroner(draft.outcome.vat_free_amount)} without VAT.`,
        );
      } else {
        vatAmtHint.textContent = t(
          'La feltet stå tomt for automatisk mva, eller oppgi faktisk mva fra fakturaen (ved delvis mva, øresavrunding eller avgiftsfritt fradrag).',
          'Leave blank for automatic VAT, or enter the exact VAT from the invoice (for partial VAT, rounding, or VAT-free deductions).',
        );
      }
    };
    updateVatAmtHint();
    vatAmtInput.addEventListener('input', () => {
      draft.explicit_vat_amount = vatAmtInput.value;
      updateVatAmtHint();
    });
    vatAmtField.append(vatAmtInput, vatAmtHint);

    // 8. Motpart
    const partyField = document.createElement('label');
    partyField.className = 'bulk-edit-field';
    partyField.textContent = 'Motpart (valgfritt)';
    const partyFieldInput = document.createElement('input');
    partyFieldInput.type = 'text';
    partyFieldInput.maxLength = 255;
    partyFieldInput.value = draft.party_name;
    partyFieldInput.addEventListener('input', () => {
      draft.party_name = partyFieldInput.value;
    });
    partyField.append(partyFieldInput);

    // 9. Betalt via
    const methodField = document.createElement('label');
    methodField.className = 'bulk-edit-field';
    methodField.textContent = 'Betalt via';
    const methodSelect = document.createElement('select');
    methodSelect.append(
      option('bank', 'Bankkonto'),
      option('kredittkort', 'Kredittkort'),
      option('kontant', 'Kontant'),
    );
    methodSelect.value = draft.payment_method;
    const syncRowCardOption = (): void => {
      const disallowsCard =
        catSelect.value === 'kredittkort_oppgjor' ||
        catSelect.value === 'kundefordring_oppgjor';
      const cardOpt = methodSelect.querySelector<HTMLOptionElement>('option[value="kredittkort"]');
      if (cardOpt !== null) {
        cardOpt.disabled = disallowsCard;
        cardOpt.hidden = disallowsCard;
      }
      if (disallowsCard && methodSelect.value === 'kredittkort') {
        methodSelect.value = 'bank';
        draft.payment_method = 'bank';
      }
    };
    syncRowCardOption();
    methodSelect.addEventListener('change', () => {
      draft.payment_method = parsePaymentMethod(methodSelect.value);
    });
    methodField.append(methodSelect);

    // Koblinger mellom Retning, Kategori og MVA-kode i radredigereren
    dirSelect.addEventListener('change', () => {
      const nextDir: Direction = dirSelect.value === 'inn' ? 'inn' : 'ut';
      draft.direction = nextDir;
      fillBulkCategorySelect(ctx.catalogue, catSelect, nextDir);
      const stillMatches = ctx.catalogue?.types.some(
        (entry) => entry.code === draft.type_code && entry.direction === nextDir,
      );
      if (!stillMatches) {
        draft.type_code = '';
        draft.account_number = '';
        catSelect.value = '';
        narrowTaxSelect(vatCodeSelect, null);
      } else {
        catSelect.value = draft.type_code;
      }
      syncRowCardOption();
    });

    catSelect.addEventListener('change', () => {
      draft.type_code = catSelect.value;
      const picked = ctx.catalogue?.types.find((entry) => entry.code === catSelect.value);
      if (picked !== undefined) {
        draft.direction = picked.direction;
        dirSelect.value = picked.direction;
        draft.account_number = picked.account_number;
        const pickedNoVatOnly =
          picked.account_number === '1500' || picked.account_number === '2400';
        narrowTaxSelect(vatCodeSelect, picked.books_as, pickedNoVatOnly);
        vatCodeSelect.value = picked.default_tax_code;
        draft.tax_code = picked.default_tax_code;
        if (!supportsPartialVatOverride(ctx.catalogue, picked.default_tax_code)) {
          draft.explicit_vat_amount = '';
          vatAmtInput.value = '';
        }
      }
      syncRowCardOption();
      updateVatAmtHint();
    });

    vatCodeSelect.addEventListener('change', () => {
      draft.tax_code = vatCodeSelect.value;
      if (!supportsPartialVatOverride(ctx.catalogue, vatCodeSelect.value)) {
        draft.explicit_vat_amount = '';
        vatAmtInput.value = '';
      }
      updateVatAmtHint();
    });

    grid.append(
      dateField,
      dirField,
      catField,
      descField,
      amountField,
      vatCodeField,
      vatAmtField,
      partyField,
      methodField,
    );

    const bar = document.createElement('div');
    bar.className = 'bulk-edit-bar';

    const leftGroup = document.createElement('div');
    leftGroup.className = 'bulk-edit-bar-group';
    const applyBtn = document.createElement('button');
    applyBtn.type = 'button';
    applyBtn.className = 'btn btn-primary btn-small';
    applyBtn.textContent = 'Kontroller endringer';
    applyBtn.disabled = state.busy;
    applyBtn.addEventListener('click', () => {
      void recheckBulkDrafts(draft.key);
    });

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.className = 'btn btn-ghost btn-small';
    closeBtn.textContent = 'Ferdig';
    closeBtn.disabled = state.busy;
    closeBtn.addEventListener('click', () => {
      void recheckBulkDrafts(null);
    });
    leftGroup.append(applyBtn, closeBtn);

    const navGroup = document.createElement('div');
    navGroup.className = 'bulk-edit-bar-group';
    const currentIdx = visibleList.findIndex((d) => d.key === draft.key);
    const prevDraft = currentIdx > 0 ? visibleList[currentIdx - 1] : null;
    const nextDraft =
      currentIdx >= 0 && currentIdx < visibleList.length - 1 ? visibleList[currentIdx + 1] : null;

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'btn btn-ghost btn-small';
    prevBtn.textContent = 'Forrige rad';
    prevBtn.disabled = state.busy || prevDraft === null;
    prevBtn.addEventListener('click', () => {
      if (prevDraft !== null) void recheckBulkDrafts(prevDraft.key);
    });

    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'btn btn-ghost btn-small';
    nextBtn.textContent = 'Neste rad';
    nextBtn.disabled = state.busy || nextDraft === null;
    nextBtn.addEventListener('click', () => {
      if (nextDraft !== null) void recheckBulkDrafts(nextDraft.key);
    });
    navGroup.append(prevBtn, nextBtn);

    bar.append(leftGroup, navGroup);
    td.append(grid, bar);
    tr.append(td);
    return tr;
  }

  dom.bulkRowsBody.replaceChildren();
  if (state.result === null) return;
  const isPreview = isBulkPreviewMode(state);
  const visible = filteredBulkDrafts(state);
  const colSpan = isPreview ? 9 : 8;

  if (visible.length === 0) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = colSpan;
    td.className = 'bulk-empty-cell';
    td.textContent = 'Ingen rader i dette filteret.';
    tr.append(td);
    dom.bulkRowsBody.append(tr);
    return;
  }

  for (const draft of visible) {
    const row = draft.outcome;
    const isEditing = isPreview && state.editingKey === draft.key;
    const tr = document.createElement('tr');
    if (row.status === 'error') tr.dataset.error = 'true';
    if (isPreview && !draft.included) tr.dataset.excluded = 'true';
    if (isEditing) tr.dataset.editing = 'true';

    if (isPreview) {
      const checkTd = document.createElement('td');
      checkTd.className = 'bulk-col-check';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = draft.included;
      cb.setAttribute('aria-label', `Ta med rad ${draft.row_number}`);
      cb.addEventListener('change', () => {
        draft.included = cb.checked;
        renderBulkSummaryAndActions(dom, state);
        renderBulkRows(ctx, dom, state, recheckBulkDrafts);
      });
      checkTd.append(cb);
      tr.append(checkTd);
    }

    const catCell = document.createElement('td');
    if (row.direction === 'inn' || row.direction === 'ut') {
      const dirBadge = document.createElement('span');
      dirBadge.className = 'bulk-badge';
      if (row.direction === 'ut') dirBadge.dataset.tone = 'neutral';
      dirBadge.textContent = row.direction === 'inn' ? 'Inn' : 'Ut';
      catCell.append(dirBadge);
    }
    const catLabel = document.createElement('span');
    catLabel.textContent = row.type_label ?? '–';
    if (row.direction === 'inn') catLabel.className = 'bulk-dir-in';
    catCell.append(catLabel);
    if (row.account_number !== null) {
      const sub = document.createElement('span');
      sub.className = 'bulk-sub';
      sub.textContent = row.account_number;
      catCell.append(sub);
    }

    const descCell = document.createElement('td');
    descCell.textContent = row.description || '–';
    if (row.party_name !== null && row.party_name !== '') {
      const partySub = document.createElement('span');
      partySub.className = 'bulk-sub';
      partySub.textContent = row.party_name;
      if (row.party_action === 'will_create' || row.party_action === 'created') {
        const badge = document.createElement('span');
        badge.className = 'bulk-badge';
        badge.dataset.tone = 'neutral';
        badge.textContent = 'Ny motpart';
        partySub.prepend(badge);
      }
      descCell.append(partySub);
    }

    const methodCell = bulkCell(paymentMethodOptionLabel(row.payment_method));
    if (row.payment_method === 'kredittkort') {
      const sub = document.createElement('span');
      sub.className = 'bulk-sub';
      sub.textContent = '2385';
      methodCell.append(sub);
    }

    const vatCell = document.createElement('td');
    vatCell.textContent = row.tax_code ?? '–';
    const hasVatAmount = row.status !== 'error' && Number(row.vat_amount) !== 0;
    const isRcDeductible =
      hasVatAmount &&
      (row.reverse_charge_deductible ?? isDeductibleReverseCharge(row.tax_code));
    const isRcNonDeductible =
      hasVatAmount &&
      !isRcDeductible &&
      (Boolean(row.reverse_charge) || isNonDeductibleReverseCharge(row.tax_code));
    if (hasVatAmount) {
      const vatSub = document.createElement('span');
      vatSub.className = 'bulk-sub';
      vatSub.textContent = isRcDeductible
        ? `±${kroner(row.vat_amount)}`
        : kroner(row.vat_amount);
      vatCell.append(vatSub);
    }
    if (isRcDeductible) {
      const rcBadge = document.createElement('span');
      rcBadge.className = 'bulk-badge';
      rcBadge.dataset.tone = 'neutral';
      rcBadge.textContent = 'Omvendt (0 netto)';
      vatCell.append(rcBadge);
    } else if (isRcNonDeductible) {
      const rcBadge = document.createElement('span');
      rcBadge.className = 'bulk-badge';
      rcBadge.dataset.tone = 'warn';
      rcBadge.textContent = 'Omvendt (uten fradrag)';
      vatCell.append(rcBadge);
    }
    const absFree = Math.abs(Number(row.vat_free_amount));
    const isRoundingRow =
      absFree > 0 && absFree <= 1 && absFree < Math.abs(Number(row.gross_amount)) * 0.1;
    if (row.status !== 'error' && row.high_vat_warning) {
      const highVatBadge = document.createElement('span');
      highVatBadge.className = 'bulk-badge';
      highVatBadge.dataset.tone = 'warn';
      highVatBadge.textContent = 'Høy mva';
      vatCell.append(highVatBadge);
    } else if (row.status !== 'error' && isRoundingRow) {
      const roundBadge = document.createElement('span');
      roundBadge.className = 'bulk-badge';
      roundBadge.dataset.tone = 'neutral';
      roundBadge.textContent = 'Avrunding';
      vatCell.append(roundBadge);
    } else if (row.status !== 'error' && Number(row.vat_free_amount) > 0) {
      const splitBadge = document.createElement('span');
      splitBadge.className = 'bulk-badge';
      splitBadge.dataset.tone = 'neutral';
      splitBadge.textContent = 'Delvis mva';
      vatCell.append(splitBadge);
    }

    const amountCell = bulkCell(
      row.gross_amount && Number(row.gross_amount) > 0 ? kroner(row.gross_amount) : '–',
      'num',
    );
    if (row.direction === 'inn' && row.status !== 'error') {
      amountCell.classList.add('bulk-dir-in');
    }

    const statusCell = document.createElement('td');
    const statusWrap = document.createElement('div');
    statusWrap.className = 'bulk-status-cell';
    const statusMain = document.createElement('div');
    statusMain.className = 'bulk-status-main';

    const badge = document.createElement('span');
    badge.className = 'bulk-badge';
    if (isPreview && !draft.included) {
      badge.dataset.tone = 'neutral';
      badge.textContent = 'Hoppes over';
    } else if (row.status === 'error') {
      badge.dataset.tone = 'error';
      badge.textContent = 'Feil';
    } else if (row.status === 'booked') {
      badge.textContent = row.voucher_no ? `Bilag ${row.voucher_no}` : 'Bokført';
    } else if (row.possible_duplicate) {
      badge.dataset.tone = 'warn';
      badge.textContent = 'Mulig duplikat';
    } else if (row.high_vat_warning) {
      badge.dataset.tone = 'warn';
      badge.textContent = 'Sjekk mva';
    } else {
      badge.textContent = 'Klar';
    }
    statusMain.append(badge);
    if (row.status !== 'booked' && (!isPreview || draft.included)) {
      statusMain.append(document.createTextNode(row.message));
    }
    statusWrap.append(statusMain);

    if (isPreview) {
      const editBtn = document.createElement('button');
      editBtn.type = 'button';
      editBtn.className = 'bulk-row-edit-btn';
      editBtn.textContent = isEditing ? 'Lukk' : row.status === 'error' ? 'Rett' : 'Tilpass';
      editBtn.setAttribute('aria-expanded', String(isEditing));
      editBtn.disabled = state.busy;
      editBtn.addEventListener('click', () => {
        if (isEditing) {
          void recheckBulkDrafts(null);
        } else if (state.editingKey !== null) {
          void recheckBulkDrafts(draft.key);
        } else {
          state.editingKey = draft.key;
          renderBulkRows(ctx, dom, state, recheckBulkDrafts);
        }
      });
      statusWrap.append(editBtn);
    }

    statusCell.append(statusWrap);

    tr.append(
      bulkCell(String(row.row_number), 'num'),
      bulkCell(row.occurred_on ? isoDate(row.occurred_on) : '–'),
      catCell,
      descCell,
      methodCell,
      vatCell,
      amountCell,
      statusCell,
    );
    dom.bulkRowsBody.append(tr);

    if (isEditing) {
      dom.bulkRowsBody.append(buildBulkEditRow(draft, visible));
    }
  }
}
