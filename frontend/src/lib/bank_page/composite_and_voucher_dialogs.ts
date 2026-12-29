import {
  confirmBankMatch,
  createCompositeFromBankLine,
  listUnmatchedBankVouchers,
  matchMultipleVouchersToBankLine,
  type BankLine,
  type CompanyCatalogue,
  type CompositeFromBankLineItemPayload,
  type UnmatchedBankVoucher,
} from '../api';
import {
  filterAndSortVoucherCandidates,
  fromOre,
  summariseComposite,
  summariseVoucherMatch,
  toOre,
} from '../bank-rules';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import { isVatActiveOn } from '../oppgjor';
import {
  NON_DEDUCTIBLE_REVERSE_CHARGE_CODES,
  fillTaxSelect,
  narrowTaxSelect,
} from '../taxcodes';
import {
  describe,
  findEntryType,
  getCatalogueForDate,
  lockLineAction,
  mayWrite,
  message,
  node,
  populateGroupedTypeSelect,
  populatePartySelect,
  proposedDescription,
  readDimensionPickers,
  renderDimensionPickers,
  signed,
  signedFromDecimal,
  unlockLineAction,
  type BankPageContext,
} from './state';
import { isSubledgerSettlementType } from './subledger_settlement';

export interface CompositeAndVoucherDialogsController {
  openCompositeDialog(line: BankLine): void;
  openMultiVoucherDialog(line: BankLine): Promise<void>;
}

