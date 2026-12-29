import type {
  CashFlowImportResponse,
  CashFlowImportRow,
  CashFlowImportRowInput,
  CashFlowPaymentMethod,
  CashFlowType,
  CompanyCatalogue,
  Direction,
} from '../api';
import {
  formatOreBigInt,
  formatOreNumber,
  normaliseAmount,
  parseDecimalToOreBigInt,
} from '../amount';
import { show, tableCell as bulkCell } from '../dom';
export { bulkCell };
import { kroner } from '../format';
import { t } from '../i18n';
import { isDeductibleReverseCharge } from '../taxcodes';
import { REVERSAL_GROUP, REVERSAL_PREFIX, capitalised, option } from './state';

export type BulkFilter = 'all' | 'ready' | 'error';

export interface BulkDraftRow {
  key: number;
  included: boolean;
  row_number: number;
  occurred_on: string;
  direction: Direction | '';
  type_code: string;
  account_number: string;
  tax_code: string;
  description: string;
  party_name: string;
  payment_method: CashFlowPaymentMethod;
  gross_amount: string;
  explicit_vat_amount: string;
  outcome: CashFlowImportRow;
}

export interface BulkDom {
  bulkCard: HTMLElement;
  bulkTitle: HTMLHeadingElement;
  bulkToggle: HTMLButtonElement;
  bulkInlineOpen: HTMLButtonElement;
  bulkClose: HTMLButtonElement;
  bulkTemplateBtn: HTMLButtonElement;
  bulkTemplateLabel: HTMLSpanElement;
  bulkDropzone: HTMLDivElement;
  bulkFileInput: HTMLInputElement;
  bulkCreateParties: HTMLInputElement;
  bulkPicked: HTMLParagraphElement;
  bulkStatus: HTMLParagraphElement;
  bulkPreview: HTMLDivElement;
  bulkSummary: HTMLDivElement;
  bulkDupNote: HTMLParagraphElement;
  bulkHighVatNote: HTMLParagraphElement;
  bulkReverseChargeNote: HTMLParagraphElement;
  bulkBilagNote: HTMLParagraphElement;
  bulkFilterBar: HTMLDivElement;
  bulkColCheck: HTMLTableCellElement;
  bulkSelectAll: HTMLInputElement;
  bulkRowsBody: HTMLTableSectionElement;
  bulkPostBtn: HTMLButtonElement;
  bulkAgainBtn: HTMLButtonElement;
  bulkPickOtherBtn: HTMLButtonElement;
  bulkCancelBtn: HTMLButtonElement;
  bulkLegalNote: HTMLParagraphElement;
}

export interface BulkState {
  result: CashFlowImportResponse | null;
  drafts: BulkDraftRow[];
  nextKey: number;
  editingKey: number | null;
  filter: BulkFilter;
  busy: boolean;
}

export function bulkStat(label: string, value: string, tone?: 'in' | 'err'): HTMLSpanElement {
  const wrap = document.createElement('span');
  wrap.className = 'bulk-stat';
  const l = document.createElement('span');
  l.className = 'bulk-stat-label';
  if (value === '' && tone === 'err') l.classList.add('bulk-stat-err');
  if (value === '' && tone === undefined) l.classList.add('bulk-stat-val');
  l.textContent = label;
  wrap.append(l);
  if (value !== '') {
    const v = document.createElement('span');
    v.className =
      tone === 'in'
        ? 'bulk-stat-val bulk-stat-in'
        : tone === 'err'
          ? 'bulk-stat-val bulk-stat-err'
          : 'bulk-stat-val';
    v.textContent = value;
    wrap.append(v);
  }
  return wrap;
}

export function toOreBigInt(value: string | null | undefined): bigint {
  if (!value) return 0n;
  return parseDecimalToOreBigInt(value, { emptyAsZero: true }) ?? 0n;
}

export function toOre(value: string | null | undefined): number {
  const ore = toOreBigInt(value);
  const asNum = Number(ore);
  return Number.isSafeInteger(asNum) ? asNum : 0;
}

export function oreToDecimalString(ore: number): string {
  return formatOreNumber(ore);
}

