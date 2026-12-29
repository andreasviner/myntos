import { parseDecimalToOreBigInt, parseOreBigInt } from '../amount';
import type {
  Company,
  Employment,
  FeriepengerAdjustmentPreview,
  Member,
  NavRefundListResponse,
  PayrollSettings,
  ReadyTravelClaim,
} from '../api';
import type {
  CustomPayCode,
  EmployeeBenefit,
  EmployeeDeduction,
  ExtendedEmployee,
  ExtendedPayrollRun,
} from '../api_hr';
import { ApiError } from '../api';
import { el, setStatus, show, tableCell as cell } from '../dom';
export { cell };
import { kroner } from '../format';
import { t } from '../i18n';
import { normalizeNorwegianDecimal } from '../number_parse';
import type { Psd2PaymentReadiness } from '../psd2_pay_flow';
import { canInCompany } from '../session';

export type LonnTab = 'kjoringer' | 'ansatte' | 'naturalytelser' | 'innstillinger';

export const LONN_TABS: readonly LonnTab[] = [
  'kjoringer',
  'ansatte',
  'naturalytelser',
  'innstillinger',
];

export const HASH_TO_TAB: Record<string, { tab: LonnTab; scrollTarget?: string }> = {
  '#kjoringer': { tab: 'kjoringer' },
  '#lonnskjoringer': { tab: 'kjoringer' },
  '#ansatte': { tab: 'ansatte' },
  '#skattekort': { tab: 'ansatte' },
  '#naturalytelser': { tab: 'naturalytelser' },
  '#naturalytelser-trekk': { tab: 'naturalytelser', scrollTarget: '#naturalytelser-trekk' },
  '#nav-refusjon': { tab: 'naturalytelser', scrollTarget: '#nav-refusjon' },
  '#innstillinger': { tab: 'innstillinger' },
  '#feriepenger-justering': { tab: 'innstillinger', scrollTarget: '#feriepenger-justering' },
};

export const TAB_TO_HASH: Record<LonnTab, string> = {
  kjoringer: '#kjoringer',
  ansatte: '#ansatte',
  naturalytelser: '#naturalytelser',
  innstillinger: '#innstillinger',
};

export interface LonnPageActions {
  switchLonnTab(tab: LonnTab, options?: { updateHash?: boolean; scrollTarget?: string }): void;
  refreshAll(): Promise<void>;
  renderSettings(s: PayrollSettings): void;
  loadFeriepengerAdjustmentPreview(quiet?: boolean): Promise<void>;
  renderEmployees(list: ExtendedEmployee[], options?: { syncRunOverrides?: boolean }): void;
  openEmploymentForm(emp: ExtendedEmployee, existingAf?: Employment): void;
  syncBenefitFields(): void;
  syncPayCodeCategoryDefaults(): void;
  renderBenefits(list: EmployeeBenefit[]): void;
  renderDeductions(list: EmployeeDeduction[]): void;
  renderPayCodes(list: CustomPayCode[]): void;
  renderNavRefunds(data: NavRefundListResponse): void;
  renderRunOverridesForPeriod(): void;
  renderReadyClaims(list: ReadyTravelClaim[]): void;
  renderRuns(list: ExtendedPayrollRun[]): void;
  renderRunsFromFilter(): void;
  populateRunsYearFilter(runs: ExtendedPayrollRun[]): void;
  openPayrollPaymentsDialog(run: ExtendedPayrollRun): void;
}

