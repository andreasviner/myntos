import { afterEach, describe, expect, it, vi } from 'vitest';

import type { BankAccount, Company } from './api';
import {
  buildKidPreviewRows,
  mountKidSettingsEditor,
  openKidSettingsDialog,
  readKidSettingsSelection,
  resolveInitialBankAccount,
  summarizeAccountKidSettings,
} from './ocr_kid_settings';
import { activeCompanyId, clearActiveCompany, setActiveCompany } from './tenant';

function makeAccount(overrides: Partial<BankAccount> = {}): BankAccount {
  return {
    id: 1,
    account: '15203491244',
    label: 'Driftskonto',
    iban: null,
    bic: null,
    is_primary: true,
    ocr_enabled: false,
    ocr_kid_format: 'dato_faktura',
    ocr_kid_length: null,
    ocr_kid_modulus: 'mod10',
    ...overrides,
  };
}

function makeCompany(bankAccounts: BankAccount[]): Company {
  return {
    id: 7,
    name: 'Testbedrift AS',
    orgnr: '999888777',
    is_private: false,
    vat_registered: true,
    vat_registered_from: null,
    in_foretaksregisteret: true,
    organisation_form: 'AS',
    vat_term_kind: 'standard',
    vat_term_months: 2,
    vat_meldinger_type: 'alminnelig',
    address_street: null,
    address_postal_code: null,
    address_city: null,
    bank_accounts: bankAccounts,
    verified: true,
    role: 'owner',
    permissions: ['organization:manage', 'ledger:read', 'ledger:write'],
    organization_id: 1,
    has_logo: false,
    logo_layout: 'standard',
    invoice_pdf_style: 'standard',
  } as unknown as Company;
}

describe('ocr_kid_settings helpers', () => {
  it('resolves preferred bank account, falling back to primary then first', () => {
    const primary = makeAccount({ id: 10, is_primary: true });
    const secondary = makeAccount({ id: 20, account: '15209988776', is_primary: false });
    const company = makeCompany([secondary, primary]);

    expect(resolveInitialBankAccount(company, 20)?.id).toBe(20);
    expect(resolveInitialBankAccount(company, 999)?.id).toBe(10);
    expect(resolveInitialBankAccount(company, null)?.id).toBe(10);
    expect(resolveInitialBankAccount(makeCompany([]), null)).toBeNull();
  });

  it('builds deduplicated preview rows honoring fixed length and upcoming invoice number', () => {
    const rows = buildKidPreviewRows({
      nextDocumentNumber: '42',
      issueDate: '2026-12-13',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod10',
    });

    // Next invoice 42 deduplicates against sample 42, leaving 2 distinct rows (42 and 1000).
    expect(rows).toHaveLength(2);
    expect(rows[0]!.label).toBe('Neste faktura (42)');
    expect(rows[0]!.length).toBe(10);
    expect(rows[0]!.kid.startsWith('202600042')).toBe(true);
    expect(rows[1]!.label).toBe('Faktura 1 000');
    expect(rows[1]!.length).toBe(10);
    expect(rows[1]!.kid.startsWith('202601000')).toBe(true);
  });

  it('threads configured invoice prefix through buildKidPreviewRows for digit-bearing prefixes', () => {
    const withPrefix = buildKidPreviewRows({
      nextDocumentNumber: 'B2B10001',
      prefix: 'B2B1',
      issueDate: '2026-12-13',
      format: 'dato_faktura',
      length: null,
      modulus: 'mod10',
    });
    const plainOne = buildKidPreviewRows({
      nextDocumentNumber: '1',
      issueDate: '2026-12-13',
      format: 'dato_faktura',
      length: null,
      modulus: 'mod10',
    });
    expect(withPrefix[0]!.label).toBe('Neste faktura (B2B10001)');
    expect(withPrefix[0]!.kid).toBe(plainOne[0]!.kid);
  });

  it('summarizes account KID state clearly without em dashes', () => {
    const active = makeAccount({
      ocr_enabled: true,
      ocr_kid_format: 'aar_faktura',
      ocr_kid_length: 10,
      ocr_kid_modulus: 'mod10',
    });
    const text = summarizeAccountKidSettings(active);
    expect(text).toContain('1520.34.91244');
    expect(text).toContain('OCR aktiv');
    expect(text).toContain('10 siffer, MOD10');
    expect(text).not.toContain('\u2014');

    expect(summarizeAccountKidSettings(null)).toBe('Ingen bankkonto registrert ennå.');
  });

  it('normalizes KID select controls via readKidSettingsSelection', () => {
    expect(
      readKidSettingsSelection({ value: 'aar_faktura' }, { value: '12' }, { value: 'mod11' }),
    ).toEqual({ format: 'aar_faktura', length: 12, modulus: 'mod11' });

    expect(
      readKidSettingsSelection({ value: 'invalid' }, { value: '   ' }, { value: 'bogus' }),
    ).toEqual({ format: 'unik', length: null, modulus: 'mod10' });

    expect(
      readKidSettingsSelection({ value: 'faktura' }, { value: '12px' }, { value: 'mod10' }),
    ).toEqual({ format: 'faktura', length: null, modulus: 'mod10' });

    expect(
      readKidSettingsSelection({ value: 'faktura' }, { value: '99' }, { value: 'mod10' }),
    ).toEqual({ format: 'faktura', length: null, modulus: 'mod10' });
  });
});

