/**
 * Shared state, interfaces, and pure UI helpers for the `/organisasjon/#bankintegrasjon`
 * ZTL open-banking controller.
 */

import { ApiError, type Company } from '../api';
import type {
  OpenBankingStatusResponse,
  PaymentBatch,
  Psd2FeeStatus,
  Psd2PaymentLinePayload,
  Psd2PayrollRecipientPayload,
  ScaChallenge,
  SupportedBank,
} from '../api_bank_payments';
import { el, setStatus, show } from '../dom';
import { kroner } from '../format';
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
  aisBlockedCompanyId: number | null;
  consentFormOpen: boolean;
  callbackHandled: boolean;
}

export function createOrgBankState(): OrgBankState {
  return {
    loadSeq: 0,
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
    aisBlockedCompanyId: null,
    consentFormOpen: false,
    callbackHandled: false,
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

export function formatAmount(amount: string, currency = 'NOK'): string {
  const ccy = currency.toUpperCase();
  return ccy === 'NOK' ? kroner(amount) : `${ccy} ${amount}`;
}

export function formatFeeRateLabel(amountStr: string): string {
  return Number(amountStr) === 0 ? '0 kr' : kroner(amountStr);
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
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      target.scrollIntoView({
        behavior: options.instant || reduced ? 'auto' : 'smooth',
        block: 'start',
      });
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
