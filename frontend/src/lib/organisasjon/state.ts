/**
 * Shared mutable page state, cross-module action registry, and pure UI helpers
 * for `/organisasjon/`.
 */

import {
  ApiError,
  getGovernmentLoginStatus,
  type Company,
  type GovernmentLoginStatus,
  type IdPortenPurpose,
  type InvoiceNumberSeries,
  type Membership,
  type RegisterAnswer,
  type SystemUserStatus,
  type User,
} from '../api';
import { setClientErrorReportingEnabled } from '../clienterrors';
import { el, setStatus, tableCell as cell } from '../dom';
export { cell };
import type { KidSettingsController } from '../ocr_kid_settings';
import type { OrgBankIntegrationController } from '../org_bank_integration';
import { tabForOrgHash, type OrgFocusTarget, type OrgTab } from '../orgsearch';
import { callbackErrorMessage } from '../providers';
import { canInCompany } from '../session';

export const ROLES: [string, string][] = [
  ['ansatt', 'Ansatt (kun timelister)'],
  ['tilbud', 'Tilbud og ordre'],
  ['faktura', 'Salg og faktura'],
  ['viewer', 'Leser'],
  ['revisor', 'Revisor'],
  ['member', 'Medlem'],
  ['regnskapsforer', 'Regnskapsfører'],
  ['admin', 'Administrator'],
  ['owner', 'Eier'],
];

export const PLAN_LABELS: Readonly<Record<string, string>> = {
  free: 'Gratis',
  gratis: 'Gratis',
  start: 'KI Start',
  starter: 'KI Starter',
  pluss: 'KI Pluss',
  medium: 'KI Medium',
  pro: 'KI Smart',
  smart: 'KI Smart',
};

export function formatPlanName(plan: string): string {
  const trimmed = plan.trim();
  if (trimmed === '') return 'Gratis';
  const mapped = PLAN_LABELS[trimmed.toLowerCase()];
  if (mapped !== undefined) return mapped;
  return trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
}

export const digitsOf = (value: string): string => value.replace(/[^0-9]+/g, '');

/**
 * The confirmation the browser left this page in the middle of.
 *
 * Confirming ownership takes two steps that are separated by leaving the
 * site: log in with ID-porten, then ask Altinn. Nothing carried the second
 * step across the round trip, so pressing «Bekreft selskapet» sent people
 * through BankID and returned them to a page that had quietly forgotten why
 * they went: logged in, still unconfirmed, and still showing the same
 * warning. The banner was not lying; the confirmation had never run.
 *
 * `sessionStorage`, not the URL: it belongs to this tab and this errand, and
 * a marker on the address bar would replay the confirmation on every reload
 * and travel in any link somebody copied.
 */
const RESUME_KEY = 'myntos.bekreft-selskap';

export function rememberConfirm(companyId: number): void {
  try {
    window.sessionStorage.setItem(RESUME_KEY, String(companyId));
  } catch {
    // Private-mode Safari throws on access. The button still works; it just
    // takes the second press it always took.
  }
}

/** Read the pending confirmation and clear it, so it is attempted once. */
export function takeConfirm(): number | null {
  try {
    const raw = window.sessionStorage.getItem(RESUME_KEY);
    window.sessionStorage.removeItem(RESUME_KEY);
    if (raw === null) return null;
    const id = Number(raw);
    return Number.isInteger(id) && id > 0 ? id : null;
  } catch {
    return null;
  }
}

export function roleLabel(role: string): string {
  return ROLES.find(([value]) => value === role)?.[1] ?? role;
}

/** One `<dt>/<dd>` pair, skipped entirely when there is nothing to say. */
export function field(
  list: HTMLElement,
  label: string,
  value: string | null,
  options: { tone?: 'vent' | 'av'; numeric?: boolean; noTranslate?: boolean } = {},
): void {
  if (value === null || value === '') return;
  const term = document.createElement('dt');
  term.textContent = label;
  const detail = document.createElement('dd');
  detail.textContent = value;
  if (options.tone !== undefined) detail.dataset.tone = options.tone;
  if (options.numeric === true) detail.dataset.numerisk = 'true';
  if (options.noTranslate === true) detail.dataset.noTranslate = 'true';
  list.append(term, detail);
}

/** A pencil, 14px, in the current text colour. */
export function pencil(): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.9');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M12 20h9M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z');
  svg.append(path);
  return svg;
}

