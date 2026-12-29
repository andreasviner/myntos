/**
 * What the two farm year-end pages (/buskap/, /private-uttak/) share and can be
 * tested on: the words for the backend's codes, and which year a page opens on.
 *
 * Nothing here values anything. The values, the average of the adult animals,
 * the VAT and the voucher all come from the backend's `…/kontroll`, for the
 * reason lib/format.ts gives about sums computed in the browser.
 */

import type {
  CountCategory,
  CountKind,
  CountKindTotal,
  CountLine,
  CountLineInput,
  CountValuation,
  FinancialYearStatus,
} from './api';
import { isZeroDecimal, normaliseAmount } from './amount';
import { el, tableCell as cell } from './dom';
import { kroner } from './format';

export const KIND_LABELS: Record<CountKind, string> = {
  buskap: 'Buskap',
  egenprodusert: 'Egenproduserte varer (fôr, korn, poteter)',
  innkjopt: 'Innkjøpt fôr, gjødsel og såvarer',
};

export const VALUATION_LABELS: Record<CountValuation, string> = {
  normalverdi: 'Normalverdi',
  snitt: 'Gjennomsnitt av voksne dyr',
  kostpris: 'Kostpris',
  verdsatt: 'Oppgitt verdi',
};

export const VAT_REASON_LABELS: Record<string, string> = {
  fritatt: 'Fritatt (primærnæring, årlig melding)',
  avgiftspliktig: 'Avgiftspliktig',
  uregistrert: 'Ikke mva-registrert',
};

/**
 * The category select's value: the category code, or `annet:<kind>` for
 * «Annet», which the backend takes as `category: 'annet'` with a `kind`.
 * One select instead of two, because «Annet» is the only category whose kind
 * the person has to say.
 */
export function encodeCategory(category: string, kind: CountKind | null = null): string {
  return category === 'annet' && kind !== null ? `annet:${kind}` : category;
}

export function decodeCategory(value: string): { category: string; kind: CountKind | null } {
  const [category, kind] = value.split(':');
  if (category === 'annet' && (kind === 'buskap' || kind === 'egenprodusert' || kind === 'innkjopt')) {
    return { category, kind };
  }
  return { category: category ?? value, kind: null };
}

/**
 * The year a year-end page opens on: the earliest open year that is over, since
 * that is the one waiting for its count; otherwise the earliest open year;
 * otherwise the last one.
 */
export function yearToOpen(years: FinancialYearStatus[], today: string): number | null {
  const open = years.filter((y) => !y.closed);
  const over = open.find((y) => y.end_date < today);
  return over?.year ?? open[0]?.year ?? years[years.length - 1]?.year ?? null;
}

/**
 * A quantity or a value per unit as a Norwegian reads it: «2,5», «0,45», «9000».
 * Text to text, never through a number. The API sends `"2.500"` and `"1.7000"`
 * (the columns' scale), and trailing zeros after the decimal mark say nothing.
 */
export function decimal(value: string): string {
  const cleaned = value.trim();
  if (isZeroDecimal(cleaned)) return '0';
  const trimmed = cleaned.includes('.') ? cleaned.replace(/0+$/, '').replace(/\.$/, '') : cleaned;
  const normalized = trimmed.startsWith('+') ? trimmed.slice(1) : trimmed;
  return normalized.replace('.', ',');
}

/** Convert a stored count line back into editable form input shape. */
export function fromCountLine(line: CountLine): CountLineInput {
  return {
    side: line.side,
    category: line.category,
    kind: line.category === 'annet' ? line.kind : null,
    quantity: line.quantity,
    // Normalverdi og gjennomsnitt regnes av backend; bare de andre har en verdi å sende.
    unit_value:
      line.valuation === 'kostpris' || line.valuation === 'verdsatt' || line.side === 'inngaende'
        ? line.unit_value
        : null,
    valuation: line.side === 'utgaende' ? (line.valuation as CountValuation) : null,
    account_number: line.account_number,
    description: line.description,
  };
}

export interface RawCountRowValues {
  side: 'inngaende' | 'utgaende';
  categoryValue: string;
  rawQuantity: string;
  rawUnitValue: string;
  valuation: string;
  accountNumber: string;
  description: string;
}

