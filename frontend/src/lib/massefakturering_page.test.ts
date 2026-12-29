import { afterEach, describe, expect, it, vi } from 'vitest';

import type { InkassoExportBundle, RunAutoPurringResult } from './api_portal';
import {
  describeMassGroupBuyerStatus,
  formatMassInvoiceResultMessage,
  formatMemberClassificationSuffix,
  formatRunAutoPurringResult,
  isNonNegativeDecimal,
  isPositiveDecimal,
  isPublicCreditNote,
  parseMassBuyerTypeSelect,
  parseMassInvoiceLines,
  parsePaymentTermsDays,
  renderInkassoBundleIntoDom,
  sanitizeDownloadFilename,
  sumDecimalAmounts,
  tabFromMassefaktureringHash,
} from './massefakturering_page';
import {
  customerClassificationBadge,
  customerTypeSelectValue,
  filterParties,
  parseCustomerTypeSelect,
} from './parter_page';
import { resolveDefaultEmailForDocument } from './massefakturering_portal';

describe('parter & massefakturering private vs business classification (#6)', () => {
  it('maps Party.is_business to and from form select values cleanly', () => {
    expect(customerTypeSelectValue(false)).toBe('false');
    expect(customerTypeSelectValue(true)).toBe('true');
    expect(customerTypeSelectValue(null)).toBe('');
    expect(customerTypeSelectValue(undefined)).toBe('');

    expect(parseCustomerTypeSelect('false', false)).toBe(false);
    expect(parseCustomerTypeSelect('true', false)).toBe(true);
    expect(parseCustomerTypeSelect('', false)).toBeNull();
    // Customers with a 9-digit org.nr. are always treated as businesses.
    expect(parseCustomerTypeSelect('false', true)).toBe(true);

    expect(
      customerClassificationBadge({ party_type: 'kunde', orgnr: null, is_business: false })?.label,
    ).toBe('Privat');
    expect(
      customerClassificationBadge({ party_type: 'kunde', orgnr: '999888777', is_business: false }),
    ).toBeNull();
    expect(
      customerClassificationBadge({ party_type: 'leverandor', orgnr: null, is_business: false }),
    ).toBeNull();
  });

  it('flags unclassified customers without orgnr in mass invoicing and supports private override', () => {
    expect(parseMassBuyerTypeSelect('false')).toBe(false);
    expect(parseMassBuyerTypeSelect('true')).toBe(true);
    expect(parseMassBuyerTypeSelect('')).toBeNull();

    expect(formatMemberClassificationSuffix({ orgnr: null, is_business: false })).toBe(' · Privat');
    expect(formatMemberClassificationSuffix({ orgnr: null, is_business: true })).toBe(' · Bedrift');
    expect(formatMemberClassificationSuffix({ orgnr: null, is_business: null })).toBe(
      ' · Uten org.nr.',
    );
    expect(formatMemberClassificationSuffix({ orgnr: '938193045', is_business: true })).toBe('');

    const group = {
      id: 1,
      company_id: 1,
      name: 'Medlemmer 2027',
      description: null,
      default_payment_terms_days: 14,
      member_count: 2,
      created_at: '2026-12-20T00:00:00Z',
      updated_at: '2026-12-20T00:00:00Z',
      members: [
        {
          party_id: 10,
          party_code: '10001',
          name: 'Ola Nordmann',
          orgnr: null,
          city: 'Oslo',
          is_business: null,
          added_at: '2026-12-20T00:00:00Z',
        },
        {
          party_id: 11,
          party_code: '10002',
          name: 'Kari Nordmann',
          orgnr: null,
          city: 'Bergen',
          is_business: false,
          added_at: '2026-12-20T00:00:00Z',
        },
      ],
    };

    expect(describeMassGroupBuyerStatus(group, null)).toContain('1 kunde(r)');
    expect(describeMassGroupBuyerStatus(group, false)).toContain('faktureres som privatperson');

    const msg = formatMassInvoiceResultMessage({
      company_id: 1,
      group_id: 1,
      group_name: 'Medlemmer 2027',
      draft_count: 2,
      total_gross: '1000.00',
      drafts: [
        {
          document_id: 1,
          party_id: 10,
          buyer_name: 'Ola Nordmann',
          buyer_is_business: false,
          status: 'utkast',
          due_date: '2027-01-15',
          net_total: '500.00',
          vat_total: '0.00',
          gross_total: '500.00',
        },
        {
          document_id: 2,
          party_id: 11,
          buyer_name: 'Kari Nordmann',
          buyer_is_business: false,
          status: 'utkast',
          due_date: '2027-01-15',
          net_total: '500.00',
          vat_total: '0.00',
          gross_total: '500.00',
        },
      ],
    });
    expect(msg).toContain('2 som privatperson');
  });

  it('filters parties by email and resolves default portal email from customer record (Item 4)', () => {
    const customers = [
      {
        id: 10,
        party_id: '10001',
        party_type: 'kunde' as const,
        name: 'Fjord Design AS',
        orgnr: '915933149',
        email: 'faktura@fjorddesign.no',
        address_line: 'Storgata 1',
        postal_code: '0155',
        city: 'Oslo',
        country: 'NO',
        is_business: true,
        invoice_language: null,
        balance_account_id: 1,
        default_buyer_reference: null,
        default_order_reference: null,
        reference_required: false,
        created_at: '2026-12-20T00:00:00Z',
      },
      {
        id: 11,
        party_id: '10002',
        party_type: 'kunde' as const,
        name: 'Uten Epost AS',
        orgnr: null,
        email: null,
        address_line: null,
        postal_code: null,
        city: 'Bergen',
        country: 'NO',
        is_business: false,
        invoice_language: null,
        balance_account_id: 1,
        default_buyer_reference: null,
        default_order_reference: null,
        reference_required: false,
        created_at: '2026-12-20T00:00:00Z',
      },
    ];

    expect(filterParties(customers, 'fjorddesign.no', '').map((p) => p.id)).toEqual([10]);
    expect(
      resolveDefaultEmailForDocument(
        'faktura',
        50,
        [{ id: 50, party_id: 10 } as never],
        [],
        customers,
      ),
    ).toBe('faktura@fjorddesign.no');
    expect(
      resolveDefaultEmailForDocument(
        'tilbud',
        60,
        [],
        [{ id: 60, party_id: 11 } as never],
        customers,
      ),
    ).toBe('');
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('massefakturering decimal precision, filename safety, and line validation', () => {
  it('sums decimal money strings in exact øre without floating-point drift', () => {
    expect(sumDecimalAmounts('0.10', '0.20', '0.00')).toBe('0.30');
    expect(sumDecimalAmounts('38.00', '12.34', '5.67')).toBe('56.01');
    expect(sumDecimalAmounts('999999999999.99', '0.01')).toBe('1000000000000.00');
  });

  it('sanitizes download filenames against traversal and control characters', () => {
    expect(sanitizeDownloadFilename('../../evil\r\nname.pdf', 'fallback.pdf')).toBe(
      '-..-evil-name.pdf',
    );
    expect(sanitizeDownloadFilename('   ', 'inkasso.csv')).toBe('inkasso.csv');
    expect(sanitizeDownloadFilename('...', 'inkasso.csv')).toBe('inkasso.csv');
    expect(sanitizeDownloadFilename('faktura-2026-0001.pdf', 'fallback.pdf')).toBe(
      'faktura-2026-0001.pdf',
    );
  });

  it('refuses to silently drop priced rows missing a description and normalizes valid lines', () => {
    const missingDesc = parseMassInvoiceLines([
      { description: 'Kontingent', quantity: '1', unit_price: '500', tax_code: '0' },
      { description: '  ', quantity: '1', unit_price: '250,50', tax_code: '0' },
    ]);
    expect(missingDesc.ok).toBe(false);

    const valid = parseMassInvoiceLines([
      { description: 'Kontingent 2027', quantity: '1', unit_price: '1 250,50', tax_code: '0' },
      { description: '', quantity: '1', unit_price: '', tax_code: '0' },
    ]);
    expect(valid).toEqual({
      ok: true,
      lines: [
        {
          description: 'Kontingent 2027',
          quantity: '1',
          unit_price: '1250.50',
          tax_code: '0',
        },
      ],
    });
  });

  it('renders inkasso extras with exact decimal arithmetic and data-no-translate on debtor names', () => {
    class FakeNode {
      tagName: string;
      className = '';
      textContent = '';
      dataset: Record<string, string> = {};
      attributes = new Map<string, string>();
      children: FakeNode[] = [];
      constructor(tag: string) {
        this.tagName = tag.toUpperCase();
      }
      setAttribute(name: string, value: string): void {
        this.attributes.set(name, value);
      }
      append(...nodes: FakeNode[]): void {
        this.children.push(...nodes);
      }
      replaceChildren(...nodes: FakeNode[]): void {
        this.children = [...nodes];
      }
    }
    vi.stubGlobal('document', { createElement: (tag: string) => new FakeNode(tag) });

    const summaryEl = new FakeNode('div');
    const tbody = new FakeNode('tbody');
    const bundle: InkassoExportBundle = {
      company_id: 1,
      exported_at: '2026-12-20T00:00:00Z',
      as_of_date: '2026-12-20',
      creditor_name: 'Alfa AS',
      creditor_orgnr: '938193045',
      creditor_bank_account: '12345678903',
      creditor_iban: null,
      case_count: 1,
      total_principal: '1000.00',
      total_fees: '0.10',
      total_interest: '0.20',
      total_claim: '1000.30',
      csv_filename: 'inkasso.csv',
      csv_content: '',
      cases: [
        {
          document_id: 1,
          document_number: '2026-0001',
          issue_date: '2026-10-01',
          due_date: '2026-10-15',
          days_overdue: 66,
          currency_code: 'NOK',
          payment_reference: null,
          debtor_name: 'Regnskap & Betaling AS',
          debtor_orgnr: '915933149',
          debtor_address_line: null,
          debtor_postal_code: null,
          debtor_city: null,
          debtor_country: 'NO',
          original_amount: '1000.00',
          paid_amount: '0.00',
          remaining_principal: '1000.00',
          booked_fees: '0.10',
          booked_interest: '0.20',
          accrued_unbilled_interest: '0.00',
          statutory_interest_rate_percent: '12.50',
          total_claim_amount: '1000.30',
          has_inkassovarsel: true,
          inkassovarsel_sent_date: '2026-11-15',
          inkassovarsel_deadline: '2026-11-29',
          ready_for_inkasso: true,
          warnings: [],
          reminders: [],
        },
      ],
    };

    renderInkassoBundleIntoDom(
      bundle,
      summaryEl as unknown as HTMLElement,
      tbody as unknown as HTMLElement,
    );
    const row = tbody.children[0]!;
    expect(row.children[0]?.attributes.get('data-no-translate')).toBe('');
    expect(row.children[1]?.children[0]?.attributes.get('data-no-translate')).toBe('');
    expect(row.children[1]?.children[0]?.textContent).toBe('Regnskap & Betaling AS');
    expect(row.children[3]?.textContent).toContain('0,30');
  });

  it('strips Unicode bidi overrides, C1 controls, trailing dots, and long names in download filenames', () => {
    expect(sanitizeDownloadFilename('invoice\u202efdp.exe', 'fallback.pdf')).toBe(
      'invoice-fdp.exe',
    );
    expect(sanitizeDownloadFilename('report\u0085.pdf... ', 'fallback.pdf')).toBe('report-.pdf');
    expect(sanitizeDownloadFilename('a'.repeat(250), 'fallback.pdf')).toHaveLength(200);
  });

  it('checks positive and non-negative decimal strings without float conversion', () => {
    expect(isPositiveDecimal('0.01')).toBe(true);
    expect(isPositiveDecimal('0.0001')).toBe(true);
    expect(isPositiveDecimal('999999999999999999.01')).toBe(true);
    expect(isPositiveDecimal('0')).toBe(false);
    expect(isPositiveDecimal('0.00')).toBe(false);
    expect(isPositiveDecimal('-1.00')).toBe(false);
    expect(isPositiveDecimal('1e5')).toBe(false);
    expect(isPositiveDecimal(null)).toBe(false);

    expect(isNonNegativeDecimal('0')).toBe(true);
    expect(isNonNegativeDecimal('0.00')).toBe(true);
    expect(isNonNegativeDecimal('12.3456')).toBe(true);
    expect(isNonNegativeDecimal('-0.01')).toBe(false);
  });

  it('detects public portal credit notes in both Norwegian and English', () => {
    expect(isPublicCreditNote({ document_kind: 'faktura', document_subtitle: 'Kreditnota' })).toBe(
      true,
    );
    expect(isPublicCreditNote({ document_kind: 'faktura', document_subtitle: 'Credit note' })).toBe(
      true,
    );
    expect(isPublicCreditNote({ document_kind: 'faktura', document_subtitle: 'Faktura' })).toBe(
      false,
    );
    expect(isPublicCreditNote({ document_kind: 'faktura', document_subtitle: 'Invoice' })).toBe(
      false,
    );
    expect(isPublicCreditNote({ document_kind: 'tilbud', document_subtitle: 'Credit note' })).toBe(
      false,
    );
  });

  it('rejects empty unit_price, non-positive quantity, and negative price in parseMassInvoiceLines', () => {
    expect(
      parseMassInvoiceLines([
        { description: 'Kontingent', quantity: '1', unit_price: '', tax_code: '0' },
      ]).ok,
    ).toBe(false);
    expect(
      parseMassInvoiceLines([
        { description: 'Kontingent', quantity: '', unit_price: '500', tax_code: '0' },
      ]).ok,
    ).toBe(false);
    expect(
      parseMassInvoiceLines([
        { description: 'Kontingent', quantity: '0', unit_price: '500', tax_code: '0' },
      ]).ok,
    ).toBe(false);
    expect(
      parseMassInvoiceLines([
        { description: 'Kontingent', quantity: '-1', unit_price: '500', tax_code: '0' },
      ]).ok,
    ).toBe(false);
    expect(
      parseMassInvoiceLines([
        { description: 'Kontingent', quantity: '1', unit_price: '-50', tax_code: '0' },
      ]).ok,
    ).toBe(false);
    expect(
      parseMassInvoiceLines(
        [{ description: 'Vare', quantity: '0,125', unit_price: '12,345', tax_code: '' }],
        '0',
      ),
    ).toEqual({
      ok: true,
      lines: [
        { description: 'Vare', quantity: '0.125', unit_price: '12.345', tax_code: '0' },
      ],
    });
  });

  it('validates payment terms days without turning blank strings into 0', () => {
    expect(parsePaymentTermsDays('', 14)).toEqual({ ok: true, value: 14 });
    expect(parsePaymentTermsDays('   ', null)).toEqual({ ok: true, value: null });
    expect(parsePaymentTermsDays('0', 14)).toEqual({ ok: true, value: 0 });
    expect(parsePaymentTermsDays('365', 14)).toEqual({ ok: true, value: 365 });
    expect(parsePaymentTermsDays('-1', 14).ok).toBe(false);
    expect(parsePaymentTermsDays('14.5', 14).ok).toBe(false);
    expect(parsePaymentTermsDays('366', 14).ok).toBe(false);
  });

  it('resolves deep-link hashes to massefakturering workspace tabs', () => {
    expect(tabFromMassefaktureringHash('#purreplan')).toBe('purreplan');
    expect(tabFromMassefaktureringHash('#panel-purreplan')).toBe('purreplan');
    expect(tabFromMassefaktureringHash('#utsendelse')).toBe('utsendelse');
    expect(tabFromMassefaktureringHash('#grupper')).toBe('grupper');
    expect(tabFromMassefaktureringHash('#unknown')).toBeNull();
    expect(tabFromMassefaktureringHash('')).toBeNull();
  });

  it('formats auto-purring run outcomes accurately when skipped or email errors occur', () => {
    const base: RunAutoPurringResult = {
      company_id: 1,
      as_of_date: '2026-12-29',
      created_count: 0,
      created: [],
      skipped_document_ids: [10, 11],
    };
    const skippedOnly = formatRunAutoPurringResult(base);
    expect(skippedOnly.tone).toBe('error');
    expect(skippedOnly.message).toContain('2');

    const withEmailErr = formatRunAutoPurringResult({
      ...base,
      created_count: 1,
      skipped_document_ids: [],
      created: [
        {
          document_id: 10,
          document_number: '2026-0001',
          buyer_name: 'Kunde AS',
          reminder_id: 1,
          kind: 'purring',
          sequence_no: 1,
          fee_amount: '38.00',
          interest_amount: '0.00',
          total_amount: '1038.00',
          voucher_no: 'V1',
          email_sent: false,
          email_error: 'SMTP timeout',
        },
      ],
    });
    expect(withEmailErr.tone).toBe('error');
    expect(withEmailErr.message).toContain('1');
  });
});
