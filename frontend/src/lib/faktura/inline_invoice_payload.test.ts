import { describe, expect, it } from 'vitest';

import type { Company, FakturaCatalogue, FakturaDraft, Party, RegisteredUnit } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import {
  buildFakturaPayloadFromDraft,
  canSaveInlineDraft,
  extractBuyerSuggestionFromAction,
} from './inline_invoice_payload';

const BASE_COMPANY: Company = {
  id: 1,
  name: 'Dialga AS',
  orgnr: '938386730',
  organisation_form: 'AS',
  address_line: 'Storgata 1',
  postal_code: '0155',
  city: 'Oslo',
  country: 'NO',
  vat_registered: true,
  vat_registered_from: '2026-01-01',
  vat_period: 'bimonedlig',
  registered_in_foretaksregisteret: true,
  bank_account: '42143341180',
  bank_accounts: [
    {
      id: 11,
      ledger_account_number: '1920',
      bank_account: '42143341180',
      iban: null,
      bic: null,
      name: 'Hoved konto',
      currency_code: 'NOK',
      kind: 'driftskonto',
      is_primary: true,
      ocr_enabled: true,
      ocr_agreement_id: '1234',
      ocr_kid_length: 9,
    },
  ],
  has_logo: false,
  logo_layout: 'top_left',
  is_test: false,
  ki_enabled: true,
  role: 'eier',
  permissions: ['ledger:read', 'ledger:write', 'organization:manage'],
} as unknown as Company;

const BASE_CATALOGUE: FakturaCatalogue = {
  tax_options: [],
  units: [
    { code: 'EA', label: 'stk' },
    { code: 'MON', label: 'måned' },
  ],
  default_unit: 'EA',
  default_payment_term_days: 14,
  e_invoice_mandatory_from: '2027-01-01',
  ai_available: true,
  ai_max_chars: 4000,
};

const BASE_DRAFT: FakturaDraft = {
  party_id: null,
  party_match: null,
  buyer_name: 'Lindeman Technologies AS',
  buyer_orgnr: '938193045',
  buyer_orgnr_source: 'enhetsregisteret',
  buyer_register_suggestion: null,
  buyer_address_line: null,
  buyer_postal_code: null,
  buyer_city: null,
  buyer_is_business: true,
  invoice_email: null,
  delivery_date: null,
  delivery_place: null,
  due_date: null,
  buyer_reference: 'Andreas Lindeman',
  order_reference: null,
  note: 'KI på pro nivå i en månede',
  currency_code: 'NOK',
  language: 'nb',
  edit_draft_id: null,
  lines: [
    {
      description: '1 månede oppgradert KI',
      quantity: '1',
      unit_code: 'MON',
      unit_price: '10.00',
      tax_code: '3',
    },
  ],
  warnings: [],
  ki_level: 'free',
};

describe('canSaveInlineDraft', () => {
  it('returns true when buyer and at least one line exist', () => {
    expect(canSaveInlineDraft(BASE_DRAFT)).toBe(true);
  });

  it('returns false when buyer is missing or lines are empty', () => {
    expect(canSaveInlineDraft({ ...BASE_DRAFT, buyer_name: '   ' })).toBe(false);
    expect(canSaveInlineDraft({ ...BASE_DRAFT, lines: [] })).toBe(false);
  });

  it('returns true when party_id is present even if buyer_name is null', () => {
    expect(canSaveInlineDraft({ ...BASE_DRAFT, party_id: 5, buyer_name: null })).toBe(true);
  });
});

