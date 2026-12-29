import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Faktura, Unit } from './api';
import {
  canMarkInvoiceUnpaid,
  canOpenInvoiceDetail,
  detailHeading,
  detailStatusTone,
  findRelatedDocuments,
  formatBuyerAddress,
  formatPercent,
  formatQuantity,
  hasLineDiscount,
  hasNonZeroDecimal,
  hasPositiveDecimal,
  invoiceBilagHref,
  isReversiblePayment,
  listRowShortcuts,
  paymentAccountLabel,
  unitLabel,
} from './faktura-detail';

function makeDoc(overrides: Partial<Faktura> = {}): Faktura {
  return {
    id: 1,
    document_type: 'faktura',
    status: 'utstedt',
    document_number: '1001',
    party_id: 10,
    buyer_name: 'Nordic Test AS',
    buyer_orgnr: '912345678',
    buyer_address_line: 'Storgata 1',
    buyer_postal_code: '0155',
    buyer_city: 'Oslo',
    buyer_country: 'NO',
    buyer_is_business: true,
    seller_name: 'Selger AS',
    seller_orgnr: '987654321',
    seller_vat_registered: true,
    seller_in_foretaksregisteret: true,
    seller_bank_account: '15062033158',
    bank_account_id: 1,
    issue_date: '2026-12-10',
    delivery_date: '2026-12-10',
    delivery_place: 'Oslo',
    due_date: '2026-12-24',
    currency_code: 'NOK',
    buyer_reference: 'Ola Nordmann',
    order_reference: null,
    payment_reference: '000010012',
    payment_reference_auto: true,
    note: null,
    reverse_charge: false,
    lines: [],
    subtotals: [],
    net_total: '1000.00',
    vat_total: '250.00',
    gross_total: '1250.00',
    markings: ['Foretaksregisteret'],
    violations: [],
    voucher_id: 42,
    credits_document_id: null,
    credited_by_document_id: null,
    credited_by_document_ids: [],
    has_ehf: true,
    ehf_sending: null,
    payment_state: 'ubetalt',
    paid_amount: '0.00',
    outstanding: '1250.00',
    overdue: false,
    payments: [],
    ...overrides,
  };
}

