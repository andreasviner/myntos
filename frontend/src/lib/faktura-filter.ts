/**
 * Pure filtering and sorting helpers for the outgoing invoice list on `/faktura/`.
 *
 * Kept free of DOM and network calls so status buckets, search matching
 * (including spaced org numbers and KIDs), year extraction, column sorting
 * (Decimal-safe amounts and Norwegian collation), and server-query translation
 * are directly unit-tested under Vitest.
 */

import type { Faktura, FakturaListQuery } from './api';
import { safeLocalStorage as defaultStorage } from './storage';

export type FakturaStatusFilter =
  | 'alle'
  | 'utkast'
  | 'ubetalt'
  | 'forfalt'
  | 'betalt'
  | 'kreditert';

export type FakturaTypeFilter = 'alle' | 'faktura' | 'kreditnota';

export type FakturaSortColumn = 'number' | 'date' | 'buyer' | 'amount' | 'status';

export type SortDirection = 'asc' | 'desc';

export interface FakturaSortState {
  column: FakturaSortColumn | null;
  direction: SortDirection;
}

export const DEFAULT_FAKTURA_SORT: FakturaSortState = {
  column: null,
  direction: 'desc',
};

export interface FakturaFilterState {
  status: FakturaStatusFilter;
  type: FakturaTypeFilter;
  year: string;
  search: string;
  hideCredited: boolean;
}

export const DEFAULT_FAKTURA_FILTER: FakturaFilterState = {
  status: 'alle',
  type: 'alle',
  year: '',
  search: '',
  hideCredited: false,
};

/**
 * Whether an issued document belongs to the credited pair (either a credit note
 * itself or an invoice fully reversed by a credit note). Drafts and partially
 * credited invoices that still carry an active balance return false.
 */
export function isCreditedDocument(
  doc: Pick<Faktura, 'status' | 'document_type' | 'payment_state'> & {
    credited_by_document_id?: number | null;
  },
): boolean {
  if (doc.status !== 'utstedt') return false;
  if (doc.document_type === 'kreditnota') return true;
  if (doc.payment_state === 'kreditert') return true;
  return doc.payment_state === null && (doc.credited_by_document_id ?? null) !== null;
}

/**
 * Whether credited documents should be hidden for the current filter state.
 *
 * Choosing «Faktura» in the type filter excludes fully credited invoices along
 * with credit notes unless the user explicitly selected the «Kreditert» status
 * pill (where «Faktura» isolates credited invoices from credit notes).
 */
export function shouldExcludeCredited(
  state: Pick<FakturaFilterState, 'status' | 'type' | 'hideCredited'>,
): boolean {
  if (state.status === 'kreditert') return false;
  if (state.hideCredited) return true;
  return state.type === 'faktura';
}

/** Update the status pill, clearing «Skjul krediterte» when opening the Credited tab. */
export function applyStatusFilter(
  state: FakturaFilterState,
  status: FakturaStatusFilter,
): FakturaFilterState {
  if (status === 'kreditert') {
    return { ...state, status, hideCredited: false };
  }
  return { ...state, status };
}

/** Update the document type dropdown, clearing «Skjul krediterte» when viewing credit notes. */
export function applyTypeFilter(
  state: FakturaFilterState,
  type: FakturaTypeFilter,
): FakturaFilterState {
  if (type === 'kreditnota') {
    return { ...state, type, hideCredited: false };
  }
  return { ...state, type };
}

/**
 * Toggle «Skjul krediterte». Turning it on leaves contradictory credited-only
 * selections («Kreditert» status pill or «Kreditnota» type) back at «Alle».
 */
export function applyHideCredited(
  state: FakturaFilterState,
  hideCredited: boolean,
): FakturaFilterState {
  if (!hideCredited) {
    return { ...state, hideCredited: false };
  }
  return {
    ...state,
    status: state.status === 'kreditert' ? 'alle' : state.status,
    type: state.type === 'kreditnota' ? 'alle' : state.type,
    hideCredited: true,
  };
}

