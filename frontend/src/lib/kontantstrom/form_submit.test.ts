import { afterEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  recordCashFlow: vi.fn(),
  editCashFlow: vi.fn(),
  recordComposite: vi.fn(),
  editComposite: vi.fn(),
  getSummary: vi.fn(),
  uploadDocument: vi.fn(),
}));

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    recordCashFlow: apiMocks.recordCashFlow,
    editCashFlow: apiMocks.editCashFlow,
    recordComposite: apiMocks.recordComposite,
    editComposite: apiMocks.editComposite,
    getSummary: apiMocks.getSummary,
    uploadDocument: apiMocks.uploadDocument,
  };
});

import type { CashFlowEntry, Company, CompanyCatalogue } from '../api';
import { createFormSubmit } from './form_submit';
import type { KontantstromContext } from './state';

function makeContext(permissions: string[]): {
  ctx: KontantstromContext;
  getResolveRecord: () => ((entry: CashFlowEntry) => void) | null;
} {
  let resolveRecord: ((entry: CashFlowEntry) => void) | null = null;
  apiMocks.recordCashFlow.mockImplementation(
    () =>
      new Promise<CashFlowEntry>((resolve) => {
        resolveRecord = resolve;
      }),
  );

  const company = {
    id: 10,
    name: 'Test AS',
    orgnr: '938193045',
    role: 'member',
    permissions,
  } as unknown as Company;

  const catalogue = {
    vat_registered: true,
    vat_registered_from: null,
    vat_registered_until: null,
    max_attachment_bytes: 10_000_000,
    segments: [],
    types: [
      {
        code: 'bankgebyr',
        label: 'Bankgebyr',
        direction: 'ut',
        account_number: '7770',
        default_tax_code: '0',
        note: '',
        reverses: null,
        account_type: 'kostnad',
        books_as: 'ut',
        requires_bilag: false,
      },
    ],
    tax_codes: [
      { code: '0', description: 'Ingen mva', rate_percent: '0', kind: null },
    ],
    accounts: [],
  } as unknown as CompanyCatalogue;

  const formFieldsData = new Map<string, string>([
    ['type_code', 'bankgebyr'],
    ['occurred_on', '2026-12-20'],
    ['gross_amount', '150.00'],
    ['description', 'Månedsgebyr'],
    ['tax_code', '0'],
    ['payment_method', 'bank'],
    ['account_number', ''],
  ]);

  vi.stubGlobal(
    'FormData',
    class FakeFormData {
      get(key: string) {
        return formFieldsData.get(key) ?? null;
      }
    },
  );

  const dummyBtn = () => ({
    disabled: false,
    hidden: false,
    textContent: '',
    addEventListener: vi.fn(),
    setAttribute: vi.fn(),
    removeAttribute: vi.fn(),
    getAttribute: vi.fn(() => null),
  });

  vi.stubGlobal('document', {
    querySelector: (sel: string) => {
      if (sel === '#cancel-edit-button' || sel === '#manual-entry') return dummyBtn();
      if (sel === '#date-input') return { value: '2026-12-20', dispatchEvent: vi.fn() };
      return dummyBtn();
    },
  });

  const ctx = {
    company,
    catalogue,
    splitting: false,
    editing: null,
    lastPosted: null,
    lastSuggestion: null,
    chosen: [],
    answers: [],
    asked: [],
    skipped: new Set<string>(),
    touched: new Set<string>(),
    byAnswer: new Set<string>(),
    userPromptText: '',
    directionConfirmed: false,
    bypassMissingBilagOnce: false,
    compactEditorOpened: false,
    lastFormTitle: '',
    receiptBox: { hidden: true },
    receiptTitle: { textContent: '' },
    receiptMeta: { textContent: '' },
    receiptClose: dummyBtn(),
    receiptEdit: dummyBtn(),
    receiptShow: dummyBtn(),
    editingNote: { textContent: '', hidden: true },
    cancelEdit: { hidden: true },
    formStatus: { textContent: '', hidden: true, dataset: {} },
    pageStatus: { textContent: '', hidden: true, dataset: {} },
    formTitle: { textContent: '' },
    modeSwitch: { hidden: false },
    modeSwitchUt: dummyBtn(),
    modeSwitchInn: dummyBtn(),
    submit: dummyBtn(),
    formFields: { hidden: false },
    manualRow: { hidden: true },
    formCard: { scrollIntoView: vi.fn() },
    form: {
      addEventListener: vi.fn(),
      querySelector: () => null,
      reset: vi.fn(),
    },
    typeSelect: { value: 'bankgebyr' },
    taxSelect: { value: '0' },
    vatAmountInput: { value: '' },
    partialVatDetails: { open: false },
    internalNoteInput: { value: '' },
    internalNoteDetails: { open: false },
    descriptionBox: { value: 'Månedsgebyr', disabled: false },
    dimensionFields: {},
    actions: {
      movement: () => 'ut',
      chosenDimensions: () => [],
      chosenParty: vi.fn().mockResolvedValue(null),
      setCompactBusy: vi.fn(),
      syncAiFillButton: vi.fn(),
      applyDescriptionPlaceholder: vi.fn(),
      compositeLines: vi.fn(),
      openMissingBilagDialog: vi.fn(),
      closeSplit: vi.fn(),
      clearFile: vi.fn(),
      fillTypes: vi.fn(),
      fillParties: vi.fn(),
      syncPaymentMethodGuard: vi.fn(),
      syncPartialVatVisibility: vi.fn(),
      hideCompactCard: vi.fn(),
      loadRegisterPage: vi.fn().mockResolvedValue([]),
      renderSummary: vi.fn(),
      focusRegisterEntry: vi.fn(),
    },
  } as unknown as KontantstromContext;

  return { ctx, getResolveRecord: () => resolveRecord };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('createFormSubmit double-booking and permission guards', () => {
  it('blocks a second concurrent submitForm() call while a posting is in flight', async () => {
    const { ctx, getResolveRecord } = makeContext(['ledger:read', 'ledger:write']);
    const controller = createFormSubmit(ctx);

    controller.submitForm();
    controller.submitForm();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(apiMocks.recordCashFlow).toHaveBeenCalledTimes(1);
    expect(ctx.submit.disabled).toBe(true);

    // Resolve the first posting cleanly so no dangling promises remain.
    apiMocks.getSummary.mockResolvedValue({ entry_count: 1 });
    getResolveRecord()?.({
      id: 42,
      voucher_no: '2026-0042',
      direction: 'ut',
      gross_amount: '150.00',
      type_label: 'Bankgebyr',
      description: 'Månedsgebyr',
      attachments: [],
    } as unknown as CashFlowEntry);
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(ctx.submit.disabled).toBe(false);
  });

  it('fails closed when ledger:write permission is absent', async () => {
    const { ctx } = makeContext(['ledger:read']);
    const controller = createFormSubmit(ctx);

    controller.submitForm();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(apiMocks.recordCashFlow).not.toHaveBeenCalled();
  });
});
