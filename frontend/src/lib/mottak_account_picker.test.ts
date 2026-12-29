import { afterEach, describe, expect, it, vi } from 'vitest';

import type { CashFlowType, CompanyCatalogue } from './api';
import {
  booksAsForDirectAccount,
  defaultTaxCodeForDirectAccount,
  eligibleDirectAccounts,
  filterDirectAccounts,
  isMottakDirectAccountEnabled,
  matchingCategoryForAccount,
  mountMottakAccountPicker,
  resolveAccountInput,
  type CatalogueAccount,
} from './mottak_account_picker';

const SAMPLE_ACCOUNTS: CatalogueAccount[] = [
  { number: '3000', description: 'Salgsinntekt, avgiftspliktig', account_type: 'inntekt' },
  { number: '3200', description: 'Salgsinntekt, unntatt mva', account_type: 'inntekt' },
  { number: '2060', description: 'Privatuttak', account_type: 'egenkapital' },
  { number: '2220', description: 'Gjeld til kredittinstitusjoner', account_type: 'gjeld' },
  { number: '1250', description: 'Inventar', account_type: 'eiendel' },
  { number: '6600', description: 'Reparasjon og vedlikehold bygninger', account_type: 'kostnad' },
  { number: '6800', description: 'Kontorrekvisita', account_type: 'kostnad' },
  { number: '5910', description: 'Kantinemat', account_type: 'kostnad' },
  { number: '8150', description: 'Annen rentekostnad', account_type: 'kostnad' },
];

const SAMPLE_TYPES: CashFlowType[] = [
  {
    code: 'kontor',
    label: 'Kontorutstyr og rekvisita',
    direction: 'ut',
    account_number: '6800',
    default_tax_code: '1',
    note: '',
    reverses: null,
    books_as: 'ut',
  },
  {
    code: 'refusjon_kontor',
    label: 'Refusjon kontorutstyr',
    direction: 'inn',
    account_number: '6800',
    default_tax_code: '1',
    note: '',
    reverses: 'kontor',
    books_as: 'ut',
  },
  {
    code: 'annen_kostnad',
    label: 'Annen driftskostnad',
    direction: 'ut',
    account_number: '7790',
    default_tax_code: '1',
    note: '',
    reverses: null,
    books_as: 'ut',
  },
  {
    code: 'refusjon_annen_kostnad',
    label: 'Refusjon annen driftskostnad',
    direction: 'inn',
    account_number: '7790',
    default_tax_code: '1',
    note: '',
    reverses: 'annen_kostnad',
    books_as: 'ut',
  },
  {
    code: 'driftsmiddel',
    label: 'Kjøp av utstyr og driftsmidler',
    direction: 'ut',
    account_number: '1250',
    default_tax_code: '1',
    note: '',
    reverses: null,
    books_as: 'ut',
  },
  {
    code: 'avdrag_lan',
    label: 'Avdrag på lån',
    direction: 'ut',
    account_number: '2220',
    default_tax_code: '0',
    note: '',
    reverses: null,
    books_as: 'ut',
  },
  {
    code: 'privatuttak',
    label: 'Privatuttak',
    direction: 'ut',
    account_number: '2060',
    default_tax_code: '0',
    note: '',
    reverses: null,
    books_as: 'ut',
  },
  {
    code: 'annen_inntekt',
    label: 'Annen inntekt',
    direction: 'inn',
    account_number: '3900',
    default_tax_code: '0',
    note: '',
    reverses: null,
    books_as: 'inn',
  },
];

function makeCatalogue(vatRegistered: boolean): CompanyCatalogue {
  return {
    types: SAMPLE_TYPES.map((entry) => ({
      ...entry,
      default_tax_code: vatRegistered ? entry.default_tax_code : '0',
    })),
    tax_codes: [],
    max_attachment_bytes: 10_000_000,
    vat_registered: vatRegistered,
    vat_registered_from: null,
    vat_registered_until: null,
    accounts: SAMPLE_ACCOUNTS,
    segments: [],
  };
}

