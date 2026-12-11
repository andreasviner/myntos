/**
 * Typed API client for Batch 2F specialist modules:
 * - Group consolidation & advanced Norwegian tax (`konsern`)
 * - Associations & nonprofits (`forening`)
 * - Contract vault, property leases & control/HMS checklists (`avtaler`)
 * - Climate & ESG accounting (`klima`)
 *
 * Every request flows through `request`, `json`, and `requestBlob` from `./api`
 * so the frontend company-scope wall guards every call and binary download.
 */

import { json, request, requestBlob } from './api';

// ============================================================================
// 1. Konsern og avansert skatt
// ============================================================================

export type GroupMemberRole = 'mor' | 'datter';
export type AdvancedTaxScheduleKind =
  | 'skattefunn'
  | 'konsernbidrag'
  | 'rentebegrensning'
  | 'deltakerfastsetting';

export interface GroupMember {
  id: number;
  group_id: number;
  member_company_id: number;
  member_company_name: string;
  member_orgnr: string | null;
  ownership_percent: string;
  role: GroupMemberRole;
}

export interface CompanyGroup {
  id: number;
  company_id: number;
  name: string;
  description: string | null;
  created_at: string;
  members: GroupMember[];
}

export interface KonsernElimination {
  id: number;
  company_id: number;
  group_id: number;
  financial_year: number;
  account_number: string;
  description: string;
  debit: string;
  credit: string;
  created_at: string;
}

export interface AccountFigure {
  account_number: string;
  description: string;
  amount: string;
}

export interface ConsolidatedLine {
  key: string;
  label: string;
  kind: 'gruppe' | 'sum';
  sum_companies: string;
  eliminations: string;
  consolidated: string;
  accounts: AccountFigure[];
}

export interface ConsolidatedMemberSummary {
  company_id: number;
  company_name: string;
  orgnr: string | null;
  role: GroupMemberRole;
  ownership_percent: string;
  driftsinntekter: string;
  driftsresultat: string;
  arsresultat: string;
  sum_eiendeler: string;
  sum_egenkapital: string;
  sum_gjeld: string;
  minority_share_result: string;
  minority_share_equity: string;
}

export interface ConsolidatedReport {
  company_id: number;
  group_id: number;
  group_name: string;
  financial_year: number;
  members: ConsolidatedMemberSummary[];
  eliminations: KonsernElimination[];
  elimination_debit_total: string;
  elimination_credit_total: string;
  eliminations_balanced: boolean;
  result_lines: ConsolidatedLine[];
  balance_lines: ConsolidatedLine[];
  consolidated_result: string;
  majority_share_result: string;
  minority_share_result: string;
  consolidated_equity: string;
  majority_share_equity: string;
  minority_share_equity: string;
}

export interface SimpleReportLine {
  key: string;
  label: string;
  kind: 'gruppe' | 'sum';
  amount: string;
  accounts: AccountFigure[];
}

export interface MellombalanseReport {
  company_id: number;
  company_name: string;
  orgnr: string | null;
  start_date: string;
  as_of_date: string;
  voucher_count: number;
  last_entry: string | null;
  sum_eiendeler: string;
  sum_egenkapital: string;
  bundet_egenkapital: string;
  fri_egenkapital_estimat: string;
  sum_gjeld: string;
  resultat_ytd: string;
  result_lines: SimpleReportLine[];
  balance_lines: SimpleReportLine[];
}

export interface Rf1321Row {
  party_id: number;
  party_number: string;
  name: string;
  orgnr: string | null;
  address: string | null;
  total_excl_vat: string;
  voucher_count: number;
}

export interface Rf1321Report {
  company_id: number;
  financial_year: number;
  contractor_count: number;
  total_excl_vat: string;
  rows: Rf1321Row[];
}

export interface AdvancedTaxScheduleResponse {
  company_id: number;
  financial_year: number;
  schedule_kind: AdvancedTaxScheduleKind;
  saved: boolean;
  updated_at: string | null;
  data: {
    input: Record<string, unknown>;
    result: Record<string, unknown>;
  } | null;
}

export const listKonsernGroups = (companyId: number): Promise<CompanyGroup[]> =>
  request<CompanyGroup[]>(`/api/v1/companies/${companyId}/konsern/grupper`);

export const createKonsernGroup = (
  companyId: number,
  payload: { name: string; description?: string | null },
): Promise<CompanyGroup> =>
  json<CompanyGroup>(`/api/v1/companies/${companyId}/konsern/grupper`, 'POST', payload);

