/**
 * Full-width collapsible OAuth 2.1 + PKCE clients and Developer Sandbox cards
 * for `/utvikler/`.
 *
 * Compacted by default when visiting `/utvikler/` without a hash, and opened
 * automatically when arriving via `/utvikler/#oauth-klienter` or
 * `/utvikler/#sandkasse`.
 */

import { API_BASE_URL, ApiError } from '../api';
import {
  createOAuthClient,
  createSandbox,
  deleteOAuthClient,
  deleteSandbox,
  getOAuthMetadata,
  listOAuthClients,
  listSandboxes,
  resetSandbox,
  type OAuthClient,
  type SandboxCompany,
} from '../api_byraa_dev';
import { isValidOAuthRedirectUri, parseRedirectUriLines } from '../byraa';
import { loadCompanies } from '../company';
import { el, setStatus, show } from '../dom';
import { isoDate, orgnummer } from '../format';
import { t } from '../i18n';
import { setActiveCompany } from '../session';

export interface DeveloperPlatformCallbacks {
  onMcpEndpointResolved?: (endpointUrl: string) => void;
}

export interface DeveloperPlatformController {
  load(): Promise<void>;
  syncFromHash(): void;
}

export function setupDeveloperPlatformCards(
  callbacks: DeveloperPlatformCallbacks = {},
): DeveloperPlatformController {
  const oauthCollapsed = el<HTMLElement>('#oauth-collapsed');
  const oauthCollapsedSummary = el<HTMLElement>('#oauth-collapsed-summary');
  const oauthExpandBtn = el<HTMLButtonElement>('#oauth-expand-btn');
  const oauthCollapseBtn = el<HTMLButtonElement>('#oauth-collapse-btn');
  const oauthBody = el<HTMLElement>('#oauth-body');
  const oauthMetadataUrlEl = el<HTMLElement>('#oauth-metadata-url');
  const copyOAuthMetaBtn = el<HTMLButtonElement>('#copy-oauth-metadata');
  const copyOAuthMetaCollapsedBtn = el<HTMLButtonElement>('#copy-oauth-metadata-collapsed');
  const oauthStatus = el<HTMLParagraphElement>('#oauth-clients-status');
  const oauthForm = el<HTMLFormElement>('#oauth-client-form');
  const oauthNameInput = el<HTMLInputElement>('#oauth-client-name');
  const oauthUrisInput = el<HTMLTextAreaElement>('#oauth-client-uris');
  const oauthCreateBtn = el<HTMLButtonElement>('#oauth-client-create-btn');
  const oauthEmpty = el<HTMLParagraphElement>('#oauth-clients-empty');
  const oauthList = el<HTMLUListElement>('#oauth-clients-list');

  const sandboxCollapsed = el<HTMLElement>('#sandbox-collapsed');
  const sandboxCollapsedSummary = el<HTMLElement>('#sandbox-collapsed-summary');
  const sandboxExpandBtn = el<HTMLButtonElement>('#sandbox-expand-btn');
  const sandboxCollapseBtn = el<HTMLButtonElement>('#sandbox-collapse-btn');
  const sandboxBody = el<HTMLElement>('#sandbox-body');
  const sandboxStatus = el<HTMLParagraphElement>('#sandbox-status');
  const sandboxForm = el<HTMLFormElement>('#sandbox-form');
  const sandboxNameInput = el<HTMLInputElement>('#sandbox-name');
  const sandboxCreateBtn = el<HTMLButtonElement>('#sandbox-create-btn');
  const sandboxEmpty = el<HTMLParagraphElement>('#sandbox-empty');
  const sandboxList = el<HTMLUListElement>('#sandbox-list');

  const effectiveApiBase = (API_BASE_URL || window.location.origin).replace(/\/+$/, '');
  let oauthMetadataFullUrl = `${effectiveApiBase}/.well-known/oauth-authorization-server`;
  let oauthExpanded = window.location.hash === '#oauth-klienter';
  let sandboxExpanded = window.location.hash === '#sandkasse';

  function syncOAuthExpanded(): void {
    show(oauthCollapsed, !oauthExpanded);
    show(oauthBody, oauthExpanded);
    show(oauthCollapseBtn, oauthExpanded);
    oauthExpandBtn.setAttribute('aria-expanded', String(oauthExpanded));
  }

  function syncSandboxExpanded(): void {
    show(sandboxCollapsed, !sandboxExpanded);
    show(sandboxBody, sandboxExpanded);
    show(sandboxCollapseBtn, sandboxExpanded);
    sandboxExpandBtn.setAttribute('aria-expanded', String(sandboxExpanded));
  }

  oauthExpandBtn.addEventListener('click', () => {
    oauthExpanded = true;
    syncOAuthExpanded();
    oauthNameInput.focus();
  });

  oauthCollapseBtn.addEventListener('click', () => {
    oauthExpanded = false;
    syncOAuthExpanded();
    oauthExpandBtn.focus();
  });

  sandboxExpandBtn.addEventListener('click', () => {
    sandboxExpanded = true;
    syncSandboxExpanded();
    sandboxNameInput.focus();
  });

  sandboxCollapseBtn.addEventListener('click', () => {
    sandboxExpanded = false;
    syncSandboxExpanded();
    sandboxExpandBtn.focus();
  });

  function paintOAuthClients(clients: OAuthClient[]): void {
    show(oauthEmpty, clients.length === 0);
    oauthCollapsedSummary.textContent =
      clients.length === 0
        ? t(
            'Du har ikke registrert noen manuelle OAuth 2.1-klienter ennå. ChatGPT, Claude, Gemini og Cursor kobles til automatisk.',
            'You have not registered any manual OAuth 2.1 clients yet. ChatGPT, Claude, Gemini, and Cursor connect automatically.',
          )
        : clients.length === 1
          ? t(
              'Du har 1 registrert OAuth 2.1-klient på kontoen din.',
              'You have 1 registered OAuth 2.1 client on your account.',
            )
          : t(
              `Du har ${clients.length} registrerte OAuth 2.1-klienter på kontoen din.`,
              `You have ${clients.length} registered OAuth 2.1 clients on your account.`,
            );
    oauthList.replaceChildren(
      ...clients.map((client) => {
        const li = document.createElement('li');
        const main = document.createElement('div');
        main.className = 'res-main';
        const title = document.createElement('strong');
        title.textContent = client.name;
        const meta = document.createElement('span');
        meta.className = 'res-meta';
        meta.textContent = `client_id: ${client.client_id} · redirect_uri: ${client.redirect_uris.join(', ')} · Opprettet ${isoDate(client.created_at)}`;
        main.append(title, meta);

        const actions = document.createElement('div');
        actions.className = 'res-actions';

        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'btn btn-ghost btn-small';
        copyBtn.textContent = 'Kopier client_id';
        copyBtn.addEventListener('click', async () => {
          try {
            await navigator.clipboard.writeText(client.client_id);
            setStatus(oauthStatus, `Kopierte ${client.client_id}.`, 'ok');
          } catch {
            setStatus(oauthStatus, `Klient-ID: ${client.client_id}`, 'ok');
          }
        });

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small btn-danger';
        delBtn.textContent = 'Tilbakekall';
        delBtn.addEventListener('click', () => {
          if (
            !window.confirm(
              t(
                `Tilbakekalle OAuth-klienten «${client.name}»? Nye godkjenninger og ventende autorisasjonskoder slutter å virke umiddelbart. Eventuelle allerede utstedte tilgangsnøkler må trekkes tilbake under Tilgang på /organisasjon/#tilgang.`,
                `Revoke the OAuth client "${client.name}"? New authorisations and pending authorisation codes will stop working immediately. Any already issued access tokens must be revoked under Access at /organisasjon/#tilgang.`,
              ),
            )
          ) {
            return;
          }
          delBtn.disabled = true;
          void deleteOAuthClient(client.client_id)
            .then(() => listOAuthClients())
            .then((fresh) => {
              paintOAuthClients(fresh);
              setStatus(oauthStatus, `OAuth-klienten «${client.name}» er tilbakekalt.`, 'ok');
            })
            .catch((error: unknown) => {
              setStatus(
                oauthStatus,
                error instanceof ApiError ? error.message : 'Kunne ikke tilbakekalle klienten.',
                'error',
              );
              delBtn.disabled = false;
            });
        });

        actions.append(copyBtn, delBtn);
        li.append(main, actions);
        return li;
      }),
    );
  }

  function paintSandboxes(sandboxes: SandboxCompany[]): void {
    show(sandboxEmpty, sandboxes.length === 0);
    sandboxCollapsedSummary.textContent =
      sandboxes.length === 0
        ? t(
            'Du har ingen aktive sandkasseselskaper ennå. Opprett et isolert testselskap med demodata på ett klikk.',
            'You have no active sandbox companies yet. Create an isolated test company with demo data in one click.',
          )
        : sandboxes.length === 1
          ? t(
              'Du har 1 aktivt sandkasseselskap klart for API- og MCP-testing.',
              'You have 1 active sandbox company ready for API and MCP testing.',
            )
          : t(
              `Du har ${sandboxes.length} aktive sandkasseselskaper klare for API- og MCP-testing.`,
              `You have ${sandboxes.length} active sandbox companies ready for API and MCP testing.`,
            );
    sandboxList.replaceChildren(
      ...sandboxes.map((sb) => {
        const li = document.createElement('li');
        const main = document.createElement('div');
        main.className = 'res-main';
        const title = document.createElement('strong');
        title.textContent = `${sb.name} (org.nr. ${orgnummer(sb.orgnr)})`;
        const meta = document.createElement('span');
        meta.className = 'res-meta';
        const resetNote = sb.last_reset_at ? ` · Sist nullstilt ${isoDate(sb.last_reset_at)}` : '';
        meta.textContent = `Selskap #${sb.company_id} · Mal: ${sb.template} · API-tilgang på · Opprettet ${isoDate(sb.created_at)}${resetNote}`;
        main.append(title, meta);

        const actions = document.createElement('div');
        actions.className = 'res-actions';

        const openBtn = document.createElement('button');
        openBtn.type = 'button';
        openBtn.className = 'btn btn-ghost btn-small';
        openBtn.textContent = 'Åpne i Myntos';
        openBtn.addEventListener('click', async () => {
          openBtn.disabled = true;
          try {
            const fresh = await loadCompanies(true);
            const match = fresh.find((c) => c.id === sb.company_id);
            if (match !== undefined) {
              setActiveCompany(match);
              window.location.href = '/';
              return;
            }
          } catch (error: unknown) {
            setStatus(
              sandboxStatus,
              error instanceof ApiError
                ? error.message
                : t('Kunne ikke åpne sandkassen.', 'Could not open the sandbox.'),
              'error',
            );
          } finally {
            openBtn.disabled = false;
          }
        });

        const resetBtn = document.createElement('button');
        resetBtn.type = 'button';
        resetBtn.className = 'btn btn-ghost btn-small';
        resetBtn.textContent = 'Nullstill demodata';
        resetBtn.addEventListener('click', () => {
          if (
            !window.confirm(
              t(
                `Nullstille sandkassen «${sb.name}» tilbake til standard demodata? Eventuelle endringer du har gjort i sandkassen blir slettet.`,
                `Reset sandbox "${sb.name}" back to default demo data? Any changes you have made in the sandbox will be deleted.`,
              ),
            )
          ) {
            return;
          }
          resetBtn.disabled = true;
          resetBtn.textContent = 'Nullstiller …';
          void resetSandbox(sb.company_id)
            .then(() => listSandboxes())
            .then((fresh) => {
              paintSandboxes(fresh);
              setStatus(
                sandboxStatus,
                `Sandkassen «${sb.name}» er nullstilt til rene demodata.`,
                'ok',
              );
            })
            .catch((error: unknown) => {
              setStatus(
                sandboxStatus,
                error instanceof ApiError ? error.message : 'Kunne ikke nullstille sandkassen.',
                'error',
              );
              resetBtn.disabled = false;
              resetBtn.textContent = 'Nullstill demodata';
            });
        });

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-ghost btn-small btn-danger';
        delBtn.textContent = 'Slett';
        delBtn.addEventListener('click', () => {
          if (
            !window.confirm(
              t(
                `Vil du slette sandkasseselskapet «${sb.name}» og alle demodata permanent? Dette kan ikke angres.`,
                `Permanently delete sandbox company "${sb.name}" and all demo data? This cannot be undone.`,
              ),
            )
          ) {
            return;
          }
          delBtn.disabled = true;
          void deleteSandbox(sb.company_id)
            .then(async () => {
              const fresh = await listSandboxes();
              paintSandboxes(fresh);
              setStatus(sandboxStatus, `Sandkassen «${sb.name}» er slettet.`, 'ok');
            })
            .catch((error: unknown) => {
              setStatus(
                sandboxStatus,
                error instanceof ApiError ? error.message : 'Kunne ikke slette sandkassen.',
                'error',
              );
              delBtn.disabled = false;
            });
        });

        actions.append(openBtn, resetBtn, delBtn);
        li.append(main, actions);
        return li;
      }),
    );
  }

  async function copyOAuthMetadata(): Promise<void> {
    try {
      await navigator.clipboard.writeText(oauthMetadataFullUrl);
      setStatus(oauthStatus, 'Kopierte RFC 8414 metadata-URL.', 'ok');
    } catch {
      setStatus(oauthStatus, `Metadata-URL: ${oauthMetadataFullUrl}`, 'ok');
    }
  }

  copyOAuthMetaBtn.addEventListener('click', () => {
    void copyOAuthMetadata();
  });
  copyOAuthMetaCollapsedBtn.addEventListener('click', () => {
    void copyOAuthMetadata();
  });

  oauthForm.addEventListener('submit', (event) => {
    event.preventDefault();
    setStatus(oauthStatus, '');
    const uris = parseRedirectUriLines(oauthUrisInput.value);
    if (!oauthNameInput.value.trim() || uris.length === 0 || !uris.every(isValidOAuthRedirectUri)) {
      setStatus(oauthStatus, 'Oppgi både navn og minst en gyldig redirect_uri.', 'error');
      return;
    }
    oauthCreateBtn.disabled = true;
    oauthCreateBtn.textContent = 'Registrerer …';
    void createOAuthClient({ name: oauthNameInput.value.trim(), redirect_uris: uris })
      .then(() => listOAuthClients())
      .then((fresh) => {
        oauthNameInput.value = '';
        oauthUrisInput.value = '';
        paintOAuthClients(fresh);
        setStatus(oauthStatus, 'Ny OAuth 2.1-klient er registrert.', 'ok');
      })
      .catch((error: unknown) => {
        setStatus(
          oauthStatus,
          error instanceof ApiError ? error.message : 'Kunne ikke registrere OAuth-klienten.',
          'error',
        );
      })
      .finally(() => {
        oauthCreateBtn.disabled = false;
        oauthCreateBtn.textContent = 'Registrer OAuth-klient';
      });
  });

  sandboxForm.addEventListener('submit', (event) => {
    event.preventDefault();
    setStatus(sandboxStatus, '');
    sandboxCreateBtn.disabled = true;
    sandboxCreateBtn.textContent = 'Oppretter sandkasse …';
    void createSandbox({ name: sandboxNameInput.value.trim() || null, template: 'as_demo' })
      .then(() => listSandboxes())
      .then((fresh) => {
        sandboxNameInput.value = '';
        paintSandboxes(fresh);
        setStatus(
          sandboxStatus,
          'Nytt sandkasseselskap med demodata er opprettet og klart for API/MCP-testing.',
          'ok',
        );
      })
      .catch((error: unknown) => {
        setStatus(
          sandboxStatus,
          error instanceof ApiError ? error.message : 'Kunne ikke opprette sandkasseselskap.',
          'error',
        );
      })
      .finally(() => {
        sandboxCreateBtn.disabled = false;
        sandboxCreateBtn.textContent = 'Opprett sandkasse';
      });
  });

  syncOAuthExpanded();
  syncSandboxExpanded();

  return {
    async load(): Promise<void> {
      const [meta, clients, sandboxes] = await Promise.all([
        getOAuthMetadata().catch(() => null),
        listOAuthClients().catch(() => []),
        listSandboxes().catch(() => []),
      ]);
      if (meta !== null) {
        oauthMetadataFullUrl = `${meta.issuer.replace(/\/+$/, '')}/.well-known/oauth-authorization-server`;
        callbacks.onMcpEndpointResolved?.(meta.mcp_endpoint);
      }
      oauthMetadataUrlEl.textContent = oauthMetadataFullUrl;
      paintOAuthClients(clients);
      paintSandboxes(sandboxes);
    },
    syncFromHash(): void {
      if (window.location.hash === '#oauth-klienter') {
        oauthExpanded = true;
        syncOAuthExpanded();
      } else if (window.location.hash === '#sandkasse') {
        sandboxExpanded = true;
        syncSandboxExpanded();
      }
    },
  };
}
