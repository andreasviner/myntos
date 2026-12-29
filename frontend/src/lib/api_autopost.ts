/**
 * Typed API client for Batch 2B endpoints:
 * - Opt-in automatic posting of incoming invoices & EHF line coding (`/autopost/...`)
 * - Actionable AI assistant proposals inside `/ki/` chat (`POST .../ki/samtaler/{id}/utfor-forslag`)
 *
 * Every request goes through `request` or `json` from `./api` so the company-scope
 * isolation wall and credentials handling stay enforced without editing `api.ts`.
 */

import { json, request, type KiChatMessage, type KiContextUsage } from './api';

export type { KiContextUsage };

// --- Automatic posting of incoming invoices & EHF line coding (#46) ------------

export type AutopostSourceKind = 'ehf' | 'epost';
export type AutopostDecision = 'bokfort' | 'holdt_tilbake' | 'feilet';
export type AutopostCodingSource = 'regel' | 'ki' | 'blandet';

export interface AutopostSettings {
  company_id: number;
  enabled: boolean;
  min_confidence: string;
  max_auto_amount_nok: string;
  require_supplier_rule: boolean;
  require_vat_registered_supplier: boolean;
  book_as_supplier_invoice: boolean;
  ki_enabled: boolean;
  updated_at: string;
}

export interface UpdateAutopostSettingsPayload {
  enabled?: boolean;
  min_confidence?: string;
  max_auto_amount_nok?: string;
  require_supplier_rule?: boolean;
  require_vat_registered_supplier?: boolean;
  book_as_supplier_invoice?: boolean;
}

export interface SupplierCodingRule {
  id: number;
  company_id: number;
  priority: number;
  supplier_orgnr: string | null;
  supplier_name_contains: string | null;
  line_keyword: string | null;
  account_number: string;
  tax_code: string;
  dimension_value_id: number | null;
  max_amount_nok: string | null;
  active: boolean;
  created_at: string;
}

export interface CreateSupplierCodingRulePayload {
  priority?: number;
  supplier_orgnr?: string | null;
  supplier_name_contains?: string | null;
  line_keyword?: string | null;
  account_number: string;
  tax_code: string;
  dimension_value_id?: number | null;
  max_amount_nok?: string | null;
  active?: boolean;
}

export interface UpdateSupplierCodingRulePayload {
  priority?: number;
  supplier_orgnr?: string | null;
  supplier_name_contains?: string | null;
  line_keyword?: string | null;
  account_number?: string;
  tax_code?: string;
  dimension_value_id?: number | null;
  max_amount_nok?: string | null;
  active?: boolean;
}

export interface AutopostCodedLine {
  line_id: string;
  description: string;
  gross_amount: string;
  net_amount: string;
  vat_amount: string;
  account_number: string | null;
  tax_code: string | null;
  dimension_value_id: number | null;
  matched_rule_id: number | null;
  confidence: string;
  source: AutopostCodingSource | null;
  note: string;
}

export interface AutopostPreviewItem {
  source_kind: AutopostSourceKind;
  source_id: number;
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  supplier_name: string;
  supplier_orgnr: string | null;
  currency: string;
  amount_nok: string;
  is_credit_note: boolean;
  eligible: boolean;
  confidence: string;
  coding_source: AutopostCodingSource;
  primary_rule_id: number | null;
  hold_reasons: string[];
  lines: AutopostCodedLine[];
}

export interface AutopostPreviewResponse {
  company_id: number;
  settings_enabled: boolean;
  eligible_count: number;
  held_count: number;
  items: AutopostPreviewItem[];
}

export interface RunAutopostPayload {
  source_kind?: AutopostSourceKind | null;
  ehf_ids?: number[] | null;
  mail_ids?: number[] | null;
}

export interface AutopostAuditEntry {
  id: number;
  company_id: number;
  source_kind: AutopostSourceKind;
  source_id: number;
  supplier_name: string;
  amount_nok: string;
  decision: AutopostDecision;
  confidence: string;
  coding_source: AutopostCodingSource;
  reason: string;
  transaction_pk: number | null;
  supplier_invoice_id: number | null;
  matched_rule_id: number | null;
  created_at: string;
}

export interface AutopostRunResponse {
  company_id: number;
  booked_count: number;
  held_count: number;
  failed_count: number;
  entries: AutopostAuditEntry[];
}

export const getAutopostSettings = (companyId: number): Promise<AutopostSettings> =>
  request<AutopostSettings>(`/api/v1/companies/${companyId}/autopost/innstillinger`);

export const updateAutopostSettings = (
  companyId: number,
  payload: UpdateAutopostSettingsPayload,
): Promise<AutopostSettings> =>
  json<AutopostSettings>(`/api/v1/companies/${companyId}/autopost/innstillinger`, 'PUT', payload);

