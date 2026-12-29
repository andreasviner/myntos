import { describe, expect, it } from 'vitest';
import type { InvoiceSuggestion } from '../api';
import { buildCashFlowBookingContext } from './booking_context';

function baseSuggestion(overrides: Partial<InvoiceSuggestion> = {}): InvoiceSuggestion {
  return {
    direction: 'ut',
    type_code: 'bilkostnad',
    type_label: 'Bilkostnader',
    type_source: 'ki',
    occurred_on: '2026-03-10',
    gross_amount: '1250.00',
    vat_amount: null,
    tax_code: '0',
    account_number: '7000',
    description: 'Drivstoff og bilvask',
    party_id: 42,
    counterparty_name: 'Circle K',
    counterparty_orgnr: null,
    invoice_number: null,
    currency_code: 'NOK',
    foreign_amount: null,
    exchange_rate: null,
    rate_quoted_on: null,
    filled: ['direction', 'type_code', 'occurred_on', 'gross_amount', 'tax_code', 'description'],
    sources: {
      direction: 'dokument',
      type_code: 'ki',
      tax_code: 'dokument',
      gross_amount: 'dokument',
      description: 'ki',
    },
    warnings: ['Trygg standard satt til kode 0.'],
    notes: [
      {
        code: 'bil_mva',
        severity: 'info',
        title: 'Personbil eller varebil?',
        body: 'Satt til kode 0 inntil du bekrefter biltype.',
        link_href: null,
        link_label: null,
      },
    ],
    ki_used: true,
    questions: [],
    reading_id: 'r-1',
    ki_level: 'thinking',
    ki_model: 'loynd-lite',
    ki_model_revision: 'RedHatAI/Qwen3.8-27B-INT4',
    documents_read: [],
    context_used: true,
    ...overrides,
  };
}

describe('buildCashFlowBookingContext', () => {
  it('returns undefined for a plain manual entry with no note or choices', () => {
    const result = buildCashFlowBookingContext({
      internalNote: '   ',
      userPromptText: '',
      lastSuggestion: null,
      answers: [],
      asked: [],
      skipped: new Set(),
      touched: new Set(['description', 'gross_amount']),
      byAnswer: new Set(),
      bypassedMissingBilag: false,
      directionConfirmed: false,
      finalValues: {
        direction: 'ut',
        type_code: 'kontorrekvisita',
        tax_code: '1',
        account_number: null,
        gross_amount: '500.00',
        occurred_on: '2026-03-10',
        description: 'Papir',
        party_id: null,
        vat_amount: null,
        is_composite: false,
      },
    });
    expect(result).toBeUndefined();
  });

  it('captures split human note, prompt, KI note, choices, skips, bypasses, and manual overrides', () => {
    const suggestion = baseSuggestion();
    const result = buildCashFlowBookingContext({
      internalNote: 'Varebil kl. 2 med grønne skilter',
      userPromptText: 'Kvittering fra bensinstasjon i Bergen',
      lastSuggestion: suggestion,
      answers: [
        {
          key: 'bil_mva',
          question: 'Personbil eller varebil kl. 2?',
          answer: 'Varebil kl. 2 (grønne skilter)',
          action: 'set_tax_1',
        },
      ],
      asked: [
        {
          key: 'bil_mva',
          text: 'Personbil eller varebil kl. 2?',
          field: 'tax_code',
          asked_by_model: false,
          options: [
            {
              label: 'Varebil kl. 2 (grønne skilter)',
              type_code: null,
              tax_code: '1',
              split: false,
              action: 'set_tax_1',
            },
          ],
        },
        {
          key: 'driftsmiddel',
          text: 'Er dette ett driftsmiddel?',
          field: 'type_code',
          asked_by_model: false,
          options: [],
        },
      ],
      skipped: new Set(['driftsmiddel']),
      touched: new Set(['tax_code', 'description']),
      byAnswer: new Set(),
      bypassedMissingBilag: true,
      directionConfirmed: false,
      finalValues: {
        direction: 'ut',
        type_code: 'bilkostnad',
        tax_code: '1',
        account_number: '7000',
        gross_amount: '1250.00',
        occurred_on: '2026-03-10',
        description: 'Diesel varebil Bergen',
        party_id: 42,
        vat_amount: null,
        is_composite: false,
      },
    });

    expect(result).toBeDefined();
    expect(result?.entry_source).toBe('ki_prefill');
    expect(result?.ki_level).toBe('thinking');
    expect(result?.ki_model).toBe('loynd-lite');
    expect(result?.ki_model_revision).toBe('RedHatAI/Qwen3.8-27B-INT4');
    expect(result?.human_note).toBe('Varebil kl. 2 med grønne skilter');
    expect(result?.user_prompt).toBe('Kvittering fra bensinstasjon i Bergen');
    expect(result?.ki_note).toContain('KI-forslag til beskrivelse: Drivstoff og bilvask');
    expect(result?.ki_note).toContain('[bil_mva]');
    expect(result?.choices?.map((c) => [c.key, c.kind])).toEqual([
      ['bil_mva', 'option'],
      ['driftsmiddel', 'skipped'],
      ['missing_bilag_bypass', 'bypass'],
    ]);
    expect(result?.was_manually_edited).toBe(true);
    expect(result?.ki_overrides).toEqual({
      tax_code: { proposed: '0', chosen: '1' },
      description: { proposed: 'Drivstoff og bilvask', chosen: 'Diesel varebil Bergen' },
    });
  });

  it('compares Norwegian-formatted amounts via exact BigInt øre without false overrides', () => {
    const suggestion = baseSuggestion({ gross_amount: '12500.00' });
    const result = buildCashFlowBookingContext({
      internalNote: '',
      userPromptText: '',
      lastSuggestion: suggestion,
      answers: [],
      asked: [],
      skipped: new Set(),
      touched: new Set(),
      byAnswer: new Set(),
      bypassedMissingBilag: false,
      directionConfirmed: false,
      finalValues: {
        direction: 'ut',
        type_code: 'bilkostnad',
        tax_code: '0',
        account_number: '7000',
        gross_amount: '12.500,00 kr',
        occurred_on: '2026-03-10',
        description: 'Drivstoff og bilvask',
        party_id: 42,
        vat_amount: null,
        is_composite: false,
      },
    });
    expect(result?.ki_overrides).toEqual({});
    expect(result?.was_manually_edited).toBe(false);
  });
});
