import { describe, expect, it } from 'vitest';

import type { DraftClarification, FakturaDraft, Party } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import {
  applyClarificationOptionToDraft,
  buildClarificationFollowUpPrompt,
  getChatActionClarifications,
  getDraftClarifications,
} from './clarifications';

const BASE_DRAFT: FakturaDraft = {
  party_id: null,
  party_match: null,
  buyer_name: 'Lindeman Technologies',
  buyer_orgnr: null,
  buyer_orgnr_source: null,
  buyer_register_suggestion: {
    orgnr: '938193045',
    name: 'LINDEMAN TECHNOLOGIES AS',
    organisation_form: 'AS',
    organisation_form_description: 'Aksjeselskap',
    address_line: 'Magnus den Godes gate 8',
    postal_code: '7030',
    city: 'TRONDHEIM',
    country: 'NO',
    bankrupt: false,
    under_liquidation: false,
  },
  buyer_address_line: null,
  buyer_postal_code: null,
  buyer_city: null,
  buyer_is_business: null,
  invoice_email: null,
  delivery_date: null,
  delivery_place: null,
  due_date: null,
  buyer_reference: null,
  order_reference: null,
  note: null,
  lines: [
    {
      description: 'Oppgradert KI',
      quantity: '1',
      unit_code: 'MON',
      unit_price: '1000.00',
      tax_code: '3',
    },
  ],
  warnings: [],
};

describe('getDraftClarifications and applyClarificationOptionToDraft', () => {
  it('synthesizes legacy buyer_register_confirm when clarifications array is absent', () => {
    const items = getDraftClarifications(BASE_DRAFT);
    expect(items).toHaveLength(1);
    expect(items[0]?.key).toBe('buyer_register_confirm');
    expect(items[0]?.options?.map((o) => o.id)).toEqual(['accept', 'dismiss']);
  });

  it('steps through multiple clarifications (buyer confirm + VAT code + gross-to-net)', () => {
    const clarifications: DraftClarification[] = [
      {
        key: 'buyer_candidates',
        kind: 'choice',
        question: 'Flere bedrifter heter Elektro AS. Hvilken er riktig?',
        blocking: true,
        options: [
          {
            id: 'orgnr:911111111',
            label: 'ELEKTRO AS',
            detail: 'org.nr. 911 111 111 · 0155 OSLO',
            style: 'primary',
            patch: {
              buyer_name: 'ELEKTRO AS',
              buyer_orgnr: '911111111',
              buyer_orgnr_source: 'enhetsregisteret',
              buyer_is_business: true,
              buyer_address_line: 'Storgata 1',
              buyer_postal_code: '0155',
              buyer_city: 'OSLO',
            },
          },
        ],
      },
      {
        key: 'vat_conflict',
        kind: 'choice',
        question: 'Hvilken mva-kode gjelder?',
        blocking: true,
        options: [
          {
            id: 'vat:5',
            label: '0 % fritatt salg (kode 5)',
            style: 'primary',
            patch: { tax_code: '5' },
          },
        ],
      },
      {
        key: 'price_incl_vat',
        kind: 'choice',
        question: 'Regne om til eks. mva?',
        blocking: true,
        options: [
          {
            id: 'gross_to_net',
            label: 'Ja, bruk 800,00 kr eks. mva',
            style: 'primary',
            patch: {
              lines: [
                {
                  description: 'Oppgradert KI',
                  quantity: '1',
                  unit_code: 'MON',
                  unit_price: '800.00',
                  tax_code: '5',
                },
              ],
            },
          },
        ],
      },
    ];

    const savedParty: Party = {
      id: 99,
      party_type: 'kunde',
      party_id: 'K-99',
      name: 'Elektro Oslo AS',
      orgnr: '911111111',
      address_line: 'Storgata 1',
      postal_code: '0155',
      city: 'OSLO',
      country: 'NO',
      invoice_language: null,
      balance_account_id: 1,
    };

    let current: FakturaDraft = {
      ...BASE_DRAFT,
      buyer_register_suggestion: null,
      clarifications,
    };
    const step1 = getDraftClarifications(current)[0]!;
    current = applyClarificationOptionToDraft(current, step1, step1.options![0]!, [savedParty]);
    // Reused saved customer with matching orgnr!
    expect(current.party_id).toBe(99);
    expect(getDraftClarifications(current).map((c) => c.key)).toEqual([
      'vat_conflict',
      'price_incl_vat',
    ]);

    const step2 = getDraftClarifications(current)[0]!;
    current = applyClarificationOptionToDraft(current, step2, step2.options![0]!, [savedParty]);
    expect(current.lines[0]?.tax_code).toBe('5');
    expect(getDraftClarifications(current).map((c) => c.key)).toEqual(['price_incl_vat']);

    const step3 = getDraftClarifications(current)[0]!;
    current = applyClarificationOptionToDraft(current, step3, step3.options![0]!, [savedParty]);
    expect(current.lines[0]?.unit_price).toBe('800.00');
    expect(getDraftClarifications(current)).toEqual([]);
  });

  it('applies all invoice metadata fields from ClarificationPatch', () => {
    const clarification: DraftClarification = {
      key: 'export_settings',
      kind: 'choice',
      question: 'Velg valuta og språk',
      blocking: true,
      options: [
        {
          id: 'eur_en',
          label: 'EUR på engelsk',
          style: 'primary',
          patch: {
            invoice_email: 'ap@acme.de',
            delivery_date: '2026-12-21',
            delivery_place: 'Berlin',
            due_date: '2027-01-04',
            buyer_reference: 'Hans Muller',
            order_reference: 'PO-991',
            currency_code: 'EUR',
            language: 'en',
            note: 'Export zero-rated',
          },
        },
      ],
    };
    const draft: FakturaDraft = {
      ...BASE_DRAFT,
      buyer_register_suggestion: null,
      clarifications: [clarification],
    };
    const updated = applyClarificationOptionToDraft(
      draft,
      clarification,
      clarification.options![0]!,
      [],
    );
    expect(updated.invoice_email).toBe('ap@acme.de');
    expect(updated.delivery_date).toBe('2026-12-21');
    expect(updated.delivery_place).toBe('Berlin');
    expect(updated.due_date).toBe('2027-01-04');
    expect(updated.buyer_reference).toBe('Hans Muller');
    expect(updated.order_reference).toBe('PO-991');
    expect(updated.currency_code).toBe('EUR');
    expect(updated.language).toBe('en');
    expect(updated.note).toBe('Export zero-rated');
    expect(updated.clarifications).toEqual([]);
  });

  it('preserves discount_percent and income_account_number when patch.lines replaces lines', () => {
    const clarification: DraftClarification = {
      key: 'price_incl_vat',
      kind: 'choice',
      question: 'Regne om til eks. mva?',
      blocking: true,
      options: [
        {
          id: 'gross_to_net',
          label: 'Ja',
          style: 'primary',
          patch: {
            lines: [
              {
                description: 'Rådgivning',
                quantity: '2',
                unit_code: 'HUR',
                unit_price: '800.00',
                tax_code: '3',
                discount_percent: '15',
                income_account_number: '3050',
              },
            ],
          },
        },
      ],
    };
    const updated = applyClarificationOptionToDraft(
      { ...BASE_DRAFT, buyer_register_suggestion: null, clarifications: [clarification] },
      clarification,
      clarification.options![0]!,
      [],
    );
    expect(updated.lines[0]?.discount_percent).toBe('15');
    expect(updated.lines[0]?.income_account_number).toBe('3050');
  });
});

