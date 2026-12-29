import { describe, expect, it } from 'vitest';

import { estimateAnnualCosts } from './gratis_estimator';

describe('estimateAnnualCosts', () => {
  it('computes verified annual totals for AS without employees and file-based bank', () => {
    const rows = estimateAnnualCosts({ form: 'as', employees: 0, bank: 'fil' });
    const bySlug = new Map(rows.map((r) => [r.slug, r]));
    expect(bySlug.get('myntos')?.annualNok).toBe(0);
    expect(bySlug.get('kronel')?.annualNok).toBe(0);
    expect(bySlug.get('gratisregnskap')?.fullFit).toBe(true);
    expect(bySlug.get('easypeasy')?.annualNok).toBe(1590);
    expect(bySlug.get('fiken')?.annualNok).toBe(4218);
    expect(bySlug.get('tripletex')?.annualNok).toBe(3578);
  });

  it('adds paid PSD2 plan on Myntos and bank/payroll add-ons on Fiken and Tripletex', () => {
    const asWithBank = new Map(
      estimateAnnualCosts({ form: 'as', employees: 0, bank: 'direkte' }).map((r) => [r.slug, r]),
    );
    expect(asWithBank.get('tripletex')?.annualNok).toBe(4526);

    const rows = estimateAnnualCosts({ form: 'as', employees: 1, bank: 'direkte' });
    const bySlug = new Map(rows.map((r) => [r.slug, r]));
    expect(bySlug.get('myntos')?.annualNok).toBe(588);
    expect(bySlug.get('myntos')?.fullFit).toBe(true);
    expect(bySlug.get('gratisregnskap')?.fullFit).toBe(false);
    expect(bySlug.get('easypeasy')?.fullFit).toBe(false);
    expect(bySlug.get('fiken')?.annualNok).toBe(5874);
    expect(bySlug.get('tripletex')?.annualNok).toBe(5354);
  });

  it('uses ENK year-end pricing and flags Gratisregnskap ENK gap', () => {
    const rows = estimateAnnualCosts({ form: 'enk', employees: 0, bank: 'fil' });
    const bySlug = new Map(rows.map((r) => [r.slug, r]));
    expect(bySlug.get('myntos')?.annualNok).toBe(0);
    expect(bySlug.get('easypeasy')?.annualNok).toBe(1290);
    expect(bySlug.get('fiken')?.annualNok).toBe(3918);
    expect(bySlug.get('gratisregnskap')?.fullFit).toBe(false);
  });

  it('reflects low-volume holding pricing on ReAI and Regnio', () => {
    const rows = estimateAnnualCosts({ form: 'holding', employees: 0, bank: 'fil' });
    const bySlug = new Map(rows.map((r) => [r.slug, r]));
    expect(bySlug.get('myntos')?.annualNok).toBe(0);
    expect(bySlug.get('reai')?.annualNok).toBe(500);
    expect(bySlug.get('regnio')?.annualNok).toBe(0);
  });
});