describe('eligibleDirectAccounts', () => {
  it('excludes income accounts when allowIncome is false and groups by account class', () => {
    const out = eligibleDirectAccounts(SAMPLE_ACCOUNTS, { allowIncome: false });
    expect(out.map((a) => a.number)).toEqual([
      '5910',
      '6600',
      '6800',
      '8150',
      '1250',
      '2220',
      '2060',
    ]);
  });

  it('includes income accounts last when allowIncome is true', () => {
    const out = eligibleDirectAccounts(SAMPLE_ACCOUNTS, { allowIncome: true });
    expect(out.slice(-2).map((a) => a.number)).toEqual(['3000', '3200']);
  });
});

describe('filterDirectAccounts', () => {
  it('ranks exact number match ahead of prefix and description matches', () => {
    const accounts: CatalogueAccount[] = [
      { number: '7790', description: 'Se konto 6600', account_type: 'kostnad' },
      { number: '6605', description: 'Vedlikehold 6600 annet', account_type: 'kostnad' },
      { number: '6600', description: 'Vedlikehold bygninger', account_type: 'kostnad' },
    ];
    expect(filterDirectAccounts(accounts, '6600').map((a) => a.number)).toEqual([
      '6600',
      '7790',
      '6605',
    ]);
    expect(filterDirectAccounts(accounts, '660').map((a) => a.number)).toEqual([
      '6605',
      '6600',
      '7790',
    ]);
  });

  it('matches case-insensitively on description and combined number+description', () => {
    const matches = filterDirectAccounts(SAMPLE_ACCOUNTS, 'VEDLIKEHOLD');
    expect(matches.map((a) => a.number)).toEqual(['6600']);

    const combined = filterDirectAccounts(SAMPLE_ACCOUNTS, '6800 kontor');
    expect(combined.map((a) => a.number)).toEqual(['6800']);
  });
});

describe('resolveAccountInput', () => {
  it('resolves a bare 4-digit number, formatted choice, or leading 4-digit code', () => {
    expect(resolveAccountInput(SAMPLE_ACCOUNTS, '6600')?.number).toBe('6600');
    expect(resolveAccountInput(SAMPLE_ACCOUNTS, '6800 Kontorrekvisita')?.number).toBe('6800');
    expect(resolveAccountInput(SAMPLE_ACCOUNTS, '6600 custom suffix')?.number).toBe('6600');
    expect(resolveAccountInput(SAMPLE_ACCOUNTS, '9999')).toBeNull();
    expect(resolveAccountInput(SAMPLE_ACCOUNTS, '')).toBeNull();
  });
});

describe('defaultTaxCodeForDirectAccount', () => {
  it('uses exact category default when available and applies sensible fallbacks otherwise', () => {
    const vatCat = makeCatalogue(true);
    const noVatCat = makeCatalogue(false);

    const acc6800 = SAMPLE_ACCOUNTS.find((a) => a.number === '6800')!;
    const acc6600 = SAMPLE_ACCOUNTS.find((a) => a.number === '6600')!;
    const acc5910 = SAMPLE_ACCOUNTS.find((a) => a.number === '5910')!;
    const acc8150 = SAMPLE_ACCOUNTS.find((a) => a.number === '8150')!;
    const acc2220 = SAMPLE_ACCOUNTS.find((a) => a.number === '2220')!;
    const acc3000 = SAMPLE_ACCOUNTS.find((a) => a.number === '3000')!;
    const acc3200 = SAMPLE_ACCOUNTS.find((a) => a.number === '3200')!;

    expect(defaultTaxCodeForDirectAccount(acc6800, vatCat, { isCreditNote: false })).toBe('1');
    expect(defaultTaxCodeForDirectAccount(acc6600, vatCat, { isCreditNote: false })).toBe('1');
    expect(defaultTaxCodeForDirectAccount(acc5910, vatCat, { isCreditNote: false })).toBe('0');
    expect(defaultTaxCodeForDirectAccount(acc8150, vatCat, { isCreditNote: false })).toBe('0');
    expect(defaultTaxCodeForDirectAccount(acc2220, vatCat, { isCreditNote: false })).toBe('0');
    expect(defaultTaxCodeForDirectAccount(acc3000, vatCat, { isCreditNote: false })).toBe('3');
    expect(defaultTaxCodeForDirectAccount(acc3200, vatCat, { isCreditNote: false })).toBe('0');

    expect(defaultTaxCodeForDirectAccount(acc6600, noVatCat, { isCreditNote: false })).toBe('0');
    expect(defaultTaxCodeForDirectAccount(acc3000, noVatCat, { isCreditNote: false })).toBe('0');
  });
});

