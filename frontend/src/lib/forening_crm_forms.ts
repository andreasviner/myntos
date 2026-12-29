/**
 * Payload parsers and validators for `/forening/` and `/crm/` numeric forms.
 */

import { isZeroDecimal } from './amount';
import type { DealStage } from './api_erp';
import { el } from './dom';
import { DEAL_STAGES } from './erp';
import { t } from './i18n';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

function positiveIntId(raw: unknown): number | null {
  const text = String(raw ?? '').trim();
  if (text === '') return null;
  const num = Number(text);
  return Number.isInteger(num) && num > 0 ? num : null;
}

function normalizeNonNegative(value: string, zeroValue: string): string | null {
  if (isZeroDecimal(value)) return zeroValue;
  if (value.startsWith('-')) return null;
  return value;
}

export function parseMomskompInputs(input: {
  deductionsRaw: string;
  overrideRaw: string;
}): ParseResult<{ deductions: string; override: string | null }> {
  const deductions = parseFormDecimalField(input.deductionsRaw, 'fradrag', 'deductions', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!deductions.ok) return deductions;
  const nonNegDeductions = normalizeNonNegative(deductions.value, '0.00');
  if (nonNegDeductions === null) {
    return {
      ok: false,
      error: t('Fradrag kan ikke være negativt.', 'Deductions cannot be negative.'),
    };
  }
  const override = parseOptionalFormDecimalField(
    input.overrideRaw,
    'manuelt grunnlag',
    'manual basis',
    { decimals: 2 },
  );
  if (!override.ok) return override;
  let nonNegOverride: string | null = null;
  if (override.value !== null) {
    nonNegOverride = normalizeNonNegative(override.value, '0.00');
    if (nonNegOverride === null) {
      return {
        ok: false,
        error: t('Manuelt grunnlag kan ikke være negativt.', 'Manual basis cannot be negative.'),
      };
    }
  }
  return { ok: true, value: { deductions: nonNegDeductions, override: nonNegOverride } };
}

export function parseAssociationMemberDraft(input: {
  fullName: string;
  memberNumber: string;
  email: string;
  tierName: string;
  annualDuesRaw: string;
  joinedOn: string;
}): ParseResult<{
  full_name: string;
  member_number: string | null;
  email: string | null;
  tier_name: string;
  annual_dues_nok: string;
  joined_on: string | null;
}> {
  const fullName = input.fullName.trim();
  if (fullName === '') {
    return {
      ok: false,
      error: t('Skriv inn fullt navn på medlemmet.', 'Enter the full name of the member.'),
    };
  }
  const dues = parseFormDecimalField(input.annualDuesRaw, 'årskontingent', 'annual dues', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!dues.ok) return dues;
  const nonNegDues = normalizeNonNegative(dues.value, '0.00');
  if (nonNegDues === null) {
    return {
      ok: false,
      error: t('Årskontingent kan ikke være negativ.', 'Annual dues cannot be negative.'),
    };
  }
  return {
    ok: true,
    value: {
      full_name: fullName,
      member_number: input.memberNumber.trim() || null,
      email: input.email.trim() || null,
      tier_name: input.tierName.trim() || 'Ordinær',
      annual_dues_nok: nonNegDues,
      joined_on: input.joinedOn.trim() || null,
    },
  };
}

export function parseDonorGiftDraft(input: {
  donorName: string;
  donorIdMasked: string;
  giftDate: string;
  amountRaw: string;
  taxDeductible: boolean;
  notes: string;
}): ParseResult<{
  donor_name: string;
  donor_id_masked: string | null;
  gift_date: string;
  amount_nok: string;
  tax_deductible: boolean;
  notes: string | null;
}> {
  const donorName = input.donorName.trim();
  if (donorName === '') {
    return {
      ok: false,
      error: t('Skriv inn navn på giver.', 'Enter the donor name.'),
    };
  }
  const giftDate = input.giftDate.trim();
  if (giftDate === '') {
    return {
      ok: false,
      error: t('Velg gavedato.', 'Choose a gift date.'),
    };
  }
  const amount = parseFormDecimalField(input.amountRaw, 'gavebeløp', 'gift amount', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!amount.ok) return amount;
  if (amount.value.startsWith('-') || isZeroDecimal(amount.value)) {
    return {
      ok: false,
      error: t('Gavebeløpet må være større enn 0.', 'Gift amount must be greater than 0.'),
    };
  }
  return {
    ok: true,
    value: {
      donor_name: donorName,
      donor_id_masked: input.donorIdMasked.trim() || null,
      gift_date: giftDate,
      amount_nok: amount.value,
      tax_deductible: input.taxDeductible,
      notes: input.notes.trim() || null,
    },
  };
}

