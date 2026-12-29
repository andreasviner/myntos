/**
 * Shared state, interfaces, and pure UI helpers for the `/organisasjon/#bankintegrasjon`
 * ZTL open-banking controller.
 */

import { isZeroDecimal, parseOreBigInt } from '../amount';
import { ApiError, type Company } from '../api';
import type {
  OpenBankingProviderStatus,
  OpenBankingStatusResponse,
  PaymentBatch,
  Psd2FeeStatus,
  Psd2PaymentLinePayload,
  Psd2PayrollRecipientPayload,
  ScaChallenge,
  SupportedBank,
} from '../api_bank_payments';
import { el, setStatus, show } from '../dom';
import { formatCurrencyAmount, kroner } from '../format';
import { safeExternalHttpsUrl } from '../links';
import { safeQrImageSrc } from '../psd2_pay_flow';

export interface OrgBankIntegrationCallbacks {
  getCompany: () => Company | null;
  onAvailabilityChange: (available: boolean, settled: boolean) => void;
  onCompanyDataChanged: () => Promise<void>;
  onOpenBankTab: () => void;
}

export interface OrgBankIntegrationController {
  loadForCompany: (company: Company) => Promise<void>;
  handleCallbackQuery: () => Promise<boolean>;
  hasCallbackQuery: (search: string) => boolean;
}

export type OrgBankPayMode = 'domestic' | 'cross_border' | 'payroll' | 'batch';

export interface OrgBankState {
  loadSeq: number;
  banksLoadSeq: number;
  loadedCompanyId: number | null;
  latestStatus: OpenBankingStatusResponse | null;
  latestFeeStatus: Psd2FeeStatus | null;
  cachedBatches: PaymentBatch[];
  loadedBanks: SupportedBank[];
  activePayMode: OrgBankPayMode;
  stagedBasket: Psd2PaymentLinePayload[];
  stagedPayroll: Psd2PayrollRecipientPayload[];
  quoteCountdownTimer: number | null;
  fxMetaLoaded: boolean;
  companyTypeCheckedForId: number | null;
  banksFetchedForCompanyId: number | null;
  aisBlockedCompanyId: number | null;
  consentFormOpen: boolean;
  callbackHandled: boolean;
  syncAllInFlight: boolean;
  paymentSubmitInFlight: boolean;
}

export function createOrgBankState(): OrgBankState {
  return {
    loadSeq: 0,
    banksLoadSeq: 0,
    loadedCompanyId: null,
    latestStatus: null,
    latestFeeStatus: null,
    cachedBatches: [],
    loadedBanks: [],
    activePayMode: 'domestic',
    stagedBasket: [],
    stagedPayroll: [],
    quoteCountdownTimer: null,
    fxMetaLoaded: false,
    companyTypeCheckedForId: null,
    banksFetchedForCompanyId: null,
    aisBlockedCompanyId: null,
    consentFormOpen: false,
    callbackHandled: false,
    syncAllInFlight: false,
    paymentSubmitInFlight: false,
  };
}

export interface OrgBankActions {
  renderAll: (data: OpenBankingStatusResponse, feeStatus?: Psd2FeeStatus | null) => void;
  reload: (notifyParent?: boolean) => Promise<void>;
  openConsentForm: () => void;
  syncBankUserIdHelp: () => void;
  loadBanksForConsent: (country: 'NO' | 'SE' | 'DK') => Promise<void>;
  updatePayFeeEstimate: () => void;
  renderStagedBasket: () => void;
  renderStagedPayroll: () => void;
  startOrResumeOnboarding: (
    btn: HTMLButtonElement,
    options: { aisOnly: boolean; statusNode?: HTMLElement },
  ) => Promise<void>;
}

export interface OrgBankContext {
  callbacks: OrgBankIntegrationCallbacks;
  state: OrgBankState;
  currentCompany: () => Company | null;
  mayManage: () => boolean;
  mayWrite: () => boolean;
  mayManageBilling: () => boolean;
  actions: OrgBankActions;
}

export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export const formatAmount = formatCurrencyAmount;

export function formatFeeRateLabel(amountStr: string): string {
  return isZeroDecimal(amountStr) ? '0 kr' : kroner(amountStr);
}

/**
 * Compute integer-øre `<meter>` bounds for PSD2 fee accrual so decimal money
 * strings never pass through floating-point `Number(...)` parsing.
 */
export function feeAccrualMeterValues(
  unbilledExclVat: string,
  thresholdNok: string,
): { max: number; value: number; hasAccrued: boolean } {
  const thresholdOre = parseOreBigInt(thresholdNok);
  const safeThresholdOre = thresholdOre > 0n ? thresholdOre : 10_000n;
  const unbilledOre = parseOreBigInt(unbilledExclVat);
  const safeUnbilledOre = unbilledOre > 0n ? unbilledOre : 0n;
  const clampedOre = safeUnbilledOre > safeThresholdOre ? safeThresholdOre : safeUnbilledOre;
  return {
    max: Number(safeThresholdOre),
    value: Number(clampedOre),
    hasAccrued: safeUnbilledOre > 0n,
  };
}

