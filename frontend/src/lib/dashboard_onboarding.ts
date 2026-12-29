/**
 * Day-1 First-Action Hub and dismissible import shortcut for the signed-in
 * overview (`/`).
 *
 * Keeps a brand-new 0-voucher company calm and focused: offers tailored first
 * actions plus a compact live setup progress bar powered by
 * `GET /api/v1/companies/{id}/oppsett` (linking to `/organisasjon/#oppsett`),
 * while temporarily hiding empty tables, zeroed 90-day forecasts, and stacking
 * banners until the first entry is posted or the user switches to the full
 * overview.
 */

import { isZeroDecimal } from './amount';
import {
  getCompanySetup,
  type CashForecast,
  type Company,
  type CompanySetupStatus,
  type SaftImport,
  type Summary,
} from './api';
import { el, show } from './dom';
import { t } from './i18n';
import { canInCompany, isTestCompany } from './session';

const FIRST_RUN_DISMISSED_KEY = 'myntos.first-run-dismissed';
const IMPORT_DISMISSED_KEY = 'myntos.import-invite-dismissed';

export interface FirstRunAction {
  href: string;
  title: string;
  description: string;
}

function readDismissedSet(storageKey: string): Set<number> {
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (raw === null) return new Set();
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((item): item is number => typeof item === 'number'));
  } catch {
    return new Set();
  }
}

function writeDismissedId(storageKey: string, companyId: number): void {
  try {
    const ids = readDismissedSet(storageKey);
    ids.add(companyId);
    window.localStorage.setItem(storageKey, JSON.stringify([...ids]));
  } catch {
    // Locked-down storage should never block dismissing an onboarding card.
  }
}

export function isFirstRunDismissed(companyId: number): boolean {
  return readDismissedSet(FIRST_RUN_DISMISSED_KEY).has(companyId);
}

export function dismissFirstRun(companyId: number): void {
  writeDismissedId(FIRST_RUN_DISMISSED_KEY, companyId);
}

export function isImportInviteDismissed(companyId: number): boolean {
  return readDismissedSet(IMPORT_DISMISSED_KEY).has(companyId);
}

export function dismissImportInvite(companyId: number): void {
  writeDismissedId(IMPORT_DISMISSED_KEY, companyId);
}

/** True when a 90-day cash forecast contains only zeros and no warnings. */
export function isZeroForecast(forecast: CashForecast): boolean {
  return (
    isZeroDecimal(forecast.opening_balance) &&
    isZeroDecimal(forecast.ending_balance) &&
    isZeroDecimal(forecast.total_inflows) &&
    isZeroDecimal(forecast.total_outflows) &&
    forecast.warnings.length === 0
  );
}

/** True when an import job is in progress, awaiting review, or failed (never hide these). */
export function hasActionableImportJob(job: SaftImport | null): boolean {
  return job !== null && job.status !== 'posted';
}

export interface FirstRunDecisionInput {
  company: Company;
  summary: Summary;
  recentCount: number;
  booksBehind: boolean;
  hasActiveImportJob: boolean;
  dismissed: boolean;
}

/** Decide whether `/` should show the calm Day-1 First-Action Hub for this company. */
export function shouldShowFirstRunHub(input: FirstRunDecisionInput): boolean {
  if (input.dismissed) return false;
  if (input.summary.entry_count > 0 || input.recentCount > 0) return false;
  if (input.booksBehind) return false;
  if (input.hasActiveImportJob) return false;
  return canInCompany(input.company, 'ledger:write');
}

/** Build tailored Day-1 next-step links for real companies, private individuals, or test companies. */
export function firstRunActionsFor(company: Company): FirstRunAction[] {
  if (isTestCompany(company)) {
    return [
      {
        href: '/faktura/',
        title: t('Lag en testfaktura', 'Create a test invoice'),
        description: t(
          'Prøv fakturering i øvingsmodus uten at noe sendes ut.',
          'Try invoicing in practice mode without sending anything out.',
        ),
      },
      {
        href: '/kontantstrom/?retning=ut',
        title: t('Registrer et testbilag', 'Record a test voucher'),
        description: t(
          'Last opp et bilde eller før en utgift eller inntekt.',
          'Upload a receipt or record an expense or income.',
        ),
      },
      {
        href: '/regnskap/',
        title: t('Se rapporter og kontoplan', 'View reports and accounts'),
        description: t(
          'Utforsk resultat, balanse og NS 4102-kontoplan.',
          'Explore profit and loss, balance sheet, and the NS 4102 chart of accounts.',
        ),
      },
    ];
  }

  if (company.is_private === true || company.orgnr === null) {
    return [
      {
        href: '/faktura/',
        title: t('Lag første faktura', 'Create first invoice'),
        description: t(
          'Send faktura uten mva med navnet og adressen din.',
          'Send a VAT-free invoice with your name and address.',
        ),
      },
      {
        href: '/kontantstrom/?retning=inn',
        title: t('Registrer første betaling', 'Record first payment'),
        description: t(
          'Før innbetaling eller utgift med kvittering.',
          'Record a payment or expense with a receipt.',
        ),
      },
    ];
  }

  return [
    {
      href: '/tidligere-program/',
      title: t('Hent fra tidligere program', 'Import from previous software'),
      description: t(
        'Last opp SAF-T, Tripletex, Fiken, Kronel eller andre eksportfiler.',
        'Upload SAF-T, Tripletex, Fiken, Kronel, or other export files.',
      ),
    },
    {
      href: '/faktura/',
      title: t('Lag første faktura', 'Create first invoice'),
      description: t(
        'Opprett og send faktura som PDF eller e-faktura (EHF).',
        'Create and send an invoice as PDF or e-invoice (EHF).',
      ),
    },
    {
      href: '/kontantstrom/?retning=ut',
      title: t('Registrer første bilag', 'Record first voucher'),
      description: t(
        'Last opp kvittering eller før første utgift eller inntekt.',
        'Upload a receipt or record your first expense or income.',
      ),
    },
  ];
}

