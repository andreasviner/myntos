import { describe, expect, it } from 'vitest';
import type { CustomsDeclaration, CustomsImportRow } from '../api_skatt_ekstra';
import {
  basisBreakdown,
  basisCorrection,
  basisPreview,
  costsLabel,
  declarationAmounts,
  importRowBreakdown,
  importRowNote,
} from './customs_basis';

const plain = (text: string): string => text.replaceAll(/[\u00a0\u202f]/g, ' ');

const typed = (fields: Partial<Record<'value' | 'charges' | 'freight' | 'ownBasis', string>>) => ({
  value: '',
  charges: '',
  freight: '',
  ownBasis: '',
  ...fields,
});

const declaration = (fields: Partial<CustomsDeclaration> = {}): CustomsDeclaration => ({
  company_id: 1,
  id: 7,
  declaration_number: 'TOL-1',
  declaration_date: '2026-01-15',
  supplier_name: 'Hamburg Parts GmbH',
  currency: 'EUR',
  customs_value_nok: '10000.00',
  mva_code: '81',
  vat_amount_nok: '2612.50',
  freight_duty_nok: '750.00',
  import_charges_nok: '450.00',
  freight_nok: '300.00',
  vat_basis_nok: '10450.00',
  vat_basis_source: 'beregnet',
  status: 'registrert',
  transaction_pk: null,
  payable_without_supplier_nok: null,
  vat_return_filed: false,
  reversal_blocked_by: null,
  created_at: '2026-01-15T10:00:00Z',
  ...fields,
});

const row = (fields: Partial<CustomsImportRow> = {}): CustomsImportRow => ({
  row_number: 1,
  declaration_number: 'TOL-1',
  status: 'preview',
  message: 'klar for import',
  declaration_id: null,
  mva_code: '81',
  customs_value_nok: '10000.00',
  vat_amount_nok: '2612.50',
  freight_duty_nok: '450.00',
  import_charges_nok: '450.00',
  vat_basis_nok: '10450.00',
  ...fields,
});

describe('declarationAmounts', () => {
  it('sends duty and freight as two amounts, never as one', () => {
    expect(declarationAmounts(typed({ value: '10 000', charges: '450,50', freight: '300' }))).toEqual(
      {
        ok: true,
        value: {
          customs_value_nok: '10000',
          import_charges_nok: '450.50',
          freight_nok: '300',
        },
      },
    );
  });

  it('normalizes negative zero on optional charges and freight without failing', () => {
    expect(declarationAmounts(typed({ value: '100', charges: '-0,00', freight: '-0' }))).toEqual({
      ok: true,
      value: {
        customs_value_nok: '100',
        import_charges_nok: '0',
        freight_nok: '0',
      },
    });
  });

  it('parses canonical 3-decimal API values without thousands-dot multiplication', () => {
    expect(
      plain(
        importRowBreakdown(
          row({
            customs_value_nok: '100.000',
            import_charges_nok: '1.500',
            vat_basis_nok: '101.500',
          }),
        ),
      ),
    ).toBe('verdi 100,00 kr + avgifter 1,50 kr');
  });

  it('sends a complete basis only when one is entered', () => {
    const read = declarationAmounts(typed({ value: '40000', ownBasis: '6 000,00' }));
    expect(read.ok && read.value.vat_basis_nok).toBe('6000.00');
  });

  it.each([
    [typed({ value: '' })],
    [typed({ value: '0' })],
    [typed({ value: '100', charges: 'abc' })],
    [typed({ value: '100', charges: '-5' })],
    [typed({ value: '100', freight: '-5' })],
    [typed({ value: '100', ownBasis: '0' })],
  ])('refuses %o', (fields) => {
    expect(declarationAmounts(fields).ok).toBe(false);
  });
});

