import { afterEach, describe, expect, it, vi } from 'vitest';

import type {
  CompanyCatalogue,
  InvoiceSuggestion,
  SuggestionOption,
  SuggestionQuestion,
} from '../api';
import { toOreBigInt } from './bulk_import_summary';
import { createFileDuplicates, hasActiveAddPagesPrompt } from './duplicates';
import { applyQuestionChoice, shouldKeepDescription } from './question_choice';
import type { KontantstromContext, LineValues } from './state';
import { createSuggestions } from './suggestions';

const CATALOGUE: CompanyCatalogue = {
  vat_registered: true,
  vat_registered_from: null,
  vat_registered_until: null,
  max_attachment_bytes: 10_000_000,
  segments: [],
  types: [
    {
      code: 'varekjop',
      label: 'Varekjøp',
      direction: 'ut',
      account_number: '4000',
      default_tax_code: '1',
      note: '',
      reverses: null,
      account_type: 'kostnad',
      books_as: 'ut',
    },
    {
      code: 'representasjon',
      label: 'Representasjon',
      direction: 'ut',
      account_number: '7350',
      default_tax_code: '0',
      note: '',
      reverses: null,
      account_type: 'kostnad',
      books_as: 'ut',
    },
    {
      code: 'mva_innforsel',
      label: 'Mva betalt ved innførsel (tollpass)',
      direction: 'ut',
      account_number: '2710',
      default_tax_code: '14',
      note: '',
      reverses: null,
      account_type: 'eiendel',
      books_as: 'ut',
    },
    {
      code: 'frakt',
      label: 'Frakt og porto',
      direction: 'ut',
      account_number: '6100',
      default_tax_code: '1',
      note: '',
      reverses: null,
      account_type: 'kostnad',
      books_as: 'ut',
    },
  ],
  tax_codes: [
    { code: '0', description: 'Ingen merverdiavgiftsbehandling', rate_percent: '0', kind: null },
    { code: '1', description: 'Inngående mva, høy sats (25 %)', rate_percent: '25', kind: 'inngaaende' },
    { code: '14', description: 'Mva betalt ved innførsel, høy sats (25 %)', rate_percent: '25', kind: 'inngaaende' },
  ],
  accounts: [
    { number: '4000', description: 'Innkjøp av varer for videresalg', account_type: 'kostnad' },
    { number: '4005', description: 'Innkjøp av varer uten mva-fradrag', account_type: 'kostnad' },
    { number: '6100', description: 'Frakt og transportkostnad', account_type: 'kostnad' },
    { number: '7350', description: 'Representasjon, fradragsberettiget', account_type: 'kostnad' },
    { number: '7360', description: 'Representasjon, ikke fradragsberettiget', account_type: 'kostnad' },
  ],
};

interface FakeSelect {
  value: string;
  options: { value: string; textContent?: string }[];
}

interface FakeInput {
  value: string;
  checked?: boolean;
  dispatchEvent: ReturnType<typeof vi.fn>;
}

function makeSelect(values: string[], initial = ''): FakeSelect {
  return {
    value: initial,
    options: values.map((value) => ({ value })),
  };
}

function baseSuggestion(overrides: Partial<InvoiceSuggestion> = {}): InvoiceSuggestion {
  return {
    direction: 'ut',
    type_code: 'varekjop',
    type_label: 'Varekjøp',
    type_source: 'ki',
    tax_code: '1',
    account_number: null,
    occurred_on: '2026-12-20',
    gross_amount: '1124.00',
    vat_amount: null,
    description: 'Posten Bring AS',
    party_id: null,
    counterparty_name: 'Posten Bring AS',
    counterparty_orgnr: null,
    invoice_number: null,
    currency_code: 'NOK',
    foreign_amount: null,
    exchange_rate: null,
    rate_quoted_on: null,
    filled: ['type_code', 'tax_code', 'gross_amount', 'occurred_on'],
    sources: {
      type_code: 'ki',
      tax_code: 'ki',
      gross_amount: 'dokument',
      occurred_on: 'dokument',
    },
    warnings: [],
    notes: [],
    ki_used: true,
    questions: [],
    reading_id: 'reading-1',
    documents_read: [],
    context_used: false,
    suggested_lines: [],
    ...overrides,
  };
}

