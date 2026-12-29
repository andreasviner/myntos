/**
 * Typed client for third-party webshop, payment-provider, and POS connectors
 * (`/api/v1/companies/{company_id}/koblinger/...`).
 */

import { json, request } from './core';
import type { BookedOppgjorVoucher, OppgjorVoucherLine } from './oppgjor';

export type ConnectorCategory = 'nettbutikk' | 'betaling' | 'kassasystem' | 'webhook' | 'bank';
export type ConnectorAuthMode = 'api_key' | 'oauth2' | 'webhook';
export type ConnectorEventKind = 'settlement' | 'daily_sales';

export interface CatalogFieldOption {
  value: string;
  label: string;
}

export interface CatalogField {
  key: string;
  label: string;
  kind: 'text' | 'secret' | 'url' | 'select';
  required: boolean;
  placeholder: string;
  default: string | null;
  help: string;
  options: CatalogFieldOption[];
}

export interface CatalogProvider {
  slug: string;
  name: string;
  category: ConnectorCategory;
  monogram: string;
  tagline: string;
  description: string;
  setup_steps: string[];
  auth_modes: ConnectorAuthMode[];
  oauth_available: boolean;
  supports_polling: boolean;
  supports_webhooks: boolean;
  default_event_kind: ConnectorEventKind;
  credential_fields: CatalogField[];
  config_fields: CatalogField[];
  active_count: number;
}

export interface ConnectorCatalogResponse {
  company_id: number;
  providers: CatalogProvider[];
}

export interface CommerceConnection {
  id: number;
  company_id: number;
  public_id: string;
  provider: string;
  provider_name: string;
  category: ConnectorCategory;
  monogram: string;
  display_name: string;
  status: 'active' | 'paused' | 'error' | 'pending_oauth';
  auth_mode: ConnectorAuthMode;
  supports_polling: boolean;
  supports_webhooks: boolean;
  webhook_url: string | null;
  webhook_secret_prefix: string | null;
  has_credentials: boolean;
  config: Record<string, unknown>;
  auto_post: boolean;
  sync_interval_minutes: number;
  last_synced_at: string | null;
  last_sync_status: string | null;
  last_error_code: string | null;
  last_error_message: string | null;
  pending_events: number;
  needs_review_events: number;
  created_at: string;
  updated_at: string;
}

export interface CommerceConnectionListResponse {
  company_id: number;
  connections: CommerceConnection[];
}

export interface ConnectionTestResult {
  ok: boolean;
  message: string;
  account_label: string | null;
}

export interface CreateConnectionPayload {
  provider: string;
  display_name?: string;
  auth_mode?: ConnectorAuthMode;
  credentials?: Record<string, string>;
  config?: Record<string, unknown>;
  webhook_secret?: string;
  auto_post?: boolean;
  sync_interval_minutes?: number;
  verify_connection?: boolean;
}

export interface CreateConnectionResponse {
  connection: CommerceConnection;
  webhook_secret: string | null;
  test_result: ConnectionTestResult | null;
}

export interface UpdateConnectionPayload {
  display_name?: string;
  status?: 'active' | 'paused';
  credentials?: Record<string, string>;
  config?: Record<string, unknown>;
  webhook_secret?: string;
  auto_post?: boolean;
  sync_interval_minutes?: number;
}

export interface RotateWebhookSecretResponse {
  connection: CommerceConnection;
  webhook_secret: string;
}

export interface SyncConnectionResponse {
  company_id: number;
  connection_id: number;
  fetched_count: number;
  created_count: number;
  duplicate_count: number;
  auto_booked_count: number;
  needs_review_count: number;
  statement_ids?: number[];
  skipped_unbooked_count?: number;
  warnings?: string[];
}

export interface CommerceEventSummary {
  id: number;
  company_id: number;
  connection_id: number;
  provider: string;
  provider_name: string;
  event_kind: ConnectorEventKind;
  external_event_id: string;
  event_date: string;
  reference: string;
  description: string;
  currency: string;
  gross_sales: string;
  refunds: string;
  fees: string;
  net_amount: string;
  transaction_count: number;
  status: 'pending' | 'needs_review' | 'booked' | 'ignored' | 'error';
  needs_review: boolean;
  warnings: string[];
  booked_voucher_id: number | null;
  booked_voucher_no: string | null;
  booked_at: string | null;
  auto_booked: boolean;
  error_message: string | null;
  received_at: string;
}

export interface CommerceEventListResponse {
  company_id: number;
  counts: Record<string, number>;
  events: CommerceEventSummary[];
}

export interface EventBookingOverridesPayload {
  tax_code_overrides?: Record<number, string>;
  default_tax_code?: string | null;
  income_account?: string | null;
  payout_account?: string | null;
  fee_account?: string | null;
  use_clearing_account?: boolean | null;
  description?: string | null;
}

export interface ResolvedSaleLine {
  index: number;
  description: string;
  category: string;
  gross_amount: string;
  vat_rate_pct: string | null;
  resolved_tax_code: string | null;
  income_account: string | null;
  needs_review: boolean;
  review_reason: string | null;
}

export interface CanonicalBookingPreview {
  company_id: number;
  event_id: number;
  provider: string;
  event_kind: ConnectorEventKind;
  event_date: string;
  reference: string;
  description: string;
  currency: string;
  gross_sales: string;
  refunds: string;
  fees: string;
  net_amount: string;
  needs_review: boolean;
  can_book: boolean;
  can_auto_book: boolean;
  sale_lines: ResolvedSaleLine[];
  lines: OppgjorVoucherLine[];
  total_debit: string;
  total_credit: string;
  warnings: string[];
  blocking_reasons: string[];
  will_create_accounts: string[];
}

