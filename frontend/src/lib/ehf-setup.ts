/**
 * Shared client-side orchestration for EHF (sending + receiving) setup flows.
 *
 * Used by /nytt-selskap/, /faktura/, /innkommende/ and / (dashboard) so every
 * place that offers EHF activation follows the exact same rules:
 *
 * - Check public SMP/ELMA live before turning on receiving so companies already
 *   receiving in another program get an honest warning instead of a surprise 409.
 * - Activate both sending and receiving in one call (`PUT …/peppol/mottak`) by
 *   default, falling back cleanly to send-only when requested (`fallbackToSendOnly`)
 *   if an ELMA conflict surfaces at activation time.
 * - For unconfirmed companies, run Altinn/ID-porten ownership confirmation in
 *   the same flow (inline if already logged into ID-porten, or across a single
 *   redirect backed by `sessionStorage` keyed with companyId + page).
 */

import {
  ApiError,
  getGovernmentLoginStatus,
  getPeppolRecipient,
  governmentLoginStartUrl,
  registerPeppol,
  setPeppolReceiving,
  type Company,
  type PeppolStanding,
} from './api';
import { confirmOwnership } from './ownership';
import {
  externalReceivingState,
  isReceivingConflictCode,
  rememberPendingEhfSetup,
  type EhfSetupMode,
  type ExternalReceivingState,
} from './peppol';
import { setActiveCompany } from './session';

export interface EhfActivationResult {
  standing: PeppolStanding;
  /** True when receiving hit an ELMA/Myntos conflict and fell back to send-only. */
  receivingConflictFallback: boolean;
  /** Backend conflict message when `receivingConflictFallback` is true. */
  conflictMessage: string | null;
}

export interface ConfirmAndActivateResult {
  status: 'redirecting' | 'cancelled' | 'done';
  company: Company;
  activation?: EhfActivationResult;
}

/**
 * Check whether `company`'s own orgnr is already registered on Peppol/ELMA to
 * receive EHF (e.g. in Fiken or Tripletex).
 *
 * Advisory only: DNS/SMP outages degrade to `'unknown'` so setup is never blocked.
 */
export async function checkCompanyExternalReceiving(
  companyId: number,
  orgnr: string | null | undefined,
): Promise<ExternalReceivingState> {
  if (!orgnr) return 'unknown';
  try {
    const result = await getPeppolRecipient(companyId, orgnr, false);
    return externalReceivingState(result.can_receive);
  } catch {
    return 'unknown';
  }
}

/**
 * Activate EHF for an already-confirmed company.
 *
 * - `send_and_receive` calls `PUT …/peppol/mottak` (`enabled: true`), which
 *   creates/adopts the legal entity (enabling sending) and publishes receiving
 *   in one request.
 * - When `fallbackToSendOnly` is true and receiving hits `receiving_conflict`
 *   or `receiving_already_claimed`, registers sending via `POST …/peppol` so
 *   outgoing B2B invoicing works immediately while the admin turns off receiving
 *   in their previous program.
 */
export async function activateCompanyEhf(
  companyId: number,
  mode: EhfSetupMode,
  options: { fallbackToSendOnly?: boolean } = {},
): Promise<EhfActivationResult> {
  if (mode === 'send_only') {
    const standing = await registerPeppol(companyId);
    return {
      standing,
      receivingConflictFallback: false,
      conflictMessage: null,
    };
  }

  try {
    const standing = await setPeppolReceiving(companyId, true);
    return {
      standing,
      receivingConflictFallback: false,
      conflictMessage: null,
    };
  } catch (error: unknown) {
    if (
      options.fallbackToSendOnly === true &&
      error instanceof ApiError &&
      isReceivingConflictCode(error.code)
    ) {
      const standing = await registerPeppol(companyId);
      return {
        standing,
        receivingConflictFallback: true,
        conflictMessage: error.message,
      };
    }
    throw error;
  }
}

/**
 * Confirm ownership through Altinn (assuming an active ID-porten login) and
 * immediately activate EHF in the chosen mode.
 */
export async function completeConfirmAndActivateEhf(
  company: Company,
  mode: EhfSetupMode,
  options: {
    fallbackToSendOnly?: boolean;
    agreed?: boolean;
    onCompanyConfirmed?: (saved: Company) => void;
  } = {},
): Promise<ConfirmAndActivateResult> {
  let active = company;
  if (!active.verified) {
    const saved = await confirmOwnership(active, { agreed: options.agreed === true });
    if (saved === null) {
      return { status: 'cancelled', company: active };
    }
    active = saved;
    setActiveCompany(saved);
    options.onCompanyConfirmed?.(saved);
  }
  const activation = await activateCompanyEhf(active.id, mode, {
    fallbackToSendOnly: options.fallbackToSendOnly,
  });
  return {
    status: 'done',
    company: active,
    activation,
  };
}

/**
 * Start confirming an unconfirmed company via ID-porten and activating EHF.
 *
 * If the user already holds a valid ID-porten login in this session, confirms
 * and activates immediately without leaving the page. Otherwise saves the
 * pending step in tab-scoped `sessionStorage` and redirects to ID-porten with
 * `returnPath`, so the page resumes confirmation + EHF activation automatically
 * upon return.
 */
export async function startConfirmAndActivateEhf(
  company: Company,
  mode: EhfSetupMode,
  returnPath: string,
  options: {
    fallbackToSendOnly?: boolean;
    onCompanyConfirmed?: (saved: Company) => void;
  } = {},
): Promise<ConfirmAndActivateResult> {
  let govAvailable = false;
  let govLoggedIn = false;
  try {
    const state = await getGovernmentLoginStatus('bekreft');
    govAvailable = state.available;
    govLoggedIn = state.logged_in;
  } catch {
    govAvailable = false;
    govLoggedIn = false;
  }

  if (!govAvailable) {
    throw new ApiError(
      503,
      'Innlogging med ID-porten er ikke slått på i denne installasjonen av Myntos.',
      'idporten_not_configured',
    );
  }

  const redirect = (): ConfirmAndActivateResult => {
    rememberPendingEhfSetup({ companyId: company.id, mode, page: returnPath });
    window.location.assign(governmentLoginStartUrl(returnPath, 'bekreft'));
    return { status: 'redirecting', company };
  };

  if (!govLoggedIn) {
    return redirect();
  }

  try {
    return await completeConfirmAndActivateEhf(company, mode, options);
  } catch (error: unknown) {
    // 409 without a code from POST /companies/{id}/bekreft means the short-lived
    // ID-porten token lapsed between /skatt/status and /bekreft, so start fresh.
    if (error instanceof ApiError && error.status === 409 && error.code === null) {
      return redirect();
    }
    throw error;
  }
}
