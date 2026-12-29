/**
 * Entry point and lifecycle wiring for `/verdipapirer/`.
 */
import {
  ApiError,
  getSecuritiesOverview,
  listFormueValuations,
  listSecurities,
  type Company,
} from '../api';
import { createRequestSequence } from '../async_guards';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus } from '../dom';
import { companyOrgnrLabel } from '../format';
import { t } from '../i18n';
import { loadSession, redirectToLogin } from '../session';
import { bindBrokerCsvImport } from './csv_import';
import { bindSecurityDialogs } from './events_dialog';
import {
  bindAccountsForms,
  renderAccountsSection,
  renderReconciliationSection,
} from './render_accounts';
import {
  bindFormueForm,
  renderValuations,
  resetFormueForm,
  syncAssetKindFields,
} from './render_formue';
import {
  bindSecurityForm,
  editSecurity,
  renderSecurities,
  renderSummary,
} from './render_securities';
import { createInitialFlags, type VerdipapirContext } from './state';

const MIN_YEAR = 2000;
const MAX_YEAR = 2100;

function initialYear(): number {
  const asked = Number(new URLSearchParams(window.location.search).get('aar'));
  if (Number.isInteger(asked) && asked >= MIN_YEAR && asked <= MAX_YEAR) return asked;
  return new Date().getFullYear();
}

export function initVerdipapirerPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');
  const yearPrevBtn = el<HTMLButtonElement>('#year-prev');
  const yearNextBtn = el<HTMLButtonElement>('#year-next');
  const refreshSeq = createRequestSequence();
  const startYear = initialYear();
  let loadedYear = startYear;

  yearPrevBtn.disabled = true;
  yearNextBtn.disabled = true;

  const ctx: VerdipapirContext = {
    company: undefined as unknown as Company,
    year: startYear,
    securities: [],
    overview: null,
    valuations: [],
    ...createInitialFlags(() => ctx.company),
    refresh: async (reloadCompany = false) => {
      if (!ctx.company) return;
      const ticket = refreshSeq.next();
      const targetYear = ctx.year;
      try {
        if (reloadCompany) {
          const companies = await loadCompanies();
          if (!refreshSeq.isCurrent(ticket)) return;
          const fresh = companies.find((c) => c.id === ctx.company.id) ?? currentCompany(companies);
          if (fresh) ctx.company = fresh;
        }
        el('#year').textContent = String(targetYear);
        el<HTMLAnchorElement>('#to-skattemelding').href = `/skattemelding/#${targetYear}`;
        const [secList, overview, valList] = await Promise.all([
          listSecurities(ctx.company.id),
          getSecuritiesOverview(ctx.company.id, targetYear),
          listFormueValuations(ctx.company.id, targetYear),
        ]);
        if (!refreshSeq.isCurrent(ticket)) return;
        loadedYear = targetYear;
        ctx.securities = secList.securities;
        ctx.overview = overview;
        ctx.valuations = valList.valuations;
        renderAccountsSection(ctx);
        renderSecurities(ctx);
        renderReconciliationSection(ctx);
        renderValuations(ctx);
        renderSummary(ctx);
        brokerCsv.syncVisibility();
        yearPrevBtn.disabled = ctx.year <= MIN_YEAR;
        yearNextBtn.disabled = ctx.year >= MAX_YEAR;
      } catch (error: unknown) {
        if (!refreshSeq.isCurrent(ticket)) return;
        throw error;
      }
    },
    openSecurityDialog: () => {},
    openTransferReversalDialog: () => {},
    editSecurity,
  };

  const dialogs = bindSecurityDialogs(ctx);
  ctx.openSecurityDialog = dialogs.openForSecurity;
  ctx.openTransferReversalDialog = dialogs.openForTransferReversal;

  const brokerCsv = bindBrokerCsvImport(ctx);
  bindAccountsForms(ctx);
  bindSecurityForm(ctx);
  bindFormueForm(ctx);

  function changeYear(step: number): void {
    if (!ctx.company) return;
    const nextYear = ctx.year + step;
    if (nextYear < MIN_YEAR || nextYear > MAX_YEAR) return;
    ctx.year = nextYear;
    resetFormueForm();
    void ctx.refresh().catch((error: unknown) => {
      if (ctx.year === nextYear) {
        ctx.year = loadedYear;
        el('#year').textContent = String(loadedYear);
        el<HTMLAnchorElement>('#to-skattemelding').href = `/skattemelding/#${loadedYear}`;
        yearPrevBtn.disabled = loadedYear <= MIN_YEAR;
        yearNextBtn.disabled = loadedYear >= MAX_YEAR;
      }
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke hentet året.', 'Could not load the selected year.'),
      );
    });
  }

  yearPrevBtn.addEventListener('click', () => changeYear(-1));
  yearNextBtn.addEventListener('click', () => changeYear(1));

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
      const current = currentCompany(companies);
      if (current === undefined) return;
      ctx.company = current;
      el('#orgnr').textContent = companyOrgnrLabel(ctx.company.orgnr);
      syncAssetKindFields();
      await ctx.refresh();
      el('#loading').hidden = true;
      el('#content').hidden = false;
    } catch (error: unknown) {
      el('#loading').hidden = true;
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Vi fikk ikke hentet verdipapirer og formue.',
              'Could not load securities and wealth valuations.',
            ),
      );
    }
  });
}