export function draftFromOutcome(
  state: BulkState,
  row: CashFlowImportRow,
  existing?: BulkDraftRow,
): BulkDraftRow {
  const grossText =
    row.gross_amount && Number(row.gross_amount) > 0
      ? row.gross_amount
      : (existing?.gross_amount ?? '');
  return {
    key: existing?.key ?? state.nextKey++,
    included: existing?.included ?? true,
    row_number: row.row_number,
    occurred_on: row.occurred_on ?? existing?.occurred_on ?? '',
    direction: row.direction ?? existing?.direction ?? '',
    type_code: row.type_code ?? existing?.type_code ?? '',
    account_number: row.account_number ?? existing?.account_number ?? '',
    tax_code: row.tax_code ?? existing?.tax_code ?? '',
    description: row.description || existing?.description || '',
    party_name: row.party_name ?? existing?.party_name ?? '',
    payment_method: row.payment_method,
    gross_amount: grossText,
    explicit_vat_amount:
      row.explicit_vat_amount !== null
        ? row.explicit_vat_amount
        : row.status === 'error'
          ? (existing?.explicit_vat_amount ?? '')
          : '',
    outcome: row,
  };
}

export function draftToRowInput(
  catalogue: CompanyCatalogue | undefined,
  draft: BulkDraftRow,
): CashFlowImportRowInput {
  const normGross =
    draft.gross_amount.trim() === ''
      ? null
      : (normaliseAmount(draft.gross_amount) ?? draft.gross_amount.trim());
  const normVat =
    draft.explicit_vat_amount.trim() === ''
      ? null
      : (normaliseAmount(draft.explicit_vat_amount) ?? draft.explicit_vat_amount.trim());
  const ownType = catalogue?.types.find((entry) => entry.code === draft.type_code);
  const customAccount =
    draft.account_number.trim() !== '' &&
    (ownType === undefined || ownType.account_number !== draft.account_number.trim())
      ? draft.account_number.trim()
      : null;
  return {
    row_number: draft.row_number,
    occurred_on: draft.occurred_on.trim() || null,
    direction: draft.direction === '' ? null : draft.direction,
    type_code: draft.type_code.trim() || null,
    account_number: customAccount,
    tax_code: draft.tax_code.trim() || null,
    description: draft.description.trim(),
    party_name: draft.party_name.trim() || null,
    payment_method: draft.payment_method,
    gross_amount: normGross,
    explicit_vat_amount: normVat,
  };
}

export function fillBulkCategorySelect(
  catalogue: CompanyCatalogue | undefined,
  select: HTMLSelectElement,
  direction: Direction | '',
): void {
  select.replaceChildren();
  const waiting = option('', 'Velg kategori');
  select.append(waiting);
  if (!catalogue) return;
  if (direction === '') {
    const groups: [string, CashFlowType[]][] = [
      ['Penger ut', catalogue.types.filter((e) => e.direction === 'ut' && e.reverses === null)],
      ['Penger inn', catalogue.types.filter((e) => e.direction === 'inn' && e.reverses === null)],
      [
        REVERSAL_GROUP.inn,
        catalogue.types.filter((e) => e.direction === 'inn' && e.reverses !== null),
      ],
      [
        REVERSAL_GROUP.ut,
        catalogue.types.filter((e) => e.direction === 'ut' && e.reverses !== null),
      ],
    ];
    for (const [label, entries] of groups) {
      if (entries.length === 0) continue;
      const group = document.createElement('optgroup');
      group.label = label;
      for (const entry of entries) {
        group.append(
          option(
            entry.code,
            entry.reverses === null
              ? entry.label
              : capitalised(entry.label.replace(REVERSAL_PREFIX, '')),
          ),
        );
      }
      select.append(group);
    }
    return;
  }
  const entries = catalogue.types.filter((e) => e.direction === direction);
  const reversals = entries.filter((entry) => entry.reverses !== null);
  for (const entry of entries) {
    if (entry.reverses === null) select.append(option(entry.code, entry.label));
  }
  if (reversals.length > 0) {
    const group = document.createElement('optgroup');
    group.label = REVERSAL_GROUP[direction];
    for (const entry of reversals) {
      group.append(option(entry.code, capitalised(entry.label.replace(REVERSAL_PREFIX, ''))));
    }
    select.append(group);
  }
}

export function isBulkPreviewMode(state: BulkState): boolean {
  return state.result !== null && state.result.dry_run;
}

