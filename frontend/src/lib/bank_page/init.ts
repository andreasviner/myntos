import { ApiError, getCompanyCatalogue, getSubledger, listDimensions, listParties } from '../api';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { companyOrgnrLabel } from '../format';
import { LANG_EVENT, t } from '../i18n';
import { isMottakDirectAccountEnabled } from '../mottak_account_picker';
import { loadSession, redirectToLogin } from '../session';
import { createCompositeAndVoucherDialogs } from './composite_and_voucher_dialogs';
import { createLinesController } from './lines';
import { createMottakController } from './mottak';
import { createMultiMatchDialog } from './multi_match_dialog';
import { createPdfImportController } from './pdf_import';
import { createPsd2SyncController } from './psd2_sync';
import { createRulesController } from './rules';
import {
  createBankPageContext,
  mayRead,
  mayWrite,
  message,
  populateBankAccountFilter,
} from './state';
import { createStatementsImportController } from './statements_import';
import { buildOpenBalanceMap, subledgerCutoffDateIso } from './subledger_settlement';

export function initBankPage(): void {
  const ctx = createBankPageContext();

  const mottak = createMottakController(ctx);
  const lines = createLinesController(ctx);
  const rules = createRulesController(ctx);
  const multiMatch = createMultiMatchDialog(ctx);
  const compositeAndVoucher = createCompositeAndVoucherDialogs(ctx);
  const pdfImport = createPdfImportController(ctx);
  const statementsImport = createStatementsImportController(ctx, {
    onPdfFileSelected: (file) => pdfImport.loadPdfFile(file),
  });
  const psd2Sync = createPsd2SyncController(ctx);

  let subledgerSeq = 0;

  async function refreshSubledgers(): Promise<void> {
    if (!ctx.company || !mayWrite(ctx)) return;
    const companyId = ctx.company.id;
    const seq = ++subledgerSeq;
    const cutoff = subledgerCutoffDateIso();
    const [customers, suppliers] = await Promise.all([
      getSubledger(companyId, { type: 'kunde', per: cutoff }).catch(() => null),
      getSubledger(companyId, { type: 'leverandor', per: cutoff }).catch(() => null),
    ]);
    if (seq !== subledgerSeq || ctx.company?.id !== companyId) return;
    if (customers !== null) ctx.customerOpenBalances = buildOpenBalanceMap(customers);
    if (suppliers !== null) ctx.supplierOpenBalances = buildOpenBalanceMap(suppliers);
  }

  Object.assign(ctx.actions, {
    refreshOpenMottak: mottak.refreshOpenMottak,
    refreshSubledgers,
    openBlobPreview: mottak.openBlobPreview,
    incomingEhfSuggestionList: mottak.incomingEhfSuggestionList,
    incomingMailSuggestionList: mottak.incomingMailSuggestionList,
    refreshLines: lines.refreshLines,
    rerenderLinesOnLangChange: lines.rerenderLinesOnLangChange,
    updateBatchRulesBar: lines.updateBatchRulesBar,
    updateLinesPager: lines.updateLinesPager,
    refreshStatements: statementsImport.refreshStatements,
    updateStatementsPager: statementsImport.updateStatementsPager,
    updateStatementsSummary: statementsImport.updateStatementsSummary,
    syncCsvOnLangChange: statementsImport.syncCsvOnLangChange,
    syncImportDisclosureDefault: statementsImport.syncImportDisclosureDefault,
    refreshRules: rules.refreshRules,
    updateRulesSummary: rules.updateRulesSummary,
    refreshPsd2Accounts: psd2Sync.refreshPsd2Accounts,
    openMultiMatchDialog: multiMatch.openMultiMatchDialog,
    openCompositeDialog: compositeAndVoucher.openCompositeDialog,
    openMultiVoucherDialog: compositeAndVoucher.openMultiVoucherDialog,
    openEntryDetailsDialog: psd2Sync.openEntryDetailsDialog,
  });

  document.addEventListener(LANG_EVENT, () => {
    if (!ctx.company || !mayRead(ctx)) return;
    populateBankAccountFilter(ctx);
    lines.rerenderLinesOnLangChange();
    lines.updateBatchRulesBar();
    lines.updateLinesPager();
    statementsImport.updateStatementsPager();
    statementsImport.syncCsvOnLangChange();
    pdfImport.syncOnLangChange();
    rules.rerenderRulesOnLangChange();
    psd2Sync.rerenderPsd2OnLangChange();
  });

  function openHashSection(): void {
    const hash = window.location.hash;
    if (hash === '#importer') {
      ctx.importDetailsTouchedByUser = true;
      ctx.importDetails.open = true;
    } else if (hash === '#bankregler') {
      ctx.rulesDetails.open = true;
    } else if (hash === '#kontoutskrifter') {
      ctx.statementsDetails.open = true;
    }
  }
  openHashSection();
  window.addEventListener('hashchange', openHashSection);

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
      ctx.user = session.user;
      ctx.directAccountMode = isMottakDirectAccountEnabled(session.user);
      el('#orgnr').textContent = companyOrgnrLabel(ctx.company.orgnr);
      if (!mayRead(ctx)) {
        setStatus(
          ctx.pageStatus,
          t(
            'Du har ikke tilgang til å lese bankavstemming.',
            'You do not have permission to view bank reconciliation.',
          ),
        );
        return;
      }
      populateBankAccountFilter(ctx);
      if (mayWrite(ctx)) {
        const [loadedCatalogue, loadedParties, loadedDimensions] = await Promise.all([
          getCompanyCatalogue(ctx.company.id),
          listParties(ctx.company.id),
          listDimensions(ctx.company.id),
          mottak.refreshOpenMottak(),
          refreshSubledgers(),
        ]);
        ctx.catalogue = loadedCatalogue;
        ctx.parties = loadedParties;
        ctx.dimensions = loadedDimensions;
      }
      show(el('#import-card'), mayWrite(ctx));
      show(el('#lines-card'), true);
      show(el('#rules-card'), true);
      show(el('#rules-actions'), mayWrite(ctx));
      await Promise.all([
        lines.refreshLines(),
        statementsImport.refreshStatements(),
        rules.refreshRules(),
        psd2Sync.refreshPsd2Accounts(true),
      ]);
    } catch (error: unknown) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        ctx.pageStatus,
        message(error, t('Vi fikk ikke hentet selskapet.', 'Could not load the company.')),
      );
    } finally {
      el('#loading').hidden = true;
    }
  });
}
