/**
 * Bootstrap and cross-module wiring for `/organisasjon/`.
 */

import {
  loadCompanies,
  mountChromeCompanyMenu,
  refreshSetupBadge,
} from '../company';
import { el, show } from '../dom';
import { hasMailboxCallbackParams } from '../kimail';
import {
  hasBankIntegrationCallbackParams,
  mountOrgBankIntegration,
} from '../org_bank_integration';
import { parseOrgFocusParam, tabForOrgFocus, tabForOrgHash } from '../orgsearch';
import { isTestCompany, loadSession, redirectToLogin, setActiveCompany } from '../session';
import { createAgentsIntegrations } from './agents_integrations';
import { createAltinnEfaktura } from './altinn_efaktura';
import { createBankAccounts } from './bank_accounts';
import {
  createCommerceConnectors,
  hasCommerceCallbackParams,
} from './commerce_connectors';
import { createCompanyFields } from './company_fields';
import { createCompanyOwnership } from './company_ownership';
import { applyOrgFocus } from './focus';
import { createKiMailSharing } from './ki_mail_sharing';
import { createMembers } from './members';
import { createRegister } from './register';
import { createOrgContext } from './state';
import { createTabsOppsett } from './tabs_oppsett';
import { createTilpasningExtras } from './tilpasning_extras';
import { createTilpasningLogo } from './tilpasning_logo';

