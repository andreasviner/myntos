import { describe, expect, it } from 'vitest';
import type { Faktura } from '../api';
import { buildReviewDetailLines, buildReviewSummarySections } from './review_summary';

function makeSavedInvoice(overrides: Partial<Faktura> = {}): Faktura {
  return {
    id: 4,
    document_type: 'faktura',
    status: 'utkast',
    document_number: null,
    party_id: 1,
    buyer_name: 'LINDEMAN TECHNOLOGIES AS',
    buyer_orgnr: '938193045',
    buyer_address_line: 'Magnus den Godes gate 8',
    buyer_postal_code: '7030',
    buyer_city: 'TRONDHEIM',
    buyer_country: 'NO',
    buyer_is_business: true,
    seller_name: 'DIALGA AS',
    seller_orgnr: '912345678',
    seller_vat_registered: true,
    seller_in_foretaksregisteret: true,
    seller_bank_account: '42143341180',
    bank_account_id: 1,
    issue_date: '2026-12-20',
    delivery_date: '2026-12-20',
    delivery_place: 'TRONDHEIM',
    due_date: '2027-01-03',
    currency_code: 'NOK',
    buyer_reference: null,
    order_reference: null,
    payment_reference: null,
    payment_reference_auto: false,
    note: null,
    reverse_charge: false,
    lines: [
      {
        line_no: 1,
        description: 'ki drift',
        quantity: '1.000000',
        unit_code: 'MON',
        unit_price: '10.0000',
        discount_percent: '0.0000',
        tax_code: '3',
        tax_rate_percent: '25.000000',
        net_amount: '10.00',
        vat_amount: '2.50',
      },
    ],
    subtotals: [],
    net_total: '10.00',
    vat_total: '2.50',
    gross_total: '12.50',
    markings: ['Foretaksregisteret'],
    violations: [],
    voucher_id: null,
    credits_document_id: null,
    credited_by_document_id: null,
    credited_by_document_ids: [],
    has_ehf: false,
    ehf_sending: null,
    payment_state: 'ubetalt',
    paid_amount: '0.00',
    outstanding: '12.50',
    overdue: false,
    payments: [],
    ...overrides,
  };
}

const UNITS = [
  { code: 'MON', label: 'måned' },
  { code: 'HUR', label: 'time' },
];

describe('review_summary', () => {
  it('formats invoice lines cleanly without trailing PostgreSQL zeros', () => {
    const lines = buildReviewDetailLines(makeSavedInvoice(), UNITS);
    expect(lines).toHaveLength(1);
    expect(lines[0]?.description).toBe('ki drift');
    expect(lines[0]?.meta).toContain('1 måned × ');
    expect(lines[0]?.meta).toContain('25 % mva');
    expect(lines[0]?.meta).not.toContain('0000');
  });

  it('groups legal fields into four scannable sections with formatted orgnr and account', () => {
    const sections = buildReviewSummarySections(makeSavedInvoice(), {
      units: UNITS,
      hasLogo: false,
      logoLayout: null,
      nextKid: '',
      today: '2026-12-20',
    });

    expect(sections.map((s) => s.id)).toEqual(['buyer', 'dates', 'amounts', 'payment']);

    const buyer = sections[0]!;
    const orgRow = buyer.rows.find((r) => r.label === 'Org.nr.');
    expect(orgRow?.value).toBe('938 193 045');
    expect(orgRow?.kind).toBe('num');

    const amounts = sections[2]!;
    expect(amounts.lines).toHaveLength(1);
    const totalRow = amounts.rows.find((r) => r.kind === 'grand');
    expect(totalRow?.label).toBe('Å betale');

    const payment = sections[3]!;
    const accountRow = payment.rows.find((r) => r.label === 'Betales til');
    expect(accountRow?.value).toBe('4214.33.41180');
    expect(accountRow?.kind).toBe('num');

    const withBankName = buildReviewSummarySections(makeSavedInvoice(), {
      units: UNITS,
      hasLogo: false,
      logoLayout: null,
      nextKid: '',
      bankAccounts: [
        { id: 1, account: '42143341180', label: null, bank_name: 'Firmak', is_primary: true },
      ],
      today: '2026-12-20',
    });
    expect(withBankName[3]!.rows.find((r) => r.label === 'Betales til')?.value).toBe(
      '4214.33.41180 · Firmak',
    );
  });

  it('flags missing buyer identification and bank account with warn kind and stacks notes', () => {
    const sections = buildReviewSummarySections(
      makeSavedInvoice({
        buyer_orgnr: null,
        buyer_address_line: null,
        buyer_postal_code: null,
        buyer_city: null,
        seller_bank_account: null,
        note: 'Takk for oppdraget!\nBetal innen forfall.',
      }),
      {
        units: UNITS,
        hasLogo: false,
        logoLayout: null,
        nextKid: '',
      },
    );

    const buyerWarn = sections[0]!.rows.find((r) => r.kind === 'warn');
    expect(buyerWarn?.label).toBe('Identifisert med');

    const bankWarn = sections[3]!.rows.find((r) => r.kind === 'warn');
    expect(bankWarn?.label).toBe('Betales til');

    const noteRow = sections[3]!.rows.find((r) => r.label === 'Fritekst');
    expect(noteRow?.kind).toBe('stack');
    expect(noteRow?.value).toContain('Takk for oppdraget!');
  });
});
