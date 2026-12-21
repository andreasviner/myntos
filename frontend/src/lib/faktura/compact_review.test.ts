import { describe, expect, it } from 'vitest';
import type { Faktura } from '../api';
import {
  compactDeliveryLabel,
  compactInvoiceLines,
  compactInvoiceSubtitle,
  compactInvoiceSummaryRows,
  compactInvoiceVatRow,
  compactPaymentMeta,
  formatCompactPercent,
  formatCompactQuantity,
  shouldAutoOpenCompactReview,
} from './compact_review';

function line(description: string, netAmount: string, rate = '25'): Faktura['lines'][number] {
  return {
    line_no: 1,
    description,
    quantity: '1',
    unit_code: 'EA',
    unit_price: netAmount,
    discount_percent: '0',
    tax_code: rate === '0' ? '0' : '3',
    tax_rate_percent: rate,
    net_amount: netAmount,
    vat_amount: '0.00',
  };
}

describe('compactInvoiceSubtitle', () => {
  it('shows invoice number and short due date', () => {
    expect(
      compactInvoiceSubtitle(
        { document_number: null, due_date: '2026-12-10', document_type: 'faktura' },
        { nextDocNumber: '1042' },
      ),
    ).toBe('Faktura 1042 · forfall 10. des.');
  });

  it('falls back to draft label when next number is empty', () => {
    expect(
      compactInvoiceSubtitle({ document_number: null, due_date: '2026-12-10', document_type: 'faktura' }),
    ).toBe('Utkast · forfall 10. des.');
  });
});

describe('compactInvoiceLines', () => {
  it('shows every invoice line directly with trimmed quantity and unit price', () => {
    const items = compactInvoiceLines(
      [
        { ...line('Designarbeid', '10000.00'), quantity: '10.0000', unit_price: '1000.00', unit_code: 'HUR' },
        { ...line('Oppfølging', '1800.00'), quantity: '1.0000', unit_price: '1800.00', unit_code: 'EA' },
        line('Tegninger', '3000.00'),
        line('Møter', '2000.00'),
      ],
      'NOK',
      (code) => (code === 'HUR' ? 'timer' : 'stk'),
    );
    expect(items).toHaveLength(4);
    expect(items[0]!.description).toBe('Designarbeid');
    expect(items[0]!.meta.replace(/\u00a0/g, ' ')).toBe('10 timer × 1 000,00');
    expect(items[0]!.amount.replace(/\u00a0/g, ' ')).toBe('10 000,00');
    expect(items[1]!.meta.replace(/\u00a0/g, ' ')).toBe('1 stk × 1 800,00');
  });
});

describe('formatCompactPercent and formatCompactQuantity', () => {
  it('rounds and strips trailing zeros from backend decimal strings', () => {
    expect(formatCompactPercent('25.000000')).toBe('25');
    expect(formatCompactPercent('15.00')).toBe('15');
    expect(formatCompactPercent('11.110000')).toBe('11,11');
    expect(formatCompactPercent('0.000000')).toBe('0');
    expect(formatCompactQuantity('1.0000')).toBe('1');
    expect(formatCompactQuantity('2.5000')).toBe('2,5');
  });
});

describe('compactInvoiceVatRow', () => {
  it('rounds 25.000000% to 25% and keeps mixed rates generic', () => {
    const single = compactInvoiceVatRow({
      lines: [line('Design', '10000.00', '25.000000')],
      vat_total: '2500.00',
      currency_code: 'NOK',
      reverse_charge: false,
    });
    expect(single.label).toBe('Mva 25 %');
    expect(single.amount.replace(/\u00a0/g, ' ')).toBe('2 500,00');

    const mixed = compactInvoiceVatRow({
      lines: [line('Design', '10000.00', '25.000000'), line('Mat', '1000.00', '15.000000')],
      vat_total: '2650.00',
      currency_code: 'NOK',
      reverse_charge: false,
    });
    expect(mixed.label).toBe('Merverdiavgift');
  });
});

describe('compactDeliveryLabel and compactPaymentMeta', () => {
  it('formats EHF, checking, and payment metadata cleanly', () => {
    expect(compactDeliveryLabel('ehf')).toBe('EHF');
    expect(compactDeliveryLabel('ehf', { waiting: true })).toBe('Kontrollerer EHF …');
    expect(
      compactPaymentMeta(
        { seller_bank_account: '15064218904', payment_reference: null, payment_reference_auto: true },
        { nextKid: '00010428' },
      ),
    ).toBe('Konto 1506.42.18904 · KID 00010428');
    expect(
      compactPaymentMeta(
        { seller_bank_account: '42143341180', payment_reference: null, payment_reference_auto: false },
        { accountName: 'Firmak' },
      ),
    ).toBe('Konto 4214.33.41180 (Firmak)');
    expect(
      compactPaymentMeta(
        { seller_bank_account: '42143341180', payment_reference: '00010428', payment_reference_auto: false },
        { accountName: 'Hoved konto' },
      ),
    ).toBe('Konto 4214.33.41180 (Hoved konto) · KID 00010428');
  });

  it('auto-opens compact review only when form was collapsed and draft is complete', () => {
    expect(
      shouldAutoOpenCompactReview({
        formWasCollapsed: true,
        hasBuyerName: true,
        proposal: { lines: [{ description: 'Test', quantity: '1', unit_price: '100', tax_code: '3', unit_code: 'EA' }] },
        payloadOk: true,
      }),
    ).toBe(true);
    expect(
      shouldAutoOpenCompactReview({
        formWasCollapsed: false,
        hasBuyerName: true,
        proposal: { lines: [{ description: 'Test', quantity: '1', unit_price: '100', tax_code: '3', unit_code: 'EA' }] },
        payloadOk: true,
      }),
    ).toBe(false);
  });
});

