/**
 * Typed API client for Batch 2E ERP modules:
 * - Inventory, Purchasing & Logistics (`lager og logistikk`, #56)
 * - CRM & Sales Pipeline (`CRM og salgspipeline`, #86)
 * - Shift Scheduling (`vaktplan`) & Consultancy Capacity Planning (#67)
 *
 * Every request flows through `request`, `json`, and `requestBlob` from `./api`
 * so the company-scope wall protects every call and binary PDF download without
 * touching shared `api.ts`.
 */

import { json, request, requestBlob } from './api';

// =============================================================================
// 1. Inventory, Purchasing & Logistics (Lager og innkjøp)
// =============================================================================

export type ValuationMethod = 'vektet_snitt' | 'fifo';
export type MovementKind = 'mottak' | 'uttak' | 'salg' | 'justering' | 'telling' | 'overforing';
export type PurchaseOrderStatus =
  | 'utkast'
  | 'sendt'
  | 'delvis_mottatt'
  | 'mottatt'
  | 'kansellert';

export interface Warehouse {
  id: number;
  company_id: number;
  code: string;
  name: string;
  address: string | null;
  is_default: boolean;
  active: boolean;
  created_at: string;
}

export interface CreateWarehousePayload {
  code: string;
  name: string;
  address?: string | null;
  is_default?: boolean;
  active?: boolean;
}

export interface UpdateWarehousePayload {
  code?: string;
  name?: string;
  address?: string | null;
  is_default?: boolean;
  active?: boolean;
}

export interface StockItemSettings {
  id: number;
  company_id: number;
  product_id: number;
  product_number: string;
  product_name: string;
  track_stock: boolean;
  valuation_method: ValuationMethod;
  reorder_point: string;
  barcode: string | null;
  sku_location: string | null;
  updated_at: string;
}

export interface UpsertStockItemSettingsPayload {
  track_stock?: boolean;
  valuation_method?: ValuationMethod;
  reorder_point?: string;
  barcode?: string | null;
  sku_location?: string | null;
}

export interface StockLevelRow {
  warehouse_id: number;
  warehouse_code: string;
  warehouse_name: string;
  product_id: number;
  product_number: string;
  product_name: string;
  unit: string;
  track_stock: boolean;
  valuation_method: ValuationMethod;
  on_hand_qty: string;
  reorder_point: string;
  below_reorder: boolean;
  unit_cost: string;
  inventory_value_nok: string;
  barcode: string | null;
  sku_location: string | null;
  last_moved_on: string | null;
}

export interface StockOverview {
  company_id: number;
  warehouse_count: number;
  tracked_sku_count: number;
  low_stock_count: number;
  total_inventory_value_nok: string;
  rows: StockLevelRow[];
}

export interface StockMovement {
  id: number;
  company_id: number;
  warehouse_id: number;
  warehouse_code: string;
  warehouse_name: string;
  product_id: number;
  product_number: string;
  product_name: string;
  movement_kind: MovementKind;
  quantity_delta: string;
  unit_cost: string;
  reference: string | null;
  purchase_order_id: number | null;
  sales_document_id: number | null;
  batch_number: string | null;
  moved_on: string;
  created_by_user_id: number | null;
  created_at: string;
}

export interface CreateStockMovementPayload {
  warehouse_id: number;
  product_id: number;
  movement_kind: MovementKind;
  quantity_delta: string;
  unit_cost?: string;
  moved_on: string;
  reference?: string | null;
  batch_number?: string | null;
}

export interface TransferStockPayload {
  from_warehouse_id: number;
  to_warehouse_id: number;
  product_id: number;
  quantity: string;
  moved_on: string;
  reference?: string | null;
  batch_number?: string | null;
}

export interface TransferStockResponse {
  company_id: number;
  outgoing: StockMovement;
  incoming: StockMovement;
}

export interface PurchaseOrderLineInput {
  product_id?: number | null;
  description: string;
  ordered_qty: string;
  unit_price: string;
  tax_code?: string;
}

export interface PurchaseOrderLine {
  id: number;
  line_no: number;
  product_id: number | null;
  product_number: string | null;
  description: string;
  ordered_qty: string;
  received_qty: string;
  remaining_qty: string;
  unit_price: string;
  tax_code: string;
  line_total: string;
}