describe('faktura-detail helpers', () => {
  it('checks decimal strings without float conversion', () => {
    expect(hasNonZeroDecimal('0.00')).toBe(false);
    expect(hasNonZeroDecimal('-0.00')).toBe(false);
    expect(hasNonZeroDecimal(null)).toBe(false);
    expect(hasNonZeroDecimal('0.01')).toBe(true);
    expect(hasNonZeroDecimal('-10.00')).toBe(true);
    expect(hasNonZeroDecimal('abc1')).toBe(false);

    expect(hasPositiveDecimal('0.00')).toBe(false);
    expect(hasPositiveDecimal('-10.00')).toBe(false);
    expect(hasPositiveDecimal('10.00')).toBe(true);
    expect(hasPositiveDecimal('10,50')).toBe(true);
    expect(hasPositiveDecimal('abc1')).toBe(false);
  });

  it('formats decimal quantities and percentages cleanly', () => {
    expect(formatQuantity('10.00')).toBe('10');
    expect(formatQuantity('2.5000')).toBe('2,5');
    expect(formatQuantity('1250.75')).toBe('1\u00a0250,75');
    expect(formatQuantity('0.00')).toBe('0');
    expect(formatQuantity('-3.50')).toBe('-3,5');
    expect(formatPercent('25.00')).toBe('25 %');
    expect(formatPercent('12.50')).toBe('12,5 %');
    expect(formatPercent('0')).toBe('0 %');
  });

  it('detects whether any line carries a discount', () => {
    expect(hasLineDiscount([{ discount_percent: '0' }, { discount_percent: '0.00' }])).toBe(false);
    expect(hasLineDiscount([{ discount_percent: '0' }, { discount_percent: '10.00' }])).toBe(true);
  });

  it('resolves UN/ECE unit codes with fallback', () => {
    const units: Unit[] = [
      { code: 'EA', label: 'stk' },
      { code: 'HUR', label: 'timer' },
    ];
    expect(unitLabel('HUR', units)).toBe('timer');
    expect(unitLabel('ea', units)).toBe('stk');
    expect(unitLabel('DAY', units)).toBe('DAY');
  });

  it('builds headings for invoices, credit notes, and drafts', () => {
    expect(detailHeading({ document_type: 'faktura', status: 'utstedt', document_number: '1001' })).toBe(
      'Faktura 1001',
    );
    expect(
      detailHeading({ document_type: 'kreditnota', status: 'utstedt', document_number: '1002' }),
    ).toBe('Kreditnota 1002');
    expect(detailHeading({ document_type: 'faktura', status: 'utkast', document_number: null })).toBe(
      'Fakturautkast',
    );
  });

  it('formats buyer addresses and omits Norway as the domestic default', () => {
    const country = (code: string) => (code === 'SE' ? 'Sverige' : code);
    expect(
      formatBuyerAddress(
        {
          buyer_address_line: 'Storgata 1',
          buyer_postal_code: '0155',
          buyer_city: 'Oslo',
          buyer_country: 'NO',
        },
        country,
      ),
    ).toBe('Storgata 1, 0155 Oslo');
    expect(
      formatBuyerAddress(
        {
          buyer_address_line: 'Kungsgatan 10',
          buyer_postal_code: '111 43',
          buyer_city: 'Stockholm',
          buyer_country: 'SE',
        },
        country,
      ),
    ).toBe('Kungsgatan 10, 111 43 Stockholm, Sverige');
  });

  it('builds /bilag/ search links for both issued invoices and credit notes', () => {
    expect(
      invoiceBilagHref({
        voucher_id: 42,
        issue_date: '2026-12-10',
        document_number: '1001',
        document_type: 'faktura',
      }),
    ).toBe('/bilag/?aar=2026&sok=Faktura+1001');
    expect(
      invoiceBilagHref({
        voucher_id: 43,
        issue_date: '2026-12-11',
        document_number: '1002',
        document_type: 'kreditnota',
      }),
    ).toBe('/bilag/?aar=2026&sok=Kreditnota+1002');
    expect(
      invoiceBilagHref({
        voucher_id: null,
        issue_date: null,
        document_number: null,
        document_type: 'faktura',
      }),
    ).toBeNull();
    expect(
      invoiceBilagHref({
        voucher_id: 42,
        issue_date: 'invalid',
        document_number: '1001',
        document_type: 'faktura',
      }),
    ).toBeNull();
  });

  it('resolves related original invoice and deduplicated credit notes', () => {
    const invoice = makeDoc({
      id: 10,
      document_number: '1001',
      credited_by_document_id: 11,
      credited_by_document_ids: [11, 12],
    });
    const credit1 = makeDoc({
      id: 11,
      document_type: 'kreditnota',
      document_number: '1002',
      credits_document_id: 10,
    });
    const credit2 = makeDoc({
      id: 12,
      document_type: 'kreditnota',
      document_number: '1003',
      credits_document_id: 10,
    });
    const all = [invoice, credit1, credit2];

    const fromInvoice = findRelatedDocuments(invoice, all);
    expect(fromInvoice.creditsDoc).toBeNull();
    expect(fromInvoice.creditedByDocs.map((d) => d.id)).toEqual([11, 12]);

    const fromCredit = findRelatedDocuments(credit1, all);
    expect(fromCredit.creditsDoc?.id).toBe(10);
    expect(fromCredit.creditedByDocs).toEqual([]);
  });

  it('determines detail-card eligibility and status tones', () => {
    expect(canOpenInvoiceDetail({ status: 'utstedt' }, true)).toBe(true);
    expect(canOpenInvoiceDetail({ status: 'utstedt' }, false)).toBe(true);
    expect(canOpenInvoiceDetail({ status: 'utkast' }, true)).toBe(false);
    expect(canOpenInvoiceDetail({ status: 'utkast' }, false)).toBe(true);

    expect(
      detailStatusTone({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'betalt',
        overdue: false,
      }),
    ).toBe('ok');
    expect(
      detailStatusTone({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'ubetalt',
        overdue: true,
      }),
    ).toBe('danger');
    expect(
      detailStatusTone({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'delvis_betalt',
        overdue: false,
      }),
    ).toBe('warn');
    expect(
      detailStatusTone({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'ubetalt',
        overdue: false,
      }),
    ).toBe('info');
    expect(
      detailStatusTone({
        status: 'utkast',
        document_type: 'faktura',
        payment_state: null,
        overdue: false,
      }),
    ).toBe('muted');
    expect(
      detailStatusTone({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'kreditert',
        overdue: false,
      }),
    ).toBe('muted');
    expect(
      detailStatusTone({
        status: 'utstedt',
        document_type: 'kreditnota',
        payment_state: null,
        overdue: false,
      }),
    ).toBe('muted');
  });

  it('keeps grid row shortcuts concise and tailored to invoice state', () => {
    // Paid invoices get only calm PDF + Copy shortcuts (no reminders, EHF send, or credit in grid).
    expect(
      listRowShortcuts(
        makeDoc({ payment_state: 'betalt', overdue: false }),
        { mayWrite: true, canSendEhf: false },
      ),
    ).toEqual([
      { kind: 'pdf', tone: 'muted' },
      { kind: 'copy', tone: 'muted' },
    ]);

    // Unpaid invoice gets Register payment (primary), optional EHF send, and PDF.
    expect(
      listRowShortcuts(
        makeDoc({ payment_state: 'ubetalt', overdue: false }),
        { mayWrite: true, canSendEhf: true },
      ),
    ).toEqual([
      { kind: 'pay', tone: 'primary' },
      { kind: 'send-ehf', tone: 'muted' },
      { kind: 'pdf', tone: 'muted' },
    ]);

    // Overdue unpaid invoice adds the reminder shortcut without credit or write-off clutter.
    expect(
      listRowShortcuts(
        makeDoc({ payment_state: 'ubetalt', overdue: true }),
        { mayWrite: true, canSendEhf: false },
      ),
    ).toEqual([
      { kind: 'pay', tone: 'primary' },
      { kind: 'reminder', tone: 'muted' },
      { kind: 'pdf', tone: 'muted' },
    ]);

    // Drafts offer Edit, PDF, Delete to writers; PDF only to readers.
    expect(
      listRowShortcuts(
        makeDoc({ status: 'utkast', payment_state: null }),
        { mayWrite: true, canSendEhf: false },
      ),
    ).toEqual([
      { kind: 'edit', tone: 'primary' },
      { kind: 'pdf', tone: 'muted' },
      { kind: 'delete', tone: 'danger' },
    ]);
    expect(
      listRowShortcuts(
        makeDoc({ status: 'utkast', payment_state: null }),
        { mayWrite: false, canSendEhf: false },
      ),
    ).toEqual([{ kind: 'pdf', tone: 'muted' }]);

    // Credit notes offer Refund while refundable, optional EHF send, and PDF.
    expect(
      listRowShortcuts(
        makeDoc({
          document_type: 'kreditnota',
          payment_state: null,
          remaining_refundable: '1250.00',
        }),
        { mayWrite: true, canSendEhf: true },
      ),
    ).toEqual([
      { kind: 'refund', tone: 'primary' },
      { kind: 'send-ehf', tone: 'muted' },
      { kind: 'pdf', tone: 'muted' },
    ]);
    expect(
      listRowShortcuts(
        makeDoc({
          document_type: 'kreditnota',
          payment_state: null,
          remaining_refundable: '0.00',
        }),
        { mayWrite: true, canSendEhf: false },
      ),
    ).toEqual([{ kind: 'pdf', tone: 'muted' }]);

    // Read-only roles only see PDF in the grid.
    expect(
      listRowShortcuts(
        makeDoc({ payment_state: 'ubetalt', overdue: true }),
        { mayWrite: false, canSendEhf: true },
      ),
    ).toEqual([{ kind: 'pdf', tone: 'muted' }]);
  });

  it('determines payment reversibility, account labels, and unpay eligibility', () => {
    const bankPayment = {
      voucher_id: 101,
      voucher_no: 'BET-1',
      paid_on: '2026-12-13',
      amount: '1250.00',
      payment_account: '1920',
    };
    const cashPayment = { ...bankPayment, voucher_id: 102, payment_account: '1900' };
    const reallocPayment = { ...bankPayment, voucher_id: 103, payment_account: '1500' };

    expect(isReversiblePayment(bankPayment)).toBe(true);
    expect(isReversiblePayment(cashPayment)).toBe(true);
    expect(isReversiblePayment(reallocPayment)).toBe(false);

    expect(paymentAccountLabel('1920')).toBe('til banken');
    expect(paymentAccountLabel('1900')).toBe('kontant');
    expect(paymentAccountLabel('1500')).toBe('omført fra tidligere faktura');

    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ payment_state: 'betalt', payments: [bankPayment] }),
        true,
      ),
    ).toBe(true);
    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ payment_state: 'betalt', payments: [bankPayment, cashPayment] }),
        true,
      ),
    ).toBe(true);
    // Viewers cannot mark an invoice unpaid.
    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ payment_state: 'betalt', payments: [bankPayment] }),
        false,
      ),
    ).toBe(false);
    // Unpaid, partially paid, credited, credit notes, drafts, or reallocated invoices do not get Mark as unpaid.
    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ payment_state: 'delvis_betalt', payments: [bankPayment] }),
        true,
      ),
    ).toBe(false);
    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ payment_state: 'betalt', payments: [reallocPayment] }),
        true,
      ),
    ).toBe(false);
    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ payment_state: 'betalt', payments: [] }),
        true,
      ),
    ).toBe(false);
    expect(
      canMarkInvoiceUnpaid(
        makeDoc({ document_type: 'kreditnota', payment_state: null, payments: [] }),
        true,
      ),
    ).toBe(false);
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('downloadFakturaMergedPdf hardening', () => {
  it('wraps mid-stream arrayBuffer errors as network ApiError, rejects invalid ids, and clamps header counters', async () => {
    const store = new Map<string, string>([
      ['myntos.company', JSON.stringify({ id: 12, name: 'Test AS', verified: true })],
    ]);
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => void store.set(k, v),
        removeItem: (k: string) => void store.delete(k),
      },
    });

    const { downloadFakturaMergedPdf } = await import('./api/faktura_extras');
    await expect(downloadFakturaMergedPdf(12, 0)).rejects.toMatchObject({
      status: 0,
      code: 'invalid_path',
    });

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        headers: new Headers({ 'Content-Type': 'application/pdf' }),
        arrayBuffer: async () => {
          throw new TypeError('stream aborted');
        },
      })),
    );
    await expect(downloadFakturaMergedPdf(12, 9)).rejects.toMatchObject({
      status: 0,
      code: 'network',
    });

    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('%PDF-1.7', {
            status: 200,
            headers: {
              'Content-Type': 'application/pdf',
              'X-Merged-Attachments-Count': '-5',
              'X-Skipped-Attachments-Count': 'Infinity',
            },
          }),
      ),
    );
    const res = await downloadFakturaMergedPdf(12, 9, '../bad/fallback.pdf');
    expect(res.mergedCount).toBe(0);
    expect(res.skippedCount).toBe(0);
    expect(res.filename).not.toContain('/');
    expect(res.filename.startsWith('.')).toBe(false);

    // Company switch while merged PDF download is in flight must reject with WrongCompanyError.
    const { setActiveCompany, clearActiveCompany } = await import('./tenant');
    setActiveCompany({ id: 12, name: 'Test AS', verified: true, orgnr: '912345678' } as never);
    try {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () => {
          setActiveCompany({ id: 99, name: 'Other AS', verified: true, orgnr: '987654321' } as never);
          return new Response('%PDF-1.7', {
            status: 200,
            headers: { 'Content-Type': 'application/pdf' },
          });
        }),
      );
      await expect(downloadFakturaMergedPdf(12, 9)).rejects.toMatchObject({
        name: 'WrongCompanyError',
        code: 'wrong-company',
      });
    } finally {
      clearActiveCompany();
    }
  });
});
