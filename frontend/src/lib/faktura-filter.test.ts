import { describe, expect, it } from 'vitest';

import type { Faktura } from './api';
import {
  DEFAULT_FAKTURA_FILTER,
  DEFAULT_FAKTURA_SORT,
  applyHideCredited,
  applyStatusFilter,
  applyTypeFilter,
  availableInvoiceYears,
  buildServerListQuery,
  compareDecimalStrings,
  countByStatus,
  defaultSortDirection,
  filterInvoices,
  hasActiveFilters,
  isCreditedDocument,
  loadSavedFakturaListState,
  matchesSearchQuery,
  nextSortState,
  saveFakturaListState,
  shouldExcludeCredited,
  sortInvoices,
  statusSortRank,
} from './faktura-filter';

function doc(overrides: Partial<Faktura> = {}): Faktura {
  return {
    id: 1,
    document_type: 'faktura',
    status: 'utstedt',
    document_number: '2026-0001',
    party_id: 10,
    buyer_name: 'Nordic Consulting AS',
    buyer_orgnr: '910000012',
    buyer_address_line: 'Storgata 1',
    buyer_postal_code: '0154',
    buyer_city: 'Oslo',
    buyer_country: 'NO',
    buyer_is_business: true,
    seller_name: 'Selger AS',
    seller_orgnr: '910000004',
    seller_vat_registered: true,
    seller_in_foretaksregisteret: true,
    seller_bank_account: '12345678903',
    seller_iban: null,
    seller_bic: null,
    bank_account_id: null,
    issue_date: '2026-05-10',
    delivery_date: '2026-05-10',
    delivery_place: 'Oslo',
    due_date: '2026-05-24',
    currency_code: 'NOK',
    exchange_rate: '1',
    exchange_rate_date: null,
    payment_reference: '20260510202600018',
    payment_reference_auto: true,
    buyer_reference: 'PO-42',
    order_reference: 'ORD-99',
    note: null,
    reverse_charge: false,
    markings: [],
    document_discount_percent: '0',
    document_discount_amount: '0',
    language: 'nb',
    lines: [],
    subtotals: [],
    net_total: '10000.00',
    allowance_total: '0.00',
    vat_total: '2500.00',
    gross_total: '12500.00',
    net_total_nok: null,
    vat_total_nok: null,
    gross_total_nok: null,
    violations: [],
    voucher_id: 100,
    credits_document_id: null,
    credited_by_document_id: null,
    credited_by_document_ids: [],
    credited_amount: '0.00',
    remaining_creditable: '12500.00',
    has_ehf: true,
    attachments: [],
    ehf_sending: null,
    payment_state: 'ubetalt',
    paid_amount: '0.00',
    outstanding: '12500.00',
    paid_nok: '0.00',
    outstanding_nok: '12500.00',
    overpayment_amount: '0.00',
    overdue: false,
    payments: [],
    refunded_amount: null,
    remaining_refundable: null,
    refunded_nok: null,
    remaining_refundable_nok: null,
    refunds: [],
    ...overrides,
  };
}