export interface PurchaseOrder {
  id: number;
  company_id: number;
  po_number: number;
  supplier_id: number;
  supplier_name: string;
  warehouse_id: number;
  warehouse_code: string;
  warehouse_name: string;
  status: PurchaseOrderStatus;
  order_date: string;
  expected_date: string | null;
  currency: string;
  notes: string | null;
  net_total: string;
  created_by_user_id: number | null;
  created_at: string;
  lines: PurchaseOrderLine[];
}

export interface CreatePurchaseOrderPayload {
  supplier_id: number;
  warehouse_id: number;
  order_date: string;
  expected_date?: string | null;
  currency?: string;
  notes?: string | null;
  lines: PurchaseOrderLineInput[];
}

export interface ReceivePurchaseOrderPayload {
  received_on: string;
  lines: Array<{ line_id: number; receive_qty: string; unit_cost?: string | null }>;
  reference?: string | null;
  batch_number?: string | null;
}

export interface ReceivePurchaseOrderResponse {
  company_id: number;
  purchase_order: PurchaseOrder;
  movements: StockMovement[];
}

export interface StocktakePayload {
  warehouse_id: number;
  counted_on: string;
  items: Array<{ product_id: number; counted_qty: string; unit_cost_override?: string | null }>;
  reference?: string | null;
  post_to_ledger: boolean;
  confirm_ledger_reconciliation?: boolean;
}

export interface StocktakeLineResult {
  product_id: number;
  product_number: string;
  product_name: string;
  unit: string;
  book_qty: string;
  counted_qty: string;
  variance_qty: string;
  unit_cost: string;
  book_value_nok: string;
  counted_value_nok: string;
  variance_value_nok: string;
  movement_id: number | null;
}

export interface StocktakeResponse {
  company_id: number;
  warehouse_id: number;
  warehouse_name: string;
  counted_on: string;
  reference: string;
  lines: StocktakeLineResult[];
  total_book_value_nok: string;
  total_counted_value_nok: string;
  total_variance_value_nok: string;
  posted_to_ledger: boolean;
  voucher_id: number | null;
  voucher_no: string | null;
  journal_id: string | null;
  count_id: number;
}

export interface StockCountLine {
  product_id: number;
  product_number: string;
  product_name: string;
  unit: string;
  book_qty: string;
  counted_qty: string;
  unit_cost: string;
  counted_value_nok: string;
  valuation: 'vektet_snitt' | 'fifo' | 'oppgitt';
}

/** The list from one stocktake, as it was on the day. */
export interface StockCount {
  id: number;
  company_id: number;
  warehouse_id: number | null;
  warehouse_name: string;
  counted_on: string;
  reference: string;
  counted_by: string | null;
  created_at: string;
  lines: StockCountLine[];
  book_value_nok: string;
  counted_value_nok: string;
  voucher_id: number | null;
  voucher_no: string | null;
  reversed: boolean;
}

export const getLagerOverview = (
  companyId: number,
  params?: { warehouse_id?: number; low_stock_only?: boolean },
): Promise<StockOverview> => {
  const qs = new URLSearchParams();
  if (params?.warehouse_id !== undefined) qs.set('warehouse_id', String(params.warehouse_id));
  if (params?.low_stock_only) qs.set('low_stock_only', 'true');
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<StockOverview>(`/api/v1/companies/${companyId}/lager/oversikt${suffix}`);
};

export const listWarehouses = (companyId: number, activeOnly = false): Promise<Warehouse[]> =>
  request<Warehouse[]>(
    `/api/v1/companies/${companyId}/lager/lagre${activeOnly ? '?active_only=true' : ''}`,
  );

export const createWarehouse = (
  companyId: number,
  payload: CreateWarehousePayload,
): Promise<Warehouse> => json<Warehouse>(`/api/v1/companies/${companyId}/lager/lagre`, 'POST', payload);

export const updateWarehouse = (
  companyId: number,
  warehouseId: number,
  payload: UpdateWarehousePayload,
): Promise<Warehouse> =>
  json<Warehouse>(`/api/v1/companies/${companyId}/lager/lagre/${warehouseId}`, 'PATCH', payload);

