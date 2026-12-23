import { describe, expect, it, vi } from 'vitest';

import type { Faktura } from '../api';
import { copyPrevious } from './draft';
import type { FakturaContext } from './state';

describe('copyPrevious', () => {
  it('preserves income_account_number on every copied line', () => {
    const added: unknown[] = [];
    const previousDoc = {
      id: 42,
      party_id: 7,
      buyer_orgnr: '910000012',
      document_type: 'faktura',
      document_number: '1001',
      status: 'utstedt',
      buyer_name: 'Kunde AS',
      buyer_reference: 'REF-9',
      lines: [
        {
          description: 'Rådgivning utland',
          quantity: '2',
          unit_price: '1500.00',
          tax_code: '3',
          unit_code: 'HUR',
          discount_percent: '10.00',
          income_account_number: '3050',
        },
        {
          description: 'Standard tjeneste',
          quantity: '1',
          unit_price: '500.00',
          tax_code: '3',
          unit_code: 'EA',
          discount_percent: null,
          income_account_number: null,
        },
      ],
    } as unknown as Faktura;

    const form = {
      elements: {
        namedItem: () => ({ value: '' }),
      },
      querySelector: () => ({ value: '' }),
    };
    const ctx = {
      dom: {
        form,
        partySelect: { value: '7' },
        linesBox: { replaceChildren: vi.fn() },
        formStatus: { textContent: '', dataset: {} as Record<string, string>, hidden: false },
      },
      state: {
        mayWrite: true,
        documents: [previousDoc],
        editingId: null,
        buyerDraft: { buyer_orgnr: '910000012' },
      },
      actions: {
        addLine: (line: unknown) => added.push(line),
        recalculate: vi.fn(),
      },
    } as unknown as FakturaContext;

    copyPrevious(ctx);

    expect(added).toEqual([
      {
        description: 'Rådgivning utland',
        quantity: '2',
        unit_price: '1500.00',
        tax_code: '3',
        unit_code: 'HUR',
        discount_percent: '10.00',
        income_account_number: '3050',
      },
      {
        description: 'Standard tjeneste',
        quantity: '1',
        unit_price: '500.00',
        tax_code: '3',
        unit_code: 'EA',
        discount_percent: null,
        income_account_number: null,
      },
    ]);
  });
});
