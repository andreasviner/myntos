/**
 * Per-year tax card resolution for the `/lonn/` manual tax card form.
 *
 * Ensures switching the income year in the form always loads the stored card
 * for that exact year (even when a newer year's card already exists) and resets
 * fields cleanly (including `frikort_brukt = '0.00'`) when switching to a year
 * that has no stored tax card yet.
 */

import type { Employee } from '../api';

export type EmployeeWithTaxCards = Pick<
  Employee,
  | 'skattekort_type'
  | 'skattekort_year'
  | 'skattekort_tabell'
  | 'skattekort_prosent'
  | 'skattekort_frikort_belop'
  | 'skattekort_frikort_brukt'
  | 'tax_cards'
>;

export interface TaxCardFormState {
  year: number;
  skattekort_type: string;
  tabellnummer: string;
  prosent: string;
  frikort_belop: string;
  frikort_brukt: string;
  hasStoredCardForYear: boolean;
  storedYears: number[];
}

/** Return sorted stored tax card years for an employee (including legacy fallback). */
export function storedTaxCardYears(emp: EmployeeWithTaxCards): number[] {
  const years = new Set<number>();
  for (const card of emp.tax_cards ?? []) {
    if (Number.isInteger(card.year)) years.add(card.year);
  }
  if (emp.skattekort_year !== null && Number.isInteger(emp.skattekort_year)) {
    years.add(emp.skattekort_year);
  }
  return Array.from(years).sort((a, b) => a - b);
}

/** Pick the initial year when opening the manual tax card form for an employee. */
export function defaultTaxCardYear(
  emp: EmployeeWithTaxCards,
  preferredYear: number | null,
  currentYear: number = new Date().getFullYear(),
): number {
  if (preferredYear !== null && Number.isInteger(preferredYear) && preferredYear >= 2020 && preferredYear <= 2100) {
    return preferredYear;
  }
  const years = storedTaxCardYears(emp);
  if (years.includes(currentYear)) return currentYear;
  if (emp.skattekort_year !== null) return emp.skattekort_year;
  return currentYear;
}

/**
 * Resolve the exact tax card fields to display for `(emp, year)`.
 *
 * - Stored card exists in `emp.tax_cards` for `year`: return its values verbatim.
 * - Legacy fallback: when `emp.tax_cards` lacks `year` but `emp.skattekort_year === year`,
 *   return the employee's top-level card fields.
 * - Otherwise (no stored card for `year`): return fresh defaults (`tabellkort`,
 *   `tabellnummer: '8000'`, empty `prosent` / `frikort_belop`, `frikort_brukt: '0.00'`)
 *   so values from another year (especially `frikort_brukt`) never leak across years.
 */
export function resolveTaxCardForYear(
  emp: EmployeeWithTaxCards,
  year: number,
): TaxCardFormState {
  const years = storedTaxCardYears(emp);
  const exactCard = (emp.tax_cards ?? []).find((c) => c.year === year);
  if (exactCard) {
    return {
      year,
      skattekort_type: exactCard.skattekort_type || 'tabellkort',
      tabellnummer: exactCard.skattekort_tabell ?? '8000',
      prosent: exactCard.skattekort_prosent ?? '',
      frikort_belop: exactCard.skattekort_frikort_belop ?? '',
      frikort_brukt: exactCard.skattekort_frikort_brukt ?? '0.00',
      hasStoredCardForYear: true,
      storedYears: years,
    };
  }
  if (emp.skattekort_year === year && (emp.tax_cards ?? []).length === 0) {
    return {
      year,
      skattekort_type: emp.skattekort_type || 'tabellkort',
      tabellnummer: emp.skattekort_tabell ?? '8000',
      prosent: emp.skattekort_prosent ?? '',
      frikort_belop: emp.skattekort_frikort_belop ?? '',
      frikort_brukt: emp.skattekort_frikort_brukt ?? '0.00',
      hasStoredCardForYear: true,
      storedYears: years,
    };
  }
  return {
    year,
    skattekort_type: 'tabellkort',
    tabellnummer: '8000',
    prosent: '',
    frikort_belop: '',
    frikort_brukt: '0.00',
    hasStoredCardForYear: false,
    storedYears: years,
  };
}
