/**
 * Direct ledger account selection for Mottatt (`/innkommende/`).
 *
 * Lets experienced users and accountants book incoming EHF, email, or uploaded
 * documents straight to any active, non-locked NS 4102 account in the company's
 * kontoplan instead of choosing from the simplified cash-flow category list.
 *
 * Includes:
 * - Per-user preference persistence (`app_user.mottak_direct_account` via
 *   `PATCH /api/v1/account/preferences`, mirrored in `localStorage`).
 * - Pure account filtering, class grouping, and default VAT resolution.
 * - A keyboard-accessible searchable combobox controller (`mountMottakAccountPicker`).
 */

import {
  updateAccountPreferences,
  type AccountType,
  type CashFlowType,
  type CompanyCatalogue,
  type Direction,
  type User,
} from './api';
import { show } from './dom';
import { t, translateText } from './i18n';
import { patchCachedSessionUser } from './session';

export type CatalogueAccount = CompanyCatalogue['accounts'][number] & {
  /** True when the account is a standard NS 4102 seed auto-activated on booking (e.g. 8079). */
  standard?: boolean;
};

/**
 * Combine company chart accounts with eligible standard NS 4102 accounts
 * (e.g. `8079 Annen finansinntekt`) that auto-activate on booking, plus
 * optional `1500`/`2400` subledger bridge entries for `/bank/`.
 */
export function allCatalogueDirectAccounts(
  catalogue: CompanyCatalogue | null,
  options: { bankDirection?: Direction | null } = {},
): CatalogueAccount[] {
  if (catalogue === null) return [];
  const merged: CatalogueAccount[] = [];
  const seen = new Set<string>();
  if (options.bankDirection === 'inn') {
    seen.add('1500');
    merged.push({
      number: '1500',
      description: 'Kundefordringer (oppgjør åpen kundesaldo)',
      account_type: 'eiendel',
    });
  } else if (options.bankDirection === 'ut') {
    seen.add('2400');
    merged.push({
      number: '2400',
      description: 'Leverandørgjeld (oppgjør åpen leverandørsaldo)',
      account_type: 'gjeld',
    });
  }
  for (const acc of catalogue.accounts) {
    if (seen.has(acc.number)) continue;
    seen.add(acc.number);
    merged.push(acc);
  }
  for (const acc of catalogue.standard_accounts ?? []) {
    if (seen.has(acc.number)) continue;
    seen.add(acc.number);
    merged.push({ ...acc, standard: true });
  }
  return merged;
}

const DIRECT_ACCOUNT_STORAGE_PREFIX = 'myntos.mottak.direct_account.';
const RECENT_ACCOUNTS_STORAGE_PREFIX = 'myntos.mottak.recent_accounts.';
const MAX_RECENT_ACCOUNTS = 4;

/** Read up to 4 recently used direct account numbers for a company. */
export function readRecentDirectAccounts(companyId: number): string[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = window.localStorage.getItem(`${RECENT_ACCOUNTS_STORAGE_PREFIX}${companyId}`);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === 'string' && /^\d{4}$/.test(item))
      .slice(0, MAX_RECENT_ACCOUNTS);
  } catch {
    return [];
  }
}

/** Record one direct account number at the front of the company's recent list. */
export function rememberRecentDirectAccount(companyId: number, accountNumber: string): void {
  if (typeof window === 'undefined' || !/^\d{4}$/.test(accountNumber)) return;
  try {
    const next = [
      accountNumber,
      ...readRecentDirectAccounts(companyId).filter((num) => num !== accountNumber),
    ].slice(0, MAX_RECENT_ACCOUNTS);
    window.localStorage.setItem(`${RECENT_ACCOUNTS_STORAGE_PREFIX}${companyId}`, JSON.stringify(next));
  } catch {
    // Ignore unavailable storage.
  }
}

const ACCOUNT_TYPE_ORDER: Record<AccountType, number> = {
  kostnad: 0,
  eiendel: 1,
  gjeld: 2,
  egenkapital: 3,
  inntekt: 4,
};

function readLocalDirectAccount(userId: number): boolean | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.localStorage.getItem(`${DIRECT_ACCOUNT_STORAGE_PREFIX}${userId}`);
    if (raw === '1') return true;
    if (raw === '0') return false;
    return null;
  } catch {
    return null;
  }
}

function writeLocalDirectAccount(userId: number, enabled: boolean): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(`${DIRECT_ACCOUNT_STORAGE_PREFIX}${userId}`, enabled ? '1' : '0');
  } catch {
    // Storage disabled or full; server preference remains authoritative.
  }
}