export const deleteKonsernGroup = (companyId: number, groupId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/konsern/grupper/${groupId}`, {
    method: 'DELETE',
  });

export const addKonsernGroupMember = (
  companyId: number,
  groupId: number,
  payload: { member_company_id: number; ownership_percent: string; role: GroupMemberRole },
): Promise<GroupMember> =>
  json<GroupMember>(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/medlemmer`,
    'POST',
    payload,
  );

export const removeKonsernGroupMember = (
  companyId: number,
  groupId: number,
  memberId: number,
): Promise<void> =>
  request<void>(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/medlemmer/${memberId}`,
    { method: 'DELETE' },
  );

export const listKonsernEliminations = (
  companyId: number,
  groupId: number,
  year?: number,
): Promise<KonsernElimination[]> => {
  const qs = year !== undefined ? `?aar=${year}` : '';
  return request<KonsernElimination[]>(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/elimineringer${qs}`,
  );
};

export const createKonsernElimination = (
  companyId: number,
  groupId: number,
  payload: {
    financial_year: number;
    account_number: string;
    description: string;
    debit: string;
    credit: string;
  },
): Promise<KonsernElimination> =>
  json<KonsernElimination>(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/elimineringer`,
    'POST',
    payload,
  );

export const deleteKonsernElimination = (
  companyId: number,
  groupId: number,
  eliminationId: number,
): Promise<void> =>
  request<void>(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/elimineringer/${eliminationId}`,
    { method: 'DELETE' },
  );

export const getKonsernConsolidation = (
  companyId: number,
  groupId: number,
  year: number,
): Promise<ConsolidatedReport> =>
  request<ConsolidatedReport>(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/konsolidering?aar=${year}`,
  );

export const downloadKonsernPdf = (
  companyId: number,
  groupId: number,
  year: number,
): Promise<Blob> =>
  requestBlob(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/konsolidering/pdf?aar=${year}`,
  );

export const downloadKonsernCsv = (
  companyId: number,
  groupId: number,
  year: number,
): Promise<Blob> =>
  requestBlob(
    `/api/v1/companies/${companyId}/konsern/grupper/${groupId}/konsolidering/csv?aar=${year}`,
  );

export const getMellombalanse = (
  companyId: number,
  cutoffDate?: string,
): Promise<MellombalanseReport> => {
  const qs = cutoffDate ? `?dato=${encodeURIComponent(cutoffDate)}` : '';
  return request<MellombalanseReport>(`/api/v1/companies/${companyId}/konsern/mellombalanse${qs}`);
};

export const downloadMellombalansePdf = (companyId: number, cutoffDate?: string): Promise<Blob> => {
  const qs = cutoffDate ? `?dato=${encodeURIComponent(cutoffDate)}` : '';
  return requestBlob(`/api/v1/companies/${companyId}/konsern/mellombalanse/pdf${qs}`);
};

export const getRf1321 = (companyId: number, year: number): Promise<Rf1321Report> =>
  request<Rf1321Report>(`/api/v1/companies/${companyId}/konsern/rf1321?aar=${year}`);

export const downloadRf1321Xml = (
  companyId: number,
  year: number,
  partyIds?: number[],
): Promise<Blob> => {
  const params = new URLSearchParams({ aar: String(year) });
  if (partyIds) {
    for (const pid of partyIds) params.append('party_ids', String(pid));
  }
  return requestBlob(`/api/v1/companies/${companyId}/konsern/rf1321/xml?${params.toString()}`);
};

export const getAdvancedTaxSchedule = (
  companyId: number,
  kind: AdvancedTaxScheduleKind,
  year: number,
): Promise<AdvancedTaxScheduleResponse> =>
  request<AdvancedTaxScheduleResponse>(
    `/api/v1/companies/${companyId}/konsern/skatteberegning/${kind}?aar=${year}`,
  );

export const saveAdvancedTaxSchedule = (
  companyId: number,
  kind: AdvancedTaxScheduleKind,
  financialYear: number,
  payload: Record<string, unknown>,
): Promise<AdvancedTaxScheduleResponse> =>
  json<AdvancedTaxScheduleResponse>(
    `/api/v1/companies/${companyId}/konsern/skatteberegning/${kind}`,
    'PUT',
    { financial_year: financialYear, payload },
  );