/** Scroll an element into view while respecting `prefers-reduced-motion: reduce`. */
export function scrollIntoViewRespectingMotion(
  target: Element,
  options: { block?: ScrollLogicalPosition; instant?: boolean } = {},
): void {
  const reduced =
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  target.scrollIntoView({
    behavior: options.instant || reduced ? 'auto' : 'smooth',
    block: options.block ?? 'start',
  });
}

/** Resolve the configured open-banking provider from backend capability metadata. */
export function resolveConfiguredOpenBankingProvider(
  data: Pick<OpenBankingStatusResponse, 'providers'> | null | undefined,
): OpenBankingProviderStatus | null {
  return data?.providers.find((p) => p.configured) ?? null;
}

/** Sanitize an untrusted external identifier before embedding it in a download filename. */
export function sanitizeDownloadSlug(raw: string | null | undefined, fallback = 'betaling'): string {
  const cleaned = (raw ?? '')
    .trim()
    .replace(/[^a-zA-Z0-9._-]+/g, '-')
    .replace(/^[.-]+|[.-]+$/g, '')
    .slice(0, 80);
  return cleaned || fallback;
}

/** Stop any active client-side FX quote countdown timer. */
export function clearQuoteCountdownTimer(state: OrgBankState): void {
  if (state.quoteCountdownTimer !== null) {
    window.clearInterval(state.quoteCountdownTimer);
    state.quoteCountdownTimer = null;
  }
}

/** Keep a button disabled while navigating externally, restoring it on bfcache return. */
export function keepDisabledWhileNavigating(
  btn: HTMLButtonElement,
  onRestore: () => void = () => {
    btn.disabled = false;
  },
): void {
  btn.disabled = true;
  window.addEventListener('pageshow', onRestore, { once: true });
}

export function feeEntryKindLabel(kind: 'domestic' | 'payroll' | 'cross_border'): string {
  if (kind === 'payroll') return 'Innenlands lønn';
  if (kind === 'cross_border') return 'Utenlandsbetaling';
  return 'Innenlands betaling';
}

export function makePill(label: string, tone: 'ok' | 'warn' | 'error' | 'neutral'): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = `org-bank-pill org-bank-pill-${tone}`;
  span.textContent = label;
  return span;
}

export function hasBankIntegrationCallbackParams(search: string): boolean {
  const params = new URLSearchParams(search);
  return Boolean(params.get('bank_flow') || params.get('ztl_flow'));
}

export function collapseAllAdvancedSections(): void {
  for (const sec of document.querySelectorAll<HTMLDetailsElement>(
    '#bank-avansert .org-bank-section',
  )) {
    sec.open = false;
  }
}

export function openAdvancedSection(
  sectionId: string,
  options: { collapseOthers?: boolean; scroll?: boolean; instant?: boolean } = {},
): void {
  const advanced = document.getElementById('bank-avansert');
  if (advanced instanceof HTMLDetailsElement) {
    advanced.open = true;
  }
  if (options.collapseOthers) {
    collapseAllAdvancedSections();
  }
  const target = document.getElementById(sectionId);
  if (target instanceof HTMLDetailsElement && !target.hidden) {
    target.open = true;
    if (options.scroll) {
      scrollIntoViewRespectingMotion(target, { block: 'start', instant: options.instant });
    }
  }
}

export function setSummaryPill(
  id: string,
  label: string,
  tone: 'ok' | 'warn' | 'error' | 'neutral',
): void {
  const pill = document.getElementById(id);
  if (pill === null) return;
  pill.textContent = label;
  pill.className = `org-bank-pill org-bank-pill-${tone}`;
}

export function setUserIdHelpOpen(open: boolean): void {
  const box = el<HTMLElement>('#bank-userid-help-box');
  const btn = el<HTMLButtonElement>('#bank-userid-help-btn');
  show(box, open);
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
}

export function showScaChallenge(
  sca: ScaChallenge | null,
  statusNode: HTMLElement,
  okPrefix: string,
): boolean {
  const qrBox = el<HTMLElement>('#bank-sca-qr-box');
  const qrSlot = el<HTMLElement>('#bank-sca-qr-slot');
  const qrSrc = sca?.sca_type === 'qr' ? safeQrImageSrc(sca.qr_image) : null;
  if (qrSrc !== null) {
    const qrImg = document.createElement('img');
    qrImg.alt = 'BankID QR-kode for godkjenning';
    qrImg.width = 200;
    qrImg.height = 200;
    qrImg.src = qrSrc;
    qrSlot.replaceChildren(qrImg);
    show(qrBox, true);
    setStatus(statusNode, `${okPrefix} Skann QR-koden under med bankappen.`, 'ok');
    return false;
  }
  qrSlot.replaceChildren();
  show(qrBox, false);
  const safeUrl = safeExternalHttpsUrl(sca?.url);
  if (safeUrl !== null) {
    // Navigate in the same tab so Chrome/Safari/mobile popup blockers never
    // intercept BankID after the async API call; the bank redirects straight
    // back to `/organisasjon/?bank_flow=...` when finished.
    setStatus(statusNode, `${okPrefix} Sender deg til banken for BankID-godkjenning …`, 'ok');
    window.location.assign(safeUrl);
    return true;
  }
  setStatus(statusNode, okPrefix, 'ok');
  return false;
}
