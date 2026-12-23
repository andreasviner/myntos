import { afterEach, describe, expect, it, vi } from 'vitest';

import type { TaxCode } from './api';
import {
  amountLabelForTaxCode,
  fitsSide,
  isDeductibleReverseCharge,
  isNonDeductibleReverseCharge,
  isVatOnlyTaxCode,
  narrowTaxSelect,
  percent,
  reverseChargeHint,
  taxCodeGroups,
  taxCodeHint,
  taxCodeLabel,
  vatOnlyHint,
} from './taxcodes';

const CODES: TaxCode[] = [
  { code: '0', description: 'Ingen merverdiavgiftsbehandling', rate_percent: '0.000000', kind: null },
  { code: '1', description: 'Inngående mva, høy sats (25 %)', rate_percent: '25.000000', kind: 'inngaaende' },
  {
    code: '12',
    description: 'Inngående mva, kjøp av fisk og marine ressurser (11,11 %)',
    rate_percent: '11.110000',
    kind: 'inngaaende',
  },
  { code: '3', description: 'Utgående mva, høy sats (25 %)', rate_percent: '25.000000', kind: 'utgaaende' },
  { code: '5', description: 'Avgiftsfri omsetning (0 %)', rate_percent: '0.000000', kind: 'utgaaende' },
  { code: '6', description: 'Omsetning utenfor merverdiavgiftsloven', rate_percent: '0.000000', kind: 'utgaaende' },
  {
    code: '86',
    description: 'Tjenester kjøpt fra utlandet, høy sats (25 %), med fradragsrett',
    rate_percent: '25.000000',
    kind: 'omvendt',
  },
];

describe('the label', () => {
  it('puts the rate right after the code, where a narrow select still shows it', () => {
    expect(taxCodeLabel(CODES[1])).toBe('1: 25 % – Inngående mva, høy sats');
    expect(taxCodeLabel(CODES[2])).toBe('12: 11,11 % – Inngående mva, kjøp av fisk og marine ressurser');
    expect(taxCodeLabel(CODES[6])).toBe(
      '86: 25 % – Tjenester kjøpt fra utlandet, høy sats, med fradragsrett',
    );
  });

  it('keeps code 0 as the help articles quote it', () => {
    expect(taxCodeLabel(CODES[0])).toBe('0: Ingen merverdiavgiftsbehandling');
  });

  it('says 0 % for a zero-rated code but not for one outside VAT', () => {
    expect(taxCodeLabel(CODES[4])).toBe('5: 0 % – Avgiftsfri omsetning');
    expect(taxCodeLabel(CODES[5])).toBe('6: Omsetning utenfor merverdiavgiftsloven');
  });

  it('shows the rate even when the description does not', () => {
    expect(
      taxCodeLabel({ code: '3', description: 'Utgående mva høy sats', rate_percent: '25.00' }),
    ).toBe('3: 25 % – Utgående mva høy sats');
  });

  it('is the bare code for one kept only so a correction does not lose it', () => {
    expect(taxCodeLabel({ code: '20', description: '', rate_percent: '' })).toBe('20');
  });

  it('writes the rate the Norwegian way without making a number of it', () => {
    expect(percent('25.000000')).toBe('25');
    expect(percent('11.110000')).toBe('11,11');
    expect(percent('15')).toBe('15');
    expect(percent('0.000000')).toBe('0');
  });
});

describe('which side a code goes with', () => {
  it('gives a sale the output codes and a purchase the rest', () => {
    const sale = CODES.filter((code) => fitsSide(code.kind, 'inn')).map((code) => code.code);
    const purchase = CODES.filter((code) => fitsSide(code.kind, 'ut')).map((code) => code.code);
    expect(sale).toEqual(['0', '3', '5', '6']);
    expect(purchase).toEqual(['0', '1', '12', '86']);
  });

  it('offers everything before a category is chosen', () => {
    expect(CODES.every((code) => fitsSide(code.kind, null))).toBe(true);
  });

  it('fits a code without a kind to either side', () => {
    expect(fitsSide(undefined, 'inn') && fitsSide(null, 'ut')).toBe(true);
  });

  it('hides every VAT group when noVatOnly is true, leaving only code 0 visible', () => {
    const makeOption = (value: string, hidden = false) => ({
      value,
      hidden,
    });
    const makeGroup = (kind: string, values: string[]) => {
      const options = values.map((v) => makeOption(v));
      return {
        dataset: { kind },
        hidden: false,
        querySelectorAll: () => options,
        options,
      };
    };
    const groups = [
      makeGroup('utgaaende', ['3', '5']),
      makeGroup('inngaaende', ['1']),
      makeGroup('omvendt', ['86']),
    ];
    const fakeSelect = {
      querySelectorAll: () => groups,
    };

    narrowTaxSelect(fakeSelect as unknown as HTMLSelectElement, 'inn', true);
    expect(groups.every((g) => g.hidden)).toBe(true);
    expect(groups.every((g) => g.options.every((o) => o.hidden))).toBe(true);

    narrowTaxSelect(fakeSelect as unknown as HTMLSelectElement, 'inn', false);
    expect(groups[0].hidden).toBe(false);
    expect(groups[0].options.every((o) => !o.hidden)).toBe(true);
    expect(groups[1].hidden).toBe(true);
    expect(groups[2].hidden).toBe(true);
  });
});