function renderSetupSummary(setup: CompanySetupStatus): void {
  const row = el('#first-run-setup');
  if (
    setup.all_done ||
    !Number.isFinite(setup.total_count) ||
    !Number.isFinite(setup.completed_count) ||
    !Number.isFinite(setup.remaining_count) ||
    setup.total_count <= 0 ||
    setup.remaining_count <= 0
  ) {
    show(row, false);
    return;
  }
  const pct = Math.max(
    0,
    Math.min(100, Math.round((setup.completed_count / setup.total_count) * 100)),
  );
  const fill = el<HTMLElement>('#first-run-setup-fill');
  fill.style.width = `${pct}%`;
  const nextStep = setup.steps.find((step) => !step.completed && step.can_complete);
  const progressText = t(
    `Oppsett for selskapet: ${setup.completed_count} av ${setup.total_count} fullført`,
    `Company setup: ${setup.completed_count} of ${setup.total_count} complete`,
  );
  el('#first-run-setup-text').textContent =
    nextStep !== undefined ? `${progressText} · ${nextStep.title}` : progressText;
  show(row, true);
}

export interface DashboardFirstRunDeps {
  getActiveCompany: () => Company | null;
  onVisibilityChanged: (visible: boolean) => void;
}

export interface DashboardFirstRunController {
  wire: () => void;
  reset: () => void;
  isVisible: () => boolean;
  update: (params: {
    company: Company;
    summary: Summary;
    recentCount: number;
    booksBehind: boolean;
    hasActiveImportJob: boolean;
  }) => boolean;
}

export function createDashboardFirstRun(
  deps: DashboardFirstRunDeps,
): DashboardFirstRunController {
  let visible = false;
  let setupTicket = 0;

  function applyVisibility(nextVisible: boolean): void {
    visible = nextVisible;
    show(el('#first-run-hub'), visible);
    show(el('#overview-activity'), !visible);
    deps.onVisibilityChanged(visible);
  }

  function wire(): void {
    el<HTMLButtonElement>('#first-run-dismiss').addEventListener('click', () => {
      const company = deps.getActiveCompany();
      if (company !== null) dismissFirstRun(company.id);
      applyVisibility(false);
    });
  }

  function reset(): void {
    setupTicket += 1;
    show(el('#first-run-setup'), false);
    applyVisibility(false);
  }

  function update(params: {
    company: Company;
    summary: Summary;
    recentCount: number;
    booksBehind: boolean;
    hasActiveImportJob: boolean;
  }): boolean {
    const showHub = shouldShowFirstRunHub({
      company: params.company,
      summary: params.summary,
      recentCount: params.recentCount,
      booksBehind: params.booksBehind,
      hasActiveImportJob: params.hasActiveImportJob,
      dismissed: isFirstRunDismissed(params.company.id),
    });
    if (!showHub) {
      setupTicket += 1;
      show(el('#first-run-setup'), false);
      applyVisibility(false);
      return false;
    }

    const isTest = isTestCompany(params.company);
    const isPrivate = params.company.is_private === true || params.company.orgnr === null;
    el('#first-run-title').textContent = isTest
      ? t('Kom i gang med testforetaket', 'Get started with the test company')
      : t('Kom i gang med regnskapet', 'Get started with your books');
    el('#first-run-hint').textContent = isTest
      ? t(
          'Testforetaket er tomt ennå. Prøv faktura, bilag og rapporter uten å påvirke ekte regnskap.',
          'The test company is empty so far. Try invoices, vouchers, and reports without affecting real books.',
        )
      : isPrivate
        ? t(
            'Alt er klart for fakturering uten mva. Lag din første faktura eller registrer en betaling.',
            'Everything is ready for VAT-free invoicing. Create your first invoice or record a payment.',
          )
        : t(
            'Regnskapet er tomt ennå. Velg hvor du vil begynne, så fylles oversikten inn automatisk.',
            'The books are empty so far. Pick where to start and the overview will fill in automatically.',
          );

    const actions = firstRunActionsFor(params.company);
    const list = el('#first-run-actions');
    list.replaceChildren(
      ...actions.map((action) => {
        const link = document.createElement('a');
        link.className = 'first-run-action';
        link.href = action.href;
        const heading = document.createElement('span');
        heading.className = 'first-run-action-title';
        heading.textContent = action.title;
        const desc = document.createElement('span');
        desc.className = 'first-run-action-desc';
        desc.textContent = action.description;
        link.append(heading, desc);
        return link;
      }),
    );

    show(el('#first-run-setup'), false);
    applyVisibility(true);

    const ticket = ++setupTicket;
    const companyId = params.company.id;
    void getCompanySetup(companyId)
      .then((setup) => {
        if (ticket !== setupTicket || deps.getActiveCompany()?.id !== companyId || !visible) {
          return;
        }
        renderSetupSummary(setup);
      })
      .catch(() => {
        // Optional progress rail: omit quietly if the setup endpoint fails.
      });

    return true;
  }

  return {
    wire,
    reset,
    isVisible: () => visible,
    update,
  };
}
