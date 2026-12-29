/**
 * Client-side controller for the `/` home page (both the signed-in overview
 * cloned from `<template id="dashboard-view">` and the signed-in public-home
 * banner toggle on `/?forside=1` / `/#kronel`).
 *
 * Extracted from `src/pages/index.astro` so the Astro entry page stays focused
 * on markup and pre-paint bootstrap.
 */

import {
  ApiError,
  getCashForecast,
  getFrister,
  getSummary,
  listCashFlow,
  listSaftImports,
  type CashForecast,
  type Company,
  type Session,
  type Summary,
} from './api';
import { getOpenBankingOverview } from './api_bank_payments';
import { openCompanyMenu } from './chrome';
import { reportUnexpectedError } from './clienterrors';
import { currentCompany, loadCompanies, syncPortalReturnLinks } from './company';
import {
  createDashboardCommunityCard,
  type DashboardCommunityCardController,
} from './dashboard_community';
import {
  createDashboardEhfNudge,
  type DashboardEhfNudgeController,
} from './dashboard_ehf_nudge';
import { populateForecastTile, renderDeadlines } from './dashboard_forward';
import { loadDashboardMvaGoal, wireMvaGoalCard } from './dashboard_goals';
import { createDashboardHub, type DashboardHubController } from './dashboard_hub';
import {
  createDashboardFirstRun,
  dismissImportInvite,
  hasActionableImportJob,
  isZeroForecast,
  type DashboardFirstRunController,
} from './dashboard_onboarding';
import { wirePsd2LiveSync } from './dashboard_psd2';
import { el, maybe, setStatus, show } from './dom';
import { isKiAvailable } from './features';
import { orgnummer } from './format';
import { mountHomeKiController, type HomeKiController } from './home_ki_controller';
import { createHomeMynt } from './home_mynt';
import {
  renderHomeImportInvite,
  renderHomeRecent,
  renderHomeSummary,
} from './home_overview_tables';
import { isPublicHomeRequest, shouldExitPublicHomeOnHashChange } from './homeview';
import { t } from './i18n';
import { clearPendingEhfSetup } from './peppol';
import { callbackErrorMessage } from './providers';
import { booksBehind } from './regnskap';
import { currentImport } from './saftimport';
import {
  can,
  canInCompany,
  isSessionUnreachable,
  loadSession,
  setActiveCompany,
} from './session';

const RECENT_LIMIT = 6;