describe('the groups', () => {
  it('puts 0 above them and keeps the melding order', () => {
    const groups = taxCodeGroups(CODES);
    expect(groups.map((group) => group.label)).toEqual([
      null,
      'Salg',
      'Kjøp',
      'Import og omvendt avgiftsplikt',
    ]);
    expect(groups[0].codes.map((code) => code.code)).toEqual(['0']);
    expect(groups[2].codes.map((code) => code.code)).toEqual(['1', '12']);
  });

  it('leaves out a group with nothing in it', () => {
    // What a company that is not VAT-registered gets: 0 and the reverse-charge
    // codes without a deduction.
    const groups = taxCodeGroups([CODES[0], { ...CODES[6], code: '87' }]);
    expect(groups.map((group) => group.label)).toEqual([null, 'Import og omvendt avgiftsplikt']);
  });
});

describe('reverseChargeHint', () => {
  it('explains reverse-charge codes in plain language without em dashes', () => {
    for (const code of ['81', '82', '83', '84', '85', '86', '87', '88', '89', '91', '92']) {
      const hint = reverseChargeHint(code);
      expect(hint).toContain(`Kode ${code}`);
      expect(hint).not.toContain('\u2014');
    }
    expect(reverseChargeHint('86')).toContain('0 kr ekstra');
  });

  it('returns null for domestic and zero codes', () => {
    for (const code of ['0', '1', '3', '5', '11', null, undefined, '']) {
      expect(reverseChargeHint(code)).toBeNull();
    }
  });
});

describe('reverse-charge classification helpers', () => {
  it('classifies deductible net-zero reverse-charge codes separately from non-deductible ones', () => {
    for (const code of ['81', '83', '86', '88', '91']) {
      expect(isDeductibleReverseCharge(code)).toBe(true);
      expect(isNonDeductibleReverseCharge(code)).toBe(false);
    }
    for (const code of ['82', '84', '87', '89', '92']) {
      expect(isDeductibleReverseCharge(code)).toBe(false);
      expect(isNonDeductibleReverseCharge(code)).toBe(true);
    }
    for (const code of ['0', '1', '3', '5', '6', '14', '85', null, undefined, '']) {
      expect(isDeductibleReverseCharge(code)).toBe(false);
      expect(isNonDeductibleReverseCharge(code)).toBe(false);
    }
  });
});

describe('VAT-only import codes (14 / 15) label and hint clarity', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const code14: TaxCode = {
    code: '14',
    description: 'Mva betalt ved innførsel, høy sats (25 %)',
    rate_percent: '25.000000',
    kind: 'inngaaende',
  };
  const code15: TaxCode = {
    code: '15',
    description: 'Mva betalt ved innførsel, middels sats (15 %)',
    rate_percent: '15.000000',
    kind: 'inngaaende',
  };

  it('identifies only codes 14 and 15 as VAT-only', () => {
    expect(isVatOnlyTaxCode('14')).toBe(true);
    expect(isVatOnlyTaxCode('15')).toBe(true);
    for (const code of ['0', '1', '11', '81', '86', '', null, undefined]) {
      expect(isVatOnlyTaxCode(code)).toBe(false);
    }
  });

  it('formats Kode 14 and 15 selector labels clearly in Norwegian and English', () => {
    expect(taxCodeLabel(code14)).toBe(
      'Kode 14 (ren mva · 25 %) – Mva betalt ved innførsel, høy sats',
    );
    expect(taxCodeLabel(code15)).toBe(
      'Kode 15 (ren mva · 15 %) – Mva betalt ved innførsel, middels sats',
    );
    expect(taxCodeLabel({ code: '14', description: '', rate_percent: '25' })).toBe(
      'Kode 14 (ren mva · 25 %)',
    );
    expect(taxCodeLabel(code14)).not.toContain('\u2014');

    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(taxCodeLabel({ code: '14', description: '', rate_percent: '25' })).toBe(
      'Code 14 (VAT only · 25%)',
    );
    expect(taxCodeLabel({ code: '15', description: '', rate_percent: '15' })).toBe(
      'Code 15 (VAT only · 15%)',
    );
  });

  it('switches the amount field label between Beløp inkl. mva and MVA-beløp (kr)', () => {
    expect(amountLabelForTaxCode('14')).toBe('MVA-beløp (kr)');
    expect(amountLabelForTaxCode('15')).toBe('MVA-beløp (kr)');
    expect(amountLabelForTaxCode('1')).toBe('Beløp inkl. mva');
    expect(amountLabelForTaxCode('')).toBe('Beløp inkl. mva');

    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(amountLabelForTaxCode('14')).toBe('VAT amount (NOK)');
    expect(amountLabelForTaxCode('15')).toBe('VAT amount (NOK)');
    expect(amountLabelForTaxCode('1')).toBe('Amount incl. VAT');
  });

  it('provides plain-language VAT-only hints without em dashes and integrates into taxCodeHint', () => {
    const hint14 = vatOnlyHint('14');
    const hint15 = vatOnlyHint('15');
    expect(hint14).toContain('Kode 14 (ren mva · 25 %)');
    expect(hint14).toContain('100 %');
    expect(hint14).not.toContain('\u2014');
    expect(hint15).toContain('Kode 15 (ren mva · 15 %)');
    expect(hint15).not.toContain('\u2014');
    expect(vatOnlyHint('1')).toBeNull();
    expect(taxCodeHint('14')).toBe(hint14);
    expect(taxCodeHint('86')).toBe(reverseChargeHint('86'));
    expect(taxCodeHint('1')).toBeNull();

    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(vatOnlyHint('14')).toContain('Code 14 (VAT only · 25%)');
    expect(vatOnlyHint('15')).toContain('Code 15 (VAT only · 15%)');
  });
});
