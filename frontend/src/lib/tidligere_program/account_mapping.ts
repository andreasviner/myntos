/**
 * Pre-posting account mapping UI for `/tidligere-program/`.
 *
 * Follows the 90/10 progressive-disclosure design:
 * - Single-bank imports (no colliding bank sub-accounts): renders zero extra
 *   above-the-fold UI, keeping only collapsed-by-default `<details>` disclosures.
 * - Multi-bank imports (2+ sub-accounts sharing `1920`/`1950`/`1960`): renders
 *   a flat, hairline-separated «Bankkontoer i filen» section with 1-click
 *   merge/split and an inline row editor that lazy-loads `getKontoplan`.
 * - Unsaved changes disable «Før …» and show an inline save bar so stale
 *   mappings can never be posted accidentally.
 */

import {
  ApiError,
  getKontoplan,
  type Company,
  type LedgerAccount,
  type SaftAccountMappingUpdateItem,
  type SaftImport,
  type SaftMoveReview,
  type SaftSourceAccount,
} from '../api';
import { setStatus } from '../dom';
import { kontonummer, kroner } from '../format';
import {
  bankCollisionGroups,
  buildMappingPayload,
  effectiveAccountState,
  hasDraftChanges,
  initialMappingDraft,
  isBalanceSheetNumber,
  isGroupSplit,
  isZeroAmount,
  mergeGroupsInDraft,
  otherCollisionGroups,
  splitGroupsInDraft,
  type EffectiveAccountState,
  type MappingDraft,
} from './account_mapping_state';
import { buildMappingEditorRow } from './account_mapping_editor';

export * from './account_mapping_state';

export interface RenderAccountMappingOptions {
  company: Company;
  job: SaftImport;
  review: SaftMoveReview;
  mayEdit: boolean;
  onDirtyChange: (dirty: boolean) => void;
  onSave: (mappings: SaftAccountMappingUpdateItem[]) => Promise<void>;
}

type TableScope = 'bank' | 'other' | 'all';
type AllFilterKind = 'all' | 'changed' | 'new' | 'locked';

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className !== undefined) made.className = className;
  return made;
}

function makeTag(text: string, tone?: 'accent' | 'gold'): HTMLSpanElement {
  const made = node('span', text, 'tag');
  if (tone !== undefined) made.dataset.tone = tone;
  return made;
}

function lockBadgeLabel(reason: SaftSourceAccount['locked_reason']): string | null {
  if (reason === 'reskontro') return 'Låst · Reskontro';
  if (reason === 'mva') return 'Låst · Mva';
  if (reason === 'landbruk_dimensjon') return 'Låst · Landbruk';
  return null;
}

function appendBadges(container: HTMLElement, acc: SaftSourceAccount, eff: EffectiveAccountState): void {
  const locked = lockBadgeLabel(acc.locked_reason);
  if (locked !== null) {
    container.append(makeTag(locked));
    return;
  }
  if (!eff.targetExists) {
    container.append(makeTag(eff.isBankAccount ? 'Ny bankkonto' : 'Ny konto', 'accent'));
  } else {
    container.append(makeTag('Eksisterende'));
  }
  if (eff.isLocallyEdited) {
    container.append(makeTag('Endret', 'gold'));
  }
}

function appendBalanceCell(cell: HTMLTableCellElement, acc: SaftSourceAccount): void {
  const closingZero = isZeroAmount(acc.closing_balance);
  const openingZero = isZeroAmount(acc.opening_balance);
  if (!closingZero) {
    cell.append(node('span', kroner(acc.closing_balance)));
    return;
  }
  if (!openingZero) {
    cell.append(node('span', kroner(acc.opening_balance)), document.createTextNode(' '), node('span', '(IB)', 'map-sub'));
    return;
  }
  cell.append(node('span', kroner('0.00')));
}

function createTableShell(): { wrap: HTMLDivElement; tbody: HTMLTableSectionElement } {
  const wrap = node('div', undefined, 'table-scroll');
  const table = node('table', undefined, 'map-table');
  const thead = node('thead');
  const headRow = node('tr');
  headRow.append(
    node('th', 'Filkonto'),
    node('th', '→ Myntos'),
    node('th', 'Saldo', 'num'),
    node('th', '', 'map-col-action'),
  );
  thead.append(headRow);
  const tbody = node('tbody');
  table.append(thead, tbody);
  wrap.append(table);
  return { wrap, tbody };
}