describe('getChatActionClarifications and buildClarificationFollowUpPrompt', () => {
  it('parses generic clarifications from utkast_faktura chat action payloads', () => {
    const proposal: ChatActionProposal = {
      action_id: 12,
      action_type: 'utkast_faktura',
      title: 'Fakturautkast',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: '1000.00',
      warnings: [],
      payload: {
        buyer_name: 'Nordlys AS',
        clarifications: [
          {
            key: 'vat_conflict',
            kind: 'choice',
            question: 'Hvilken mva-kode gjelder?',
            blocking: true,
            options: [
              { id: 'vat:5', label: '0 % fritatt salg (kode 5)', style: 'primary' },
              { id: 'vat:3', label: '25 % alminnelig mva (kode 3)', style: 'secondary' },
            ],
          },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const items = getChatActionClarifications(proposal);
    expect(items).toHaveLength(1);
    expect(items[0]?.key).toBe('vat_conflict');
    expect(items[0]?.options?.map((o) => o.id)).toEqual(['vat:5', 'vat:3']);
  });

  it('merges free-text clarification replies cleanly with original prompt', () => {
    const missingBuyer: DraftClarification = {
      key: 'missing_buyer',
      kind: 'input',
      question: 'Hvem skal fakturaen sendes til?',
      allow_free_text: true,
    };
    expect(
      buildClarificationFollowUpPrompt(
        'Send faktura på 1 500 kr for rådgivning',
        missingBuyer,
        'Lindeman Technologies AS',
      ),
    ).toBe('Send faktura på 1 500 kr for rådgivning\nKjøper: Lindeman Technologies AS');
  });
});
