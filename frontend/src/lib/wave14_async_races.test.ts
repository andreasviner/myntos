import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const getExchangeRateMock = vi.fn();
const getNextFakturaNumberMock = vi.fn();

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    getExchangeRate: (...args: unknown[]) => getExchangeRateMock(...args),
    getNextFakturaNumber: (...args: unknown[]) => getNextFakturaNumberMock(...args),
  };
});

import { refreshKidPreview } from './faktura/bank_kid';
import { fetchNorgesBankRate, syncFxUI } from './faktura/lines';
import type { FakturaContext } from './faktura/state';

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (err: unknown) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

interface StubField {
  value: string;
  checked?: boolean;
  disabled?: boolean;
  readOnly?: boolean;
  hidden?: boolean;
  textContent: string;
  dataset: Record<string, string>;
}

function makeField(initial = ''): StubField {
  return {
    value: initial,
    checked: false,
    disabled: false,
    readOnly: false,
    hidden: false,
    textContent: '',
    dataset: {},
  };
}

function makeFakturaHarness() {
  const fields: Record<string, StubField> = {
    currency_code: makeField('EUR'),
    exchange_rate: makeField(''),
    exchange_rate_date: makeField(''),
    issue_date: makeField('2026-06-10'),
    delivery_date: makeField('2026-06-10'),
    document_discount_mode: makeField('none'),
    document_discount_value: makeField(''),
    bank_account_id: makeField('1'),
    payment_reference: makeField(''),
    payment_reference_auto: { ...makeField(''), checked: false },
  };
  const bySelector: Record<string, StubField> = {
    '#fx-rate-box': makeField(),
    '#fx-currency-unit': makeField(),
    '#fx-fetch-rate': makeField(),
    '#fx-rate-hint': makeField(),
    '#doc-discount-value-wrap': makeField(),
    '#doc-discount-value-label': makeField(),
    '#total-allowance-row': makeField(),
    '#total-allowance': makeField(),
    '#total-net': makeField(),
    '#total-vat': makeField(),
    '#total-gross': makeField(),
    '#total-nok-vat-row': makeField(),
    '#total-nok-vat': makeField(),
    '#total-nok-gross-row': makeField(),
    '#total-nok-gross': makeField(),
    '#form-totals': makeField(),
    '#kid-box': makeField(),
    '#kid-hint': makeField(),
    '#kid-edit': makeField(),
  };

  vi.stubGlobal('document', {
    querySelector: (selector: string) => bySelector[selector] ?? null,
    documentElement: { lang: 'nb', dataset: { lang: 'nb' } },
  });

  const form = {
    querySelector: (selector: string) => {
      const m = /^\[name="([^"]+)"\]$/.exec(selector);
      return m ? (fields[m[1]!] ?? null) : null;
    },
    elements: {
      namedItem: (name: string) => fields[name] ?? null,
    },
  };
  const linesBox = {
    children: [] as unknown[],
    querySelectorAll: () => [],
  };
  const ctx = {
    dom: { form, linesBox },
    state: {
      company: {
        id: 7,
        bank_accounts: [
          {
            id: 1,
            account: '12345678901',
            account_kind: 'bank',
            currency: 'NOK',
            ocr_enabled: true,
          },
        ],
      },
      catalogue: { tax_options: [] },
      nextKid: '',
      nextDocNumber: '',
      kidManual: false,
      buyerDraft: { country: 'NO' },
    },
  } as unknown as FakturaContext;

  return { ctx, fields, bySelector };
}

describe('Wave 14 async sequence guards', () => {
  beforeEach(() => {
    getExchangeRateMock.mockReset();
    getNextFakturaNumberMock.mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('drops stale Norges Bank FX response after switching currency on /faktura/', async () => {
    const { ctx, fields, bySelector } = makeFakturaHarness();
    const eurReq = deferred<{ exchange_rate: string; quoted_on: string; currency_code: string }>();
    const usdReq = deferred<{ exchange_rate: string; quoted_on: string; currency_code: string }>();
    getExchangeRateMock
      .mockReturnValueOnce(eurReq.promise)
      .mockReturnValueOnce(usdReq.promise);

    // Start EUR lookup, then switch to USD and start USD lookup
    const pEur = fetchNorgesBankRate(ctx);
    expect(bySelector['#fx-fetch-rate']!.disabled).toBe(true);

    fields.currency_code!.value = 'USD';
    syncFxUI(ctx);
    expect(bySelector['#fx-fetch-rate']!.disabled).toBe(false);

    const pUsd = fetchNorgesBankRate(ctx);

    // USD resolves first
    usdReq.resolve({ exchange_rate: '10.4200', quoted_on: '2026-06-10', currency_code: 'USD' });
    await pUsd;
    expect(fields.exchange_rate!.value).toBe('10,4200');
    expect(fields.exchange_rate_date!.value).toBe('2026-06-10');
    expect(bySelector['#fx-rate-hint']!.textContent).toContain('1 USD = 10,4200 NOK');

    // Stale EUR resolves later and must be ignored completely
    eurReq.resolve({ exchange_rate: '11.8500', quoted_on: '2026-06-09', currency_code: 'EUR' });
    await pEur;
    expect(fields.exchange_rate!.value).toBe('10,4200');
    expect(fields.exchange_rate_date!.value).toBe('2026-06-10');
    expect(bySelector['#fx-rate-hint']!.textContent).toContain('1 USD = 10,4200 NOK');
    expect(bySelector['#fx-fetch-rate']!.disabled).toBe(false);
  });

  it('invalidates in-flight FX lookup and re-enables button when switching back to NOK', async () => {
    const { ctx, fields, bySelector } = makeFakturaHarness();
    const eurReq = deferred<{ exchange_rate: string; quoted_on: string; currency_code: string }>();
    getExchangeRateMock.mockReturnValueOnce(eurReq.promise);

    const pEur = fetchNorgesBankRate(ctx);
    expect(bySelector['#fx-fetch-rate']!.disabled).toBe(true);

    fields.currency_code!.value = 'NOK';
    syncFxUI(ctx);
    expect(bySelector['#fx-fetch-rate']!.disabled).toBe(false);
    expect(fields.exchange_rate!.value).toBe('');

    eurReq.reject(new Error('network error'));
    await pEur;
    expect(fields.exchange_rate!.value).toBe('');
    expect(bySelector['#fx-rate-hint']!.textContent).toContain('Norges Banks midkurs');
  });

  it('drops stale KID preview responses and errors in refreshKidPreview', async () => {
    const { ctx } = makeFakturaHarness();
    const firstReq = deferred<{ payment_reference: string; document_number: string }>();
    const secondReq = deferred<{ payment_reference: string; document_number: string }>();
    getNextFakturaNumberMock
      .mockReturnValueOnce(firstReq.promise)
      .mockReturnValueOnce(secondReq.promise);

    const p1 = refreshKidPreview(ctx);
    const p2 = refreshKidPreview(ctx);

    secondReq.resolve({ payment_reference: '202600027', document_number: '2026-0002' });
    await p2;
    expect(ctx.state.nextKid).toBe('202600027');
    expect(ctx.state.nextDocNumber).toBe('2026-0002');

    // Older slower failure must not wipe the newer preview
    firstReq.reject(new Error('timeout'));
    await p1;
    expect(ctx.state.nextKid).toBe('202600027');
    expect(ctx.state.nextDocNumber).toBe('2026-0002');
  });
});
