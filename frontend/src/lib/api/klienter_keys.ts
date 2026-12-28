/**
 * Typed client functions for multi-client API key administration
 * (`/api/v1/klienter/api-nokler*`).
 *
 * Human browser sessions only; every key listed or created remains strictly
 * pinned to its single company.
 */

import type { AgentScope } from './agents_approvals';
import { json, request } from './core';

export interface ClientAgentKeyItem {
  id: number;
  company_id: number;
  name: string;
  scopes: AgentScope[];
  approval_scopes: AgentScope[];
  state: 'waiting' | 'active' | 'stopped' | 'expired';
  is_oauth: boolean;
  person_name: string;
  is_own: boolean;
  can_stop: boolean;
  created_at: string;
  expires_at: string;
  expiring_soon: boolean;
  last_used_at: string | null;
  last_used_client: string | null;
  revoked_at: string | null;
  revoked_reason: string | null;
}

export interface ClientApiKeysRow {
  company_id: number;
  name: string;
  orgnr: string | null;
  organisation_form: string | null;
  role: string;
  is_test: boolean;
  agent_access_enabled: boolean;
  can_manage_access: boolean;
  can_create_key: boolean;
  can_write_books: boolean;
  pending_approvals_count: number;
  keys: ClientAgentKeyItem[];
}

export interface ClientApiKeysSummary {
  total_clients: number;
  access_enabled_clients: number;
  active_keys_count: number;
  waiting_keys_count: number;
  expiring_soon_keys_count: number;
  pending_approvals_total: number;
}

export interface ClientApiKeysOverview {
  is_bankid_account: boolean;
  summary: ClientApiKeysSummary;
  clients: ClientApiKeysRow[];
}

export interface BatchCreateClientKeysPayload {
  company_ids: number[];
  name: string;
  scopes: AgentScope[];
  approval_scopes: AgentScope[];
  enable_agent_access: boolean;
}

export interface BatchIssuedClientKey {
  company_id: number;
  company_name: string;
  orgnr: string | null;
  key: ClientAgentKeyItem;
  connection_key: string;
}

export interface BatchCreateClientKeysResponse {
  issued: BatchIssuedClientKey[];
  enabled_access_company_ids: number[];
}

export interface BatchStopClientKeysResponse {
  stopped_count: number;
  stopped_key_ids: number[];
}

export const getClientApiKeysOverview = (): Promise<ClientApiKeysOverview> =>
  request<ClientApiKeysOverview>('/api/v1/klienter/api-nokler');

export const batchCreateClientApiKeys = (
  payload: BatchCreateClientKeysPayload,
): Promise<BatchCreateClientKeysResponse> =>
  json<BatchCreateClientKeysResponse>('/api/v1/klienter/api-nokler/opprett', 'POST', payload);

export const batchStopClientApiKeys = (
  keys: Array<{ company_id: number; key_id: number }>,
): Promise<BatchStopClientKeysResponse> =>
  json<BatchStopClientKeysResponse>('/api/v1/klienter/api-nokler/stopp', 'POST', { keys });
