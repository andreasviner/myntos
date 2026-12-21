import { describe, expect, it } from 'vitest';
import type { TaxCode } from './api';
import {
  compactDate,
  compactPaymentMethodLabel,
  counterpartyInitials,
  formatCompactBookingVat,
  formatSignedKroner,
  splitAccountLabel,
} from './compact_card';

const TAX_CODES: TaxCode[] = [
  { code: '1', description: 'Inngående mva, høy sats', rate_percent: '25', kind: 'inngaaende' },
  { code: '13', description: 'Inngående mva, middels sats', rate_percent: '15', kind: 'inngaaende' },
  { code: '14', description: 'Kjøp av tjenester fra utlandet', rate_percent: '25', kind: 'omvendt' },
  { code: '0', description: 'Ingen mva', rate_percent: '0', kind: null },
];

describe('counterpartyInitials', () => {
  it('ignores common Norwegian legal suffixes', () => {
    expect(counterpartyInitials('Fjord Design AS')).toBe('FD');
    expect(counterpartyInitials('Nordvik Byggevare ASA')).toBe('NB');
    expect(counterpartyInitials('HubSpot')).toBe('HU');
    expect(counterpartyInitials('')).toBe('B');
  });
});

describe('compactDate', () => {
  it('formats Norwegian short month dates with or without year', () => {
    expect(compactDate('2026-11-13')).toBe('13. nov. 2026');
    expect(compactDate('2026-12-10', { omitYear: true })).toBe('10. des.');
    expect(compactDate(null)).toBe('–');
  });
});

describe('formatSignedKroner', () => {
  it('prefixes outgoing expenses with minus and incoming with plus', () => {
    const out = formatSignedKroner('2236.00', 'ut').replace(/\u00a0/g, ' ');
    const inc = formatSignedKroner('14750.00', 'inn').replace(/\u00a0/g, ' ');
    expect(out).toBe('-2 236,00 kr');
    expect(inc).toBe('+14 750,00 kr');
  });
});

describe('formatCompactBookingVat', () => {
  it('computes VAT amount from gross and rate', () => {
    const res = formatCompactBookingVat({
      grossAmount: '2186.00',
      taxCode: '1',
      taxCodes: TAX_CODES,
    }).replace(/\u00a0/g, ' ');
    expect(res).toBe('25 % · 437,20 kr');
  });

  it('uses plain Norwegian wording for reverse-charge foreign services', () => {
    expect(
      formatCompactBookingVat({
        grossAmount: '2236.00',
        taxCode: '14',
        taxCodes: TAX_CODES,
      }),
    ).toBe('Kjøp av tjenester fra utlandet');
  });

  it('respects explicit custom VAT override', () => {
    const res = formatCompactBookingVat({
      grossAmount: '1000.00',
      taxCode: '1',
      taxCodes: TAX_CODES,
      customVatAmount: '120.50',
    }).replace(/\u00a0/g, ' ');
    expect(res).toBe('25 % · 120,50 kr');
  });

  it('formats zero VAT cleanly', () => {
    expect(
      formatCompactBookingVat({
        grossAmount: '500.00',
        taxCode: '0',
        taxCodes: TAX_CODES,
      }),
    ).toBe('Ingen mva (0 %)');
  });
});

describe('splitAccountLabel and payment method', () => {
  it('splits leading account code from description', () => {
    expect(splitAccountLabel('7321', '7321 – Reklamekostnad')).toEqual({
      code: '7321',
      name: 'Reklamekostnad',
    });
    expect(splitAccountLabel('6510', 'Håndverktøy')).toEqual({
      code: '6510',
      name: 'Håndverktøy',
    });
  });

  it('formats payment methods cleanly', () => {
    expect(compactPaymentMethodLabel('bank')).toBe('Bedriftskonto');
    expect(compactPaymentMethodLabel('supplier_invoice')).toBe('Leverandørfaktura');
  });
});
