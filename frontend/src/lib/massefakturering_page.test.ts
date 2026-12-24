import { describe, expect, it } from 'vitest';

import {
  describeMassGroupBuyerStatus,
  formatMassInvoiceResultMessage,
  formatMemberClassificationSuffix,
  parseMassBuyerTypeSelect,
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
