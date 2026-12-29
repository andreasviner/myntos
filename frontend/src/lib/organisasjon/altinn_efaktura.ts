/**
 * Altinn system user connection and Peppol / eFaktura sending and receiving.
 */

import { initialSelectedSystemUserResources, isSystemUserPending, recommendedSystemUserResources, resolveSelectedResources, resolveSystemUserCheck, rf1086OnlyResources, type SystemUserCheckTrigger, type SystemUserPendingFocus, systemUserSentence } from '../aksjonaer';
import { ALREADY_CLAIMED, ApiError, type Company, createSystemUserRequest, getPeppol, getSystemUserStatus, type PeppolStanding, refreshSystemUserStatus, registerPeppol, setPeppolReceiving, type SystemUserStatus } from '../api';
import { loadCompanies, mountChromeCompanyMenu, refreshSetupBadge } from '../company';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { safeExternalHttpsUrl } from '../links';
import { askClaimedAnyway } from '../ownership';
import { ehfQuotaSentence, receivingSentence, standingSentence } from '../peppol';
import { canInCompany, isTestCompany, setActiveCompany } from '../session';
import { type OrgContext } from './state';

export function createAltinnEfaktura(ctx: OrgContext) {
  // --- Altinn-tilkobling (systembruker) -------------------------------------------

  const altinnStatus = el<HTMLParagraphElement>('#altinn-status');
  let altinnFokus: SystemUserPendingFocus = 'approve';
  let altinnSjekker = false;
  let activeCheckTrigger: SystemUserCheckTrigger = 'load';
  let altinnOppretter = false;
  let altinnForlotFane = false;
  let altinnSistSjekket = 0;
  let altinnSistLastetId: number | null = null;
  let altinnRessursKildeKey: string | null = null;
  let altinnLoadSeq = 0;
  let efakturaLoadSeq = 0;

  /** Bytter hvilken knapp som er grønn mellom «Godkjenn i Altinn ↗» og «Sjekk status i Altinn». */
  function applyAltinnButtonTone(focus: SystemUserPendingFocus): void {
    const confirmLink = el<HTMLAnchorElement>('#altinn-godkjenn');
    const refreshBtn = el<HTMLButtonElement>('#altinn-oppdater');
    const checkPrimary = focus === 'check';
    confirmLink.classList.toggle('btn-primary', !checkPrimary);
    confirmLink.classList.toggle('btn-ghost', checkPrimary);
    refreshBtn.classList.toggle('btn-primary', checkPrimary);
    refreshBtn.classList.toggle('btn-ghost', !checkPrimary);
  }

  function altinnResourceCheckboxes(): HTMLInputElement[] {
    return Array.from(
      el('#altinn-ressurser').querySelectorAll<HTMLInputElement>('input[type="checkbox"]'),
    );
  }

  function readCheckedAltinnResources(): string[] {
    return altinnResourceCheckboxes()
      .filter((box) => box.checked)
      .map((box) => box.value);
  }

  function syncAltinnResourceValidation(): void {
    const details = el<HTMLDetailsElement>('#altinn-avansert');
    const createBtn = el<HTMLButtonElement>('#altinn-opprett');
    const createNewBtn = el<HTMLButtonElement>('#altinn-opprett-ny');
    const boxes = altinnResourceCheckboxes();
    const empty = !details.hidden && boxes.length > 0 && boxes.every((box) => !box.checked);
    show(el('#altinn-ressurs-varsel'), empty);
    createBtn.disabled = altinnOppretter || empty;
    createNewBtn.disabled = altinnOppretter || empty;
  }

  function applyAltinnPreset(resources: readonly string[]): void {
    const wanted = new Set(resources);
    for (const box of altinnResourceCheckboxes()) {
      box.checked = wanted.has(box.value);
    }
    syncAltinnResourceValidation();
  }

  function renderAltinnResources(answer: SystemUserStatus): void {
    const entries = Object.entries(answer.resource_labels ?? {});
    const initial = new Set(initialSelectedSystemUserResources(answer));
    const list = el<HTMLDivElement>('#altinn-ressurser');
    list.replaceChildren(
      ...entries.map(([resourceId, labelText]) => {
        const row = document.createElement('label');
        row.className = 'org-altinn-resource';
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.value = resourceId;
        input.checked = initial.has(resourceId);
        const text = document.createElement('span');
        text.textContent = labelText;
        row.append(input, text);
        return row;
      }),
    );
  }

  /**
   * Når en systembruker godkjennes i Altinn for et ubekreftet selskap,
   * bekrefter backend selskapet automatisk. Last inn selskapslisten på nytt og
   * oppdater toppbanneret, eierskapsblokken og e-faktura uten ekstra klikk.
   */
  async function syncCompanyVerifiedFromAltinn(companyId: number): Promise<void> {
    try {
      const freshList = await loadCompanies(true);
      if (ctx.state.selskap?.id !== companyId) return;
      ctx.state.companies = freshList;
      const updated = ctx.state.companies.find((item) => item.id === companyId);
      if (updated === undefined) return;
      ctx.state.selskap = updated;
    } catch {
      if (ctx.state.selskap?.id !== companyId) return;
      const updated: Company = { ...ctx.state.selskap, verified: true };
      ctx.state.companies = ctx.state.companies.map((item) => (item.id === companyId ? updated : item));
      ctx.state.selskap = updated;
    }
    const confirmed = ctx.state.selskap;
    if (confirmed === null || confirmed.id !== companyId) return;
    setActiveCompany(confirmed);
    refreshSetupBadge(confirmed);
    mountChromeCompanyMenu(ctx.state.companies, confirmed);
    ctx.actions.showSelskapDetaljer(confirmed);
    ctx.actions.showEierskap();
    ctx.actions.showVarsel(null);
    ctx.actions.showRegisterAge();
    ctx.state.efakturaTegnet = showEfaktura(confirmed);
    await ctx.actions.loadStoredRegister(confirmed);
  }

  async function sendSystemUserRequest(
    company: Company,
    resources: string[] | undefined,
  ): Promise<SystemUserStatus | null> {
    const baseOptions = resources !== undefined ? { resources } : undefined;
    try {
      return await createSystemUserRequest(company.id, baseOptions);
    } catch (error: unknown) {
      if (!(error instanceof ApiError && error.code === ALREADY_CLAIMED)) throw error;
    }
    if (!(await askClaimedAnyway(company.name))) return null;
    if (ctx.state.selskap?.id !== company.id) return null;
    return createSystemUserRequest(company.id, {
      ...(resources !== undefined ? { resources } : {}),
      even_if_claimed: true,
    });
  }

  async function showAltinn(company: Company): Promise<void> {
    const seq = ++altinnLoadSeq;
    if (company.orgnr === null || isTestCompany(company) || !canInCompany(company, 'ledger:read')) {
      ctx.state.altinnSvar = null;
      altinnRessursKildeKey = null;
      ctx.state.altinnSettled = true;
      ctx.state.altinnTilgjengelig = false;
      el<HTMLDetailsElement>('#altinn-avansert').open = false;
      ctx.actions.syncEierskapAltinnLink();
      ctx.actions.syncOrgTabs();
      return;
    }
    if (ctx.state.altinnSvar !== null && ctx.state.altinnSvar.company_id !== company.id) {
      ctx.state.altinnSvar = null;
      altinnFokus = 'approve';
      altinnForlotFane = false;
      altinnSistSjekket = 0;
      altinnSistLastetId = null;
      altinnRessursKildeKey = null;
      el<HTMLDetailsElement>('#altinn-avansert').open = false;
      clearStatus(altinnStatus);
    }
    let answer: SystemUserStatus;
    try {
      answer = await getSystemUserStatus(company.id);
    } catch {
      if (seq !== altinnLoadSeq || ctx.state.selskap?.id !== company.id) return;
      ctx.state.altinnSettled = true;
      ctx.state.altinnTilgjengelig = false;
      ctx.actions.syncEierskapAltinnLink();
      ctx.actions.syncOrgTabs();
      return;
    }
    if (seq !== altinnLoadSeq || ctx.state.selskap?.id !== company.id) return;
    drawAltinn(answer);
    if (answer.approved && answer.company_verified && !company.verified) {
      void syncCompanyVerifiedFromAltinn(company.id);
    }
    // Altinn sender brukeren tilbake til /organisasjon/ etter godkjenning i ny fane.
    // Sjekk automatisk en gang når siden åpnes med en ventende forespørsel, også
    // når selskapet startet ubekreftet, så kortet oppdaterer seg uten ekstra klikk.
    const pendingId = answer.system_user?.id ?? null;
    if (
      isSystemUserPending(answer) &&
      ctx.mayAdmin() &&
      pendingId !== null &&
      altinnSistLastetId !== pendingId
    ) {
      altinnSistLastetId = pendingId;
      void sjekkAltinnStatus('load');
    }
  }

  function drawAltinn(answer: SystemUserStatus): void {
    ctx.state.altinnSvar = answer;
    if (!isSystemUserPending(answer)) {
      altinnFokus = 'approve';
      altinnForlotFane = false;
    }
    ctx.state.altinnSettled = true;
    ctx.state.altinnTilgjengelig = true;
    ctx.actions.syncEierskapAltinnLink();
    ctx.actions.syncOrgTabs();

    const companyVerified =
      ctx.state.selskap !== null ? ctx.state.selskap.verified || answer.company_verified : answer.company_verified;
    el('#altinn-na').textContent = systemUserSentence(answer, { companyVerified });
    const merke = el('#altinn-merke');
    if (answer.approved) {
      merke.textContent = 'Godkjent';
      merke.removeAttribute('data-tone');
      show(merke, true);
    } else if (answer.system_user && answer.system_user.status === 'new') {
      merke.textContent = 'Venter på godkjenning';
      merke.setAttribute('data-tone', 'vent');
      show(merke, true);
    } else {
      show(merke, false);
    }

    const may = ctx.mayAdmin();
    show(el('#altinn-les'), !may && answer.available);

    const hasPending = isSystemUserPending(answer);
    const canCreate = may && answer.available && !answer.approved && !hasPending;
    const confirmLink = el<HTMLAnchorElement>('#altinn-godkjenn');
    const safeConfirmUrl = hasPending ? safeExternalHttpsUrl(answer.system_user?.confirm_url) : null;
    if (safeConfirmUrl !== null) {
      confirmLink.href = safeConfirmUrl;
      show(confirmLink, true);
    } else {
      confirmLink.href = '#';
      show(confirmLink, false);
    }
    const canRefresh = may && answer.available && answer.system_user !== null && !answer.approved;
    show(el('#altinn-opprett'), canCreate);
    show(el('#altinn-oppdater'), canRefresh);
    applyAltinnButtonTone(hasPending ? altinnFokus : 'approve');
    show(el('#altinn-aksjonaer'), answer.approved);
    show(el('#altinn-aarsregnskap'), answer.approved);
    show(
      el('#altinn-knapper'),
      canCreate || !confirmLink.hidden || canRefresh || answer.approved,
    );

    const hasResources = Object.keys(answer.resource_labels ?? {}).length > 0;
    const showAdvanced = may && answer.available && hasResources && (canCreate || answer.approved);
    const details = el<HTMLDetailsElement>('#altinn-avansert');
    el('#altinn-avansert-tittel').textContent = answer.approved
      ? 'Avansert: endre tilganger for systembruker'
      : 'Avansert: velg hvilke tjenester som skal inkluderes';
    show(details, showAdvanced);
    show(el('#altinn-avansert-knapper'), showAdvanced && answer.approved);
    show(el('#altinn-opprett-ny'), showAdvanced && answer.approved);

    if (showAdvanced) {
      const sourceResources = initialSelectedSystemUserResources(answer);
      const nextKey = `${answer.company_id}:${answer.approved ? 'approved' : 'new'}:${answer.system_user?.id ?? 0}:${sourceResources.join(',')}:${Object.keys(answer.resource_labels).join(',')}`;
      if (altinnRessursKildeKey !== nextKey) {
        altinnRessursKildeKey = nextKey;
        renderAltinnResources(answer);
      }
    } else {
      details.open = false;
    }
    syncAltinnResourceValidation();
  }

  /**
   * Henter gjeldende status for systembrukeren fra Altinn.
   *
   * Kjøres både ved klikk på «Sjekk status i Altinn», automatisk når brukeren
   * kommer tilbake fra en annen fane, og en gang ved sidelast etter retur fra
   * Altinn. Samtidige kall slås sammen slik at retur fra fane ikke sender to
   * spørringer etter hverandre.
   */
  async function sjekkAltinnStatus(trigger: SystemUserCheckTrigger): Promise<void> {
    const company = ctx.state.selskap;
    if (company === null || !ctx.mayAdmin() || company.orgnr === null || isTestCompany(company)) {
      return;
    }
    if (altinnSjekker) {
      // Upgrade a quiet page-load check when returning from Altinn or when the
      // user explicitly presses «Sjekk status i Altinn», so their trigger is
      // never silently dropped while the same refresh request is in flight.
      if (trigger !== 'load' && activeCheckTrigger === 'load') {
        activeCheckTrigger = trigger;
        const refreshBtn = el<HTMLButtonElement>('#altinn-oppdater');
        refreshBtn.textContent = 'Sjekker status i Altinn …';
        if (trigger === 'return') {
          altinnFokus = 'check';
          applyAltinnButtonTone('check');
        }
        clearStatus(altinnStatus);
      }
      return;
    }
    if (trigger === 'return') {
      if (!isSystemUserPending(ctx.state.altinnSvar)) return;
      if (Date.now() - altinnSistSjekket < 2000) return;
    }

    const companyId = company.id;
    const refreshBtn = el<HTMLButtonElement>('#altinn-oppdater');
    activeCheckTrigger = trigger;
    const previousFocus: SystemUserPendingFocus = trigger === 'return' ? 'check' : altinnFokus;
    if (trigger === 'return') {
      altinnFokus = 'check';
      applyAltinnButtonTone('check');
    }

    altinnSjekker = true;
    refreshBtn.disabled = true;
    if (trigger !== 'load') {
      refreshBtn.textContent = 'Sjekker status i Altinn …';
      clearStatus(altinnStatus);
    }

    try {
      let answer: SystemUserStatus;
      try {
        answer = await refreshSystemUserStatus(companyId);
      } catch (error: unknown) {
        if (!(error instanceof ApiError && error.code === ALREADY_CLAIMED)) throw error;
        const agreed = await askClaimedAnyway(company.name);
        if (!agreed || ctx.state.selskap?.id !== companyId) {
          if (activeCheckTrigger !== 'load') clearStatus(altinnStatus);
          return;
        }
        answer = await refreshSystemUserStatus(companyId, { even_if_claimed: true });
      }
      if (ctx.state.selskap?.id !== companyId) return;
      const effectiveTrigger = activeCheckTrigger;
      const effectivePreviousFocus: SystemUserPendingFocus =
        effectiveTrigger === 'return' ? 'check' : previousFocus;
      altinnLoadSeq += 1;
      altinnSistSjekket = Date.now();
      const outcome = resolveSystemUserCheck({
        answer,
        trigger: effectiveTrigger,
        previousFocus: effectivePreviousFocus,
      });
      altinnFokus = outcome.focus;
      if (answer.approved) {
        clearAltinnReturn();
        el<HTMLDetailsElement>('#altinn-avansert').open = false;
      }
      drawAltinn(answer);
      if (ctx.state.selskap !== null && ctx.state.selskap.id === companyId) {
        void ctx.actions.loadOppsett(ctx.state.selskap, true);
      }
      if (answer.approved && answer.company_verified && !company.verified) {
        await syncCompanyVerifiedFromAltinn(companyId);
      }
      if (outcome.statusMessage !== null) {
        setStatus(altinnStatus, outcome.statusMessage, outcome.statusTone);
      } else if (effectiveTrigger === 'manual') {
        clearStatus(altinnStatus);
      }
    } catch (error: unknown) {
      if (ctx.state.selskap?.id !== companyId) return;
      altinnLoadSeq += 1;
      altinnSistSjekket = Date.now();
      if (activeCheckTrigger !== 'load') {
        setStatus(
          altinnStatus,
          error instanceof ApiError
            ? error.message
            : 'Klarte ikke å hente status fra Altinn. Prøv igjen.',
        );
      }
    } finally {
      altinnSjekker = false;
      activeCheckTrigger = 'load';
      refreshBtn.disabled = false;
      refreshBtn.textContent = 'Sjekk status i Altinn';
    }
  }

  async function opprettAltinnForesporsel(): Promise<void> {
    if (altinnOppretter) return;
    const company = ctx.state.selskap;
    if (company === null || !ctx.mayAdmin() || company.orgnr === null || isTestCompany(company)) return;
    const statusNow = ctx.state.altinnSvar;
    let requestedResources: string[] | undefined = undefined;
    if (statusNow !== null && altinnResourceCheckboxes().length > 0) {
      const resolved = resolveSelectedResources(readCheckedAltinnResources(), statusNow);
      if (resolved === null) {
        syncAltinnResourceValidation();
        return;
      }
      requestedResources = resolved;
    }

    altinnOppretter = true;
    syncAltinnResourceValidation();
    clearStatus(altinnStatus);
    const companyId = company.id;

    try {
      const answer = await sendSystemUserRequest(company, requestedResources);
      if (answer === null || ctx.state.selskap?.id !== companyId) return;
      altinnLoadSeq += 1;
      el<HTMLDetailsElement>('#altinn-avansert').open = false;
      altinnFokus = 'approve';
      altinnForlotFane = false;
      drawAltinn(answer);
      if (ctx.state.selskap !== null && ctx.state.selskap.id === companyId) {
        void ctx.actions.loadOppsett(ctx.state.selskap, true);
      }
      if (answer.approved && answer.company_verified && !company.verified) {
        await syncCompanyVerifiedFromAltinn(companyId);
      }
      setStatus(
        altinnStatus,
        answer.approved
          ? 'Systembrukeren er godkjent i Altinn. Selskapet kan nå sende oppgaver direkte fra Myntos.'
          : 'Forespørsel opprettet i Altinn. Åpne «Godkjenn i Altinn» for å fullføre, og trykk deretter «Sjekk status i Altinn».',
        'ok',
      );
    } catch (error: unknown) {
      if (ctx.state.selskap?.id !== companyId) return;
      setStatus(
        altinnStatus,
        error instanceof ApiError
          ? error.message
          : 'Klarte ikke å opprette systembruker i Altinn. Prøv igjen.',
      );
    } finally {
      altinnOppretter = false;
      syncAltinnResourceValidation();
    }
  }

  const ALTINN_RETURN_KEY = 'myntos.altinn-return';
  const ALTINN_RETURN_TTL_MS = 15 * 60 * 1000;

  function markAltinnReturn(companyId: number): void {
    try {
      window.localStorage.setItem(
        ALTINN_RETURN_KEY,
        JSON.stringify({ companyId, at: Date.now() }),
      );
    } catch {
      // Ignore blocked storage in private browsing.
    }
  }

  function clearAltinnReturn(): void {
    try {
      window.localStorage.removeItem(ALTINN_RETURN_KEY);
    } catch {
      // Ignore blocked storage.
    }
  }

  function isAltinnReferrer(): boolean {
    if (!document.referrer) return false;
    try {
      const host = new URL(document.referrer).hostname.toLowerCase();
      return host === 'altinn.no' || host.endsWith('.altinn.no');
    } catch {
      return false;
    }
  }

  function consumeAltinnReturn(companyId: number | undefined): boolean {
    let flagged = false;
    try {
      const raw = window.localStorage.getItem(ALTINN_RETURN_KEY);
      if (raw !== null) {
        window.localStorage.removeItem(ALTINN_RETURN_KEY);
        const parsed = JSON.parse(raw) as { companyId?: unknown; at?: unknown };
        if (
          typeof parsed.at === 'number' &&
          Date.now() - parsed.at <= ALTINN_RETURN_TTL_MS &&
          (companyId === undefined || parsed.companyId === companyId)
        ) {
          flagged = true;
        }
      }
    } catch {
      // Ignore malformed or blocked storage.
    }
    return flagged || isAltinnReferrer();
  }

  function wireAltinn(): void {
    el<HTMLButtonElement>('#altinn-opprett').addEventListener('click', () => {
      void opprettAltinnForesporsel();
    });

    el<HTMLButtonElement>('#altinn-opprett-ny').addEventListener('click', () => {
      void opprettAltinnForesporsel();
    });

    el<HTMLButtonElement>('#altinn-velg-rf1086').addEventListener('click', () => {
      if (ctx.state.altinnSvar === null) return;
      applyAltinnPreset(rf1086OnlyResources(ctx.state.altinnSvar));
    });

    el<HTMLButtonElement>('#altinn-velg-alle').addEventListener('click', () => {
      if (ctx.state.altinnSvar === null) return;
      applyAltinnPreset(recommendedSystemUserResources(ctx.state.altinnSvar));
    });

    el<HTMLDivElement>('#altinn-ressurser').addEventListener('change', () => {
      syncAltinnResourceValidation();
    });

    // Når brukeren åpner «Godkjenn i Altinn ↗», blir neste steg å sjekke status.
    // Knappen bytter derfor til grønn med en gang, og retur til fanen sjekker automatisk.
    const confirmLink = el<HTMLAnchorElement>('#altinn-godkjenn');
    confirmLink.addEventListener('click', () => {
      if (!isSystemUserPending(ctx.state.altinnSvar)) return;
      if (ctx.state.selskap !== null) markAltinnReturn(ctx.state.selskap.id);
      altinnForlotFane = true;
      altinnSistSjekket = 0;
      altinnFokus = 'check';
      applyAltinnButtonTone('check');
      clearStatus(altinnStatus);
    });

    const refreshBtn = el<HTMLButtonElement>('#altinn-oppdater');
    refreshBtn.addEventListener('click', () => {
      void sjekkAltinnStatus('manual');
    });

    // Brukeren godkjenner i en annen fane eller et annet vindu. Ved retur sjekkes
    // status automatisk mot Altinn; visibilitychange og focus deler flagget slik
    // at ett fanebytte bare utløser en forespørsel.
    const handleReturnFromOtherTab = (): void => {
      if (!altinnForlotFane || document.visibilityState !== 'visible') return;
      altinnForlotFane = false;
      void sjekkAltinnStatus('return');
    };
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden') {
        if (isSystemUserPending(ctx.state.altinnSvar)) altinnForlotFane = true;
        return;
      }
      handleReturnFromOtherTab();
    });
    window.addEventListener('blur', () => {
      if (isSystemUserPending(ctx.state.altinnSvar)) altinnForlotFane = true;
    });
    window.addEventListener('focus', handleReturnFromOtherTab);
  }

  // --- E-faktura ------------------------------------------------------------------
  //
  // Spurt hver gang selskapet tegnes, aldri husket: bekreftelsen over kan
  // nettopp ha skjedd, og identitetskontrollen skjer på tilgangspunktets side,
  // så det eneste som vet om den er fullført, er backend, som spør dem.

  const efakturaStatus = el<HTMLParagraphElement>('#efaktura-status');

  async function showEfaktura(company: Company): Promise<void> {
    const seq = ++efakturaLoadSeq;
    if (company.orgnr === null || isTestCompany(company) || !canInCompany(company, 'invoices:read')) {
      ctx.state.efakturaSettled = true;
      ctx.state.efakturaTilgjengelig = false;
      ctx.actions.syncOrgTabs();
      return;
    }
    let answer: PeppolStanding;
    try {
      answer = await getPeppol(company.id);
    } catch {
      if (seq !== efakturaLoadSeq || ctx.state.selskap?.id !== company.id) return;
      // Ingenting å si er bedre enn et steg som kanskje er feil.
      ctx.state.efakturaSettled = true;
      ctx.state.efakturaTilgjengelig = false;
      ctx.actions.syncOrgTabs();
      return;
    }
    // Byttet selskap mens svaret var underveis: dette svaret hører til et annet.
    if (seq !== efakturaLoadSeq || ctx.state.selskap?.id !== company.id) return;
    drawEfaktura(answer);
  }

  function drawEfaktura(answer: PeppolStanding): void {
    const sentence = standingSentence(answer);
    ctx.state.efakturaSettled = true;
    ctx.state.efakturaTilgjengelig = sentence !== null;
    ctx.actions.syncOrgTabs();
    if (sentence === null) return;
    el('#efaktura-na').textContent = sentence;
    const quotaLine = ehfQuotaSentence(answer);
    const quotaEl = el('#efaktura-kvote');
    quotaEl.textContent = quotaLine ?? '';
    show(quotaEl, quotaLine !== null);
    const merke = el('#efaktura-merke');
    if (answer.can_receive) {
      merke.textContent = 'Sending og mottak på';
      merke.removeAttribute('data-tone');
      show(merke, true);
    } else if (answer.can_send) {
      merke.textContent = 'Kun sending';
      merke.setAttribute('data-tone', 'vent');
      show(merke, true);
    } else {
      merke.textContent = 'Ikke aktivert';
      merke.setAttribute('data-tone', 'vent');
      show(merke, true);
    }
    const may = ctx.mayAdmin();
    show(el('#efaktura-les'), !may);
    const bekreft = may && !answer.company_confirmed;
    const registrer = may && answer.company_confirmed && !answer.can_send;
    show(el('#efaktura-bekreft'), bekreft);
    show(el('#efaktura-registrer'), registrer);
    show(el('#efaktura-knapper'), bekreft || registrer);

    const mottakText = receivingSentence(answer);
    show(el('#efaktura-mottak'), mottakText !== null);
    if (mottakText !== null) {
      el('#efaktura-mottak-na').textContent = mottakText;
      show(el('#efaktura-innboks-rad'), answer.can_receive);
      const canTurnOn = may && !answer.can_receive;
      const canTurnOff = may && answer.can_receive;
      const checkbox = el<HTMLInputElement>('#efaktura-mottak-bekreft');
      if (!canTurnOn) checkbox.checked = false;
      show(el('#efaktura-mottak-check-rad'), canTurnOn);
      const onBtn = el<HTMLButtonElement>('#efaktura-mottak-paa');
      const offBtn = el<HTMLButtonElement>('#efaktura-mottak-av');
      show(onBtn, canTurnOn);
      show(offBtn, canTurnOff);
      onBtn.disabled = !checkbox.checked;
      show(el('#efaktura-mottak-knapper'), canTurnOn || canTurnOff);
    }
  }

  function wireEfaktura(): void {
    const registrer = el<HTMLButtonElement>('#efaktura-registrer');
    registrer.addEventListener('click', () => {
      const company = ctx.state.selskap;
      if (registrer.disabled || !ctx.mayAdmin() || company === null) return;
      const companyId = company.id;
      registrer.disabled = true;
      clearStatus(efakturaStatus);
      void registerPeppol(companyId)
        .then((answer) => {
          if (ctx.state.selskap?.id !== companyId) return;
          efakturaLoadSeq += 1;
          drawEfaktura(answer);
          void ctx.actions.loadOppsett(ctx.state.selskap, true);
          setStatus(efakturaStatus, 'Selskapet er registrert for sending av e-faktura.', 'ok');
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== companyId) return;
          setStatus(
            efakturaStatus,
            error instanceof ApiError
              ? error.message
              : 'Fikk ikke registrert selskapet. Prøv igjen.',
          );
        })
        .finally(() => {
          registrer.disabled = false;
        });
    });

    const checkbox = el<HTMLInputElement>('#efaktura-mottak-bekreft');
    const onBtn = el<HTMLButtonElement>('#efaktura-mottak-paa');
    const offBtn = el<HTMLButtonElement>('#efaktura-mottak-av');
    checkbox.addEventListener('change', () => {
      onBtn.disabled = !checkbox.checked;
    });

    const toggleReceiving = (button: HTMLButtonElement, enabled: boolean): void => {
      const company = ctx.state.selskap;
      if (button.disabled || !ctx.mayAdmin() || company === null) return;
      const companyId = company.id;
      button.disabled = true;
      clearStatus(efakturaStatus);
      void setPeppolReceiving(companyId, enabled)
        .then((answer) => {
          if (ctx.state.selskap?.id !== companyId) return;
          efakturaLoadSeq += 1;
          drawEfaktura(answer);
          void ctx.actions.loadOppsett(ctx.state.selskap, true);
          setStatus(
            efakturaStatus,
            enabled
              ? 'Mottak av e-faktura er slått på.'
              : 'Mottak av e-faktura er slått av, og organisasjonsnummeret er frigitt for andre programmer.',
            'ok',
          );
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id !== companyId) return;
          setStatus(
            efakturaStatus,
            error instanceof ApiError
              ? error.message
              : 'Fikk ikke oppdatert mottak av e-faktura. Prøv igjen.',
          );
        })
        .finally(() => {
          if (enabled) {
            onBtn.disabled = !checkbox.checked;
          } else {
            offBtn.disabled = false;
          }
        });
    };

    onBtn.addEventListener('click', () => toggleReceiving(onBtn, true));
    offBtn.addEventListener('click', () => {
      if (
        !window.confirm(
          t(
            'Slå av mottak av e-faktura? Nye leverandørfakturaer sendt som e-faktura vil ikke lenger komme inn i Myntos.',
            'Disable e-invoice receiving? New supplier invoices sent as e-invoices will no longer arrive in Myntos.',
          ),
        )
      ) {
        return;
      }
      toggleReceiving(offBtn, false);
    });
  }

  return {
    showAltinn,
    sjekkAltinnStatus,
    consumeAltinnReturn,
    wireAltinn,
    showEfaktura,
    wireEfaktura,
  };
}