describe('buildFakturaPayloadFromDraft', () => {
  it('hydrates Enhetsregisteret address, company defaults, primary bank, and OCR KID', () => {
    const unit = {
      orgnr: '938193045',
      name: 'LINDEMAN TECHNOLOGIES AS',
      organisation_form: 'AS',
      organisation_form_description: 'Aksjeselskap',
      address_line: 'Magnus den Godes gate 8',
      postal_code: '7030',
      city: 'TRONDHEIM',
      country: 'NO',
      registered_in_vat_register: true,
      registered_in_foretaksregisteret: true,
      bankrupt: false,
      under_liquidation: false,
      under_forced_liquidation: false,
      deleted_on: null,
    } as unknown as RegisteredUnit;

    const payload = buildFakturaPayloadFromDraft(BASE_DRAFT, {
      company: BASE_COMPANY,
      catalogue: BASE_CATALOGUE,
      parties: [],
      registeredUnit: unit,
      today: '2026-12-21',
    });

    expect(payload.party_id).toBeNull();
    expect(payload.buyer_name).toBe('Lindeman Technologies AS');
    expect(payload.buyer_orgnr).toBe('938193045');
    expect(payload.buyer_address_line).toBe('Magnus den Godes gate 8');
    expect(payload.buyer_postal_code).toBe('7030');
    expect(payload.buyer_city).toBe('TRONDHEIM');
    expect(payload.delivery_date).toBe('2026-12-21');
    expect(payload.due_date).toBe('2027-01-04');
    expect(payload.delivery_place).toBe('Oslo');
    expect(payload.buyer_reference).toBe('Andreas Lindeman');
    expect(payload.note).toBe('KI på pro nivå i en månede');
    expect(payload.payment_reference_auto).toBe(true);
    expect(payload.bank_account_id).toBe(11);
    expect(payload.lines).toEqual([
      {
        description: '1 månede oppgradert KI',
        quantity: '1',
        unit_code: 'MON',
        unit_price: '10.00',
        tax_code: '3',
        discount_percent: '0',
      },
    ]);
  });

  it('binds matched party_id directly and forces non-VAT tax code when seller is unregistered', () => {
    const party: Party = {
      id: 42,
      party_type: 'kunde',
      party_id: 'K-42',
      name: 'Lindeman Technologies AS',
      orgnr: '938193045',
      address_line: 'Magnus den Godes gate 8',
      postal_code: '7030',
      city: 'TRONDHEIM',
      country: 'NO',
      invoice_language: null,
      balance_account_id: 1,
    };

    const payload = buildFakturaPayloadFromDraft(
      { ...BASE_DRAFT, party_id: 42 },
      {
        company: { ...BASE_COMPANY, vat_registered: false },
        catalogue: BASE_CATALOGUE,
        parties: [party],
        today: '2026-12-21',
      },
    );

    expect(payload.party_id).toBe(42);
    expect(payload.buyer_is_business).toBe(true);
    expect(payload.buyer_name).toBeUndefined();
    expect(payload.lines?.[0]?.tax_code).toBe('0');
  });

  it('sends empty strings for cleared note/reference fields when editing an existing draft', () => {
    const createPayload = buildFakturaPayloadFromDraft(
      { ...BASE_DRAFT, buyer_reference: null, order_reference: null, note: null },
      { company: BASE_COMPANY, catalogue: BASE_CATALOGUE, parties: [], today: '2026-12-21' },
    );
    expect(createPayload.note).toBeNull();
    expect(createPayload.buyer_reference).toBeNull();
    expect(createPayload.order_reference).toBeNull();

    const editPayload = buildFakturaPayloadFromDraft(
      {
        ...BASE_DRAFT,
        edit_draft_id: 99,
        buyer_reference: null,
        order_reference: null,
        note: null,
      },
      { company: BASE_COMPANY, catalogue: BASE_CATALOGUE, parties: [], today: '2026-12-21' },
    );
    expect(editPayload.note).toBe('');
    expect(editPayload.buyer_reference).toBe('');
    expect(editPayload.order_reference).toBe('');
  });

  it('preserves line income_account_number, discount_percent, and document discounts when editing an existing draft', () => {
    const existingDraft = {
      id: 99,
      document_discount_percent: '10',
      document_discount_amount: '0.00',
      lines: [
        {
          line_no: 1,
          description: '1 månede oppgradert KI',
          quantity: '1',
          unit_code: 'MON',
          unit_price: '10.00',
          discount_percent: '15',
          tax_code: '3',
          tax_rate_percent: '25',
          income_account_number: '3050',
          net_amount: '8.50',
          vat_amount: '2.13',
        },
        {
          line_no: 2,
          description: 'Mva-fritt kurs',
          quantity: '1',
          unit_code: 'EA',
          unit_price: '500.00',
          discount_percent: '5',
          tax_code: '6',
          tax_rate_percent: '0',
          income_account_number: '3200',
          net_amount: '475.00',
          vat_amount: '0.00',
        },
      ],
    } as unknown as import('../api').Faktura;

    const editPayload = buildFakturaPayloadFromDraft(
      {
        ...BASE_DRAFT,
        edit_draft_id: 99,
        lines: [
          {
            description: '1 månede oppgradert KI',
            quantity: '2',
            unit_code: 'MON',
            unit_price: '20.00',
            tax_code: '3',
          },
          {
            description: 'Mva-fritt kurs',
            quantity: '1',
            unit_code: 'EA',
            unit_price: '600.00',
            tax_code: '6',
          },
        ],
      },
      {
        company: BASE_COMPANY,
        catalogue: BASE_CATALOGUE,
        parties: [],
        existingDraft,
        today: '2026-12-21',
      },
    );

    expect(editPayload.lines?.[0]?.discount_percent).toBe('15');
    expect(editPayload.lines?.[0]?.income_account_number).toBe('3050');
    expect(editPayload.lines?.[1]?.discount_percent).toBe('5');
    expect(editPayload.lines?.[1]?.income_account_number).toBe('3200');
    expect(editPayload.document_discount_percent).toBe('10');
    expect(editPayload.document_discount_amount).toBe('0.00');
  });

  it('avoids conflicting percent and fixed document discounts when AI switches discount mode', () => {
    const existingDraft = {
      id: 99,
      document_discount_percent: '0.00',
      document_discount_amount: '250.00',
      lines: [
        {
          line_no: 1,
          description: '1 månede oppgradert KI',
          quantity: '1',
          unit_code: 'MON',
          unit_price: '1000.00',
          discount_percent: '0',
          tax_code: '3',
          tax_rate_percent: '25',
          income_account_number: '3100',
          net_amount: '1000.00',
          vat_amount: '250.00',
        },
      ],
    } as unknown as import('../api').Faktura;

    const switchedToPercent = buildFakturaPayloadFromDraft(
      {
        ...BASE_DRAFT,
        edit_draft_id: 99,
        document_discount_percent: '12',
        lines: [
          {
            description: '1 månede oppgradert KI',
            quantity: '1',
            unit_code: 'MON',
            unit_price: '1000.00',
            tax_code: '3',
            income_account_number: '3120',
          },
        ],
      },
      {
        company: BASE_COMPANY,
        catalogue: BASE_CATALOGUE,
        parties: [],
        existingDraft,
        today: '2026-12-21',
      },
    );

    expect(switchedToPercent.document_discount_percent).toBe('12');
    expect(switchedToPercent.document_discount_amount).toBe('0');
    expect(switchedToPercent.lines?.[0]?.income_account_number).toBe('3120');
  });

  it('disables automatic KID for foreign saved customers even when currency is NOK', () => {
    const foreignParty: Party = {
      id: 77,
      party_type: 'kunde',
      party_id: 'K-77',
      name: 'Svensk Kund AB',
      orgnr: null,
      address_line: 'Kungsgatan 1',
      postal_code: '11143',
      city: 'Stockholm',
      country: 'SE',
      invoice_language: 'en',
      balance_account_id: 1,
    };
    const payload = buildFakturaPayloadFromDraft(
      { ...BASE_DRAFT, party_id: 77, currency_code: 'NOK' },
      { company: BASE_COMPANY, catalogue: BASE_CATALOGUE, parties: [foreignParty], today: '2026-12-21' },
    );
    expect(payload.payment_reference_auto).toBe(false);
  });

  it('maps tax_code 6 on unregistered businesses to tax_code 0 + account 3200, and keeps private sellers on 0', () => {
    const exemptDraft: FakturaDraft = {
      ...BASE_DRAFT,
      lines: [
        {
          description: 'Undervisning',
          quantity: '1',
          unit_code: 'HUR',
          unit_price: '800.00',
          tax_code: '6',
        },
      ],
    };
    const unregBusinessPayload = buildFakturaPayloadFromDraft(exemptDraft, {
      company: { ...BASE_COMPANY, vat_registered: false, orgnr: '938386730' },
      catalogue: BASE_CATALOGUE,
      parties: [],
      today: '2026-12-21',
    });
    expect(unregBusinessPayload.lines?.[0]?.tax_code).toBe('0');
    expect(unregBusinessPayload.lines?.[0]?.income_account_number).toBe('3200');

    const unregPrivatePayload = buildFakturaPayloadFromDraft(exemptDraft, {
      company: { ...BASE_COMPANY, vat_registered: false, orgnr: null },
      catalogue: BASE_CATALOGUE,
      parties: [],
      today: '2026-12-21',
    });
    expect(unregPrivatePayload.lines?.[0]?.tax_code).toBe('0');
    expect(unregPrivatePayload.lines?.[0]?.income_account_number).toBeUndefined();
  });
});

