/**
 * SSE stream client for private employee KI chat on `timelister.myntos.no`.
 * Delegates to `portal-shared/ki_stream.ts`.
 */

import {
  createEmployeeChatStreamer,
  type EmployeeStreamCallbacks as SharedCallbacks,
  type EmployeeStreamStatus,
} from '../../../portal-shared/ki_stream';
import type { EmployeeChatTurnResponse, KiLevel, ProposedTimerAction } from './api';
import { API_BASE_URL, assertCompanyScope, messageFrom } from './api_core';
import { reportClientError } from './clienterrors';
import { applyLanguageHeader, t } from './i18n';
import { activeCompanyId } from './tenant';

export type { EmployeeStreamStatus };
export type EmployeeStreamCallbacks = SharedCallbacks<
  ProposedTimerAction,
  EmployeeChatTurnResponse
>;

export const streamEmployeeChat = createEmployeeChatStreamer<
  KiLevel,
  ProposedTimerAction,
  EmployeeChatTurnResponse
>({
  apiBaseUrl: API_BASE_URL,
  activeCompanyId,
  applyLanguageHeader,
  t,
  assertCompanyScope,
  messageFrom,
  reportClientError,
});