/**
 * Validate and normalise a single livestock/inventory count row.
 * Returns `null` for blank-quantity rows, a `CountLineInput` when valid, or an error string.
 */
export function parseCountRowInput(
  row: RawCountRowValues,
  lineNumber: number,
): CountLineInput | null | string {
  const rawQuantity = row.rawQuantity.trim();
  if (rawQuantity === '') return null;
  const quantity = normaliseAmount(rawQuantity, 3);
  if (quantity === null) return `Antallet på linje ${lineNumber} kan ikke leses.`;
  const rawUnit = row.rawUnitValue.trim();
  const unitValue = rawUnit === '' ? null : normaliseAmount(rawUnit, 4);
  if (rawUnit !== '' && unitValue === null) return `Verdien på linje ${lineNumber} kan ikke leses.`;
  const { category, kind } = decodeCategory(row.categoryValue);
  return {
    side: row.side,
    category,
    kind,
    quantity: isZeroDecimal(quantity) ? '0' : quantity,
    unit_value: unitValue !== null && isZeroDecimal(unitValue) ? '0' : unitValue,
    valuation:
      row.side === 'utgaende' && row.valuation !== '' ? (row.valuation as CountValuation) : null,
    account_number: row.accountNumber.trim() || null,
    description: row.description.trim(),
  };
}

/** Format a backend refusal string safely without throwing on empty strings. */
export function formatFarmRefusal(refusal: string | null | undefined): string {
  if (refusal === null || refusal === undefined) return '';
  const trimmed = refusal.trim();
  if (trimmed === '') return '';
  const ended = trimmed.endsWith('.') ? trimmed : `${trimmed}.`;
  return ended[0]!.toUpperCase() + ended.slice(1);
}

const COUNT_KINDS: CountKind[] = ['buskap', 'egenprodusert', 'innkjopt'];

export function createCountLineRow(line: CountLine): HTMLTableRowElement {
  const tr = document.createElement('tr');
  const what =
    line.description && line.description !== line.label
      ? `${line.label} (${line.description})`
      : line.label;
  tr.append(
    cell(what),
    cell(`${decimal(line.quantity)} ${line.unit}`, true),
    cell(VALUATION_LABELS[line.valuation as CountValuation] ?? line.valuation),
    cell(kroner(line.unit_value), true),
    cell(kroner(line.value), true),
    cell(line.account_number),
  );
  return tr;
}

export function createCountTotalsList(totals: CountKindTotal[]): HTMLLIElement[] {
  return totals
    .filter((item) => !isZeroDecimal(item.opening) || !isZeroDecimal(item.closing))
    .map((item) => {
      const li = document.createElement('li');
      li.textContent = `${KIND_LABELS[item.kind]}: ${kroner(item.opening)} 1. januar, ${kroner(item.closing)} 31. desember`;
      return li;
    });
}

function buildCategorySelect(
  categories: readonly CountCategory[],
  selected: string,
): HTMLSelectElement {
  const select = document.createElement('select');
  select.className = 'category';
  select.setAttribute('aria-label', 'Hva');
  for (const kind of COUNT_KINDS) {
    const group = document.createElement('optgroup');
    group.label = KIND_LABELS[kind];
    for (const c of categories.filter((cat) => cat.kind === kind)) {
      const option = document.createElement('option');
      option.value = c.code;
      option.textContent =
        c.value === null ? `${c.label} (${c.unit})` : `${c.label} (${kroner(c.value)} per ${c.unit})`;
      group.append(option);
    }
    const other = document.createElement('option');
    other.value = encodeCategory('annet', kind);
    other.textContent = 'Annet';
    group.append(other);
    select.append(group);
  }
  select.value = selected;
  if (selected !== '' && select.value !== selected) {
    const legacy = document.createElement('option');
    legacy.value = selected;
    legacy.textContent = selected;
    select.append(legacy);
    select.value = selected;
  }
  return select;
}

function buildValuationSelect(selected: string | null | undefined): HTMLSelectElement {
  const select = document.createElement('select');
  select.className = 'valuation';
  select.setAttribute('aria-label', 'Verdsetting');
  const standard = document.createElement('option');
  standard.value = '';
  standard.textContent = 'Etter reglene';
  select.append(standard);
  for (const [value, label] of Object.entries(VALUATION_LABELS)) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = label;
    select.append(option);
  }
  select.value = selected ?? '';
  return select;
}