export function initOrganisasjonPage(): void {
  const ctx = createOrgContext();

  const tabsOppsett = createTabsOppsett(ctx);
  const companyFields = createCompanyFields(ctx);
  const bankAccounts = createBankAccounts(ctx);
  const tilpasningLogo = createTilpasningLogo(ctx);
  const tilpasningExtras = createTilpasningExtras(ctx);
  const companyOwnership = createCompanyOwnership(ctx);
  const registerCtrl = createRegister(ctx);
  const membersCtrl = createMembers(ctx);
  const agentsIntegrations = createAgentsIntegrations(ctx);
  const altinnEfaktura = createAltinnEfaktura(ctx);
  const kiMailSharing = createKiMailSharing(ctx);
  const commerceConnectors = createCommerceConnectors(ctx);

  Object.assign(ctx.actions, {
    syncOrgTabs: tabsOppsett.syncOrgTabs,
    setActiveOrgTab: tabsOppsett.setActiveOrgTab,
    scrollToOrgSubAnchor: tabsOppsett.scrollToOrgSubAnchor,
    jumpToOrgAnchor: tabsOppsett.jumpToOrgAnchor,
    loadOppsett: tabsOppsett.loadOppsett,
    renderSelskapFields: companyFields.renderSelskapFields,
    showKontoer: bankAccounts.showKontoer,
    loadConnectedPsd2Accounts: bankAccounts.loadConnectedPsd2Accounts,
    showLogo: tilpasningLogo.showLogo,
    syncTilpasningFromCompany: tilpasningLogo.syncTilpasningFromCompany,
    setTilpasningSummary: tilpasningLogo.setTilpasningSummary,
    paintTilpasningSummarySeries: tilpasningLogo.paintTilpasningSummarySeries,
    paintTilpasningSummaryPurreplan: tilpasningLogo.paintTilpasningSummaryPurreplan,
    loadOrgNumberSeries: tilpasningExtras.loadOrgNumberSeries,
    loadTilpasningExtras: tilpasningExtras.loadTilpasningExtras,
    showSelskapDetaljer: companyOwnership.showSelskapDetaljer,
    showSelskap: companyOwnership.showSelskap,
    showEierskap: companyOwnership.showEierskap,
    syncEierskapAltinnLink: companyOwnership.syncEierskapAltinnLink,
    showVarsel: companyOwnership.showVarsel,
    showRegister: registerCtrl.showRegister,
    showRegisterAge: registerCtrl.showRegisterAge,
    loadStoredRegister: registerCtrl.loadStoredRegister,
    openInvite: membersCtrl.openInvite,
    showAltinn: altinnEfaktura.showAltinn,
    showEfaktura: altinnEfaktura.showEfaktura,
    showKi: kiMailSharing.showKi,
    showDatadeling: kiMailSharing.showDatadeling,
    loadCommerceConnectors: commerceConnectors.load,
  });

  // --- Oppstart -------------------------------------------------------------------

  void loadSession().then(async (session) => {
    if (session === null) {
      redirectToLogin();
      return;
    }
    ctx.state.currentUser = session.user;

    // The companies come first, because which organisation this page is about
    // is decided by which company the rest of the site is showing.
    //
    // It used to open on `memberships[0]`, whichever membership happened to be
    // oldest, and then filter the companies down to that one organisation. For
    // an account with a single organisation the two answers are the same, which
    // is why it stood. For an account with two, arriving here from a company in
    // the second one silently swapped the page over to the first: another
    // organisation's Selskapet card, another organisation's member list, and
    // (through `setActiveCompany` in `showSelskap`) another company's name
    // written into the header of the page you were reading. The rest of the
    // site kept working in the company you had actually chosen, so the header
    // and every other page disagreed until the next reload.
    //
    // Nothing crossed a tenant boundary: every organisation here is one the
    // caller belongs to, and the API had already scoped each answer to it. But
    // one company's name appearing on another company's page is precisely what
    // a leak would look like from the outside, and there is no way to tell the
    // two apart by looking. So the page follows the company, the way
    // /index.astro does with its eyebrow.
    //
    // A failure is reported and stepped over: the members list is the rest of
    // the page and does not depend on it. Landing on `memberships[0]` after one
    // is the honest fallback, because with no company list there is nothing
    // better to go on.
    try {
      ctx.state.companies = await loadCompanies();
    } catch (error: unknown) {
      ctx.report(error, 'Vi fikk ikke hentet selskapene.');
    }

    // The account, for one question only: may this person set up a company at
    // all? Somebody invited to a company has no account membership, so this is
    // undefined for them, and the empty state says so instead of offering a
    // form that ends in a 404.
    ctx.state.konto = session.memberships.find((item) =>
      item.permissions.includes('organization:manage'),
    );

    // What this caller may do with *these* books, from the company itself: the
    // role travels with the company, so the same person can own their own books
    // and merely read a client's. Each section is shown on its own permission
    // rather than on a role, so what a role carries stays defined in one place:
    // the backend.
    const applyPermissions = (): void => {
      // showSelskap settles which company the page is about, and it draws every
      // section that asks what may be done with it, so it has to run first. It
      // asks `mayAdmin()` while it draws rather than reading a value set here:
      // see the note on those two, and the visit that opened read-only because
      // this order was the other way round.
      companyOwnership.showSelskap();
      show(el('#invite-vis'), ctx.mayManage() && !isTestCompany(ctx.state.selskap));
      show(el('#invite'), false);
      show(el('#invite-for'), false);
    };

    // Wired once, before any permission check: every handler reads the current
    // company, and their sections are hidden rather than removed, so a company
    // the caller *does* manage needs no rewiring, and one they do not still
    // cannot reach the form.
    tabsOppsett.wireOrgTabs();
    tabsOppsett.wireOrgSearch();
    tilpasningExtras.wireOrgNumberSeries();
    tilpasningExtras.wireOrgPurreplan();
    tilpasningExtras.wireOrgLandbruk();
    membersCtrl.wireInviteForm();
    companyOwnership.wireEierskap();
    companyOwnership.wireVarsel();
    registerCtrl.wireRegister();
    agentsIntegrations.wireAgents();
    agentsIntegrations.wireIntegrations();
    altinnEfaktura.wireAltinn();
    ctx.state.bankIntegration = mountOrgBankIntegration({
      getCompany: () => ctx.state.selskap,
      onAvailabilityChange: (available, settled) => {
        ctx.state.bankTilgjengelig = available;
        ctx.state.bankSettled = settled;
        tabsOppsett.syncOrgTabs();
      },
      onCompanyDataChanged: async () => {
        if (ctx.state.selskap === null) return;
        const targetId = ctx.state.selskap.id;
        try {
          const fresh = await loadCompanies(true);
          if (ctx.state.selskap === null || ctx.state.selskap.id !== targetId) return;
          ctx.state.companies = fresh;
          const updated = ctx.state.companies.find((item) => item.id === targetId);
          if (updated !== undefined) {
            ctx.state.selskap = updated;
            setActiveCompany(updated);
            refreshSetupBadge(updated);
            mountChromeCompanyMenu(ctx.state.companies, updated);
            bankAccounts.showKontoer(updated);
            bankAccounts.loadConnectedPsd2Accounts(updated, true);
            void tabsOppsett.loadOppsett(updated, true);
          }
        } catch {
          if (ctx.state.selskap !== null && ctx.state.selskap.id === targetId) {
            bankAccounts.loadConnectedPsd2Accounts(ctx.state.selskap, true);
            void tabsOppsett.loadOppsett(ctx.state.selskap, true);
          }
        }
      },
      onOpenBankTab: () => {
        tabsOppsett.setActiveOrgTab('tilkoblinger', { updateHash: false });
      },
    });
    altinnEfaktura.wireEfaktura();
    kiMailSharing.wireKi();
    kiMailSharing.wireKiMailboxes();
    kiMailSharing.wireDatadeling();
    commerceConnectors.wire();

    applyPermissions();
    registerCtrl.showRegister();
    const hadCallbackError = ctx.reportCallbackError();
    kiMailSharing.reportKiMailCallback();
    commerceConnectors.reportOAuthCallback();
    // If the browser just came back from BankID to finish confirming a specific
    // company, settle the active company before starting company-scoped fetches
    // (so loadStoredRegister / members / keys do not fire against the previous
    // company). When ID-porten returned `?error=`, consume the pending marker
    // without triggering a doomed verifyCompany() call.
    const switchedByResume = companyOwnership.resumeConfirm({
      skipConfirm: hadCallbackError,
    });
    if (switchedByResume) {
      show(el('#invite-vis'), ctx.mayManage() && !isTestCompany(ctx.state.selskap));
    }
    // The register panel fills itself in without anybody asking, from what was
    // stored the last time it was fetched. No round trip to Brønnøysund on an
    // ordinary visit, and nothing to go blank when Brønnøysund is slow.
    if (ctx.state.selskap !== null) void registerCtrl.loadStoredRegister(ctx.state.selskap);

    // For seg selv, så en nøkkelliste som ikke kom ikke tar medlemmene med seg.
    void agentsIntegrations.refreshAgents().catch((error: unknown) =>
      agentsIntegrations.reportAgents(error, 'Vi fikk ikke hentet nøklene.'),
    );
    ctx.state.integrasjonerTegnet = agentsIntegrations
      .refreshIntegrations()
      .catch((error: unknown) =>
        agentsIntegrations.reportIntegrations(error, 'Vi fikk ikke hentet integrasjonsnøklene.'),
      );

    try {
      await membersCtrl.refresh();
      const initialHash = window.location.hash;
      const initialFocus = parseOrgFocusParam(window.location.search);
      const isBankCallback = hasBankIntegrationCallbackParams(window.location.search);
      const isMailboxCallback = hasMailboxCallbackParams(window.location.search);
      const isCommerceCallback = hasCommerceCallbackParams(window.location.search);
      // Altinn's registered redirectUrl is https://myntos.no/organisasjon/ (no
      // hash), so returning from approving a system user lands without #altinn.
      // Detect that return via the short-lived marker or altinn.no referrer,
      // open Tilkoblinger directly, and refresh status automatically.
      const isAltinnReturn =
        initialHash === '' &&
        !isBankCallback &&
        !isMailboxCallback &&
        !isCommerceCallback &&
        altinnEfaktura.consumeAltinnReturn(ctx.state.selskap?.id);
      const initialTab =
        isMailboxCallback || isCommerceCallback || isBankCallback || isAltinnReturn
          ? 'tilkoblinger'
          : (tabForOrgHash(initialHash) ?? tabForOrgFocus(initialFocus) ?? 'selskap');
      ctx.state.activeOrgTab = initialTab;
      if (initialTab === 'tilkoblinger') {
        await Promise.all([
          ctx.state.altinnTegnet,
          ctx.state.efakturaTegnet,
          ctx.state.bankTegnet,
          ctx.state.selskap !== null ? commerceConnectors.load(ctx.state.selskap) : Promise.resolve(),
        ]);
      }
      if (initialTab === 'tilpasning' && ctx.state.selskap !== null) {
        await tilpasningExtras.loadTilpasningExtras(ctx.state.selskap, true);
      }
      if (initialHash.toLowerCase() === '#integrasjoner') {
        await ctx.state.integrasjonerTegnet;
      }

      tabsOppsett.syncOrgTabs();
      el('#loading').hidden = true;
      el('#content').hidden = false;

      const handledBankCallback = ctx.state.bankIntegration
        ? await ctx.state.bankIntegration.handleCallbackQuery()
        : false;
      if (handledBankCallback) {
        const bankDetails = document.getElementById('bankintegrasjon');
        if (bankDetails instanceof HTMLDetailsElement && !bankDetails.hidden) {
          bankDetails.open = true;
        }
      } else if (initialFocus === 'ki-invite' && initialTab === 'tilgang') {
        applyOrgFocus(initialFocus, { instant: true });
      } else {
        const targetHash = isMailboxCallback
          ? '#ki-epost'
          : isCommerceCallback
            ? '#tredjepart'
            : isAltinnReturn
              ? '#altinn'
              : initialHash;
        tabsOppsett.scrollToOrgSubAnchor(targetHash, { instant: true });
      }
      if (isAltinnReturn) {
        void altinnEfaktura.sjekkAltinnStatus('return');
      }
      if (initialHash === '#selskap' && !el('#selskap').hidden) {
        // The anchor is used for two different errands. The header's company
        // name and its «Ubekreftet» pill both send people here to *look*, and
        // /faktura/ sends them to add the kontonummer it could not issue
        // without. Only the second wants a form open, and a company with no
        // account at all is exactly what tells them apart, so it opens the
        // add form rather than the whole card.
        if (ctx.mayAdmin() && ctx.state.selskap !== null && ctx.state.selskap.bank_accounts.length === 0) {
          bankAccounts.nyKonto();
        }
      }
    } catch (error: unknown) {
      el('#loading').hidden = true;
      ctx.report(error, 'Vi fikk ikke hentet medlemmene.');
    }
  });
}
