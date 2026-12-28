import { describe, expect, it } from 'vitest';
import type { FakturaDraft, FakturaPayload } from '../api';
import { buildFakturaBookingContext } from './booking_context';

function sampleProposal(): FakturaDraft {
  return {
    party_id: null,
    party_match: null,
    buyer_name: 'Lindeman Technologies AS',
    buyer_orgnr: '938193045',
    buyer_orgnr_source: 'enhetsregisteret',
    buyer_register_suggestion: null,
    buyer_address_line: 'Gate 1',
    buyer_postal_code: '0150',
    buyer_city: 'Oslo',
    buyer_is_business: true,
    invoice_email: null,
    delivery_date: '2026-03-10',
    delivery_place: 'Oslo',
    due_date: '2026-03-24',
    buyer_reference: 'Ola',
    order_reference: null,
    note: null,
    lines: [
      {
        description: 'Rådgivning',
        quantity: '10',
        unit_code: 'HUR',
        unit_price: '1500.00',
        tax_code: '3',
      },
    ],
    warnings: ['Kjøperens org.nr. er hentet fra Enhetsregisteret.'],
    clarifications: [],
    ki_level: 'medium',
    ki_model: 'DeepSeek-V4.1-Flash-1017',
    ki_model_revision: null,
  };
}

describe('buildFakturaBookingContext', () => {
  it('returns undefined for a plain manual draft without internal note', () => {
    const body: FakturaPayload = {
      buyer_name: 'Test AS',
      lines: [{ description: 'Konsulent', quantity: '1', unit_price: '1000', tax_code: '3' }],
    };
    expect(
      buildFakturaBookingContext({
        internalNote: '',
        userPromptText: '',
        lastProposal: null,
        choices: [],
        finalBody: body,
      }),
    ).toBeUndefined();
  });

  it('keeps human_note, user_prompt, ki_note, choices, and overrides distinct', () => {
    const proposal = sampleProposal();
    const finalBody: FakturaPayload = {
      buyer_name: 'Lindeman Technologies AS',
      buyer_orgnr: '938193045',
      buyer_is_business: true,
      delivery_date: '2026-03-10',
      delivery_place: 'Bergen',
      due_date: '2026-03-24',
      buyer_reference: 'Ola',
      note: 'Avtalt prosjektarbeid',
      internal_note: 'Fritatt etter avtale om eksport',
      lines: [
        {
          description: 'Rådgivning',
          quantity: '10',
          unit_code: 'HUR',
          unit_price: '1500.00',
          tax_code: '52',
        },
      ],
    };

    const result = buildFakturaBookingContext({
      internalNote: 'Fritatt etter avtale om eksport',
      userPromptText: 'Send faktura til Lindeman Technologies 10 timer',
      lastProposal: proposal,
      choices: [
        {
          key: 'vat_conflict',
          question: 'Hvorfor 0 % MVA?',
          answer: 'Eksport (kode 52)',
          action: 'export_52',
          kind: 'option',
        },
      ],
      finalBody,
    });

    expect(result).toBeDefined();
    expect(result?.entry_source).toBe('faktura_ai');
    expect(result?.ki_level).toBe('medium');
    expect(result?.ki_model).toBe('DeepSeek-V4.1-Flash-1017');
    expect(result?.ki_model_revision).toBeNull();
    expect(result?.human_note).toBe('Fritatt etter avtale om eksport');
    expect(result?.user_prompt).toBe('Send faktura til Lindeman Technologies 10 timer');
    expect(result?.ki_note).toBe('Kjøperens org.nr. er hentet fra Enhetsregisteret.');
    expect(result?.was_manually_edited).toBe(true);
    expect(result?.ki_overrides).toEqual({
      delivery_place: { proposed: 'Oslo', chosen: 'Bergen' },
      line_tax_codes: { proposed: '3', chosen: '52' },
    });
  });
});
