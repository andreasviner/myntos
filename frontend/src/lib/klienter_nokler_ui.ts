/**
 * DOM controller for the collapsed-by-default multi-client API keys section
 * and batch creation `<dialog>` on `/klienter/#api-nokler`.
 *
 * Lazily fetches `/api/v1/klienter/api-nokler` only when expanded so normal
 * visits to `/klienter/` incur zero extra queries and zero UI clutter.
 * Clears every displayed one-time connection key on `<dialog>` close.
 */

import {
  API_BASE_URL,
  ApiError,
  batchCreateClientApiKeys,
  batchStopClientApiKeys,
  getClientApiKeysOverview,
  type BatchIssuedClientKey,
  type ClientAgentKeyItem,
  type ClientApiKeysOverview,
  type ClientApiKeysRow,
} from './api';
import {
  DEFAULT_MODE,
  isLive,
  rightsLabel,
  scopesFor,
  settleModes,
  stateLabel,
  type Mode,
} from './agentkeys';
import { el, setStatus, show } from './dom';
import { isoDate, orgnummer } from './format';
import { t } from './i18n';
import { roleLabel } from './klienter';
import { lagMerke } from './klienter_merker';
import {
  clientKeyEligibility,
  filterClientApiKeyRows,
  formatConnectionKeysJson,
  incompatibleScopeClients,
  liveKeysFor,
  sharedStoppableKeyGroups,
  type ClientKeyFilter,
} from './klienter_nokler';

export interface ClientApiKeysUiDeps {
  openClient: (companyId: number, path: string) => Promise<void>;
}

interface PendingStopAction {
  label: string;
  refs: Array<{ company_id: number; key_id: number }>;
}

