/**
 * Payload parsers and validators for `/konsern/` forms.
 *
 * Uses `number_parse.ts` so currency suffixes ("12 500 kr") and Norwegian thousands
 * dots ("45.000") parse consistently while unreadable text is rejected rather than
 * silently turning into `0.00`.
 */

import type { GroupMemberRole } from './api_spesial';
import { el } from './dom';
import { t } from './i18n';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

export function parseKonsernMemberDraft(input: {
  memberCompanyId: number;
  role: GroupMemberRole;
  ownershipRaw: string;
}): ParseResult<{
  member_company_id: number;
  role: GroupMemberRole;
  ownership_percent: string;
}> {
  if (!Number.isInteger(input.memberCompanyId) || input.memberCompanyId <= 0) {
    return {
      ok: false,
      error: t('Velg et selskap å legge til i konsernet.', 'Select a company to add to the group.'),
    };
  }
  const ownership = parseFormDecimalField(input.ownershipRaw, 'eierandel (%)', 'ownership (%)', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!ownership.ok) return ownership;
  return {
    ok: true,
    value: {
      member_company_id: input.memberCompanyId,
      role: input.role,
      ownership_percent: ownership.value,
    },
  };
}

export function parseKonsernEliminationDraft(input: {
  financialYear: number;
  accountNumber: string;
  description: string;
  debitRaw: string;
  creditRaw: string;
}): ParseResult<{
  financial_year: number;
  account_number: string;
  description: string;
  debit: string;
  credit: string;
}> {
  const debit = parseFormDecimalField(input.debitRaw, 'debet', 'debit', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!debit.ok) return debit;
  const credit = parseFormDecimalField(input.creditRaw, 'kredit', 'credit', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!credit.ok) return credit;
  return {
    ok: true,
    value: {
      financial_year: input.financialYear,
      account_number: input.accountNumber.trim(),
      description: input.description.trim(),
      debit: debit.value,
      credit: credit.value,
    },
  };
}

export function parseSkattefunnDraft(input: {
  projectNumber: string;
  projectName: string;
  internalHoursRaw: string;
  employeeCountRaw: string;
  internalHourlyRateRaw: string;
  externalRdCostsRaw: string;
  otherDirectCostsRaw: string;
  publicGrantsRaw: string;
}): ParseResult<{
  project_number: string;
  project_name: string;
  internal_hours: string;
  employee_count: number;
  internal_hourly_rate: string;
  external_rd_costs: string;
  other_direct_costs: string;
  public_grants: string;
}> {
  const hours = parseFormDecimalField(input.internalHoursRaw, 'egne timer', 'internal hours', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!hours.ok) return hours;
  const rate = parseFormDecimalField(input.internalHourlyRateRaw, 'timesats', 'hourly rate', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!rate.ok) return rate;
  const ext = parseFormDecimalField(
    input.externalRdCostsRaw,
    'eksterne FoU-kostnader',
    'external R&D costs',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!ext.ok) return ext;
  const other = parseFormDecimalField(
    input.otherDirectCostsRaw,
    'andre direkte kostnader',
    'other direct costs',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!other.ok) return other;
  const grants = parseFormDecimalField(
    input.publicGrantsRaw,
    'offentlige tilskudd',
    'public grants',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!grants.ok) return grants;
  const rawHeadcount = input.employeeCountRaw.trim();
  const employeeCount = Number(rawHeadcount);
  if (rawHeadcount === '' || !Number.isInteger(employeeCount) || employeeCount < 1) {
    return {
      ok: false,
      error: t(
        'Antall ansatte på prosjektet må være et heltall på minst 1.',
        'Number of employees on the project must be an integer of at least 1.',
      ),
    };
  }
  return {
    ok: true,
    value: {
      project_number: input.projectNumber.trim(),
      project_name: input.projectName.trim(),
      internal_hours: hours.value,
      employee_count: employeeCount,
      internal_hourly_rate: rate.value,
      external_rd_costs: ext.value,
      other_direct_costs: other.value,
      public_grants: grants.value,
    },
  };
}