/** Whether the signed-in user has opted into direct account selection in Mottatt. */
export function isMottakDirectAccountEnabled(
  user: Pick<User, 'id' | 'mottak_direct_account'> | null | undefined,
): boolean {
  if (user == null) return false;
  if (typeof user.mottak_direct_account === 'boolean') {
    return user.mottak_direct_account;
  }
  return readLocalDirectAccount(user.id) ?? false;
}

/** Persist the user's direct-account preference across browsers and devices. */
export async function saveMottakDirectAccountPreference(
  user: Pick<User, 'id' | 'mottak_direct_account'> | null | undefined,
  enabled: boolean,
  options: { throwOnError?: boolean } = {},
): Promise<boolean> {
  const previous = user != null ? isMottakDirectAccountEnabled(user) : !enabled;
  if (user != null) {
    writeLocalDirectAccount(user.id, enabled);
    patchCachedSessionUser({ mottak_direct_account: enabled });
  }
  try {
    const saved = await updateAccountPreferences({ mottak_direct_account: enabled });
    if (user != null) {
      writeLocalDirectAccount(user.id, saved.mottak_direct_account);
      patchCachedSessionUser({ mottak_direct_account: saved.mottak_direct_account });
    }
    return saved.mottak_direct_account;
  } catch (error: unknown) {
    if (options.throwOnError === true) {
      if (user != null) {
        writeLocalDirectAccount(user.id, previous);
        patchCachedSessionUser({ mottak_direct_account: previous });
      }
      throw error;
    }
    return enabled;
  }
}

/** Return active chart accounts eligible for the current Mottatt booking mode. */
export function eligibleDirectAccounts(
  accounts: readonly CatalogueAccount[],
  options: { allowIncome: boolean },
): CatalogueAccount[] {
  return accounts
    .filter((acc) => options.allowIncome || acc.account_type !== 'inntekt')
    .slice()
    .sort((a, b) => {
      const groupDiff = ACCOUNT_TYPE_ORDER[a.account_type] - ACCOUNT_TYPE_ORDER[b.account_type];
      if (groupDiff !== 0) return groupDiff;
      return a.number.localeCompare(b.number, 'nb');
    });
}

/** Filter and rank accounts: exact number, number prefix, then description match. */
export function filterDirectAccounts(
  accounts: readonly CatalogueAccount[],
  rawQuery: string,
): CatalogueAccount[] {
  const query = rawQuery.trim().toLowerCase();
  if (query === '') return [...accounts];

  const exactNum: CatalogueAccount[] = [];
  const prefixNum: CatalogueAccount[] = [];
  const descMatch: CatalogueAccount[] = [];

  for (const acc of accounts) {
    const num = acc.number.toLowerCase();
    const desc = acc.description.toLowerCase();
    const enDesc = translateText(acc.description).toLowerCase();
    const combined = `${num} ${desc}`;
    const enCombined = `${num} ${enDesc}`;

    if (num === query) {
      exactNum.push(acc);
    } else if (num.startsWith(query)) {
      prefixNum.push(acc);
    } else if (
      desc.includes(query) ||
      enDesc.includes(query) ||
      combined.includes(query) ||
      enCombined.includes(query)
    ) {
      descMatch.push(acc);
    }
  }
  return [...exactNum, ...prefixNum, ...descMatch];
}

/** Format one account option as displayed in the input and listbox. */
export function formatAccountChoice(account: CatalogueAccount): string {
  return `${account.number} ${translateText(account.description)}`;
}

/** Resolve an exact 4-digit number or formatted `"6600 Description"` input string. */
export function resolveAccountInput(
  accounts: readonly CatalogueAccount[],
  rawValue: string,
): CatalogueAccount | null {
  const trimmed = rawValue.trim();
  if (trimmed === '') return null;
  const leading = trimmed.split(/\s+/, 1)[0] ?? '';
  const byExactNum = accounts.find((acc) => acc.number === trimmed);
  if (byExactNum !== undefined) return byExactNum;

  const byFormatted = accounts.find(
    (acc) =>
      `${acc.number} ${acc.description}`.toLowerCase() === trimmed.toLowerCase() ||
      formatAccountChoice(acc).toLowerCase() === trimmed.toLowerCase(),
  );
  if (byFormatted !== undefined) return byFormatted;

  if (/^\d{4}$/.test(leading)) {
    const byLeading = accounts.find((acc) => acc.number === leading);
    if (byLeading !== undefined) return byLeading;
  }
  return null;
}