afterEach(() => {
  clearActiveCompany();
  vi.unstubAllGlobals();
});

class FakeElement {
  readonly tagName: string;
  id = '';
  className = '';
  textContent = '';
  hidden = false;
  disabled = false;
  checked = false;
  type = '';
  href = '';
  target = '';
  rel = '';
  noValidate = false;
  autocomplete = '';
  spellcheck = false;
  inputMode = '';
  placeholder = '';
  open = false;
  parentNode: FakeElement | null = null;
  children: FakeElement[] = [];
  dataset: Record<string, string> = {};
  attrs: Record<string, string> = {};
  listeners = new Map<string, Array<(event: unknown) => void>>();
  private _value = '';

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
  }

  get value(): string {
    return this._value;
  }

  set value(next: string) {
    this._value = next;
  }

  get options(): FakeElement[] {
    return this.children;
  }

  get isConnected(): boolean {
    let cur: FakeElement | null = this;
    while (cur !== null) {
      if (cur.tagName === 'BODY') return true;
      cur = cur.parentNode;
    }
    return false;
  }

  append(...nodes: FakeElement[]): void {
    for (const node of nodes) {
      if (node.parentNode !== null) {
        node.parentNode.children = node.parentNode.children.filter((c) => c !== node);
      }
      node.parentNode = this;
      this.children.push(node);
    }
    if (this.tagName === 'SELECT' && this._value === '' && this.children.length > 0) {
      this._value = this.children[0]!.value;
    }
  }

  replaceChildren(...nodes: FakeElement[]): void {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    if (this.tagName === 'SELECT') this._value = '';
    this.append(...nodes);
  }

  contains(target: FakeElement | null): boolean {
    let cur = target;
    while (cur !== null) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }

  setAttribute(name: string, val: string): void {
    this.attrs[name] = val;
  }

  hasAttribute(name: string): boolean {
    return Object.hasOwn(this.attrs, name);
  }

  addEventListener(type: string, fn: (event: unknown) => void): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  dispatch(type: string, event: Record<string, unknown> = {}): void {
    for (const fn of this.listeners.get(type) ?? []) {
      fn({ preventDefault: () => undefined, target: this, ...event });
    }
  }

  showModal(): void {
    this.open = true;
  }

  close(): void {
    this.open = false;
  }

  findAll(predicate: (el: FakeElement) => boolean): FakeElement[] {
    const out: FakeElement[] = [];
    const visit = (node: FakeElement) => {
      if (predicate(node)) out.push(node);
      for (const child of node.children) visit(child);
    };
    visit(this);
    return out;
  }
}

function installFakeDom(initialCompany: Company) {
  const store = new Map<string, string>([
    ['myntos.company', JSON.stringify(initialCompany)],
  ]);
  const body = new FakeElement('body');
  const findById = (id: string): FakeElement | null =>
    body.findAll((el) => el.id === id)[0] ?? null;

  class FakeOption extends FakeElement {
    constructor(text = '', value = '') {
      super('option');
      this.textContent = text;
      this.value = value;
    }
  }

  vi.stubGlobal('Option', FakeOption);
  vi.stubGlobal('document', {
    body,
    documentElement: { dataset: {} },
    createElement: (tag: string) => new FakeElement(tag),
    getElementById: (id: string) => findById(id),
    querySelector: () => null,
    querySelectorAll: () => [],
  });
  vi.stubGlobal('window', {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    },
  });
  setActiveCompany(initialCompany);
  return { body, store, findById };
}

async function flushMicrotasks(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 15));
}