function makeHarness(options: { splitting?: boolean; splitBySuggestion?: boolean; emptyTypeSelect?: boolean } = {}) {
  const dirInn: FakeInput = { value: 'inn', checked: false, dispatchEvent: vi.fn() };
  const dirUt: FakeInput = { value: 'ut', checked: true, dispatchEvent: vi.fn() };
  const dateInput: FakeInput = { value: '', dispatchEvent: vi.fn() };
  const grossInput: FakeInput = { value: '', dispatchEvent: vi.fn() };
  const partyNote = { textContent: '', hidden: true };

  const tags = new Map<string, { textContent: string; hidden: boolean; dataset: Record<string, string> }>();
  const fields = new Map<
    string,
    {
      dataset: Record<string, string>;
      querySelector: (selector: string) => unknown;
    }
  >();

  for (const name of ['type_code', 'tax_code', 'gross_amount', 'account_number', 'occurred_on', 'description', 'party_id']) {
    const tag = { textContent: '', hidden: true, dataset: {} as Record<string, string> };
    tags.set(name, tag);
    fields.set(name, {
      dataset: { field: name },
      querySelector: (selector: string) => (selector === '[data-tag]' ? tag : null),
    });
  }

  const typeSelect = makeSelect(
    options.emptyTypeSelect ? [''] : ['', ...CATALOGUE.types.map((entry) => entry.code)],
  );
  const taxSelect = makeSelect(['0', '1', '14']);
  const accountSelect = makeSelect(['4000', '4005', '6100', '7350', '7360'], '4000');

  const form = {
    querySelector: (selector: string) => {
      if (selector === 'input[name="direction"][value="inn"]') return dirInn;
      if (selector === 'input[name="direction"][value="ut"]') return dirUt;
      if (selector === '#date-input') return dateInput;
      if (selector === 'input[name="gross_amount"]') return grossInput;
      if (selector === '#party-note') return partyNote;
      const fieldMatch = /^\.field\[data-field="([^"]+)"\]$/.exec(selector);
      if (fieldMatch) return fields.get(fieldMatch[1]!) ?? null;
      return null;
    },
    querySelectorAll: (selector: string) => {
      if (selector === '.field[data-field]') return [...fields.values()];
      return [];
    },
  };

  const openSplitMock = vi.fn((lines?: LineValues[]) => {
    ctx.splitting = true;
    return lines;
  });
  const closeSplitMock = vi.fn(() => {
    ctx.splitting = false;
    ctx.splitBySuggestion = false;
    ctx.splitByAnswer = false;
  });

  const fillAccountsForType = (typeCode: string) => {
    const entry = CATALOGUE.types.find((candidate) => candidate.code === typeCode);
    if (!entry || !entry.account_type) {
      accountSelect.options = [];
      accountSelect.value = '';
      return;
    }
    const matching = CATALOGUE.accounts
      .filter((acc) => acc.account_type === entry.account_type)
      .map((acc) => ({ value: acc.number }));
    accountSelect.options = matching.some((opt) => opt.value === entry.account_number)
      ? matching
      : [{ value: entry.account_number }, ...matching];
    accountSelect.value = entry.account_number;
  };

  const applyTypeMock = vi.fn(() => {
    const entry = CATALOGUE.types.find((candidate) => candidate.code === typeSelect.value);
    if (entry !== undefined) {
      taxSelect.value = entry.default_tax_code;
      fillAccountsForType(entry.code);
    }
  });

  const fillTypesMock = vi.fn(() => {
    const dir = dirInn.checked ? 'inn' : dirUt.checked ? 'ut' : null;
    const allowed = dir === null ? [] : CATALOGUE.types.filter((entry) => entry.direction === dir);
    typeSelect.options = [{ value: '' }, ...allowed.map((entry) => ({ value: entry.code }))];
    typeSelect.value = '';
  });

  const noopDialog = {
    open: false,
    addEventListener: vi.fn(),
    showModal: vi.fn(),
    close: vi.fn(),
  };
  const noopButton = {
    hidden: false,
    disabled: false,
    textContent: '',
    addEventListener: vi.fn(),
    focus: vi.fn(),
    click: vi.fn(),
  };

  const ctx = {
    catalogue: CATALOGUE,
    form: form as unknown as HTMLFormElement,
    typeSelect: typeSelect as unknown as HTMLSelectElement,
    taxSelect: taxSelect as unknown as HTMLSelectElement,
    accountSelect: accountSelect as unknown as HTMLSelectElement,
    vatAmountInput: { value: '' } as unknown as HTMLInputElement,
    partialVatDetails: { open: false } as unknown as HTMLDetailsElement,
    descriptionBox: { value: '', disabled: false, placeholder: '' } as unknown as HTMLTextAreaElement,
    descriptionBusy: { hidden: true } as unknown as HTMLSpanElement,
    warningList: {
      replaceChildren: vi.fn(),
      append: vi.fn(),
      hidden: true,
      dataset: {} as Record<string, string>,
    } as unknown as HTMLUListElement,
    missingBilagDialog: noopDialog as unknown as HTMLDialogElement,
    missingBilagMessage: { textContent: '' } as unknown as HTMLParagraphElement,
    missingBilagAttach: { ...noopButton, addEventListener: vi.fn() } as unknown as HTMLButtonElement,
    missingBilagClose: { ...noopButton, addEventListener: vi.fn() } as unknown as HTMLButtonElement,
    missingBilagConfirm: { ...noopButton, addEventListener: vi.fn() } as unknown as HTMLButtonElement,
    dropzone: { scrollIntoView: vi.fn() } as unknown as HTMLDivElement,
    fileInput: { click: vi.fn() } as unknown as HTMLInputElement,
    dropFiles: { children: [] } as unknown as HTMLUListElement,
    formFields: { hidden: false } as unknown as HTMLDivElement,
    manualRow: { hidden: true } as unknown as HTMLParagraphElement,
    aiFillBtn: { disabled: false, textContent: '' } as unknown as HTMLButtonElement,
    directionConfirm: { hidden: true, focus: vi.fn() } as unknown as HTMLDivElement,
    directionConfirmText: { textContent: '' } as unknown as HTMLParagraphElement,
    directionConfirmInn: { className: '' } as unknown as HTMLButtonElement,
    directionConfirmUt: { className: '' } as unknown as HTMLButtonElement,

    splitting: options.splitting ?? false,
    splitBySuggestion: options.splitBySuggestion ?? false,
    splitByAnswer: false,
    parties: [],
    touched: new Set<string>(),
    byAnswer: new Set<string>(),
    answers: [],
    unsent: false,
    chosen: [],
    duplicateGroups: [],
    duplicateMatches: [],
    lastSuggestion: null,
    lastWarnedReadingKey: null,
    bypassMissingBilagOnce: false,
    pendingMissingBilagSubmit: false,
    written: '',
    readWith: '',
    ownDescription: false,
    aiFillBusy: false,
    lastAiFillLabel: '',
    lastDescriptionPlaceholder: '',
    pendingDirectionReadingId: null,
    editing: null,

    actions: {} as KontantstromContext['actions'],
  } as unknown as KontantstromContext;

  const suggestions = createSuggestions(ctx);

  Object.assign(ctx.actions, {
    applyType: applyTypeMock,
    markField: suggestions.markField,
    clearMarks: suggestions.clearMarks,
    applySuggestion: suggestions.applySuggestion,
    syncPartialVatVisibility: vi.fn(),
    openSplit: openSplitMock,
    closeSplit: closeSplitMock,
    fillTypes: fillTypesMock,
    fillParties: vi.fn(),
    syncFormLabels: vi.fn(),
    setPartyText: vi.fn(),
    mergeDuplicateMatches: vi.fn(),
    submitForm: vi.fn(),
    movement: vi.fn(() => 'ut' as const),
  });

  return {
    ctx,
    suggestions,
    tags,
    typeSelect,
    taxSelect,
    accountSelect,
    grossInput,
    dateInput,
    dirUt,
    openSplitMock,
    closeSplitMock,
    applyTypeMock,
    fillTypesMock,
  };
}

