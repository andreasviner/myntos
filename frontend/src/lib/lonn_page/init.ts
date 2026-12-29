import {
  ApiError,
  getPayrollSettings,
  listEmployees,
  listMembers,
  listNavRefunds,
  listPayrollRuns,
  listReadyTravelClaimsForPayroll,
  type Member,
} from '../api';
import {
  listEmployeeBenefits,
  listEmployeeDeductions,
  listPayCodes,
  type ExtendedEmployee,
  type ExtendedPayrollRun,
} from '../api_hr';
import { createRequestSequence } from '../async_guards';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { companyOrgnrLabel } from '../format';
import { t } from '../i18n';
import {
  handlePsd2PaymentReturn,
  loadPsd2PaymentReadiness,
  restorePsd2ReturnHash,
  type Psd2PaymentReadiness,
} from '../psd2_pay_flow';
import { canInCompany, loadSession, redirectToLogin } from '../session';
import { createBenefitsAndNavController } from './benefits_and_nav';
import { createEmployeesController } from './employees';
import { createPayoutsDialogController } from './payouts_dialog';
import { createRunFormController } from './run_form';
import { createRunsController } from './runs';
import { createSettingsAndFeriepengerController } from './settings_and_feriepenger';
import {
  HASH_TO_TAB,
  LONN_TABS,
  TAB_TO_HASH,
  createLonnPageContext,
  mayManage,
  mayWrite,
  type LonnTab,
} from './state';

