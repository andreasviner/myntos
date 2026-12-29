/**
 * Isolated employee KI types and API helpers for `timelister.myntos.no`.
 * Re-exported by `lib/api.ts`.
 */

import { json, request } from './api_core';
import type { KiContextUsage } from './ki_context_warning';

export type KiLevel = 'free' | 'medium' | 'thinking' | 'ultra';

export interface EmployeeKiStatus {
  ki_enabled: boolean;
  model_available: boolean;
  levels: { level: KiLevel; name: string; available: boolean }[];
  weekly: {
    week_start: string;
    resets_at: string;
    remaining_percent: number;
    used_percent: number;
  } | null;
}

export interface ProposedTimerAction {
  action_id: number | null;
  action_type: 'registrer_timer';
  title: string;
  summary: string;
  requires_confirmation: boolean;
  preview_total: string | null;
  warnings: string[];
  payload: Record<string, unknown>;
  executed: boolean;
  result_kind: string | null;
  result_id: number | null;
  result_label: string | null;
  result_url: string | null;
}

export interface EmployeeChatThreadSummary {
  id: number;
  title: string;
  message_count: number;
  preview: string | null;
  created_at: string;
  updated_at: string;
}

export interface EmployeeChatMessage {
  id: number;
  role: 'user' | 'assistant' | 'compaction';
  content: string;
  level: KiLevel | null;
  requested_level: KiLevel | null;
  notices: string[];
  proposed_actions: ProposedTimerAction[];
  created_at: string;
}

export interface EmployeeChatThreadDetail {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
  messages: EmployeeChatMessage[];
  context_usage?: KiContextUsage | null;
}

export interface EmployeeChatTurnResponse {
  thread: EmployeeChatThreadSummary;
  user_message: EmployeeChatMessage;
  assistant_message: EmployeeChatMessage;
  ki_level: KiLevel;
  notices: string[];
  context_usage?: KiContextUsage | null;
}

export interface CompactEmployeeChatResponse {
  thread_id?: number;
  thread?: EmployeeChatThreadSummary;
  compaction_message?: EmployeeChatMessage | null;
  message?: EmployeeChatMessage | null;
  summary?: string;
  compacted_message_count?: number;
  ki_level?: KiLevel | null;
  notices?: string[];
  context_usage?: KiContextUsage | null;
}

export interface ExecuteEmployeeActionResponse {
  company_id: number;
  thread_id: number;
  action_id: number;
  action_type: string;
  result_kind: string;
  result_id: number;
  result_label: string;
  result_url: string;
  summary: string;
}

/**
 * Compact earlier turns in an employee KI chat thread into a stored summary
 * message for models that support compaction (`medium`, `thinking`, `ultra`).
 */
export const compactEmployeeKiChatThread = (
  companyId: number,
  threadId: number,
  level?: KiLevel,
): Promise<CompactEmployeeChatResponse> =>
  json<CompactEmployeeChatResponse>(
    `/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/komprimer`,
    'POST',
    level !== undefined ? { level } : {},
  );

export const employeeKiApi = {
  getEmployeeKiStatus: (companyId: number) =>
    request<EmployeeKiStatus>(`/api/v1/companies/${companyId}/ansatt/ki/status`),
  listEmployeeThreads: (companyId: number) =>
    request<EmployeeChatThreadSummary[]>(`/api/v1/companies/${companyId}/ansatt/ki/samtaler`),
  createEmployeeThread: (companyId: number, title?: string) =>
    json<EmployeeChatThreadDetail>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler`,
      'POST',
      title ? { title } : {},
    ),
  getEmployeeThread: (companyId: number, threadId: number) =>
    request<EmployeeChatThreadDetail>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}`,
    ),
  deleteEmployeeThread: (companyId: number, threadId: number) =>
    request<void>(`/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}`, {
      method: 'DELETE',
    }),
  compactEmployeeKiChatThread,
  executeEmployeeProposal: (companyId: number, threadId: number, actionId: number) =>
    json<ExecuteEmployeeActionResponse>(
      `/api/v1/companies/${companyId}/ansatt/ki/samtaler/${threadId}/utfor-forslag`,
      'POST',
      { action_id: actionId },
    ),
};
