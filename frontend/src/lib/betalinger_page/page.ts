/** Page bootstrap and tab controller for `/betalinger/`. */

import {
  ApiError,
  getKontoplan,
  listBankLines,
  listPayrollRuns,
  listSupplierInvoices,
  listUnmatchedBankVouchers,
  type BankLine,
  type Company,
  type LedgerAccount,
  type PayrollRun,
  type SupplierInvoice,
  type UnmatchedBankVoucher,
} from '../api';
import {
  getBankAccountReconciliation,
  listOcrImports,
  listPaymentBatches,
} from '../api_bank_payments';
import { currentCompany, loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { companyOrgnrLabel, formatCurrencyAmount as formatBatchAmount } from '../format';
import { t } from '../i18n';
import { canInCompany, loadSession, redirectToLogin } from '../session';
import { createKontoavstemmingController } from './kontoavstemming';
import {
  buildLegacyBankkoblingRedirect,
  errorMessage,
  localizedDirection,
  localizedReconciliationBadge,
  makeBadge,
} from './labels';
import { createOcrController, OCR_PAGE_LIMIT } from './ocr';
import { BATCHES_PAGE_LIMIT, createRemitteringController } from './remittering';

type TabKey = 'remittering' | 'ocr' | 'kontoavstemming';

const TABS: readonly TabKey[] = ['remittering', 'ocr', 'kontoavstemming'];

function initialTabFromHash(hash: string): TabKey {
  const clean = hash.replace(/^#/, '').trim().toLowerCase();
  if (clean === 'ocr') return 'ocr';
  if (clean === 'kontoavstemming') return 'kontoavstemming';
  return 'remittering';
}

export function mountBetalingerPage(): void {
  // Legacy links and any in-flight BankID returns targeting `/betalinger/#bankkobling`
  // redirect straight to Bank integration under Innstillinger -> Tilkoblinger.
  const legacyRedirect = buildLegacyBankkoblingRedirect(
    window.location.search,
    window.location.hash,
  );
  if (legacyRedirect !== null) {
    window.location.replace(legacyRedirect);
    return;
  }

  let company: Company | null = null;
  let currentUserId: number | null = null;
  let openBills: SupplierInvoice[] = [];
  let postedRuns: PayrollRun[] = [];
  let chartAccounts: LedgerAccount[] = [];
  let unmatchedVouchers: UnmatchedBankVoucher[] = [];
  let unmatchedBankLines: BankLine[] = [];

  const mayWrite = (): boolean => canInCompany(company, 'ledger:write');
  const mayManage = (): boolean => canInCompany(company, 'organization:manage');

  const pageStatus = el<HTMLElement>('#betalinger-page-status');
  const loadingBox = el<HTMLElement>('#betalinger-loading');
  const workspace = el<HTMLElement>('#betalinger-workspace');
  const orgnrEl = el<HTMLElement>('#betalinger-orgnr');

  function activateTab(tab: TabKey): void {
    for (const key of TABS) {
      const btn = el<HTMLButtonElement>(`#tab-btn-${key}`);
      const panel = el<HTMLElement>(`#panel-${key}`);
      const active = key === tab;
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
      show(panel, active);
    }
  }

  for (const btn of document.querySelectorAll<HTMLButtonElement>('.tab-btn')) {
    btn.addEventListener('click', () => {
      const key = btn.dataset.tab as TabKey | undefined;
      if (key) activateTab(key);
    });
  }

  const remittering = createRemitteringController({
    getCompany: () => company,
    getCurrentUserId: () => currentUserId,
    getOpenBills: () => openBills,
    getPostedRuns: () => postedRuns,
    mayWrite,
    mayManage,
  });

  const ocr = createOcrController({
    getCompany: () => company,
    setCompany: (saved) => {
      company = saved;
    },
    mayWrite,
  });

  const kontoavstemming = createKontoavstemmingController({
    getCompany: () => company,
    getChartAccounts: () => chartAccounts,
    getUnmatchedVouchers: () => unmatchedVouchers,
    setUnmatchedVouchers: (rows) => {
      unmatchedVouchers = rows;
    },
    getUnmatchedBankLines: () => unmatchedBankLines,
    setUnmatchedBankLines: (rows) => {
      unmatchedBankLines = rows;
    },
    mayWrite,
    mayManage,
    errorMessage,
    formatBatchAmount,
    localizedDirection,
    localizedReconciliationBadge,
    makeBadge,
  });

  async function init(): Promise<void> {
    try {
      const session = await loadSession();
      if (session === null) {
        redirectToLogin();
        return;
      }
      currentUserId = session.user.id;
      const companies = await loadCompanies();
      const active = currentCompany(companies);
      if (!active) {
        show(loadingBox, false);
        setStatus(
          pageStatus,
          t(
            'Ingen selskaper funnet på denne brukeren ennå.',
            'No companies found for this user yet.',
          ),
        );
        return;
      }
      company = active;
      orgnrEl.textContent = companyOrgnrLabel(company.orgnr);

      const canManage = mayManage();
      show(el<HTMLElement>('#batch-create-card'), mayWrite());
      show(el<HTMLElement>('#manual-payment-fieldset'), canManage);
      const twoPersonBox = el<HTMLInputElement>('#batch-two-person');
      twoPersonBox.disabled = !canManage;
      if (!canManage) twoPersonBox.checked = true;
      show(el<HTMLElement>('#batch-two-person-note'), !canManage);
      show(el<HTMLElement>('#ocr-upload-card'), mayWrite());

      const thisYear = new Date().getFullYear();
      const [batches, ocrFiles, glComp, billsRes, runsRes, kontoplanRes, vRes, lRes] =
        await Promise.all([
          listPaymentBatches(company.id, undefined, { limit: BATCHES_PAGE_LIMIT, offset: 0 }),
          listOcrImports(company.id, OCR_PAGE_LIMIT, 0),
          getBankAccountReconciliation(company.id),
          listSupplierInvoices(company.id, 'ubetalt', null, { limit: 500 }).catch(() => null),
          listPayrollRuns(company.id).catch(() => []),
          getKontoplan(company.id, thisYear).catch(() => null),
          mayWrite() ? listUnmatchedBankVouchers(company.id).catch(() => []) : Promise.resolve([]),
          mayWrite() ? listBankLines(company.id, 'uavstemt').catch(() => []) : Promise.resolve([]),
        ]);

      openBills = billsRes?.items ?? [];
      postedRuns = runsRes.filter((r) => r.status === 'bokfort');
      chartAccounts = kontoplanRes?.accounts ?? [];
      unmatchedVouchers = vRes;
      unmatchedBankLines = lRes;

      remittering.populateBatchSelectors();
      ocr.renderOcrKidSummary();
      remittering.setInitialBatches(batches);
      ocr.setInitialOcrFiles(ocrFiles);
      kontoavstemming.renderGlComparison(glComp);
      kontoavstemming.renderSplitVoucherHelper();
      activateTab(initialTabFromHash(window.location.hash));

      show(loadingBox, false);
      show(workspace, true);
    } catch (error) {
      show(loadingBox, false);
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      setStatus(
        pageStatus,
        errorMessage(
          error,
          t('Fikk ikke hentet betalingsoversikten.', 'Could not load the payments overview.'),
        ),
      );
    }
  }

  void init();
}