describe('ocr_kid_settings save race guards', () => {
  it('locks account switching and form controls while saving, then re-enables after save', async () => {
    const acctA = makeAccount({ id: 10, account: '15203491244', is_primary: true, ocr_enabled: false });
    const acctB = makeAccount({ id: 20, account: '15209988776', is_primary: false, ocr_enabled: true });
    const company = makeCompany([acctA, acctB]);
    const { body } = installFakeDom(company);

    let resolveFetch!: (res: Response) => void;
    const fetchMock = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve;
        }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const host = new FakeElement('div');
    body.append(host);
    const onSaved = vi.fn();

    mountKidSettingsEditor(host as unknown as HTMLElement, {
      company,
      initialBankAccountId: 10,
      mode: 'inline',
      closeOnSave: false,
      onSaved,
    });

    const form = host.findAll((el) => el.tagName === 'FORM')[0]!;
    const selects = form.findAll((el) => el.tagName === 'SELECT');
    const accountSelect = selects[0]!;
    const ocrCheck = form.findAll((el) => el.tagName === 'INPUT' && el.type === 'checkbox')[0]!;

    ocrCheck.checked = true;
    form.dispatch('submit');
    await flushMicrotasks();

    // Controls and account picker stay locked while the request is in flight.
    expect(accountSelect.disabled).toBe(true);
    expect(ocrCheck.disabled).toBe(true);

    // Even if a synthetic change event fires mid-save, it is ignored so account B is not loaded.
    accountSelect.value = '20';
    accountSelect.dispatch('change');
    expect(ocrCheck.checked).toBe(true);

    const savedCompany = makeCompany([{ ...acctA, ocr_enabled: true }, acctB]);
    resolveFetch(
      new Response(JSON.stringify(savedCompany), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await flushMicrotasks();

    expect(onSaved).toHaveBeenCalledTimes(1);
    expect(onSaved).toHaveBeenCalledWith(savedCompany, 10);
    expect(accountSelect.disabled).toBe(false);
    expect(ocrCheck.disabled).toBe(false);
    expect(accountSelect.value).toBe('10');
  });

  it('prevents a stale save from a reopened dialog from closing or clobbering the new dialog', async () => {
    const acctA = makeAccount({ id: 10, account: '15203491244', is_primary: true, ocr_enabled: false });
    const company = makeCompany([acctA]);
    const { store, findById } = installFakeDom(company);

    let resolveFirstSave!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveFirstSave = resolve;
          }),
      ),
    );

    const onSavedFirst = vi.fn();
    openKidSettingsDialog({ company, bankAccountId: 10, onSaved: onSavedFirst });
    const dialog = findById('myntos-kid-settings-dialog')!;
    expect(dialog.open).toBe(true);

    const firstForm = dialog.findAll((el) => el.tagName === 'FORM')[0]!;
    firstForm.dispatch('submit');
    await flushMicrotasks();

    // User closes and reopens the dialog before the first save completes.
    dialog.close();
    const onSavedSecond = vi.fn();
    openKidSettingsDialog({ company, bankAccountId: 10, onSaved: onSavedSecond });
    expect(dialog.open).toBe(true);

    // First save resolves late with stale data.
    const staleSaved = {
      ...makeCompany([{ ...acctA, ocr_enabled: true }]),
      name: 'Stale Overwrite AS',
    };
    resolveFirstSave(
      new Response(JSON.stringify(staleSaved), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await flushMicrotasks();

    // Reopened dialog must stay open, stale callback must not fire, and active company must not be overwritten.
    expect(dialog.open).toBe(true);
    expect(onSavedFirst).not.toHaveBeenCalled();
    expect(activeCompanyId()).toBe(7);
    expect(JSON.parse(store.get('myntos.company')!).name).toBe('Testbedrift AS');
  });

  it('invalidates an in-flight save and unlocks controls when updateCompany switches to another company', async () => {
    const companyA = makeCompany([makeAccount({ id: 10, ocr_enabled: false })]);
    const companyB = {
      ...makeCompany([makeAccount({ id: 30, account: '15201112223', ocr_enabled: true })]),
      id: 99,
      name: 'Annen Bedrift AS',
    };
    const { body, store } = installFakeDom(companyA);

    let resolveSaveA!: (res: Response) => void;
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveSaveA = resolve;
          }),
      ),
    );

    const host = new FakeElement('div');
    body.append(host);
    const onSaved = vi.fn();
    const controller = mountKidSettingsEditor(host as unknown as HTMLElement, {
      company: companyA,
      mode: 'inline',
      closeOnSave: false,
      onSaved,
    });

    const form = host.findAll((el) => el.tagName === 'FORM')[0]!;
    const ocrCheck = form.findAll((el) => el.tagName === 'INPUT' && el.type === 'checkbox')[0]!;
    form.dispatch('submit');
    await flushMicrotasks();
    expect(ocrCheck.disabled).toBe(true);

    // Switch active company while company A save is still pending.
    setActiveCompany(companyB);
    controller.updateCompany(companyB);
    expect(ocrCheck.disabled).toBe(false);
    expect(ocrCheck.checked).toBe(true);

    // Late resolution for company A must be ignored completely.
    resolveSaveA(
      new Response(JSON.stringify(companyA), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    await flushMicrotasks();

    expect(onSaved).not.toHaveBeenCalled();
    expect(activeCompanyId()).toBe(99);
    expect(JSON.parse(store.get('myntos.company')!).id).toBe(99);
    expect(ocrCheck.checked).toBe(true);
  });
});
