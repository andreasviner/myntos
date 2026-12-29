import { describe, expect, it } from 'vitest';

import {
  validateBenefitDraft,
  validateDeductionDraft,
  validatePayCodeDraft,
} from './benefits_validation';

describe('validateBenefitDraft', () => {
  it('accepts valid EKOM and firmabil drafts with Norwegian decimals', () => {
    expect(
      validateBenefitDraft({
        employeeId: '2',
        benefitKind: 'ekom',
        description: '  Mobil og internett  ',
        monthlyTaxableValue: '',
        carListPrice: '',
        carFirstRegYear: '',
        startDate: '2026-01-01',
        endDate: '',
      }),
    ).toEqual({
      ok: true,
      payload: {
        employee_id: 2,
        benefit_kind: 'ekom',
        description: 'Mobil og internett',
        monthly_taxable_value: null,
        car_list_price: null,
        car_first_reg_year: null,
        car_fuel_type: null,
        start_date: '2026-01-01',
        end_date: null,
      },
    });

    expect(
      validateBenefitDraft({
        employeeId: '2',
        benefitKind: 'firmabil',
        description: 'Firmabil elbil',
        monthlyTaxableValue: '',
        carListPrice: '550 000,00',
        carFirstRegYear: '2024',
        startDate: '2026-01-01',
        endDate: '2026-12-31',
      }),
    ).toEqual({
      ok: true,
      payload: {
        employee_id: 2,
        benefit_kind: 'firmabil',
        description: 'Firmabil elbil',
        monthly_taxable_value: null,
        car_list_price: '550000.00',
        car_first_reg_year: 2024,
        car_fuel_type: null,
        start_date: '2026-01-01',
        end_date: '2026-12-31',
      },
    });
  });

  it('rejects empty description, missing dates, bad amounts, and invalid car inputs locally', () => {
    const noDesc = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'ekom',
      description: '   ',
      monthlyTaxableValue: '',
      carListPrice: '',
      carFirstRegYear: '',
      startDate: '2026-01-01',
      endDate: '',
    });
    expect(noDesc.ok).toBe(false);
    if (!noDesc.ok) expect(noDesc.error).toContain('beskrivelse');

    const badDate = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'ekom',
      description: 'Mobil',
      monthlyTaxableValue: '',
      carListPrice: '',
      carFirstRegYear: '',
      startDate: '',
      endDate: '',
    });
    expect(badDate.ok).toBe(false);
    if (!badDate.ok) expect(badDate.error).toContain('startdato');

    const badRange = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'ekom',
      description: 'Mobil',
      monthlyTaxableValue: '',
      carListPrice: '',
      carFirstRegYear: '',
      startDate: '2026-05-01',
      endDate: '2026-04-01',
    });
    expect(badRange.ok).toBe(false);
    if (!badRange.ok) expect(badRange.error).toContain('Sluttdato');

    const badYear = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'firmabil',
      description: 'Bil',
      monthlyTaxableValue: '',
      carListPrice: '500000',
      carFirstRegYear: '1920',
      startDate: '2026-01-01',
      endDate: '',
    });
    expect(badYear.ok).toBe(false);
    if (!badYear.ok) expect(badYear.error).toContain('1950');

    const missingCarBasis = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'firmabil',
      description: 'Bil',
      monthlyTaxableValue: '',
      carListPrice: '',
      carFirstRegYear: '',
      startDate: '2026-01-01',
      endDate: '',
    });
    expect(missingCarBasis.ok).toBe(false);

    const missingOtherVal = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'forsikring',
      description: 'Gruppeliv',
      monthlyTaxableValue: '',
      carListPrice: '',
      carFirstRegYear: '',
      startDate: '2026-01-01',
      endDate: '',
    });
    expect(missingOtherVal.ok).toBe(false);

    expect(
      validateBenefitDraft({
        employeeId: '2',
        benefitKind: 'ekom',
        description: 'Mobil',
        monthlyTaxableValue: '',
        carListPrice: '',
        carFirstRegYear: '',
        startDate: '2026-02-29',
        endDate: '',
      }).ok,
    ).toBe(false);

    expect(
      validateBenefitDraft({
        employeeId: '2',
        benefitKind: 'ekom',
        description: 'Mobil',
        monthlyTaxableValue: '-0',
        carListPrice: '',
        carFirstRegYear: '',
        startDate: '2026-01-01',
        endDate: '',
      }).ok,
    ).toBe(false);
  });

  it('requires drivetrain for 2027+ standard firmabil without guessing, but allows manual override', () => {
    const missingFuel2027 = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'firmabil',
      description: 'Firmabil 2027',
      monthlyTaxableValue: '',
      carListPrice: '500000',
      carFirstRegYear: '2025',
      carFuelType: '',
      startDate: '2027-01-01',
      endDate: '',
    });
    expect(missingFuel2027.ok).toBe(false);
    if (!missingFuel2027.ok) expect(missingFuel2027.error).toContain('drivlinje');

    const withFuel2027 = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'firmabil',
      description: 'Firmabil 2027 elbil',
      monthlyTaxableValue: '',
      carListPrice: '500 000,00',
      carFirstRegYear: '2025',
      carFuelType: 'elbil',
      startDate: '2027-01-01',
      endDate: '',
    });
    expect(withFuel2027).toEqual({
      ok: true,
      payload: {
        employee_id: 2,
        benefit_kind: 'firmabil',
        description: 'Firmabil 2027 elbil',
        monthly_taxable_value: null,
        car_list_price: '500000.00',
        car_first_reg_year: 2025,
        car_fuel_type: 'elbil',
        start_date: '2027-01-01',
        end_date: null,
      },
    });

    const manualOverride2027 = validateBenefitDraft({
      employeeId: '2',
      benefitKind: 'firmabil',
      description: 'Yrkesbil manuell',
      monthlyTaxableValue: '7500,00',
      carListPrice: '500000',
      carFirstRegYear: '2025',
      carFuelType: '',
      startDate: '2027-01-01',
      endDate: '',
    });
    expect(manualOverride2027.ok).toBe(true);
  });
});