export function parseKonsernbidragDraft(input: {
  direction: string;
  counterpartyName: string;
  amountRaw: string;
  withTaxEffect: boolean;
  ownershipOver90: boolean;
  giverIncomeRaw: string;
}): ParseResult<{
  direction: string;
  counterparty_name: string;
  amount_nok: string;
  with_tax_effect: boolean;
  ownership_over_90_percent: boolean;
  giver_taxable_income_before: string | null;
}> {
  const amount = parseFormDecimalField(input.amountRaw, 'beløp', 'amount', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!amount.ok) return amount;
  const giverIncome = parseOptionalFormDecimalField(
    input.giverIncomeRaw,
    'givers skattepliktige inntekt før bidrag',
    'giver taxable income before contribution',
    { decimals: 2 },
  );
  if (!giverIncome.ok) return giverIncome;
  return {
    ok: true,
    value: {
      direction: input.direction,
      counterparty_name: input.counterpartyName.trim(),
      amount_nok: amount.value,
      with_tax_effect: input.withTaxEffect,
      ownership_over_90_percent: input.ownershipOver90,
      giver_taxable_income_before: giverIncome.value,
    },
  };
}

export function parseRentebegrensningDraft(input: {
  isInGroup: boolean;
  netInterestRaw: string;
  relatedInterestRaw: string;
  taxEbitdaRaw: string;
  equityCompanyRaw: string;
  equityGroupRaw: string;
}): ParseResult<{
  is_in_group: boolean;
  net_interest_expense_nok: string;
  related_party_net_interest_nok: string;
  tax_ebitda_nok: string;
  equity_ratio_company_percent: string | null;
  equity_ratio_group_percent: string | null;
}> {
  const netInt = parseFormDecimalField(
    input.netInterestRaw,
    'netto rentekostnader',
    'net interest expense',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!netInt.ok) return netInt;
  const relInt = parseFormDecimalField(
    input.relatedInterestRaw,
    'netto renter til nærstående',
    'related-party net interest',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!relInt.ok) return relInt;
  const ebitda = parseFormDecimalField(input.taxEbitdaRaw, 'skattemessig EBITDA', 'tax EBITDA', {
    decimals: 2,
    emptyAsZero: true,
    zeroValue: '0.00',
  });
  if (!ebitda.ok) return ebitda;
  const eqCo = parseOptionalFormDecimalField(
    input.equityCompanyRaw,
    'egenkapitalandel selskap (%)',
    'company equity ratio (%)',
    { decimals: 2 },
  );
  if (!eqCo.ok) return eqCo;
  const eqGrp = parseOptionalFormDecimalField(
    input.equityGroupRaw,
    'egenkapitalandel konsern (%)',
    'group equity ratio (%)',
    { decimals: 2 },
  );
  if (!eqGrp.ok) return eqGrp;
  return {
    ok: true,
    value: {
      is_in_group: input.isInGroup,
      net_interest_expense_nok: netInt.value,
      related_party_net_interest_nok: relInt.value,
      tax_ebitda_nok: ebitda.value,
      equity_ratio_company_percent: eqCo.value,
      equity_ratio_group_percent: eqGrp.value,
    },
  };
}

export interface DeltakerPartnerInput {
  name: string;
  ownershipRaw: string;
  withdrawalsRaw: string;
  shieldingRaw: string;
}

