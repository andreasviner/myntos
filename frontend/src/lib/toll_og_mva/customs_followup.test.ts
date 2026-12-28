import { describe, expect, it } from 'vitest';
import type { Party } from '../api';
import type { CustomsDeclaration } from '../api_skatt_ekstra';
import { findTolletaten, suppliersByName } from './customs_creditor';
import { followUpNote, reasonError, reversalInfo, suggestedReason } from './customs_followup';

const plain = (text: string): string => text.replaceAll(/[\u00a0\u202f]/g, ' ');

const booked = (fields: Partial<CustomsDeclaration> = {}): CustomsDeclaration => ({
  company_id: 1,
  id: 7,
  declaration_number: 'TOL-1',
  declaration_date: '2026-01-15',
  supplier_name: 'Hamburg Parts GmbH',
  currency: 'EUR',
  customs_value_nok: '10000.00',
  mva_code: '82',
  vat_amount_nok: '2500.00',
  freight_duty_nok: '750.00',
  import_charges_nok: null,
  freight_nok: null,
  vat_basis_nok: '10000.00',
  vat_basis_source: 'uten_avgifter',
  status: 'bokfort',
  transaction_pk: 12,
  payable_without_supplier_nok: '750.00',
  vat_return_filed: false,
  reversal_blocked_by: null,
  created_at: '2026-01-15T10:00:00Z',
  ...fields,
});

const party = (fields: Partial<Party>): Party => ({
  id: 1,
  party_type: 'leverandor',
  party_id: '20001',
  name: 'Nordfrakt AS',
  orgnr: null,
  address_line: null,
  postal_code: null,
  city: null,
  country: 'NO',
  balance_account_id: 1,
  ...fields,
});

const said = (item: CustomsDeclaration): string => plain(followUpNote(item)?.text.join(' ') ?? '');

describe('followUpNote', () => {
  it('says nothing unless the books show a debt without a supplier', () => {
    expect(followUpNote(booked({ payable_without_supplier_nok: null }))).toBeNull();
    // Not even when the basis lacks the mixed amount: it may all be freight.
    expect(
      followUpNote(booked({ payable_without_supplier_nok: null, vat_return_filed: true })),
    ).toBeNull();
  });

  it('names the amount, what is wrong and what to press', () => {
    const note = followUpNote(booked());
    expect(plain(note?.title ?? '')).toBe('750,00 kr i frakt og toll står uten leverandør');
    expect(said(booked())).toContain('Trykk «Reverser», og bokfør på nytt med riktig leverandør.');
    expect(note?.reversible).toBe(true);
    expect(note?.link).toBeNull();
  });

  it('calls too little VAT a possibility, and only where the VAT is a cost', () => {
    expect(said(booked())).toContain('Var noe av beløpet toll, er det ført for lite mva.');
    expect(said(booked({ mva_code: '81' }))).not.toContain('for lite mva');
    expect(said(booked({ mva_code: '81' }))).toContain('skal det med i mva-grunnlaget');
    expect(said(booked({ vat_basis_source: 'beregnet' }))).not.toContain('verdien alene');
  });

  it('says that a filed return follows a changed basis', () => {
    expect(said(booked())).not.toContain('mva-melding');
    expect(said(booked({ vat_return_filed: true }))).toContain(
      'Endrer du grunnlaget eller koden, må du også sende en ny mva-melding',
    );
  });

  it('shows another way when the voucher cannot be reversed', () => {
    const closed = followUpNote(booked({ reversal_blocked_by: 'aar_avsluttet' }));
    expect(closed?.reversible).toBe(false);
    expect(closed?.link?.href).toBe('/manuelt-bilag/');
    expect(plain(closed?.text.join(' ') ?? '')).toContain(
      '750,00 kr i debet på konto 2400 uten leverandør',
    );
    expect(closed?.text.join(' ')).not.toContain('Trykk «Reverser»');

    const locked = followUpNote(booked({ reversal_blocked_by: 'periode_laast' }));
    expect(locked?.reversible).toBe(false);
    expect(locked?.link?.href).toBe('/perioder/');
    expect(locked?.text.join(' ')).not.toContain('Trykk «Reverser»');
  });
});

describe('reversalInfo', () => {
  const fine = { payable_without_supplier_nok: null };

  it('explains the reversal, and the filed return when no note has', () => {
    expect(reversalInfo(booked(fine)).text).toHaveLength(1);
    expect(reversalInfo(booked({ ...fine, vat_return_filed: true })).text).toHaveLength(2);
    expect(reversalInfo(booked({ vat_return_filed: true })).text).toHaveLength(1);
  });

  it('gives no form for a closed year or a locked month', () => {
    for (const block of ['aar_avsluttet', 'periode_laast'] as const) {
      const info = reversalInfo(booked({ ...fine, reversal_blocked_by: block }));
      expect(info.reversible).toBe(false);
      expect(info.link).not.toBeNull();
    }
  });
});

describe('the reason', () => {
  it('is suggested only when the note knows it, and is long enough then', () => {
    expect(suggestedReason(booked({ payable_without_supplier_nok: null }))).toBe('');
    expect(reasonError(suggestedReason(booked()))).toBe('');
  });

  it('is counted without the spaces around it', () => {
    expect(reasonError('   feil      ')).not.toBe('');
    expect(reasonError('Feil speditør')).toBe('');
  });
});

describe('the supplier list', () => {
  it('has suppliers only, by name', () => {
    const names = suppliersByName([
      party({ id: 1, name: 'Østfrakt AS' }),
      party({ id: 2, name: 'Kunden AS', party_type: 'kunde' }),
      party({ id: 3, name: 'Alfa Spedisjon AS' }),
    ]).map((found) => found.name);
    expect(names).toEqual(['Alfa Spedisjon AS', 'Østfrakt AS']);
  });

  it('knows Tolletaten by its number first and by name after that', () => {
    const byName = party({ id: 1, name: ' TOLLETATEN ' });
    const byNumber = party({ id: 2, name: 'Tollvesenet', orgnr: '974 761 343' });
    expect(findTolletaten([byName, byNumber])).toBe(byNumber);
    expect(findTolletaten([byName])).toBe(byName);
    expect(findTolletaten([party({ name: 'Forent Tolletaten' })])).toBeNull();
  });
});