/**
 * Render the pre-posting account mapping section inside `container`.
 *
 * Returns immediately without appending anything when the review carries no
 * `source_accounts` (for example older stored imports).
 */
export function renderAccountMappingSection(
  container: HTMLElement,
  options: RenderAccountMappingOptions,
): void {
  const { company, review, mayEdit, onDirtyChange, onSave } = options;
  const accounts = review.source_accounts ?? [];
  if (accounts.length === 0) return;

  const bankGroups = bankCollisionGroups(accounts);
  const bankAccounts = bankGroups.flatMap((group) => group.accounts);
  const otherGroups = otherCollisionGroups(accounts);
  const otherAccounts = otherGroups.flatMap((group) => group.accounts);

  const initialDraft = initialMappingDraft(accounts, review.account_mappings);
  let draft: MappingDraft = { ...initialDraft };
  let openEditor: { scope: TableScope; sourceId: string } | null = null;
  let allFilter: AllFilterKind = 'all';
  let allSearch = '';
  let saving = false;

  // Lazy-loaded chart of accounts for datalist suggestions & live validation.
  let kontoplanByNumber: Map<string, LedgerAccount> | null = null;
  let kontoplanLoading = false;
  let kontoplanPromise: Promise<void> | null = null;
  let onKontoplanLoaded: (() => void) | null = null;

  const root = node('div', undefined, 'account-mapping');
  const balanceListId = `saft-chart-balance-${options.job.id}`;
  const pnlListId = `saft-chart-pnl-${options.job.id}`;
  const balanceDatalist = node('datalist');
  balanceDatalist.id = balanceListId;
  const pnlDatalist = node('datalist');
  pnlDatalist.id = pnlListId;
  root.append(balanceDatalist, pnlDatalist);

  function populateDatalists(chart: Map<string, LedgerAccount>): void {
    const balanceOpts: HTMLOptionElement[] = [];
    const pnlOpts: HTMLOptionElement[] = [];
    const sorted = [...chart.values()].sort((a, b) => a.number.localeCompare(b.number));
    for (const acc of sorted) {
      if (!acc.is_active) continue;
      const opt = node('option');
      opt.value = acc.number;
      opt.textContent = `${acc.number} ${acc.description}`;
      if (isBalanceSheetNumber(acc.number)) balanceOpts.push(opt);
      else pnlOpts.push(opt);
    }
    balanceDatalist.replaceChildren(...balanceOpts);
    pnlDatalist.replaceChildren(...pnlOpts);
  }

  function ensureKontoplan(): Promise<void> {
    if (kontoplanByNumber !== null) return Promise.resolve();
    if (kontoplanPromise !== null) return kontoplanPromise;
    kontoplanLoading = true;
    const year = review.first_year_before ?? review.first_year_after ?? new Date().getFullYear();
    kontoplanPromise = getKontoplan(company.id, year)
      .then((plan) => {
        kontoplanByNumber = new Map(plan.accounts.map((acc) => [acc.number, acc]));
        populateDatalists(kontoplanByNumber);
      })
      .catch(() => {
        // Degrade gracefully: users can still type 4-digit numbers and save.
      })
      .finally(() => {
        kontoplanLoading = false;
        kontoplanPromise = null;
        if (openEditor === null) renderTables();
        else onKontoplanLoaded?.();
      });
    return kontoplanPromise;
  }

  function knownExistingNumbers(): string[] {
    if (kontoplanByNumber !== null) return [...kontoplanByNumber.keys()];
    return accounts.filter((acc) => acc.target_exists).map((acc) => acc.target_number);
  }

  // --- Bank sub-accounts section (visible ONLY for multi-bank collisions) ---
  let bankIntro: HTMLParagraphElement | null = null;
  let bankToggleBtn: HTMLButtonElement | null = null;
  let bankTbody: HTMLTableSectionElement | null = null;

  if (bankGroups.length > 0) {
    const bankSection = node('div', undefined, 'map-section map-bank-section');
    const head = node('div', undefined, 'map-head');
    head.append(node('h3', 'Bankkontoer i filen'));
    if (mayEdit) {
      bankToggleBtn = node('button', '', 'btn btn-ghost btn-small');
      bankToggleBtn.type = 'button';
      bankToggleBtn.addEventListener('click', () => {
        const anySplit = bankGroups.some((group) => isGroupSplit(group, draft));
        draft = anySplit
          ? mergeGroupsInDraft(bankGroups, draft)
          : splitGroupsInDraft(bankGroups, accounts, draft, knownExistingNumbers());
        openEditor = null;
        syncAll();
      });
      head.append(bankToggleBtn);
    }
    bankSection.append(head);
    bankIntro = node('p', '', 'card-hint map-intro');
    bankSection.append(bankIntro);
    const { wrap, tbody } = createTableShell();
    bankTbody = tbody;
    bankSection.append(wrap);
    root.append(bankSection);
  }

  // --- Non-bank collisions disclosure (collapsed by default) ----------------
  let otherToggleBtn: HTMLButtonElement | null = null;
  let otherTbody: HTMLTableSectionElement | null = null;

  if (otherGroups.length > 0) {
    const details = node('details', undefined, 'map-disclosure');
    details.append(
      node('summary', `Andre underkontoer som slås sammen (${otherAccounts.length})`),
    );
    const inner = node('div', undefined, 'map-disclosure-body');
    const topBar = node('div', undefined, 'map-head');
    topBar.append(
      node(
        'p',
        'Disse underkontoene slås som standard sammen på samme firesifrede konto. Du kan skille dem ut til egne kontoer om du ønsker.',
        'card-hint map-intro',
      ),
    );
    if (mayEdit) {
      otherToggleBtn = node('button', '', 'btn btn-ghost btn-small');
      otherToggleBtn.type = 'button';
      otherToggleBtn.addEventListener('click', () => {
        const anySplit = otherGroups.some((group) => isGroupSplit(group, draft));
        draft = anySplit
          ? mergeGroupsInDraft(otherGroups, draft)
          : splitGroupsInDraft(otherGroups, accounts, draft, knownExistingNumbers());
        openEditor = null;
        syncAll();
      });
      topBar.append(otherToggleBtn);
    }
    inner.append(topBar);
    const { wrap, tbody } = createTableShell();
    otherTbody = tbody;
    inner.append(wrap);
    details.append(inner);
    root.append(details);
  }

  // --- All accounts disclosure (collapsed by default) -----------------------
  const allDetails = node('details', undefined, 'map-disclosure');
  allDetails.append(node('summary', `Alle kontoer i filen (${accounts.length})`));
  allDetails.addEventListener('toggle', () => {
    if (allDetails.open) void ensureKontoplan();
  });
  const allInner = node('div', undefined, 'map-disclosure-body');
  const toolbar = node('div', undefined, 'map-toolbar');
  const searchInput = node('input', undefined, 'map-search');
  searchInput.type = 'search';
  searchInput.placeholder = 'Søk på kontonummer eller navn';
  searchInput.setAttribute('aria-label', 'Søk på kontonummer eller navn');
  searchInput.addEventListener('input', () => {
    allSearch = searchInput.value.trim().toLowerCase();
    renderAllTable();
  });

  const filtersWrap = node('div', undefined, 'map-filters');
  filtersWrap.setAttribute('role', 'group');
  filtersWrap.setAttribute('aria-label', 'Filtrer kontoer');
  const filterDefs: [AllFilterKind, string][] = [
    ['all', 'Alle'],
    ['changed', 'Endret'],
    ['new', 'Nye'],
    ['locked', 'Låst'],
  ];
  const filterButtons = new Map<AllFilterKind, HTMLButtonElement>();
  for (const [kind, label] of filterDefs) {
    const btn = node('button', label, 'map-filter');
    btn.type = 'button';
    btn.setAttribute('aria-pressed', String(kind === allFilter));
    btn.addEventListener('click', () => {
      allFilter = kind;
      for (const [k, b] of filterButtons.entries()) {
        b.setAttribute('aria-pressed', String(k === allFilter));
      }
      renderAllTable();
    });
    filterButtons.set(kind, btn);
    filtersWrap.append(btn);
  }
  toolbar.append(searchInput, filtersWrap);
  allInner.append(toolbar);

  const { wrap: allWrap, tbody: allTbody } = createTableShell();
  allWrap.classList.add('map-all-scroll');
  allInner.append(allWrap);

  const allEmpty = node('p', 'Ingen kontoer passer søket.', 'card-hint map-empty');
  allEmpty.hidden = true;
  allInner.append(allEmpty);

  const unused = review.unused_source_accounts ?? 0;
  if (unused > 0) {
    const unusedText =
      unused === 1
        ? '1 ubrukt standardkonto i filen vises ikke.'
        : `${unused.toLocaleString('nb-NO')} ubrukte standardkontoer i filen vises ikke.`;
    allInner.append(node('p', unusedText, 'card-hint map-footnote'));
  }
  allDetails.append(allInner);
  root.append(allDetails);

  // --- Dirty-state inline save bar ------------------------------------------
  const saveBar = node('div', undefined, 'map-savebar');
  saveBar.hidden = true;
  const saveBarRow = node('div', undefined, 'map-savebar-row');
  saveBarRow.append(node('p', 'Du har ulagrede endringer i kontokoblingen.', 'map-savebar-text'));
  const saveActions = node('div', undefined, 'map-savebar-actions');
  const saveBtn = node('button', 'Oppdater gjennomgang', 'btn btn-primary');
  saveBtn.type = 'button';
  const cancelBtn = node('button', 'Avbryt endringer', 'btn btn-ghost');
  cancelBtn.type = 'button';
  saveActions.append(saveBtn, cancelBtn);
  saveBarRow.append(saveActions);
  const saveStatus = node('p', undefined, 'status');
  saveStatus.hidden = true;
  saveBar.append(saveBarRow, saveStatus);
  root.append(saveBar);

  cancelBtn.addEventListener('click', () => {
    if (saving) return;
    draft = { ...initialDraft };
    openEditor = null;
    setStatus(saveStatus, '');
    syncAll();
  });

  saveBtn.addEventListener('click', () => {
    if (saving) return;
    saving = true;
    saveBtn.disabled = true;
    cancelBtn.disabled = true;
    saveBtn.textContent = 'Oppdaterer …';
    setStatus(saveStatus, '');
    const payload = buildMappingPayload(accounts, draft, kontoplanByNumber ?? undefined);
    void onSave(payload).catch((error: unknown) => {
      saving = false;
      saveBtn.disabled = false;
      cancelBtn.disabled = false;
      saveBtn.textContent = 'Oppdater gjennomgang';
      setStatus(
        saveStatus,
        error instanceof ApiError ? error.message : 'Vi fikk ikke oppdatert kontokoblingen.',
        'error',
      );
    });
  });

  // --- Table rendering helpers ----------------------------------------------
  function renderRowsInto(
    tbody: HTMLTableSectionElement,
    rows: SaftSourceAccount[],
    scope: TableScope,
  ): void {
    const built: HTMLTableRowElement[] = [];
    for (const acc of rows) {
      const eff = effectiveAccountState(acc, draft, initialDraft, kontoplanByNumber ?? undefined);
      const tr = node('tr');
      if (eff.isLocallyEdited) tr.dataset.edited = 'true';

      const sourceTd = node('td', undefined, 'map-cell-source');
      const sourceMain = node('div', undefined, 'map-main');
      sourceMain.append(
        node('span', acc.source_id, 'map-code'),
        node('span', acc.description, 'map-desc'),
      );
      sourceTd.append(sourceMain);
      if (acc.bank_account_number !== null) {
        sourceTd.append(node('div', kontonummer(acc.bank_account_number), 'map-sub map-code'));
      }

      const targetTd = node('td', undefined, 'map-cell-target');
      const targetMain = node('div', undefined, 'map-main');
      targetMain.append(
        node('span', '→', 'map-arrow'),
        node('span', eff.targetNumber, 'map-code'),
        node('span', eff.targetDescription, 'map-desc'),
      );
      const badges = node('div', undefined, 'map-badges');
      appendBadges(badges, acc, eff);
      targetTd.append(targetMain, badges);

      const balTd = node('td', undefined, 'num map-cell-balance');
      appendBalanceCell(balTd, acc);

      const actTd = node('td', undefined, 'map-col-action');
      let editBtn: HTMLButtonElement | null = null;
      const isOpen = openEditor?.scope === scope && openEditor.sourceId === acc.source_id;
      if (mayEdit && acc.locked_reason === null) {
        editBtn = node('button', 'Endre', 'btn btn-ghost btn-small map-edit-btn');
        editBtn.type = 'button';
        editBtn.setAttribute('aria-expanded', String(isOpen));
        editBtn.setAttribute('aria-label', `Endre kontokobling for ${acc.source_id}`);
        editBtn.addEventListener('click', () => {
          if (isOpen) {
            openEditor = null;
            renderTables();
          } else {
            openEditor = { scope, sourceId: acc.source_id };
            void ensureKontoplan();
            renderTables();
          }
        });
        actTd.append(editBtn);
      }

      tr.append(sourceTd, targetTd, balTd, actTd);
      built.push(tr);

      if (isOpen && mayEdit && acc.locked_reason === null) {
        built.push(
          buildMappingEditorRow({
            acc,
            eff,
            draft,
            initialDraft,
            balanceListId,
            pnlListId,
            getKontoplanMap: () => kontoplanByNumber,
            isKontoplanLoading: () => kontoplanLoading,
            registerKontoplanReady: (cb) => {
              onKontoplanLoaded = cb;
            },
            onApply: (nextEntry) => {
              const next = { ...draft };
              if (nextEntry === null) delete next[acc.source_id];
              else next[acc.source_id] = nextEntry;
              draft = next;
              openEditor = null;
              syncAll();
            },
            onReset: () => {
              const next = { ...draft };
              if (eff.isLocallyEdited && Object.hasOwn(initialDraft, acc.source_id)) {
                next[acc.source_id] = { ...initialDraft[acc.source_id]! };
              } else {
                delete next[acc.source_id];
              }
              draft = next;
              openEditor = null;
              syncAll();
            },
            onClose: () => {
              openEditor = null;
              renderTables();
              editBtn?.focus();
            },
          }),
        );
      }
    }
    tbody.replaceChildren(...built);
  }

  function renderAllTable(): void {
    const filtered = accounts.filter((acc) => {
      const eff = effectiveAccountState(acc, draft, initialDraft, kontoplanByNumber ?? undefined);
      if (allFilter === 'changed' && !eff.isLocallyEdited && !eff.isRemapped) return false;
      if (allFilter === 'new' && eff.targetExists) return false;
      if (allFilter === 'locked' && acc.locked_reason === null) return false;
      if (allSearch !== '') {
        const hay =
          `${acc.source_id} ${acc.description} ${eff.targetNumber} ${eff.targetDescription}`.toLowerCase();
        if (!hay.includes(allSearch)) return false;
      }
      return true;
    });
    renderRowsInto(allTbody, filtered, 'all');
    allWrap.hidden = filtered.length === 0;
    allEmpty.hidden = filtered.length > 0;
  }

  function renderTables(): void {
    if (bankTbody !== null && bankIntro !== null) {
      const anySplit = bankGroups.some((group) => isGroupSplit(group, draft));
      bankIntro.textContent = anySplit
        ? 'Filen har flere bankkontoer under samme hovedkonto. Myntos skiller dem til egne bankkontoer så saldo og bilag holdes adskilt.'
        : 'Bankkontoene føres samlet på samme bankkonto. Du kan skille dem ut som egne bankkontoer under.';
      if (bankToggleBtn !== null) {
        bankToggleBtn.textContent = anySplit
          ? bankGroups.length === 1
            ? `Slå alle sammen på ${bankGroups[0]!.base}`
            : 'Slå bankkontoer sammen'
          : 'Skill ut som egne kontoer';
      }
      renderRowsInto(bankTbody, bankAccounts, 'bank');
    }

    if (otherTbody !== null) {
      if (otherToggleBtn !== null) {
        const anyOtherSplit = otherGroups.some((group) => isGroupSplit(group, draft));
        otherToggleBtn.textContent = anyOtherSplit
          ? 'Slå sammen til standard'
          : 'Skill ut som egne kontoer';
      }
      renderRowsInto(otherTbody, otherAccounts, 'other');
    }

    renderAllTable();
  }

  function syncAll(): void {
    renderTables();
    const dirty = hasDraftChanges(
      accounts,
      draft,
      review.account_mappings,
      kontoplanByNumber ?? undefined,
    );
    saveBar.hidden = !dirty;
    onDirtyChange(dirty);
  }

  syncAll();
  container.append(root);
}