export interface OrgState {
  activeOrgTab: OrgTab;
  slettSelskapTilgjengelig: boolean;
  integrasjonerTilgjengelig: boolean;
  altinnSettled: boolean;
  altinnTilgjengelig: boolean;
  bankSettled: boolean;
  bankTilgjengelig: boolean;
  bankTegnet: Promise<void>;
  bankIntegration: OrgBankIntegrationController | null;
  efakturaSettled: boolean;
  efakturaTilgjengelig: boolean;
  /**
   * The caller's standing on the *account*, which this page barely needs.
   *
   * One thing only: whether they may set up a company at all, for the empty
   * state below. Everything else on this page is about a set of books, and what
   * a person may do with those comes from the company itself
   * (`canInCompany`), because access is a row per person per company.
   */
  konto: Membership | undefined;
  currentUser: User | null;
  /**
   * Every company the caller can reach, across all their organizations. Fetched
   * once: the picker below filters by organization rather than refetching, so
   * switching back and forth costs nothing.
   */
  companies: Company[];
  /** The company the page is showing, or null when there is none. */
  selskap: Company | null;
  /** The register's answer for that company: stored, or freshly fetched. */
  register: RegisterAnswer | null;
  /**
   * Whether this deployment offers the ID-porten login, and whether the caller
   * has one right now.
   *
   * Fetched once and shared: both the Altinn list and the ownership block under
   * Selskapet branch on the same answer, and asking twice could produce two
   * different ones within a second of each other.
   */
  governmentStatusCache: Map<string, Promise<GovernmentLoginStatus>>;
  orgKidController: KidSettingsController | null;
  orgSeriesCompanyId: number | null;
  orgCurrentSeries: InvoiceNumberSeries | null;
  orgPurreplanCompanyId: number | null;
  orgLandbrukCompanyId: number | null;
  integrasjonerTegnet: Promise<void>;
  altinnTegnet: Promise<void>;
  altinnSvar: SystemUserStatus | null;
  efakturaTegnet: Promise<void>;
}

export interface OrgActions {
  syncOrgTabs: () => void;
  setActiveOrgTab: (
    next: OrgTab,
    options?: { updateHash?: boolean; focusTab?: boolean },
  ) => void;
  scrollToOrgSubAnchor: (hash: string, options?: { instant?: boolean }) => void;
  jumpToOrgAnchor: (
    hash: string,
    options?: { openDetailsId?: string; highlight?: boolean; focus?: OrgFocusTarget | null },
  ) => void;
  loadOppsett: (company: Company, force?: boolean) => Promise<void>;
  renderSelskapFields: (company: Company) => void;
  showKontoer: (company: Company) => void;
  loadConnectedPsd2Accounts: (company: Company, force?: boolean) => void;
  showLogo: (company: Company) => void;
  syncTilpasningFromCompany: (company: Company) => void;
  setTilpasningSummary: (id: string, text: string, active: boolean) => void;
  paintTilpasningSummarySeries: (series: InvoiceNumberSeries | null) => void;
  paintTilpasningSummaryPurreplan: (plan: {
    enabled: boolean;
    reminder_days_after_due: number;
    purring_days_after_due: number;
    inkassovarsel_days_after_due: number;
  }) => void;
  loadOrgNumberSeries: (company: Company, force?: boolean) => Promise<void>;
  loadTilpasningExtras: (company: Company, force?: boolean) => Promise<void>;
  showSelskapDetaljer: (company: Company) => void;
  showSelskap: () => void;
  showEierskap: () => void;
  syncEierskapAltinnLink: () => void;
  showVarsel: (status: GovernmentLoginStatus | null) => void;
  showRegister: () => void;
  showRegisterAge: () => void;
  loadStoredRegister: (company: Company) => Promise<void>;
  openInvite: (fullName?: string) => void;
  showAltinn: (company: Company) => Promise<void>;
  showEfaktura: (company: Company) => Promise<void>;
  showKi: (company: Company) => void;
  showDatadeling: (company: Company) => void;
  loadCommerceConnectors: (company: Company, force?: boolean) => Promise<void>;
}

export interface OrgContext {
  state: OrgState;
  actions: OrgActions;
  pageStatus: HTMLParagraphElement;
  mayManage: () => boolean;
  mayAdmin: () => boolean;
  mayWrite: () => boolean;
  bokene: () => Company;
  nyttSelskap: (saved: Company) => void;
  loadGovernmentStatus: (
    force?: boolean,
    purpose?: IdPortenPurpose,
  ) => Promise<GovernmentLoginStatus>;
  report: (error: unknown, fallback: string) => void;
  reportCallbackError: () => boolean;
}