export const deleteWarehouse = (companyId: number, warehouseId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/lager/lagre/${warehouseId}`, { method: 'DELETE' });

export const upsertStockSettings = (
  companyId: number,
  productId: number,
  payload: UpsertStockItemSettingsPayload,
): Promise<StockItemSettings> =>
  json<StockItemSettings>(
    `/api/v1/companies/${companyId}/lager/innstillinger/${productId}`,
    'PUT',
    payload,
  );

export const createStockMovement = (
  companyId: number,
  payload: CreateStockMovementPayload,
): Promise<StockMovement> =>
  json<StockMovement>(`/api/v1/companies/${companyId}/lager/bevegelser`, 'POST', payload);

export const transferStock = (
  companyId: number,
  payload: TransferStockPayload,
): Promise<TransferStockResponse> =>
  json<TransferStockResponse>(`/api/v1/companies/${companyId}/lager/overforing`, 'POST', payload);

export const runStocktake = (
  companyId: number,
  payload: StocktakePayload,
): Promise<StocktakeResponse> =>
  json<StocktakeResponse>(`/api/v1/companies/${companyId}/lager/varetelling`, 'POST', payload);

export const listStockCounts = (companyId: number): Promise<StockCount[]> =>
  request<StockCount[]>(`/api/v1/companies/${companyId}/lager/varetelling`);

export const listPurchaseOrders = (
  companyId: number,
  params?: { status?: PurchaseOrderStatus; supplier_id?: number },
): Promise<PurchaseOrder[]> => {
  const qs = new URLSearchParams();
  if (params?.status) qs.set('status', params.status);
  if (params?.supplier_id !== undefined) qs.set('supplier_id', String(params.supplier_id));
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<PurchaseOrder[]>(`/api/v1/companies/${companyId}/lager/innkjopsordrer${suffix}`);
};

export const createPurchaseOrder = (
  companyId: number,
  payload: CreatePurchaseOrderPayload,
): Promise<PurchaseOrder> =>
  json<PurchaseOrder>(`/api/v1/companies/${companyId}/lager/innkjopsordrer`, 'POST', payload);

export const updatePurchaseOrderStatus = (
  companyId: number,
  poId: number,
  statusValue: 'sendt' | 'kansellert',
): Promise<PurchaseOrder> =>
  json<PurchaseOrder>(
    `/api/v1/companies/${companyId}/lager/innkjopsordrer/${poId}/status`,
    'POST',
    { status: statusValue },
  );

export const receivePurchaseOrder = (
  companyId: number,
  poId: number,
  payload: ReceivePurchaseOrderPayload,
): Promise<ReceivePurchaseOrderResponse> =>
  json<ReceivePurchaseOrderResponse>(
    `/api/v1/companies/${companyId}/lager/innkjopsordrer/${poId}/mottak`,
    'POST',
    payload,
  );

export const fetchPurchaseOrderPdf = (companyId: number, poId: number): Promise<Blob> =>
  requestBlob(`/api/v1/companies/${companyId}/lager/innkjopsordrer/${poId}/pdf`);

export const fetchPickListPdf = (
  companyId: number,
  warehouseId: number,
  reference?: string,
): Promise<Blob> => {
  const qs = reference ? `?reference=${encodeURIComponent(reference)}` : '';
  return requestBlob(`/api/v1/companies/${companyId}/lager/lagre/${warehouseId}/plukkliste/pdf${qs}`);
};

// =============================================================================
// 2. CRM & Sales Pipeline (CRM og salgspipeline)
// =============================================================================

export type DealStage = 'ny' | 'kontaktet' | 'tilbud_sendt' | 'forhandling' | 'vunnet' | 'tapt';
export type ActivityKind = 'samtale' | 'mote' | 'epost' | 'notat' | 'oppgave';

export interface PartyContact {
  id: number;
  company_id: number;
  party_id: number;
  party_name: string;
  party_type: string;
  full_name: string;
  role_title: string | null;
  email: string | null;
  phone: string | null;
  is_primary: boolean;
  notes: string | null;
  created_at: string;
}

export interface CreatePartyContactPayload {
  party_id: number;
  full_name: string;
  role_title?: string | null;
  email?: string | null;
  phone?: string | null;
  is_primary?: boolean;
  notes?: string | null;
}

export interface CrmDeal {
  id: number;
  company_id: number;
  party_id: number | null;
  party_name: string | null;
  contact_id: number | null;
  contact_name: string | null;
  title: string;
  stage: DealStage;
  value_nok: string;
  probability_percent: number;
  weighted_value_nok: string;
  expected_close_date: string | null;
  quote_id: number | null;
  quote_number: string | null;
  owner_user_id: number | null;
  lost_reason: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateCrmDealPayload {
  title: string;
  stage?: DealStage;
  value_nok?: string;
  probability_percent?: number | null;
  expected_close_date?: string | null;
  party_id?: number | null;
  contact_id?: number | null;
  quote_id?: number | null;
  lost_reason?: string | null;
  notes?: string | null;
}

export interface UpdateCrmDealPayload {
  title?: string;
  stage?: DealStage;
  value_nok?: string;
  probability_percent?: number;
  expected_close_date?: string | null;
  party_id?: number | null;
  contact_id?: number | null;
  quote_id?: number | null;
  lost_reason?: string | null;
  notes?: string | null;
}

export interface PipelineStageSummary {
  stage: DealStage;
  deal_count: number;
  total_value_nok: string;
  weighted_value_nok: string;
}

export interface PipelineSummary {
  company_id: number;
  stages: PipelineStageSummary[];
  open_deal_count: number;
  open_pipeline_value_nok: string;
  open_weighted_value_nok: string;
  won_deal_count: number;
  won_value_nok: string;
  lost_deal_count: number;
  win_rate_percent: string | null;
  overdue_activities_count: number;
  upcoming_activities_count: number;
}

export interface CrmActivity {
  id: number;
  company_id: number;
  party_id: number | null;
  party_name: string | null;
  deal_id: number | null;
  deal_title: string | null;
  activity_kind: ActivityKind;
  subject: string;
  body: string | null;
  due_date: string | null;
  completed: boolean;
  completed_at: string | null;
  created_by_user_id: number | null;
  created_at: string;
}

export interface CreateCrmActivityPayload {
  activity_kind: ActivityKind;
  subject: string;
  body?: string | null;
  party_id?: number | null;
  deal_id?: number | null;
  due_date?: string | null;
  completed?: boolean;
}

export const getCrmPipelineSummary = (companyId: number): Promise<PipelineSummary> =>
  request<PipelineSummary>(`/api/v1/companies/${companyId}/crm/pipeline`);

export const listCrmContacts = (
  companyId: number,
  params?: { party_id?: number; sok?: string },
): Promise<PartyContact[]> => {
  const qs = new URLSearchParams();
  if (params?.party_id !== undefined) qs.set('party_id', String(params.party_id));
  if (params?.sok) qs.set('sok', params.sok);
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<PartyContact[]>(`/api/v1/companies/${companyId}/crm/kontakter${suffix}`);
};

export const createCrmContact = (
  companyId: number,
  payload: CreatePartyContactPayload,
): Promise<PartyContact> =>
  json<PartyContact>(`/api/v1/companies/${companyId}/crm/kontakter`, 'POST', payload);

export const deleteCrmContact = (companyId: number, contactId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/crm/kontakter/${contactId}`, { method: 'DELETE' });

