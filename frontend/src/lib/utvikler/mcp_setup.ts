/**
 * Interactive Remote MCP setup controller for `/utvikler/#ekstern-mcp`.
 *
 * Compacted by default when visiting `/utvikler/` without a hash, and expanded
 * automatically when arriving via a direct `/utvikler/#ekstern-mcp` link.
 * Supports automatic OAuth 2.1 setup and inline manual Bearer key generation
 * (`createAgentKey` + `exchangeAgentToken`) with prefilled JSON copy.
 */

import {
  isAgentInviteWarningHidden,
  rememberAgentInviteWarningHidden,
} from '../agentkeys';
import {
  API_BASE_URL,
  ApiError,
  createAgentKey,
  exchangeAgentToken,
  setAgentAccess,
  updateAccountPreferences,
  type AgentScope,
  type Company,
  type User,
} from '../api';
import { createRequestSequence } from '../async_guards';
import { buildMcpClientConfigSnippet } from '../byraa';
import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { canInCompany, redirectToLogin, setActiveCompany } from '../session';

export interface McpSetupController {
  setContext(company: Company, user: User): void;
  setEndpoint(endpointUrl: string): void;
  syncFromHash(): void;
}

type AccessChoice = 'read' | 'write_ask' | 'write_self';

function scopesForMcpChoice(choice: AccessChoice): {
  scopes: AgentScope[];
  approvalScopes: AgentScope[];
} {
  if (choice === 'write_self') return { scopes: ['read', 'write'], approvalScopes: [] };
  if (choice === 'write_ask') return { scopes: ['read'], approvalScopes: ['write'] };
  return { scopes: ['read'], approvalScopes: [] };
}

