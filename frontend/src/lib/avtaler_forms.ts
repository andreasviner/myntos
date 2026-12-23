/**
 * Payload parsers and validators for `/avtaler/` (contracts, leases, and KPI adjustments).
 *
 * Uses `number_parse.ts` so currency suffixes ("12 500 kr") and Norwegian thousands
 * grouping ("45.000") parse cleanly while invalid input surfaces an error instead of
 * silently saving `0.00`.
 */

import type { ContractKind } from './api_spesial';
import { el } from './dom';
import { parseFormDecimalField, parseOptionalFormDecimalField } from './number_parse';

export type ParseResult<T> = { ok: true; value: T } | { ok: false; error: string };

export function parseContractDraft(input: {
  title: string;
  counterpartyName: string;
  contractKind: ContractKind;
  startDate: string;
  endDate: string;
  noticeDaysRaw: string;
  autoRenews: boolean;
  annualValueRaw: string;
  notes: string;
}): ParseResult<{
  title: string;
  counterparty_name: string;
  contract_kind: ContractKind;
  start_date: string;
  end_date: string | null;
  notice_days: number;
  auto_renews: boolean;
  annual_value_nok: string | null;
  notes: string | null;
}> {
  const annual = parseOptionalFormDecimalField(
    input.annualValueRaw,
    'årlig beløp',
    'annual amount',
    { decimals: 2 },
  );
  if (!annual.ok) return annual;
  return {
    ok: true,
    value: {
      title: input.title.trim(),
      counterparty_name: input.counterpartyName.trim(),
      contract_kind: input.contractKind,
      start_date: input.startDate,
      end_date: input.endDate || null,
      notice_days: Number(input.noticeDaysRaw) || 0,
      auto_renews: input.autoRenews,
      annual_value_nok: annual.value,
      notes: input.notes.trim() || null,
    },
  };
}

export function parseLeaseDraft(input: {
  propertyName: string;
  unitLabel: string;
  tenantPartyId: number;
  startDate: string;
  monthlyRentRaw: string;
  monthlySharedCostRaw: string;
  vatApplicable: boolean;
  depositAmountRaw: string;
  depositAccount: string;
  cpiBaseIndexRaw: string;
}): ParseResult<{
  property_name: string;
  unit_label: string;
  tenant_party_id: number;
  start_date: string;
  monthly_rent_nok: string;
  monthly_shared_cost_nok: string;
  vat_applicable: boolean;
  deposit_amount_nok: string;
  deposit_account: string | null;
  cpi_base_index: string;
}> {
  const rent = parseFormDecimalField(input.monthlyRentRaw, 'månedlig husleie', 'monthly rent', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!rent.ok) return rent;
  const shared = parseFormDecimalField(
    input.monthlySharedCostRaw,
    'felleskostnader per måned',
    'monthly shared costs',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!shared.ok) return shared;
  const deposit = parseFormDecimalField(
    input.depositAmountRaw,
    'depositum',
    'deposit amount',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!deposit.ok) return deposit;
  const cpi = parseFormDecimalField(
    input.cpiBaseIndexRaw,
    'KPI-grunnindeks',
    'CPI base index',
    { decimals: 2, emptyAsZero: true, zeroValue: '0.00' },
  );
  if (!cpi.ok) return cpi;

  return {
    ok: true,
    value: {
      property_name: input.propertyName.trim(),
      unit_label: input.unitLabel.trim(),
      tenant_party_id: input.tenantPartyId,
      start_date: input.startDate,
      monthly_rent_nok: rent.value,
      monthly_shared_cost_nok: shared.value,
      vat_applicable: input.vatApplicable,
      deposit_amount_nok: deposit.value,
      deposit_account: input.depositAccount.trim() || null,
      cpi_base_index: cpi.value,
    },
  };
}

export function parseKpiAdjustmentDraft(input: {
  newCpiIndexRaw: string;
  sharePercentRaw: string;
  bruk: boolean;
}): ParseResult<{
  new_cpi_index: string;
  share_percent: string;
  bruk: boolean;
}> {
  const idx = parseFormDecimalField(input.newCpiIndexRaw, 'ny KPI-indeks', 'new CPI index', {
    decimals: 2,
    emptyAsZero: false,
  });
  if (!idx.ok) return idx;
  const share = parseFormDecimalField(
    input.sharePercentRaw,
    'justeringsandel (%)',
    'adjustment share (%)',
    { decimals: 2, emptyAsZero: true, zeroValue: '100.00' },
  );
  if (!share.ok) return share;
  return {
    ok: true,
    value: {
      new_cpi_index: idx.value,
      share_percent: share.value,
      bruk: input.bruk,
    },
  };
}

export function readContractFormFromDom(): ReturnType<typeof parseContractDraft> {
  return parseContractDraft({
    title: el<HTMLInputElement>('#ct-title').value,
    counterpartyName: el<HTMLInputElement>('#ct-cp').value,
    contractKind: el<HTMLSelectElement>('#ct-kind').value as ContractKind,
    startDate: el<HTMLInputElement>('#ct-start').value,
    endDate: el<HTMLInputElement>('#ct-end').value,
    noticeDaysRaw: el<HTMLInputElement>('#ct-notice').value,
    autoRenews: el<HTMLInputElement>('#ct-autorenew').checked,
    annualValueRaw: el<HTMLInputElement>('#ct-value').value,
    notes: el<HTMLInputElement>('#ct-notes').value,
  });
}

export function readLeaseFormFromDom(): ReturnType<typeof parseLeaseDraft> {
  return parseLeaseDraft({
    propertyName: el<HTMLInputElement>('#ls-prop').value,
    unitLabel: el<HTMLInputElement>('#ls-unit').value,
    tenantPartyId: Number(el<HTMLSelectElement>('#ls-tenant').value),
    startDate: el<HTMLInputElement>('#ls-start').value,
    monthlyRentRaw: el<HTMLInputElement>('#ls-rent').value,
    monthlySharedCostRaw: el<HTMLInputElement>('#ls-shared').value,
    vatApplicable: el<HTMLInputElement>('#ls-vat').checked,
    depositAmountRaw: el<HTMLInputElement>('#ls-deposit').value,
    depositAccount: el<HTMLInputElement>('#ls-dep-acc').value,
    cpiBaseIndexRaw: el<HTMLInputElement>('#ls-cpi').value,
  });
}

export function readKpiFormFromDom(bruk: boolean): ReturnType<typeof parseKpiAdjustmentDraft> {
  return parseKpiAdjustmentDraft({
    newCpiIndexRaw: el<HTMLInputElement>('#kpi-new-idx').value,
    sharePercentRaw: el<HTMLInputElement>('#kpi-share').value,
    bruk,
  });
}