describe('validateDeductionDraft', () => {
  it('validates fixed deduction inputs and normalizes amounts', () => {
    expect(
      validateDeductionDraft({
        employeeId: '2',
        deductionKind: 'utleggstrekk',
        creditorName: ' Namsfogden i Oslo ',
        creditorAccount: '1506 20 33158',
        kid: '123456',
        monthlyAmount: '2 500,50',
        percentOfGross: '',
        totalDebtAmount: '15 000',
        startDate: '2026-01-01',
        endDate: '',
      }),
    ).toEqual({
      ok: true,
      payload: {
        employee_id: 2,
        deduction_kind: 'utleggstrekk',
        creditor_name: 'Namsfogden i Oslo',
        creditor_account: '1506 20 33158',
        kid: '123456',
        monthly_amount: '2500.50',
        percent_of_gross: null,
        total_debt_amount: '15000',
        start_date: '2026-01-01',
        end_date: null,
      },
    });

    expect(
      validateDeductionDraft({
        employeeId: '2',
        deductionKind: 'utleggstrekk',
        creditorName: '',
        creditorAccount: '',
        kid: '',
        monthlyAmount: '1000',
        percentOfGross: '',
        totalDebtAmount: '',
        startDate: '2026-01-01',
        endDate: '',
      }).ok,
    ).toBe(false);

    expect(
      validateDeductionDraft({
        employeeId: '2',
        deductionKind: 'utleggstrekk',
        creditorName: 'Namsfogden',
        creditorAccount: '',
        kid: '',
        monthlyAmount: '1000',
        percentOfGross: '10',
        totalDebtAmount: '',
        startDate: '2026-01-01',
        endDate: '',
      }).ok,
    ).toBe(false);

    expect(
      validateDeductionDraft({
        employeeId: '2',
        deductionKind: 'utleggstrekk',
        creditorName: 'Namsfogden',
        creditorAccount: '',
        kid: '',
        monthlyAmount: '1000',
        percentOfGross: '',
        totalDebtAmount: '',
        startDate: '2026-04-31',
        endDate: '',
      }).ok,
    ).toBe(false);
  });
});

describe('validatePayCodeDraft', () => {
  it('validates custom pay code fields before submission', () => {
    expect(
      validatePayCodeDraft({
        code: ' STYRE ',
        name: ' Styrehonorar ',
        category: 'styrehonorar',
        glAccount: '5330',
        ameldingBeskrivelse: 'styrehonorarOgGodtgjoerelseIVerv',
        agaLiable: true,
        feriepengerEligible: false,
        taxable: true,
      }),
    ).toEqual({
      ok: true,
      payload: {
        code: 'STYRE',
        name: 'Styrehonorar',
        category: 'styrehonorar',
        gl_account: '5330',
        amelding_beskrivelse: 'styrehonorarOgGodtgjoerelseIVerv',
        aga_liable: true,
        feriepenger_eligible: false,
        taxable: true,
      },
    });

    expect(
      validatePayCodeDraft({
        code: '',
        name: 'Styrehonorar',
        category: 'styrehonorar',
        glAccount: '5330',
        ameldingBeskrivelse: '',
        agaLiable: true,
        feriepengerEligible: false,
        taxable: true,
      }).ok,
    ).toBe(false);

    expect(
      validatePayCodeDraft({
        code: 'STYRE',
        name: 'Styrehonorar',
        category: 'styrehonorar',
        glAccount: '53',
        ameldingBeskrivelse: '',
        agaLiable: true,
        feriepengerEligible: false,
        taxable: true,
      }).ok,
    ).toBe(false);
  });
});
