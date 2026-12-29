/**
 * Shared HTTP core and tenant-isolation wall for `ansatt.myntos.no`.
 * Delegates to `portal-shared/api_core.ts`.
 */

import {
  ApiError,
  WrongCompanyError,
  createPortalApiCore,
  type BlobRequestOptions,
  type FeedbackKind,
  type FeedbackPayload,
  type FeedbackReceipt,
  type RequestOptions,
} from '../../../portal-shared/api_core';
import { reportClientError, reportUnexpectedError } from './clienterrors';
import { applyLanguageHeader, t } from './i18n';
import { idempotencyStore } from './idempotency';
import { activeCompanyId } from './tenant';

export {
  ApiError,
  WrongCompanyError,
  type BlobRequestOptions,
  type FeedbackKind,
  type FeedbackPayload,
  type FeedbackReceipt,
  type RequestOptions,
};

export const API_BASE_URL = (
  import.meta.env.PUBLIC_API_BASE_URL ?? 'http://localhost:8000'
).replace(/\/+$/, '');

export const TIMELISTER_BASE_URL = (
  import.meta.env.PUBLIC_TIMELISTER_BASE_URL ?? 'https://timelister.myntos.no'
).replace(/\/+$/, '');

export const MYNTOS_BASE_URL = (
  import.meta.env.PUBLIC_MYNTOS_BASE_URL ?? 'https://myntos.no'
).replace(/\/+$/, '');

const core = createPortalApiCore({
  apiBaseUrl: API_BASE_URL,
  activeCompanyId,
  applyLanguageHeader,
  t,
  idempotency: idempotencyStore,
  reportClientError,
});

export const {
  messageFrom,
  assertCompanyScope,
  request,
  json,
  requestBlob,
  clearPendingIdempotencyKeys,
} = core;

/**
 * Show backend error messages verbatim for `ApiError`, report unexpected runtime
 * exceptions anonymously, and fall back to a written localized message instead
 * of exposing raw JS exception text.
 */
export function errorMessage(error: unknown, fallback: string): string {
  reportUnexpectedError(error);
  return error instanceof ApiError && error.message.trim() !== '' ? error.message : fallback;
}