/** Whether a document matches the chosen status tab. */
export function matchesStatusFilter(
  doc: Pick<Faktura, 'status' | 'document_type' | 'payment_state' | 'overdue'> & {
    credited_by_document_id?: number | null;
  },
  status: FakturaStatusFilter,
): boolean {
  switch (status) {
    case 'alle':
      return true;
    case 'utkast':
      return doc.status === 'utkast';
    case 'ubetalt':
      return (
        doc.status === 'utstedt' &&
        (doc.payment_state === 'ubetalt' || doc.payment_state === 'delvis_betalt')
      );
    case 'forfalt':
      return doc.status === 'utstedt' && doc.overdue;
    case 'betalt':
      return doc.status === 'utstedt' && doc.payment_state === 'betalt';
    case 'kreditert':
      return isCreditedDocument(doc);
  }
}

/** Four-digit year associated with an invoice or draft, if dated. */
export function invoiceYearOf(doc: Pick<Faktura, 'issue_date' | 'delivery_date'>): string | null {
  const dateStr = doc.issue_date ?? doc.delivery_date;
  if (dateStr === null || dateStr.length < 4) return null;
  const year = dateStr.slice(0, 4);
  return /^\d{4}$/.test(year) ? year : null;
}

/** Unique descending years present across ``docs``. */
export function availableInvoiceYears(
  docs: readonly Pick<Faktura, 'issue_date' | 'delivery_date'>[],
): string[] {
  const years = new Set<string>();
  for (const doc of docs) {
    const year = invoiceYearOf(doc);
    if (year !== null) years.add(year);
  }
  return [...years].sort((a, b) => b.localeCompare(a));
}

function normaliseCompact(value: string): string {
  return value.toLowerCase().replace(/\s+/g, '');
}

/** Case-insensitive match across number, buyer, orgnr, KID, references, and gross amount. */
export function matchesSearchQuery(
  doc: Pick<
    Faktura,
    | 'document_number'
    | 'buyer_name'
    | 'buyer_orgnr'
    | 'payment_reference'
    | 'buyer_reference'
    | 'order_reference'
    | 'gross_total'
  >,
  rawQuery: string,
): boolean {
  const trimmed = rawQuery.trim().toLowerCase();
  if (trimmed === '') return true;
  const compact = normaliseCompact(trimmed);
  const fields = [
    doc.document_number ?? 'utkast',
    doc.buyer_name,
    doc.buyer_orgnr ?? '',
    doc.payment_reference ?? '',
    doc.buyer_reference ?? '',
    doc.order_reference ?? '',
    doc.gross_total,
  ];
  return fields.some((field) => {
    const lower = field.toLowerCase();
    return lower.includes(trimmed) || normaliseCompact(lower).includes(compact);
  });
}

/** Filter ``docs`` in place order by status, document type, credited visibility, year, and search. */
export function filterInvoices(docs: readonly Faktura[], state: FakturaFilterState): Faktura[] {
  const excludeCredited = shouldExcludeCredited(state);
  return docs.filter((doc) => {
    if (!matchesStatusFilter(doc, state.status)) return false;
    if (state.type !== 'alle' && doc.document_type !== state.type) return false;
    if (excludeCredited && isCreditedDocument(doc)) return false;
    if (state.year !== '' && invoiceYearOf(doc) !== state.year) return false;
    if (!matchesSearchQuery(doc, state.search)) return false;
    return true;
  });
}

/** Counts per status tab across the full invoice list. */
export function countByStatus(
  docs: readonly (Pick<Faktura, 'status' | 'document_type' | 'payment_state' | 'overdue'> & {
    credited_by_document_id?: number | null;
  })[],
): Record<FakturaStatusFilter, number> {
  const counts: Record<FakturaStatusFilter, number> = {
    alle: docs.length,
    utkast: 0,
    ubetalt: 0,
    forfalt: 0,
    betalt: 0,
    kreditert: 0,
  };
  for (const doc of docs) {
    if (matchesStatusFilter(doc, 'utkast')) counts.utkast += 1;
    if (matchesStatusFilter(doc, 'ubetalt')) counts.ubetalt += 1;
    if (matchesStatusFilter(doc, 'forfalt')) counts.forfalt += 1;
    if (matchesStatusFilter(doc, 'betalt')) counts.betalt += 1;
    if (matchesStatusFilter(doc, 'kreditert')) counts.kreditert += 1;
  }
  return counts;
}