describe('extractBuyerSuggestionFromAction', () => {
  it('extracts a valid Enhetsregisteret suggestion from a chat action payload', () => {
    const proposal: ChatActionProposal = {
      action_id: 7,
      action_type: 'utkast_faktura',
      title: 'Fakturautkast',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: '12.50',
      warnings: [],
      payload: {
        buyer_name: 'Lindeman Technologies',
        buyer_register_suggestion: {
          orgnr: '938193045',
          name: 'LINDEMAN TECHNOLOGIES AS',
          address_line: 'Magnus den Godes gate 8',
          postal_code: '7030',
          city: 'TRONDHEIM',
          country: 'NO',
          bankrupt: false,
          under_liquidation: false,
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const suggestion = extractBuyerSuggestionFromAction(proposal);
    expect(suggestion).toEqual({
      orgnr: '938193045',
      name: 'LINDEMAN TECHNOLOGIES AS',
      organisation_form: null,
      organisation_form_description: null,
      address_line: 'Magnus den Godes gate 8',
      postal_code: '7030',
      city: 'TRONDHEIM',
      country: 'NO',
      bankrupt: false,
      under_liquidation: false,
    });
  });

  it('returns null when suggestion is absent or malformed', () => {
    const proposal: ChatActionProposal = {
      action_id: 8,
      action_type: 'utkast_faktura',
      title: 'Fakturautkast',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: null,
      warnings: [],
      payload: { buyer_register_suggestion: { orgnr: 123 } },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    expect(extractBuyerSuggestionFromAction(proposal)).toBeNull();
  });
});
