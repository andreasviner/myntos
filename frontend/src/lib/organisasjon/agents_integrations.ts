/**
 * KI agent keys and server integration keys dialogs and management tables.
 */

import { DEFAULT_MODE, isAgentInviteWarningHidden, isLive, type Mode, MODES, pasteText, rememberAgentInviteWarningHidden, rightsLabel, scopesFor, settleModes, stateLabel } from '../agentkeys';
import { API_BASE_URL, type AgentKey, ApiError, type Company, createAgentKey, createIntegrationKey, type IntegrationKey, listAgentKeys, listApprovals, listIntegrationKeys, setAgentAccess, setAgentKeyMottakMailAccess, setAgentKeyPsd2Access, stopAgentKey, stopIntegrationKey, updateAccountPreferences } from '../api';
import { isWaiting } from '../approvals';
import { refreshAfterWrite, refreshSafely } from '../async_guards';
import { reportUnexpectedError } from '../clienterrors';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDate } from '../format';
import { t } from '../i18n';
import { addressesLabel, integrationStateLabel, parseAddresses } from '../integrationkeys';
import { canInCompany, patchCachedSessionUser } from '../session';
import { dismissOrgFocusPulse } from './focus';
import { cell, type OrgContext } from './state';

export function createAgentsIntegrations(ctx: OrgContext) {
  // --- KI-agenter og API-nøkler ------------------------------------------------------
  //
  // Personens ende av docs/agents-and-api.md: slå på, lag en nøkkel, gi den til
  // agenten eller programmet, se hva som ble av den. Selve byttet av nøkkelen
  // gjør agenten mot API-et; siden her ser aldri noe annet enn
  // tilkoblingsnøkkelen, og bare én gang.

  const agentStatus = el<HTMLParagraphElement>('#agent-status');
  const agentBody = el<HTMLTableSectionElement>('#agent-nokler');
  const agentDialog = el<HTMLDialogElement>('#agent-dialog');
  const dialogStatus = el<HTMLParagraphElement>('#agent-dialog-status');
  const agentForm = el<HTMLFormElement>('#agent-form');
  const paste = el<HTMLTextAreaElement>('#agent-lim');

  // Spurt hver gang, aldri husket, av samme grunn som mayManage(): selskapet
  // kan ha blitt byttet ut med et nyere svar siden sist.
  const agentsOn = (): boolean => ctx.state.selskap?.agent_access_enabled === true;
  const mayCreateKey = (): boolean => canInCompany(ctx.state.selskap, 'agent_key:create');
  const mayWriteWithKey = (): boolean => canInCompany(ctx.state.selskap, 'ledger:write');
  let agentsLoadSeq = 0;
  let waitingLoadSeq = 0;
  let integrationsLoadSeq = 0;


  function sistBrukt(key: AgentKey): string {
    if (key.last_used_at === null) return 'Aldri';
    const dag = isoDate(key.last_used_at.slice(0, 10));
    return key.last_used_client === null ? dag : `${dag}, ${key.last_used_client}`;
  }

  function renderAgentKeys(keys: AgentKey[]): void {
    agentBody.replaceChildren();
    // Hvem som laget nøkkelen står bare når listen har andres nøkler i seg,
    // og det har den bare for den som styrer tilgangen. «Deg» på hver rad i
    // ens egen liste svarer ikke på noe.
    const andres = keys.some((key) => !key.is_own);
    show(el('#agent-hvem-kol'), andres);
    for (const key of keys) {
      const row = document.createElement('tr');
      const hvem = cell(key.is_own ? 'Deg' : key.person_name);
      if (!key.is_own) hvem.dataset.noTranslate = 'true';
      hvem.hidden = !andres;

      const handling = document.createElement('td');
      if (isLive(key)) {
        const actions = document.createElement('div');
        actions.className = 'org-agent-handlinger';
        if (key.psd2_read_allowed === true) {
          const avPsd2 = document.createElement('button');
          avPsd2.type = 'button';
          avPsd2.className = 'btn-link';
          avPsd2.textContent = 'Slå av banktilgang';
          avPsd2.addEventListener('click', () => {
            if (avPsd2.disabled || ctx.state.selskap === null) return;
            const companyId = ctx.state.selskap.id;
            avPsd2.disabled = true;
            void setAgentKeyPsd2Access(companyId, key.id, false)
              .then(() => {
                if (ctx.state.selskap?.id !== companyId) return undefined;
                return refreshAfterWrite(
                  refreshAgents,
                  agentStatus,
                  `Direkte PSD2-banktilgang er slått av for «${key.name}».`,
                );
              })
              .catch((error: unknown) => {
                avPsd2.disabled = false;
                if (ctx.state.selskap?.id !== companyId) return;
                setStatus(
                  agentStatus,
                  error instanceof ApiError
                    ? error.message
                    : 'Kunne ikke slå av banktilgangen for nøkkelen.',
                );
              });
          });
          actions.append(avPsd2);
        }
        if (key.mottak_mail_read_allowed === true) {
          const avMail = document.createElement('button');
          avMail.type = 'button';
          avMail.className = 'btn-link';
          avMail.textContent = 'Slå av e-postlesing';
          avMail.addEventListener('click', () => {
            if (avMail.disabled || ctx.state.selskap === null) return;
            const companyId = ctx.state.selskap.id;
            avMail.disabled = true;
            void setAgentKeyMottakMailAccess(companyId, key.id, false)
              .then(() => {
                if (ctx.state.selskap?.id !== companyId) return undefined;
                return refreshAfterWrite(
                  refreshAgents,
                  agentStatus,
                  `Direkte e-postlesing i Innboks er slått av for «${key.name}».`,
                );
              })
              .catch((error: unknown) => {
                avMail.disabled = false;
                if (ctx.state.selskap?.id !== companyId) return;
                setStatus(
                  agentStatus,
                  error instanceof ApiError
                    ? error.message
                    : 'Kunne ikke slå av e-postlesing for nøkkelen.',
                );
              });
          });
          actions.append(avMail);
        }
        const stopp = document.createElement('button');
        stopp.type = 'button';
        stopp.className = 'btn-link';
        stopp.textContent = 'Stopp';
        stopp.addEventListener('click', () => {
          if (stopp.disabled || ctx.state.selskap === null) return;
          const companyId = ctx.state.selskap.id;
          stopp.disabled = true;
          void stopAgentKey(companyId, key.id)
            .then(() => {
              if (ctx.state.selskap?.id !== companyId) return undefined;
              return refreshAfterWrite(refreshAgents, agentStatus, `Nøkkelen «${key.name}» er stoppet.`);
            })
            .catch((error: unknown) => {
              stopp.disabled = false;
              if (ctx.state.selskap?.id !== companyId) return;
              setStatus(
                agentStatus,
                error instanceof ApiError ? error.message : 'Nøkkelen ble ikke stoppet.',
              );
            });
        });
        actions.append(stopp);
        handling.append(actions);
      }

      const rettCelle = document.createElement('td');
      if (key.psd2_read_allowed === true || key.mottak_mail_read_allowed === true) {
        const stack = document.createElement('div');
        stack.className = 'org-agent-rett-celle';
        const textSpan = document.createElement('span');
        textSpan.textContent = rightsLabel(key);
        stack.append(textSpan);
        if (key.psd2_read_allowed === true) {
          const badge = document.createElement('span');
          badge.className = 'org-agent-psd2-merke';
          badge.textContent = 'Direkte PSD2-banktilgang';
          stack.append(badge);
        }
        if (key.mottak_mail_read_allowed === true) {
          const badge = document.createElement('span');
          badge.className = 'org-agent-psd2-merke';
          badge.textContent = 'Leser e-post i Innboks';
          stack.append(badge);
        }
        rettCelle.append(stack);
      } else {
        rettCelle.textContent = rightsLabel(key);
      }

      const nameCell = cell(key.name);
      nameCell.dataset.noTranslate = 'true';
      row.append(
        nameCell,
        rettCelle,
        hvem,
        cell(sistBrukt(key)),
        cell(stateLabel(key)),
        handling,
      );
      agentBody.append(row);
    }
    show(el('#agent-tabell'), keys.length > 0);
    show(el('#agent-tom'), keys.length === 0);
  }

  /** «2 forespørsler venter på godkjenning», med lenke dit, når noe venter. */
  async function showWaiting(company: Company): Promise<void> {
    const seq = ++waitingLoadSeq;
    const waiting = (await listApprovals(company.id, 'pending')).filter(isWaiting);
    if (seq !== waitingLoadSeq || ctx.state.selskap?.id !== company.id) return;
    const line = el('#agent-venter');
    show(line, waiting.length > 0);
    el('#agent-venter-lenke').textContent =
      waiting.length === 1
        ? '1 forespørsel venter på godkjenning'
        : `${waiting.length} forespørsler venter på godkjenning`;
  }

  /** Kortet med nøklene står bare når nøkler er slått på og brukeren kan bruke eller styre dem. */
  function showAgents(): void {
    const canSee = mayCreateKey() || ctx.mayManage();
    const on = agentsOn() && canSee;
    show(el('#agenter'), on);
    show(el('#agent-vis'), ctx.state.selskap !== null && mayCreateKey());
    show(el('#agent-av-trinn'), on && ctx.mayManage());
  }

  async function refreshAgents(): Promise<void> {
    showAgents();
    if (!agentsOn() || ctx.state.selskap === null || (!mayCreateKey() && !ctx.mayManage())) {
      agentsLoadSeq += 1;
      waitingLoadSeq += 1;
      agentBody.replaceChildren();
      show(el('#agent-venter'), false);
      show(el('#agent-tabell'), false);
      show(el('#agent-tom'), false);
      return;
    }
    const company = ctx.state.selskap;
    const seq = ++agentsLoadSeq;
    const keys = await listAgentKeys(company.id);
    if (seq !== agentsLoadSeq || ctx.state.selskap?.id !== company.id) return;
    renderAgentKeys(keys);
    // For seg selv: en liste over ventende forespørsler som ikke kom, skal
    // ikke ta nøklene med seg.
    void showWaiting(company).catch((error: unknown) => {
      if (ctx.state.selskap?.id !== company.id) return;
      reportUnexpectedError(error);
      show(el('#agent-venter'), false);
    });
  }

  function reportAgents(error: unknown, fallback: string): void {
    setStatus(agentStatus, error instanceof ApiError ? error.message : fallback);
  }

  function reportInDialog(error: unknown, fallback: string): void {
    setStatus(dialogStatus, error instanceof ApiError ? error.message : fallback);
  }

  /** Hvilken av de fem tilstandene vinduet står i. */
  function showPane(pane: 'samtykke' | 'av-spor' | 'advarsel' | 'skjema' | 'ny'): void {
    show(el('#agent-samtykke'), pane === 'samtykke');
    show(el('#agent-av-spor'), pane === 'av-spor');
    show(el('#agent-advarsel'), pane === 'advarsel');
    show(agentForm, pane === 'skjema');
    show(el('#agent-ny'), pane === 'ny');
  }

  function checkedMode(name: 'write' | 'post'): Mode {
    const picked = agentForm.querySelector<HTMLInputElement>(`input[name="${name}"]:checked`);
    return (picked?.value as Mode | undefined) ?? DEFAULT_MODE;
  }

  /**
   * Hold «Bokføre» innenfor «Forberede», slik backend krever.
   *
   * Valgene for «Bokføre» som rekker lenger enn «Forberede» er ikke bare
   * flyttet bort fra, men slått av, så skjemaet viser hva som går an i stedet
   * for å rette på det etterpå.
   */
  function syncModes(): void {
    const write = checkedMode('write');
    const settled = settleModes(write, checkedMode('post'));
    const order = MODES.map((mode) => mode.value);
    for (const input of agentForm.querySelectorAll<HTMLInputElement>('input[name="post"]')) {
      input.disabled = order.indexOf(input.value as Mode) < order.indexOf(write);
      input.checked = input.value === settled.post;
    }
  }

  function prepareForm(): void {
    agentForm.reset();
    const offered = mayWriteWithKey();
    show(el('#agent-rettigheter'), offered);
    show(el('#agent-bare-lese'), !offered);
    syncModes();
    showPane('skjema');
  }

  function openInviteStep(): void {
    if (isAgentInviteWarningHidden(ctx.state.currentUser)) {
      prepareForm();
    } else {
      showPane('advarsel');
    }
  }

  /**
   * Åpne vinduet i den tilstanden selskapet står i.
   *
   * Første gang, mens nøkler er av, er det samtykket: det man må vite før de
   * slås på. Står de på, vises personvernadvarselen for eksterne KI-modeller
   * med mindre brukeren har valgt å ikke vise den igjen.
   */
  function openAgentDialog(): void {
    if (ctx.state.selskap === null || !mayCreateKey() || agentDialog.open) return;
    dismissOrgFocusPulse();
    clearStatus(dialogStatus);
    paste.value = '';
    const company = ctx.bokene();
    el('#agent-forstaar-tekst').textContent =
      `Jeg har lest dette og vil slå på nøkler for ${company.name}.`;
    el('#agent-av-tekst').textContent = `Nøkler er slått av for ${company.name}.`;
    if (agentsOn()) openInviteStep();
    else showPane(ctx.mayManage() ? 'samtykke' : 'av-spor');
    agentDialog.showModal();
  }

  function wireAgents(): void {
    paste.setAttribute(
      'aria-label',
      t('Tilkoblingsnøkkel for KI-agent', 'Connection key for AI agent'),
    );
    const mcpEndpoint = `${(API_BASE_URL || window.location.origin).replace(/\/+$/, '')}/api/v1/mcp`;
    const mcpUrlEl = document.querySelector<HTMLElement>('#agent-mcp-url');
    const dialogMcpUrlEl = document.querySelector<HTMLElement>('#agent-dialog-mcp-url');
    if (mcpUrlEl) mcpUrlEl.textContent = mcpEndpoint;
    if (dialogMcpUrlEl) dialogMcpUrlEl.textContent = mcpEndpoint;
    const copyMcp = (targetStatus: HTMLParagraphElement): void => {
      void navigator.clipboard.writeText(mcpEndpoint).then(
        () =>
          setStatus(
            targetStatus,
            t(
              'MCP-lenken er kopiert. Lim den inn i ChatGPT, Claude, Gemini eller Cursor.',
              'MCP link copied. Paste it into ChatGPT, Claude, Gemini, or Cursor.',
            ),
            'ok',
          ),
        () =>
          setStatus(
            targetStatus,
            t(`Kopier manuelt: ${mcpEndpoint}`, `Copy manually: ${mcpEndpoint}`),
          ),
      );
    };
    document.querySelector<HTMLButtonElement>('#agent-mcp-kopier')?.addEventListener('click', () => {
      copyMcp(agentStatus);
    });
    document
      .querySelector<HTMLButtonElement>('#agent-dialog-mcp-kopier')
      ?.addEventListener('click', () => {
        copyMcp(dialogStatus);
      });

    el<HTMLButtonElement>('#agent-vis').addEventListener('click', openAgentDialog);
    el<HTMLButtonElement>('#agent-lukk').addEventListener('click', () => agentDialog.close());
    for (const button of agentDialog.querySelectorAll<HTMLButtonElement>('[data-agent-lukk]')) {
      button.addEventListener('click', () => agentDialog.close());
    }
    const understood = el<HTMLInputElement>('#agent-forstaar');
    const switchOn = el<HTMLButtonElement>('#agent-paa');
    // Nøkkelen skal ikke bli liggende på siden etter at den er levert: tømt,
    // ikke bare skjult, så den ikke står i en fane noen glemmer å lukke. Også
    // når vinduet lukkes med Escape. Samtykke-avkrysningen nullstilles også.
    agentDialog.addEventListener('close', () => {
      paste.value = '';
      agentForm.reset();
      understood.checked = false;
      switchOn.disabled = true;
      clearStatus(dialogStatus);
    });
    // Scrub one-time connection keys before bfcache if the user navigates away
    // while the dialog is still open.
    window.addEventListener('pagehide', () => {
      paste.value = '';
      if (agentDialog.open) agentDialog.close();
    });

    understood.addEventListener('change', () => {
      switchOn.disabled = !understood.checked;
    });
    switchOn.addEventListener('click', () => {
      if (switchOn.disabled || !ctx.mayManage() || ctx.state.selskap === null) return;
      const companyId = ctx.state.selskap.id;
      switchOn.disabled = true;
      clearStatus(dialogStatus);
      void setAgentAccess(companyId, true)
        .then((saved) => {
          ctx.nyttSelskap(saved);
          if (ctx.state.selskap?.id !== companyId) return undefined;
          understood.checked = false;
          // Videre til personvernadvarselen (eller direkte til skjemaet hvis brukeren skjulte den).
          if (agentDialog.open) openInviteStep();
          const targetStatus = agentDialog.open ? dialogStatus : agentStatus;
          return refreshAfterWrite(refreshAgents, targetStatus, 'Nøkler er slått på. Nå kan du lage en.');
        })
        .catch((error: unknown) => {
          switchOn.disabled = !understood.checked;
          if (ctx.state.selskap?.id === companyId) {
            reportInDialog(error, 'Nøkler ble ikke slått på.');
          }
        });
    });

    el<HTMLButtonElement>('#agent-advarsel-fortsett').addEventListener('click', () => {
      clearStatus(dialogStatus);
      prepareForm();
    });
    const skipWarningBtn = el<HTMLButtonElement>('#agent-advarsel-ikke-vis');
    skipWarningBtn.addEventListener('click', () => {
      clearStatus(dialogStatus);
      if (ctx.state.currentUser !== null) {
        ctx.state.currentUser = { ...ctx.state.currentUser, hide_agent_invite_warning: true };
        rememberAgentInviteWarningHidden(ctx.state.currentUser.id);
        patchCachedSessionUser({ hide_agent_invite_warning: true });
      }
      void updateAccountPreferences({ hide_agent_invite_warning: true }).catch(() => {
        // Lokal lagring holder valget i denne nettleseren hvis oppdateringen feiler.
      });
      prepareForm();
    });

    for (const input of agentForm.querySelectorAll<HTMLInputElement>('input[type="radio"]')) {
      input.addEventListener('change', syncModes);
    }

    const submit = el<HTMLButtonElement>('#agent-lag');
    agentForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (submit.disabled || !mayCreateKey() || ctx.state.selskap === null) return;
      const company = ctx.state.selskap;
      const name = String(new FormData(agentForm).get('name') ?? '').trim();
      if (name === '') {
        setStatus(dialogStatus, 'Gi nøkkelen et navn, så du kjenner den igjen i listen.');
        return;
      }
      const chosen = mayWriteWithKey()
        ? scopesFor(checkedMode('write'), checkedMode('post'))
        : scopesFor('no', 'no');
      submit.disabled = true;
      clearStatus(dialogStatus);
      void createAgentKey(company.id, name, chosen.scopes, chosen.approvalScopes)
        .then(async (issued) => {
          if (ctx.state.selskap?.id !== company.id) return;
          // Never write a one-time connection key into a dialog the user
          // already closed while the request was in flight.
          if (agentDialog.open) {
            paste.value = pasteText(company.name, issued.connection_key, window.location.origin);
            showPane('ny');
          }
          await refreshSafely(refreshAgents);
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id === company.id) {
            reportInDialog(error, 'Nøkkelen ble ikke laget.');
          }
        })
        .finally(() => {
          submit.disabled = false;
        });
    });

    el<HTMLButtonElement>('#agent-kopier').addEventListener('click', () => {
      void navigator.clipboard.writeText(paste.value).then(
        () => setStatus(dialogStatus, 'Kopiert. Lim det inn i samtalen med agenten.', 'ok'),
        // Utklippstavlen kan være sperret; å markere teksten virker likevel.
        () => paste.select(),
      );
    });

    const offStep = el('#agent-av-bekreft');
    el<HTMLButtonElement>('#agent-av-vis').addEventListener('click', () => show(offStep, true));
    el<HTMLButtonElement>('#agent-av-avbryt').addEventListener('click', () => show(offStep, false));
    const switchOff = el<HTMLButtonElement>('#agent-av');
    switchOff.addEventListener('click', () => {
      if (switchOff.disabled || !ctx.mayManage() || ctx.state.selskap === null) return;
      const companyId = ctx.state.selskap.id;
      switchOff.disabled = true;
      void setAgentAccess(companyId, false)
        .then((saved) => {
          ctx.nyttSelskap(saved);
          if (ctx.state.selskap?.id !== companyId) return undefined;
          show(offStep, false);
          return refreshAfterWrite(refreshAgents, agentStatus, 'Nøkler er slått av, og alle nøklene er stoppet.');
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id === companyId) {
            reportAgents(error, 'Nøkler ble ikke slått av.');
          }
        })
        .finally(() => {
          switchOff.disabled = false;
        });
    });
  }

  // --- Integrasjoner -----------------------------------------------------------------
  //
  // Eierens ende av regel 15 i docs/agents-and-api.md: lag en nøkkel for en
  // server, se når den sist ble brukt, stopp den. Hemmeligheten står på siden
  // bare til vinduet lukkes.

  const integrasjonStatus = el<HTMLParagraphElement>('#integrasjon-status');
  const integrasjonBody = el<HTMLTableSectionElement>('#integrasjon-nokler');
  const integrasjonDialog = el<HTMLDialogElement>('#integrasjon-dialog');
  const integrasjonDialogStatus = el<HTMLParagraphElement>('#integrasjon-dialog-status');
  const integrasjonForm = el<HTMLFormElement>('#integrasjon-form');
  const hemmelighet = el<HTMLTextAreaElement>('#integrasjon-hemmelighet');

  // Spurt hver gang, av samme grunn som mayManage().
  const mayIntegrate = (): boolean => canInCompany(ctx.state.selskap, 'integration:manage');



  function renderIntegrationKeys(keys: IntegrationKey[]): void {
    integrasjonBody.replaceChildren();
    for (const key of keys) {
      const row = document.createElement('tr');
      const handling = document.createElement('td');
      if (key.state === 'active') {
        const stopp = document.createElement('button');
        stopp.type = 'button';
        stopp.className = 'btn-link';
        stopp.textContent = 'Stopp';
        stopp.addEventListener('click', () => {
          if (stopp.disabled || !mayIntegrate() || ctx.state.selskap === null) return;
          const companyId = ctx.state.selskap.id;
          stopp.disabled = true;
          void stopIntegrationKey(companyId, key.id)
            .then(() => {
              if (ctx.state.selskap?.id !== companyId) return undefined;
              return refreshAfterWrite(
                refreshIntegrations,
                integrasjonStatus,
                `Integrasjonsnøkkelen «${key.name}» er stoppet. Serveren som brukte den, får ` +
                  'ikke sendt flere fakturaer med den.',
              );
            })
            .catch((error: unknown) => {
              stopp.disabled = false;
              if (ctx.state.selskap?.id !== companyId) return;
              setStatus(
                integrasjonStatus,
                error instanceof ApiError ? error.message : 'Nøkkelen ble ikke stoppet.',
              );
            });
        });
        handling.append(stopp);
      }
      const laget = `${isoDate(key.created_at.slice(0, 10))}, ${key.person_name}`;
      const brukt = key.last_used_at === null ? 'Aldri' : isoDate(key.last_used_at.slice(0, 10));
      const nameCell = cell(key.name);
      nameCell.dataset.noTranslate = 'true';
      const addrCell = cell(addressesLabel(key));
      addrCell.dataset.noTranslate = 'true';
      row.append(
        nameCell,
        addrCell,
        cell(laget),
        cell(brukt),
        cell(integrationStateLabel(key)),
        handling,
      );
      integrasjonBody.append(row);
    }
    show(el('#integrasjon-tabell'), keys.length > 0);
    show(el('#integrasjon-tom'), keys.length === 0);
  }

  /** Seksjonen står bare for eiere; for alle andre spørres det ikke engang. */
  async function refreshIntegrations(): Promise<void> {
    const mine = ctx.state.selskap !== null && mayIntegrate();
    ctx.state.integrasjonerTilgjengelig = mine;
    ctx.actions.syncOrgTabs();
    if (!mine || ctx.state.selskap === null) {
      integrationsLoadSeq += 1;
      integrasjonBody.replaceChildren();
      el('#integrasjon-selskap-id').textContent = '';
      show(el('#integrasjon-tabell'), false);
      show(el('#integrasjon-tom'), false);
      return;
    }
    const company = ctx.state.selskap;
    const seq = ++integrationsLoadSeq;
    el('#integrasjon-selskap-id').textContent = String(company.id);
    const keys = await listIntegrationKeys(company.id);
    if (seq !== integrationsLoadSeq || ctx.state.selskap?.id !== company.id) return;
    renderIntegrationKeys(keys);
  }

  function showIntegrationPane(pane: 'skjema' | 'ny'): void {
    show(integrasjonForm, pane === 'skjema');
    show(el('#integrasjon-ny'), pane === 'ny');
  }

  function wireIntegrations(): void {
    hemmelighet.setAttribute('aria-label', t('Integrasjonsnøkkel', 'Integration key'));
    el<HTMLButtonElement>('#integrasjon-vis').addEventListener('click', () => {
      if (!mayIntegrate() || ctx.state.selskap === null || integrasjonDialog.open) return;
      clearStatus(integrasjonDialogStatus);
      hemmelighet.value = '';
      integrasjonForm.reset();
      showIntegrationPane('skjema');
      integrasjonDialog.showModal();
    });
    el<HTMLButtonElement>('#integrasjon-lukk').addEventListener('click', () =>
      integrasjonDialog.close(),
    );
    for (const button of integrasjonDialog.querySelectorAll<HTMLButtonElement>(
      '[data-integrasjon-lukk]',
    )) {
      button.addEventListener('click', () => integrasjonDialog.close());
    }
    // Tømt, ikke bare skjult, også når vinduet lukkes med Escape: en
    // hemmelighet som sender fakturaer skal ikke bli liggende i en fane.
    integrasjonDialog.addEventListener('close', () => {
      hemmelighet.value = '';
      el('#integrasjon-ny-selskap-id').textContent = '';
      integrasjonForm.reset();
      clearStatus(integrasjonDialogStatus);
    });
    // Scrub one-time integration secrets before bfcache if the user navigates
    // away while the dialog is still open.
    window.addEventListener('pagehide', () => {
      hemmelighet.value = '';
      if (integrasjonDialog.open) integrasjonDialog.close();
    });

    const submit = el<HTMLButtonElement>('#integrasjon-lag');
    integrasjonForm.addEventListener('submit', (event) => {
      event.preventDefault();
      if (submit.disabled || !mayIntegrate() || ctx.state.selskap === null) return;
      const companyId = ctx.state.selskap.id;
      const data = new FormData(integrasjonForm);
      const name = String(data.get('name') ?? '').trim();
      const addresses = parseAddresses(String(data.get('allowed_ips') ?? ''));
      if (name === '') {
        setStatus(integrasjonDialogStatus, 'Gi nøkkelen et navn, så du kjenner den igjen i listen.');
        return;
      }
      if (addresses.length === 0) {
        setStatus(
          integrasjonDialogStatus,
          'Skriv minst en IP-adresse serveren kaller Myntos fra. Uten den virker nøkkelen ikke.',
        );
        return;
      }
      submit.disabled = true;
      clearStatus(integrasjonDialogStatus);
      void createIntegrationKey(companyId, name, addresses)
        .then(async (issued) => {
          if (ctx.state.selskap?.id !== companyId) return;
          // Never write a one-time server secret into a closed dialog.
          if (integrasjonDialog.open) {
            hemmelighet.value = issued.secret;
            el('#integrasjon-ny-selskap-id').textContent = String(issued.company_id);
            showIntegrationPane('ny');
          }
          await refreshSafely(refreshIntegrations);
        })
        .catch((error: unknown) => {
          if (ctx.state.selskap?.id === companyId) {
            setStatus(
              integrasjonDialogStatus,
              error instanceof ApiError ? error.message : 'Nøkkelen ble ikke laget.',
            );
          }
        })
        .finally(() => {
          submit.disabled = false;
        });
    });

    el<HTMLButtonElement>('#integrasjon-kopier').addEventListener('click', () => {
      void navigator.clipboard.writeText(hemmelighet.value).then(
        () =>
          setStatus(
            integrasjonDialogStatus,
            'Kopiert. Lim den inn i innstillingene til serveren, og ingen andre steder.',
            'ok',
          ),
        // Utklippstavlen kan være sperret; å markere teksten virker likevel.
        () => hemmelighet.select(),
      );
    });
  }
  function reportIntegrations(error: unknown, fallback: string): void {
    setStatus(integrasjonStatus, error instanceof ApiError ? error.message : fallback);
  }

  return {
    refreshAgents,
    reportAgents,
    wireAgents,
    refreshIntegrations,
    reportIntegrations,
    wireIntegrations,
  };
}
