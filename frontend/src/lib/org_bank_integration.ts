/**
 * Controller for the «Bankintegrasjon» section on `/organisasjon/#bankintegrasjon`.
 *
 * Uses ZTL Payment V2 under the hood in two natural steps:
 * 1) Connect bank (`ais_only: true`, activated directly via `POST /onboarding/registration`
 *    + BankID consent at the user's bank, with no external ZTL KYC site upfront).
 * 2) Optional upgrade to direct payments (`ais_only: false`, one-time KYC and BankID
 *    signing at ZTL), shown as a quiet upgrade strip once Step 1 is active without
 *    disrupting connected accounts or consents.
 *
 * Because ZTL permanently rejects `POST /onboarding/registration` for any org.nr.
 * that previously initiated `POST /onboarding` (even if cancelled), companies with a
 * prior full ZTL onboarding fall back directly to «Start oppsett hos ZTL ↗».
 * Detailed consents, accounts, fee agreement, direct payments, and deactivation stay
 * collapsed inside `<details id="bank-avansert">`.
 */

export type {
  OrgBankIntegrationCallbacks,
  OrgBankIntegrationController,
} from './org_bank/state';
export { hasBankIntegrationCallbackParams } from './org_bank/state';
export { mountOrgBankIntegration } from './org_bank/mount';