/** True when any filter differs from the unfiltered default view. */
export function hasActiveFilters(state: FakturaFilterState): boolean {
  return (
    state.status !== 'alle' ||
    state.type !== 'alle' ||
    state.year !== '' ||
    state.search.trim() !== '' ||
    state.hideCredited
  );
}

/** Build a backend `GET .../faktura` query matching ``state`` (for >500-invoice companies). */
export function buildServerListQuery(state: FakturaFilterState, limit = 500): FakturaListQuery {
  const query: FakturaListQuery = { limit };
  if (state.status === 'utkast') {
    query.status = 'utkast';
  } else if (state.status === 'forfalt') {
    query.overdue_only = true;
  } else if (state.status === 'betalt') {
    query.payment_state = 'betalt';
  } else if (state.status === 'kreditert' && state.type === 'faktura') {
    query.payment_state = 'kreditert';
  }
  if (state.type !== 'alle') {
    query.document_type = state.type;
  }
  if (
    shouldExcludeCredited(state) &&
    state.status !== 'utkast' &&
    state.status !== 'forfalt' &&
    state.status !== 'betalt'
  ) {
    query.exclude_credited = true;
  }
  if (/^\d{4}$/.test(state.year)) {
    query.fra = `${state.year}-01-01`;
    query.til = `${state.year}-12-31`;
  }
  if (state.search.trim() !== '') {
    query.sok = state.search.trim();
  }
  return query;
}

/** First-click direction for a sortable invoice column. */
export function defaultSortDirection(column: FakturaSortColumn): SortDirection {
  return column === 'buyer' || column === 'status' ? 'asc' : 'desc';
}

/**
 * Advance the column sort state on header activation:
 * unsorted -> column default -> opposite direction -> unsorted (backend order).
 */
export function nextSortState(
  current: FakturaSortState,
  column: FakturaSortColumn,
): FakturaSortState {
  const initial = defaultSortDirection(column);
  if (current.column !== column) {
    return { column, direction: initial };
  }
  if (current.direction === initial) {
    return { column, direction: initial === 'asc' ? 'desc' : 'asc' };
  }
  return { ...DEFAULT_FAKTURA_SORT };
}

interface DecimalParts {
  sign: 1 | -1;
  intPart: string;
  fracPart: string;
}

function parseDecimalParts(raw: string): DecimalParts | null {
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(raw.trim());
  if (match === null) return null;
  const sign: 1 | -1 = match[1] === '-' ? -1 : 1;
  const intPart = match[2].replace(/^0+(?=\d)/, '');
  const fracPart = (match[3] ?? '').replace(/0+$/, '');
  const isZero = intPart === '0' && fracPart === '';
  return { sign: isZero ? 1 : sign, intPart, fracPart };
}

/**
 * Exact comparator for backend Decimal strings without floating-point conversion.
 * Non-numeric or malformed values sort after valid decimals.
 */
export function compareDecimalStrings(a: string, b: string): number {
  const pa = parseDecimalParts(a);
  const pb = parseDecimalParts(b);
  if (pa === null && pb === null) return 0;
  if (pa === null) return 1;
  if (pb === null) return -1;
  if (pa.sign !== pb.sign) return pa.sign < pb.sign ? -1 : 1;

  let mag = 0;
  if (pa.intPart.length !== pb.intPart.length) {
    mag = pa.intPart.length < pb.intPart.length ? -1 : 1;
  } else if (pa.intPart !== pb.intPart) {
    mag = pa.intPart < pb.intPart ? -1 : 1;
  } else {
    const maxFrac = Math.max(pa.fracPart.length, pb.fracPart.length);
    const fa = pa.fracPart.padEnd(maxFrac, '0');
    const fb = pb.fracPart.padEnd(maxFrac, '0');
    mag = fa < fb ? -1 : fa > fb ? 1 : 0;
  }
  return pa.sign === 1 ? mag : -mag;
}

/**
 * Priority rank for sorting by the Status column.
 *
 * Groups documents by action urgency (overdue -> unpaid -> draft -> settled ->
 * closed) rather than alphabetical label so sorting works identically in
 * Norwegian and English and surfaces items needing attention first.
 */
