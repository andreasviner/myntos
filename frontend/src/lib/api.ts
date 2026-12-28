/**
 * Typed client for the Myntos API.
 *
 * Domain modules live under `./api/*.ts`; this barrel re-exports the entire
 * public API surface so callers and tests continue importing from `./api`.
 */

export {
  ANSATT_BASE_URL,
  API_BASE_URL,
  ApiError,
  TIMELISTER_BASE_URL,
  WrongCompanyError,
  clearPendingIdempotencyKeys,
  json,
  request,
  requestBlob,
  type RequestOptions,
} from './api/core';
export * from './api/auth';
export * from './api/account_profile';
export * from './api/companies';
export * from './api/agents_approvals';
export * from './api/parties_quotes';
export * from './api/faktura';
export * from './api/faktura_extras';
export * from './api/faktura_recurring';
export * from './api/peppol_mottak';
export * from './api/cashflow';
export * from './api/bilag_ai';
export * from './api/ai_stream';
export * from './api/reports';
export * from './api/mva';
export * from './api/mva_registrering';
export * from './api/skatt';
export * from './api/klienter_keys';
export * from './api/meldinger';
export * from './api/aksjonaer_aarsregnskap';
export * from './api/bank';
export * from './api/bank_pdf';
export * from './api/saft_import';
export * from './api/ledger';
export * from './api/anlegg_periodisering';
export * from './api/capital_finance';
export * from './api/verdipapirer_csv';
export * from './api/landbruk';
export * from './api/lonn';
export * from './api/amelding';
export * from './api/reise_timer';
export * from './api/ki';
export * from './api/ki_chat_analyse';
export * from './api/analyse_search';
export * from './api/koblinger';
export * from './api/operator';