export function createCompositeAndVoucherDialogs(
  ctx: BankPageContext,
): CompositeAndVoucherDialogsController {
  // --- Dialog 2: Del opp en banklinje i sammensatt bilag ------------------------------

  const compositeDialog = el<HTMLDialogElement>('#composite-dialog');
  const compositeRowsEl = el<HTMLDivElement>('#composite-rows');
  const compositeStatus = el<HTMLParagraphElement>('#composite-status');
  const compositeSubmitBtn = el<HTMLButtonElement>('#composite-submit');
  const compositePartyEl = el<HTMLSelectElement>('#composite-party');

  let compositeLine: BankLine | null = null;
  let compositeCatalogue: CompanyCatalogue | null = null;
  let compositeVatActive = false;
  let compositeOpenSeq = 0;

  function fillCompositeRowTaxSelect(
    taxSelect: HTMLSelectElement,
    typeCode: string,
    keepSelected: boolean,
  ): void {
    const prev = taxSelect.value;
    const rawCodes = (compositeCatalogue ?? ctx.catalogue)?.tax_codes ?? [];
    const codes =
      !compositeVatActive && ((compositeCatalogue ?? ctx.catalogue)?.vat_registered ?? false)
        ? rawCodes.filter(
            (code) =>
              code.code === '0' ||
              (ctx.company.orgnr !== null && NON_DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code.code)),
          )
        : rawCodes;
    fillTaxSelect(taxSelect, codes.length > 0 ? codes : rawCodes);
    const fallback = node('option', t('Standard for kategorien', 'Default for category'));
    fallback.value = '';
    taxSelect.prepend(fallback);
    const activeCat = compositeCatalogue ?? ctx.catalogue;
    const entry =
      activeCat?.types.find((item) => item.code === typeCode) ?? findEntryType(ctx, typeCode);
    const noVatOnly = isSubledgerSettlementType(typeCode);
    narrowTaxSelect(taxSelect, entry?.books_as ?? null, noVatOnly);
    const hasVisibleOption = (val: string): boolean =>
      val === '' || Array.from(taxSelect.options).some((opt) => !opt.hidden && opt.value === val);
    if (noVatOnly) {
      taxSelect.value = prev === '0' ? '0' : '';
    } else if (keepSelected && hasVisibleOption(prev)) {
      taxSelect.value = prev;
    } else {
      taxSelect.value = '';
    }
  }

  function updateCompositeTally(): void {
    if (compositeLine === null) return;
    const rows = Array.from(compositeRowsEl.querySelectorAll<HTMLElement>('.comp-row'));
    const inputs = rows.map((row) => {
      const typeCode = row.querySelector<HTMLSelectElement>('.comp-type')?.value ?? '';
      const activeCat = compositeCatalogue ?? ctx.catalogue;
    const entry =
      activeCat?.types.find((item) => item.code === typeCode) ?? findEntryType(ctx, typeCode);
      const amount = row.querySelector<HTMLInputElement>('.comp-amount')?.value ?? '';
      return { direction: entry?.direction ?? null, grossAmount: amount };
    });
    const summary = summariseComposite(compositeLine.amount, compositeLine.direction, inputs);
    el('#comp-target').textContent = signed(compositeLine);
    el('#comp-net').textContent = signedFromDecimal(summary.netDecimal);
    const diffEl = el('#comp-diff');
    diffEl.textContent = summary.isExact
      ? t('0,00 kr (går opp)', 'NOK 0.00 (balanced)')
      : signedFromDecimal(summary.diffDecimal);
    diffEl.classList.toggle('tally-ok', summary.isExact);
    diffEl.classList.toggle('tally-err', !summary.isExact);
    compositeSubmitBtn.disabled = !summary.isExact;

    // Tillat bare fjerning så lenge det blir minst 2 linjer igjen.
    for (const btn of compositeRowsEl.querySelectorAll<HTMLButtonElement>('.comp-remove')) {
      btn.disabled = rows.length <= 2;
    }
  }

  function addCompositeRow(defaultDirection?: 'inn' | 'ut'): void {
    const row = node('div', undefined, 'comp-row');
    const grid = node('div', undefined, 'comp-row-grid');

    const typeField = node('label', undefined, 'field');
    const typeSelect = node('select', undefined, 'comp-type');
    populateGroupedTypeSelect(ctx, typeSelect, 'begge');
    if (defaultDirection !== undefined) {
      const firstMatch = ctx.catalogue?.types.find((entry) => entry.direction === defaultDirection);
      if (firstMatch) typeSelect.value = firstMatch.code;
    }
    typeField.append(node('span', t('Kategori', 'Category')), typeSelect);

    const amountField = node('label', undefined, 'field');
    const amountInput = node('input', undefined, 'comp-amount');
    amountInput.type = 'text';
    amountInput.inputMode = 'decimal';
    amountInput.placeholder = '0,00';
    amountField.append(node('span', t('Brutto beløp (kr)', 'Gross amount (NOK)')), amountInput);

    const taxField = node('label', undefined, 'field');
    const taxSelect = node('select', undefined, 'comp-tax');
    const syncTax = (): void => {
      fillCompositeRowTaxSelect(taxSelect, typeSelect.value, true);
    };
    fillCompositeRowTaxSelect(taxSelect, typeSelect.value, false);
    taxField.append(node('span', t('Mva-kode (valgfritt)', 'VAT code (optional)')), taxSelect);

    typeSelect.addEventListener('change', () => {
      syncTax();
      updateCompositeTally();
    });
    amountInput.addEventListener('input', () => updateCompositeTally());

    grid.append(typeField, amountField, taxField);
    row.append(grid);

    const dimsWrap = node('div', undefined, 'rule-grid comp-dims');
    renderDimensionPickers(ctx, dimsWrap, []);
    if (!dimsWrap.hidden) row.append(dimsWrap);

    const foot = node('div', undefined, 'comp-row-foot');
    const descField = node('label', undefined, 'field comp-desc-field');
    const descInput = node('input', undefined, 'comp-desc');
    descInput.type = 'text';
    descInput.maxLength = 255;
    descInput.placeholder = t('Valgfri linjetekst', 'Optional line description');
    descField.append(
      node('span', t('Linjetekst (valgfritt)', 'Line description (optional)')),
      descInput,
    );

    const remove = node(
      'button',
      t('Fjern linje', 'Remove line'),
      'btn btn-ghost btn-small comp-remove',
    );
    remove.type = 'button';
    remove.addEventListener('click', () => {
      row.remove();
      updateCompositeTally();
    });
    foot.append(descField, remove);
    row.append(foot);

    compositeRowsEl.append(row);
    updateCompositeTally();
  }

  function openCompositeDialog(line: BankLine): void {
    if (!ctx.company || !mayWrite(ctx)) return;
    const companyId = ctx.company.id;
    const seq = ++compositeOpenSeq;
    compositeLine = line;
    compositeCatalogue = ctx.catalogue;
    compositeVatActive = isVatActiveOn(ctx.company, line.booking_date);
    el('#composite-line-info').textContent =
      `${describe(line)} · ${isoDate(line.booking_date)} · ${signed(line)}`;
    el<HTMLInputElement>('#composite-desc').value =
      proposedDescription(line) || t('Sammensatt bilag', 'Compound voucher');
    populatePartySelect(ctx, compositePartyEl, t('Ingen fast motpart', 'No fixed counterparty'));
    setStatus(compositeStatus, '');
    compositeRowsEl.replaceChildren();
    addCompositeRow(line.direction);
    // Second row defaults to outgoing (expense deduction on incoming settlements, or second cost line).
    addCompositeRow('ut');
    if (!compositeDialog.open) compositeDialog.showModal();

    if (ctx.catalogue !== null && compositeVatActive !== ctx.catalogue.vat_registered) {
      void getCatalogueForDate(ctx, line.booking_date)
        .then((dateCat) => {
          if (seq !== compositeOpenSeq || ctx.company?.id !== companyId || !compositeDialog.open) {
            return;
          }
          compositeCatalogue = dateCat;
          for (const row of compositeRowsEl.querySelectorAll<HTMLElement>('.comp-row')) {
            const typeSel = row.querySelector<HTMLSelectElement>('.comp-type');
            const taxSel = row.querySelector<HTMLSelectElement>('.comp-tax');
            if (typeSel && taxSel) {
              fillCompositeRowTaxSelect(taxSel, typeSel.value, true);
            }
          }
        })
        .catch(() => undefined);
    }
  }

  el('#composite-add-row').addEventListener('click', () => {
    addCompositeRow(compositeLine?.direction ?? 'ut');
  });
  el('#composite-close').addEventListener('click', () => compositeDialog.close());
  el('#composite-cancel').addEventListener('click', () => compositeDialog.close());
  compositeDialog.addEventListener('close', () => {
    compositeOpenSeq += 1;
    compositeLine = null;
    compositeCatalogue = null;
  });

  el<HTMLFormElement>('#composite-form').addEventListener('submit', (event) => {
    event.preventDefault();
    if (compositeLine === null || compositeSubmitBtn.disabled) return;
    setStatus(compositeStatus, '');

    const description = el<HTMLInputElement>('#composite-desc').value.trim();
    if (description === '') {
      setStatus(
        compositeStatus,
        t(
          'Skriv en beskrivelse for det sammensatte bilaget.',
          'Enter a description for the compound voucher.',
        ),
      );
      return;
    }

    const lines: CompositeFromBankLineItemPayload[] = [];
    for (const row of compositeRowsEl.querySelectorAll<HTMLElement>('.comp-row')) {
      const typeCode = row.querySelector<HTMLSelectElement>('.comp-type')?.value ?? '';
      const activeCat = compositeCatalogue ?? ctx.catalogue;
    const entry =
      activeCat?.types.find((item) => item.code === typeCode) ?? findEntryType(ctx, typeCode);
      const ore = toOre(row.querySelector<HTMLInputElement>('.comp-amount')?.value ?? '');
      if (!entry || ore === null || ore <= 0) {
        setStatus(
          compositeStatus,
          t(
            'Hver linje må ha en gyldig kategori og et positivt beløp.',
            'Each line must have a valid category and a positive amount.',
          ),
        );
        return;
      }
      const taxCode = row.querySelector<HTMLSelectElement>('.comp-tax')?.value || null;
      const lineDesc = row.querySelector<HTMLInputElement>('.comp-desc')?.value.trim() || null;
      const dimsWrap = row.querySelector<HTMLElement>('.comp-dims');
      const dimIds = dimsWrap ? readDimensionPickers(dimsWrap) : [];
      lines.push({
        type_code: typeCode,
        direction: entry.direction,
        gross_amount: fromOre(ore),
        tax_code: taxCode,
        description: lineDesc,
        dimension_value_ids: dimIds,
      });
    }

    const lineId = compositeLine.id;
    const companyId = ctx.company.id;
    const submitSeq = compositeOpenSeq;
    if (!lockLineAction(ctx, [lineId])) return;
    const hasSubledgerLine = lines.some((item) => isSubledgerSettlementType(item.type_code));
    const partyId = compositePartyEl.value === '' ? null : Number(compositePartyEl.value);
    compositeSubmitBtn.disabled = true;
    compositeSubmitBtn.textContent = t('Bokfører …', 'Posting …');
    createCompositeFromBankLine(companyId, lineId, {
      description,
      party_id: partyId,
      lines,
    })
      .then(async () => {
        if (ctx.company?.id !== companyId) return;
        if (submitSeq === compositeOpenSeq && compositeDialog.open) {
          compositeDialog.close();
        }
        setStatus(
          ctx.linesStatus,
          t(
            'Det sammensatte bilaget ble bokført og avstemt mot banklinjen.',
            'The compound voucher was posted and reconciled against the bank line.',
          ),
          'ok',
        );
        if (hasSubledgerLine) {
          await ctx.actions.refreshSubledgers().catch(() => undefined);
        }
        await ctx.actions.refreshLines({ preserveStatus: true });
      })
      .catch((error: unknown) => {
        if (
          submitSeq !== compositeOpenSeq ||
          ctx.company?.id !== companyId ||
          !compositeDialog.open
        ) {
          return;
        }
        updateCompositeTally();
        setStatus(
          compositeStatus,
          message(
            error,
            t(
              'Vi fikk ikke bokført det sammensatte bilaget.',
              'Could not post the compound voucher.',
            ),
          ),
        );
      })
      .finally(() => {
        if (submitSeq === compositeOpenSeq) {
          compositeSubmitBtn.textContent = t('Bokfør sammensatt bilag', 'Post compound voucher');
        }
        unlockLineAction(ctx, [lineId]);
      });
  });

  // --- Dialog 3: Koble en banklinje til ett eller flere eksisterende bilag -----------

  const VOUCHER_FETCH_LIMIT = 500;
  const multiVoucherDialog = el<HTMLDialogElement>('#multi-voucher-dialog');
  const multiVoucherListEl = el<HTMLDivElement>('#multi-voucher-list');
  const multiVoucherSearchWrap = el<HTMLElement>('#multi-voucher-search-wrap');
  const multiVoucherSearchInput = el<HTMLInputElement>('#multi-voucher-search');
  const multiVoucherStatus = el<HTMLParagraphElement>('#multi-voucher-status');
  const multiVoucherSubmitBtn = el<HTMLButtonElement>('#multi-voucher-submit');

  let multiVoucherLine: BankLine | null = null;
  let multiVoucherCandidates: UnmatchedBankVoucher[] = [];
  let multiVoucherHitCap = false;
  let multiVoucherSearchSeq = 0;
  let multiVoucherSearchTimer: number | null = null;
  const selectedVoucherAmounts = new Map<number, string>();

  function updateMultiVoucherTally(): void {
    if (multiVoucherLine === null) return;
    const summary = summariseVoucherMatch(
      multiVoucherLine.amount,
      Array.from(selectedVoucherAmounts.values()),
    );
    el('#mv-target').textContent = kroner(multiVoucherLine.amount);
    el('#mv-selected').textContent = t(
      `${kroner(summary.selectedDecimal)} (${summary.selectedCount} stk.)`,
      `${kroner(summary.selectedDecimal)} (${summary.selectedCount} pcs)`,
    );
    const diffEl = el('#mv-diff');
    diffEl.textContent = signedFromDecimal(summary.remainingDecimal);
    diffEl.classList.toggle('tally-ok', summary.isExact);
    diffEl.classList.toggle('tally-err', !summary.isExact && summary.selectedCount > 0);
    multiVoucherSubmitBtn.disabled = !summary.isExact;
    multiVoucherSubmitBtn.textContent =
      summary.selectedCount === 1
        ? t('Koble bilaget', 'Link voucher')
        : summary.selectedCount >= 2
          ? t('Koble bilagene', 'Link vouchers')
          : t('Koble bilag', 'Link voucher');
  }

  function renderMultiVoucherCandidates(): void {
    multiVoucherListEl.replaceChildren();
    const emptyEl = el<HTMLParagraphElement>('#multi-voucher-empty');
    if (multiVoucherLine === null) return;
    const query = multiVoucherSearchInput.value.trim();
    const visible = filterAndSortVoucherCandidates(
      multiVoucherCandidates,
      multiVoucherLine.amount,
      query,
    );
    const hasAnyCandidates = multiVoucherCandidates.length > 0 || multiVoucherHitCap;
    show(multiVoucherSearchWrap, hasAnyCandidates);
    if (visible.length === 0) {
      emptyEl.textContent =
        query !== ''
          ? t('Ingen bilag passer med søket.', 'No vouchers match the search.')
          : t(
              'Ingen uavstemte bankbilag i samme retning er tilgjengelige.',
              'No unreconciled bank vouchers in the same direction are available.',
            );
      show(emptyEl, true);
      show(el('#multi-voucher-tally'), selectedVoucherAmounts.size > 0);
      updateMultiVoucherTally();
      return;
    }
    show(emptyEl, false);
    show(el('#multi-voucher-tally'), true);

    const targetOre = toOre(multiVoucherLine.amount);
    for (const candidate of visible) {
      const isSelected = selectedVoucherAmounts.has(candidate.voucher_id);
      const isExactAmount = targetOre !== null && toOre(candidate.amount) === targetOre;
      const row = node('label', undefined, isSelected ? 'alloc-row alloc-row-selected' : 'alloc-row');
      row.dataset.id = String(candidate.voucher_id);
      row.dataset.amount = candidate.amount;

      const voucherLabel = t(
        `Bilag ${candidate.voucher_no}: ${candidate.description}`,
        `Voucher ${candidate.voucher_no}: ${candidate.description}`,
      );
      const cb = node('input');
      cb.type = 'checkbox';
      cb.checked = isSelected;
      cb.ariaLabel = voucherLabel;

      const info = node('div', undefined, 'alloc-info');
      const titleRow = node('div', undefined, 'alloc-title-row');
      titleRow.append(node('span', voucherLabel));
      if (isExactAmount) {
        titleRow.append(node('span', t('Samme beløp', 'Same amount'), 'alloc-match-pill'));
      }
      const metaParts = [
        isoDate(candidate.occurred_on),
        t(`konto ${candidate.bank_account}`, `account ${candidate.bank_account}`),
      ];
      if (candidate.party_name) metaParts.push(candidate.party_name);
      info.append(titleRow, node('div', metaParts.join(' · '), 'muted alloc-meta'));

      const amount = node('div', kroner(candidate.amount), 'alloc-amount');

      cb.addEventListener('change', () => {
        if (cb.checked) {
          selectedVoucherAmounts.set(candidate.voucher_id, candidate.amount);
        } else {
          selectedVoucherAmounts.delete(candidate.voucher_id);
        }
        row.classList.toggle('alloc-row-selected', cb.checked);
        updateMultiVoucherTally();
      });

      row.append(cb, info, amount);
      multiVoucherListEl.append(row);
    }
    updateMultiVoucherTally();
  }

  async function fetchMultiVoucherCandidates(
    line: BankLine,
    query: string,
    seq: number,
    companyId: number,
  ): Promise<void> {
    const fetched = await listUnmatchedBankVouchers(companyId, {
      retning: line.direction,
      sok: query || undefined,
      limit: VOUCHER_FETCH_LIMIT,
    });
    if (
      seq !== multiVoucherSearchSeq ||
      ctx.company?.id !== companyId ||
      multiVoucherLine?.id !== line.id ||
      !multiVoucherDialog.open
    ) {
      return;
    }
    if (query === '') {
      multiVoucherHitCap = fetched.length >= VOUCHER_FETCH_LIMIT;
    }
    multiVoucherCandidates = fetched;
    renderMultiVoucherCandidates();
  }

  multiVoucherSearchInput.addEventListener('input', () => {
    if (multiVoucherLine === null) return;
    if (multiVoucherSearchTimer !== null) {
      window.clearTimeout(multiVoucherSearchTimer);
      multiVoucherSearchTimer = null;
    }
    renderMultiVoucherCandidates();
    if (multiVoucherHitCap) {
      const activeLine = multiVoucherLine;
      const companyId = ctx.company.id;
      const query = multiVoucherSearchInput.value.trim();
      multiVoucherSearchTimer = window.setTimeout(() => {
        const seq = ++multiVoucherSearchSeq;
        void fetchMultiVoucherCandidates(activeLine, query, seq, companyId).catch(
          (error: unknown) => {
            if (
              seq !== multiVoucherSearchSeq ||
              ctx.company?.id !== companyId ||
              multiVoucherLine?.id !== activeLine.id ||
              !multiVoucherDialog.open
            ) {
              return;
            }
            setStatus(
              multiVoucherStatus,
              message(
                error,
                t('Vi fikk ikke hentet uavstemte bilag.', 'Could not load unreconciled vouchers.'),
              ),
            );
          },
        );
      }, 250);
    }
  });

  async function openMultiVoucherDialog(line: BankLine): Promise<void> {
    if (!ctx.company || !mayWrite(ctx)) return;
    const companyId = ctx.company.id;
    const seq = ++multiVoucherSearchSeq;
    multiVoucherLine = line;
    multiVoucherCandidates = [];
    multiVoucherHitCap = false;
    selectedVoucherAmounts.clear();
    multiVoucherSearchInput.value = '';
    el('#multi-voucher-line-info').textContent =
      `${describe(line)} · ${isoDate(line.booking_date)} · ${signed(line)}`;
    setStatus(multiVoucherStatus, '');
    multiVoucherListEl.replaceChildren();
    show(multiVoucherSearchWrap, false);
    show(el('#multi-voucher-empty'), false);
    show(el('#multi-voucher-tally'), false);
    show(el('#multi-voucher-loading'), true);
    multiVoucherSubmitBtn.disabled = true;
    multiVoucherSubmitBtn.textContent = t('Koble bilag', 'Link voucher');
    if (!multiVoucherDialog.open) multiVoucherDialog.showModal();

    try {
      await fetchMultiVoucherCandidates(line, '', seq, companyId);
    } catch (error: unknown) {
      if (
        seq !== multiVoucherSearchSeq ||
        ctx.company?.id !== companyId ||
        !multiVoucherDialog.open
      ) {
        return;
      }
      setStatus(
        multiVoucherStatus,
        message(
          error,
          t('Vi fikk ikke hentet uavstemte bilag.', 'Could not load unreconciled vouchers.'),
        ),
      );
    } finally {
      if (seq === multiVoucherSearchSeq) {
        show(el('#multi-voucher-loading'), false);
      }
    }
  }

  el('#multi-voucher-close').addEventListener('click', () => multiVoucherDialog.close());
  el('#multi-voucher-cancel').addEventListener('click', () => multiVoucherDialog.close());
  multiVoucherDialog.addEventListener('close', () => {
    if (multiVoucherSearchTimer !== null) {
      window.clearTimeout(multiVoucherSearchTimer);
      multiVoucherSearchTimer = null;
    }
    multiVoucherSearchSeq += 1;
    multiVoucherLine = null;
    show(el('#multi-voucher-loading'), false);
  });

  multiVoucherSubmitBtn.addEventListener('click', () => {
    if (multiVoucherLine === null || multiVoucherSubmitBtn.disabled) return;
    const voucherIds = Array.from(selectedVoucherAmounts.keys());
    if (voucherIds.length === 0) return;
    const lineId = multiVoucherLine.id;
    const companyId = ctx.company.id;
    const submitSeq = multiVoucherSearchSeq;
    if (!lockLineAction(ctx, [lineId])) return;
    multiVoucherSubmitBtn.disabled = true;
    multiVoucherSubmitBtn.textContent = t('Kobler …', 'Linking …');
    setStatus(multiVoucherStatus, '');
    const isSingle = voucherIds.length === 1;
    const request = isSingle
      ? confirmBankMatch(companyId, lineId, voucherIds[0]!)
      : matchMultipleVouchersToBankLine(companyId, lineId, voucherIds);
    request
      .then(async () => {
        if (ctx.company?.id !== companyId) return;
        if (submitSeq === multiVoucherSearchSeq && multiVoucherDialog.open) {
          multiVoucherDialog.close();
        }
        setStatus(
          ctx.linesStatus,
          isSingle
            ? t(
                'Banklinjen ble avstemt mot bilaget.',
                'The bank line was reconciled against the voucher.',
              )
            : t(
                `Banklinjen ble koblet til ${voucherIds.length} bilag.`,
                `The bank line was linked to ${voucherIds.length} vouchers.`,
              ),
          'ok',
        );
        await ctx.actions.refreshLines({ preserveStatus: true });
      })
      .catch((error: unknown) => {
        if (
          submitSeq !== multiVoucherSearchSeq ||
          ctx.company?.id !== companyId ||
          !multiVoucherDialog.open
        ) {
          return;
        }
        updateMultiVoucherTally();
        setStatus(
          multiVoucherStatus,
          message(
            error,
            isSingle
              ? t('Vi fikk ikke avstemt linjen.', 'Could not reconcile the line.')
              : t('Vi fikk ikke koblet bilagene.', 'Could not link the vouchers.'),
          ),
        );
      })
      .finally(() => {
        unlockLineAction(ctx, [lineId]);
      });
  });

  return {
    openCompositeDialog,
    openMultiVoucherDialog,
  };
}