export function setupMcpCard(): McpSetupController {
  const statusBadge = el<HTMLElement>('#mcp-status-badge');
  const collapsedBar = el<HTMLElement>('#mcp-collapsed');
  const collapsedUrlEl = el<HTMLElement>('#mcp-collapsed-url');
  const collapsedCopyBtn = el<HTMLButtonElement>('#mcp-collapsed-copy');
  const expandBtn = el<HTMLButtonElement>('#mcp-expand-btn');
  const collapseBtn = el<HTMLButtonElement>('#mcp-collapse-btn');
  const bodyEl = el<HTMLElement>('#mcp-body');

  const endpointUrlEl = el<HTMLElement>('#mcp-endpoint-url');
  const copyUrlBtn = el<HTMLButtonElement>('#copy-mcp-url');
  const oauthSnippetCodeEl = el<HTMLElement>('#mcp-oauth-snippet-code');
  const copyOAuthSnippetBtn = el<HTMLButtonElement>('#copy-mcp-oauth-snippet');

  const bearerSnippetCodeEl = el<HTMLElement>('#mcp-snippet-code');
  const bearerSnippetLabel = el<HTMLElement>('#mcp-bearer-snippet-label');
  const copyBearerSnippetBtn = el<HTMLButtonElement>('#copy-mcp-snippet');
  const copyTokenOnlyBtn = el<HTMLButtonElement>('#copy-mcp-token-only');
  const mcpStatus = el<HTMLParagraphElement>('#mcp-status');

  const apiOffNotice = el<HTMLElement>('#mcp-api-off-notice');
  const apiOffNonAdmin = el<HTMLElement>('#mcp-api-off-nonadmin');
  const apiOffAdmin = el<HTMLElement>('#mcp-api-off-admin');
  const inlineEnableWrap = el<HTMLElement>('#mcp-inline-enable');
  const enableConfirm = el<HTMLInputElement>('#mcp-enable-confirm');
  const enableBtn = el<HTMLButtonElement>('#mcp-enable-btn');

  const keygenForm = el<HTMLFormElement>('#mcp-keygen-form');
  const keyNameInput = el<HTMLInputElement>('#mcp-key-name');
  const keyAccessSelect = el<HTMLSelectElement>('#mcp-key-access');
  const keygenRoleNote = el<HTMLElement>('#mcp-keygen-role-note');
  const generateBtn = el<HTMLButtonElement>('#mcp-generate-btn');
  const refreshBtn = el<HTMLButtonElement>('#mcp-refresh-btn');
  const clearBtn = el<HTMLButtonElement>('#mcp-clear-btn');
  const liveMeta = el<HTMLElement>('#mcp-live-meta');
  const liveBadge = el<HTMLElement>('#mcp-live-badge');

  const warningDialog = el<HTMLDialogElement>('#mcp-warning-dialog');
  const warningCloseBtn = el<HTMLButtonElement>('#mcp-warning-close');
  const warningContinueBtn = el<HTMLButtonElement>('#mcp-warning-continue');
  const warningSkipBtn = el<HTMLButtonElement>('#mcp-warning-skip');

  const tabs = [...document.querySelectorAll<HTMLButtonElement>('[data-mcp-tab]')];
  const panelOAuth = el<HTMLElement>('#mcp-panel-oauth');
  const panelBearer = el<HTMLElement>('#mcp-panel-bearer');

  const effectiveApiBase = (API_BASE_URL || window.location.origin).replace(/\/+$/, '');
  let mcpEndpointFullUrl = `${effectiveApiBase}/api/v1/mcp`;
  let activeCompany: Company | null = null;
  let activeUser: User | null = null;
  let expanded = window.location.hash === '#ekstern-mcp';

  // Kept strictly in page memory, never persisted to storage.
  let liveAccessToken: string | null = null;
  let liveRefreshToken: string | null = null;
  let liveKeyName = '';
  let tokenBusy = false;
  let enablingAccess = false;
  const tokenSeq = createRequestSequence();

  function syncExpanded(): void {
    show(collapsedBar, !expanded);
    show(bodyEl, expanded);
    show(collapseBtn, expanded);
    expandBtn.setAttribute('aria-expanded', String(expanded));
  }

  expandBtn.addEventListener('click', () => {
    expanded = true;
    syncExpanded();
    copyUrlBtn.focus();
  });

  collapseBtn.addEventListener('click', () => {
    expanded = false;
    syncExpanded();
    expandBtn.focus();
  });

  function selectTab(target: 'oauth' | 'bearer', focusTab = false): void {
    for (const tab of tabs) {
      const selected = tab.dataset.mcpTab === target;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && focusTab) tab.focus();
    }
    show(panelOAuth, target === 'oauth');
    show(panelBearer, target === 'bearer');
  }

  for (const tab of tabs) {
    tab.tabIndex = tab.getAttribute('aria-selected') === 'true' ? 0 : -1;
    tab.addEventListener('click', () => {
      selectTab(tab.dataset.mcpTab === 'bearer' ? 'bearer' : 'oauth');
    });
    tab.addEventListener('keydown', (event) => {
      const index = tabs.indexOf(tab);
      if (index === -1) return;
      let nextIndex: number | null = null;
      if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
      else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === 'Home') nextIndex = 0;
      else if (event.key === 'End') nextIndex = tabs.length - 1;
      if (nextIndex === null) return;
      event.preventDefault();
      const targetTab = tabs[nextIndex]?.dataset.mcpTab === 'bearer' ? 'bearer' : 'oauth';
      selectTab(targetTab, true);
    });
  }

  function paintSnippets(): void {
    collapsedUrlEl.textContent = mcpEndpointFullUrl;
    endpointUrlEl.textContent = mcpEndpointFullUrl;
    oauthSnippetCodeEl.textContent = buildMcpClientConfigSnippet(mcpEndpointFullUrl, {
      authMode: 'oauth',
    });
    bearerSnippetCodeEl.textContent = buildMcpClientConfigSnippet(mcpEndpointFullUrl, {
      authMode: 'bearer',
      accessToken: liveAccessToken,
    });

    const hasLive = liveAccessToken !== null;
    show(liveMeta, hasLive);
    show(copyTokenOnlyBtn, hasLive);
    show(refreshBtn, liveRefreshToken !== null);
    show(clearBtn, hasLive);

    if (hasLive) {
      bearerSnippetLabel.textContent = t(
        `Klart MCP-oppsett for «${liveKeyName}» (nøkkel fylt inn)`,
        `Ready MCP config for "${liveKeyName}" (key prefilled)`,
      );
      copyBearerSnippetBtn.textContent = t('Kopier oppsett med nøkkel', 'Copy config with key');
      copyBearerSnippetBtn.classList.remove('btn-ghost');
      copyBearerSnippetBtn.classList.add('btn-primary');
    } else {
      bearerSnippetLabel.textContent = t(
        'JSON-oppsett (Bearer-nøkkel)',
        'JSON setup (Bearer token)',
      );
      copyBearerSnippetBtn.textContent = t('Kopier MCP-oppsett', 'Copy MCP config');
      copyBearerSnippetBtn.classList.remove('btn-primary');
      copyBearerSnippetBtn.classList.add('btn-ghost');
    }
  }

  function syncAccessControls(): void {
    const company = activeCompany;
    const apiEnabled = company?.agent_access_enabled === true;
    const mayManage = canInCompany(company, 'organization:manage');
    const mayCreate = canInCompany(company, 'agent_key:create');
    const mayWrite =
      canInCompany(company, 'ledger:write') ||
      canInCompany(company, 'time:self:write') ||
      canInCompany(company, 'employee:self:write');

    if (company !== null) {
      statusBadge.textContent = apiEnabled
        ? 'OAuth 2.1 · MCP'
        : t('Av (slått av for selskapet)', 'Off (disabled for company)');
      statusBadge.dataset.tone = apiEnabled ? 'on' : 'off';
    }

    const showOff = company !== null && !apiEnabled;
    show(apiOffNotice, showOff);
    show(apiOffNonAdmin, showOff && !mayManage);
    show(apiOffAdmin, showOff && mayManage);
    show(inlineEnableWrap, showOff && mayManage);
    if (!showOff) {
      enableConfirm.checked = false;
      enableBtn.disabled = true;
    } else {
      enableBtn.disabled = enablingAccess || !enableConfirm.checked;
    }

    for (const option of keyAccessSelect.options) {
      if (option.value === 'write_ask' || option.value === 'write_self') {
        option.disabled = !mayWrite;
      }
    }
    if (!mayWrite && keyAccessSelect.value !== 'read') {
      keyAccessSelect.value = 'read';
    }

    show(keygenRoleNote, company !== null && !mayCreate);
    generateBtn.disabled = tokenBusy || company === null || !apiEnabled || !mayCreate;
    refreshBtn.disabled = tokenBusy || liveRefreshToken === null;
  }

  enableConfirm.addEventListener('change', () => {
    enableBtn.disabled = enablingAccess || !enableConfirm.checked;
  });

  enableBtn.addEventListener('click', () => {
    if (enablingAccess || activeCompany === null || !enableConfirm.checked) return;
    enablingAccess = true;
    setStatus(mcpStatus, '');
    enableBtn.disabled = true;
    enableBtn.textContent = t('Slår på …', 'Enabling …');
    void setAgentAccess(activeCompany.id, true)
      .then((saved) => {
        activeCompany = saved;
        setActiveCompany(saved);
        enablingAccess = false;
        enableBtn.textContent = t('Slå på API- og MCP-tilgang', 'Enable API and MCP access');
        syncAccessControls();
        setStatus(
          mcpStatus,
          t(
            'API- og MCP-tilgang er slått på for selskapet.',
            'API and MCP access is now enabled for this company.',
          ),
          'ok',
        );
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.isUnauthenticated) {
          redirectToLogin();
          return;
        }
        enablingAccess = false;
        enableBtn.textContent = t('Slå på API- og MCP-tilgang', 'Enable API and MCP access');
        enableBtn.disabled = !enableConfirm.checked;
        setStatus(
          mcpStatus,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke slå på API- og MCP-tilgang.', 'Could not enable API and MCP access.'),
          'error',
        );
      });
  });

  async function runGenerateKey(): Promise<void> {
    if (tokenBusy || activeCompany === null) return;
    tokenBusy = true;
    const ticket = tokenSeq.next();
    setStatus(mcpStatus, '');
    const name = keyNameInput.value.trim() || 'MCP-klient';
    const choice = (keyAccessSelect.value as AccessChoice) || 'read';
    const { scopes, approvalScopes } = scopesForMcpChoice(choice);

    generateBtn.disabled = true;
    refreshBtn.disabled = true;
    generateBtn.textContent = t('Lager nøkkel …', 'Generating key …');
    try {
      const issued = await createAgentKey(activeCompany.id, name, scopes, approvalScopes);
      if (!tokenSeq.isCurrent(ticket)) return;
      const pair = await exchangeAgentToken({
        grant_type: 'connection_key',
        connection_key: issued.connection_key,
      });
      if (!tokenSeq.isCurrent(ticket)) return;
      liveAccessToken = pair.access_token;
      liveRefreshToken = pair.refresh_token;
      liveKeyName = issued.key.name;
      const mins = Math.max(1, Math.round(pair.expires_in / 60));
      liveBadge.textContent = t(
        `Nøkkel fylt inn · gyldig i ${mins} min`,
        `Key prefilled · valid for ${mins} min`,
      );
      paintSnippets();
      setStatus(
        mcpStatus,
        t(
          `Nøkkelen «${issued.key.name}» er laget og fylt inn i MCP-oppsettet. Trykk «Kopier oppsett med nøkkel».`,
          `Key "${issued.key.name}" was generated and prefilled into the MCP config. Click "Copy config with key".`,
        ),
        'ok',
      );
    } catch (error: unknown) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      if (!tokenSeq.isCurrent(ticket)) return;
      setStatus(
        mcpStatus,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke generere MCP-nøkkel nå.', 'Could not generate an MCP key right now.'),
        'error',
      );
    } finally {
      tokenBusy = false;
      generateBtn.textContent = t('Lag nøkkel og fyll inn', 'Generate key and prefill');
      syncAccessControls();
    }
  }

  keygenForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (tokenBusy || activeCompany === null) return;
    if (isAgentInviteWarningHidden(activeUser)) {
      void runGenerateKey();
    } else {
      warningDialog.showModal();
    }
  });

  warningCloseBtn.addEventListener('click', () => warningDialog.close());
  for (const btn of warningDialog.querySelectorAll<HTMLButtonElement>('[data-mcp-warning-close]')) {
    btn.addEventListener('click', () => warningDialog.close());
  }

  warningContinueBtn.addEventListener('click', () => {
    if (tokenBusy) return;
    warningDialog.close();
    void runGenerateKey();
  });

  warningSkipBtn.addEventListener('click', () => {
    if (tokenBusy) return;
    if (activeUser !== null) {
      activeUser = { ...activeUser, hide_agent_invite_warning: true };
      rememberAgentInviteWarningHidden(activeUser.id);
    }
    void updateAccountPreferences({ hide_agent_invite_warning: true }).catch(() => undefined);
    warningDialog.close();
    void runGenerateKey();
  });

  refreshBtn.addEventListener('click', async () => {
    if (tokenBusy || liveRefreshToken === null) return;
    tokenBusy = true;
    const ticket = tokenSeq.next();
    const refreshToken = liveRefreshToken;
    setStatus(mcpStatus, '');
    refreshBtn.disabled = true;
    generateBtn.disabled = true;
    refreshBtn.textContent = t('Fornyer …', 'Refreshing …');
    try {
      const pair = await exchangeAgentToken({
        grant_type: 'refresh_token',
        refresh_token: refreshToken,
      });
      if (!tokenSeq.isCurrent(ticket)) return;
      liveAccessToken = pair.access_token;
      liveRefreshToken = pair.refresh_token;
      const mins = Math.max(1, Math.round(pair.expires_in / 60));
      liveBadge.textContent = t(
        `Nøkkel fornyet · gyldig i ${mins} min`,
        `Key refreshed · valid for ${mins} min`,
      );
      paintSnippets();
      setStatus(
        mcpStatus,
        t(
          'Tilgangsnøkkelen er fornyet og oppdatert i oppsettet.',
          'Access token refreshed and updated in the config.',
        ),
        'ok',
      );
    } catch (error: unknown) {
      if (error instanceof ApiError && error.isUnauthenticated) {
        redirectToLogin();
        return;
      }
      if (!tokenSeq.isCurrent(ticket)) return;
      liveAccessToken = null;
      liveRefreshToken = null;
      paintSnippets();
      setStatus(
        mcpStatus,
        error instanceof ApiError
          ? error.message
          : t(
              'Kunne ikke fornye nøkkelen. Lag en ny nøkkel.',
              'Could not refresh the token. Generate a new key.',
            ),
        'error',
      );
    } finally {
      tokenBusy = false;
      refreshBtn.textContent = t('Forny (+15 min)', 'Refresh (+15 min)');
      syncAccessControls();
    }
  });

  function clearSecrets(): void {
    tokenSeq.invalidate();
    liveAccessToken = null;
    liveRefreshToken = null;
    liveKeyName = '';
    paintSnippets();
  }

  clearBtn.addEventListener('click', () => {
    clearSecrets();
    setStatus(
      mcpStatus,
      t(
        'Nøkkelen er fjernet fra skjermen. Du kan stoppe nøkkelen helt under Tilgang.',
        'The key has been cleared from the screen. You can revoke it permanently under Access.',
      ),
      'ok',
    );
  });

  window.addEventListener('pagehide', clearSecrets);

  async function copyMcpEndpointUrl(): Promise<void> {
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(mcpEndpointFullUrl);
      setStatus(
        mcpStatus,
        t(
          'MCP-lenken er kopiert. Lim den inn i ChatGPT, Claude, Gemini eller Cursor.',
          'MCP link copied. Paste it into ChatGPT, Claude, Gemini, or Cursor.',
        ),
        'ok',
      );
    } catch {
      setStatus(
        mcpStatus,
        t(`Kopier manuelt: ${mcpEndpointFullUrl}`, `Copy manually: ${mcpEndpointFullUrl}`),
        'ok',
      );
    }
  }

  copyUrlBtn.addEventListener('click', () => {
    void copyMcpEndpointUrl();
  });
  collapsedCopyBtn.addEventListener('click', () => {
    void copyMcpEndpointUrl();
  });

  copyOAuthSnippetBtn.addEventListener('click', async () => {
    const snippet = buildMcpClientConfigSnippet(mcpEndpointFullUrl, { authMode: 'oauth' });
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(snippet);
      setStatus(
        mcpStatus,
        t(
          'MCP-oppsett (OAuth 2.1) er kopiert til utklippstavlen.',
          'MCP configuration (OAuth 2.1) copied to clipboard.',
        ),
        'ok',
      );
    } catch {
      setStatus(
        mcpStatus,
        t(
          'Kopier JSON-oppsettet fra kodefeltet over.',
          'Copy the JSON configuration from the code block above.',
        ),
        'ok',
      );
    }
  });

  copyBearerSnippetBtn.addEventListener('click', async () => {
    const snippet = buildMcpClientConfigSnippet(mcpEndpointFullUrl, {
      authMode: 'bearer',
      accessToken: liveAccessToken,
    });
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(snippet);
      setStatus(
        mcpStatus,
        liveAccessToken !== null
          ? t(
              'MCP-oppsett med ferdig utfylt nøkkel er kopiert til utklippstavlen.',
              'MCP configuration with prefilled key copied to clipboard.',
            )
          : t(
              'MCP-konfigurasjon er kopiert til utklippstavlen.',
              'MCP configuration copied to clipboard.',
            ),
        'ok',
      );
    } catch {
      setStatus(
        mcpStatus,
        t(
          'Kopier JSON-oppsettet fra kodefeltet over.',
          'Copy the JSON configuration from the code block above.',
        ),
        'ok',
      );
    }
  });

  copyTokenOnlyBtn.addEventListener('click', async () => {
    if (liveAccessToken === null) return;
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(liveAccessToken);
      setStatus(
        mcpStatus,
        t(
          'Tilgangsnøkkelen (myntos_at_…) er kopiert til utklippstavlen.',
          'Access token (myntos_at_…) copied to clipboard.',
        ),
        'ok',
      );
    } catch {
      setStatus(
        mcpStatus,
        t(
          'Kopier nøkkelen fra JSON-oppsettet til høyre.',
          'Copy the key from the JSON configuration on the right.',
        ),
        'ok',
      );
    }
  });

  syncExpanded();
  paintSnippets();

  return {
    setContext(company: Company, user: User): void {
      if (activeCompany !== null && activeCompany.id !== company.id) {
        clearSecrets();
      }
      activeCompany = company;
      activeUser = user;
      syncAccessControls();
    },
    setEndpoint(endpointUrl: string): void {
      mcpEndpointFullUrl = endpointUrl;
      paintSnippets();
    },
    syncFromHash(): void {
      if (window.location.hash === '#ekstern-mcp') {
        expanded = true;
        syncExpanded();
      }
    },
  };
}