export const listCrmDeals = (
  companyId: number,
  params?: { stage?: DealStage; party_id?: number; sok?: string },
): Promise<CrmDeal[]> => {
  const qs = new URLSearchParams();
  if (params?.stage) qs.set('stage', params.stage);
  if (params?.party_id !== undefined) qs.set('party_id', String(params.party_id));
  if (params?.sok) qs.set('sok', params.sok);
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<CrmDeal[]>(`/api/v1/companies/${companyId}/crm/muligheter${suffix}`);
};

export const createCrmDeal = (
  companyId: number,
  payload: CreateCrmDealPayload,
): Promise<CrmDeal> =>
  json<CrmDeal>(`/api/v1/companies/${companyId}/crm/muligheter`, 'POST', payload);

export const updateCrmDeal = (
  companyId: number,
  dealId: number,
  payload: UpdateCrmDealPayload,
): Promise<CrmDeal> =>
  json<CrmDeal>(`/api/v1/companies/${companyId}/crm/muligheter/${dealId}`, 'PATCH', payload);

export const deleteCrmDeal = (companyId: number, dealId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/crm/muligheter/${dealId}`, { method: 'DELETE' });

export const listCrmActivities = (
  companyId: number,
  params?: { party_id?: number; deal_id?: number; upcoming_only?: boolean },
): Promise<CrmActivity[]> => {
  const qs = new URLSearchParams();
  if (params?.party_id !== undefined) qs.set('party_id', String(params.party_id));
  if (params?.deal_id !== undefined) qs.set('deal_id', String(params.deal_id));
  if (params?.upcoming_only) qs.set('upcoming_only', 'true');
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<CrmActivity[]>(`/api/v1/companies/${companyId}/crm/aktiviteter${suffix}`);
};

export const createCrmActivity = (
  companyId: number,
  payload: CreateCrmActivityPayload,
): Promise<CrmActivity> =>
  json<CrmActivity>(`/api/v1/companies/${companyId}/crm/aktiviteter`, 'POST', payload);

export const updateCrmActivity = (
  companyId: number,
  activityId: number,
  payload: { completed?: boolean; subject?: string; due_date?: string | null },
): Promise<CrmActivity> =>
  json<CrmActivity>(`/api/v1/companies/${companyId}/crm/aktiviteter/${activityId}`, 'PATCH', payload);

export const deleteCrmActivity = (companyId: number, activityId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/crm/aktiviteter/${activityId}`, { method: 'DELETE' });

