/**
 * Third-party webshop, payment-provider, and POS connectors controller for
 * `/organisasjon/#tilkoblinger`.
 *
 * Renders active connections and the filterable catalog list dynamically from
 * `GET /api/v1/companies/{id}/koblinger/katalog`, handles on-demand sync and
 * OAuth return notices, and delegates the setup/edit modal to
 * `commerce_connectors_dialog.ts`.
 */

import {
  ApiError,
  type CatalogProvider,
  type CommerceConnection,
  type Company,
  getConnectorCatalog,
  listCommerceConnections,
  syncCommerceConnection,
} from '../api';
import { refreshFailedNotice, refreshSafely } from '../async_guards';
import { clearStatus, el, setStatus, show } from '../dom';
import { t } from '../i18n';
import {
  authMethodLabel,
  type CatalogCategoryFilter,
  categoryLabel,
  connectionStatusBadge,
  createCategoryIcon,
  filterCatalogProviders,
  formatSyncTimestamp,
} from '../koblinger';
import { canInCompany, isTestCompany } from '../session';
import { createCommerceConnectorDialog } from './commerce_connectors_dialog';
import { type OrgContext } from './state';

export function hasCommerceCallbackParams(search: string): boolean {
  const params = new URLSearchParams(search);
  return params.has('kobling_status');
}