export function initLonnPage(): void {
  const ctx = createLonnPageContext();
  const refreshSeq = createRequestSequence();

  const settings = createSettingsAndFeriepengerController(ctx);
  const employees = createEmployeesController(ctx);
  const benefitsAndNav = createBenefitsAndNavController(ctx);
  const runForm = createRunFormController(ctx);
  const runs = createRunsController(ctx);
  const payouts = createPayoutsDialogController(ctx);

  function switchLonnTab(
    tab: LonnTab,
    options: { updateHash?: boolean; scrollTarget?: string } = {},
  ): void {
    const { updateHash = true, scrollTarget } = options;
    for (const key of LONN_TABS) {
      const active = key === tab;
      const btn = el<HTMLButtonElement>(`#tab-btn-${key}`);
      const panel = el<HTMLElement>(`#panel-${key}`);
      btn.setAttribute('aria-selected', String(active));
      btn.tabIndex = active ? 0 : -1;
      show(panel, active);
    }
    if (updateHash && window.location.hash !== TAB_TO_HASH[tab]) {
      window.history.replaceState(null, '', TAB_TO_HASH[tab]);
    }
    if (tab === 'innstillinger' && ctx.company && !ctx.fpAdjLoadedOnce) {
      ctx.fpAdjLoadedOnce = true;
      void settings.loadFeriepengerAdjustmentPreview();
    }
    if (scrollTarget) {
      const targetEl = document.querySelector<HTMLElement>(scrollTarget);
      if (targetEl && !el('#content').hidden) {
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
  }

  function syncTabFromHash(scrollIfTargeted = true): string | undefined {
    const mapped = HASH_TO_TAB[window.location.hash.toLowerCase()];
    const tab: LonnTab = mapped ? mapped.tab : 'kjoringer';
    switchLonnTab(tab, {
      updateHash: false,
      scrollTarget: scrollIfTargeted ? mapped?.scrollTarget : undefined,
    });
    return mapped?.scrollTarget;
  }

  async function refreshAll(): Promise<void> {
    const ticket = refreshSeq.next();
    const companyId = ctx.company.id;
    const memberPromise = canInCompany(ctx.company, 'member:read')
      ? listMembers(companyId).catch(() => [] as Member[])
      : Promise.resolve([] as Member[]);
    const readinessPromise = mayManage(ctx)
      ? loadPsd2PaymentReadiness(companyId)
      : Promise.resolve<Psd2PaymentReadiness>({
          ready: false,
          accounts: [],
          defaultAccountId: null,
        });
    const [s, emps, runList, readyClaims, navList, benList, dedList, pcList, memList, readiness] =
      await Promise.all([
        getPayrollSettings(companyId),
        listEmployees(companyId, ctx.showInactiveEmployees),
        listPayrollRuns(companyId),
        listReadyTravelClaimsForPayroll(companyId),
        listNavRefunds(companyId),
        listEmployeeBenefits(companyId),
        listEmployeeDeductions(companyId),
        listPayCodes(companyId, false),
        memberPromise,
        readinessPromise,
      ]);
    if (!refreshSeq.isCurrent(ticket)) return;
    ctx.members = memList;
    ctx.psd2Readiness = readiness;
    ctx.allLoadedRuns = runList as ExtendedPayrollRun[];
    runs.populateRunsYearFilter(ctx.allLoadedRuns);
    settings.renderSettings(s);
    employees.renderEmployees(emps as ExtendedEmployee[]);
    benefitsAndNav.renderBenefits(benList);
    benefitsAndNav.renderDeductions(dedList);
    benefitsAndNav.renderPayCodes(pcList);
    runForm.renderReadyClaims(readyClaims);
    runs.renderRunsFromFilter();
    benefitsAndNav.renderNavRefunds(navList);
  }

  Object.assign(ctx.actions, {
    switchLonnTab,
    refreshAll,
    renderSettings: settings.renderSettings,
    loadFeriepengerAdjustmentPreview: settings.loadFeriepengerAdjustmentPreview,
    renderEmployees: employees.renderEmployees,
    openEmploymentForm: employees.openEmploymentForm,
    syncBenefitFields: benefitsAndNav.syncBenefitFields,
    syncPayCodeCategoryDefaults: benefitsAndNav.syncPayCodeCategoryDefaults,
    renderBenefits: benefitsAndNav.renderBenefits,
    renderDeductions: benefitsAndNav.renderDeductions,
    renderPayCodes: benefitsAndNav.renderPayCodes,
    renderNavRefunds: benefitsAndNav.renderNavRefunds,
    renderRunOverridesForPeriod: runForm.renderRunOverridesForPeriod,
    renderReadyClaims: runForm.renderReadyClaims,
    renderRuns: runs.renderRuns,
    renderRunsFromFilter: runs.renderRunsFromFilter,
    populateRunsYearFilter: runs.populateRunsYearFilter,
    openPayrollPaymentsDialog: payouts.openPayrollPaymentsDialog,
  });

  // Fanenavigasjon (URL-hash-bevisst)
  for (const key of LONN_TABS) {
    const btn = el<HTMLButtonElement>(`#tab-btn-${key}`);
    btn.addEventListener('click', () => switchLonnTab(key));
    btn.addEventListener('keydown', (ev) => {
      const idx = LONN_TABS.indexOf(key);
      let nextIdx: number | null = null;
      if (ev.key === 'ArrowRight') nextIdx = (idx + 1) % LONN_TABS.length;
      else if (ev.key === 'ArrowLeft') nextIdx = (idx - 1 + LONN_TABS.length) % LONN_TABS.length;
      else if (ev.key === 'Home') nextIdx = 0;
      else if (ev.key === 'End') nextIdx = LONN_TABS.length - 1;
      if (nextIdx !== null) {
        ev.preventDefault();
        const nextTab = LONN_TABS[nextIdx];
        if (nextTab) {
          switchLonnTab(nextTab);
          el<HTMLButtonElement>(`#tab-btn-${nextTab}`).focus();
        }
      }
    });
  }
  window.addEventListener('hashchange', () => {
    syncTabFromHash(true);
  });
  window.addEventListener('pagehide', () => {
    employees.scrubSensitiveInputs();
    benefitsAndNav.scrubSensitiveInputs();
  });
  el('#goto-settings-btn').addEventListener('click', () => {
    switchLonnTab('innstillinger');
    el<HTMLInputElement>('#set-underenhet').focus();
  });

  settings.populateStaticSelects();

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    try {
      const companies = await loadCompanies();
      if (companies.length === 0) {
        window.location.href = '/';
        return;
      }
      const chosen = currentCompany(companies);
      if (chosen === undefined) return;
      ctx.company = chosen;
      el('#orgnr').textContent = companyOrgnrLabel(ctx.company.orgnr);
      if (!canInCompany(ctx.company, 'ledger:read')) {
        setStatus(
          ctx.pageStatus,
          t(
            'Du har ikke tilgang til lønn for dette selskapet.',
            'You do not have access to payroll for this company.',
          ),
        );
        return;
      }
      await refreshAll();
      const restoredHash = restorePsd2ReturnHash(ctx.company.id);
      if (restoredHash && !window.location.hash) {
        window.history.replaceState(
          {},
          '',
          `${window.location.pathname}${window.location.search}${restoredHash}`,
        );
      }
      const pendingScroll = syncTabFromHash(false);
      show(el('#content'), true);
      if (pendingScroll) {
        document.querySelector<HTMLElement>(pendingScroll)?.scrollIntoView({
          behavior: 'smooth',
          block: 'start',
        });
      }
      void handlePsd2PaymentReturn(ctx.company.id, {
        canWrite: mayWrite(ctx),
        canManage: mayManage(ctx),
        onBooked: async () => {
          await refreshAll();
        },
      });
    } catch (err: unknown) {
      setStatus(
        ctx.pageStatus,
        err instanceof ApiError ? err.message : 'Klarte ikke å laste lønnsopplysninger.',
      );
    } finally {
      el('#loading').hidden = true;
    }
  });
}
