/**
 * Payload parsers and validators for `/forening/` and `/crm/` numeric forms.
 */

import type { DealStage } from './api_erp';
import { el } from './dom';
import { t } from './i18n';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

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
  const override = parseOptionalFormDecimalField(
    input.overrideRaw,
    'manuelt grunnlag',
    'manual basis',
    { decimals: 2 },
  );
  if (!override.ok) return override;
  return { ok: true, value: { deductions: deductions.value, override: override.value } };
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
  const dues = parseFormDecimalField(input.annualDuesRaw, 'årskontingent', 'annual dues', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!dues.ok) return dues;
  return {
    ok: true,
    value: {
      full_name: input.fullName.trim(),
      member_number: input.memberNumber.trim() || null,
      email: input.email.trim() || null,
      tier_name: input.tierName.trim() || 'Ordinær',
      annual_dues_nok: dues.value,
      joined_on: input.joinedOn || null,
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
  const amount = parseFormDecimalField(input.amountRaw, 'gavebeløp', 'gift amount', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!amount.ok) return amount;
  return {
    ok: true,
    value: {
      donor_name: input.donorName.trim(),
      donor_id_masked: input.donorIdMasked.trim() || null,
      gift_date: input.giftDate,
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
  const val = parseFormDecimalField(
    String(data.get('value_nok') ?? ''),
    'verdi (kr)',
    'value (NOK)',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!val.ok) return val;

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

  const rawParty = String(data.get('party_id') ?? '');
  const rawContact = String(data.get('contact_id') ?? '');
  const rawQuote = String(data.get('quote_id') ?? '');

  return {
    ok: true,
    value: {
      title: String(data.get('title') ?? '').trim(),
      stage: String(data.get('stage') ?? 'ny') as DealStage,
      value_nok: val.value,
      probability_percent: probabilityPercent,
      expected_close_date: String(data.get('expected_close_date') ?? '').trim() || null,
      party_id: rawParty ? Number(rawParty) : null,
      contact_id: rawContact ? Number(rawContact) : null,
      quote_id: rawQuote ? Number(rawQuote) : null,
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