export const previewAdvancedTaxSchedule = (
  companyId: number,
  kind: AdvancedTaxScheduleKind,
  year: number,
  payload: Record<string, unknown>,
): Promise<AdvancedTaxScheduleResponse> =>
  json<AdvancedTaxScheduleResponse>(
    `/api/v1/companies/${companyId}/konsern/skatteberegning/${kind}/beregn?aar=${year}`,
    'POST',
    { payload },
  );

// ============================================================================
// 2. Lag og forening
// ============================================================================

export interface AssociationMember {
  id: number;
  company_id: number;
  member_number: string;
  full_name: string;
  email: string | null;
  party_id: number | null;
  tier_name: string;
  annual_dues_nok: string;
  joined_on: string;
  active: boolean;
  created_at: string;
}

export interface BatchDuesItem {
  member_id: number;
  member_number: string;
  full_name: string;
  party_id: number;
  document_id: number;
  amount_nok: string;
}

export interface BatchDuesResponse {
  company_id: number;
  year: number;
  created_count: number;
  skipped_count: number;
  total_amount_nok: string;
  items: BatchDuesItem[];
}

export interface DonorGift {
  id: number;
  company_id: number;
  donor_name: string;
  donor_id_masked: string | null;
  gift_date: string;
  amount_nok: string;
  tax_deductible: boolean;
  transaction_pk: number | null;
  notes: string | null;
  created_at: string;
}

export interface DonorSummary {
  donor_name: string;
  donor_id_masked: string | null;
  gift_count: number;
  total_given_nok: string;
  qualifies: boolean;
  reportable_amount_nok: string;
  deductible_capped_nok: string;
  missing_identifier_warning: boolean;
}

export interface GaveinnberetningReport {
  company_id: number;
  financial_year: number;
  min_threshold_nok: string;
  max_deduction_nok: string;
  total_gift_count: number;
  total_gifts_nok: string;
  qualifying_donor_count: number;
  total_reportable_nok: string;
  total_deductible_capped_nok: string;
  donors: DonorSummary[];
}

export interface MomskompensasjonReport {
  company_id: number;
  financial_year: number;
  ledger_operating_costs_nok: string;
  depreciation_excluded_nok: string;
  used_operating_costs_nok: string;
  deductions_nok: string;
  eligible_basis_nok: string;
  minimum_threshold_nok: string;
  meets_minimum_threshold: boolean;
  tier1_limit_nok: string;
  tier1_basis_nok: string;
  tier1_rate_percent: string;
  tier1_compensation_nok: string;
  tier2_basis_nok: string;
  tier2_rate_percent: string;
  tier2_compensation_nok: string;
  total_compensation_nok: string;
}

export const listAssociationMembers = (
  companyId: number,
  activeOnly = false,
): Promise<AssociationMember[]> =>
  request<AssociationMember[]>(
    `/api/v1/companies/${companyId}/forening/medlemmer${activeOnly ? '?kun_aktive=true' : ''}`,
  );

export const createAssociationMember = (
  companyId: number,
  payload: {
    full_name: string;
    member_number?: string | null;
    email?: string | null;
    tier_name?: string;
    annual_dues_nok: string;
    joined_on?: string | null;
    active?: boolean;
  },
): Promise<AssociationMember> =>
  json<AssociationMember>(`/api/v1/companies/${companyId}/forening/medlemmer`, 'POST', payload);

export const updateAssociationMember = (
  companyId: number,
  memberId: number,
  payload: {
    full_name?: string;
    email?: string | null;
    tier_name?: string;
    annual_dues_nok?: string;
    active?: boolean;
  },
): Promise<AssociationMember> =>
  json<AssociationMember>(
    `/api/v1/companies/${companyId}/forening/medlemmer/${memberId}`,
    'PATCH',
    payload,
  );

export const deleteAssociationMember = (companyId: number, memberId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/forening/medlemmer/${memberId}`, {
    method: 'DELETE',
  });

export const generateKontingentInvoices = (
  companyId: number,
  payload: { year: number; due_date?: string | null; note?: string | null },
): Promise<BatchDuesResponse> =>
  json<BatchDuesResponse>(
    `/api/v1/companies/${companyId}/forening/kontingent/fakturer`,
    'POST',
    payload,
  );

export const listDonorGifts = (companyId: number, year?: number): Promise<DonorGift[]> => {
  const qs = year !== undefined ? `?aar=${year}` : '';
  return request<DonorGift[]>(`/api/v1/companies/${companyId}/forening/gaver${qs}`);
};

export const createDonorGift = (
  companyId: number,
  payload: {
    donor_name: string;
    donor_id_masked?: string | null;
    gift_date: string;
    amount_nok: string;
    tax_deductible?: boolean;
    notes?: string | null;
  },
): Promise<DonorGift> =>
  json<DonorGift>(`/api/v1/companies/${companyId}/forening/gaver`, 'POST', payload);

export const deleteDonorGift = (companyId: number, giftId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/forening/gaver/${giftId}`, {
    method: 'DELETE',
  });