export function initClientApiKeysSection(deps: ClientApiKeysUiDeps): {
  revealIfEligible: (clientCount: number, openByHash: boolean) => void;
} {
  const section = el<HTMLElement>('#api-nokler');
  const utvidBtn = el<HTMLButtonElement>('#kn-utvid');
  const oppdaterBtn = el<HTMLButtonElement>('#kn-oppdater');
  const skjulBtn = el<HTMLButtonElement>('#kn-skjul');
  const innhold = el<HTMLDivElement>('#kn-innhold');
  const oppsummering = el<HTMLParagraphElement>('#kn-oppsummering');
  const statusEl = el<HTMLParagraphElement>('#kn-status');
  const bankidMsg = el<HTMLParagraphElement>('#kn-bankid-melding');
  const laster = el<HTMLDivElement>('#kn-laster');
  const arbeidsflate = el<HTMLDivElement>('#kn-arbeidsflate');
  const sokInput = el<HTMLInputElement>('#kn-sok');
  const opprettKnapp = el<HTMLButtonElement>('#kn-opprett-knapp');
  const filterButtons = Array.from(
    document.querySelectorAll<HTMLButtonElement>('[data-kn-filter]'),
  );
  const samletStoppWrap = el<HTMLDivElement>('#kn-samlet-stopp');
  const samletStoppKnapper = el<HTMLDivElement>('#kn-samlet-stopp-knapper');
  const bekreftStoppBar = el<HTMLDivElement>('#kn-bekreft-stopp');
  const bekreftStoppTekst = el<HTMLParagraphElement>('#kn-bekreft-stopp-tekst');
  const bekreftStoppJa = el<HTMLButtonElement>('#kn-bekreft-stopp-ja');
  const bekreftStoppNei = el<HTMLButtonElement>('#kn-bekreft-stopp-nei');
  const tabellWrap = el<HTMLDivElement>('#kn-tabell-wrap');
  const velgAlleInput = el<HTMLInputElement>('#kn-velg-alle');
  const raderBody = el<HTMLTableSectionElement>('#kn-rader');
  const tomEl = el<HTMLParagraphElement>('#kn-tom');

  const dialog = el<HTMLDialogElement>('#klient-nokler-dialog');
  const dialogStatus = el<HTMLParagraphElement>('#kn-dialog-status');
  const skjema = el<HTMLFormElement>('#kn-skjema');
  const valgteAntall = el<HTMLElement>('#kn-valgte-antall');
  const valgteNavn = el<HTMLParagraphElement>('#kn-valgte-navn');
  const vilkaarBoks = el<HTMLDivElement>('#kn-tilgang-vilkaar');
  const vilkaarTittel = el<HTMLElement>('#kn-tilgang-vilkaar-tittel');
  const vilkaarCheck = el<HTMLInputElement>('#kn-tilgang-bekreft');
  const navnInput = el<HTMLInputElement>('#kn-navn');
  const scopeAdvarsel = el<HTMLParagraphElement>('#kn-scope-advarsel');
  const sendKnapp = el<HTMLButtonElement>('#kn-send');
  const resultatBoks = el<HTMLDivElement>('#kn-resultat');
  const utstedtListe = el<HTMLUListElement>('#kn-utstedt-liste');
  const kopierJsonBtn = el<HTMLButtonElement>('#kn-kopier-json');
  const lastNedJsonBtn = el<HTMLButtonElement>('#kn-last-ned-json');
  const eksempelKode = el<HTMLPreElement>('#kn-eksempel-kode');

  let overview: ClientApiKeysOverview | null = null;
  let loadedOnce = false;
  let expanded = false;
  let activeFilter: ClientKeyFilter = 'alle';
  const selectedIds = new Set<number>();
  let pendingStop: PendingStopAction | null = null;
  let lastIssued: BatchIssuedClientKey[] = [];

  function selectedRows(): ClientApiKeysRow[] {
    if (overview === null) return [];
    return overview.clients.filter((row) => selectedIds.has(row.company_id));
  }

  function currentModes(): { write: Mode; post: Mode } {
    const writeEl = skjema.querySelector<HTMLInputElement>('input[name="kn-write"]:checked');
    const postEl = skjema.querySelector<HTMLInputElement>('input[name="kn-post"]:checked');
    return settleModes(
      (writeEl?.value as Mode | undefined) ?? DEFAULT_MODE,
      (postEl?.value as Mode | undefined) ?? DEFAULT_MODE,
    );
  }

  function applyModes(write: Mode, post: Mode): void {
    const settled = settleModes(write, post);
    const writeRadio = skjema.querySelector<HTMLInputElement>(
      `input[name="kn-write"][value="${settled.write}"]`,
    );
    const postRadio = skjema.querySelector<HTMLInputElement>(
      `input[name="kn-post"][value="${settled.post}"]`,
    );
    if (writeRadio) writeRadio.checked = true;
    if (postRadio) postRadio.checked = true;
  }

  function updateBatchButton(): void {
    const count = selectedIds.size;
    opprettKnapp.disabled = count === 0;
    opprettKnapp.textContent =
      count === 0
        ? t('Opprett nøkler for valgte', 'Create keys for selected')
        : count === 1
          ? t('Opprett nøkkel for 1 valgt', 'Create key for 1 selected')
          : t(`Opprett nøkler for ${count} valgte`, `Create keys for ${count} selected`);
  }

  function renderSummary(): void {
    if (overview === null) {
      oppsummering.textContent = '';
      return;
    }
    const s = overview.summary;
    const parts = [
      t(
        `${s.access_enabled_clients} av ${s.total_clients} med nøkler på`,
        `${s.access_enabled_clients} of ${s.total_clients} enabled`,
      ),
      t(`${s.active_keys_count} aktive`, `${s.active_keys_count} active`),
    ];
    if (s.waiting_keys_count > 0) {
      parts.push(t(`${s.waiting_keys_count} venter`, `${s.waiting_keys_count} waiting`));
    }
    if (s.expiring_soon_keys_count > 0) {
      parts.push(
        t(`${s.expiring_soon_keys_count} utløper snart`, `${s.expiring_soon_keys_count} expiring soon`),
      );
    }
    oppsummering.textContent = parts.join(' · ');
  }

  function renderSharedStopBar(): void {
    if (overview === null) {
      show(samletStoppWrap, false);
      return;
    }
    const groups = sharedStoppableKeyGroups(overview.clients);
    samletStoppKnapper.replaceChildren();
    if (groups.length === 0) {
      show(samletStoppWrap, false);
      return;
    }
    show(samletStoppWrap, true);
    for (const group of groups) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-ghost btn-small';
      btn.textContent = t(
        `Stopp «${group.name}» (${group.refs.length})`,
        `Stop "${group.name}" (${group.refs.length})`,
      );
      btn.addEventListener('click', () => {
        askStopConfirmation({
          label: t(
            `Vil du stoppe alle ${group.refs.length} aktive nøkler med navnet «${group.name}» på tvers av ${group.companyCount} selskaper? Integrasjonen mister tilgangen med en gang.`,
            `Stop all ${group.refs.length} live keys named "${group.name}" across ${group.companyCount} companies? The integration loses access immediately.`,
          ),
          refs: group.refs,
        });
      });
      samletStoppKnapper.append(btn);
    }
  }

  function askStopConfirmation(action: PendingStopAction): void {
    pendingStop = action;
    bekreftStoppTekst.textContent = action.label;
    show(bekreftStoppBar, true);
    bekreftStoppJa.focus();
  }

  function clearStopConfirmation(): void {
    pendingStop = null;
    show(bekreftStoppBar, false);
  }

  function renderKeyRow(row: ClientApiKeysRow, key: ClientAgentKeyItem): HTMLLIElement {
    const li = document.createElement('li');
    li.className = 'klient-nokkel-rad';

    const info = document.createElement('div');
    info.className = 'klient-nokkel-info';

    const top = document.createElement('div');
    top.className = 'klient-nokkel-topp';
    const nameEl = document.createElement('span');
    nameEl.className = 'klient-nokkel-navn';
    nameEl.textContent = key.name;
    top.append(nameEl);

    if (key.is_oauth) {
      top.append(lagMerke('OAuth 2.1'));
    }

    if (key.expiring_soon) {
      top.append(lagMerke(t('Utløper snart', 'Expiring soon'), 'varsel'));
    } else {
      const tone =
        key.state === 'active'
          ? 'ok'
          : key.state === 'waiting'
            ? 'varsel'
            : undefined;
      top.append(lagMerke(stateLabel(key), tone));
    }

    const metaBits = [rightsLabel(key)];
    if (!key.is_own) {
      metaBits.push(key.person_name);
    }
    if (key.last_used_at !== null) {
      const clientSuffix = key.last_used_client ? ` (${key.last_used_client})` : '';
      metaBits.push(
        t(
          `Sist brukt ${isoDate(key.last_used_at)}${clientSuffix}`,
          `Last used ${isoDate(key.last_used_at)}${clientSuffix}`,
        ),
      );
    } else if (isLive(key)) {
      metaBits.push(
        t(`Utløper ${isoDate(key.expires_at)}`, `Expires ${isoDate(key.expires_at)}`),
      );
    }

    const meta = document.createElement('span');
    meta.className = 'klient-nokkel-meta';
    meta.textContent = metaBits.join(' · ');

    info.append(top, meta);
    li.append(info);

    if (key.can_stop) {
      const stopBtn = document.createElement('button');
      stopBtn.type = 'button';
      stopBtn.className = 'btn btn-ghost btn-small';
      stopBtn.textContent = t('Stopp', 'Stop');
      stopBtn.addEventListener('click', () => {
        askStopConfirmation({
          label: t(
            `Vil du stoppe nøkkelen «${key.name}» for ${row.name}? Den slutter å virke med en gang.`,
            `Stop the key "${key.name}" for ${row.name}? It stops working immediately.`,
          ),
          refs: [{ company_id: row.company_id, key_id: key.id }],
        });
      });
      li.append(stopBtn);
    }

    return li;
  }

  function renderTable(): void {
    if (overview === null) return;

    const filtered = filterClientApiKeyRows(overview.clients, activeFilter, sokInput.value);
    raderBody.replaceChildren();

    const selectableVisible: ClientApiKeysRow[] = [];
    for (const row of filtered) {
      if (clientKeyEligibility(row, overview.is_bankid_account).selectable) {
        selectableVisible.push(row);
      }
    }
    velgAlleInput.disabled = selectableVisible.length === 0;
    velgAlleInput.checked =
      selectableVisible.length > 0 &&
      selectableVisible.every((row) => selectedIds.has(row.company_id));

    if (filtered.length === 0) {
      show(tabellWrap, false);
      show(tomEl, true);
      updateBatchButton();
      return;
    }

    show(tomEl, false);
    show(tabellWrap, true);

    for (const row of filtered) {
      const elig = clientKeyEligibility(row, overview.is_bankid_account);
      const tr = document.createElement('tr');

      // 1. Checkbox
      const tdCheck = document.createElement('td');
      tdCheck.className = 'klient-nokler-valg';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = selectedIds.has(row.company_id);
      cb.disabled = !elig.selectable;
      cb.setAttribute(
        'aria-label',
        t(`Velg ${row.name}`, `Select ${row.name}`),
      );
      if (!elig.selectable && elig.reasonNb !== null && elig.reasonEn !== null) {
        cb.title = t(elig.reasonNb, elig.reasonEn);
      }
      cb.addEventListener('change', () => {
        if (cb.checked) selectedIds.add(row.company_id);
        else selectedIds.delete(row.company_id);
        velgAlleInput.checked =
          selectableVisible.length > 0 &&
          selectableVisible.every((r) => selectedIds.has(r.company_id));
        updateBatchButton();
      });
      tdCheck.append(cb);

      // 2. Company & API access state
      const tdCompany = document.createElement('td');
      const nameEl = document.createElement('span');
      nameEl.className = 'klient-navn';
      nameEl.textContent = row.name;
      const meta = document.createElement('div');
      meta.className = 'klient-meta';
      const orgSpan = document.createElement('span');
      orgSpan.textContent =
        row.orgnr !== null
          ? orgnummer(row.orgnr)
          : t('Uten org.nr.', 'No org. no.');
      meta.append(
        orgSpan,
        lagMerke(roleLabel(row.role), row.role === 'revisor' ? 'revisor' : undefined),
        row.agent_access_enabled
          ? lagMerke(t('API på', 'API on'), 'ok')
          : lagMerke(t('API av', 'API off')),
      );
      tdCompany.append(nameEl, meta);
      if (!elig.selectable && elig.reasonNb !== null && elig.reasonEn !== null) {
        const reason = document.createElement('span');
        reason.className = 'klient-under';
        reason.textContent = t(elig.reasonNb, elig.reasonEn);
        tdCompany.append(reason);
      }

      // 3. Keys
      const tdKeys = document.createElement('td');
      const live = liveKeysFor(row);
      const past = row.keys.filter((k) => !isLive(k));
      if (live.length > 0) {
        const ul = document.createElement('ul');
        ul.className = 'klient-nokler-liste';
        for (const key of live) ul.append(renderKeyRow(row, key));
        tdKeys.append(ul);
      } else {
        const none = document.createElement('span');
        none.className = 'klient-under';
        none.textContent = t('Ingen aktive nøkler', 'No active keys');
        tdKeys.append(none);
      }
      if (past.length > 0) {
        const details = document.createElement('details');
        details.className = 'klient-nokler-historikk';
        const summary = document.createElement('summary');
        summary.textContent = t(
          `Vis tidligere nøkler (${past.length})`,
          `Show past keys (${past.length})`,
        );
        const ul = document.createElement('ul');
        ul.className = 'klient-nokler-liste';
        for (const key of past) ul.append(renderKeyRow(row, key));
        details.append(summary, ul);
        tdKeys.append(details);
      }

      // 4. Pending approvals
      const tdApprovals = document.createElement('td');
      if (row.pending_approvals_count > 0) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn-link';
        btn.textContent =
          row.pending_approvals_count === 1
            ? t('1 venter', '1 pending')
            : t(
                `${row.pending_approvals_count} venter`,
                `${row.pending_approvals_count} pending`,
              );
        btn.addEventListener('click', () => {
          void deps.openClient(row.company_id, '/godkjenning/');
        });
        tdApprovals.append(btn);
      } else {
        const dash = document.createElement('span');
        dash.className = 'klient-under';
        dash.textContent = '–';
        tdApprovals.append(dash);
      }

      // 5. Shortcut to company's Tilgang settings
      const tdAction = document.createElement('td');
      const tilgangBtn = document.createElement('button');
      tilgangBtn.type = 'button';
      tilgangBtn.className = 'btn-link';
      tilgangBtn.textContent = t('Tilgang', 'Access');
      tilgangBtn.addEventListener('click', () => {
        void deps.openClient(row.company_id, '/organisasjon/#tilgang');
      });
      tdAction.append(tilgangBtn);

      tr.append(tdCheck, tdCompany, tdKeys, tdApprovals, tdAction);
      raderBody.append(tr);
    }

    updateBatchButton();
  }

  async function refreshOverview(): Promise<void> {
    clearStopConfirmation();
    setStatus(statusEl, '');
    show(laster, true);
    show(arbeidsflate, false);
    oppdaterBtn.disabled = true;
    try {
      overview = await getClientApiKeysOverview();
      loadedOnce = true;
      // Drop selections that are no longer selectable.
      for (const cid of Array.from(selectedIds)) {
        const found = overview.clients.find((c) => c.company_id === cid);
        if (found === undefined || !clientKeyEligibility(found, overview.is_bankid_account).selectable) {
          selectedIds.delete(cid);
        }
      }
      show(bankidMsg, overview.is_bankid_account);
      renderSummary();
      renderSharedStopBar();
      renderTable();
      show(arbeidsflate, true);
    } catch (error: unknown) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t(
              'Klarte ikke å hente API-nøkler for klientene akkurat nå.',
              'Could not load API keys across clients right now.',
            ),
      );
    } finally {
      show(laster, false);
      oppdaterBtn.disabled = false;
    }
  }

  function setExpanded(open: boolean): void {
    expanded = open;
    utvidBtn.setAttribute('aria-expanded', String(open));
    show(utvidBtn, !open);
    show(oppdaterBtn, open);
    show(skjulBtn, open);
    show(innhold, open);
    if (open && !loadedOnce) {
      void refreshOverview();
    }
  }

  function updateDialogValidation(): void {
    const rows = selectedRows();
    const { write, post } = currentModes();
    const { scopes, approvalScopes } = scopesFor(write, post);
    const incompatible = incompatibleScopeClients(rows, scopes, approvalScopes);
    const needsEnable = rows.some((r) => !r.agent_access_enabled);

    if (incompatible.length > 0) {
      const names = incompatible.map((r) => r.name).join(', ');
      scopeAdvarsel.textContent = t(
        `Du har bare leserrolle i ${names}. Velg «Nei» for både Forberede og Bokføre, eller fjern selskapet fra utvalget.`,
        `You only have viewer access in ${names}. Choose "No" for both Prepare and Post, or uncheck that company.`,
      );
      show(scopeAdvarsel, true);
    } else {
      show(scopeAdvarsel, false);
    }

    const consentMissing = needsEnable && !vilkaarCheck.checked;
    sendKnapp.disabled = rows.length === 0 || incompatible.length > 0 || consentMissing;
  }

  function openBatchCreateDialog(): void {
    const rows = selectedRows();
    if (rows.length === 0) return;

    lastIssued = [];
    setStatus(dialogStatus, '');
    show(skjema, true);
    show(resultatBoks, false);
    utstedtListe.replaceChildren();
    navnInput.value = '';
    vilkaarCheck.checked = false;

    const allWriteCapable = rows.every((r) => r.can_write_books);
    applyModes(allWriteCapable ? DEFAULT_MODE : 'no', allWriteCapable ? DEFAULT_MODE : 'no');

    valgteAntall.textContent =
      rows.length === 1
        ? t('1 selskap valgt', '1 company selected')
        : t(`${rows.length} selskaper valgt`, `${rows.length} companies selected`);
    const preview = rows.slice(0, 6).map((r) => r.name).join(', ');
    valgteNavn.textContent =
      rows.length > 6
        ? t(`${preview} (+${rows.length - 6} til)`, `${preview} (+${rows.length - 6} more)`)
        : preview;

    const disabledRows = rows.filter((r) => !r.agent_access_enabled);
    if (disabledRows.length > 0) {
      vilkaarTittel.textContent =
        disabledRows.length === 1
          ? t(
              `API-nøkler er slått av for ${disabledRows[0]!.name} og vil bli slått på`,
              `API keys are off for ${disabledRows[0]!.name} and will be turned on`,
            )
          : t(
              `API-nøkler er slått av for ${disabledRows.length} av de valgte selskapene og vil bli slått på`,
              `API keys are off for ${disabledRows.length} of the selected companies and will be turned on`,
            );
      show(vilkaarBoks, true);
    } else {
      show(vilkaarBoks, false);
    }

    updateDialogValidation();
    dialog.showModal();
    navnInput.focus();
  }

  function renderIssuedResult(issued: BatchIssuedClientKey[]): void {
    lastIssued = issued;
    utstedtListe.replaceChildren();

    for (const item of issued) {
      const li = document.createElement('li');
      li.className = 'klient-nokler-utstedt-rad';

      const info = document.createElement('div');
      info.className = 'klient-nokkel-info';
      const title = document.createElement('span');
      title.className = 'klient-nokkel-navn';
      title.textContent =
        item.orgnr !== null
          ? `${item.company_name} (${orgnummer(item.orgnr)})`
          : item.company_name;
      const code = document.createElement('code');
      code.className = 'klient-nokler-utstedt-kode';
      code.textContent = item.connection_key;
      info.append(title, code);

      const copyOne = document.createElement('button');
      copyOne.type = 'button';
      copyOne.className = 'btn btn-ghost btn-small';
      copyOne.textContent = t('Kopier', 'Copy');
      copyOne.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(item.connection_key);
          copyOne.textContent = t('Kopiert', 'Copied');
        } catch {
          setStatus(
            dialogStatus,
            t('Klarte ikke å kopiere automatisk. Merk og kopier nøkkelen manuelt.', 'Could not copy automatically. Select and copy the key manually.'),
          );
        }
      });

      li.append(info, copyOne);
      utstedtListe.append(li);
    }

    const base = API_BASE_URL.replace(/\/+$/, '');
    eksempelKode.textContent =
      `# Bytt inn hver myntos_ck_-nøkkel en gang og lagre refresh_token per company_id\n` +
      `curl -s -X POST "${base}/api/v1/agent/token" \\\n` +
      `  -H "Content-Type: application/json" \\\n` +
      `  -d '{"grant_type":"connection_key","connection_key":"myntos_ck_..."}'`;

    show(skjema, false);
    show(resultatBoks, true);
  }

  // --- Event listeners -------------------------------------------------------

  utvidBtn.addEventListener('click', () => setExpanded(true));
  skjulBtn.addEventListener('click', () => setExpanded(false));
  oppdaterBtn.addEventListener('click', () => {
    void refreshOverview();
  });

  sokInput.addEventListener('input', () => renderTable());

  for (const btn of filterButtons) {
    btn.addEventListener('click', () => {
      activeFilter = (btn.dataset.knFilter ?? 'alle') as ClientKeyFilter;
      for (const other of filterButtons) {
        other.setAttribute('aria-pressed', String(other === btn));
      }
      renderTable();
    });
  }

  velgAlleInput.addEventListener('change', () => {
    if (overview === null) return;
    const filtered = filterClientApiKeyRows(overview.clients, activeFilter, sokInput.value);
    for (const row of filtered) {
      if (!clientKeyEligibility(row, overview.is_bankid_account).selectable) continue;
      if (velgAlleInput.checked) selectedIds.add(row.company_id);
      else selectedIds.delete(row.company_id);
    }
    renderTable();
  });

  opprettKnapp.addEventListener('click', () => openBatchCreateDialog());

  bekreftStoppNei.addEventListener('click', () => clearStopConfirmation());
  bekreftStoppJa.addEventListener('click', async () => {
    if (pendingStop === null) return;
    const refs = pendingStop.refs;
    bekreftStoppJa.disabled = true;
    try {
      const res = await batchStopClientApiKeys(refs);
      clearStopConfirmation();
      await refreshOverview();
      setStatus(
        statusEl,
        res.stopped_count === 1
          ? t('1 nøkkel ble stoppet.', '1 key was stopped.')
          : t(`${res.stopped_count} nøkler ble stoppet.`, `${res.stopped_count} keys were stopped.`),
        'ok',
      );
    } catch (error: unknown) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Klarte ikke å stoppe nøklene. Prøv igjen.', 'Could not stop the keys. Try again.'),
      );
    } finally {
      bekreftStoppJa.disabled = false;
    }
  });

  for (const radio of skjema.querySelectorAll<HTMLInputElement>(
    'input[name="kn-write"], input[name="kn-post"]',
  )) {
    radio.addEventListener('change', () => {
      const { write, post } = currentModes();
      applyModes(write, post);
      updateDialogValidation();
    });
  }
  vilkaarCheck.addEventListener('change', () => updateDialogValidation());

  skjema.addEventListener('submit', async (event) => {
    event.preventDefault();
    const rows = selectedRows();
    const keyName = navnInput.value.trim();
    if (!keyName) {
      setStatus(dialogStatus, t('Skriv inn et navn på nøklene.', 'Enter a name for the keys.'));
      navnInput.focus();
      return;
    }
    const { write, post } = currentModes();
    const { scopes, approvalScopes } = scopesFor(write, post);
    const needsEnable = rows.some((r) => !r.agent_access_enabled);
    if (needsEnable && !vilkaarCheck.checked) {
      setStatus(
        dialogStatus,
        t(
          'Bekreft at du vil slå på API-nøkler for de valgte selskapene før du fortsetter.',
          'Confirm that you want to enable API keys for the selected companies before continuing.',
        ),
      );
      return;
    }

    sendKnapp.disabled = true;
    sendKnapp.textContent = t('Oppretter nøkler …', 'Creating keys …');
    setStatus(dialogStatus, '');
    try {
      const res = await batchCreateClientApiKeys({
        company_ids: rows.map((r) => r.company_id),
        name: keyName,
        scopes,
        approval_scopes: approvalScopes,
        enable_agent_access: needsEnable,
      });
      selectedIds.clear();
      renderIssuedResult(res.issued);
      void refreshOverview();
    } catch (error: unknown) {
      setStatus(
        dialogStatus,
        error instanceof ApiError
          ? error.message
          : t('Klarte ikke å opprette nøklene. Prøv igjen.', 'Could not create the keys. Try again.'),
      );
    } finally {
      sendKnapp.textContent = t('Opprett nøkler', 'Create keys');
      updateDialogValidation();
    }
  });

  kopierJsonBtn.addEventListener('click', async () => {
    if (lastIssued.length === 0) return;
    try {
      await navigator.clipboard.writeText(formatConnectionKeysJson(lastIssued, API_BASE_URL));
      setStatus(
        dialogStatus,
        t('JSON med tilkoblingsnøkler ble kopiert.', 'JSON bundle with connection keys copied.'),
        'ok',
      );
    } catch {
      setStatus(
        dialogStatus,
        t('Klarte ikke å kopiere automatisk. Bruk «Last ned JSON» i stedet.', 'Could not copy automatically. Use "Download JSON" instead.'),
      );
    }
  });

  lastNedJsonBtn.addEventListener('click', () => {
    if (lastIssued.length === 0) return;
    const payload = formatConnectionKeysJson(lastIssued, API_BASE_URL);
    const blob = new Blob([payload], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    const stamp = new Date().toISOString().slice(0, 10);
    link.download = `myntos-tilkoblingsnokler-${stamp}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  });

  for (const closeBtn of dialog.querySelectorAll<HTMLButtonElement>(
    '#kn-dialog-lukk, [data-kn-lukk]',
  )) {
    closeBtn.addEventListener('click', () => dialog.close());
  }

  // Clear every shown one-time secret when the dialog closes (including Escape/backdrop).
  dialog.addEventListener('close', () => {
    lastIssued = [];
    utstedtListe.replaceChildren();
    eksempelKode.textContent = '';
    setStatus(dialogStatus, '');
  });

  return {
    revealIfEligible(clientCount: number, openByHash: boolean): void {
      const visible = clientCount >= 2 || (openByHash && clientCount >= 1);
      show(section, visible);
      if (visible && openByHash && !expanded) {
        setExpanded(true);
        section.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    },
  };
}
