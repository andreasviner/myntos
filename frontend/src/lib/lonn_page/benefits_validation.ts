/**
 * Pure draft validation and Norwegian amount normalization for the `/lonn/`
 * benefits (naturalytelser), fixed deductions (trekk), and custom pay codes
 * (lønnsarter) forms.
 *
 * Kept out of the DOM controller so unit tests lock client-side validation
 * before requests hit the API.
 */

import { normaliseAmount, parseDecimalToOreBigInt } from '../amount';
import type {
  BenefitKind,
  CarFuelType,
  CreateCustomPayCodePayload,
  CreateEmployeeBenefitPayload,
  CreateEmployeeDeductionPayload,
  DeductionKind,
  PayCodeCategory,
} from '../api_hr';
import { isIsoDateString } from './form_validation';

const VALID_CAR_FUEL_TYPES = new Set<CarFuelType>(['elbil', 'ladbar_hybrid', 'diesel', 'bensin']);

const POSITIVE_INT_RE = /^\d+$/;
const YEAR_RE = /^\d{4}$/;
const PAY_CODE_RE = /^[A-Za-z0-9_.-]{1,32}$/;
const GL_ACCOUNT_RE = /^[1-8]\d{3}$/;

export type DraftValidation<T> = { ok: true; payload: T } | { ok: false; error: string };

export interface BenefitDraftInput {
  employeeId: string;
  benefitKind: BenefitKind;
  description: string;
  monthlyTaxableValue: string;
  carListPrice: string;
  carFirstRegYear: string;
  carFuelType?: string;
  startDate: string;
  endDate: string;
}

export interface DeductionDraftInput {
  employeeId: string;
  deductionKind: DeductionKind;
  creditorName: string;
  creditorAccount: string;
  kid: string;
  monthlyAmount: string;
  percentOfGross: string;
  totalDebtAmount: string;
  startDate: string;
  endDate: string;
}

export interface PayCodeDraftInput {
  code: string;
  name: string;
  category: PayCodeCategory;
  glAccount: string;
  ameldingBeskrivelse: string;
  agaLiable: boolean;
  feriepengerEligible: boolean;
  taxable: boolean;
}

