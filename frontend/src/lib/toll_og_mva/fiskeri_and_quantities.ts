/**
 * Tab 4 controller («Fiskerioppgjør (11,11 %) og driftsgren-mengder») for `/toll-og-mva/`.
 *
 * Extracted from `toll-og-mva.astro` to keep the page modular, invalidate stale
 * previews when inputs change, guard year switches with `createRequestSequence`,
 * validate positive/non-zero amounts without float drift, and fail closed on writes.
 */

import { formatOreBigInt, isZeroDecimal, parseDecimalToOreBigInt } from '../amount';
import {
  bookFishingSettlement,
  createLineQuantity,
  getLineQuantitiesSummary,
  listLineQuantities,
  previewFishingSettlement,
  type FishingDeductionInput,
  type FishingDeductionKind,
  type FishingSettlementPayload,
  type PreviewLine,
  type QuantityUnit,
} from '../api_skatt_ekstra';
import { createRequestSequence, refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { formatDecimalDisplay, isoDate, kroner, todayIso } from '../format';
import { t } from '../i18n';
import { parseNorwegianAmount } from '../number_parse';
import { FISHING_DEDUCTION_LABELS } from '../skatt_ekstra';
import { errorMessage, type CustomsContext } from './shared';

/** Parse a 3-decimal physical quantity with `allowThousandsDot: false` so `"1.500"` stays 1.500. */
function parseQuantityDecimal(raw: string): string | null {
  return parseNorwegianAmount(raw, {
    decimals: 3,
    emptyAsZero: false,
    allowThousandsDot: false,
    stripCurrency: false,
  });
}

function parsePositiveSafeId(raw: string): number | null {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null;
}

export interface FiskeriHelpers {
  makeTile: (label: string, value: string) => HTMLElement;
  renderPreviewLines: (tbody: HTMLTableSectionElement, lines: PreviewLine[]) => void;
}

export interface FiskeriAndQuantitiesController {
  loadQuantities: (throwOnError?: boolean) => Promise<void>;
  initDefaults: (today: string) => void;
}

export function initFiskeriAndQuantities(
  ctx: CustomsContext,
  helpers: FiskeriHelpers,
): FiskeriAndQuantitiesController {
  const fiskeriForm = el<HTMLFormElement>('#fiskeri-form');
  const deductionList = el('#deduction-list');
  const previewSeq = createRequestSequence();
  const qtySeq = createRequestSequence();

  let lastFishingPayload: FishingSettlementPayload | null = null;

  function clearFishingPreview(): void {
    previewSeq.invalidate();
    lastFishingPayload = null;
    show(el('#fiskeri-review-card'), false);
  }

  function addDeductionRow(kind: FishingDeductionKind = 'lagavgift'): void {
    const row = document.createElement('div');
    row.className = 'deduction-row';

    const select = document.createElement('select');
    select.dataset.role = 'kind';
    for (const [val, label] of Object.entries(FISHING_DEDUCTION_LABELS)) {
      const opt = document.createElement('option');
      opt.value = val;
      opt.textContent = label;
      if (val === kind) opt.selected = true;
      select.append(opt);
    }

    const labelInput = document.createElement('input');
    labelInput.type = 'text';
    labelInput.dataset.role = 'label';
    labelInput.placeholder = 'Beskrivelse av trekk';
    labelInput.value = FISHING_DEDUCTION_LABELS[kind];

    const amountInput = document.createElement('input');
    amountInput.type = 'text';
    amountInput.dataset.role = 'amount';
    amountInput.inputMode = 'decimal';
    amountInput.placeholder = '0,00';

    const acctInput = document.createElement('input');
    acctInput.type = 'text';
    acctInput.dataset.role = 'account';
    acctInput.placeholder = kind === 'lott' ? '5000' : '7790';

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'btn btn-ghost btn-small';
    removeBtn.textContent = 'Fjern';
    removeBtn.addEventListener('click', () => {
      row.remove();
      clearFishingPreview();
    });

    row.append(select, labelInput, amountInput, acctInput, removeBtn);
    deductionList.append(row);
  }

  el('#add-deduction').addEventListener('click', () => {
    addDeductionRow('lott');
    clearFishingPreview();
  });

  fiskeriForm.addEventListener('input', () => {
    if (lastFishingPayload !== null) clearFishingPreview();
  });
  fiskeriForm.addEventListener('change', () => {
    if (lastFishingPayload !== null) clearFishingPreview();
  });

  function collectDeductions(): { items: FishingDeductionInput[]; error: string | null } {
    const items: FishingDeductionInput[] = [];
    for (const row of deductionList.querySelectorAll<HTMLElement>('.deduction-row')) {
      const kind = (row.querySelector<HTMLSelectElement>('[data-role="kind"]')?.value ??
        'lagavgift') as FishingDeductionKind;
      const label = row.querySelector<HTMLInputElement>('[data-role="label"]')?.value.trim() ?? '';
      const rawAmt = row.querySelector<HTMLInputElement>('[data-role="amount"]')?.value ?? '';
      const account =
        row.querySelector<HTMLInputElement>('[data-role="account"]')?.value.trim() || null;
      if (!rawAmt.trim()) continue;
      const ore = parseDecimalToOreBigInt(rawAmt, { emptyAsZero: false });
      if (ore === null || ore <= 0n) {
        return { items: [], error: `Ugyldig beløp på trekk «${label || kind}».` };
      }
      items.push({
        kind,
        label: label || FISHING_DEDUCTION_LABELS[kind],
        amount: formatOreBigInt(ore),
        account_number: account,
      });
    }
    return { items, error: null };
  }

  fiskeriForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const statusNode = el('#fiskeri-status');
    const previewBtn = el<HTMLButtonElement>('#fiskeri-preview-btn');
    setStatus(statusNode, '');
    const fd = new FormData(fiskeriForm);
    const grossOre = parseDecimalToOreBigInt(String(fd.get('gross_catch_ex_vat') ?? ''), {
      emptyAsZero: false,
    });
    if (grossOre === null || grossOre <= 0n) {
      setStatus(statusNode, 'Oppgi en gyldig fangstverdi eks. mva i NOK.');
      return;
    }
    const rawKg = String(fd.get('catch_kg') ?? '').trim();
    const catchKg = rawKg ? parseQuantityDecimal(rawKg) : null;
    if (rawKg && (catchKg === null || isZeroDecimal(catchKg) || catchKg.startsWith('-'))) {
      setStatus(statusNode, 'Fangstmengde i kg må være et gyldig tall med maks tre desimaler.');
      return;
    }
    const { items: deductions, error: dedErr } = collectDeductions();
    if (dedErr !== null) {
      setStatus(statusNode, dedErr);
      return;
    }
    const payload: FishingSettlementPayload = {
      settlement_date: String(fd.get('settlement_date') ?? todayIso()),
      sales_org_name: String(fd.get('sales_org_name') ?? '').trim(),
      settlement_ref: String(fd.get('settlement_ref') ?? '').trim() || null,
      gross_catch_ex_vat: formatOreBigInt(grossOre),
      vat_code: String(fd.get('vat_code') ?? '32'),
      income_account_number: String(fd.get('income_account_number') ?? '3000').trim(),
      bank_account_number: String(fd.get('bank_account_number') ?? '1920').trim(),
      deductions,
      catch_kg: catchKg,
      species_label: String(fd.get('species_label') ?? '').trim() || null,
    };
    const ticket = previewSeq.next();
    previewBtn.disabled = true;
    try {
      const preview = await previewFishingSettlement(ctx.company().id, payload);
      if (!previewSeq.isCurrent(ticket)) return;
      lastFishingPayload = payload;
      el('#fiskeri-summary').replaceChildren(
        helpers.makeTile('Fangst eks. mva', kroner(preview.gross_catch_ex_vat)),
        helpers.makeTile(`Utgående mva (kode ${preview.vat_code})`, kroner(preview.vat_amount)),
        helpers.makeTile('Sum trekk', kroner(preview.total_deductions)),
        helpers.makeTile('Netto til bank', kroner(preview.net_payout)),
      );
      helpers.renderPreviewLines(el<HTMLTableSectionElement>('#fiskeri-preview-lines'), preview.lines);
      show(el('#fiskeri-review-card'), true);
      show(el('#fiskeri-book-actions'), ctx.mayWrite());
    } catch (err) {
      if (!previewSeq.isCurrent(ticket)) return;
      setStatus(statusNode, errorMessage(err, 'Kunne ikke forhåndsvise fiskerioppgjøret.'));
    } finally {
      previewBtn.disabled = false;
    }
  });

  el<HTMLButtonElement>('#fiskeri-book-btn').addEventListener('click', async () => {
    if (lastFishingPayload === null || !ctx.mayWrite()) return;
    const btn = el<HTMLButtonElement>('#fiskeri-book-btn');
    const previewBtn = el<HTMLButtonElement>('#fiskeri-preview-btn');
    const statusNode = el('#fiskeri-status');
    btn.disabled = true;
    previewBtn.disabled = true;
    try {
      const booked = await bookFishingSettlement(ctx.company().id, lastFishingPayload);
      clearFishingPreview();
      await refreshAfterWrite(
        () => loadQuantities(true),
        statusNode,
        `Fiskerioppgjør bokført som bilag ${booked.voucher_no}.`,
      );
    } catch (err) {
      setStatus(statusNode, errorMessage(err, 'Kunne ikke bokføre fiskerioppgjøret.'));
    } finally {
      btn.disabled = false;
      previewBtn.disabled = false;
    }
  });

  async function loadQuantities(throwOnError = false): Promise<void> {
    const ticket = qtySeq.next();
    try {
      const [summary, items] = await Promise.all([
        getLineQuantitiesSummary(ctx.company().id, ctx.year()),
        listLineQuantities(ctx.company().id, { year: ctx.year() }),
      ]);
      if (!qtySeq.isCurrent(ticket)) return;
      el<HTMLTableSectionElement>('#qty-summary-rows').replaceChildren(
        ...summary.rows.map((r) => {
          const tr = document.createElement('tr');
          const dim = r.dimension_value_code
            ? `${r.dimension_value_code} ${r.dimension_value_label ?? ''}`.trim()
            : 'Uten driftsgren';
          [
            dim,
            r.item_label,
            r.unit,
            formatDecimalDisplay(r.total_quantity),
            String(r.entry_count),
          ].forEach((txt, idx) => {
            const td = document.createElement('td');
            if (idx >= 3) td.className = 'num';
            td.textContent = txt;
            tr.append(td);
          });
          return tr;
        }),
      );
      el<HTMLTableSectionElement>('#qty-rows').replaceChildren(
        ...items.map((item) => {
          const tr = document.createElement('tr');
          const dim = item.dimension_value_code
            ? `${item.dimension_value_code} ${item.dimension_value_label ?? ''}`.trim()
            : '–';
          [
            isoDate(item.transaction_date),
            item.voucher_no,
            dim,
            item.item_label,
            formatDecimalDisplay(item.quantity),
            item.unit,
          ].forEach((txt, idx) => {
            const td = document.createElement('td');
            if (idx === 4) td.className = 'num';
            td.textContent = txt;
            tr.append(td);
          });
          return tr;
        }),
      );
    } catch (err) {
      if (!qtySeq.isCurrent(ticket)) return;
      if (throwOnError) throw err;
      setStatus(el('#qty-status'), errorMessage(err, 'Kunne ikke hente mengderegistreringer.'));
    }
  }

  el<HTMLFormElement>('#qty-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!ctx.mayWrite()) return;
    const form = event.currentTarget as HTMLFormElement;
    const statusNode = el('#qty-status');
    const submitBtn = el<HTMLButtonElement>('#qty-submit');
    if (submitBtn.disabled) return;
    setStatus(statusNode, '');
    const fd = new FormData(form);
    const txPk = parsePositiveSafeId(String(fd.get('transaction_pk') ?? ''));
    const qty = parseQuantityDecimal(String(fd.get('quantity') ?? ''));
    const rawDim = String(fd.get('dimension_value_id') ?? '').trim();
    const dimId = rawDim === '' ? null : parsePositiveSafeId(rawDim);
    if (txPk === null) {
      setStatus(statusNode, 'Oppgi en gyldig bilags-ID.');
      return;
    }
    if (rawDim !== '' && dimId === null) {
      setStatus(
        statusNode,
        t('Oppgi en gyldig dimensjonsverdi-ID, eller la feltet stå tomt.', 'Enter a valid dimension value ID, or leave the field blank.'),
      );
      return;
    }
    if (qty === null || isZeroDecimal(qty)) {
      setStatus(statusNode, 'Oppgi en gyldig mengde ulik null.');
      return;
    }
    submitBtn.disabled = true;
    try {
      await createLineQuantity(ctx.company().id, {
        transaction_pk: txPk,
        dimension_value_id: dimId,
        quantity: qty,
        unit: String(fd.get('unit') ?? 'kg') as QuantityUnit,
        item_label: String(fd.get('item_label') ?? '').trim(),
      });
      form.reset();
      await refreshAfterWrite(() => loadQuantities(true), statusNode, 'Mengde registrert på bilaget.');
    } catch (err) {
      setStatus(statusNode, errorMessage(err, 'Kunne ikke registrere mengden.'));
    } finally {
      submitBtn.disabled = false;
    }
  });

  return {
    loadQuantities,
    initDefaults(today: string): void {
      el<HTMLInputElement>('#fiskeri-date').value = today;
      addDeductionRow('lagavgift');
    },
  };
}