export function createOrgContext(): OrgContext {
  const pageStatus = el<HTMLParagraphElement>('#page-status');

  const state: OrgState = {
    activeOrgTab: tabForOrgHash(window.location.hash) ?? 'selskap',
    slettSelskapTilgjengelig: false,
    integrasjonerTilgjengelig: false,
    altinnSettled: false,
    altinnTilgjengelig: false,
    bankSettled: false,
    bankTilgjengelig: false,
    bankTegnet: Promise.resolve(),
    bankIntegration: null,
    efakturaSettled: false,
    efakturaTilgjengelig: false,
    konto: undefined,
    currentUser: null,
    companies: [],
    selskap: null,
    register: null,
    governmentStatusCache: new Map<string, Promise<GovernmentLoginStatus>>(),
    orgKidController: null,
    orgSeriesCompanyId: null,
    orgCurrentSeries: null,
    orgPurreplanCompanyId: null,
    orgLandbrukCompanyId: null,
    integrasjonerTegnet: Promise.resolve(),
    altinnTegnet: Promise.resolve(),
    altinnSvar: null,
    efakturaTegnet: Promise.resolve(),
  };

  /**
   * What the caller may do with the books on screen. Asked, never remembered.
   *
   * These were two booleans, assigned once and only after the first draw, which
   * is one step too late. showSelskap() paints the account list, the register
   * button and the pencils on every field, and all of them ask, so an ordinary
   * visit opened on the read-only page: no «Legg til konto» for an owner, and
   * an empty account list telling them they could not add one. It stayed that
   * way until a rename or a register fetch happened to draw the card a second
   * time, which is why it looked like a permissions problem rather than an
   * ordering one.
   *
   * Functions for the same reason `bokene()` is one. `selskap` moves when the
   * company is switched, renamed or confirmed, and a permission copied out
   * before that is a permission for a different set of books.
   */
  const mayManage = (): boolean => canInCompany(state.selskap, 'member:manage');
  const mayAdmin = (): boolean => canInCompany(state.selskap, 'organization:manage');
  const mayWrite = (): boolean => canInCompany(state.selskap, 'ledger:write');

  /**
   * The books every member and invitation call on this page is about.
   *
   * A function rather than a captured value, and it throws rather than
   * returning null: every one of those calls is behind a control that is hidden
   * when there is no company, so reaching one without books is a bug, and a
   * request built from a guess would be the worst kind. `selskap` moves when
   * the company is renamed or confirmed, so reading it late is also what keeps
   * these calls pointed at the right company.
   */
  function bokene(): Company {
    if (state.selskap === null) throw new Error('ingen bøker valgt');
    return state.selskap;
  }

  /** Legg et nytt svar om selskapet inn der resten av siden leser det. */
  function nyttSelskap(saved: Company): void {
    state.companies = state.companies.map((item) => (item.id === saved.id ? saved : item));
    if (state.selskap?.id === saved.id) {
      state.selskap = saved;
      setClientErrorReportingEnabled(saved.data_sharing !== 'none');
    }
  }

  function loadGovernmentStatus(
    force = false,
    purpose?: IdPortenPurpose,
  ): Promise<GovernmentLoginStatus> {
    const key = purpose ?? '';
    let pending = force ? undefined : state.governmentStatusCache.get(key);
    if (pending === undefined) {
      pending = getGovernmentLoginStatus(purpose).catch((error: unknown) => {
        state.governmentStatusCache.delete(key);
        throw error;
      });
      state.governmentStatusCache.set(key, pending);
    }
    return pending;
  }

  function report(error: unknown, fallback: string): void {
    setStatus(pageStatus, error instanceof ApiError ? error.message : fallback);
  }

  /**
   * Say what happened when ID-porten sent the browser back here having failed.
   *
   * The government login leaves the site entirely, so the only thing that
   * survives the round trip is a marker on the query string. Until this
   * existed the backend put that marker on `/skatt/?error=`, a route that does
   * not exist, so every failure ended on a 404 and the person was left with a
   * button that had visibly done nothing.
   *
   * The marker is dropped from the address afterwards: it describes one trip
   * back from BankID, and leaving it in place would replay the message on
   * every reload and on any link somebody copied out of the address bar.
   */
  function reportCallbackError(): boolean {
    const marker = new URLSearchParams(window.location.search).get('error');
    if (marker === null) return false;
    setStatus(
      pageStatus,
      callbackErrorMessage(marker) ?? 'Innloggingen feilet. Prøv en gang til.',
    );

    const url = new URL(window.location.href);
    url.searchParams.delete('error');
    window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
    return true;
  }

  return {
    state,
    actions: {} as OrgActions,
    pageStatus,
    mayManage,
    mayAdmin,
    mayWrite,
    bokene,
    nyttSelskap,
    loadGovernmentStatus,
    report,
    reportCallbackError,
  };
}