export function statusSortRank(
  doc: Pick<
    Faktura,
    'status' | 'document_type' | 'payment_state' | 'overdue' | 'credited_by_document_id'
  >,
): number {
  if (doc.status === 'utkast') return 5;
  if (doc.document_type === 'kreditnota') return 8;
  if (doc.overdue) {
    return doc.payment_state === 'delvis_betalt' ? 2 : 1;
  }
  switch (doc.payment_state) {
    case 'ubetalt':
      return 3;
    case 'delvis_betalt':
      return 4;
    case 'betalt':
      return 7;
    case 'kreditert':
      return 9;
    case 'tapsfort':
      return 10;
    case null:
      return doc.credited_by_document_id === null ? 6 : 9;
  }
}

function compareNaturalNb(a: string, b: string): number {
  return a.localeCompare(b, 'nb', { numeric: true, sensitivity: 'base' });
}

function compareNullableString(
  a: string | null,
  b: string | null,
  dir: 1 | -1,
  cmp: (left: string, right: string) => number,
): number {
  const aVal = a !== null && a.trim() !== '' ? a.trim() : null;
  const bVal = b !== null && b.trim() !== '' ? b.trim() : null;
  if (aVal === null && bVal === null) return 0;
  // Keep undated/unnumbered drafts grouped at the bottom in both directions.
  if (aVal === null) return 1;
  if (bVal === null) return -1;
  return cmp(aVal, bVal) * dir;
}

function compareNewestFirstTieBreak(a: Faktura, b: Faktura): number {
  const dateCmp = compareNullableString(a.issue_date, b.issue_date, -1, (x, y) =>
    x.localeCompare(y),
  );
  if (dateCmp !== 0) return dateCmp;
  return b.id - a.id;
}

/** Return a new array of ``docs`` sorted according to ``sort`` without mutating input. */
export function sortInvoices(docs: readonly Faktura[], sort: FakturaSortState): Faktura[] {
  if (sort.column === null) return [...docs];
  const dir: 1 | -1 = sort.direction === 'asc' ? 1 : -1;
  const column = sort.column;
  return [...docs].sort((a, b) => {
    let cmp = 0;
    switch (column) {
      case 'number':
        cmp = compareNullableString(a.document_number, b.document_number, dir, compareNaturalNb);
        if (cmp !== 0) return cmp;
        return compareNewestFirstTieBreak(a, b);
      case 'date': {
        cmp = compareNullableString(a.issue_date, b.issue_date, dir, (x, y) => x.localeCompare(y));
        if (cmp !== 0) return cmp;
        const numCmp = compareNullableString(
          a.document_number,
          b.document_number,
          dir,
          compareNaturalNb,
        );
        if (numCmp !== 0) return numCmp;
        return (a.id - b.id) * dir;
      }
      case 'buyer':
        cmp = compareNullableString(a.buyer_name, b.buyer_name, dir, compareNaturalNb);
        if (cmp !== 0) return cmp;
        return compareNewestFirstTieBreak(a, b);
      case 'amount': {
        const aAmount = a.gross_total_nok ?? a.gross_total;
        const bAmount = b.gross_total_nok ?? b.gross_total;
        const aValid = parseDecimalParts(aAmount) !== null;
        const bValid = parseDecimalParts(bAmount) !== null;
        if (!aValid && !bValid) cmp = 0;
        else if (!aValid) return 1;
        else if (!bValid) return -1;
        else cmp = compareDecimalStrings(aAmount, bAmount) * dir;
        if (cmp !== 0) return cmp;
        return compareNewestFirstTieBreak(a, b);
      }
      case 'status':
        cmp = (statusSortRank(a) - statusSortRank(b)) * dir;
        if (cmp !== 0) return cmp;
        return compareNewestFirstTieBreak(a, b);
    }
  });
}

// --- Per-company localStorage persistence for list filters & sort -----------

const VALID_STATUS_FILTERS: readonly FakturaStatusFilter[] = [
  'alle',
  'utkast',
  'ubetalt',
  'forfalt',
  'betalt',
  'kreditert',
];
const VALID_TYPE_FILTERS: readonly FakturaTypeFilter[] = ['alle', 'faktura', 'kreditnota'];
const VALID_SORT_COLUMNS: readonly FakturaSortColumn[] = [
  'number',
  'date',
  'buyer',
  'amount',
  'status',
];