export function createCommerceConnectors(ctx: OrgContext) {
  const statusEl = el<HTMLParagraphElement>('#commerce-status');
  const readonlyEl = el<HTMLParagraphElement>('#commerce-les');
  const activeWrap = el<HTMLDivElement>('#commerce-active-wrap');
  const activeList = el<HTMLUListElement>('#commerce-active-list');
  const catalogList = el<HTMLUListElement>('#commerce-catalog-list');
  const catalogEmpty = el<HTMLParagraphElement>('#commerce-catalog-empty');
  const searchInput = el<HTMLInputElement>('#commerce-catalog-search');
  const categoryButtons = Array.from(
    document.querySelectorAll<HTMLButtonElement>('[data-commerce-cat]'),
  );

  let providers: CatalogProvider[] = [];
  let connections: CommerceConnection[] = [];
  let activeCategory: CatalogCategoryFilter = 'alle';
  let loadedCompanyId: number | null = null;
  let loadSeq = 0;

  const dialog = createCommerceConnectorDialog({
    ctx,
    statusEl,
    reload: (company, force = false) => load(company, force),
  });

  function renderActiveConnections(): void {
    const may = ctx.mayAdmin();
    const mayWrite = ctx.mayWrite();
    show(readonlyEl, !may);
    show(activeWrap, connections.length > 0);
    activeList.replaceChildren();

    for (const conn of connections) {
      const li = document.createElement('li');
      li.className = 'org-conn-row';

      const left = document.createElement('div');
      left.className = 'org-conn-left';

      const mono = document.createElement('span');
      mono.className = 'org-conn-mono';
      mono.dataset.cat = conn.category;
      mono.setAttribute('aria-hidden', 'true');
      mono.append(createCategoryIcon(conn.category));

      const info = document.createElement('div');
      info.className = 'org-conn-info';

      const titleLine = document.createElement('div');
      titleLine.className = 'org-conn-title-line';
      const nameSpan = document.createElement('span');
      nameSpan.className = 'org-conn-name';
      nameSpan.dataset.noTranslate = 'true';
      nameSpan.textContent = conn.display_name;
      const catTag = document.createElement('span');
      catTag.className = 'org-conn-cat-tag';
      catTag.dataset.noTranslate = 'true';
      catTag.textContent = conn.provider_name;
      titleLine.append(nameSpan, catTag);

      const descSpan = document.createElement('span');
      descSpan.className = 'org-conn-desc';
      const autoLabel = conn.auto_post ? t(' · Auto-bokføring på', ' · Auto-booking on') : '';
      descSpan.textContent = `${t('Sist synkronisert:', 'Last synced:')} ${formatSyncTimestamp(conn.last_synced_at)}${autoLabel}`;

      info.append(titleLine, descSpan);

      if (conn.last_error_message) {
        const errSpan = document.createElement('span');
        errSpan.className = 'org-conn-error-line';
        errSpan.textContent = conn.last_error_message;
        info.append(errSpan);
      }

      left.append(mono, info);

      const right = document.createElement('div');
      right.className = 'org-conn-right';

      const badge = connectionStatusBadge(conn);
      if (conn.category === 'bank') {
        const bankLink = document.createElement('a');
        bankLink.className = 'org-conn-pill';
        bankLink.dataset.tone = badge.tone;
        bankLink.href = '/bank/';
        bankLink.textContent = t('Åpne Bankavstemming →', 'Open Bank reconciliation →');
        right.append(bankLink);
      } else if (conn.pending_events > 0 || conn.needs_review_events > 0) {
        const badgeLink = document.createElement('a');
        badgeLink.className = 'org-conn-pill';
        badgeLink.dataset.tone = badge.tone;
        badgeLink.href = `/oppgjor/?fane=synkronisert&kobling=${conn.id}`;
        badgeLink.textContent = badge.label;
        right.append(badgeLink);
      } else {
        const badgeSpan = document.createElement('span');
        badgeSpan.className = 'org-conn-pill';
        badgeSpan.dataset.tone = badge.tone;
        badgeSpan.textContent = badge.label;
        right.append(badgeSpan);
      }

      if (conn.supports_polling && mayWrite && conn.status !== 'paused') {
        const syncBtn = document.createElement('button');
        syncBtn.type = 'button';
        syncBtn.className = 'btn btn-ghost btn-small';
        syncBtn.textContent = t('Synkroniser nå', 'Sync now');
        syncBtn.addEventListener('click', () => void handleSyncConnection(conn, syncBtn));
        right.append(syncBtn);
      }

      if (may) {
        const editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'btn btn-ghost btn-small';
        editBtn.textContent = t('Innstillinger', 'Settings');
        editBtn.addEventListener('click', () => {
          const prov = providers.find((p) => p.slug === conn.provider);
          if (prov) dialog.open(prov, conn);
        });
        right.append(editBtn);
      }

      li.append(left, right);
      activeList.append(li);
    }
  }

  function renderCatalog(): void {
    const may = ctx.mayAdmin();
    const filtered = filterCatalogProviders(providers, activeCategory, searchInput.value);
    catalogList.replaceChildren();
    show(catalogEmpty, filtered.length === 0);

    for (const prov of filtered) {
      const li = document.createElement('li');
      li.className = 'org-conn-row';

      const left = document.createElement('div');
      left.className = 'org-conn-left';

      const mono = document.createElement('span');
      mono.className = 'org-conn-mono';
      mono.dataset.cat = prov.category;
      mono.setAttribute('aria-hidden', 'true');
      mono.append(createCategoryIcon(prov.category));

      const info = document.createElement('div');
      info.className = 'org-conn-info';

      const titleLine = document.createElement('div');
      titleLine.className = 'org-conn-title-line';
      const nameSpan = document.createElement('span');
      nameSpan.className = 'org-conn-name';
      nameSpan.dataset.noTranslate = 'true';
      nameSpan.textContent = prov.name;
      const catTag = document.createElement('span');
      catTag.className = 'org-conn-cat-tag';
      catTag.textContent = categoryLabel(prov.category);
      titleLine.append(nameSpan, catTag);

      const descSpan = document.createElement('span');
      descSpan.className = 'org-conn-desc';
      descSpan.textContent = prov.tagline;

      info.append(titleLine, descSpan);
      left.append(mono, info);

      const right = document.createElement('div');
      right.className = 'org-conn-right';

      const authSpan = document.createElement('span');
      authSpan.className = 'org-conn-auth-hint';
      authSpan.textContent = authMethodLabel(prov);
      right.append(authSpan);

      if (prov.active_count > 0) {
        const countPill = document.createElement('span');
        countPill.className = 'org-conn-pill';
        countPill.dataset.tone = 'ok';
        countPill.textContent =
          prov.active_count === 1
            ? t('Tilkoblet', 'Connected')
            : t(`${prov.active_count} tilkoblet`, `${prov.active_count} connected`);
        right.append(countPill);
      }

      if (may) {
        const addBtn = document.createElement('button');
        addBtn.type = 'button';
        addBtn.className = 'btn btn-ghost btn-small';
        addBtn.textContent =
          prov.active_count > 0 ? t('Legg til ny', 'Add another') : t('Koble til', 'Connect');
        addBtn.addEventListener('click', () => dialog.open(prov, null));
        right.append(addBtn);
      }

      li.append(left, right);
      catalogList.append(li);
    }
  }

  async function handleSyncConnection(
    conn: CommerceConnection,
    btn: HTMLButtonElement,
  ): Promise<void> {
    const company = ctx.state.selskap;
    if (!company || !ctx.mayWrite() || btn.disabled) return;
    const companyId = company.id;
    clearStatus(statusEl);
    btn.disabled = true;
    const prevLabel = btn.textContent ?? '';
    btn.textContent = t('Synkroniserer …', 'Syncing …');
    try {
      const res = await syncCommerceConnection(companyId, conn.id);
      if (ctx.state.selskap?.id !== companyId) return;
      const isBankSync = conn.category === 'bank' || (res.statement_ids?.length ?? 0) > 0;
      if (isBankSync) {
        const statementsCount = res.statement_ids?.length ?? 0;
        const unbooked = res.skipped_unbooked_count ?? 0;
        const warnings = res.warnings ?? [];
        const parts: string[] = [
          res.created_count === 0
            ? t(
                `${conn.display_name}: ingen nye bokførte bankbevegelser funnet (${res.duplicate_count} allerede hentet).`,
                `${conn.display_name}: no new booked bank transactions found (${res.duplicate_count} already fetched).`,
              )
            : t(
                `${conn.display_name}: hentet ${res.created_count} nye bankbevegelser` +
                  (statementsCount > 0 ? ` i ${statementsCount} kontoutskrift(er)` : '') +
                  '.',
                `${conn.display_name}: fetched ${res.created_count} new bank transactions` +
                  (statementsCount > 0 ? ` across ${statementsCount} statement(s)` : '') +
                  '.',
              ),
        ];
        if (unbooked > 0) {
          parts.push(
            t(
              `${unbooked} ubokførte bevegelser ble hoppet over.`,
              `${unbooked} unbooked transactions were skipped.`,
            ),
          );
        }
        if (warnings.length > 0) {
          parts.push(warnings.join(' '));
        }
        statusEl.hidden = false;
        statusEl.dataset.tone = 'ok';
        const link = document.createElement('a');
        link.href = '/bank/';
        link.textContent = t('Gå til Bankavstemming →', 'Go to Bank reconciliation →');
        statusEl.replaceChildren(document.createTextNode(`${parts.join(' ')} `), link);
        await refreshSafely(
          () => load(ctx.state.selskap ?? company, true, true),
          () => {
            statusEl.append(document.createTextNode(` ${refreshFailedNotice()}`));
          },
        );
      } else {
        const msg =
          res.created_count === 0
            ? t(
                `${conn.display_name}: ingen nye oppgjør funnet (${res.duplicate_count} allerede hentet).`,
                `${conn.display_name}: no new settlements found (${res.duplicate_count} already fetched).`,
              )
            : t(
                `${conn.display_name}: hentet ${res.created_count} nye oppgjør` +
                  (res.auto_booked_count > 0 ? `, ${res.auto_booked_count} bokført automatisk` : '') +
                  (res.needs_review_count > 0
                    ? `, ${res.needs_review_count} trenger gjennomsyn i Oppgjør`
                    : '') +
                  '.',
                `${conn.display_name}: fetched ${res.created_count} new settlements` +
                  (res.auto_booked_count > 0 ? `, ${res.auto_booked_count} auto-booked` : '') +
                  (res.needs_review_count > 0
                    ? `, ${res.needs_review_count} need review in Settlements`
                    : '') +
                  '.',
              );
        setStatus(statusEl, msg, 'ok');
        await refreshSafely(
          () => load(ctx.state.selskap ?? company, true, true),
          () => setStatus(statusEl, refreshFailedNotice(msg), 'ok'),
        );
      }
    } catch (error: unknown) {
      if (ctx.state.selskap?.id !== companyId) return;
      setStatus(
        statusEl,
        error instanceof ApiError ? error.message : t('Synkroniseringen feilet.', 'Sync failed.'),
        'error',
      );
      await load(ctx.state.selskap ?? company, true, true).catch(() => undefined);
    } finally {
      btn.disabled = false;
      btn.textContent = prevLabel;
    }
  }

  async function load(company: Company, force = false, throwOnError = false): Promise<void> {
    if (isTestCompany(company) || !canInCompany(company, 'ledger:read')) {
      loadSeq += 1;
      providers = [];
      connections = [];
      loadedCompanyId = company.id;
      activeList.replaceChildren();
      catalogList.replaceChildren();
      show(activeWrap, false);
      show(catalogEmpty, false);
      return;
    }
    if (!force && loadedCompanyId === company.id && providers.length > 0) {
      renderActiveConnections();
      renderCatalog();
      return;
    }
    const seq = ++loadSeq;
    try {
      const [catRes, connRes] = await Promise.all([
        getConnectorCatalog(company.id),
        listCommerceConnections(company.id),
      ]);
      if (seq !== loadSeq || ctx.state.selskap?.id !== company.id) return;
      providers = catRes.providers;
      connections = connRes.connections;
      loadedCompanyId = company.id;
      renderActiveConnections();
      renderCatalog();
    } catch (error: unknown) {
      if (seq !== loadSeq || ctx.state.selskap?.id !== company.id) return;
      if (throwOnError) throw error;
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke hente tredjepartstilkoblinger.', 'Could not load third-party connectors.'),
        'error',
      );
    }
  }

  function reportOAuthCallback(): void {
    const params = new URLSearchParams(window.location.search);
    const st = params.get('kobling_status');
    if (!st) return;
    if (st === 'ok') {
      setStatus(
        statusEl,
        t(
          'Tilkoblingen ble godkjent via OAuth og er klar til bruk.',
          'Connection authorised via OAuth and ready to use.',
        ),
        'ok',
      );
    } else if (st === 'avbrutt') {
      setStatus(
        statusEl,
        t('OAuth-tilkoblingen ble avbrutt.', 'OAuth connection was cancelled.'),
        'error',
      );
    } else {
      setStatus(
        statusEl,
        t(
          'Kunne ikke fullføre OAuth-tilkoblingen. Prøv på nytt eller bruk API-nøkkel.',
          'Could not complete OAuth connection. Try again or use an API key.',
        ),
        'error',
      );
    }
    params.delete('kobling_status');
    params.delete('kobling_leverandor');
    const qs = params.toString();
    window.history.replaceState(
      null,
      '',
      `${window.location.pathname}${qs ? `?${qs}` : ''}${window.location.hash}`,
    );
  }

  function wire(): void {
    for (const chip of categoryButtons) {
      chip.addEventListener('click', () => {
        const val = (chip.dataset.commerceCat as CatalogCategoryFilter | undefined) ?? 'alle';
        activeCategory = val;
        for (const other of categoryButtons) {
          other.setAttribute('aria-pressed', String(other === chip));
        }
        renderCatalog();
      });
    }

    searchInput.addEventListener('input', () => renderCatalog());
    dialog.wire();
  }

  return { load, wire, reportOAuthCallback };
}