describe('matchingCategoryForAccount & booksAsForDirectAccount', () => {
  it('maps direct accounts back to exact or class-appropriate categories', () => {
    const acc6800 = SAMPLE_ACCOUNTS.find((a) => a.number === '6800')!;
    const acc6600 = SAMPLE_ACCOUNTS.find((a) => a.number === '6600')!;
    const acc1250 = SAMPLE_ACCOUNTS.find((a) => a.number === '1250')!;
    const acc3000 = SAMPLE_ACCOUNTS.find((a) => a.number === '3000')!;

    expect(booksAsForDirectAccount(acc6800)).toBe('ut');
    expect(booksAsForDirectAccount(acc3000)).toBe('inn');

    expect(matchingCategoryForAccount(acc6800, SAMPLE_TYPES, { isCreditNote: false })?.code).toBe(
      'kontor',
    );
    expect(matchingCategoryForAccount(acc6800, SAMPLE_TYPES, { isCreditNote: true })?.code).toBe(
      'refusjon_kontor',
    );
    expect(matchingCategoryForAccount(acc6600, SAMPLE_TYPES, { isCreditNote: false })?.code).toBe(
      'annen_kostnad',
    );
    expect(matchingCategoryForAccount(acc6600, SAMPLE_TYPES, { isCreditNote: true })?.code).toBe(
      'refusjon_annen_kostnad',
    );
    expect(matchingCategoryForAccount(acc1250, SAMPLE_TYPES, { isCreditNote: false })?.code).toBe(
      'driftsmiddel',
    );
    expect(matchingCategoryForAccount(acc3000, SAMPLE_TYPES, { isCreditNote: false })?.code).toBe(
      'annen_inntekt',
    );
  });
});

describe('isMottakDirectAccountEnabled', () => {
  it('prefers the server-backed boolean and defaults to false when signed out', () => {
    expect(isMottakDirectAccountEnabled(null)).toBe(false);
    expect(isMottakDirectAccountEnabled({ id: 1, mottak_direct_account: true })).toBe(true);
    expect(isMottakDirectAccountEnabled({ id: 1, mottak_direct_account: false })).toBe(false);
  });
});

interface FakeEl {
  tagName: string;
  id: string;
  className: string;
  href: string;
  value: string;
  textContent: string;
  hidden: boolean;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: FakeEl[];
  listeners: Map<string, Set<(ev: unknown) => void>>;
  append: (...nodes: FakeEl[]) => void;
  replaceChildren: (...nodes: FakeEl[]) => void;
  setAttribute: (name: string, val: string) => void;
  removeAttribute: (name: string) => void;
  addEventListener: (
    type: string,
    fn: (ev: unknown) => void,
    opts?: { signal?: AbortSignal },
  ) => void;
  dispatch: (type: string, ev?: Record<string, unknown>) => void;
  querySelectorAll: (sel: string) => FakeEl[];
  contains: (node: unknown) => boolean;
  focus: () => void;
  select: () => void;
  scrollIntoView: () => void;
}

class FakeNodeBase {}