export const listAutopostRules = (
  companyId: number,
  activeOnly = false,
): Promise<SupplierCodingRule[]> => {
  const qs = activeOnly ? '?bare_aktive=true' : '';
  return request<SupplierCodingRule[]>(`/api/v1/companies/${companyId}/autopost/regler${qs}`);
};

export const createAutopostRule = (
  companyId: number,
  payload: CreateSupplierCodingRulePayload,
): Promise<SupplierCodingRule> =>
  json<SupplierCodingRule>(`/api/v1/companies/${companyId}/autopost/regler`, 'POST', payload);

export const updateAutopostRule = (
  companyId: number,
  ruleId: number,
  payload: UpdateSupplierCodingRulePayload,
): Promise<SupplierCodingRule> =>
  json<SupplierCodingRule>(
    `/api/v1/companies/${companyId}/autopost/regler/${ruleId}`,
    'PATCH',
    payload,
  );

export const deleteAutopostRule = (companyId: number, ruleId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/autopost/regler/${ruleId}`, { method: 'DELETE' });

export const previewAutopost = (
  companyId: number,
  sourceKind?: AutopostSourceKind | null,
): Promise<AutopostPreviewResponse> => {
  const qs = sourceKind ? `?kilde=${encodeURIComponent(sourceKind)}` : '';
  return request<AutopostPreviewResponse>(
    `/api/v1/companies/${companyId}/autopost/forhandsvis${qs}`,
  );
};

export const runAutopost = (
  companyId: number,
  payload: RunAutopostPayload = {},
): Promise<AutopostRunResponse> =>
  json<AutopostRunResponse>(`/api/v1/companies/${companyId}/autopost/kjor`, 'POST', payload);

export const listAutopostAuditLog = (
  companyId: number,
  options?: {
    decision?: AutopostDecision | null;
    sourceKind?: AutopostSourceKind | null;
    limit?: number;
    offset?: number;
  },
): Promise<AutopostAuditEntry[]> => {
  const params = new URLSearchParams();
  if (options?.decision) params.set('beslutning', options.decision);
  if (options?.sourceKind) params.set('kilde', options.sourceKind);
  if (options?.limit !== undefined) params.set('limit', String(options.limit));
  if (options?.offset !== undefined) params.set('offset', String(options.offset));
  const qs = params.toString();
  return request<AutopostAuditEntry[]>(
    `/api/v1/companies/${companyId}/autopost/logg${qs ? `?${qs}` : ''}`,
  );
};

// --- Actionable AI assistant proposals inside /ki/ chat (#51) ------------------

export type ChatActionType =
  | 'utkast_faktura'
  | 'utkast_tilbud'
  | 'utkast_manuelt_bilag'
  | 'utkast_kontantstrom'
  | 'reverser_bilag'
  | 'forhandsfyll_fast_faktura'
  | 'api_utfor';

export interface AttachableChatFile {
  attachment_id: string;
  filename: string;
  content_type: string;
  byte_size: number;
}

export interface ArchivedChatAttachmentSummary {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
  sha256: string;
}

export interface ChatActionProposal {
  action_id: number | null;
  action_type: ChatActionType;
  title: string;
  summary: string;
  requires_confirmation: boolean;
  preview_total: string | null;
  warnings: string[];
  payload: Record<string, unknown>;
  attachable_files?: AttachableChatFile[];
  executed: boolean;
  result_kind: string | null;
  result_id: number | null;
  result_label: string | null;
  result_url: string | null;
}

export interface KiChatMessageWithActions extends KiChatMessage {
  proposed_actions?: ChatActionProposal[];
}

export interface ExecuteChatActionPayload {
  action_id?: number | null;
  action_type?: ChatActionType | null;
  payload?: Record<string, unknown> | null;
  buyer_suggestion_choice?: 'accept' | 'dismiss' | null;
  clarification_answers?: Record<string, string> | null;
  attach_chat_files?: boolean;
  attachment_ids?: string[] | null;
}

export interface ExecuteChatActionResponse {
  company_id: number;
  thread_id: number;
  action_id: number;
  action_type: ChatActionType;
  result_kind: string;
  result_id: number;
  result_label: string;
  result_url: string;
  summary: string;
  attached_documents?: ArchivedChatAttachmentSummary[];
  attachment_warnings?: string[];
}

export const executeKiChatAction = (
  companyId: number,
  threadId: number,
  payload: ExecuteChatActionPayload,
): Promise<ExecuteChatActionResponse> =>
  json<ExecuteChatActionResponse>(
    `/api/v1/companies/${companyId}/ki/samtaler/${threadId}/utfor-forslag`,
    'POST',
    payload,
  );