export interface LonnPageContext {
  pageStatus: HTMLParagraphElement;
  settingsForm: HTMLFormElement;
  settingsStatus: HTMLParagraphElement;
  empForm: HTMLFormElement;
  empStatus: HTMLParagraphElement;
  taxcardForm: HTMLFormElement;
  tcStatus: HTMLParagraphElement;
  employmentForm: HTMLFormElement;
  afStatus: HTMLParagraphElement;
  userlinkForm: HTMLFormElement;
  ulStatus: HTMLParagraphElement;
  benefitForm: HTMLFormElement;
  benefitFormStatus: HTMLParagraphElement;
  benefitsStatus: HTMLParagraphElement;
  deductionForm: HTMLFormElement;
  deductionFormStatus: HTMLParagraphElement;
  deductionsStatus: HTMLParagraphElement;
  paycodeForm: HTMLFormElement;
  paycodeFormStatus: HTMLParagraphElement;
  paycodesStatus: HTMLParagraphElement;
  runForm: HTMLFormElement;
  runFormStatus: HTMLParagraphElement;
  runsStatus: HTMLParagraphElement;
  reverseForm: HTMLFormElement;
  revStatus: HTMLParagraphElement;
  payoutDialog: HTMLDialogElement;
  payoutDialogTitle: HTMLHeadingElement;
  payoutItemsBox: HTMLDivElement;
  fetchStatus: HTMLParagraphElement;
  varLinesHost: HTMLDivElement;
  navForm: HTMLFormElement;
  navFormStatus: HTMLParagraphElement;
  navListStatus: HTMLParagraphElement;
  fpAdjForm: HTMLFormElement;
  fpAdjStatus: HTMLParagraphElement;
  fpAdjRevForm: HTMLFormElement;
  fpAdjRevStatus: HTMLParagraphElement;

  company: Company;
  currentSettings: PayrollSettings | null;
  currentRuns: ExtendedPayrollRun[];
  allLoadedRuns: ExtendedPayrollRun[];
  showInactiveEmployees: boolean;
  employees: ExtendedEmployee[];
  members: Member[];
  payCodes: CustomPayCode[];
  lastFpAdjPreviewKey: string | null;
  lastFpAdjPreview: FeriepengerAdjustmentPreview | null;
  fpAdjLoadedOnce: boolean;
  psd2Readiness: Psd2PaymentReadiness;

  actions: LonnPageActions;
}

export function createLonnPageContext(): LonnPageContext {
  return {
    pageStatus: el<HTMLParagraphElement>('#page-status'),
    settingsForm: el<HTMLFormElement>('#settings-form'),
    settingsStatus: el<HTMLParagraphElement>('#settings-status'),
    empForm: el<HTMLFormElement>('#emp-form'),
    empStatus: el<HTMLParagraphElement>('#emp-status'),
    taxcardForm: el<HTMLFormElement>('#taxcard-form'),
    tcStatus: el<HTMLParagraphElement>('#tc-status'),
    employmentForm: el<HTMLFormElement>('#employment-form'),
    afStatus: el<HTMLParagraphElement>('#af-status'),
    userlinkForm: el<HTMLFormElement>('#userlink-form'),
    ulStatus: el<HTMLParagraphElement>('#ul-status'),
    benefitForm: el<HTMLFormElement>('#benefit-form'),
    benefitFormStatus: el<HTMLParagraphElement>('#benefit-form-status'),
    benefitsStatus: el<HTMLParagraphElement>('#benefits-status'),
    deductionForm: el<HTMLFormElement>('#deduction-form'),
    deductionFormStatus: el<HTMLParagraphElement>('#deduction-form-status'),
    deductionsStatus: el<HTMLParagraphElement>('#deductions-status'),
    paycodeForm: el<HTMLFormElement>('#paycode-form'),
    paycodeFormStatus: el<HTMLParagraphElement>('#paycode-form-status'),
    paycodesStatus: el<HTMLParagraphElement>('#paycodes-status'),
    runForm: el<HTMLFormElement>('#run-form'),
    runFormStatus: el<HTMLParagraphElement>('#run-form-status'),
    runsStatus: el<HTMLParagraphElement>('#runs-status'),
    reverseForm: el<HTMLFormElement>('#reverse-form'),
    revStatus: el<HTMLParagraphElement>('#rev-status'),
    payoutDialog: el<HTMLDialogElement>('#payroll-payments-dialog'),
    payoutDialogTitle: el<HTMLHeadingElement>('#payout-dialog-title'),
    payoutItemsBox: el<HTMLDivElement>('#payout-items'),
    fetchStatus: el<HTMLParagraphElement>('#skattekort-fetch-status'),
    varLinesHost: el<HTMLDivElement>('#var-lines-list'),
    navForm: el<HTMLFormElement>('#nav-form'),
    navFormStatus: el<HTMLParagraphElement>('#nav-form-status'),
    navListStatus: el<HTMLParagraphElement>('#nav-list-status'),
    fpAdjForm: el<HTMLFormElement>('#fp-adj-form'),
    fpAdjStatus: el<HTMLParagraphElement>('#fp-adj-status'),
    fpAdjRevForm: el<HTMLFormElement>('#fp-adj-reverse-form'),
    fpAdjRevStatus: el<HTMLParagraphElement>('#fp-adj-rev-status'),

    company: undefined as unknown as Company,
    currentSettings: null,
    currentRuns: [],
    allLoadedRuns: [],
    showInactiveEmployees: false,
    employees: [],
    members: [],
    payCodes: [],
    lastFpAdjPreviewKey: null,
    lastFpAdjPreview: null,
    fpAdjLoadedOnce: false,
    psd2Readiness: {
      ready: false,
      accounts: [],
      defaultAccountId: null,
    },

    actions: {} as LonnPageActions,
  };
}