function buildCountInput(
  className: string,
  value: string,
  label: string,
  numeric = false,
): HTMLInputElement {
  const node = document.createElement('input');
  node.type = 'text';
  node.className = className;
  node.value = value;
  node.setAttribute('aria-label', label);
  if (numeric) node.inputMode = 'decimal';
  return node;
}

export function appendCountRow(
  target: HTMLTableSectionElement,
  categories: readonly CountCategory[],
  side: 'inngaende' | 'utgaende',
  line?: Partial<CountLineInput>,
): void {
  const tr = document.createElement('tr');
  tr.dataset.side = side;
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'btn btn-ghost btn-small';
  remove.textContent = 'Fjern';
  remove.addEventListener('click', () => tr.remove());
  const first = categories[0]?.code ?? 'annet:buskap';
  const parts: HTMLElement[] = [
    buildCategorySelect(
      categories,
      line?.category ? encodeCategory(line.category, line.kind ?? null) : first,
    ),
    buildCountInput('quantity', line?.quantity ? decimal(line.quantity) : '', 'Antall', true),
  ];
  if (side === 'utgaende') parts.push(buildValuationSelect(line?.valuation));
  parts.push(
    buildCountInput(
      'unit-value',
      line?.unit_value ? decimal(line.unit_value) : '',
      'Verdi per enhet',
      true,
    ),
    buildCountInput('account', line?.account_number ?? '', 'Konto'),
    buildCountInput('description', line?.description ?? '', 'Beskrivelse'),
    remove,
  );
  for (const part of parts) {
    const td = document.createElement('td');
    td.append(part);
    tr.append(td);
  }
  target.append(tr);
}

/** Collect all editable count rows from opening and closing tables. */
export function collectCountRows(
  openingRows: HTMLTableSectionElement,
  closingRows: HTMLTableSectionElement,
): CountLineInput[] | string {
  const lines: CountLineInput[] = [];
  const rows = [...openingRows.querySelectorAll('tr'), ...closingRows.querySelectorAll('tr')];
  for (const [index, tr] of rows.entries()) {
    if (tr.dataset.side === undefined) continue;
    const value = (selector: string): string => el<HTMLInputElement>(selector, tr).value;
    const side = tr.dataset.side === 'inngaende' ? 'inngaende' : 'utgaende';
    const parsed = parseCountRowInput(
      {
        side,
        categoryValue: el<HTMLSelectElement>('.category', tr).value,
        rawQuantity: value('.quantity'),
        rawUnitValue: value('.unit-value'),
        valuation: side === 'utgaende' ? el<HTMLSelectElement>('.valuation', tr).value : '',
        accountNumber: value('.account'),
        description: value('.description'),
      },
      index + 1,
    );
    if (typeof parsed === 'string') return parsed;
    if (parsed !== null) lines.push(parsed);
  }
  return lines;
}

/** Populate the opening and closing count tables from existing lines or prior-year suggestions. */
export function fillCountForm(
  openingRows: HTMLTableSectionElement,
  closingRows: HTMLTableSectionElement,
  state: {
    opening_source: 'forrige_telling' | 'oppgitt';
    opening: readonly CountLine[];
    categories: readonly CountCategory[];
  },
  lines: readonly CountLine[],
): void {
  openingRows.replaceChildren();
  closingRows.replaceChildren();
  if (state.opening_source !== 'forrige_telling') {
    const opening = lines.filter((li) => li.side === 'inngaende');
    for (const line of opening) appendCountRow(openingRows, state.categories, 'inngaende', fromCountLine(line));
    if (opening.length === 0) appendCountRow(openingRows, state.categories, 'inngaende');
  }
  const closing = lines.filter((li) => li.side === 'utgaende');
  for (const line of closing) appendCountRow(closingRows, state.categories, 'utgaende', fromCountLine(line));
  if (closing.length === 0) {
    for (const line of state.opening) {
      appendCountRow(closingRows, state.categories, 'utgaende', {
        category: line.category,
        kind: line.kind,
        account_number: line.account_number,
      });
    }
    if (state.opening.length === 0) appendCountRow(closingRows, state.categories, 'utgaende');
  }
}