export function filteredBulkDrafts(state: BulkState): BulkDraftRow[] {
  return state.drafts.filter((draft) => {
    if (state.filter === 'ready') return draft.outcome.status !== 'error';
    if (state.filter === 'error') return draft.outcome.status === 'error';
    return true;
  });
}

export function renderBulkSummaryAndActions(dom: BulkDom, state: BulkState): void {
  const bulkResult = state.result;
  if (bulkResult === null) return;
  const isPreview = bulkResult.dry_run;
  show(dom.bulkColCheck, isPreview);

  if (!isPreview) {
    const cardOre = toOreBigInt(bulkResult.total_credit_card);
    const rcVatOre = toOreBigInt(bulkResult.total_reverse_charge_vat);
    dom.bulkSummary.replaceChildren(
      bulkStat('Bokført', String(bulkResult.booked_count)),
      ...(bulkResult.error_count > 0
        ? [
            bulkStat(
              t(
                `${bulkResult.error_count} rader har feil`,
                `${bulkResult.error_count} rows have errors`,
              ),
              '',
              'err',
            ),
          ]
        : []),
      bulkStat('Inn', kroner(bulkResult.total_in), 'in'),
      bulkStat('Ut', kroner(bulkResult.total_out)),
      bulkStat('Netto', kroner(bulkResult.net)),
      bulkStat('Mva', kroner(bulkResult.total_vat)),
      ...(rcVatOre > 0n
        ? [
            bulkStat(
              'Omvendt mva (0 kr netto)',
              kroner(bulkResult.total_reverse_charge_vat ?? '0.00'),
            ),
          ]
        : []),
      ...(cardOre !== 0n ? [bulkStat('Kredittkort', kroner(bulkResult.total_credit_card))] : []),
    );
    show(dom.bulkDupNote, false);
    show(dom.bulkHighVatNote, false);
    show(dom.bulkReverseChargeNote, false);
    if (bulkResult.missing_bilag_count > 0) {
      const n = bulkResult.missing_bilag_count;
      dom.bulkBilagNote.textContent =
        `${n} ${n === 1 ? 'betaling' : 'betalinger'} krever bilag etter bokføringsloven. ` +
        'Du kan legge ved kvitteringer på hvert bilag i registeret etterpå.';
      show(dom.bulkBilagNote, true);
    } else {
      show(dom.bulkBilagNote, false);
    }
    show(dom.bulkPostBtn, false);
    show(dom.bulkAgainBtn, true);
    show(dom.bulkPickOtherBtn, false);
    show(dom.bulkCancelBtn, true);
    dom.bulkCancelBtn.textContent = 'Lukk';
    show(dom.bulkLegalNote, false);
    return;
  }

  const included = state.drafts.filter((d) => d.included);
  const ready = included.filter((d) => d.outcome.status !== 'error');
  const errors = included.filter((d) => d.outcome.status === 'error');
  const dupCount = ready.filter((d) => d.outcome.possible_duplicate).length;
  const highVatCount = ready.filter((d) => Boolean(d.outcome.high_vat_warning)).length;
  const missingBilagCount = ready.filter((d) => d.outcome.requires_bilag).length;

  let inOre = 0n;
  let outOre = 0n;
  let vatOre = 0n;
  let reverseChargeVatOre = 0n;
  let reverseChargeCount = 0;
  let cardOre = 0n;
  for (const d of ready) {
    const g = toOreBigInt(d.outcome.gross_amount);
    const rowVat = toOreBigInt(d.outcome.vat_amount);
    const isRcDeductible =
      d.outcome.reverse_charge_deductible ??
      (isDeductibleReverseCharge(d.outcome.tax_code) && rowVat > 0n);
    if (isRcDeductible) {
      reverseChargeVatOre += rowVat;
      reverseChargeCount += 1;
    } else {
      vatOre += rowVat;
    }
    if (d.outcome.direction === 'inn') {
      inOre += g;
      if (d.outcome.payment_method === 'kredittkort') cardOre -= g;
    } else {
      outOre += g;
      if (d.outcome.payment_method === 'kredittkort') cardOre += g;
    }
  }

  dom.bulkSummary.replaceChildren(
    bulkStat(`${ready.length} av ${included.length} rader klare`, ''),
    ...(errors.length > 0 ? [bulkStat(`${errors.length} rader har feil`, '', 'err')] : []),
    bulkStat('Inn', kroner(formatOreBigInt(inOre)), 'in'),
    bulkStat('Ut', kroner(formatOreBigInt(outOre))),
    bulkStat('Netto', kroner(formatOreBigInt(inOre - outOre))),
    bulkStat('Mva', kroner(formatOreBigInt(vatOre))),
    ...(reverseChargeVatOre > 0n
      ? [bulkStat('Omvendt mva (0 kr netto)', kroner(formatOreBigInt(reverseChargeVatOre)))]
      : []),
    ...(cardOre !== 0n ? [bulkStat('Kredittkort', kroner(formatOreBigInt(cardOre)))] : []),
  );

  if (dupCount > 0) {
    dom.bulkDupNote.textContent =
      `${dupCount} ${dupCount === 1 ? 'rad' : 'rader'} ligner allerede bokførte betalinger på samme dato og beløp. ` +
      'Fjern avkrysningen på duplikater eller kontroller før du bokfører.';
    show(dom.bulkDupNote, true);
  } else {
    show(dom.bulkDupNote, false);
  }

  if (highVatCount > 0) {
    dom.bulkHighVatNote.textContent =
      `${highVatCount} ${highVatCount === 1 ? 'rad' : 'rader'} har mva-beløp som overstiger vanlig sats for totalbeløpet (for eksempel ved avgiftsfritt fradrag, strømstøtte eller tidligere overbetaling). ` +
      'Kontroller mot fakturaen før du bokfører.';
    show(dom.bulkHighVatNote, true);
  } else {
    show(dom.bulkHighVatNote, false);
  }

  if (reverseChargeCount > 0) {
    dom.bulkReverseChargeNote.textContent =
      `${reverseChargeCount} ${reverseChargeCount === 1 ? 'rad' : 'rader'} har omvendt avgiftsplikt med fradragsrett (${kroner(formatOreBigInt(reverseChargeVatOre))}). ` +
      'Utgående og inngående mva føres samtidig og går i null (0 kr ekstra å betale), men rapporteres på mva-meldingen. ' +
      'For allerede leverte terminer uten denne koden kan du bruke mva-kode 0.';
    show(dom.bulkReverseChargeNote, true);
  } else {
    show(dom.bulkReverseChargeNote, false);
  }

  if (missingBilagCount > 0) {
    dom.bulkBilagNote.textContent =
      `${missingBilagCount} ${missingBilagCount === 1 ? 'betaling' : 'betalinger'} krever bilag etter bokføringsloven. ` +
      'Du kan legge ved kvitteringer på hvert bilag i registeret etterpå.';
    show(dom.bulkBilagNote, true);
  } else {
    show(dom.bulkBilagNote, false);
  }

  const allErrorCount = state.drafts.filter((d) => d.outcome.status === 'error').length;
  const allValidCount = state.drafts.length - allErrorCount;
  const showFilters = allErrorCount > 0 && allValidCount > 0;
  show(dom.bulkFilterBar, showFilters);
  if (showFilters) {
    for (const btn of dom.bulkFilterBar.querySelectorAll<HTMLButtonElement>('.bulk-filter-btn')) {
      const f = btn.dataset.filter;
      btn.setAttribute('aria-pressed', String(f === state.filter));
      if (f === 'all') btn.textContent = `Alle (${state.drafts.length})`;
      if (f === 'ready') btn.textContent = `Klare (${allValidCount})`;
      if (f === 'error') btn.textContent = `Feil (${allErrorCount})`;
    }
  } else if (state.filter !== 'all') {
    state.filter = 'all';
  }

  dom.bulkSelectAll.checked = included.length === state.drafts.length && state.drafts.length > 0;
  dom.bulkSelectAll.indeterminate = included.length > 0 && included.length < state.drafts.length;

  const canPostCount = ready.length;
  show(dom.bulkPostBtn, canPostCount > 0);
  dom.bulkPostBtn.disabled = state.busy || canPostCount === 0;
  dom.bulkPostBtn.textContent = `Bokfør ${canPostCount} ${canPostCount === 1 ? 'betaling' : 'betalinger'}`;
  show(dom.bulkAgainBtn, false);
  show(dom.bulkPickOtherBtn, true);
  show(dom.bulkCancelBtn, true);
  show(dom.bulkLegalNote, canPostCount > 0);
}
