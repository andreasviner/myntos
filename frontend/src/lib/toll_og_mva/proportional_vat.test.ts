import { describe, expect, it } from 'vitest';
import type { Party } from '../api';
import {
  PAYABLES_ACCOUNT,
  TEMPORARY_DEBT_ACCOUNT,
  buildProportionalVatPayload,
  canSwitchContraToTemporaryDebt,
  requiresSupplierAccount,
  supplierBoxVisibility,
  supplierNameById,
  type ProportionalVatFormValues,
} from './proportional_vat';

const baseValues = (
  overrides: Partial<ProportionalVatFormValues> = {},
): ProportionalVatFormValues => ({
  occurredOn: '2026-03-10',
  grossAmount: '1 250,00',
  vatRatePercent: '25',
  deductiblePercent: '60,00',
  costAccountNumber: '6300',
  contraAccountNumber: '1920',
  description: 'Felles husleie',
  supplierPartyId: '',
  ...overrides,
});

const supplier = (id: number, name: string): Party => ({
  id,
  party_type: 'leverandor',
  party_id: `2000${id}`,
  name,
  orgnr: null,
  address_line: null,
  postal_code: null,
  city: null,
  country: 'NO',
  balance_account_id: 1,
});

describe('proportional VAT supplier requirement', () => {
  it('requires a supplier only when account 2400 is used', () => {
    expect(requiresSupplierAccount('1920', '6300')).toBe(false);
    expect(requiresSupplierAccount(TEMPORARY_DEBT_ACCOUNT, '6300')).toBe(false);
    expect(requiresSupplierAccount(PAYABLES_ACCOUNT, '6300')).toBe(true);
    expect(requiresSupplierAccount(' 2400 ', '6300')).toBe(true);
    expect(requiresSupplierAccount('1920', '2400')).toBe(true);
  });

  it('offers the 1-tap 2990 switch only when Motkonto is 2400', () => {
    expect(canSwitchContraToTemporaryDebt('2400')).toBe(true);
    expect(canSwitchContraToTemporaryDebt(' 2400 ')).toBe(true);
    expect(canSwitchContraToTemporaryDebt('1920')).toBe(false);
    expect(canSwitchContraToTemporaryDebt('2990')).toBe(false);
  });

  it('controls supplier box visibility and write-gated supplier creation', () => {
    expect(supplierBoxVisibility('1920', '6300', true)).toEqual({
      showBox: false,
      showUse2990: false,
      showNewSupplier: false,
    });
    expect(supplierBoxVisibility('2400', '6300', true)).toEqual({
      showBox: true,
      showUse2990: true,
      showNewSupplier: true,
    });
    expect(supplierBoxVisibility('2400', '6300', false)).toEqual({
      showBox: true,
      showUse2990: true,
      showNewSupplier: false,
    });
    expect(supplierBoxVisibility('1920', '2400', true)).toEqual({
      showBox: true,
      showUse2990: false,
      showNewSupplier: true,
    });
  });

  it('omits party_id for ordinary bank and 2990 bookings', () => {
    const bank = buildProportionalVatPayload(baseValues({ supplierPartyId: '99' }));
    expect(bank.error).toBeNull();
    expect(bank.payload?.party_id).toBeUndefined();
    expect(bank.payload?.gross_amount).toBe('1250.00');
    expect(bank.payload?.deductible_percent).toBe('60.00');

    const tempDebt = buildProportionalVatPayload(
      baseValues({ contraAccountNumber: TEMPORARY_DEBT_ACCOUNT }),
    );
    expect(tempDebt.error).toBeNull();
    expect(tempDebt.payload?.contra_account_number).toBe('2990');
    expect(tempDebt.payload?.party_id).toBeUndefined();
  });

  it('refuses account 2400 without a valid supplier id', () => {
    for (const badId of ['', '0', '-1', 'abc', '12.5']) {
      const result = buildProportionalVatPayload(
        baseValues({ contraAccountNumber: ' 2400 ', supplierPartyId: badId }),
      );
      expect(result.payload).toBeNull();
      expect(result.focusSupplier).toBe(true);
      expect(result.error).toContain('2400');
      expect(result.error).toContain('2990');
    }

    const cost2400 = buildProportionalVatPayload(
      baseValues({ costAccountNumber: '2400', contraAccountNumber: '1920', supplierPartyId: '' }),
    );
    expect(cost2400.payload).toBeNull();
    expect(cost2400.focusSupplier).toBe(true);
  });

  it('includes party_id when account 2400 has a selected supplier', () => {
    const result = buildProportionalVatPayload(
      baseValues({ contraAccountNumber: ' 2400 ', supplierPartyId: '42' }),
    );
    expect(result.error).toBeNull();
    expect(result.payload).toMatchObject({
      contra_account_number: '2400',
      party_id: 42,
      gross_amount: '1250.00',
    });
  });

  it('validates gross amount and deductible percent before supplier checks', () => {
    for (const bad of ['', '0', '0,00', '-0,00', '-100', '-100,50']) {
      const badGross = buildProportionalVatPayload(
        baseValues({ grossAmount: bad, contraAccountNumber: '2400' }),
      );
      expect(badGross.payload).toBeNull();
      expect(badGross.focusSupplier).toBe(false);
    }

    const badPct = buildProportionalVatPayload(
      baseValues({ deductiblePercent: '120', contraAccountNumber: '2400' }),
    );
    expect(badPct.payload).toBeNull();
    expect(badPct.focusSupplier).toBe(false);
  });

  it('resolves selected supplier names safely', () => {
    const list = [supplier(7, 'Utleier AS'), supplier(9, 'Strøm AS')];
    expect(supplierNameById(list, 7)).toBe('Utleier AS');
    expect(supplierNameById(list, 99)).toBeNull();
    expect(supplierNameById(null, 7)).toBeNull();
    expect(supplierNameById(list, undefined)).toBeNull();
  });
});
