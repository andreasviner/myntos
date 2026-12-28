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

function initialYear(): number {
  const asked = Number(new URLSearchParams(window.location.search).get('aar'));
  if (Number.isInteger(asked) && asked >= 2000 && asked <= 2100) return asked;
  return new Date().getFullYear();
}

export function initVerdipapirerPage(): void {
  const pageStatus = el<HTMLParagraphElement>('#page-status');

  const ctx: VerdipapirContext = {
    company: undefined as unknown as Company,
    year: initialYear(),
    securities: [],
    overview: null,
    valuations: [],
    ...createInitialFlags(() => ctx.company),
    refresh: async (reloadCompany = false) => {
      if (reloadCompany) {
        const companies = await loadCompanies();
        const fresh = companies.find((c) => c.id === ctx.company.id) ?? currentCompany(companies);
        if (fresh) ctx.company = fresh;
      }
      el('#year').textContent = String(ctx.year);
      el<HTMLAnchorElement>('#to-skattemelding').href = `/skattemelding/#${ctx.year}`;
      const [secList, overview, valList] = await Promise.all([
        listSecurities(ctx.company.id),
        getSecuritiesOverview(ctx.company.id, ctx.year),
        listFormueValuations(ctx.company.id, ctx.year),
      ]);
      ctx.securities = secList.securities;
      ctx.overview = overview;
      ctx.valuations = valList.valuations;
      renderAccountsSection(ctx);
      renderSecurities(ctx);
      renderReconciliationSection(ctx);
      renderValuations(ctx);
      renderSummary(ctx);
      brokerCsv.syncVisibility();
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
    ctx.year += step;
    resetFormueForm();
    void ctx.refresh().catch((error: unknown) => {
      setStatus(
        pageStatus,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke hentet året.', 'Could not load the selected year.'),
      );
    });
  }

  el('#year-prev').addEventListener('click', () => changeYear(-1));
  el('#year-next').addEventListener('click', () => changeYear(1));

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