function baseDraft(): Parameters<typeof compactInvoiceSummaryRows>[0] {
  return {
    lines: [line('månedlig ki', '10.00', '25.000000')],
    vat_total: '2.50',
    currency_code: 'NOK',
    reverse_charge: false,
    document_discount_percent: '0.000000',
    document_discount_amount: '0.00',
    allowance_total: '0.00',
    exchange_rate: null,
    issue_date: '2026-12-20',
    delivery_date: '2026-12-20',
    delivery_place: 'TRONDHEIM',
    language: 'nb',
    buyer_reference: null,
    order_reference: null,
    sales_order_reference: null,
    project_reference: null,
    attachments: [],
    note: null,
  };
}

describe('compactInvoiceSummaryRows', () => {
  it('stays minimal on a plain everyday invoice with default settings', () => {
    const rows = compactInvoiceSummaryRows(baseDraft(), {
      delivery: 'ehf',
      companyCity: 'Trondheim',
      today: '2026-12-20',
    });
    expect(rows.map((r) => r.label)).toEqual(['Mva 25 %', 'Sendes med']);
    expect(rows[0]!.value.replace(/\u00a0/g, ' ')).toBe('2,50');
    expect(rows[1]!.value).toBe('EHF');
    expect(rows[1]!.valueId).toBe('review-compact-delivery');
  });

  it('surfaces buyer reference and stacked free text when set', () => {
    const rows = compactInvoiceSummaryRows(
      {
        ...baseDraft(),
        buyer_reference: '  Ola Nordmann  ',
        note: 'Gjelder månedlig KI-drift.\nTakk for samarbeidet!',
      },
      { delivery: 'ehf', companyCity: 'TRONDHEIM', today: '2026-12-20' },
    );
    expect(rows.map((r) => r.label)).toEqual([
      'Mva 25 %',
      'Sendes med',
      'Deres referanse',
      'Fritekst',
    ]);
    expect(rows[2]!.value).toBe('Ola Nordmann');
    expect(rows[3]!.value).toBe('Gjelder månedlig KI-drift.\nTakk for samarbeidet!');
    expect(rows[3]!.stacked).toBe(true);
  });

  it('surfaces non-default dates, delivery place, currency, language, discount, references, and attachments only when set', () => {
    const rows = compactInvoiceSummaryRows(
      {
        ...baseDraft(),
        currency_code: 'EUR',
        exchange_rate: '11.450000',
        document_discount_percent: '10.000000',
        allowance_total: '100.00',
        issue_date: '2026-11-30',
        delivery_date: '2026-11-15',
        delivery_place: 'Bergen',
        language: 'en',
        buyer_reference: 'Kari Nordmann',
        order_reference: 'PO-42',
        sales_order_reference: 'T-2026-07',
        project_reference: 'PRJ-9',
        attachments: [
          {
            id: 1,
            filename: 'timeliste.pdf',
            content_type: 'application/pdf',
            size_bytes: 1024,
            ehf_compatible: true,
            included_in_ehf: false,
            created_at: '2026-12-20T10:00:00Z',
          },
        ],
        note: 'Levert etter avtale',
      },
      { delivery: 'ehf', companyCity: 'Trondheim', today: '2026-12-20' },
    );

    expect(rows.map((r) => r.label)).toEqual([
      'Fakturarabatt 10 %',
      'Mva 25 %',
      'Valutakurs',
      'Sendes med',
      'Fakturadato',
      'Levert',
      'Leveringssted',
      'PDF-språk',
      'Deres referanse',
      'Bestillingsnr.',
      'Tilbud / ordre',
      'Prosjekt',
      'Vedlegg',
      'Fritekst',
    ]);
    expect(rows[0]!.value.replace(/\u00a0/g, ' ')).toBe('-EUR 100,00');
    expect(rows[2]!.value).toBe('1 EUR = 11,4500 NOK');
    expect(rows[4]!.value).toBe('30. nov.');
    expect(rows[5]!.value).toBe('15. nov.');
    expect(rows[6]!.value).toBe('Bergen');
    expect(rows[7]!.value).toBe('Engelsk');
    expect(rows[9]!.value).toBe('PO-42');
    expect(rows[10]!.value).toBe('T-2026-07');
    expect(rows[11]!.value).toBe('PRJ-9');
    expect(rows[12]!.value).toBe('timeliste.pdf');
    expect(rows[13]!.stacked).toBe(true);
  });

  it('ignores whitespace-only optional fields and omits Levert when it matches backdated issue_date', () => {
    const rows = compactInvoiceSummaryRows(
      {
        ...baseDraft(),
        issue_date: '2026-11-30',
        delivery_date: '2026-11-30',
        buyer_reference: '   ',
        order_reference: '',
        note: '  \n  ',
      },
      { delivery: 'pdf', companyCity: 'TRONDHEIM', today: '2026-12-20' },
    );
    expect(rows.map((r) => r.label)).toEqual(['Mva 25 %', 'Sendes med', 'Fakturadato']);
    expect(rows[2]!.value).toBe('30. nov.');
  });
});