export interface SavedFakturaListState {
  filter: FakturaFilterState;
  sort: FakturaSortState;
}

/**
 * Storage key scoped strictly to ``companyId`` so remembered filters (e.g.
 * «Skjul krediterte» or «Ubetalt») never bleed across companies in the same
 * browser.
 */
export function fakturaListStorageKey(companyId: number): string {
  return `myntos.faktura-list-state.v1:${companyId}`;
}

/**
 * Restore remembered invoice list filters and sort for ``companyId``.
 *
 * Free-text ``search`` is intentionally never restored so a forgotten query
 * cannot make invoices appear missing on the next visit. Corrupt or outdated
 * entries fall back cleanly to defaults.
 */
export function loadSavedFakturaListState(
  companyId: number,
  storage: Pick<Storage, 'getItem'> | null = defaultStorage(),
): SavedFakturaListState {
  const fallback: SavedFakturaListState = {
    filter: { ...DEFAULT_FAKTURA_FILTER },
    sort: { ...DEFAULT_FAKTURA_SORT },
  };
  if (storage === null) return fallback;
  try {
    const raw = storage.getItem(fakturaListStorageKey(companyId));
    if (raw === null || raw.trim() === '') return fallback;
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return fallback;
    const rec = parsed as Record<string, unknown>;

    const status =
      typeof rec.status === 'string' &&
      (VALID_STATUS_FILTERS as readonly string[]).includes(rec.status)
        ? (rec.status as FakturaStatusFilter)
        : DEFAULT_FAKTURA_FILTER.status;
    const type =
      typeof rec.type === 'string' && (VALID_TYPE_FILTERS as readonly string[]).includes(rec.type)
        ? (rec.type as FakturaTypeFilter)
        : DEFAULT_FAKTURA_FILTER.type;
    const year = typeof rec.year === 'string' && /^\d{4}$/.test(rec.year) ? rec.year : '';
    const hideCredited =
      rec.hideCredited === true && status !== 'kreditert' && type !== 'kreditnota';

    let sort: FakturaSortState = { ...DEFAULT_FAKTURA_SORT };
    if (typeof rec.sort === 'object' && rec.sort !== null && !Array.isArray(rec.sort)) {
      const sortRec = rec.sort as Record<string, unknown>;
      const col =
        typeof sortRec.column === 'string' &&
        (VALID_SORT_COLUMNS as readonly string[]).includes(sortRec.column)
          ? (sortRec.column as FakturaSortColumn)
          : null;
      const dir: SortDirection = sortRec.direction === 'asc' ? 'asc' : 'desc';
      if (col !== null) sort = { column: col, direction: dir };
    }

    return {
      filter: {
        status,
        type,
        year,
        search: '',
        hideCredited,
      },
      sort,
    };
  } catch {
    return fallback;
  }
}

/** Persist non-search invoice filters and sort for ``companyId``; clear key at defaults. */
export function saveFakturaListState(
  companyId: number,
  filter: FakturaFilterState,
  sort: FakturaSortState,
  storage: Pick<Storage, 'setItem' | 'removeItem'> | null = defaultStorage(),
): void {
  if (storage === null) return;
  const key = fakturaListStorageKey(companyId);
  const isDefault =
    filter.status === DEFAULT_FAKTURA_FILTER.status &&
    filter.type === DEFAULT_FAKTURA_FILTER.type &&
    filter.year === DEFAULT_FAKTURA_FILTER.year &&
    filter.hideCredited === DEFAULT_FAKTURA_FILTER.hideCredited &&
    sort.column === DEFAULT_FAKTURA_SORT.column;
  try {
    if (isDefault) {
      storage.removeItem(key);
      return;
    }
    storage.setItem(
      key,
      JSON.stringify({
        status: filter.status,
        type: filter.type,
        year: filter.year,
        hideCredited: filter.hideCredited,
        sort: sort.column === null ? null : { column: sort.column, direction: sort.direction },
      }),
    );
  } catch {
    // Ignore private-mode / quota errors; filters still work in memory.
  }
}
