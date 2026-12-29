/**
 * Company header/details orchestration and ID-porten / Altinn ownership confirmation.
 */

import { ApiError, type Company, governmentLoginStartUrl, type GovernmentLoginStatus } from '../api';
import { reportUnexpectedError } from '../clienterrors';
import { currentCompany, mountChromeCompanyMenu, refreshSetupBadge } from '../company';
import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { isoDate } from '../format';
import { confirmOwnership } from '../ownership';
import { canInCompany, isTestCompany, setActiveCompany } from '../session';
import { rememberConfirm, takeConfirm, type OrgContext } from './state';

export function createCompanyOwnership(ctx: OrgContext) {
  const selskapStatus = el<HTMLParagraphElement>('#selskap-status');

  /** Every fact about the company, and whether anyone has confirmed it. */
  function showSelskapDetaljer(company: Company): void {
    const merke = el<HTMLSpanElement>('#selskap-merke');
    if (isTestCompany(company)) {
      show(merke, true);
      merke.dataset.tone = 'vent';
      merke.textContent = t('Testforetak', 'Test company');
    } else if (company.orgnr === null) {
      // Private profiles without an orgnr cannot be confirmed in Altinn; keep
      // the badge hidden to match `[data-session-unverified]` in the header.
      show(merke, false);
    } else {
      show(merke, true);
      merke.dataset.tone = company.verified ? 'ok' : 'vent';
      merke.textContent = company.verified
        ? t('Bekreftet', 'Confirmed')
        : t('Ubekreftet', 'Unconfirmed');
    }

    ctx.actions.renderSelskapFields(company);
    ctx.actions.showKontoer(company);
    ctx.actions.loadConnectedPsd2Accounts(company);
    ctx.actions.showLogo(company);
    ctx.actions.syncTilpasningFromCompany(company);
    ctx.state.slettSelskapTilgjengelig = canInCompany(company, 'organization:delete');
    ctx.actions.syncOrgTabs();
  }

  function showTittel(): void {
    // Never an account name, however provisional this page's own state is: see
    // the note where showOrganization used to be.
    const tittel = el('#sidetittel');
    if (ctx.state.selskap === null) {
      delete tittel.dataset.noTranslate;
      tittel.textContent = 'Ingen regnskap ennå';
    } else {
      tittel.dataset.noTranslate = 'true';
      tittel.textContent = ctx.state.selskap.name;
    }
    const medlemmer = el('#medlemmer-tittel');
    medlemmer.textContent =
      ctx.state.selskap === null ? 'Medlemmer' : `Medlemmer i ${ctx.state.selskap.name}`;
  }

  /** Draw the whole Selskapet section from `companies` and `selskap`. */
  function showSelskap(): void {
    // Whatever is already on screen, else whatever the rest of the site is
    // showing. Going through `currentCompany` rather than reading the stored id
    // directly is what keeps /organisasjon/ describing the same set of books
    // that /faktura/ would invoice from: it does not merely read the choice, it
    // *writes* it, along with the header and the record the next page load
    // paints from (lib/tenant.ts).
    //
    // Every company the caller can reach, with no filtering by account: access
    // is per company now, so `companies` is already exactly the list of books
    // this person may open, whoever set them up.
    const kept = ctx.state.companies.find((company) => company.id === ctx.state.selskap?.id);
    ctx.state.selskap = kept ?? currentCompany(ctx.state.companies) ?? null;

    showTittel();
    // Everyone who can open the books may read what the register said: it is a
    // stored answer and a plain lookup. Asking Brønnøysund for a *new* one can
    // move the VAT flag, which is a change to every future invoice, so that
    // button needs the permission editing needs.
    show(
      el('#register-hent'),
      ctx.mayAdmin() &&
        ctx.state.selskap !== null &&
        ctx.state.selskap.orgnr !== null &&
        !isTestCompany(ctx.state.selskap),
    );
    // No books at all is the one case this page cannot answer, so it points at
    // the page that can. Only for someone whose *account* could set one up: an
    // invitation to a refusal is worse than silence, and somebody invited to a
    // company has no account to add one to.
    show(el('#ingen-boker'), ctx.state.companies.length === 0 && ctx.state.konto !== undefined);
    ctx.actions.syncOrgTabs();
    if (ctx.state.selskap === null) {
      showEierskap();
      return;
    }
    // The header is company-first, and this page is where a company is renamed,
    // switched and confirmed. Every one of those has to reach the top of the
    // page, or the header would keep asserting what the card no longer says.
    setActiveCompany(ctx.state.selskap);
    refreshSetupBadge(ctx.state.selskap);
    // And the same for the switcher behind the name: a company set up or
    // renamed here is one the menu on every other page has to know about.
    mountChromeCompanyMenu(ctx.state.companies, ctx.state.selskap);

    void ctx.actions.loadOppsett(ctx.state.selskap, true);
    showSelskapDetaljer(ctx.state.selskap);
    ctx.actions.showKi(ctx.state.selskap);
    ctx.actions.showDatadeling(ctx.state.selskap);
    showEierskap();
    ctx.actions.showRegisterAge();
    ctx.state.altinnTegnet = ctx.actions.showAltinn(ctx.state.selskap);
    ctx.state.bankTegnet = ctx.state.bankIntegration ? ctx.state.bankIntegration.loadForCompany(ctx.state.selskap) : Promise.resolve();
    ctx.state.efakturaTegnet = ctx.actions.showEfaktura(ctx.state.selskap);
    if (ctx.state.activeOrgTab === 'tilpasning') {
      void ctx.actions.loadTilpasningExtras(ctx.state.selskap, true);
    }
  }

  /* Her var det en selskapsvelger i overskriften på Selskapet-kortet. Den er
      borte av samme grunn som de fire andre på nettstedet: spørsmålet «hvilket
      selskap» besvares i toppen, på hver side, ett sted. Byttet der laster
      siden på nytt, så dette kortet tegnes for det selskapet man kom til. */

  // --- Eierskapet --------------------------------------------------------------
  //
  // Creating a set of books proves nothing: anyone can type nine digits. The
  // confirmation below is what turns it into a claim, and the evidence is
  // Altinn's own list of parties the person may act for, the same rights an
  // innsending will later rest on.
  //
  // When another account has confirmed the orgnr already, confirmOwnership
  // asks «Er du sikker på at du vil fortsette?» in ClaimedDialog, and «Ja»
  // confirms these books too. «Avbryt» leaves them unconfirmed, which is not a
  // consolation prize: a regnskapsfører engaged for a client whose own
  // confirmation sits elsewhere is exactly that case.

  const eierskapStatus = (): HTMLParagraphElement => el<HTMLParagraphElement>('#eierskap-status');
  let confirmingCompanyId: number | null = null;

  /** Say what the refusal was, and show the button that answers it. */
  function reportEierskap(error: unknown, companyId: number): void {
    const status = eierskapStatus();
    if (error instanceof ApiError && error.status === 409) {
      // The login lapsed between drawing the button and pressing it. The way
      // out is the login, not a sentence about it; keep the 409 message intact
      // while refreshing the login button underneath.
      setStatus(status, error.message);
      show(el('#eierskap-bekreft'), false);
      void ctx
        .loadGovernmentStatus(true, 'bekreft')
        .then(() => {
          if (ctx.state.selskap?.id === companyId) {
            showEierskap({ preserveStatus: true });
          }
        })
        .catch((err: unknown) => reportUnexpectedError(err));
      return;
    }
    setStatus(
      status,
      error instanceof ApiError ? error.message : 'Vi fikk ikke bekreftet eierskapet.',
    );
  }

  /**
   * Confirm through Altinn that the current books are the caller's.
   *
   * Folds the answer back into `companies` rather than refetching: the list is
   * loaded once per page, and a stale `verified` here would outlive the
   * confirmation that just succeeded. Null when the person was asked whether
   * to confirm books somebody else has confirmed, and said no.
   */
  async function confirmEierskap(company: Company): Promise<Company | null> {
    const saved = await confirmOwnership(company);
    if (saved === null) return null;
    ctx.state.companies = ctx.state.companies.map((item) => (item.id === saved.id ? saved : item));
    if (ctx.state.selskap?.id === saved.id) {
      ctx.state.selskap = saved;
      showSelskap();
    }
    return saved;
  }

  /**
   * Ask Altinn, and say what came back.
   *
   * Shared by the banner's button and by the resume after ID-porten, so the two
   * paths cannot drift into saying different things about the same answer. On
   * success the banner is gone (`showSelskap` has already removed it), so the
   * confirmation is reported in the card that is still on screen.
   */
  async function attemptConfirm(company: Company, status: HTMLElement): Promise<void> {
    if (confirmingCompanyId !== null) return;
    confirmingCompanyId = company.id;
    const fix = el<HTMLButtonElement>('#varsel-fiks');
    const confirmBtn = el<HTMLButtonElement>('#eierskap-bekreft');
    fix.disabled = true;
    confirmBtn.disabled = true;
    setStatus(status, 'Spør Altinn om rollen din …', 'ok');
    try {
      const saved = await confirmEierskap(company);
      if (ctx.state.selskap?.id !== company.id) return;
      // «Avbryt»: the person chose, and the banner still says what is missing.
      if (saved === null) {
        setStatus(status, '');
        return;
      }
      setStatus(status, '');
      setStatus(selskapStatus, `Eierskapet for ${saved.name} er bekreftet i Altinn.`, 'ok');
      // Confirming re-reads the register on the server, so what is stored is
      // now newer than what the page is showing. Read back rather than fetched
      // again: Brønnøysund was asked a moment ago, on our behalf.
      await ctx.actions.loadStoredRegister(saved);
    } catch (error: unknown) {
      if (ctx.state.selskap?.id !== company.id) return;
      setStatus(
        status,
        error instanceof ApiError ? error.message : 'Vi fikk ikke bekreftet rollen din.',
      );
    } finally {
      if (confirmingCompanyId === company.id) {
        confirmingCompanyId = null;
        fix.disabled = false;
        confirmBtn.disabled = false;
      }
    }
  }

  function syncEierskapAltinnLink(): void {
    const company = ctx.state.selskap;
    const canUseAltinn =
      company !== null &&
      !company.verified &&
      company.orgnr !== null &&
      ctx.mayAdmin() &&
      ctx.state.altinnSvar !== null &&
      ctx.state.altinnSvar.company_id === company.id &&
      ctx.state.altinnSvar.available;
    show(el('#eierskap-altinn'), canUseAltinn);
  }

  /** Whether these books are confirmed, and what the caller can do about it. */
  function showEierskap(options: { preserveStatus?: boolean } = {}): void {
    const block = el<HTMLDivElement>('#eierskap');
    const company = ctx.state.selskap;
    if (company === null || (company.orgnr === null && !isTestCompany(company))) {
      show(block, false);
      showVarsel(null);
      return;
    }
    const text = el<HTMLParagraphElement>('#eierskap-tekst');
    const login = el<HTMLAnchorElement>('#eierskap-login');
    const confirm = el<HTMLButtonElement>('#eierskap-bekreft');
    show(block, true);
    if (options.preserveStatus !== true) {
      setStatus(eierskapStatus(), '');
    }
    show(login, false);
    show(confirm, false);
    syncEierskapAltinnLink();

    if (isTestCompany(company)) {
      text.dataset.tone = 'plain';
      text.textContent = t(
        'Dette er et testforetak med syntetisk organisasjonsnummer (999-serien). Eierskapsbekreftelse i Altinn brukes ikke for testforetak.',
        'This is a test company with a synthetic organisation number (999 series). Altinn ownership verification is not used for test companies.',
      );
      showVarsel(null);
      return;
    }

    if (company.verified) {
      text.dataset.tone = 'ok';
      text.textContent =
        company.verified_at === null
          ? 'Eierskapet er bekreftet i Altinn.'
          : `Eierskapet er bekreftet i Altinn ${isoDate(company.verified_at.slice(0, 10))}.`;
      showVarsel(null);
      return;
    }
    // Drawn before the login state is known, so the banner is up from the first
    // paint rather than a beat later; the call below fills in its button.
    showVarsel(null);

    const baseText =
      'Ingen har vist gjennom Altinn at de kan opptre for dette selskapet ennå. Regnskapet ' +
      'virker som før. Bekreftelsen avgjør hvem selskapet hører til, ikke om det kan føres, ' +
      'men den bør på plass før første innsending.';
    text.dataset.tone = 'plain';
    text.textContent = baseText;

    // The fact is true for everyone in the organization; the remedy is not.
    // Somebody who may not manage it gets the sentence without a button that
    // would answer 403, and is told who can.
    if (!ctx.mayAdmin()) {
      text.textContent =
        baseText + ' Be en administrator for dette regnskapet om å gjøre det.';
      return;
    }

    // The state below is the deployment's and Altinn's answer, so it arrives a
    // moment later. The company is captured because the picker may have moved
    // on by then, and a button drawn for the previous company would confirm the
    // wrong one.
    void ctx.loadGovernmentStatus(false, 'bekreft')
      .then((state) => {
        if (ctx.state.selskap?.id !== company.id || company.verified) return;
        showVarsel(state);
        if (!state.available) {
          text.textContent =
            baseText +
            ' Denne installasjonen har ikke satt opp innlogging med ID-porten, så bekreftelse ' +
            'er ikke mulig her.';
          return;
        }
        if (state.logged_in) {
          show(confirm, true);
          return;
        }
        login.href = governmentLoginStartUrl('/organisasjon/#selskap', 'bekreft');
        // Same errand as the banner's button, so the same note is left behind:
        // whichever of the two took you to BankID, coming back finishes the job.
        login.onclick = (): void => rememberConfirm(company.id);
        show(login, true);
      })
      // Silent, like the Altinn block below: this is an offer, and the books
      // work without it.
      .catch((error: unknown) => reportUnexpectedError(error));
  }

  /**
   * The banner at the top of the page.
   *
   * The same three states as the block under Selskapet (confirmed, needs a
   * login, ready to confirm), but said once, loudly, at the top, because that
   * is where «Ubekreftet» in the header sends people and a warning they have to
   * scroll to find is not a warning.
   *
   * Yellow rather than red on purpose. Nothing is broken: the books work, the
   * invoices go out. What is missing is evidence of who the company belongs to,
   * and that is a task waiting rather than a fault that happened.
   */
  function showVarsel(state: GovernmentLoginStatus | null): void {
    const banner = el<HTMLDivElement>('#ubekreftet-varsel');
    const company = ctx.state.selskap;
    // Nothing to warn about: no books yet, confirmed books, private profile, or test company.
    if (company === null || company.verified || company.orgnr === null || isTestCompany(company)) {
      show(banner, false);
      return;
    }
    const fix = el<HTMLButtonElement>('#varsel-fiks');
    show(banner, true);
    show(fix, true);
    fix.disabled = confirmingCompanyId === company.id;
    fix.removeAttribute('title');
    fix.textContent = 'Bekreft selskapet';
    // Rewritten from scratch every time rather than edited in place: the two
    // branches below replace it, and switching organization must not leave the
    // previous one's sentence standing under the new one's company.
    el('#ubekreftet-tekst').textContent =
      'Logg inn med ID-porten for å bekrefte rollen din i selskapet. Innloggingen sjekker bare ' +
      'hvilke selskaper du kan opptre for i Altinn. Regnskapet virker som før i mellomtiden.';

    if (!ctx.mayAdmin()) {
      el('#ubekreftet-tekst').textContent =
        'Ingen har bekreftet i Altinn at de kan opptre for dette selskapet. Be en administrator ' +
        'for dette regnskapet om å gjøre det. Regnskapet virker som før i mellomtiden.';
      show(fix, false);
      return;
    }

    if (state === null) return;
    if (!state.available) {
      // Ingen ID-porten-klient i denne installasjonen. Knappen blir stående og
      // grå i stedet for å forsvinne: et varsel som ber deg gjøre noe, uten noe
      // å gjøre det med, får deg til å lete etter knappen du ikke finner. Grå
      // med en begrunnelse svarer på spørsmålet med én gang.
      el('#ubekreftet-tekst').textContent =
        'Denne installasjonen har ikke satt opp innlogging med ID-porten, så eierskapet kan ' +
        'ikke bekreftes herfra ennå. Regnskapet virker som før.';
      fix.disabled = true;
      fix.title = 'Innlogging med ID-porten er ikke satt opp i denne installasjonen.';
      return;
    }
    // Med ID-porten på plass er det ingenting mer å si om knappen: den heter
    // det samme uansett om innloggingen mangler eller ikke, og klikket ordner
    // stegene i riktig rekkefølge.
  }

  function wireVarsel(): void {
    const fix = el<HTMLButtonElement>('#varsel-fiks');
    const status = el<HTMLParagraphElement>('#ubekreftet-status');
    fix.addEventListener('click', () => {
      const company = ctx.state.selskap;
      if (
        fix.disabled ||
        confirmingCompanyId !== null ||
        company === null ||
        company.orgnr === null ||
        isTestCompany(company) ||
        !canInCompany(company, 'organization:manage')
      ) {
        return;
      }
      let navigating = false;
      fix.disabled = true;
      setStatus(status, 'Et øyeblikk …', 'ok');
      // Asked again on the click rather than trusted from the render: a session
      // that expired, or an ID-porten login finished in another tab, both make
      // the state we drew the button from wrong by the time it is pressed.
      void ctx.loadGovernmentStatus(true, 'bekreft')
        .then((state) => {
          if (ctx.state.selskap?.id !== company.id) return undefined;
          if (!state.available) {
            setStatus(status, 'Innlogging med ID-porten er ikke satt opp her.');
            return undefined;
          }
          if (!state.logged_in) {
            // Written down before leaving, because the trip through BankID ends
            // on a fresh page load that would otherwise have no idea an errand
            // was in progress. Leaves the page, so the disabled button and the
            // status line stay as they are until the browser navigates.
            navigating = true;
            rememberConfirm(company.id);
            window.location.href = governmentLoginStartUrl('/organisasjon/#selskap', 'bekreft');
            return undefined;
          }
          return attemptConfirm(company, status);
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== company.id) return;
          setStatus(
            status,
            error instanceof ApiError ? error.message : 'Vi fikk ikke bekreftet rollen din.',
          );
        })
        .finally(() => {
          if (!navigating) fix.disabled = false;
        });
    });
  }

  function wireEierskap(): void {
    const confirm = el<HTMLButtonElement>('#eierskap-bekreft');
    confirm.addEventListener('click', () => {
      const company = ctx.state.selskap;
      if (
        confirm.disabled ||
        confirmingCompanyId !== null ||
        company === null ||
        company.orgnr === null ||
        isTestCompany(company) ||
        !canInCompany(company, 'organization:manage')
      ) {
        return;
      }
      confirmingCompanyId = company.id;
      const fix = el<HTMLButtonElement>('#varsel-fiks');
      fix.disabled = true;
      confirm.disabled = true;
      setStatus(eierskapStatus(), 'Spør Altinn om rettighetene dine …', 'ok');
      void confirmEierskap(company)
        .then(async (saved) => {
          if (ctx.state.selskap?.id !== company.id) return;
          if (saved === null) {
            setStatus(eierskapStatus(), '');
            return;
          }
          setStatus(eierskapStatus(), `Eierskapet for ${saved.name} er bekreftet.`, 'ok');
          setStatus(selskapStatus, `Eierskapet for ${saved.name} er bekreftet i Altinn.`, 'ok');
          await ctx.actions.loadStoredRegister(saved);
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== company.id) return;
          reportEierskap(error, company.id);
        })
        .finally(() => {
          if (confirmingCompanyId === company.id) {
            confirmingCompanyId = null;
            fix.disabled = false;
            confirm.disabled = false;
          }
        });
    });
  }

  /**
   * Finish a confirmation that went through ID-porten and came back.
   *
   * The callback returns the browser to this page with nothing on the URL to
   * say it succeeded, which is right: a marker there would replay on reload.
   * The note left in `sessionStorage` before leaving is what carries the
   * errand, and this is where it is spent: once, for the company it names, and
   * only while that company is still unconfirmed.
   */
  function resumeConfirm(options: { skipConfirm?: boolean } = {}): boolean {
    const pending = takeConfirm();
    if (pending === null || options.skipConfirm === true) return false;
    const company = ctx.state.companies.find((item) => item.id === pending);
    if (
      company === undefined ||
      company.verified ||
      company.orgnr === null ||
      isTestCompany(company) ||
      !canInCompany(company, 'organization:manage')
    ) {
      return false;
    }
    // The picker may have settled on a different company than the one the
    // errand was for. Confirming is about a named company, so it moves.
    let switched = false;
    if (ctx.state.selskap?.id !== company.id) {
      switched = true;
      ctx.state.selskap = company;
      setActiveCompany(company);
      showSelskap();
    }
    void attemptConfirm(company, el('#ubekreftet-status'));
    return switched;
  }


  return {
    showSelskapDetaljer,
    showSelskap,
    showEierskap,
    syncEierskapAltinnLink,
    showVarsel,
    wireVarsel,
    wireEierskap,
    resumeConfirm,
  };
}
