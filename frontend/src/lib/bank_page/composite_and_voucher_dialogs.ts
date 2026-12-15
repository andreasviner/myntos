import {
  createCompositeFromBankLine,
  listUnmatchedBankVouchers,
  matchMultipleVouchersToBankLine,
  type BankLine,
  type CompositeFromBankLineItemPayload,
  type UnmatchedBankVoucher,
} from '../api';
import { fromOre, summariseComposite, summariseVoucherMatch, toOre } from '../bank-rules';
import { el, setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import { narrowTaxSelect } from '../taxcodes';
import {
  describe,
  findEntryType,
  message,
  node,
  populateGroupedTypeSelect,
  populatePartySelect,
  populateTaxSelectWithDefault,
  proposedDescription,
  readDimensionPickers,
  renderDimensionPickers,
  signed,
  signedFromDecimal,
  type BankPageContext,
} from './state';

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

  function updateCompositeTally(): void {
    if (compositeLine === null) return;
    const rows = Array.from(compositeRowsEl.querySelectorAll<HTMLElement>('.comp-row'));
    const inputs = rows.map((row) => {
      const typeCode = row.querySelector<HTMLSelectElement>('.comp-type')?.value ?? '';
      const entry = findEntryType(ctx, typeCode);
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
    populateTaxSelectWithDefault(
      ctx,
      taxSelect,
      t('Standard for kategorien', 'Default for category'),
    );
    const syncTax = (): void => {
      const entry = findEntryType(ctx, typeSelect.value);
      narrowTaxSelect(taxSelect, entry?.books_as ?? null);
    };
    syncTax();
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
    compositeLine = line;
    el('#composite-line-info').textContent =
      `${describe(line)} · ${isoDate(line.booking_date)} · ${signed(line)}`;
    el<HTMLInputElement>('#composite-desc').value =
      proposedDescription(line) || t('Sammensatt bilag', 'Compound voucher');
    populatePartySelect(ctx, compositePartyEl, t('Ingen fast motpart', 'No fixed counterparty'));
    setStatus(compositeStatus, '');
    compositeRowsEl.replaceChildren();
    addCompositeRow(line.direction);
    addCompositeRow(line.direction === 'inn' ? 'ut' : 'ut');
    compositeDialog.showModal();
  }

  el('#composite-add-row').addEventListener('click', () => {
    addCompositeRow(compositeLine?.direction ?? 'ut');
  });
  el('#composite-close').addEventListener('click', () => compositeDialog.close());
  el('#composite-cancel').addEventListener('click', () => compositeDialog.close());

  el<HTMLFormElement>('#composite-form').addEventListener('submit', (event) => {
    event.preventDefault();
    if (compositeLine === null) return;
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
      const entry = findEntryType(ctx, typeCode);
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

    const partyId = compositePartyEl.value === '' ? null : Number(compositePartyEl.value);
    compositeSubmitBtn.disabled = true;
    createCompositeFromBankLine(ctx.company.id, compositeLine.id, {
      description,
      party_id: partyId,
      lines,
    })
      .then(async () => {
        compositeDialog.close();
        setStatus(
          ctx.linesStatus,
          t(
            'Det sammensatte bilaget ble bokført og avstemt mot banklinjen.',
            'The compound voucher was posted and reconciled against the bank line.',
          ),
          'ok',
        );
        await ctx.actions.refreshLines();
      })
      .catch((error: unknown) => {
        compositeSubmitBtn.disabled = false;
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
      });
  });

  // --- Dialog 3: Koble en banklinje til flere eksisterende bilag ----------------------

  const multiVoucherDialog = el<HTMLDialogElement>('#multi-voucher-dialog');
  const multiVoucherListEl = el<HTMLDivElement>('#multi-voucher-list');
  const multiVoucherStatus = el<HTMLParagraphElement>('#multi-voucher-status');
  const multiVoucherSubmitBtn = el<HTMLButtonElement>('#multi-voucher-submit');

  let multiVoucherLine: BankLine | null = null;
  let multiVoucherCandidates: UnmatchedBankVoucher[] = [];

  function updateMultiVoucherTally(): void {
    if (multiVoucherLine === null) return;
    const selectedAmounts: string[] = [];
    for (const row of multiVoucherListEl.querySelectorAll<HTMLElement>('.alloc-row')) {
      const cb = row.querySelector<HTMLInputElement>('input[type="checkbox"]');
      if (!cb) continue;
      row.classList.toggle('alloc-row-selected', cb.checked);
      if (cb.checked) {
        selectedAmounts.push(row.dataset.amount ?? '0');
      }
    }
    const summary = summariseVoucherMatch(multiVoucherLine.amount, selectedAmounts);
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
    const singleVoucherMsg = t(
      'Velg minst to bilag her. Ett enkelt bilag kan bekreftes direkte på banklinjen.',
      'Select at least two vouchers here. A single voucher can be confirmed directly on the bank line.',
    );
    if (summary.selectedCount === 1 && summary.remainingOre === 0) {
      setStatus(multiVoucherStatus, singleVoucherMsg);
    } else if (multiVoucherStatus.textContent === singleVoucherMsg) {
      setStatus(multiVoucherStatus, '');
    }
  }

  function renderMultiVoucherCandidates(): void {
    multiVoucherListEl.replaceChildren();
    const emptyEl = el<HTMLParagraphElement>('#multi-voucher-empty');
    if (multiVoucherCandidates.length === 0) {
      show(emptyEl, true);
      show(el('#multi-voucher-tally'), false);
      multiVoucherSubmitBtn.disabled = true;
      return;
    }
    show(emptyEl, false);
    show(el('#multi-voucher-tally'), true);

    for (const candidate of multiVoucherCandidates) {
      const row = node('div', undefined, 'alloc-row');
      row.dataset.id = String(candidate.voucher_id);
      row.dataset.amount = candidate.amount;

      const voucherLabel = t(
        `Bilag ${candidate.voucher_no}: ${candidate.description}`,
        `Voucher ${candidate.voucher_no}: ${candidate.description}`,
      );
      const cb = node('input');
      cb.type = 'checkbox';
      cb.ariaLabel = voucherLabel;

      const info = node('div', undefined, 'alloc-info');
      const metaParts = [
        isoDate(candidate.occurred_on),
        t(`konto ${candidate.bank_account}`, `account ${candidate.bank_account}`),
      ];
      if (candidate.party_name) metaParts.push(candidate.party_name);
      info.append(
        node('div', voucherLabel),
        node('div', metaParts.join(' · '), 'muted alloc-meta'),
      );

      const amount = node('div', kroner(candidate.amount), 'alloc-amount');

      cb.addEventListener('change', () => updateMultiVoucherTally());

      row.append(cb, info, amount);
      multiVoucherListEl.append(row);
    }
    updateMultiVoucherTally();
  }

  async function openMultiVoucherDialog(line: BankLine): Promise<void> {
    multiVoucherLine = line;
    multiVoucherCandidates = [];
    el('#multi-voucher-line-info').textContent =
      `${describe(line)} · ${isoDate(line.booking_date)} · ${signed(line)}`;
    setStatus(multiVoucherStatus, '');
    multiVoucherListEl.replaceChildren();
    show(el('#multi-voucher-empty'), false);
    show(el('#multi-voucher-tally'), false);
    show(el('#multi-voucher-loading'), true);
    multiVoucherSubmitBtn.disabled = true;
    multiVoucherDialog.showModal();

    try {
      multiVoucherCandidates = await listUnmatchedBankVouchers(ctx.company.id, {
        retning: line.direction,
        limit: 200,
      });
      renderMultiVoucherCandidates();
    } catch (error: unknown) {
      setStatus(
        multiVoucherStatus,
        message(
          error,
          t('Vi fikk ikke hentet uavstemte bilag.', 'Could not load unreconciled vouchers.'),
        ),
      );
    } finally {
      show(el('#multi-voucher-loading'), false);
    }
  }

  el('#multi-voucher-close').addEventListener('click', () => multiVoucherDialog.close());
  el('#multi-voucher-cancel').addEventListener('click', () => multiVoucherDialog.close());

  multiVoucherSubmitBtn.addEventListener('click', () => {
    if (multiVoucherLine === null) return;
    const voucherIds: number[] = [];
    for (const row of multiVoucherListEl.querySelectorAll<HTMLElement>('.alloc-row')) {
      const cb = row.querySelector<HTMLInputElement>('input[type="checkbox"]');
      if (cb?.checked && row.dataset.id) {
        voucherIds.push(Number(row.dataset.id));
      }
    }
    if (voucherIds.length < 2) return;
    multiVoucherSubmitBtn.disabled = true;
    setStatus(multiVoucherStatus, '');
    matchMultipleVouchersToBankLine(ctx.company.id, multiVoucherLine.id, voucherIds)
      .then(async () => {
        multiVoucherDialog.close();
        setStatus(
          ctx.linesStatus,
          t(
            `Banklinjen ble koblet til ${voucherIds.length} bilag.`,
            `The bank line was linked to ${voucherIds.length} vouchers.`,
          ),
          'ok',
        );
        await ctx.actions.refreshLines();
      })
      .catch((error: unknown) => {
        multiVoucherSubmitBtn.disabled = false;
        setStatus(
          multiVoucherStatus,
          message(error, t('Vi fikk ikke koblet bilagene.', 'Could not link the vouchers.')),
        );
      });
  });

  return {
    openCompositeDialog,
    openMultiVoucherDialog,
  };
}