/** Which VAT side (`inn` output or `ut` input/reverse-charge) applies to a direct account. */
export function booksAsForDirectAccount(account: CatalogueAccount): Direction {
  return account.account_type === 'inntekt' ? 'inn' : 'ut';
}

/** Human-readable group header for one account type. */
export function accountGroupLabel(accountType: AccountType): string {
  switch (accountType) {
    case 'kostnad':
      return t('Kostnader', 'Expenses');
    case 'eiendel':
      return t('Eiendeler', 'Assets');
    case 'gjeld':
      return t('Gjeld', 'Liabilities');
    case 'egenkapital':
      return t('Egenkapital', 'Equity');
    case 'inntekt':
      return t('Inntekter', 'Income');
  }
}

/** Suggest a sensible default VAT code when a user picks a direct account. */
export function defaultTaxCodeForDirectAccount(
  account: CatalogueAccount,
  catalogue: CompanyCatalogue,
  options: { isCreditNote: boolean },
): string {
  if (account.number === '1500' || account.number === '2400') return '0';
  const wantedBooksAs = booksAsForDirectAccount(account);
  const matching = catalogue.types.find(
    (entry) =>
      entry.account_number === account.number &&
      entry.books_as === wantedBooksAs &&
      (options.isCreditNote ? entry.reverses !== null : entry.reverses === null),
  );
  if (matching !== undefined) return matching.default_tax_code;

  if (!catalogue.vat_registered) return '0';
  if (account.account_type === 'gjeld' || account.account_type === 'egenkapital') return '0';
  if (account.number.startsWith('5') || account.number.startsWith('8')) return '0';
  if (account.account_type === 'inntekt') {
    return account.number.startsWith('30') ? '3' : '0';
  }
  return '1';
}

/** Find a matching catalogue category when switching from direct account back to category mode. */
export function matchingCategoryForAccount(
  account: CatalogueAccount,
  types: readonly CashFlowType[],
  options: { isCreditNote: boolean },
): CashFlowType | null {
  const wantedBooksAs = booksAsForDirectAccount(account);
  const exact = types.find(
    (entry) =>
      entry.account_number === account.number &&
      entry.books_as === wantedBooksAs &&
      (options.isCreditNote ? entry.reverses !== null : entry.reverses === null),
  );
  if (exact !== undefined) return exact;
  const fallbackCode =
    account.account_type === 'inntekt'
      ? 'annen_inntekt'
      : account.account_type === 'eiendel'
        ? options.isCreditNote
          ? 'refusjon_driftsmiddel'
          : 'driftsmiddel'
        : account.account_type === 'gjeld'
          ? 'avdrag_lan'
          : account.account_type === 'egenkapital'
            ? 'privatuttak'
            : options.isCreditNote
              ? 'refusjon_annen_kostnad'
              : 'annen_kostnad';
  return types.find((entry) => entry.code === fallbackCode) ?? null;
}

export interface MottakAccountPickerController {
  setAccounts: (accounts: readonly CatalogueAccount[]) => { clearedIncompatible: boolean };
  selectByNumber: (accountNumber: string | null, options?: { silent?: boolean }) => boolean;
  getSelectedAccount: () => CatalogueAccount | null;
  getRawInput: () => string;
  close: () => void;
  isOpen: () => boolean;
  focus: () => void;
  refreshLabels: () => void;
  destroy: () => void;
}

