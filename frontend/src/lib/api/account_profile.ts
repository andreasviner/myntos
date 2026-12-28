import type { User } from './auth';
import { json, request } from './core';

// --- Self-service account profile, email change, and deadline email reminders -------

export interface EmailChangeRequestPayload {
  new_email: string;
  password?: string | null;
  totp_code?: string | null;
}

export interface EmailChangeRequestResponse {
  email_sent: boolean;
}

export interface EmailChangeConfirmResponse {
  email: string;
}

export type DeadlineEmailStage = 'reminder_7d' | 'reminder_24h' | 'reminder_6h' | 'deliverable';

export interface NotificationPreferences {
  enabled: boolean;
  incoming_invoices: boolean;
  deadlines: boolean;
  unpaid_invoices: boolean;
  supplier_due_reminders: boolean;
  approvals: boolean;
  mva_threshold: boolean;
  time_sensitive_enabled: boolean;
  supplier_due_hours: number[];
  deadline_stages: string[];
  unpaid_invoice_stages: string[];
  deadline_email_enabled: boolean;
  deadline_email_stages: DeadlineEmailStage[];
  deadline_email_configured: boolean;
  muted_company_ids: number[];
  psd2_company_ids: number[];
  has_active_psd2: boolean;
  active_device_count: number;
  push_configured: boolean;
}

export interface NotificationPreferencesUpdate {
  enabled?: boolean;
  incoming_invoices?: boolean;
  deadlines?: boolean;
  unpaid_invoices?: boolean;
  supplier_due_reminders?: boolean;
  approvals?: boolean;
  mva_threshold?: boolean;
  time_sensitive_enabled?: boolean;
  supplier_due_hours?: number[];
  deadline_stages?: string[];
  unpaid_invoice_stages?: string[];
  deadline_email_enabled?: boolean;
  deadline_email_stages?: DeadlineEmailStage[];
  muted_company_ids?: number[];
}

export const updateAccountProfile = (fullName: string): Promise<User> =>
  json<User>('/api/v1/account/profile', 'PUT', { full_name: fullName });

export const requestEmailChange = (
  payload: EmailChangeRequestPayload,
): Promise<EmailChangeRequestResponse> =>
  json<EmailChangeRequestResponse>('/api/v1/account/email-change/request', 'POST', payload);

export const confirmEmailChange = (token: string): Promise<EmailChangeConfirmResponse> =>
  json<EmailChangeConfirmResponse>('/api/v1/auth/email-change/confirm', 'POST', { token });

export const getNotificationPreferences = (): Promise<NotificationPreferences> =>
  request<NotificationPreferences>('/api/v1/account/notifications/preferences');

export const updateNotificationPreferences = (
  payload: NotificationPreferencesUpdate,
): Promise<NotificationPreferences> =>
  json<NotificationPreferences>('/api/v1/account/notifications/preferences', 'PATCH', payload);
