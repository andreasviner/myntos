import { describe, expect, it } from 'vitest';
import type { InvoiceSuggestion } from './api';
import { normalizeSuggestionNotes } from './mottak_ai_panel';

function baseSuggestion(overrides: Partial<InvoiceSuggestion> = {}): InvoiceSuggestion {
  return {
    direction: 'ut',
    type_code: 'varekjop',
    type_label: 'Varekjøp',
    type_source: 'ki',
    tax_code: '0',
    occurred_on: '2026-11-11',
    gross_amount: '1740.94',
    vat_amount: null,
    description: 'Ordre 36027672501041854, 3 stk digitale servoer',
    party_id: null,
    counterparty_name: 'Alibaba',
    counterparty_orgnr: null,
    invoice_number: '36027672501041854',
    currency_code: 'USD',
    foreign_amount: '182.50',
    exchange_rate: '9.5394',
    rate_quoted_on: '2026-11-11',
    filled: ['type_code', 'tax_code', 'gross_amount'],
    sources: { type_code: 'ki', tax_code: 'dokument', gross_amount: 'beregnet' },
    warnings: [],
    ki_used: true,
    ki_level: 'thinking',
    questions: [],
    reading_id: null,
    documents_read: [],
    context_used: true,
    ...overrides,
  };
}

describe('normalizeSuggestionNotes', () => {
  it('returns backend structured notes directly when present', () => {
    const suggestion = baseSuggestion({
      notes: [
        {
          code: 'voec_vat',
          severity: 'warn',
          title: 'VOEC-mva (25 %) gir ikke fradrag',
          body: 'Mva-koden er satt til 0.',
          link_href: '/voec-og-importmva/',
          link_label: 'Les om VOEC og import-mva',
        },
      ],
    });
    const notes = normalizeSuggestionNotes(suggestion);
    expect(notes).toHaveLength(1);
    expect(notes[0]?.link_href).toBe('/voec-og-importmva/');
    expect(notes[0]?.severity).toBe('warn');
  });

  it('upgrades legacy cached VOEC + Norges Bank warnings into concise structured notes with guide link', () => {
    const suggestion = baseSuggestion({
      warnings: [
        'Bilaget er i USD og viser en avgiftslinje («Sales tax») som tilsvarer 25 %. Dette tyder på VOEC-mva for forbrukere.',
        'Bilaget er i USD. Vi har regnet om 182,50 USD med Norges Banks kurs 11.11.2026 (9,5394) til 1 740,94 kr.',
      ],
    });
    const notes = normalizeSuggestionNotes(suggestion);
    expect(notes).toHaveLength(2);
    expect(notes[0]?.code).toBe('voec_vat');
    expect(notes[0]?.link_href).toBe('/voec-og-importmva/');
    expect(notes[1]?.code).toBe('foreign_currency_converted');
    expect(notes[1]?.body).toContain('182,50 USD');
  });

  it('surfaces bilag_required as a danger note', () => {
    const suggestion = baseSuggestion({
      bilag_required: true,
      bilag_warning: 'Dokumentet mangler varebeskrivelse (§ 5-1-1).',
      warnings: ['Dokumentet mangler varebeskrivelse (§ 5-1-1).'],
    });
    const notes = normalizeSuggestionNotes(suggestion);
    expect(notes).toHaveLength(1);
    expect(notes[0]?.severity).toBe('danger');
    expect(notes[0]?.body).toContain('§ 5-1-1');
  });
});