describe('applyQuestionChoice (choose())', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('always records action on the remembered SuggestionAnswer', () => {
    const h = makeHarness();
    const advance = vi.fn();
    const question: SuggestionQuestion = {
      key: 'representasjon_grense',
      text: 'Var beløpet per person over 592 kr?',
      field: 'account_number',
      asked_by_model: false,
      options: [],
    };
    const choice: SuggestionOption = {
      label: 'Over 592 kr/person (ikke fradrag)',
      type_code: 'representasjon',
      tax_code: '0',
      split: false,
      action: 'entertainment_over_limit',
      account_number: '7360',
    };

    applyQuestionChoice({ ctx: h.ctx, advance }, question, choice);

    expect(h.ctx.answers).toEqual([
      {
        key: 'representasjon_grense',
        question: 'Var beløpet per person over 592 kr?',
        answer: 'Over 592 kr/person (ikke fradrag)',
        action: 'entertainment_over_limit',
      },
    ]);
    expect(h.typeSelect.value).toBe('representasjon');
    expect(h.taxSelect.value).toBe('0');
    expect(h.accountSelect.value).toBe('7360');
    expect(h.tags.get('account_number')?.textContent).toBe('Ditt svar');
    expect(h.tags.get('account_number')?.hidden).toBe(false);
    expect(h.ctx.unsent).toBe(true);
    expect(advance).toHaveBeenCalledTimes(1);
  });

  it('navigates cleanly on safe internal navigate_href and rejects unsafe URLs', () => {
    const h = makeHarness();
    const advance = vi.fn();
    const navigate = vi.fn();
    const question: SuggestionQuestion = {
      key: 'ubetalt_faktura',
      text: 'Er dette en ubetalt leverandørfaktura?',
      field: null,
      asked_by_model: false,
      options: [],
    };

    applyQuestionChoice(
      { ctx: h.ctx, advance, navigate },
      question,
      {
        label: 'Før som leverandørfaktura',
        type_code: null,
        tax_code: null,
        split: false,
        action: 'open_supplier_invoice',
        navigate_href: '/leverandorfaktura/',
      },
    );

    expect(navigate).toHaveBeenCalledWith('/leverandorfaktura/');
    expect(advance).not.toHaveBeenCalled();

    for (const unsafeHref of ['//evil.example/steal', 'https://evil.example/x', 'javascript:alert(1)']) {
      navigate.mockClear();
      applyQuestionChoice(
        { ctx: h.ctx, advance, navigate },
        question,
        {
          label: 'Ugyldig lenke',
          type_code: null,
          tax_code: null,
          split: false,
          navigate_href: unsafeHref,
        },
      );
      expect(navigate).not.toHaveBeenCalled();
      expect(advance).not.toHaveBeenCalled();
    }
  });

  it('collapses composite split, clears stale overrides, rebuilds types, and applies fields', () => {
    const h = makeHarness({ splitting: true, splitBySuggestion: true, emptyTypeSelect: true });
    h.ctx.touched.add('gross_amount');
    h.ctx.touched.add('type_code');
    h.ctx.byAnswer.add('gross_amount');
    const advance = vi.fn();

    const question: SuggestionQuestion = {
      key: 'import_mottaker',
      text: 'Står fakturaen på deg privat uten selskapets org.nr.?',
      field: 'type_code',
      asked_by_model: false,
      options: [],
    };

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      question,
      {
        label: 'Privat adressert (før hele beløpet uten mva-fradrag)',
        type_code: 'varekjop',
        tax_code: '0',
        split: false,
        action: 'collapse_private_import',
        account_number: '4005',
        collapse_composite: true,
      },
    );

    expect(h.closeSplitMock).toHaveBeenCalledTimes(1);
    expect(h.ctx.splitting).toBe(false);
    // Stale gross_amount override was cleared so server follow-up fills the single-line total.
    expect(h.ctx.touched.has('gross_amount')).toBe(false);
    expect(h.ctx.byAnswer.has('gross_amount')).toBe(false);
    // Category, VAT code, and account were applied immediately and marked as user answers.
    expect(h.typeSelect.value).toBe('varekjop');
    expect(h.taxSelect.value).toBe('0');
    expect(h.accountSelect.value).toBe('4005');
    expect(h.ctx.touched.has('type_code')).toBe(true);
    expect(h.ctx.touched.has('tax_code')).toBe(true);
    expect(h.ctx.touched.has('account_number')).toBe(true);
    expect(h.tags.get('account_number')?.textContent).toBe('Ditt svar');
    expect(advance).toHaveBeenCalledTimes(1);
  });

  it('handles restore_import_split by clearing touched overrides without opening empty split lines', () => {
    const h = makeHarness({ splitting: false });
    h.ctx.touched.add('type_code');
    h.ctx.touched.add('tax_code');
    h.ctx.touched.add('gross_amount');
    h.ctx.touched.add('account_number');
    h.ctx.byAnswer.add('type_code');
    h.ctx.byAnswer.add('tax_code');

    const touchedSnapshotAtAdvance: string[] = [];
    const advance = vi.fn(() => {
      touchedSnapshotAtAdvance.push(...h.ctx.touched);
    });

    const question: SuggestionQuestion = {
      key: 'import_mva_dokumentasjon',
      text: 'Har du tolldeklarasjon i selskapets navn?',
      field: 'tax_code',
      asked_by_model: false,
      options: [],
    };

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      question,
      {
        label: 'Ja, selskapet er mottaker (del i mva kode 14 + frakt)',
        type_code: null,
        tax_code: null,
        split: true,
        action: 'restore_import_split',
      },
    );

    // Must clear touched fields BEFORE advance() triggers continueReading('answers')
    // and must NOT prematurely open an empty 2-line split.
    expect(touchedSnapshotAtAdvance).toEqual([]);
    expect(h.openSplitMock).not.toHaveBeenCalled();
    expect(h.ctx.answers[0]?.action).toBe('restore_import_split');

    // Once the server returns the exact 2 lines, applySuggestion() opens composite cleanly.
    h.suggestions.applySuggestion(
      baseSuggestion({
        type_code: null,
        tax_code: null,
        suggested_lines: [
          { type_code: 'mva_innforsel', gross_amount: '844.00', tax_code: null, description: 'Innførselsmva' },
          { type_code: 'frakt', gross_amount: '280.00', tax_code: '1', description: 'Fortollingsgebyr' },
        ],
      }),
    );

    expect(h.openSplitMock).toHaveBeenCalledTimes(1);
    expect(h.openSplitMock).toHaveBeenCalledWith([
      {
        type_code: 'mva_innforsel',
        gross_amount: '844.00',
        tax_code: '14',
        account_number: null,
        description: 'Innførselsmva',
      },
      {
        type_code: 'frakt',
        gross_amount: '280.00',
        tax_code: '1',
        account_number: null,
        description: 'Fortollingsgebyr',
      },
    ]);
    expect(h.ctx.splitBySuggestion).toBe(true);
  });

  it('ignores choice.account_number when the account is not offered in the company catalogue', () => {
    const h = makeHarness();
    const advance = vi.fn();
    const question: SuggestionQuestion = {
      key: 'konto',
      text: 'Velg konto',
      field: 'account_number',
      asked_by_model: false,
      options: [],
    };

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      question,
      {
        label: 'Bruk spesialkonto',
        type_code: 'representasjon',
        tax_code: '0',
        split: false,
        account_number: '7999',
      },
    );

    expect(h.accountSelect.value).toBe('7350');
    expect(h.ctx.touched.has('account_number')).toBe(false);
    expect(h.ctx.byAnswer.has('account_number')).toBe(false);
  });

  it('uses English answer mark when English language is active', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    const h = makeHarness();
    const advance = vi.fn();

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      {
        key: 'representasjon',
        text: 'Non-deductible entertainment?',
        field: 'account_number',
        asked_by_model: false,
        options: [],
      },
      {
        label: 'Non-deductible (7360)',
        type_code: 'representasjon',
        tax_code: '0',
        split: false,
        account_number: '7360',
      },
    );

    expect(h.accountSelect.value).toBe('7360');
    expect(h.tags.get('account_number')?.textContent).toBe('Your answer');
  });
});

