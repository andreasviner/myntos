import { describe, expect, it } from 'vitest';
import {
  EXEMPT_SALES_ACCOUNT,
  NO_VAT_CODE,
  UNREGISTERED_EXEMPT_VALUE,
  isExemptSalesAccount,
  parseTaxSelectValue,
  selectValueForLine,
} from './labels';

describe('unregistered VAT-exempt invoice line helpers', () => {
  it('recognises NS 4102 exempt revenue accounts 3200-3299', () => {
    expect(isExemptSalesAccount('3200')).toBe(true);
    expect(isExemptSalesAccount('3210')).toBe(true);
    expect(isExemptSalesAccount('3100')).toBe(false);
    expect(isExemptSalesAccount('3120')).toBe(false);
    expect(isExemptSalesAccount('3900')).toBe(false);
    expect(isExemptSalesAccount(null)).toBe(false);
  });

  it('maps unregistered business exempt lines to 0:3200 while keeping private individuals on 0', () => {
    expect(
      selectValueForLine(false, true, { tax_code: '0', income_account_number: '3200' }),
    ).toBe(UNREGISTERED_EXEMPT_VALUE);
    expect(selectValueForLine(false, true, { tax_code: '6' })).toBe(UNREGISTERED_EXEMPT_VALUE);
    expect(
      selectValueForLine(false, true, { tax_code: '0', income_account_number: '3100' }),
    ).toBe(NO_VAT_CODE);
    expect(
      selectValueForLine(false, false, { tax_code: '0', income_account_number: '3200' }),
    ).toBe(NO_VAT_CODE);
    expect(selectValueForLine(true, true, { tax_code: '6' })).toBe('6');
  });

  it('serialises 0:3200 to tax_code 0 + account 3200 and clears 3200 when switched back to 0', () => {
    expect(parseTaxSelectValue(UNREGISTERED_EXEMPT_VALUE)).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: EXEMPT_SALES_ACCOUNT,
    });
    expect(parseTaxSelectValue(UNREGISTERED_EXEMPT_VALUE, '3215')).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: '3215',
    });
    expect(parseTaxSelectValue(NO_VAT_CODE, '3200')).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: null,
    });
    expect(parseTaxSelectValue(NO_VAT_CODE, '3120')).toEqual({
      tax_code: NO_VAT_CODE,
      income_account_number: '3120',
    });
  });
});