export const getGaveinnberetning = (
  companyId: number,
  year: number,
): Promise<GaveinnberetningReport> =>
  request<GaveinnberetningReport>(
    `/api/v1/companies/${companyId}/forening/gaveinnberetning?aar=${year}`,
  );

export const downloadGaveinnberetningCsv = (companyId: number, year: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/forening/gaveinnberetning/csv?aar=${year}`);

export const downloadGaveinnberetningXml = (companyId: number, year: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/forening/gaveinnberetning/xml?aar=${year}`);

export const getMomskompensasjon = (
  companyId: number,
  year: number,
  deductionsNok = '0.00',
  overrideCostsNok?: string | null,
): Promise<MomskompensasjonReport> => {
  const params = new URLSearchParams({
    aar: String(year),
    fradrag_nok: deductionsNok,
  });
  if (overrideCostsNok && overrideCostsNok.trim() !== '') {
    params.set('driftskostnader_nok', overrideCostsNok.trim());
  }
  return request<MomskompensasjonReport>(
    `/api/v1/companies/${companyId}/forening/momskompensasjon?${params.toString()}`,
  );
};

// ============================================================================
// 3. Avtaler, utleie og kontrollskjemaer
// ============================================================================

export type ContractKind =
  | 'leverandor'
  | 'kunde'
  | 'husleie'
  | 'forsikring'
  | 'lisens'
  | 'finans'
  | 'annet';
export type ContractStatus = 'aktiv' | 'utlop_snart' | 'oppsagt' | 'utlopt';
export type ChecklistKind = 'hms' | 'kvalitet' | 'sjekkliste' | 'avvik';
export type ChecklistStatus = 'apen' | 'godkjent' | 'avvik_lukket';
export type ChecklistItemResult = 'ok' | 'avvik' | 'ikke_relevant' | 'venter';

export interface CompanyContract {
  id: number;
  company_id: number;
  title: string;
  counterparty_name: string;
  party_id: number | null;
  contract_kind: ContractKind;
  start_date: string;
  end_date: string | null;
  notice_days: number;
  auto_renews: boolean;
  annual_value_nok: string | null;
  status: ContractStatus;
  notes: string | null;
  created_at: string;
}

export interface ContractAlert {
  contract_id: number;
  title: string;
  counterparty_name: string;
  contract_kind: ContractKind;
  end_date: string;
  notice_days: number;
  notice_deadline: string;
  days_until_notice: number;
  days_until_end: number;
  auto_renews: boolean;
  severity: 'forfalt' | 'haster' | 'snart';
}

export interface PropertyLease {
  id: number;
  company_id: number;
  property_name: string;
  unit_label: string;
  tenant_party_id: number;
  tenant_name: string;
  tenant_orgnr: string | null;
  start_date: string;
  end_date: string | null;
  monthly_rent_nok: string;
  monthly_shared_cost_nok: string;
  vat_applicable: boolean;
  deposit_amount_nok: string;
  deposit_account: string | null;
  cpi_base_index: string;
  last_adjusted_on: string | null;
  active: boolean;
  created_at: string;
}

export interface CpiAdjustmentResponse {
  company_id: number;
  lease_id: number;
  old_monthly_rent_nok: string;
  new_monthly_rent_nok: string;
  change_nok: string;
  change_percent: string;
  old_cpi_index: string;
  new_cpi_index: string;
  share_percent: string;
  adjustment_date: string;
  applied: boolean;
}

export interface RentInvoiceBatchResponse {
  company_id: number;
  year: number;
  month: number;
  created_count: number;
  total_net_nok: string;
  items: {
    lease_id: number;
    property_name: string;
    unit_label: string;
    tenant_party_id: number;
    tenant_name: string;
    document_id: number;
    tax_code: string;
    net_amount_nok: string;
  }[];
}