describe('basisPreview', () => {
  it('adds duty to the value and leaves freight out', () => {
    expect(plain(basisPreview(typed({ value: '10000', charges: '450', freight: '300' })))).toBe(
      'Mva-grunnlag: 10 000,00 kr + 450,00 kr = 10 450,00 kr',
    );
  });

  it('adds without rounding in a float', () => {
    expect(plain(basisPreview(typed({ value: '0,10', charges: '0,20' })))).toContain('= 0,30 kr');
  });

  it('shows an own basis as it is, and nothing before there is a value', () => {
    expect(plain(basisPreview(typed({ value: '40000', charges: '500', ownBasis: '6000' })))).toBe(
      'Mva-grunnlag: 6 000,00 kr, som oppgitt',
    );
    expect(basisPreview(typed({ charges: '450' }))).toBe('');
  });
});

describe('basisBreakdown', () => {
  it('says what the basis is made of', () => {
    expect(plain(basisBreakdown(declaration()))).toBe('verdi 10 000,00 kr + avgifter 450,00 kr');
    expect(basisBreakdown(declaration({ import_charges_nok: '0.00' }))).toBe('');
    expect(basisBreakdown(declaration({ vat_basis_source: 'oppgitt' }))).toBe(
      'oppgitt som eget grunnlag',
    );
    expect(basisBreakdown(declaration({ vat_basis_source: 'uten_avgifter' }))).toBe(
      'bare verdien, uten toll og avgifter',
    );
  });
});

describe('rows in a file', () => {
  it('tells a sum from a basis given in the file', () => {
    expect(plain(importRowBreakdown(row()))).toBe('verdi 10 000,00 kr + avgifter 450,00 kr');
    expect(importRowBreakdown(row({ vat_basis_nok: '10500.00' }))).toBe('oppgitt i filen');
    expect(importRowBreakdown(row({ vat_basis_nok: null }))).toBe('');
  });

  it('says that a mixed amount will be asked about', () => {
    expect(importRowNote(row({ vat_basis_nok: null, import_charges_nok: null }))).toContain(
      'hvor mye som er toll',
    );
  });

  it('keeps quiet when the badge says it all, and passes other messages on', () => {
    expect(importRowNote(row())).toBe('');
    expect(importRowNote(row({ status: 'imported', message: 'registrert' }))).toBe('');
    expect(importRowNote(row({ message: 'gjeninnførsel: kontroller koden' }))).toBe(
      'gjeninnførsel: kontroller koden',
    );
  });
});

describe('costsLabel', () => {
  it('names what the amount holds', () => {
    expect(costsLabel(declaration())).toBe('toll, avgifter og frakt');
    expect(costsLabel(declaration({ freight_nok: '0.00' }))).toBe('toll og avgifter');
    expect(costsLabel(declaration({ import_charges_nok: '0.00' }))).toBe('frakt');
    expect(costsLabel(declaration({ import_charges_nok: null, freight_nok: null }))).toBe(
      'frakt og toll',
    );
  });
});

describe('basisCorrection', () => {
  it('splits a mixed amount by what the person typed', () => {
    const mixed = declaration({ import_charges_nok: null, vat_basis_source: 'uavklart' });
    expect(basisCorrection(mixed, { code: '81', charges: '150', ownBasis: '' })).toEqual({
      ok: true,
      value: { import_charges_nok: '150' },
    });
    // An empty field is not «no duty»: nobody has said that.
    expect(basisCorrection(mixed, { code: '81', charges: '', ownBasis: '' }).ok).toBe(false);
  });

  it('sends the charges along when an own basis is emptied, so the sum is used again', () => {
    const own = declaration({ vat_basis_source: 'oppgitt', vat_basis_nok: '6000.00' });
    expect(basisCorrection(own, { code: '83', charges: '450', ownBasis: '' })).toEqual({
      ok: true,
      value: { mva_code: '83', import_charges_nok: '450' },
    });
  });

  it('changes only what was changed beside an own basis', () => {
    expect(basisCorrection(declaration(), { code: '81', charges: '450,00', ownBasis: '6000' })).toEqual(
      { ok: true, value: { vat_basis_nok: '6000' } },
    );
  });
});