describe('faktura-filter', () => {
  const sample: Faktura[] = [
    doc({ id: 1, document_number: '2026-0001', payment_state: 'betalt', issue_date: '2026-02-01' }),
    doc({
      id: 2,
      document_number: '2026-0002',
      payment_state: 'ubetalt',
      overdue: true,
      buyer_name: 'Fjord Bygg AS',
      buyer_orgnr: '920000020',
      issue_date: '2026-03-15',
    }),
    doc({
      id: 3,
      document_number: '2025-0014',
      payment_state: 'delvis_betalt',
      overdue: false,
      issue_date: '2025-11-20',
    }),
    doc({
      id: 4,
      status: 'utkast',
      document_number: null,
      issue_date: null,
      delivery_date: '2026-05-12',
      payment_state: null,
      buyer_name: 'Utkast Kunde AS',
    }),
    doc({
      id: 5,
      document_type: 'kreditnota',
      document_number: '2026-0003',
      payment_state: null,
      issue_date: '2026-04-02',
    }),
    doc({
      id: 6,
      document_type: 'faktura',
      document_number: '2026-0004',
      payment_state: 'kreditert',
      credited_by_document_id: 5,
      credited_by_document_ids: [5],
      credited_amount: '12500.00',
      remaining_creditable: '0.00',
      issue_date: '2026-04-01',
    }),
    doc({
      id: 7,
      document_type: 'faktura',
      document_number: '2026-0005',
      payment_state: 'ubetalt',
      credited_by_document_id: 99,
      credited_by_document_ids: [99],
      credited_amount: '2500.00',
      remaining_creditable: '10000.00',
      issue_date: '2026-04-05',
    }),
  ];

  it('filters by status bucket accurately', () => {
    expect(filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, status: 'utkast' }).map((d) => d.id)).toEqual([4]);
    expect(filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, status: 'ubetalt' }).map((d) => d.id)).toEqual([2, 3, 7]);
    expect(filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, status: 'forfalt' }).map((d) => d.id)).toEqual([2]);
    expect(filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, status: 'betalt' }).map((d) => d.id)).toEqual([1]);
    expect(filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, status: 'kreditert' }).map((d) => d.id)).toEqual([5, 6]);
  });

  it('excludes credited invoices under type=faktura unless status=kreditert, and supports hideCredited', () => {
    expect(isCreditedDocument(sample[4])).toBe(true); // kreditnota
    expect(isCreditedDocument(sample[5])).toBe(true); // fully credited invoice
    expect(isCreditedDocument(sample[6])).toBe(false); // partially credited invoice stays visible
    expect(isCreditedDocument(sample[3])).toBe(false); // draft

    // Type=faktura under All filters out credit notes AND fully credited invoices,
    // while keeping drafts, paid, unpaid, overdue, and partially credited invoices.
    expect(
      filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, type: 'faktura' }).map((d) => d.id),
    ).toEqual([1, 2, 3, 4, 7]);

    // Under the Credited pill, type=faktura isolates credited invoices and
    // type=kreditnota isolates credit notes.
    expect(
      filterInvoices(sample, {
        ...DEFAULT_FAKTURA_FILTER,
        status: 'kreditert',
        type: 'faktura',
      }).map((d) => d.id),
    ).toEqual([6]);
    expect(
      filterInvoices(sample, {
        ...DEFAULT_FAKTURA_FILTER,
        status: 'kreditert',
        type: 'kreditnota',
      }).map((d) => d.id),
    ).toEqual([5]);

    // Hide credited toggle excludes both credit notes and fully credited invoices under All.
    expect(
      filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, hideCredited: true }).map((d) => d.id),
    ).toEqual([1, 2, 3, 4, 7]);

    // Contradictory transitions resolve cleanly.
    expect(applyStatusFilter({ ...DEFAULT_FAKTURA_FILTER, hideCredited: true }, 'kreditert')).toEqual({
      ...DEFAULT_FAKTURA_FILTER,
      status: 'kreditert',
      hideCredited: false,
    });
    expect(applyTypeFilter({ ...DEFAULT_FAKTURA_FILTER, hideCredited: true }, 'kreditnota')).toEqual({
      ...DEFAULT_FAKTURA_FILTER,
      type: 'kreditnota',
      hideCredited: false,
    });
    expect(
      applyHideCredited({ ...DEFAULT_FAKTURA_FILTER, status: 'kreditert', type: 'kreditnota' }, true),
    ).toEqual({
      ...DEFAULT_FAKTURA_FILTER,
      status: 'alle',
      type: 'alle',
      hideCredited: true,
    });
    expect(shouldExcludeCredited({ status: 'alle', type: 'faktura', hideCredited: false })).toBe(true);
    expect(shouldExcludeCredited({ status: 'kreditert', type: 'faktura', hideCredited: false })).toBe(
      false,
    );
  });

  it('combines type, year, and free-text search including spaced orgnr', () => {
    expect(
      filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, type: 'kreditnota' }).map((d) => d.id),
    ).toEqual([5]);
    expect(
      filterInvoices(sample, { ...DEFAULT_FAKTURA_FILTER, year: '2025' }).map((d) => d.id),
    ).toEqual([3]);
    expect(matchesSearchQuery(sample[1], '920 000 020')).toBe(true);
    expect(matchesSearchQuery(sample[0], 'po-42')).toBe(true);
    expect(matchesSearchQuery(sample[0], '20260510202600018')).toBe(true);
    expect(matchesSearchQuery(sample[0], 'ikke-funnet')).toBe(false);
  });

  it('extracts sorted unique years and status counts', () => {
    expect(availableInvoiceYears(sample)).toEqual(['2026', '2025']);
    expect(countByStatus(sample)).toEqual({
      alle: 7,
      utkast: 1,
      ubetalt: 3,
      forfalt: 1,
      betalt: 1,
      kreditert: 2,
    });
  });

  it('reports active state and builds server query', () => {
    expect(hasActiveFilters(DEFAULT_FAKTURA_FILTER)).toBe(false);
    expect(hasActiveFilters({ ...DEFAULT_FAKTURA_FILTER, search: 'Fjord' })).toBe(true);
    expect(hasActiveFilters({ ...DEFAULT_FAKTURA_FILTER, hideCredited: true })).toBe(true);
    expect(
      buildServerListQuery({
        status: 'forfalt',
        type: 'faktura',
        year: '2026',
        search: 'Fjord',
        hideCredited: false,
      }),
    ).toEqual({
      limit: 500,
      overdue_only: true,
      document_type: 'faktura',
      fra: '2026-01-01',
      til: '2026-12-31',
      sok: 'Fjord',
    });
    expect(
      buildServerListQuery({
        ...DEFAULT_FAKTURA_FILTER,
        type: 'faktura',
      }),
    ).toEqual({
      limit: 500,
      document_type: 'faktura',
      exclude_credited: true,
    });
    expect(
      buildServerListQuery({
        ...DEFAULT_FAKTURA_FILTER,
        hideCredited: true,
      }),
    ).toEqual({
      limit: 500,
      exclude_credited: true,
    });
    expect(
      buildServerListQuery({
        ...DEFAULT_FAKTURA_FILTER,
        status: 'kreditert',
        type: 'faktura',
      }),
    ).toEqual({
      limit: 500,
      document_type: 'faktura',
      payment_state: 'kreditert',
    });
  });

  it('cycles column sort states cleanly and switches between columns', () => {
    expect(defaultSortDirection('buyer')).toBe('asc');
    expect(defaultSortDirection('status')).toBe('asc');
    expect(defaultSortDirection('number')).toBe('desc');
    expect(defaultSortDirection('date')).toBe('desc');
    expect(defaultSortDirection('amount')).toBe('desc');

    const step1 = nextSortState(DEFAULT_FAKTURA_SORT, 'date');
    expect(step1).toEqual({ column: 'date', direction: 'desc' });
    const step2 = nextSortState(step1, 'date');
    expect(step2).toEqual({ column: 'date', direction: 'asc' });
    const step3 = nextSortState(step2, 'date');
    expect(step3).toEqual(DEFAULT_FAKTURA_SORT);

    const switched = nextSortState(step1, 'buyer');
    expect(switched).toEqual({ column: 'buyer', direction: 'asc' });
    expect(nextSortState(switched, 'buyer')).toEqual({ column: 'buyer', direction: 'desc' });
    expect(nextSortState({ column: 'buyer', direction: 'desc' }, 'buyer')).toEqual(
      DEFAULT_FAKTURA_SORT,
    );
  });

  it('compares Decimal strings without floating-point rounding', () => {
    expect(compareDecimalStrings('99.90', '100.00')).toBeLessThan(0);
    expect(compareDecimalStrings('12.5', '12.50')).toBe(0);
    expect(compareDecimalStrings('-0.00', '0')).toBe(0);
    expect(compareDecimalStrings('-500.00', '-1250.50')).toBeGreaterThan(0);
    expect(compareDecimalStrings('-1.00', '0.01')).toBeLessThan(0);
    expect(
      compareDecimalStrings('9007199254740993.01', '9007199254740993.02'),
    ).toBeLessThan(0);
  });

  it('sorts by number, date, buyer, amount, and status while keeping nulls last', () => {
    const rows: Faktura[] = [
      doc({
        id: 10,
        document_number: '2026-0002',
        issue_date: '2026-03-10',
        buyer_name: 'Østfold Energi AS',
        gross_total: '5000.00',
        payment_state: 'betalt',
        overdue: false,
      }),
      doc({
        id: 11,
        document_number: '2026-0010',
        issue_date: '2026-04-01',
        buyer_name: 'Albatross AS',
        currency_code: 'EUR',
        gross_total: '1000.00',
        gross_total_nok: '11800.00',
        payment_state: 'ubetalt',
        overdue: true,
      }),
      doc({
        id: 12,
        document_number: '2026-0001',
        issue_date: '2026-01-15',
        buyer_name: 'Ås Bygg AS',
        gross_total: '9500.00',
        payment_state: 'ubetalt',
        overdue: false,
      }),
      doc({
        id: 13,
        status: 'utkast',
        document_number: null,
        issue_date: null,
        buyer_name: '',
        gross_total: '250.00',
        payment_state: null,
        overdue: false,
      }),
      doc({
        id: 14,
        document_type: 'kreditnota',
        document_number: '2026-0003',
        issue_date: '2026-03-10',
        buyer_name: 'Bergen Marine AS',
        gross_total: '3000.00',
        payment_state: null,
        overdue: false,
      }),
    ];

    // Default preserves input order without mutating.
    const unchanged = sortInvoices(rows, DEFAULT_FAKTURA_SORT);
    expect(unchanged.map((d) => d.id)).toEqual([10, 11, 12, 13, 14]);
    expect(unchanged).not.toBe(rows);

    // Number: natural ordering (2026-0010 > 2026-0003 > 2026-0002 > 2026-0001), draft last.
    expect(sortInvoices(rows, { column: 'number', direction: 'desc' }).map((d) => d.id)).toEqual([
      11, 14, 10, 12, 13,
    ]);
    expect(sortInvoices(rows, { column: 'number', direction: 'asc' }).map((d) => d.id)).toEqual([
      12, 10, 14, 11, 13,
    ]);

    // Date: ISO dates with same-day tie-break by document number, draft last.
    expect(sortInvoices(rows, { column: 'date', direction: 'desc' }).map((d) => d.id)).toEqual([
      11, 14, 10, 12, 13,
    ]);
    expect(sortInvoices(rows, { column: 'date', direction: 'asc' }).map((d) => d.id)).toEqual([
      12, 10, 14, 11, 13,
    ]);

    // Buyer: Norwegian collation (A -> B -> Ø -> Å), blank buyer last.
    expect(sortInvoices(rows, { column: 'buyer', direction: 'asc' }).map((d) => d.id)).toEqual([
      11, 14, 10, 12, 13,
    ]);
    expect(sortInvoices(rows, { column: 'buyer', direction: 'desc' }).map((d) => d.id)).toEqual([
      12, 10, 14, 11, 13,
    ]);

    // Amount: NOK equivalent (11800 > 9500 > 5000 > 3000 > 250).
    expect(sortInvoices(rows, { column: 'amount', direction: 'desc' }).map((d) => d.id)).toEqual([
      11, 12, 10, 14, 13,
    ]);
    expect(sortInvoices(rows, { column: 'amount', direction: 'asc' }).map((d) => d.id)).toEqual([
      13, 14, 10, 12, 11,
    ]);

    // Malformed amounts stay at the bottom in both asc and desc directions.
    const withBad = [...rows, doc({ id: 99, gross_total: 'N/A', gross_total_nok: null })];
    expect(sortInvoices(withBad, { column: 'amount', direction: 'desc' }).at(-1)?.id).toBe(99);
    expect(sortInvoices(withBad, { column: 'amount', direction: 'asc' }).at(-1)?.id).toBe(99);

    // Status: overdue -> unpaid -> draft -> paid -> credit note.
    expect(sortInvoices(rows, { column: 'status', direction: 'asc' }).map((d) => d.id)).toEqual([
      11, 12, 13, 10, 14,
    ]);
    expect(statusSortRank(rows[1])).toBeLessThan(statusSortRank(rows[2]));
    expect(statusSortRank(rows[2])).toBeLessThan(statusSortRank(rows[3]));
    expect(statusSortRank(rows[3])).toBeLessThan(statusSortRank(rows[0]));
    expect(statusSortRank(rows[0])).toBeLessThan(statusSortRank(rows[4]));
  });

  it('persists and restores filters and sort per company while keeping search transient', () => {
    const store = new Map<string, string>();
    const memStorage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    };

    saveFakturaListState(
      7,
      {
        status: 'ubetalt',
        type: 'faktura',
        year: '2026',
        search: 'Fjordbygg',
        hideCredited: true,
      },
      { column: 'amount', direction: 'asc' },
      memStorage,
    );

    // Restored for company 7 without the transient search query.
    expect(loadSavedFakturaListState(7, memStorage)).toEqual({
      filter: {
        status: 'ubetalt',
        type: 'faktura',
        year: '2026',
        search: '',
        hideCredited: true,
      },
      sort: { column: 'amount', direction: 'asc' },
    });

    // Company 8 remains completely isolated.
    expect(loadSavedFakturaListState(8, memStorage)).toEqual({
      filter: DEFAULT_FAKTURA_FILTER,
      sort: DEFAULT_FAKTURA_SORT,
    });

    // Resetting back to defaults removes the storage entry cleanly.
    saveFakturaListState(7, DEFAULT_FAKTURA_FILTER, DEFAULT_FAKTURA_SORT, memStorage);
    expect(store.size).toBe(0);

    // Corrupt JSON and contradictory saved values fall back safely.
    store.set('myntos.faktura-list-state.v1:9', '{not-json');
    expect(loadSavedFakturaListState(9, memStorage)).toEqual({
      filter: DEFAULT_FAKTURA_FILTER,
      sort: DEFAULT_FAKTURA_SORT,
    });
    store.set('myntos.faktura-list-state.v1:9', '[]');
    expect(loadSavedFakturaListState(9, memStorage)).toEqual({
      filter: DEFAULT_FAKTURA_FILTER,
      sort: DEFAULT_FAKTURA_SORT,
    });
    store.set(
      'myntos.faktura-list-state.v1:9',
      JSON.stringify({ status: 'kreditert', hideCredited: true, year: 'bad' }),
    );
    expect(loadSavedFakturaListState(9, memStorage).filter).toEqual({
      status: 'kreditert',
      type: 'alle',
      year: '',
      search: '',
      hideCredited: false,
    });
  });
});