/** Mount a searchable NS 4102 account combobox inside a Mottatt booking form. */
export function mountMottakAccountPicker(options: {
  container: HTMLElement;
  input: HTMLInputElement;
  toggleBtn: HTMLButtonElement;
  listbox: HTMLUListElement;
  getRecentAccountNumbers?: () => readonly string[];
  onSelect: (account: CatalogueAccount | null) => void;
  /** Optional abort signal to detach document and element listeners on unmount/re-render. */
  signal?: AbortSignal;
}): MottakAccountPickerController {
  const { container, input, toggleBtn, listbox, getRecentAccountNumbers, onSelect, signal } =
    options;
  const listenerAbort = new AbortController();
  const listenerOpts = { signal: listenerAbort.signal };
  if (signal !== undefined) {
    if (signal.aborted) {
      listenerAbort.abort();
    } else {
      signal.addEventListener('abort', () => listenerAbort.abort(), {
        once: true,
        signal: listenerAbort.signal,
      });
    }
  }
  let available: CatalogueAccount[] = [];
  let renderedOptions: CatalogueAccount[] = [];
  let selected: CatalogueAccount | null = null;
  let activeIndex = -1;

  const isOpen = (): boolean => !listbox.hidden;

  const setExpanded = (open: boolean): void => {
    show(listbox, open);
    input.setAttribute('aria-expanded', String(open));
    toggleBtn.setAttribute('aria-expanded', String(open));
  };

  const close = (): void => {
    activeIndex = -1;
    input.removeAttribute('aria-activedescendant');
    setExpanded(false);
  };

  const highlight = (nextIndex: number): void => {
    const items = listbox.querySelectorAll<HTMLLIElement>('li[role="option"]');
    if (items.length === 0) {
      activeIndex = -1;
      input.removeAttribute('aria-activedescendant');
      return;
    }
    activeIndex = Math.max(0, Math.min(nextIndex, items.length - 1));
    items.forEach((item, idx) => {
      const active = idx === activeIndex;
      item.dataset.active = String(active);
      if (active) {
        input.setAttribute('aria-activedescendant', item.id);
        item.scrollIntoView({ block: 'nearest' });
      }
    });
  };

  const commit = (account: CatalogueAccount | null, silent = false): void => {
    selected = account;
    input.value = account !== null ? formatAccountChoice(account) : '';
    close();
    if (!silent) onSelect(account);
  };

  const appendFooterLink = (): void => {
    const footer = document.createElement('li');
    footer.className = 'account-combo-footer';
    footer.setAttribute('role', 'presentation');
    const link = document.createElement('a');
    link.href = '/kontoplan/';
    link.textContent = t(
      'Mangler en konto? Legg til i kontoplanen →',
      'Missing an account? Add in chart of accounts →',
    );
    // Keep the listbox mounted on mousedown so clicking the link navigates
    // instead of being swallowed by input blur hiding the listbox first.
    link.addEventListener(
      'mousedown',
      (event) => {
        event.preventDefault();
      },
      listenerOpts,
    );
    link.addEventListener(
      'blur',
      (event) => {
        if (event.relatedTarget instanceof Node && container.contains(event.relatedTarget)) return;
        close();
      },
      listenerOpts,
    );
    footer.append(link);
    listbox.append(footer);
  };

  const renderOptions = (query: string): void => {
    const filtered = filterDirectAccounts(available, query);
    listbox.replaceChildren();
    renderedOptions = [];
    activeIndex = -1;
    input.removeAttribute('aria-activedescendant');

    if (filtered.length === 0) {
      const empty = document.createElement('li');
      empty.className = 'account-combo-empty';
      empty.setAttribute('role', 'presentation');
      empty.textContent = t(
        'Ingen kontoer i kontoplanen passer med søket.',
        'No accounts in the chart of accounts match the search.',
      );
      listbox.append(empty);
      appendFooterLink();
      setExpanded(true);
      return;
    }

    const addOption = (acc: CatalogueAccount): void => {
      const idx = renderedOptions.length;
      renderedOptions.push(acc);
      const li = document.createElement('li');
      li.id = `${listbox.id}-opt-${idx}`;
      li.className = 'account-combo-option';
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', String(selected?.number === acc.number));
      li.dataset.number = acc.number;

      const numSpan = document.createElement('span');
      numSpan.className = 'account-combo-num';
      numSpan.textContent = acc.number;

      const descSpan = document.createElement('span');
      descSpan.className = 'account-combo-desc';
      descSpan.textContent = translateText(acc.description);

      li.append(numSpan, descSpan);
      li.addEventListener('mousedown', (event) => {
        // Prevent input blur before selection commits.
        event.preventDefault();
        commit(acc, false);
      });
      listbox.append(li);
    };

    const showGroups = query.trim() === '';
    if (showGroups && getRecentAccountNumbers !== undefined) {
      const recentNumbers = getRecentAccountNumbers();
      const recentAccounts = recentNumbers
        .map((num) => available.find((acc) => acc.number === num))
        .filter((acc): acc is CatalogueAccount => acc !== undefined);
      if (recentAccounts.length > 0) {
        const recentHeader = document.createElement('li');
        recentHeader.className = 'account-combo-group';
        recentHeader.setAttribute('role', 'presentation');
        recentHeader.textContent = t('Sist brukt', 'Recently used');
        listbox.append(recentHeader);
        for (const acc of recentAccounts) addOption(acc);
      }
    }

    let lastType: AccountType | null = null;
    for (const acc of filtered) {
      if (showGroups && acc.account_type !== lastType) {
        lastType = acc.account_type;
        const header = document.createElement('li');
        header.className = 'account-combo-group';
        header.setAttribute('role', 'presentation');
        header.textContent = accountGroupLabel(acc.account_type);
        listbox.append(header);
      }
      addOption(acc);
    }

    appendFooterLink();
    setExpanded(true);
    const currentIdx =
      selected !== null
        ? renderedOptions.findIndex((item) => item.number === selected?.number)
        : 0;
    highlight(currentIdx >= 0 ? currentIdx : 0);
  };

  input.addEventListener(
    'focus',
    () => {
      // Select full text so typing a new 4-digit account number replaces cleanly.
      input.select();
      renderOptions('');
    },
    listenerOpts,
  );

  input.addEventListener(
    'input',
    () => {
      const exact = resolveAccountInput(available, input.value);
      if (exact === null) {
        selected = null;
      }
      renderOptions(input.value);
    },
    listenerOpts,
  );

  input.addEventListener(
    'keydown',
    (event) => {
      if (event.key === 'Escape') {
        if (isOpen()) {
          event.preventDefault();
          event.stopPropagation();
          if (selected !== null) {
            input.value = formatAccountChoice(selected);
          }
          close();
        }
        return;
      }
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        if (!isOpen()) {
          renderOptions('');
        } else {
          highlight(activeIndex < renderedOptions.length - 1 ? activeIndex + 1 : 0);
        }
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        if (!isOpen()) {
          renderOptions('');
        } else {
          highlight(activeIndex > 0 ? activeIndex - 1 : renderedOptions.length - 1);
        }
        return;
      }
      if (event.key === 'Enter' && isOpen()) {
        event.preventDefault();
        const chosen =
          activeIndex >= 0 && activeIndex < renderedOptions.length
            ? renderedOptions[activeIndex]
            : resolveAccountInput(available, input.value);
        if (chosen !== null) {
          commit(chosen, false);
        }
      }
    },
    listenerOpts,
  );

  input.addEventListener(
    'blur',
    (event) => {
      if (event.relatedTarget instanceof Node && container.contains(event.relatedTarget)) {
        return;
      }
      const resolved = resolveAccountInput(available, input.value);
      if (resolved !== null) {
        const changed = selected?.number !== resolved.number;
        selected = resolved;
        input.value = formatAccountChoice(resolved);
        close();
        if (changed) onSelect(resolved);
        return;
      }
      if (input.value.trim() === '') {
        const hadSelection = selected !== null;
        selected = null;
        close();
        if (hadSelection) onSelect(null);
        return;
      }
      close();
    },
    listenerOpts,
  );

  toggleBtn.addEventListener(
    'mousedown',
    (event) => {
      event.preventDefault();
      if (isOpen()) {
        close();
      } else {
        input.focus();
        renderOptions('');
      }
    },
    listenerOpts,
  );

  document.addEventListener(
    'click',
    (event) => {
      if (event.target instanceof Node && !container.contains(event.target) && isOpen()) {
        close();
      }
    },
    listenerOpts,
  );

  return {
    setAccounts(accounts: readonly CatalogueAccount[]): { clearedIncompatible: boolean } {
      available = [...accounts];
      if (selected !== null) {
        const stillThere = available.find((acc) => acc.number === selected?.number) ?? null;
        if (stillThere === null) {
          selected = null;
          input.value = '';
          close();
          return { clearedIncompatible: true };
        }
        selected = stillThere;
        input.value = formatAccountChoice(stillThere);
      }
      return { clearedIncompatible: false };
    },
    selectByNumber(accountNumber: string | null, opts?: { silent?: boolean }): boolean {
      const silent = opts?.silent ?? false;
      if (accountNumber === null || accountNumber.trim() === '') {
        commit(null, silent);
        return false;
      }
      const match = available.find((acc) => acc.number === accountNumber.trim()) ?? null;
      if (match === null) return false;
      commit(match, silent);
      return true;
    },
    getSelectedAccount(): CatalogueAccount | null {
      if (selected !== null) return selected;
      const resolved = resolveAccountInput(available, input.value);
      if (resolved !== null) {
        selected = resolved;
        input.value = formatAccountChoice(resolved);
        return resolved;
      }
      return null;
    },
    getRawInput(): string {
      return input.value.trim();
    },
    close,
    isOpen,
    focus(): void {
      input.focus();
    },
    refreshLabels(): void {
      if (selected !== null) {
        input.value = formatAccountChoice(selected);
      }
      if (isOpen()) {
        renderOptions('');
      }
    },
    destroy(): void {
      close();
      listenerAbort.abort();
    },
  };
}