describe('applySuggestion() account_number and composite -> single transitions', () => {
  it('applies top-level suggestion.account_number when offered and untouched', () => {
    const h = makeHarness();
    h.suggestions.applySuggestion(
      baseSuggestion({
        type_code: 'representasjon',
        tax_code: '0',
        account_number: '7360',
        sources: {
          type_code: 'ki',
          tax_code: 'ki',
          account_number: 'ki',
          gross_amount: 'dokument',
          occurred_on: 'dokument',
        },
      }),
    );

    expect(h.typeSelect.value).toBe('representasjon');
    expect(h.accountSelect.value).toBe('7360');
    expect(h.tags.get('account_number')?.textContent).toBe('Foreslått av KI');
  });

  it('preserves answer-chosen account_number when follow-up suggestion arrives', () => {
    const h = makeHarness();
    const advance = vi.fn();

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      {
        key: 'representasjon_grense',
        text: 'Over 592 kr/person?',
        field: 'account_number',
        asked_by_model: false,
        options: [],
      },
      {
        label: 'Ja, over 592 kr/person',
        type_code: 'representasjon',
        tax_code: '0',
        split: false,
        action: 'entertainment_over_limit',
        account_number: '7360',
      },
    );

    h.suggestions.applySuggestion(
      baseSuggestion({
        type_code: 'representasjon',
        tax_code: '0',
        account_number: '7360',
      }),
    );

    expect(h.accountSelect.value).toBe('7360');
    expect(h.tags.get('account_number')?.textContent).toBe('Ditt svar');
  });

  it('respects manually touched account_number and ignores accounts outside the company chart', () => {
    const h = makeHarness();
    h.typeSelect.value = 'representasjon';
    h.ctx.actions.applyType();
    h.accountSelect.value = '7350';
    h.ctx.touched.add('account_number');

    h.suggestions.applySuggestion(
      baseSuggestion({
        type_code: 'representasjon',
        tax_code: '0',
        account_number: '7360',
      }),
    );
    expect(h.accountSelect.value).toBe('7350');

    // Untouched, but server proposes an account not in company's catalogue -> stays on default.
    h.ctx.touched.clear();
    h.suggestions.applySuggestion(
      baseSuggestion({
        type_code: 'representasjon',
        tax_code: '0',
        account_number: '7999',
      }),
    );
    expect(h.accountSelect.value).toBe('7350');
  });

  it('closes split mode when switching composite -> single line even after answering a question', () => {
    const h = makeHarness({ splitting: true, splitBySuggestion: false });
    h.ctx.answers = [
      {
        key: 'import_mottaker',
        question: 'Gjelder dette selskapet?',
        answer: 'Nei, før alt på en linje',
        action: 'collapse_private_import',
      },
    ];

    h.suggestions.applySuggestion(
      baseSuggestion({
        type_code: 'varekjop',
        tax_code: '0',
        gross_amount: '1124.00',
        suggested_lines: [],
      }),
    );

    expect(h.closeSplitMock).toHaveBeenCalledTimes(1);
    expect(h.ctx.splitting).toBe(false);
    expect(h.typeSelect.value).toBe('varekjop');
    expect(h.taxSelect.value).toBe('0');
    expect(h.grossInput.value).toBe('1124.00');
  });

  it('keeps split mode open when user explicitly chose a split: true answer option', () => {
    const h = makeHarness({ splitting: false, splitBySuggestion: false });
    const advance = vi.fn();

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      {
        key: 'mva_satser',
        text: 'Bilaget viser 15 % og 25 % mva.',
        field: 'tax_code',
        asked_by_model: false,
        options: [],
      },
      {
        label: 'Ulike deler, hver med sin sats',
        type_code: null,
        tax_code: null,
        split: true,
      },
    );

    expect(h.ctx.splitting).toBe(true);
    expect(h.ctx.splitByAnswer).toBe(true);

    h.suggestions.applySuggestion(
      baseSuggestion({
        suggested_lines: [],
      }),
    );

    expect(h.closeSplitMock).not.toHaveBeenCalled();
    expect(h.ctx.splitting).toBe(true);
  });
});