export function parseCrmDealForm(data: FormData): ParseResult<{
  title: string;
  stage: DealStage;
  value_nok: string;
  probability_percent: number | null;
  expected_close_date: string | null;
  party_id: number | null;
  contact_id: number | null;
  quote_id: number | null;
  notes: string | null;
}> {
  const title = String(data.get('title') ?? '').trim();
  if (title === '') {
    return {
      ok: false,
      error: t('Skriv inn en tittel på salgsmuligheten.', 'Enter a title for the sales opportunity.'),
    };
  }
  const val = parseFormDecimalField(
    String(data.get('value_nok') ?? ''),
    'verdi (kr)',
    'value (NOK)',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!val.ok) return val;
  const nonNegVal = normalizeNonNegative(val.value, '0.00');
  if (nonNegVal === null) {
    return {
      ok: false,
      error: t('Verdi (kr) kan ikke være negativ.', 'Value (NOK) cannot be negative.'),
    };
  }

  const rawProb = String(data.get('probability_percent') ?? '').trim();
  let probabilityPercent: number | null = null;
  if (rawProb !== '') {
    const parsedProb = Number(rawProb);
    if (!Number.isInteger(parsedProb) || parsedProb < 0 || parsedProb > 100) {
      return {
        ok: false,
        error: t(
          'Sannsynlighet må være et heltall mellom 0 og 100.',
          'Probability must be a whole number between 0 and 100.',
        ),
      };
    }
    probabilityPercent = parsedProb;
  }

  const rawStage = String(data.get('stage') ?? 'ny').trim();
  const stage: DealStage = (DEAL_STAGES as readonly string[]).includes(rawStage)
    ? (rawStage as DealStage)
    : 'ny';

  return {
    ok: true,
    value: {
      title,
      stage,
      value_nok: nonNegVal,
      probability_percent: probabilityPercent,
      expected_close_date: String(data.get('expected_close_date') ?? '').trim() || null,
      party_id: positiveIntId(data.get('party_id')),
      contact_id: positiveIntId(data.get('contact_id')),
      quote_id: positiveIntId(data.get('quote_id')),
      notes: String(data.get('notes') ?? '').trim() || null,
    },
  };
}

export function readMomskompForm(): ReturnType<typeof parseMomskompInputs> {
  return parseMomskompInputs({
    deductionsRaw: el<HTMLInputElement>('#mk-deductions').value,
    overrideRaw: el<HTMLInputElement>('#mk-override').value,
  });
}

export function readAssociationMemberForm(): ReturnType<typeof parseAssociationMemberDraft> {
  return parseAssociationMemberDraft({
    fullName: el<HTMLInputElement>('#mem-name').value,
    memberNumber: el<HTMLInputElement>('#mem-number').value,
    email: el<HTMLInputElement>('#mem-email').value,
    tierName: el<HTMLInputElement>('#mem-tier').value,
    annualDuesRaw: el<HTMLInputElement>('#mem-dues').value,
    joinedOn: el<HTMLInputElement>('#mem-joined').value,
  });
}

export function readDonorGiftForm(): ReturnType<typeof parseDonorGiftDraft> {
  return parseDonorGiftDraft({
    donorName: el<HTMLInputElement>('#gift-name').value,
    donorIdMasked: el<HTMLInputElement>('#gift-id').value,
    giftDate: el<HTMLInputElement>('#gift-date').value,
    amountRaw: el<HTMLInputElement>('#gift-amount').value,
    taxDeductible: el<HTMLInputElement>('#gift-deductible').checked,
    notes: el<HTMLInputElement>('#gift-notes').value,
  });
}