// =============================================================================
// 3. Shift Scheduling (Vaktplan) & Consultancy Capacity Planning
// =============================================================================

export type WorkShiftStatus = 'utkast' | 'publisert' | 'bytte_onsket' | 'avlyst';
export type ShiftSwapStatus = 'venter' | 'godkjent' | 'avslatt';

export interface WorkShift {
  id: number;
  company_id: number;
  employee_id: number | null;
  employee_name: string | null;
  dimension_value_id: number | null;
  dimension_label: string | null;
  shift_date: string;
  start_time: string;
  end_time: string;
  break_minutes: number;
  planned_hours: string;
  role_label: string;
  hourly_cost_estimate: string;
  estimated_cost_nok: string;
  status: WorkShiftStatus;
  notes: string | null;
  created_by_user_id: number | null;
  created_at: string;
}

export interface DayRosterSummary {
  day_date: string;
  shift_count: number;
  open_shift_count: number;
  planned_hours: string;
  estimated_cost_nok: string;
}

export interface WeeklyRoster {
  company_id: number;
  week_start: string;
  week_end: string;
  iso_year: number;
  iso_week: number;
  shifts: WorkShift[];
  days: DayRosterSummary[];
  total_shifts: number;
  open_shifts_count: number;
  draft_shifts_count: number;
  total_planned_hours: string;
  total_estimated_cost_nok: string;
}

export interface CreateWorkShiftPayload {
  employee_id?: number | null;
  dimension_value_id?: number | null;
  shift_date: string;
  start_time: string;
  end_time: string;
  break_minutes?: number;
  planned_hours?: string | null;
  role_label: string;
  hourly_cost_estimate?: string | null;
  status?: WorkShiftStatus;
  notes?: string | null;
}

export interface ShiftSwap {
  id: number;
  company_id: number;
  shift_id: number;
  shift_date: string;
  shift_start_time: string;
  shift_end_time: string;
  shift_role_label: string;
  from_employee_id: number;
  from_employee_name: string;
  to_employee_id: number | null;
  to_employee_name: string | null;
  status: ShiftSwapStatus;
  reason: string | null;
  decided_by_user_id: number | null;
  decided_at: string | null;
  created_at: string;
}

export interface AllocationEntry {
  id: number;
  project_id: number;
  project_code: string;
  project_name: string;
  allocated_hours: string;
  notes: string | null;
}

export interface CapacityWeekCell {
  week_start: string;
  iso_week: number;
  capacity_hours: string;
  allocated_hours: string;
  available_hours: string;
  utilization_percent: string;
  overbooked: boolean;
  allocations: AllocationEntry[];
}

