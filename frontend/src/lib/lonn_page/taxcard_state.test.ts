import { describe, expect, it } from 'vitest';

import {
  defaultTaxCardYear,
  resolveTaxCardForYear,
  storedTaxCardYears,
  type EmployeeWithTaxCards,
} from './taxcard_state';

function makeEmployee(overrides: Partial<EmployeeWithTaxCards> = {}): EmployeeWithTaxCards {
  return {
    skattekort_type: 'frikort',
    skattekort_year: 2026,
    skattekort_tabell: null,
    skattekort_prosent: null,
    skattekort_frikort_belop: '100000.00',
    skattekort_frikort_brukt: '95000.00',
    tax_cards: [
      {
        year: 2026,
        skattekort_type: 'frikort',
        skattekort_tabell: null,
        skattekort_prosent: null,
        skattekort_frikort_belop: '100000.00',
        skattekort_frikort_brukt: '95000.00',
        skattekort_fetched_at: null,
        skattekort_source: 'manuell',
      },
    ],
    ...overrides,
  };
}

describe('per-year tax card form state resolution', () => {
  it('loads the stored 2026 card and resets fields cleanly (including frikort_brukt = 0.00) when switching to 2027 without a card', () => {
    const emp = makeEmployee();

    const card2026 = resolveTaxCardForYear(emp, 2026);
    expect(card2026.hasStoredCardForYear).toBe(true);
    expect(card2026.skattekort_type).toBe('frikort');
    expect(card2026.frikort_belop).toBe('100000.00');
    expect(card2026.frikort_brukt).toBe('95000.00');

    const card2027 = resolveTaxCardForYear(emp, 2027);
    expect(card2027.hasStoredCardForYear).toBe(false);
    expect(card2027.skattekort_type).toBe('tabellkort');
    expect(card2027.tabellnummer).toBe('8000');
    expect(card2027.prosent).toBe('');
    expect(card2027.frikort_belop).toBe('');
    expect(card2027.frikort_brukt).toBe('0.00');
    expect(card2027.storedYears).toEqual([2026]);
  });

  it('reloads the stored 2026 card when switching back from a saved 2027 card', () => {
    const emp = makeEmployee({
      skattekort_type: 'prosentkort',
      skattekort_year: 2027,
      skattekort_prosent: '32.00',
      skattekort_frikort_belop: null,
      skattekort_frikort_brukt: '0.00',
      tax_cards: [
        {
          year: 2026,
          skattekort_type: 'frikort',
          skattekort_tabell: null,
          skattekort_prosent: null,
          skattekort_frikort_belop: '100000.00',
          skattekort_frikort_brukt: '95000.00',
          skattekort_fetched_at: null,
          skattekort_source: 'manuell',
        },
        {
          year: 2027,
          skattekort_type: 'prosentkort',
          skattekort_tabell: null,
          skattekort_prosent: '32.00',
          skattekort_frikort_belop: null,
          skattekort_frikort_brukt: '0.00',
          skattekort_fetched_at: null,
          skattekort_source: 'manuell',
        },
      ],
    });

    expect(storedTaxCardYears(emp)).toEqual([2026, 2027]);

    const card2027 = resolveTaxCardForYear(emp, 2027);
    expect(card2027.hasStoredCardForYear).toBe(true);
    expect(card2027.skattekort_type).toBe('prosentkort');
    expect(card2027.prosent).toBe('32.00');
    expect(card2027.frikort_brukt).toBe('0.00');

    const card2026 = resolveTaxCardForYear(emp, 2026);
    expect(card2026.hasStoredCardForYear).toBe(true);
    expect(card2026.skattekort_type).toBe('frikort');
    expect(card2026.frikort_belop).toBe('100000.00');
    expect(card2026.frikort_brukt).toBe('95000.00');
  });

  it('prefers the active payroll year when opening the form, falling back to current or stored year', () => {
    const emp = makeEmployee();
    expect(defaultTaxCardYear(emp, 2027, 2026)).toBe(2027);
    expect(defaultTaxCardYear(emp, null, 2026)).toBe(2026);
    expect(defaultTaxCardYear(emp, null, 2027)).toBe(2026);
  });
});