export interface ControlChecklistItem {
  id: number;
  checklist_id: number;
  prompt: string;
  result: ChecklistItemResult;
  comment: string | null;
  sort_order: number;
}

export interface ControlChecklist {
  id: number;
  company_id: number;
  checklist_kind: ChecklistKind;
  title: string;
  project_id: number | null;
  status: ChecklistStatus;
  signed_by_name: string | null;
  signed_at: string | null;
  created_at: string;
  items: ControlChecklistItem[];
}

export const listContracts = (companyId: number): Promise<CompanyContract[]> =>
  request<CompanyContract[]>(`/api/v1/companies/${companyId}/avtaler/kontrakter`);

export const listContractAlerts = (companyId: number, days = 90): Promise<ContractAlert[]> =>
  request<ContractAlert[]>(
    `/api/v1/companies/${companyId}/avtaler/kontrakter/varsler?dager=${days}`,
  );

export const createContract = (
  companyId: number,
  payload: {
    title: string;
    counterparty_name: string;
    contract_kind: ContractKind;
    start_date: string;
    end_date?: string | null;
    notice_days: number;
    auto_renews: boolean;
    annual_value_nok?: string | null;
    notes?: string | null;
  },
): Promise<CompanyContract> =>
  json<CompanyContract>(`/api/v1/companies/${companyId}/avtaler/kontrakter`, 'POST', payload);

export const updateContract = (
  companyId: number,
  contractId: number,
  payload: Partial<{
    title: string;
    counterparty_name: string;
    status: ContractStatus;
    end_date: string | null;
    notice_days: number;
    auto_renews: boolean;
    annual_value_nok: string | null;
    notes: string | null;
  }>,
): Promise<CompanyContract> =>
  json<CompanyContract>(
    `/api/v1/companies/${companyId}/avtaler/kontrakter/${contractId}`,
    'PATCH',
    payload,
  );

export const deleteContract = (companyId: number, contractId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/avtaler/kontrakter/${contractId}`, {
    method: 'DELETE',
  });

export const listPropertyLeases = (companyId: number): Promise<PropertyLease[]> =>
  request<PropertyLease[]>(`/api/v1/companies/${companyId}/avtaler/utleie`);

export const createPropertyLease = (
  companyId: number,
  payload: {
    property_name: string;
    unit_label: string;
    tenant_party_id: number;
    start_date: string;
    end_date?: string | null;
    monthly_rent_nok: string;
    monthly_shared_cost_nok?: string;
    vat_applicable?: boolean;
    deposit_amount_nok?: string;
    deposit_account?: string | null;
    cpi_base_index?: string;
  },
): Promise<PropertyLease> =>
  json<PropertyLease>(`/api/v1/companies/${companyId}/avtaler/utleie`, 'POST', payload);

export const deletePropertyLease = (companyId: number, leaseId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/avtaler/utleie/${leaseId}`, {
    method: 'DELETE',
  });

export const kpiAdjustPropertyLease = (
  companyId: number,
  leaseId: number,
  payload: { new_cpi_index: string; share_percent?: string; bruk: boolean },
): Promise<CpiAdjustmentResponse> =>
  json<CpiAdjustmentResponse>(
    `/api/v1/companies/${companyId}/avtaler/utleie/${leaseId}/kpi-justering`,
    'POST',
    payload,
  );

export const generateRentInvoices = (
  companyId: number,
  payload: { year: number; month: number; due_date?: string | null; lease_ids?: number[] },
): Promise<RentInvoiceBatchResponse> =>
  json<RentInvoiceBatchResponse>(
    `/api/v1/companies/${companyId}/avtaler/utleie/fakturer`,
    'POST',
    payload,
  );

export const listControlChecklists = (companyId: number): Promise<ControlChecklist[]> =>
  request<ControlChecklist[]>(`/api/v1/companies/${companyId}/avtaler/sjekklister`);

export const createControlChecklist = (
  companyId: number,
  payload: { title: string; checklist_kind: ChecklistKind; prompts: string[] },
): Promise<ControlChecklist> =>
  json<ControlChecklist>(`/api/v1/companies/${companyId}/avtaler/sjekklister`, 'POST', payload);

export const createHmsStarterChecklist = (
  companyId: number,
  payload: { title?: string | null } = {},
): Promise<ControlChecklist> =>
  json<ControlChecklist>(
    `/api/v1/companies/${companyId}/avtaler/sjekklister/hms-mal`,
    'POST',
    payload,
  );