function makeFakeEl(tag: string, id = ''): FakeEl {
  const el = Object.assign(new FakeNodeBase(), {
    tagName: tag.toUpperCase(),
    id,
    className: '',
    href: '',
    value: '',
    textContent: '',
    hidden: false,
    dataset: {} as Record<string, string>,
    attributes: {} as Record<string, string>,
    children: [] as FakeEl[],
    listeners: new Map<string, Set<(ev: unknown) => void>>(),
    append(...nodes: FakeEl[]) {
      el.children.push(...nodes);
    },
    replaceChildren(...nodes: FakeEl[]) {
      el.children = [...nodes];
    },
    setAttribute(name: string, val: string) {
      el.attributes[name] = val;
    },
    removeAttribute(name: string) {
      delete el.attributes[name];
    },
    addEventListener(type: string, fn: (ev: unknown) => void, opts?: { signal?: AbortSignal }) {
      if (opts?.signal?.aborted) return;
      let set = el.listeners.get(type);
      if (!set) {
        set = new Set();
        el.listeners.set(type, set);
      }
      set.add(fn);
      opts?.signal?.addEventListener('abort', () => {
        set?.delete(fn);
      });
    },
    dispatch(type: string, ev: Record<string, unknown> = {}) {
      for (const fn of [...(el.listeners.get(type) ?? [])]) {
        fn({ preventDefault: vi.fn(), stopPropagation: vi.fn(), ...ev });
      }
    },
    querySelectorAll(sel: string): FakeEl[] {
      const out: FakeEl[] = [];
      const walk = (n: FakeEl): void => {
        if (sel === 'li[role="option"]' && n.tagName === 'LI' && n.attributes.role === 'option') {
          out.push(n);
        }
        for (const c of n.children) walk(c);
      };
      walk(el);
      return out;
    },
    contains(node: unknown): boolean {
      if (node === el) return true;
      return el.children.some((c) => c.contains(node));
    },
    focus: vi.fn(),
    select: vi.fn(),
    scrollIntoView: vi.fn(),
  });
  return el;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('mountMottakAccountPicker lifecycle & footer link', () => {
  it('detaches document click and element listeners when signal aborts or destroy() is called', () => {
    const docListeners = new Set<(ev: unknown) => void>();
    vi.stubGlobal('Node', FakeNodeBase);
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      createElement: (tag: string) => makeFakeEl(tag),
      addEventListener: (
        type: string,
        fn: (ev: unknown) => void,
        opts?: { signal?: AbortSignal },
      ) => {
        if (type !== 'click' || opts?.signal?.aborted) return;
        docListeners.add(fn);
        opts?.signal?.addEventListener('abort', () => {
          docListeners.delete(fn);
        });
      },
    });

    const container = makeFakeEl('div');
    const input = makeFakeEl('input');
    const toggleBtn = makeFakeEl('button');
    const listbox = makeFakeEl('ul', 'acc-list');
    listbox.hidden = true;
    container.append(input, toggleBtn, listbox);

    const renderAbort = new AbortController();
    const picker = mountMottakAccountPicker({
      container: container as unknown as HTMLElement,
      input: input as unknown as HTMLInputElement,
      toggleBtn: toggleBtn as unknown as HTMLButtonElement,
      listbox: listbox as unknown as HTMLUListElement,
      onSelect: vi.fn(),
      signal: renderAbort.signal,
    });
    picker.setAccounts(SAMPLE_ACCOUNTS);

    expect(docListeners.size).toBe(1);
    expect(input.listeners.get('focus')?.size).toBe(1);

    // Open dropdown, verify footer link keeps listbox alive on mousedown and blur-into-container
    input.dispatch('focus');
    expect(picker.isOpen()).toBe(true);
    const footerLi = listbox.children.find((c) => c.className === 'account-combo-footer');
    const footerLink = footerLi?.children[0];
    expect(footerLink?.href).toBe('/kontoplan/');
    const mdPrevent = vi.fn();
    footerLink?.dispatch('mousedown', { preventDefault: mdPrevent });
    expect(mdPrevent).toHaveBeenCalledTimes(1);
    input.dispatch('blur', { relatedTarget: footerLink });
    expect(picker.isOpen()).toBe(true);

    // Aborting the caller's signal detaches document and input listeners cleanly
    renderAbort.abort();
    expect(docListeners.size).toBe(0);
    expect(input.listeners.get('focus')?.size).toBe(0);

    // destroy() also closes and detaches listeners when no external signal is passed
    const picker2 = mountMottakAccountPicker({
      container: container as unknown as HTMLElement,
      input: input as unknown as HTMLInputElement,
      toggleBtn: toggleBtn as unknown as HTMLButtonElement,
      listbox: listbox as unknown as HTMLUListElement,
      onSelect: vi.fn(),
    });
    picker2.setAccounts(SAMPLE_ACCOUNTS);
    expect(docListeners.size).toBe(1);
    input.dispatch('focus');
    expect(picker2.isOpen()).toBe(true);
    picker2.destroy();
    expect(picker2.isOpen()).toBe(false);
    expect(docListeners.size).toBe(0);
  });
});
