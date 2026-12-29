/**
 * Anonymous, zero-PII browser error reporting for `timelister.myntos.no`.
 * Delegates to the shared portal reporter in `portal-shared/clienterrors.ts`.
 */

import {
  createClientErrorReporter,
  extractExceptionName,
  parseStackFrames,
  sanitizePagePath,
  shouldIgnoreEvent,
  type ClientApp,
  type ClientErrorFrame,
  type ClientErrorKind,
  type ClientErrorPayload,
  type ClientErrorReportOpts,
  type EarlyErrorEntry,
} from '../../../portal-shared/clienterrors';

export {
  extractExceptionName,
  parseStackFrames,
  sanitizePagePath,
  shouldIgnoreEvent,
  type ClientApp,
  type ClientErrorFrame,
  type ClientErrorKind,
  type ClientErrorPayload,
  type ClientErrorReportOpts,
  type EarlyErrorEntry,
};

const reporter = createClientErrorReporter({
  app: 'timelister',
  defaultApiBaseUrl: (import.meta.env.PUBLIC_API_BASE_URL ?? 'http://localhost:8000').replace(
    /\/+$/,
    '',
  ),
  i18nFilePath: 'timelister/src/lib/i18n.ts',
});

export const {
  setClientErrorReportingEnabled,
  reportClientError,
  reportUnexpectedError,
  reportUntranslatedUi,
  installClientErrorReporting,
  resetClientErrorReporting,
} = reporter;