export interface BulkBookEventsResponse {
  company_id: number;
  booked_count: number;
  skipped_count: number;
  booked_voucher_nos: string[];
  skipped_event_ids: number[];
  errors: string[];
}

export interface OAuthStartResponse {
  authorize_url: string;
}

export function getConnectorCatalog(companyId: number): Promise<ConnectorCatalogResponse> {
  return request<ConnectorCatalogResponse>(`/api/v1/companies/${companyId}/koblinger/katalog`);
}

export function listCommerceConnections(
  companyId: number,
): Promise<CommerceConnectionListResponse> {
  return request<CommerceConnectionListResponse>(`/api/v1/companies/${companyId}/koblinger`);
}

export function createCommerceConnection(
  companyId: number,
  payload: CreateConnectionPayload,
): Promise<CreateConnectionResponse> {
  return json<CreateConnectionResponse>(
    `/api/v1/companies/${companyId}/koblinger`,
    'POST',
    payload,
  );
}

export function updateCommerceConnection(
  companyId: number,
  connectionId: number,
  payload: UpdateConnectionPayload,
): Promise<CommerceConnection> {
  return json<CommerceConnection>(
    `/api/v1/companies/${companyId}/koblinger/${connectionId}`,
    'PATCH',
    payload,
  );
}

export function deleteCommerceConnection(companyId: number, connectionId: number): Promise<void> {
  return request<void>(`/api/v1/companies/${companyId}/koblinger/${connectionId}`, {
    method: 'DELETE',
  });
}

export function testCommerceConnection(
  companyId: number,
  connectionId: number,
): Promise<ConnectionTestResult> {
  return request<ConnectionTestResult>(
    `/api/v1/companies/${companyId}/koblinger/${connectionId}/test`,
    { method: 'POST' },
  );
}

export function rotateCommerceWebhookSecret(
  companyId: number,
  connectionId: number,
): Promise<RotateWebhookSecretResponse> {
  return request<RotateWebhookSecretResponse>(
    `/api/v1/companies/${companyId}/koblinger/${connectionId}/roter-webhook`,
    { method: 'POST' },
  );
}

export function syncCommerceConnection(
  companyId: number,
  connectionId: number,
  payload?: { since?: string; until?: string },
): Promise<SyncConnectionResponse> {
  if (payload) {
    return json<SyncConnectionResponse>(
      `/api/v1/companies/${companyId}/koblinger/${connectionId}/synkroniser`,
      'POST',
      payload,
    );
  }
  return request<SyncConnectionResponse>(
    `/api/v1/companies/${companyId}/koblinger/${connectionId}/synkroniser`,
    { method: 'POST' },
  );
}

export function startCommerceOAuth(
  companyId: number,
  provider: string,
  payload: { display_name?: string; config?: Record<string, unknown> },
): Promise<OAuthStartResponse> {
  return json<OAuthStartResponse>(
    `/api/v1/companies/${companyId}/koblinger/oauth/${encodeURIComponent(provider)}/start`,
    'POST',
    payload,
  );
}

export function listCommerceEvents(
  companyId: number,
  params: {
    status?: string;
    connection_id?: number;
    provider?: string;
    from_date?: string;
    to_date?: string;
    limit?: number;
  } = {},
): Promise<CommerceEventListResponse> {
  const qs = new URLSearchParams();
  if (params.status) qs.set('status', params.status);
  if (params.connection_id !== undefined) qs.set('connection_id', String(params.connection_id));
  if (params.provider) qs.set('provider', params.provider);
  if (params.from_date) qs.set('from_date', params.from_date);
  if (params.to_date) qs.set('to_date', params.to_date);
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  const query = qs.toString();
  return request<CommerceEventListResponse>(
    `/api/v1/companies/${companyId}/koblinger/hendelser${query ? `?${query}` : ''}`,
  );
}

export function previewCommerceEvent(
  companyId: number,
  eventId: number,
  overrides?: EventBookingOverridesPayload,
): Promise<CanonicalBookingPreview> {
  return json<CanonicalBookingPreview>(
    `/api/v1/companies/${companyId}/koblinger/hendelser/${eventId}/forhandsvis`,
    'POST',
    overrides ?? {},
  );
}

export function bookCommerceEvent(
  companyId: number,
  eventId: number,
  overrides?: EventBookingOverridesPayload,
): Promise<BookedOppgjorVoucher> {
  return json<BookedOppgjorVoucher>(
    `/api/v1/companies/${companyId}/koblinger/hendelser/${eventId}/bokfor`,
    'POST',
    overrides ?? {},
  );
}

export function bookAllReadyCommerceEvents(
  companyId: number,
  connectionId?: number,
): Promise<BulkBookEventsResponse> {
  return json<BulkBookEventsResponse>(
    `/api/v1/companies/${companyId}/koblinger/hendelser/bokfor-alle`,
    'POST',
    connectionId !== undefined ? { connection_id: connectionId } : {},
  );
}

export function ignoreCommerceEvent(
  companyId: number,
  eventId: number,
): Promise<CommerceEventSummary> {
  return request<CommerceEventSummary>(
    `/api/v1/companies/${companyId}/koblinger/hendelser/${eventId}/ignorer`,
    { method: 'POST' },
  );
}

export function restoreCommerceEvent(
  companyId: number,
  eventId: number,
): Promise<CommerceEventSummary> {
  return request<CommerceEventSummary>(
    `/api/v1/companies/${companyId}/koblinger/hendelser/${eventId}/gjenopprett`,
    { method: 'POST' },
  );
}