export function parseDeltakerDraft(input: {
  companyResultRaw: string;
  companyWealthRaw: string;
  shieldingRateRaw: string;
  partners: DeltakerPartnerInput[];
}): ParseResult<{
  company_taxable_result_nok: string;
  company_net_wealth_nok: string;
  shielding_rate_percent: string;
  partners: Array<{
    name: string;
    ownership_percent: string;
    withdrawals_nok: string;
    shielding_basis_nok: string;
  }>;
}> {
  const result = parseFormDecimalField(
    input.companyResultRaw,
    'skattepliktig resultat',
    'taxable result',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!result.ok) return result;
  const wealth = parseFormDecimalField(
    input.companyWealthRaw,
    'netto formue',
    'net wealth',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!wealth.ok) return wealth;
  const rate = parseFormDecimalField(
    input.shieldingRateRaw,
    'skjermingsrente (%)',
    'shielding rate (%)',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!rate.ok) return rate;

  const partners = [];
  for (let i = 0; i < input.partners.length; i += 1) {
    const p = input.partners[i]!;
    const idx = i + 1;
    const pct = parseFormDecimalField(
      p.ownershipRaw,
      `eierandel for deltaker ${idx}`,
      `ownership share for partner ${idx}`,
      { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
    );
    if (!pct.ok) return pct;
    const wd = parseFormDecimalField(
      p.withdrawalsRaw,
      `utdeling for deltaker ${idx}`,
      `withdrawals for partner ${idx}`,
      { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
    );
    if (!wd.ok) return wd;
    const sh = parseFormDecimalField(
      p.shieldingRaw,
      `skjermingsgrunnlag for deltaker ${idx}`,
      `shielding basis for partner ${idx}`,
      { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
    );
    if (!sh.ok) return sh;
    partners.push({
      name: p.name.trim(),
      ownership_percent: pct.value,
      withdrawals_nok: wd.value,
      shielding_basis_nok: sh.value,
    });
  }
  return {
    ok: true,
    value: {
      company_taxable_result_nok: result.value,
      company_net_wealth_nok: wealth.value,
      shielding_rate_percent: rate.value,
      partners,
    },
  };
}

export function readKonsernMemberForm(): ReturnType<typeof parseKonsernMemberDraft> {
  return parseKonsernMemberDraft({
    memberCompanyId: Number(el<HTMLSelectElement>('#mem-company-select').value),
    role: el<HTMLSelectElement>('#mem-role').value as GroupMemberRole,
    ownershipRaw: el<HTMLInputElement>('#mem-ownership').value,
  });
}

export function readKonsernEliminationForm(
  financialYear: number,
): ReturnType<typeof parseKonsernEliminationDraft> {
  return parseKonsernEliminationDraft({
    financialYear,
    accountNumber: el<HTMLInputElement>('#elim-account').value,
    description: el<HTMLInputElement>('#elim-desc').value,
    debitRaw: el<HTMLInputElement>('#elim-debit').value,
    creditRaw: el<HTMLInputElement>('#elim-credit').value,
  });
}

export function readSkattefunnForm(): ReturnType<typeof parseSkattefunnDraft> {
  return parseSkattefunnDraft({
    projectNumber: el<HTMLInputElement>('#sf-number').value,
    projectName: el<HTMLInputElement>('#sf-name').value,
    internalHoursRaw: el<HTMLInputElement>('#sf-hours').value,
    employeeCountRaw: el<HTMLInputElement>('#sf-headcount').value,
    internalHourlyRateRaw: el<HTMLInputElement>('#sf-rate').value,
    externalRdCostsRaw: el<HTMLInputElement>('#sf-external').value,
    otherDirectCostsRaw: el<HTMLInputElement>('#sf-other').value,
    publicGrantsRaw: el<HTMLInputElement>('#sf-grants').value,
  });
}

export function readKonsernbidragForm(): ReturnType<typeof parseKonsernbidragDraft> {
  return parseKonsernbidragDraft({
    direction: el<HTMLSelectElement>('#kb-direction').value,
    counterpartyName: el<HTMLInputElement>('#kb-counterparty').value,
    amountRaw: el<HTMLInputElement>('#kb-amount').value,
    withTaxEffect: el<HTMLInputElement>('#kb-tax-effect').checked,
    ownershipOver90: el<HTMLInputElement>('#kb-own90').checked,
    giverIncomeRaw: el<HTMLInputElement>('#kb-giver-income').value,
  });
}

export function readRentebegrensningForm(): ReturnType<typeof parseRentebegrensningDraft> {
  return parseRentebegrensningDraft({
    isInGroup: el<HTMLInputElement>('#rb-in-group').checked,
    netInterestRaw: el<HTMLInputElement>('#rb-net-interest').value,
    relatedInterestRaw: el<HTMLInputElement>('#rb-related-interest').value,
    taxEbitdaRaw: el<HTMLInputElement>('#rb-ebitda').value,
    equityCompanyRaw: el<HTMLInputElement>('#rb-eq-co').value,
    equityGroupRaw: el<HTMLInputElement>('#rb-eq-grp').value,
  });
}

export function readDeltakerForm(): ReturnType<typeof parseDeltakerDraft> {
  const rows = Array.from(document.querySelectorAll<HTMLElement>('#dk-partners-list .partner-row'));
  return parseDeltakerDraft({
    companyResultRaw: el<HTMLInputElement>('#dk-result').value,
    companyWealthRaw: el<HTMLInputElement>('#dk-wealth').value,
    shieldingRateRaw: el<HTMLInputElement>('#dk-shield-rate').value,
    partners: rows.map((row) => ({
      name: row.querySelector<HTMLInputElement>('.dk-p-name')?.value ?? '',
      ownershipRaw: row.querySelector<HTMLInputElement>('.dk-p-pct')?.value ?? '0',
      withdrawalsRaw: row.querySelector<HTMLInputElement>('.dk-p-withdrawals')?.value ?? '0',
      shieldingRaw: row.querySelector<HTMLInputElement>('.dk-p-shield')?.value ?? '0',
    })),
  });
}
