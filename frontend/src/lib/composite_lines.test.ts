import { describe, expect, it } from 'vitest';
import type { CompanyCatalogue, SuggestedCompositeLine } from './api';
import {
  hasSuggestedCompositeLines,
  summarizeCompositeLines,
  toCompositeLineValues,
} from './composite_lines';

const CATALOGUE: Pick<CompanyCatalogue, 'types' | 'tax_codes'> = {
  types: [
    {
      code: 'mva_innforsel',
      label: 'Mva betalt ved innførsel (tollpass)',
      direction: 'ut',
      account_number: '2710',
      default_tax_code: '14',
      note: '',
      reverses: null,
      books_as: 'ut',
    },
    {
      code: 'frakt',
      label: 'Frakt og porto',
      direction: 'ut',
      account_number: '6100',
      default_tax_code: '1',
      note: '',
      reverses: null,
      books_as: 'ut',
    },
    {
      code: 'salg_varer',
      label: 'Salg av varer',
      direction: 'inn',
      account_number: '3000',
      default_tax_code: '3',
      note: '',
      reverses: null,
      books_as: 'inn',
    },
  ],
  tax_codes: [
    { code: '0', description: 'Ingen merverdiavgiftsbehandling', rate_percent: '0', kind: null },
    { code: '1', description: 'Inngående mva, høy sats (25 %)', rate_percent: '25', kind: 'inngaaende' },
    { code: '14', description: 'Mva betalt ved innførsel, høy sats (25 %)', rate_percent: '25', kind: 'inngaaende' },
    { code: '3', description: 'Utgående mva, høy sats (25 %)', rate_percent: '25', kind: 'utgaaende' },
  ],
};

describe('hasSuggestedCompositeLines', () => {
  it('returns true only when 2+ suggested lines are present', () => {
    expect(hasSuggestedCompositeLines(null)).toBe(false);
    expect(hasSuggestedCompositeLines({ suggested_lines: [] })).toBe(false);
    expect(
      hasSuggestedCompositeLines({
        suggested_lines: [{ type_code: 'frakt', gross_amount: '280.00' }],
      }),
    ).toBe(false);
    expect(
      hasSuggestedCompositeLines({
        suggested_lines: [
          { type_code: 'mva_innforsel', gross_amount: '844.00', tax_code: null },
          { type_code: 'frakt', gross_amount: '280.00', tax_code: '1' },
        ],
      }),
    ).toBe(true);
  });
});

describe('toCompositeLineValues', () => {
  it('fills omitted tax_code from the category default_tax_code (e.g. code 14 for mva_innforsel)', () => {
    const input: SuggestedCompositeLine[] = [
      {
        type_code: 'mva_innforsel',
        gross_amount: '844.00',
        tax_code: null,
        description: 'Utlagt innførselsmva',
      },
      {
        type_code: 'frakt',
        gross_amount: '280.00',
        tax_code: '1',
        description: 'Fortollingsgebyr',
        account_number: '6100',
      },
    ];
    const mapped = toCompositeLineValues(input, CATALOGUE);
    expect(mapped).toEqual([
      {
        type_code: 'mva_innforsel',
        gross_amount: '844.00',
        tax_code: '14',
        account_number: null,
        description: 'Utlagt innførselsmva',
      },
      {
        type_code: 'frakt',
        gross_amount: '280.00',
        tax_code: '1',
        account_number: '6100',
        description: 'Fortollingsgebyr',
      },
    ]);
  });
});

describe('summarizeCompositeLines', () => {
  it('computes net bank movement and exact per-line VAT summaries for customs + freight', () => {
    const lines = toCompositeLineValues(
      [
        { type_code: 'mva_innforsel', gross_amount: '844.00', tax_code: null },
        { type_code: 'frakt', gross_amount: '280.00', tax_code: '1', description: 'Fortolling' },
      ],
      CATALOGUE,
    );
    const summary = summarizeCompositeLines(lines, CATALOGUE, 'Posten Bring AS');
    expect(summary.allComplete).toBe(true);
    expect(summary.netDirection).toBe('ut');
    expect(summary.netAmount).toBe('1124.00');
    expect(summary.lines).toHaveLength(2);
    expect(summary.lines[0]!.vatSummary.replace(/\u00a0/g, ' ')).toBe('100 % mva (kode 14) · 844,00 kr');
    expect(summary.lines[1]!.vatSummary.replace(/\u00a0/g, ' ')).toBe('25 % · 56,00 kr');
    expect(summary.lines[1]!.description).toBe('Fortolling');
  });

  it('nets mixed inn/ut settlement lines accurately', () => {
    const summary = summarizeCompositeLines(
      [
        { type_code: 'salg_varer', gross_amount: '12500.00', tax_code: '3' },
        { type_code: 'frakt', gross_amount: '600.00', tax_code: '1' },
      ],
      CATALOGUE,
    );
    expect(summary.allComplete).toBe(true);
    expect(summary.netDirection).toBe('inn');
    expect(summary.netAmount).toBe('11900.00');
  });

  it('marks incomplete when lines net to zero or a category is missing', () => {
    const zeroNet = summarizeCompositeLines(
      [
        { type_code: 'salg_varer', gross_amount: '500.00', tax_code: '3' },
        { type_code: 'frakt', gross_amount: '500.00', tax_code: '1' },
      ],
      CATALOGUE,
    );
    expect(zeroNet.allComplete).toBe(false);
    expect(zeroNet.netDirection).toBeNull();
  });
});
