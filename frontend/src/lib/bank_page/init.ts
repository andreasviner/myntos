import { getCompanyCatalogue, listDimensions, listParties } from '../api';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { companyOrgnrLabel } from '../format';
import { LANG_EVENT, t } from '../i18n';
import { loadSession, redirectToLogin } from '../session';
import { createCompositeAndVoucherDialogs } from './composite_and_voucher_dialogs';
import { createLinesController } from './lines';
import { createMottakController } from './mottak';
import { createMultiMatchDialog } from './multi_match_dialog';
import { createPsd2SyncController } from './psd2_sync';
import { createRulesController } from './rules';
import {
  createBankPageContext,
  mayWrite,
  message,
  populateBankAccountFilter,
} from './state';
import { createStatementsImportController } from './statements_import';

export function initBankPage(): void {
  const ctx = createBankPageContext();

  const mottak = createMottakController(ctx);
  const lines = createLinesController(ctx);
  const rules = createRulesController(ctx);
  const multiMatch = createMultiMatchDialog(ctx);
  const compositeAndVoucher = createCompositeAndVoucherDialogs(ctx);
  const statementsImport = createStatementsImportController(ctx);
  const psd2Sync = createPsd2SyncController(ctx);

  Object.assign(ctx.actions, {
    refreshOpenMottak: mottak.refreshOpenMottak,
    openBlobPreview: mottak.openBlobPreview,
    incomingEhfSuggestionList: mottak.incomingEhfSuggestionList,
    incomingMailSuggestionList: mottak.incomingMailSuggestionList,
    refreshLines: lines.refreshLines,
    rerenderLinesOnLangChange: lines.rerenderLinesOnLangChange,
    updateBatchRulesBar: lines.updateBatchRulesBar,
    updateLinesPager: lines.updateLinesPager,
    refreshStatements: statementsImport.refreshStatements,
    updateStatementsPager: statementsImport.updateStatementsPager,
    syncCsvOnLangChange: statementsImport.syncCsvOnLangChange,
    refreshRules: rules.refreshRules,
    refreshPsd2Accounts: psd2Sync.refreshPsd2Accounts,
    openMultiMatchDialog: multiMatch.openMultiMatchDialog,
    openCompositeDialog: compositeAndVoucher.openCompositeDialog,
    openMultiVoucherDialog: compositeAndVoucher.openMultiVoucherDialog,
    openEntryDetailsDialog: psd2Sync.openEntryDetailsDialog,
  });

  document.addEventListener(LANG_EVENT, () => {
    if (!ctx.company) return;
    populateBankAccountFilter(ctx);
    lines.rerenderLinesOnLangChange();
    lines.updateBatchRulesBar();
    lines.updateLinesPager();
    statementsImport.updateStatementsPager();
    statementsImport.syncCsvOnLangChange();
  });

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
      populateBankAccountFilter(ctx);
      if (mayWrite(ctx)) {
        const [loadedCatalogue, loadedParties, loadedDimensions] = await Promise.all([
          getCompanyCatalogue(ctx.company.id),
          listParties(ctx.company.id),
          listDimensions(ctx.company.id),
          mottak.refreshOpenMottak(),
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
      setStatus(
        ctx.pageStatus,
        message(error, t('Vi fikk ikke hentet selskapet.', 'Could not load the company.')),
      );
    } finally {
      el('#loading').hidden = true;
    }
  });
}