export interface EmployeeCapacityRow {
  employee_id: number;
  employee_name: string;
  normal_hours_per_week: string;
  weeks: CapacityWeekCell[];
  total_allocated_hours: string;
  total_capacity_hours: string;
  average_utilization_percent: string;
  has_overbooking: boolean;
}

export interface CapacityMatrix {
  company_id: number;
  start_week: string;
  weeks: string[];
  rows: EmployeeCapacityRow[];
  overbooked_cells_count: number;
  total_allocated_hours: string;
  total_capacity_hours: string;
  overall_utilization_percent: string;
}

export interface ResourceAllocation {
  id: number;
  company_id: number;
  employee_id: number;
  employee_name: string;
  project_id: number;
  project_code: string;
  project_name: string;
  week_start: string;
  allocated_hours: string;
  notes: string | null;
  created_at: string;
}

export const getWeeklyRoster = (
  companyId: number,
  params?: { uke?: string; employee_id?: number },
): Promise<WeeklyRoster> => {
  const qs = new URLSearchParams();
  if (params?.uke) qs.set('uke', params.uke);
  if (params?.employee_id !== undefined) qs.set('employee_id', String(params.employee_id));
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<WeeklyRoster>(`/api/v1/companies/${companyId}/vaktplan/uke${suffix}`);
};

export const createWorkShift = (
  companyId: number,
  payload: CreateWorkShiftPayload,
): Promise<WorkShift> =>
  json<WorkShift>(`/api/v1/companies/${companyId}/vaktplan/vakter`, 'POST', payload);

export const updateWorkShift = (
  companyId: number,
  shiftId: number,
  payload: Partial<CreateWorkShiftPayload>,
): Promise<WorkShift> =>
  json<WorkShift>(`/api/v1/companies/${companyId}/vaktplan/vakter/${shiftId}`, 'PATCH', payload);

export const deleteWorkShift = (companyId: number, shiftId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/vaktplan/vakter/${shiftId}`, { method: 'DELETE' });

export const publishWorkShifts = (
  companyId: number,
  payload: { week_start?: string; shift_ids?: number[] },
): Promise<{ company_id: number; published_count: number; shifts: WorkShift[] }> =>
  json(`/api/v1/companies/${companyId}/vaktplan/publiser`, 'POST', payload);

export const listShiftSwaps = (
  companyId: number,
  statusFilter?: ShiftSwapStatus,
): Promise<ShiftSwap[]> => {
  const qs = statusFilter ? `?status=${statusFilter}` : '';
  return request<ShiftSwap[]>(`/api/v1/companies/${companyId}/vaktplan/bytter${qs}`);
};

export const createShiftSwap = (
  companyId: number,
  payload: { shift_id: number; from_employee_id: number; to_employee_id?: number | null; reason?: string | null },
): Promise<ShiftSwap> =>
  json<ShiftSwap>(`/api/v1/companies/${companyId}/vaktplan/bytter`, 'POST', payload);

export const decideShiftSwap = (
  companyId: number,
  swapId: number,
  payload: { approve: boolean; to_employee_id?: number | null },
): Promise<ShiftSwap> =>
  json<ShiftSwap>(`/api/v1/companies/${companyId}/vaktplan/bytter/${swapId}/behandle`, 'POST', payload);

export const getCapacityMatrix = (
  companyId: number,
  params?: { fra_uke?: string; uker?: number },
): Promise<CapacityMatrix> => {
  const qs = new URLSearchParams();
  if (params?.fra_uke) qs.set('fra_uke', params.fra_uke);
  if (params?.uker !== undefined) qs.set('uker', String(params.uker));
  const suffix = qs.toString() ? `?${qs.toString()}` : '';
  return request<CapacityMatrix>(`/api/v1/companies/${companyId}/vaktplan/kapasitet${suffix}`);
};

export const upsertResourceAllocation = (
  companyId: number,
  payload: {
    employee_id: number;
    project_id: number;
    week_start: string;
    allocated_hours: string;
    notes?: string | null;
  },
): Promise<ResourceAllocation> =>
  json<ResourceAllocation>(`/api/v1/companies/${companyId}/vaktplan/allokeringer`, 'PUT', payload);

export const deleteResourceAllocation = (companyId: number, allocationId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/vaktplan/allokeringer/${allocationId}`, {
    method: 'DELETE',
  });