function parseEmployeeId(raw: string): number | null {
  const cleaned = raw.trim();
  if (!POSITIVE_INT_RE.test(cleaned)) return null;
  const parsed = Number(cleaned);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

/** Validate and normalize the "Ny naturalytelse" form before calling POST `/lonn/naturalytelser`. */
export function validateBenefitDraft(
  input: BenefitDraftInput,
): DraftValidation<CreateEmployeeBenefitPayload> {
  const employeeId = parseEmployeeId(input.employeeId);
  if (employeeId === null) {
    return { ok: false, error: 'Velg ansatt.' };
  }

  const description = input.description.trim();
  if (!description) {
    return { ok: false, error: 'Oppgi en beskrivelse for naturalytelsen.' };
  }

  const startDate = input.startDate.trim();
  if (!isIsoDateString(startDate)) {
    return { ok: false, error: 'Oppgi en gyldig startdato.' };
  }

  const endDateRaw = input.endDate.trim();
  if (endDateRaw) {
    if (!isIsoDateString(endDateRaw)) {
      return { ok: false, error: 'Oppgi en gyldig sluttdato.' };
    }
    if (endDateRaw < startDate) {
      return { ok: false, error: 'Sluttdato kan ikke være før startdato.' };
    }
  }

  let monthlyTaxableValue: string | null = null;
  if (input.monthlyTaxableValue.trim() !== '') {
    const parsed = normaliseAmount(input.monthlyTaxableValue, 2);
    if (parsed === null || parsed.startsWith('-')) {
      return { ok: false, error: 'Oppgi en gyldig skattepliktig verdi per måned (kr).' };
    }
    monthlyTaxableValue = parsed;
  }

  let carListPrice: string | null = null;
  let carFirstRegYear: number | null = null;
  let carFuelType: CarFuelType | null = null;
  if (input.benefitKind === 'firmabil') {
    if (input.carListPrice.trim() !== '') {
      const parsedPrice = normaliseAmount(input.carListPrice, 2);
      const priceOre = parsedPrice === null ? null : parseDecimalToOreBigInt(parsedPrice);
      if (parsedPrice === null || parsedPrice.startsWith('-') || priceOre === null || priceOre <= 0n) {
        return { ok: false, error: 'Oppgi en gyldig listepris som ny (større enn 0 kr).' };
      }
      carListPrice = parsedPrice;
    }
    const yearRaw = input.carFirstRegYear.trim();
    if (yearRaw !== '') {
      const yearNum = YEAR_RE.test(yearRaw) ? Number(yearRaw) : Number.NaN;
      if (!Number.isInteger(yearNum) || yearNum < 1950 || yearNum > 2100) {
        return {
          ok: false,
          error: 'Førstegangsregistrert (år) må være et årstall mellom 1950 og 2100.',
        };
      }
      carFirstRegYear = yearNum;
    }
    const fuelRaw = (input.carFuelType ?? '').trim().toLowerCase();
    if (fuelRaw !== '') {
      if (!VALID_CAR_FUEL_TYPES.has(fuelRaw as CarFuelType)) {
        return { ok: false, error: 'Velg en gyldig drivlinje for firmabil.' };
      }
      carFuelType = fuelRaw as CarFuelType;
    }
    if (monthlyTaxableValue === null && carListPrice === null) {
      return {
        ok: false,
        error: 'Oppgi enten listepris som ny eller skattepliktig verdi per måned for firmabil.',
      };
    }
    const startYear = Number(startDate.slice(0, 4));
    if (monthlyTaxableValue === null && carListPrice !== null && startYear >= 2027 && carFuelType === null) {
      return {
        ok: false,
        error:
          'Velg drivlinje for firmabil fra 2027, eller oppgi skattepliktig verdi per måned manuelt.',
      };
    }
  } else if (input.benefitKind !== 'ekom' && monthlyTaxableValue === null) {
    return { ok: false, error: 'Oppgi skattepliktig verdi per måned (kr).' };
  }

  return {
    ok: true,
    payload: {
      employee_id: employeeId,
      benefit_kind: input.benefitKind,
      description,
      monthly_taxable_value: monthlyTaxableValue,
      car_list_price: carListPrice,
      car_first_reg_year: carFirstRegYear,
      car_fuel_type: carFuelType,
      start_date: startDate,
      end_date: endDateRaw || null,
    },
  };
}

/** Validate and normalize the "Nytt fast trekk" form before calling POST `/lonn/trekk`. */
export function validateDeductionDraft(
  input: DeductionDraftInput,
): DraftValidation<CreateEmployeeDeductionPayload> {
  const employeeId = parseEmployeeId(input.employeeId);
  if (employeeId === null) {
    return { ok: false, error: 'Velg ansatt.' };
  }

  const creditorName = input.creditorName.trim();
  if (!creditorName) {
    return { ok: false, error: 'Oppgi kreditor eller mottaker for det faste trekket.' };
  }

  const startDate = input.startDate.trim();
  if (!isIsoDateString(startDate)) {
    return { ok: false, error: 'Oppgi en gyldig startdato.' };
  }

  const endDateRaw = input.endDate.trim();
  if (endDateRaw) {
    if (!isIsoDateString(endDateRaw)) {
      return { ok: false, error: 'Oppgi en gyldig sluttdato.' };
    }
    if (endDateRaw < startDate) {
      return { ok: false, error: 'Sluttdato kan ikke være før startdato.' };
    }
  }

  let monthlyAmount: string | null = null;
  if (input.monthlyAmount.trim() !== '') {
    const parsed = normaliseAmount(input.monthlyAmount, 2);
    const ore = parsed === null ? null : parseDecimalToOreBigInt(parsed);
    if (parsed === null || parsed.startsWith('-') || ore === null || ore <= 0n) {
      return { ok: false, error: 'Oppgi et gyldig fast månedsbeløp større enn 0 kr.' };
    }
    monthlyAmount = parsed;
  }

  let percentOfGross: string | null = null;
  if (input.percentOfGross.trim() !== '') {
    const parsed = normaliseAmount(input.percentOfGross, 2);
    const hundredths = parsed === null ? null : parseDecimalToOreBigInt(parsed);
    if (
      parsed === null ||
      parsed.startsWith('-') ||
      hundredths === null ||
      hundredths <= 0n ||
      hundredths > 10000n
    ) {
      return { ok: false, error: 'Trekkprosent må være et tall mellom 0 og 100.' };
    }
    percentOfGross = parsed;
  }

  if (monthlyAmount !== null && percentOfGross !== null) {
    return {
      ok: false,
      error: 'Oppgi enten fast månedsbeløp eller prosentsats av bruttolønn, ikke begge.',
    };
  }
  if (monthlyAmount === null && percentOfGross === null) {
    return {
      ok: false,
      error: 'Oppgi enten fast månedsbeløp eller prosentsats av bruttolønn.',
    };
  }

  let totalDebtAmount: string | null = null;
  if (input.totalDebtAmount.trim() !== '') {
    const parsed = normaliseAmount(input.totalDebtAmount, 2);
    const ore = parsed === null ? null : parseDecimalToOreBigInt(parsed);
    if (parsed === null || parsed.startsWith('-') || ore === null || ore <= 0n) {
      return { ok: false, error: 'Samlet gjeldsbeløp må være større enn 0 kr.' };
    }
    totalDebtAmount = parsed;
  }

  return {
    ok: true,
    payload: {
      employee_id: employeeId,
      deduction_kind: input.deductionKind,
      creditor_name: creditorName,
      creditor_account: input.creditorAccount.trim() || null,
      kid: input.kid.trim() || null,
      monthly_amount: monthlyAmount,
      percent_of_gross: percentOfGross,
      total_debt_amount: totalDebtAmount,
      start_date: startDate,
      end_date: endDateRaw || null,
    },
  };
}

/** Validate and normalize the "Ny lønnsart" form before calling POST `/lonn/lonnsarter`. */
export function validatePayCodeDraft(
  input: PayCodeDraftInput,
): DraftValidation<CreateCustomPayCodePayload> {
  const code = input.code.trim();
  if (!PAY_CODE_RE.test(code)) {
    return {
      ok: false,
      error: 'Oppgi en gyldig kode for lønnsarten (bokstaver, tall, bindestrek eller understrek).',
    };
  }

  const name = input.name.trim();
  if (!name) {
    return { ok: false, error: 'Oppgi et navn for lønnsarten.' };
  }

  const glAccount = input.glAccount.trim();
  if (!GL_ACCOUNT_RE.test(glAccount)) {
    return {
      ok: false,
      error: 'Regnskapskonto må være en 4-sifret NS 4102-konto (1000–8999).',
    };
  }

  return {
    ok: true,
    payload: {
      code,
      name,
      category: input.category,
      gl_account: glAccount,
      amelding_beskrivelse: input.ameldingBeskrivelse.trim() || null,
      aga_liable: input.agaLiable,
      feriepenger_eligible: input.feriepengerEligible,
      taxable: input.taxable,
    },
  };
}