export function initDashboardPage(): void {
  /*
    The placeholder shapes the *markup* ships with are still there, in
    index.astro, and they are what the first paint shows. The JavaScript copies
    of them used to live here for the one case that had to build them at
    runtime: switching company on this page, which redrew in place and would
    otherwise have left the previous company's totals sitting under the new
    company's name.

    That switch now happens in the header and reloads the page, so the moment
    it guarded against no longer exists.
  */

  /*
    Oversikten finnes ikke i dokumentet før `mountDashboard` har satt den inn
    fra malen, så elementene hentes der og ikke når modulen lastes. Ingen av
    funksjonene under kalles før det har skjedd.
  */
  let homeKi!: HomeKiController;
  const mynt = createHomeMynt();
  let ehfNudge!: DashboardEhfNudgeController;
  let firstRun!: DashboardFirstRunController;
  let communityCard!: DashboardCommunityCardController;
  let hub!: DashboardHubController;
  let activeCompanyRecord: Company | null = null;
  let latestSummary: Summary | null = null;
  let latestRecentCount = 0;
  let latestForecast: CashForecast | null = null;
  let latestImports: Awaited<ReturnType<typeof listSaftImports>> | null = null;
  let status!: HTMLParagraphElement;
  let loading!: HTMLDivElement;
  let empty!: HTMLDivElement;
  let overview!: HTMLDivElement;
  let controls!: HTMLDivElement;

  /** Every company the caller can reach. */
  let companies: Company[] = [];

  function syncCommunityCard(): void {
    if (latestSummary === null) return;
    communityCard.update({
      summary: latestSummary,
      recentCount: latestRecentCount,
      booksBehind: booksBehind(latestSummary) !== null,
      firstRunVisible: firstRun.isVisible(),
    });
  }

  /**
   * Sett inn oversikten fra malen, hvis skriptet i siden ikke alt har gjort det,
   * og hent elementene den består av.
   *
   * Hilsenen fylles her også. Toppen fyller den fra /auth/me i `applyChrome`,
   * men det skjer før denne, og en oversikt som ble satt inn etterpå, ville
   * stått med «Hei, der». Selskapets navn trenger ingen slik hjelp:
   * `setActiveCompany` maler det når selskapet er kjent.
   */
  function mountDashboard(session: Session): void {
    const host = el<HTMLElement>('#dashboard');
    if (host.childElementCount === 0) {
      host.append(el<HTMLTemplateElement>('#dashboard-view').content.cloneNode(true));
    }
    // Oversikten er fanen man har åpen hele dagen, og der holder navnet. Satt
    // her og ikke i skriptet i siden, som bare vet hva hintet sa: et hint fra
    // en innlogging som er utløpt, ville ellers gitt forsiden feil tittel.
    document.title = 'Myntos';
    for (const node of host.querySelectorAll<HTMLElement>('[data-session-name]')) {
      node.textContent = session.user.full_name || session.user.email;
    }
    homeKi = mountHomeKiController(() => activeCompanyRecord, {
      onWork: (work) => mynt.ki(work),
      onInvoiceIssued: () => {
        const current = activeCompanyRecord;
        if (current === null) return;
        const targetId = current.id;
        void getSummary(targetId)
          .then((fresh) => {
            const liveCompany = activeCompanyRecord;
            if (liveCompany?.id !== targetId) return;
            latestSummary = fresh;
            renderSummary(fresh);
            hub.setSummary(fresh);
            firstRun.update({
              company: liveCompany,
              summary: fresh,
              recentCount: latestRecentCount,
              booksBehind: booksBehind(fresh) !== null,
              hasActiveImportJob: hasActionableImportJob(currentImport(latestImports ?? [])),
            });
            syncCommunityCard();
            syncForecastTileVisibility();
          })
          .catch(() => {});
      },
    });
    status = el('#dash-status');
    loading = el('#loading');
    empty = el('#no-company');
    overview = el('#overview');
    controls = el('#company-controls');
    ehfNudge = createDashboardEhfNudge({
      getActiveCompany: () => activeCompanyRecord,
      onCompanyConfirmed: (saved) => {
        activeCompanyRecord = saved;
        companies = companies.map((item) => (item.id === saved.id ? saved : item));
        setActiveCompany(saved);
      },
      getPageStatus: () => status,
    });
    ehfNudge.wire();
    hub = createDashboardHub();
    communityCard = createDashboardCommunityCard();
    communityCard.wire();
    firstRun = createDashboardFirstRun({
      getActiveCompany: () => activeCompanyRecord,
      onVisibilityChanged: (hubVisible) => {
        ehfNudge.setSuppressed(hubVisible);
        hub.setFirstRunVisible(hubVisible);
        syncCommunityCard();
        if (latestForecast !== null) syncForecastTileVisibility();
        if (latestImports !== null) renderImportInvite(latestImports);
      },
    });
    firstRun.wire();
    el<HTMLButtonElement>('#start-import-dismiss').addEventListener('click', () => {
      if (activeCompanyRecord !== null) dismissImportInvite(activeCompanyRecord.id);
      show(el('#start-import'), false);
    });
    wireMvaGoalCard(() => activeCompanyRecord);
    wirePsd2LiveSync(
      () => activeCompanyRecord,
      (refreshedCompany, refreshedData) => {
        hub.setPsd2(refreshedData);
        const targetId = refreshedCompany.id;
        void getCashForecast(targetId, { dager: 90 })
          .then((forecast) => {
            if (activeCompanyRecord?.id === targetId) {
              renderForecastTile(forecast);
            }
          })
          .catch(() => {
            // Valgfri oppdatering av avvik mot regnskapet etter banksynk.
          });
      },
    );
  }

  function renderSummary(summary: Summary): void {
    renderHomeSummary(summary, activeCompanyRecord);
  }

  function renderRecent(entries: Awaited<ReturnType<typeof listCashFlow>>): void {
    renderHomeRecent(entries);
  }

  function syncForecastTileVisibility(): void {
    const tile = el<HTMLDivElement>('#forecast-tile');
    if (latestForecast === null) {
      show(tile, false);
      return;
    }
    const hideEmptyForecast =
      isZeroForecast(latestForecast) &&
      (firstRun.isVisible() || (latestSummary !== null && latestSummary.entry_count === 0));
    show(tile, !hideEmptyForecast);
  }

  function renderForecastTile(forecast: CashForecast): void {
    latestForecast = forecast;
    populateForecastTile(forecast);
    syncForecastTileVisibility();
    hub.setForecast(forecast);
  }

  async function showCompany(company: Company): Promise<void> {
    // The heading, the header at the top of every page, and the id the two
    // requests below are built from: one call, one record. This is what makes
    // «which company am I looking at» and «which company answered» the same
    // question on this page. See lib/tenant.ts.
    setActiveCompany(company);
    activeCompanyRecord = company;
    latestSummary = null;
    latestRecentCount = 0;
    latestForecast = null;
    latestImports = null;
    hub.reset(company);
    communityCard.reset();
    firstRun.reset();
    show(el('#start-import'), false);
    const canWrite = canInCompany(company, 'ledger:write');
    for (const writeControl of controls.querySelectorAll<HTMLElement>('[data-ledger-write]')) {
      show(writeControl, canWrite);
    }
    homeKi.setCompany(company, isKiAvailable());
    // The orgnr under the name, because two companies in a group share a name
    // more often than they share a number, and because a name alone is not
    // something you can check against a letter from Skatteetaten.
    const orgnr = el('#company-orgnr');
    orgnr.textContent = company.orgnr
      ? orgnummer(company.orgnr)
      : t('Privatperson (uten org.nr.)', 'Private individual (no org. no.)');
    orgnr.hidden = false;
    const callbackErrorMarker = new URLSearchParams(window.location.search).get('error');
    if (callbackErrorMarker !== null) {
      clearPendingEhfSetup();
      setStatus(
        status,
        callbackErrorMessage(callbackErrorMarker) ??
          t('Innloggingen feilet. Prøv en gang til.', 'Sign-in failed. Please try again.'),
      );
      const cleanUrl = new URL(window.location.href);
      cleanUrl.searchParams.delete('error');
      window.history.replaceState(
        null,
        '',
        `${cleanUrl.pathname}${cleanUrl.search}${cleanUrl.hash}`,
      );
    }
    ehfNudge.loadForCompany(company, callbackErrorMarker);
    // Together, not one after the other. Neither answer depends on the other,
    // and asked in single file the second request could not even leave the
    // browser until the first had crossed the country and come back.
    // Fristene ved siden av, ikke foran: kortet er ikke det oversikten venter
    // på, og et svar som ikke kommer, skal ikke stå i veien for tallene.
    const targetCompanyId = company.id;
    void getFrister(targetCompanyId)
      .then((found) => {
        if (activeCompanyRecord?.id !== targetCompanyId) return;
        renderDeadlines(found);
        hub.setFrister(found);
      })
      .catch((error: unknown) => {
        if (activeCompanyRecord?.id !== targetCompanyId) return;
        reportUnexpectedError(error);
        el('#deadlines').replaceChildren();
        el('#deadlines-empty').textContent = t(
          'Fristene kunne ikke hentes nå.',
          'Deadlines could not be loaded right now.',
        );
        show(el('#deadlines-empty'), true);
      });
    // Likviditetsprognosen er ikke-blokkerende: ved feil forblir kortet skjult.
    void getCashForecast(targetCompanyId, { dager: 90 })
      .then((forecast) => {
        if (activeCompanyRecord?.id !== targetCompanyId) return;
        renderForecastTile(forecast);
      })
      .catch((error: unknown) => {
        if (activeCompanyRecord?.id !== targetCompanyId) return;
        reportUnexpectedError(error);
        latestForecast = null;
        show(el('#forecast-tile'), false);
        hub.setForecast(null);
      });
    // Mål: Bli mva-registrert er ikke-blokkerende og skjult når registreringen er ferdig.
    loadDashboardMvaGoal(company, () => activeCompanyRecord);
    // Bank i sanntid (PSD2) er ikke-blokkerende; uten bankkobling viser høyre
    // kort bokført bank og kasse fra regnskapet i stedet.
    void getOpenBankingOverview(targetCompanyId)
      .then((data) => {
        if (activeCompanyRecord?.id === targetCompanyId) {
          hub.setPsd2(data);
        }
      })
      .catch(() => {
        if (activeCompanyRecord?.id === targetCompanyId) {
          hub.setPsd2(null);
        }
      });
    const [summary, recent] = await Promise.all([
      getSummary(targetCompanyId),
      listCashFlow(targetCompanyId, RECENT_LIMIT),
    ]);
    if (activeCompanyRecord?.id !== targetCompanyId) return;
    latestSummary = summary;
    latestRecentCount = recent.length;
    renderSummary(summary);
    renderRecent(recent);
    hub.setSummary(summary);
    firstRun.update({
      company,
      summary,
      recentCount: recent.length,
      booksBehind: booksBehind(summary) !== null,
      hasActiveImportJob: false,
    });
    syncCommunityCard();
    syncForecastTileVisibility();
    overview.hidden = false;
    settled();
    // Tallene er på plass. Først nå hentes det som får Mynt til å røre seg.
    mynt.start();
    // Bare når det kan bety noe: et regnskap uten registrerte betalinger, for
    // den som kan føre. Én forespørsel til, og bare da.
    if (recent.length === 0 && canInCompany(company, 'ledger:write')) {
      void listSaftImports(company.id)
        .then((imports) => {
          const liveCompany = activeCompanyRecord;
          if (liveCompany?.id !== company.id) return;
          latestImports = imports;
          const activeJob = hasActionableImportJob(currentImport(imports));
          if (activeJob && firstRun.isVisible()) {
            firstRun.update({
              company: liveCompany,
              summary,
              recentCount: recent.length,
              booksBehind: booksBehind(summary) !== null,
              hasActiveImportJob: true,
            });
          }
          renderImportInvite(imports);
        })
        .catch((error: unknown) => {
          // Kortet er en snarvei, ikke en del av oversikten: uten svar står det ikke.
          reportUnexpectedError(error);
        });
    }
  }

  function renderImportInvite(imports: Awaited<ReturnType<typeof listSaftImports>>): void {
    renderHomeImportInvite(imports, activeCompanyRecord, firstRun.isVisible());
  }

  /**
   * Stop saying the page is loading.
   *
   * One place, called from both the answer and the failure, because a region
   * left marked aria-busy is a region a screen reader keeps waiting on.
   */
  function settled(): void {
    overview.removeAttribute('aria-busy');
  }

  /**
   * Clear the placeholders when there will be no figures to put in them.
   *
   * Without this a failed request leaves the shapes shimmering under an error
   * message, which reads as "still trying" when nothing is still trying.
   */
  function clearSkeletons(): void {
    settled();
    hub.clearOnError();
    for (const value of overview.querySelectorAll<HTMLElement>('.stat-value')) {
      if (value.querySelector('.skeleton') !== null) value.textContent = '–';
    }
    for (const note of overview.querySelectorAll<HTMLElement>('.stat-note')) {
      if (note.querySelector('.skeleton') !== null) note.textContent = '';
    }
    for (const row of overview.querySelectorAll('[data-skeleton-row]')) row.remove();
  }

  function mountPublicHomeChrome(): void {
    const slot = maybe<HTMLElement>('#public-home-banner-slot');
    const view = maybe<HTMLTemplateElement>('#public-home-banner-view');
    if (slot !== null && view !== null && slot.childElementCount === 0) {
      slot.append(view.content.cloneNode(true));
    }
    if (slot !== null) syncPortalReturnLinks(slot);
    const overviewLink = document.querySelector<HTMLAnchorElement>('.nav-primary a[href="/"]');
    if (overviewLink !== null) overviewLink.removeAttribute('aria-current');
    const publicLink = document.querySelector<HTMLAnchorElement>(
      '#meny-selskap a[href="/?forside=1"]',
    );
    if (publicLink !== null) publicLink.setAttribute('aria-current', 'page');
  }

  function unmountPublicHomeChrome(): void {
    const slot = maybe<HTMLElement>('#public-home-banner-slot');
    if (slot !== null) slot.replaceChildren();
  }

  let resolvedSession: Session | null = null;

  window.addEventListener('hashchange', () => {
    if (
      isPublicHomeRequest(window.location.pathname, window.location.search, window.location.hash)
    ) {
      document.documentElement.dataset.homeView = 'public';
      if (resolvedSession !== null || document.documentElement.dataset.auth === 'inn') {
        mountPublicHomeChrome();
      }
      const targetId = window.location.hash.slice(1);
      if (targetId !== '') {
        document.getElementById(targetId)?.scrollIntoView();
      }
      return;
    }
    if (
      document.documentElement.dataset.homeView === 'public' &&
      shouldExitPublicHomeOnHashChange(
        window.location.pathname,
        window.location.search,
        window.location.hash,
      )
    ) {
      delete document.documentElement.dataset.homeView;
      unmountPublicHomeChrome();
      const overviewLink = document.querySelector<HTMLAnchorElement>('.nav-primary a[href="/"]');
      if (overviewLink !== null) overviewLink.setAttribute('aria-current', 'page');
      const publicLink = document.querySelector<HTMLAnchorElement>(
        '#meny-selskap a[href="/?forside=1"]',
      );
      if (publicLink !== null) publicLink.removeAttribute('aria-current');
      const dashboardHost = maybe<HTMLElement>('#dashboard');
      if (
        (resolvedSession !== null || document.documentElement.dataset.auth === 'inn') &&
        dashboardHost !== null &&
        dashboardHost.childElementCount === 0
      ) {
        window.location.reload();
      }
    }
  });

  void loadSession().then(async (session) => {
    resolvedSession = session;
    if (
      isPublicHomeRequest(window.location.pathname, window.location.search, window.location.hash)
    ) {
      document.documentElement.dataset.homeView = 'public';
      if (session !== null) {
        mountPublicHomeChrome();
      } else if (!isSessionUnreachable()) {
        unmountPublicHomeChrome();
      }
      return;
    }
    if (session === null) {
      if (isSessionUnreachable()) {
        // Skriptet i siden satte inn oversikten fra hintet før /auth/me svarte.
        // Rydd bort skjelettet og lasteindikatoren så siden ikke ser ut til å
        // stå fast under tilkoblingsvarselet i toppen.
        const loadingNode = maybe<HTMLElement>('#loading');
        if (loadingNode !== null) loadingNode.hidden = true;
        const overviewNode = maybe<HTMLElement>('#overview');
        if (overviewNode !== null) {
          overviewNode.removeAttribute('aria-busy');
          const hubNode = maybe<HTMLElement>('#overview-hub');
          if (hubNode !== null) show(hubNode, false);
          for (const value of overviewNode.querySelectorAll<HTMLElement>('.stat-value')) {
            if (value.querySelector('.skeleton') !== null) value.textContent = '–';
          }
          for (const note of overviewNode.querySelectorAll<HTMLElement>('.stat-note')) {
            if (note.querySelector('.skeleton') !== null) note.textContent = '';
          }
          for (const row of overviewNode.querySelectorAll('[data-skeleton-row]')) row.remove();
        }
      }
      return;
    }
    mountDashboard(session);
    try {
      companies = await loadCompanies();
      loading.hidden = true;

      // «Bytt selskap» only where there is something to switch to. On an
      // account with one set of books it would be a control that does nothing;
      // on an account with four it is both the way over and a standing reminder
      // that the name above is one of several.
      const switcher = el<HTMLButtonElement>('#company-switch');
      switcher.hidden = companies.length < 2;
      switcher.addEventListener('click', openCompanyMenu);

      const current = currentCompany(companies);
      if (current === undefined) {
        activeCompanyRecord = null;
        // No books yet, so there is no overview to draw. The way to add a set
        // lives on /organisasjon/, next to the organisation that will own it,
        // and the only thing this page does about it is point there once.
        //
        // Reachable with the overview already laid out, when the hint said this
        // account had books and it no longer does. Putting it away again is the
        // correction, and it is why the hint is only ever allowed to decide
        // layout.
        homeKi.setCompany(null, false);
        overview.hidden = true;
        settled();
        controls.hidden = true;
        show(empty, true);
        // Nothing is being looked at, so the heading says what the page is
        // rather than naming a company. This heading only, and never through
        // the shared slot: the header at the top of the page has its own answer
        // for an account with no books (the account's name, from applyChrome),
        // and «Oversikt» in the company slot up there would be a page title
        // pretending to be a company. Nothing is stored either way.
        el('#company-orgnr').hidden = true;
        el('#dash-company').textContent = t('Oversikt', 'Overview');
        const dashUnverified = maybe<HTMLElement>('#dashboard [data-session-unverified]');
        if (dashUnverified !== null) dashUnverified.hidden = true;
        const mayAdd = session.memberships.some((m) =>
          can(session, m.organization_id, 'organization:manage'),
        );
        show(el('#no-company-actions'), mayAdd);
        show(el('#no-permission'), !mayAdd);
        return;
      }

      // Restricted roles without books access (`ansatt`, `faktura`, `tilbud`)
      // are redirected to their own workspace by `bootstrapHeaderCompany()`.
      // Never fire books-only API calls that would 403 before navigation lands.
      if (!canInCompany(current, 'ledger:read')) {
        activeCompanyRecord = null;
        homeKi.setCompany(null, false);
        overview.hidden = true;
        settled();
        controls.hidden = true;
        show(empty, false);
        el('#company-orgnr').hidden = true;
        el('#dash-company').textContent = t('Oversikt', 'Overview');
        const dashUnverified = maybe<HTMLElement>('#dashboard [data-session-unverified]');
        if (dashUnverified !== null) dashUnverified.hidden = true;
        return;
      }

      controls.hidden = false;
      await showCompany(current);
    } catch (error: unknown) {
      loading.hidden = true;
      clearSkeletons();
      setStatus(
        status,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke hentet oversikten.', 'We could not load the overview.'),
      );
    }
  });
}