export function dataCell(text: string, style?: boolean | string): HTMLTableCellElement {
  const td = cell(text, style);
  td.setAttribute('data-no-translate', '');
  return td;
}

export function mayWrite(ctx: LonnPageContext): boolean {
  return Boolean(ctx.company) && canInCompany(ctx.company, 'ledger:write');
}

export function mayManage(ctx: LonnPageContext): boolean {
  return Boolean(ctx.company) && canInCompany(ctx.company, 'organization:manage');
}

export function mayManageMembers(ctx: LonnPageContext): boolean {
  return Boolean(ctx.company) && canInCompany(ctx.company, 'member:manage');
}

/**
 * Reload page data after a mutation succeeded without overwriting the green
 * confirmation message on the form or section if the reload transiently fails.
 */
export function refreshSafely(ctx: LonnPageContext): Promise<void> {
  return ctx.actions.refreshAll().catch((err: unknown) => {
    setStatus(
      ctx.pageStatus,
      err instanceof ApiError
        ? err.message
        : t(
            'Endringen ble lagret, men oversikten kunne ikke oppdateres automatisk. Last siden på nytt.',
            'The change was saved, but the overview could not refresh automatically. Reload the page.',
          ),
    );
  });
}

export function taxAmountCell(total: string, extra?: string): HTMLTableCellElement {
  const td = document.createElement('td');
  td.className = 'num';
  td.append(document.createTextNode(kroner(total)));
  if (extra && parseOreBigInt(extra) > 0n) {
    const note = document.createElement('span');
    note.className = 'draft-line-note';
    note.textContent = `inkl. ekstra ${kroner(extra)}`;
    td.append(note);
  }
  return td;
}

export function signedKroner(raw: string): string {
  const ore = parseDecimalToOreBigInt(raw);
  if (ore === null || ore === 0n) return kroner('0.00');
  return ore > 0n ? `+${kroner(raw)}` : kroner(raw);
}

export function normalizeDecimal(raw: string): string {
  return normalizeNorwegianDecimal(raw, { decimals: 4 });
}

/** 0 % feriepenger is legal only outside ferieloven, so say so the moment it is picked
 *  (and when a saved 0 % is loaded), not in a hint everyone else has to read past. */
export function syncFeriepengerHints(): void {
  for (const id of ['set-fp-rate', 'emp-fp-rate']) {
    show(el(`#${id}-hint`), el<HTMLSelectElement>(`#${id}`).value === '0.0000');
  }
}