describe('1-tap add_pages missing-page flow', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const missingPagesQuestion: SuggestionQuestion = {
    key: 'manglende_sider',
    text: 'Bilaget ser ut til å ha flere sider (Side 1 av 2). Vil du legge til resten?',
    field: null,
    asked_by_model: false,
    options: [
      {
        label: 'Legg til flere sider',
        type_code: null,
        tax_code: null,
        split: false,
        action: 'add_pages',
      },
      {
        label: 'Fortsett med bare denne siden',
        type_code: null,
        tax_code: null,
        split: false,
        action: 'continue_without_pages',
      },
    ],
  };

  it('intercepts choice.action === add_pages before recording answers, unsent, or advance', () => {
    const h = makeHarness();
    const advance = vi.fn();
    const navigate = vi.fn();
    const onAddPages = vi.fn();

    applyQuestionChoice(
      { ctx: h.ctx, advance, navigate, onAddPages },
      missingPagesQuestion,
      {
        label: 'Legg til flere sider',
        type_code: 'varekjop',
        tax_code: '0',
        split: true,
        action: 'add_pages',
        navigate_href: '/leverandorfaktura/',
      },
    );

    expect(onAddPages).toHaveBeenCalledTimes(1);
    expect(h.ctx.answers).toEqual([]);
    expect(h.ctx.unsent).toBe(false);
    expect(h.ctx.touched.size).toBe(0);
    expect(h.ctx.byAnswer.size).toBe(0);
    expect(h.ctx.splitting).toBe(false);
    expect(h.openSplitMock).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(advance).not.toHaveBeenCalled();
  });

  it('returns cleanly for add_pages even when onAddPages callback is omitted', () => {
    const h = makeHarness();
    const advance = vi.fn();

    applyQuestionChoice(
      { ctx: h.ctx, advance },
      missingPagesQuestion,
      missingPagesQuestion.options[0]!,
    );

    expect(h.ctx.answers).toEqual([]);
    expect(h.ctx.unsent).toBe(false);
    expect(advance).not.toHaveBeenCalled();
  });

  it('does not treat unedited AI page-1 description as user forklaring on re-read', () => {
    // Stale AI-generated description from page 1 must be regenerated, not echoed back.
    expect(
      shouldKeepDescription({
        chosenCount: 2,
        descriptionValue: 'Leverandør AS (side 1 av 2)',
        ownDescription: false,
        touchedDescription: false,
        writtenByAi: 'Leverandør AS (side 1 av 2)',
        lastSuggestionDescription: 'Leverandør AS (side 1 av 2)',
      }),
    ).toBe(false);

    // Even if ownDescription accidentally flipped true while text still matches AI output.
    expect(
      shouldKeepDescription({
        chosenCount: 2,
        descriptionValue: 'Leverandør AS (side 1 av 2)',
        ownDescription: true,
        touchedDescription: false,
        writtenByAi: 'Leverandør AS (side 1 av 2)',
        lastSuggestionDescription: 'Leverandør AS (side 1 av 2)',
      }),
    ).toBe(false);

    // Unedited lastSuggestion.description when writtenByAi is blank.
    expect(
      shouldKeepDescription({
        chosenCount: 2,
        descriptionValue: 'Leverandør AS',
        ownDescription: false,
        touchedDescription: false,
        writtenByAi: '',
        lastSuggestionDescription: 'Leverandør AS',
      }),
    ).toBe(false);

    // Genuinely user-edited description must be kept and sent as forklaring.
    expect(
      shouldKeepDescription({
        chosenCount: 2,
        descriptionValue: 'Kontormøbler til møterommet',
        ownDescription: true,
        touchedDescription: true,
        writtenByAi: 'Leverandør AS (side 1 av 2)',
        lastSuggestionDescription: 'Leverandør AS (side 1 av 2)',
      }),
    ).toBe(true);

    // User note typed before upload is kept even if the server echoed it into description.
    expect(
      shouldKeepDescription({
        chosenCount: 2,
        descriptionValue: 'Kontormøbler til møterommet',
        ownDescription: true,
        touchedDescription: false,
        writtenByAi: '',
        lastSuggestionDescription: 'Kontormøbler til møterommet',
      }),
    ).toBe(true);

    // Text-only entry (no files) always keeps non-empty user text.
    expect(
      shouldKeepDescription({
        chosenCount: 0,
        descriptionValue: 'Kjøpt kaffe',
        ownDescription: false,
        touchedDescription: false,
        writtenByAi: '',
        lastSuggestionDescription: null,
      }),
    ).toBe(true);

    // Blank / whitespace description is never kept.
    expect(
      shouldKeepDescription({
        chosenCount: 2,
        descriptionValue: '   ',
        ownDescription: true,
        touchedDescription: true,
        writtenByAi: '',
        lastSuggestionDescription: null,
      }),
    ).toBe(false);
  });

  it('detects active add_pages prompt visibility accurately', () => {
    expect(
      hasActiveAddPagesPrompt({
        askBox: { hidden: false } as HTMLDivElement,
        askTurn: { hidden: false } as HTMLDivElement,
        shown: missingPagesQuestion,
      }),
    ).toBe(true);

    expect(
      hasActiveAddPagesPrompt({
        askBox: { hidden: true } as HTMLDivElement,
        askTurn: { hidden: false } as HTMLDivElement,
        shown: missingPagesQuestion,
      }),
    ).toBe(false);

    expect(
      hasActiveAddPagesPrompt({
        askBox: { hidden: false } as HTMLDivElement,
        askTurn: { hidden: true } as HTMLDivElement,
        shown: missingPagesQuestion,
      }),
    ).toBe(false);

    expect(
      hasActiveAddPagesPrompt({
        askBox: { hidden: false } as HTMLDivElement,
        askTurn: { hidden: false } as HTMLDivElement,
        shown: { ...missingPagesQuestion, options: [missingPagesQuestion.options[1]!] },
      }),
    ).toBe(false);
  });

  it('appends page 2, resets fileInput.value, and triggers readDocuments on add_pages', () => {
    const fileListeners = new Map<string, Array<(event?: unknown) => void>>();
    const dropzoneListeners = new Map<string, Array<(event?: unknown) => void>>();
    const ctaNode = { hidden: false };
    const clearBtn = { addEventListener: vi.fn() };
    const dropFilesChildren: unknown[] = [];

    class FakeElement {
      tagName: string;
      type = '';
      className = '';
      textContent = '';
      dataset: Record<string, string> = {};
      children: unknown[] = [];

      constructor(tag: string) {
        this.tagName = tag.toUpperCase();
      }

      append(...nodes: unknown[]) {
        this.children.push(...nodes);
      }

      querySelector() {
        return null;
      }

      addEventListener = vi.fn();
    }

    vi.stubGlobal('HTMLElement', FakeElement);
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(new Response(JSON.stringify({ matches: [] }), { status: 200 }))),
    );
    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      querySelector: (selector: string) => {
        if (selector === '#dropzone .dropzone-cta') return ctaNode;
        if (selector === '#file-clear') return clearBtn;
        return null;
      },
      createElement: (tag: string) => new FakeElement(tag),
    });

    const fileInput = {
      value: 'C:\\fakepath\\side1.png',
      files: null as unknown as FileList | null,
      click: vi.fn(),
      addEventListener: (name: string, fn: (event?: unknown) => void) => {
        const list = fileListeners.get(name) ?? [];
        list.push(fn);
        fileListeners.set(name, list);
      },
    };
    const cameraInput = {
      value: '',
      files: null as unknown as FileList | null,
      addEventListener: vi.fn(),
    };
    const dropzone = {
      dataset: {} as Record<string, string>,
      addEventListener: (name: string, fn: (event?: unknown) => void) => {
        const list = dropzoneListeners.get(name) ?? [];
        list.push(fn);
        dropzoneListeners.set(name, list);
      },
    };

    const readDocuments = vi.fn(() => Promise.resolve());
    const hidePostedReceipt = vi.fn();
    const hideDirectionConfirm = vi.fn();

    const ctx = {
      company: { id: 42 },
      fileInput,
      cameraInput,
      dropzone,
      dropFiles: {
        hidden: true,
        children: dropFilesChildren,
        replaceChildren(...nodes: unknown[]) {
          dropFilesChildren.splice(0, dropFilesChildren.length, ...nodes);
        },
      },
      dropMore: { hidden: true },
      dupWarning: { hidden: true },
      dupWarningTitle: { textContent: '' },
      dupWarningList: { replaceChildren: vi.fn() },
      warningList: { dataset: {} as Record<string, string> },
      reading: { hidden: true },
      submit: { disabled: false },
      askBox: { hidden: true },
      askTurn: { hidden: true },
      shown: null as SuggestionQuestion | null,
      chosen: [] as File[],
      fileDigests: new WeakMap<File, string | null>(),
      duplicateCheckSeq: 0,
      duplicateMatches: [],
      duplicateGroups: [],
      readingId: 'reading-1' as string | null,
      directionConfirmed: true,
      pendingAddPagesReread: false,
      actions: {
        hidePostedReceipt,
        hideDirectionConfirm,
        syncAiFillButton: vi.fn(),
        refreshCompactCard: vi.fn(),
        revealFields: vi.fn(),
        readDocuments,
        clearMarks: vi.fn(),
        setPartyText: vi.fn(),
        dropQuestions: vi.fn(),
        describing: vi.fn(),
      },
    } as unknown as KontantstromContext;

    createFileDuplicates(ctx);

    const page1 = new File(['page-1-content'], 'faktura-side1.png', { type: 'image/png' });
    const page2 = new File(['page-2-longer-content'], 'faktura-side2.png', { type: 'image/png' });
    const page3 = new File(['page-3-even-longer-content'], 'faktura-side3.png', {
      type: 'image/png',
    });

    // 1. Ordinary initial upload appends page 1, clears fileInput.value, and stays manual.
    fileInput.files = [page1] as unknown as FileList;
    for (const fn of fileListeners.get('change') ?? []) fn();
    expect(ctx.chosen).toEqual([page1]);
    expect(fileInput.value).toBe('');
    expect(readDocuments).not.toHaveBeenCalled();

    // 2. Cancelling after clicking add_pages resets the flag without re-reading.
    ctx.pendingAddPagesReread = true;
    for (const fn of fileListeners.get('cancel') ?? []) fn();
    expect(ctx.pendingAddPagesReread).toBe(false);
    expect(readDocuments).not.toHaveBeenCalled();

    // 3. Re-selecting the exact same page 1 after add_pages does not duplicate or re-read.
    ctx.pendingAddPagesReread = true;
    fileInput.value = 'C:\\fakepath\\faktura-side1.png';
    fileInput.files = [page1] as unknown as FileList;
    for (const fn of fileListeners.get('change') ?? []) fn();
    expect(ctx.chosen).toEqual([page1]);
    expect(fileInput.value).toBe('');
    expect(ctx.pendingAddPagesReread).toBe(false);
    expect(readDocuments).not.toHaveBeenCalled();

    // 4. Picking [page1, page2] after add_pages preserves page 1, appends page 2, and auto-reads.
    ctx.pendingAddPagesReread = true;
    ctx.readingId = 'reading-1';
    fileInput.value = 'C:\\fakepath\\faktura-side2.png';
    fileInput.files = [page1, page2] as unknown as FileList;
    for (const fn of fileListeners.get('change') ?? []) fn();
    expect(ctx.chosen).toEqual([page1, page2]);
    expect(fileInput.value).toBe('');
    expect(ctx.readingId).toBeNull();
    expect(ctx.pendingAddPagesReread).toBe(false);
    expect(readDocuments).toHaveBeenCalledTimes(1);

    // 5. Dragging page 3 onto the dropzone while an add_pages prompt is visible also auto-reads.
    ctx.askBox.hidden = false;
    ctx.askTurn.hidden = false;
    ctx.shown = missingPagesQuestion;
    for (const fn of dropzoneListeners.get('drop') ?? []) {
      fn({
        preventDefault: vi.fn(),
        dataTransfer: { files: [page3] },
      });
    }
    expect(ctx.chosen).toEqual([page1, page2, page3]);
    expect(readDocuments).toHaveBeenCalledTimes(2);
  });

  it('cancels an in-flight AI read when clearing or removing the last file even if legacy reading bar is hidden', () => {
    const cancelReading = vi.fn();
    const dropFiles = { hidden: true, children: [], replaceChildren: vi.fn() };
    const ctx = {
      company: { id: 1 },
      fileInput: { value: '', addEventListener: vi.fn() },
      cameraInput: { value: '', addEventListener: vi.fn() },
      dropzone: { dataset: {}, addEventListener: vi.fn() },
      dropFiles,
      dropMore: { hidden: true },
      dupWarning: { hidden: true },
      dupWarningTitle: { textContent: '' },
      dupWarningList: { replaceChildren: vi.fn() },
      warningList: { dataset: {} },
      reading: { hidden: true },
      aiFillBusy: true,
      reads: 3,
      submit: { disabled: true },
      form: { querySelector: () => null },
      touched: new Set<string>(),
      byAnswer: new Set<string>(),
      skipped: new Set<string>(),
      answers: [],
      chosen: [new File(['pdf'], 'dup.pdf', { type: 'application/pdf' })],
      fileDigests: new WeakMap<File, string | null>(),
      duplicateCheckSeq: 0,
      duplicateMatches: [],
      duplicateGroups: [],
      readingId: 'r1',
      directionConfirmed: false,
      pendingAddPagesReread: false,
      written: '',
      readWith: '',
      userPromptText: '',
      ownDescription: false,
      lastSuggestion: null,
      lastWarnedReadingKey: null,
      splitByAnswer: false,
      actions: {
        cancelReading,
        hidePostedReceipt: vi.fn(),
        hideDirectionConfirm: vi.fn(),
        syncAiFillButton: vi.fn(),
        refreshCompactCard: vi.fn(),
        revealFields: vi.fn(),
        readDocuments: vi.fn(),
        clearMarks: vi.fn(),
        setPartyText: vi.fn(),
        dropQuestions: vi.fn(),
        describing: vi.fn(),
      },
    } as unknown as KontantstromContext;

    vi.stubGlobal('document', {
      querySelector: (sel: string) => {
        if (sel === '#dropzone .dropzone-cta') return { hidden: false };
        if (sel === '#file-clear') return { addEventListener: vi.fn() };
        return null;
      },
      createElement: () => ({
        className: '',
        textContent: '',
        dataset: {},
        type: '',
        append: vi.fn(),
        addEventListener: vi.fn(),
      }),
    });

    const controller = createFileDuplicates(ctx);
    controller.clearFile();
    expect(cancelReading).toHaveBeenCalledTimes(1);
  });

  it('refuses to blank taxSelect when a 1-tap choice names an unavailable tax_code and syncs rent prompt on valid tax_code', () => {
    const syncRentVatPrompt = vi.fn();
    const syncPartialVatVisibility = vi.fn();
    const taxSelect = makeSelect(['0', '1'], '0');
    const ctx = {
      answers: [],
      splitting: false,
      splitByAnswer: false,
      typeSelect: makeSelect(['husleie'], 'husleie'),
      taxSelect,
      accountSelect: makeSelect(['6300'], '6300'),
      touched: new Set<string>(),
      byAnswer: new Set<string>(),
      unsent: false,
      catalogue: CATALOGUE,
      form: { querySelector: () => null },
      actions: {
        applyType: vi.fn(),
        markField: vi.fn(),
        syncPartialVatVisibility,
        syncRentVatPrompt,
        openSplit: vi.fn(),
        closeSplit: vi.fn(),
        fillTypes: vi.fn(),
        fillParties: vi.fn(),
        syncFormLabels: vi.fn(),
      },
    };
    const question: SuggestionQuestion = {
      key: 'rent_vat',
      field: 'tax_code',
      text: 'Er det MVA på fakturaen?',
      asked_by_model: false,
      options: [],
    };
    const unavailable: SuggestionOption = {
      label: 'Kode 86',
      type_code: null,
      tax_code: '86',
      split: false,
    };
    applyQuestionChoice({ ctx: ctx as never, advance: vi.fn() }, question, unavailable);
    expect(taxSelect.value).toBe('0');
    expect(syncRentVatPrompt).not.toHaveBeenCalled();

    const valid: SuggestionOption = {
      label: '25 % MVA',
      type_code: null,
      tax_code: '1',
      split: false,
    };
    applyQuestionChoice({ ctx: ctx as never, advance: vi.fn() }, question, valid);
    expect(taxSelect.value).toBe('1');
    expect(syncPartialVatVisibility).toHaveBeenCalledTimes(1);
    expect(syncRentVatPrompt).toHaveBeenCalledTimes(1);
  });

  it('computes exact BigInt øre in bulk import summary without float rounding drift', () => {
    expect(toOreBigInt('0.10') + toOreBigInt('0.20')).toBe(30n);
    expect(toOreBigInt('1250.50')).toBe(125050n);
    expect(toOreBigInt('-0.00')).toBe(0n);
    expect(toOreBigInt(null)).toBe(0n);
  });
});
