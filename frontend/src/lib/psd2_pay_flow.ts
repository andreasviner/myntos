/**
 * Shared human-only PSD2 payment initiation & BankID SCA modal controller.
 *
 * Used across `/innkommende/`, `/leverandorfaktura/`, `/lonn/`, `/mva/`, and
 * `/meldinger/` so users with `organization:manage` and PSD2 PIS enabled
 * (`payments_enabled === true` plus at least one active connected bank account)
 * can review, confirm transaction fees, initiate, and approve outgoing bank
 * payments without leaving their current workflow.
 *
 * Security & UI invariants:
 * - Native `<dialog>` opened with `showModal()` (never `window.confirm()`).
 * - Visibility toggled strictly via `.hidden` (never `style.display`).
 * - Zero `innerHTML` with untrusted data: every dynamic node uses `textContent`.
 * - Monetary comparisons use integer ore BigInt arithmetic (`parseOre`), never float.
 * - Transaction fees are read from backend `.env` settings (`GET .../gebyr`), never hardcoded in copy.
 * - External BankID redirect URLs are checked with `isSafeExternalUrl()`.
 */

export type {
  ApprovalBatchGroups,
  EstimatedPsd2Fee,
  OpenPsd2PayDialogOptions,
  Psd2EntryGateOptions,
  Psd2PaymentReadiness,
  Psd2PaymentReturnOptions,
  Psd2PaymentReturnParams,
  Psd2PayTarget,
  Psd2ReturnOutcome,
  Psd2SupplierInvoiceSummary,
} from './psd2_pay/helpers';
export {
  ACTIVE_PSD2_CONSENT_STATUSES,
  buildPsd2FeeConfirmMessage,
  buildPsd2FeeScheduleLine,
  defaultDueDateIso,
  defaultSupplierFallbackMessage,
  estimatePsd2TargetFee,
  filterActivePsd2Accounts,
  formatConnectedAccountOption,
  formatFxQuoteCountdown,
  formatMoneyWithCurrency,
  formatPsd2FeeRate,
  groupApprovalBatches,
  inferSkattekravPurposeCode,
  isAmountExceedingBalance,
  isOcrNotSupportedError,
  isPsd2FeeConfirmHidden,
  loadPsd2PaymentReadiness,
  pickDefaultPsd2AccountId,
  PSD2_FEE_AGREEMENT_HREF,
  rememberPsd2FeeConfirmHidden,
  safeQrImageSrc,
  todayLocalIso,
} from './psd2_pay/helpers';
export {
  buildPsd2WorkflowCallbackUrl,
  canBookPsd2Instruction,
  classifyPsd2ReturnOutcome,
  parsePsd2PaymentReturnParams,
  restorePsd2ReturnHash,
  stripPsd2CallbackParams,
} from './psd2_pay/return_state';
export { confirmPsd2PaymentEntry } from './psd2_pay/gate_dialog';
export { openPsd2PayDialog } from './psd2_pay/pay_dialog';
export { handlePsd2PaymentReturn } from './psd2_pay/return_dialog';