export const updateControlChecklistItem = (
  companyId: number,
  checklistId: number,
  itemId: number,
  payload: { result: ChecklistItemResult; comment?: string | null },
): Promise<ControlChecklistItem> =>
  json<ControlChecklistItem>(
    `/api/v1/companies/${companyId}/avtaler/sjekklister/${checklistId}/punkter/${itemId}`,
    'PATCH',
    payload,
  );

export const signControlChecklist = (
  companyId: number,
  checklistId: number,
  payload: { signed_by_name: string; status: 'godkjent' | 'avvik_lukket' },
): Promise<ControlChecklist> =>
  json<ControlChecklist>(
    `/api/v1/companies/${companyId}/avtaler/sjekklister/${checklistId}/signere`,
    'POST',
    payload,
  );

export const deleteControlChecklist = (companyId: number, checklistId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/avtaler/sjekklister/${checklistId}`, {
    method: 'DELETE',
  });

// ============================================================================
// 4. Klimaregnskap og ESG
// ============================================================================

export type ClimateScope = 'scope_1' | 'scope_2' | 'scope_3';
export type ClimateActivityUnit =
  | 'kWh'
  | 'liter_diesel'
  | 'liter_bensin'
  | 'km_bil'
  | 'km_fly'
  | 'kg_co2e';

export interface SpendFactorSpec {
  account_from: number;
  account_to: number;
  scope: ClimateScope;
  category: string;
  category_label: string;
  kg_co2e_per_1000_nok: string;
  source_note: string;
}

export interface ActivityFactorSpec {
  unit: ClimateActivityUnit;
  label: string;
  default_scope: ClimateScope;
  default_category: string;
  kg_co2e_per_unit: string;
  source_note: string;
}

export interface ClimateFactorsCatalogue {
  company_id: number;
  spend_factors: SpendFactorSpec[];
  activity_factors: ActivityFactorSpec[];
}

export interface ClimateOverride {
  id: number;
  company_id: number;
  financial_year: number;
  scope: ClimateScope;
  category: string;
  description: string;
  activity_amount: string;
  activity_unit: ClimateActivityUnit;
  co2e_kg: string;
  created_at: string;
}

export interface SpendEmissionLine {
  account_number: string;
  account_description: string;
  scope: ClimateScope;
  category: string;
  category_label: string;
  spend_nok: string;
  factor_kg_per_1000_nok: string;
  co2e_kg: string;
}

export interface CategoryEmission {
  scope: ClimateScope;
  category: string;
  label: string;
  source: 'regnskap' | 'aktivitet' | 'kombinert';
  co2e_kg: string;
  share_percent: string;
}

export interface ClimateReport {
  company_id: number;
  financial_year: number;
  scope_1_kg: string;
  scope_2_kg: string;
  scope_3_kg: string;
  spend_based_kg: string;
  activity_based_kg: string;
  total_co2e_kg: string;
  total_co2e_tonnes: string;
  prior_year: number;
  prior_year_total_kg: string;
  yoy_change_kg: string;
  yoy_change_percent: string | null;
  revenue_nok: string;
  intensity_kg_per_mnok: string | null;
  spend_lines: SpendEmissionLine[];
  overrides: ClimateOverride[];
  categories: CategoryEmission[];
}

export const listClimateFactors = (companyId: number): Promise<ClimateFactorsCatalogue> =>
  request<ClimateFactorsCatalogue>(`/api/v1/companies/${companyId}/klima/faktorer`);

export const getClimateReport = (companyId: number, year: number): Promise<ClimateReport> =>
  request<ClimateReport>(`/api/v1/companies/${companyId}/klima/rapport?aar=${year}`);

export const createClimateOverride = (
  companyId: number,
  payload: {
    financial_year: number;
    scope: ClimateScope;
    category: string;
    description: string;
    activity_amount: string;
    activity_unit: ClimateActivityUnit;
    co2e_kg?: string | null;
  },
): Promise<ClimateOverride> =>
  json<ClimateOverride>(`/api/v1/companies/${companyId}/klima/aktiviteter`, 'POST', payload);

export const deleteClimateOverride = (companyId: number, overrideId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/klima/aktiviteter/${overrideId}`, {
    method: 'DELETE',
  });

export const downloadClimatePdf = (companyId: number, year: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/klima/pdf?aar=${year}`);

export const downloadClimateCsv = (companyId: number, year: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/klima/csv?aar=${year}`);
