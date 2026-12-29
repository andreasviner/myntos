import { afterEach, describe, expect, it, vi } from 'vitest';

const registerInvoicePaymentMock = vi.fn();
const createInvoiceReminderMock = vi.fn();
const getInvoiceRemindersMock = vi.fn();
const listRecurringRunsMock = vi.fn();

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    registerInvoicePayment: (...args: unknown[]) => registerInvoicePaymentMock(...args),
    createInvoiceReminder: (...args: unknown[]) => createInvoiceReminderMock(...args),
    getInvoiceReminders: (...args: unknown[]) => getInvoiceRemindersMock(...args),
    listRecurringRuns: (...args: unknown[]) => listRecurringRunsMock(...args),
  };
});

import type { Faktura, FakturaDraft, RecurringInvoice } from '../api';
import { updateCreditPartialPreview } from './credit_redate';
import { closeBuyerResults } from './customer';
import { completeProposalFill } from './draft_ai';
import { catalogueRatePercent, rateFor } from './lines';
import { submitPayment } from './payments';
import { closeRecurringHistory, openRecurringHistory } from './recurring_history';
import { recalculateRecurringTotals } from './recurring_lines';
import { submitReminder } from './reminders_writeoff';
import { setLogoPreviewData } from './settings_logo';
import type { FakturaContext } from './state';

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

class StubEl {
  tagName: string;
  className = '';
  textContent = '';
  value = '';
  href = '';
  checked = false;
  disabled = false;
  hidden = false;
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: StubEl[] = [];
  classList = {
    add: () => {},
    remove: () => {},
    toggle: () => false,
  };

  get firstElementChild(): StubEl | null {
    return this.children[0] ?? null;
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase();
  }

  setAttribute(name: string, val: string): void {
    this.attributes.set(name, val);
  }

  removeAttribute(name: string): void {
    this.attributes.delete(name);
  }

  append(...nodes: Array<StubEl | string>): void {
    for (const node of nodes) {
      if (typeof node === 'string') {
        const span = new StubEl('span');
        span.textContent = node;
        this.children.push(span);
      } else {
        this.children.push(node);
      }
    }
  }

  replaceChildren(...nodes: Array<StubEl | string>): void {
    this.children = [];
    this.append(...nodes);
  }

  scrollIntoView(): void {
    // no-op
  }
}

afterEach(() => {
  registerInvoicePaymentMock.mockReset();
  createInvoiceReminderMock.mockReset();
  getInvoiceRemindersMock.mockReset();
  listRecurringRunsMock.mockReset();
  vi.unstubAllGlobals();
});

describe('faktura audit pass 1 regressions', () => {
  it('computes full 25% VAT in recurring totals even when main invoice form has reverse_charge checked', () => {
    const els: Record<string, StubEl> = {
      '#recurring-total-discount-row': new StubEl(),
      '#recurring-total-discount': new StubEl(),
      '#recurring-total-net': new StubEl(),
      '#recurring-total-vat': new StubEl(),
      '#recurring-total-gross': new StubEl(),
      '#recurring-part-3-summary': new StubEl(),
      '#recurring-part-3': new StubEl('details'),
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => els[sel] ?? null,
    });

    const rowValues: Record<string, string> = {
      description: 'Månedlig drift',
      quantity: '1',
      unit_price: '10000,00',
      discount_percent: '0',
      tax_code: '3',
    };
    const fakeTr = {
      dataset: {} as Record<string, string>,
      querySelector: (sel: string) => {
        const m = /\[name="([^"]+)"\]/.exec(sel);
        return m ? { value: rowValues[m[1]!] ?? '' } : null;
      },
    };
    const mainFormFields: Record<string, { value?: string; checked?: boolean }> = {
      reverse_charge: { checked: true },
    };
    const recFormFields: Record<string, { value?: string; checked?: boolean }> = {
      document_discount_mode: { value: 'none' },
      document_discount_value: { value: '' },
      reverse_charge: { checked: false },
      currency_code: { value: 'NOK' },
    };

    const ctx = {
      dom: {
        form: {
          querySelector: (sel: string) => {
            const m = /\[name="([^"]+)"\]/.exec(sel);
            return m ? (mainFormFields[m[1]!] ?? null) : null;
          },
        },
        recurringForm: {
          querySelector: (sel: string) => {
            const m = /\[name="([^"]+)"\]/.exec(sel);
            return m ? (recFormFields[m[1]!] ?? null) : null;
          },
        },
        recurringLinesBody: {
          querySelectorAll: () => [fakeTr],
        },
      },
      state: {
        catalogue: {
          tax_options: [{ tax_code: '3', rate_percent: '25', label: '25 %', note: '' }],
        },
      },
      actions: {
        rateFor: (code: string) => rateFor(ctx, code),
      },
    } as unknown as FakturaContext;

    expect(catalogueRatePercent(ctx, '3')).toBe(25);
    expect(rateFor(ctx, '3')).toBe(0); // main form has reverse_charge=true

    recalculateRecurringTotals(ctx);

    expect(els['#recurring-total-net']!.textContent.replace(/\u00a0/g, ' ')).toBe('10 000,00 kr');
    expect(els['#recurring-total-vat']!.textContent.replace(/\u00a0/g, ' ')).toBe('2 500,00 kr');
    expect(els['#recurring-total-gross']!.textContent.replace(/\u00a0/g, ' ')).toBe('12 500,00 kr');
  });

  it('calculates partial credit preview in invoice currency and ignores main form reverse_charge', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    const rowValues: Record<string, string> = {
      quantity: '2',
      unit_price: '500,00',
      discount_percent: '0',
    };
    const fakeTr = {
      dataset: { taxCode: '3', taxRatePercent: '25' },
      querySelector: (sel: string) => {
        const m = /\[name="([^"]+)"\]/.exec(sel);
        return m ? { value: rowValues[m[1]!] ?? '' } : null;
      },
    };
    const previewEl = new StubEl('p');
    const ctx = {
      dom: {
        form: {
          querySelector: () => ({ checked: true }),
        },
        creditLinesBody: { querySelectorAll: () => [fakeTr] },
        creditPartialPreview: previewEl,
      },
      state: {
        crediting: {
          currency_code: 'EUR',
          reverse_charge: false,
          gross_total: '1250.00',
          remaining_creditable: '1250.00',
        } as unknown as Faktura,
        catalogue: {
          tax_options: [{ tax_code: '3', rate_percent: '25' }],
        },
      },
    } as unknown as FakturaContext;

    updateCreditPartialPreview(ctx);

    const text = previewEl.textContent.replace(/\u00a0/g, ' ');
    expect(text).toContain('EUR 1 250,00');
    expect(text).not.toMatch(/\bkr\b/);
  });

  it('preserves DraftedLine.discount_percent in completeProposalFill instead of forcing 0', () => {
    const statusEl = new StubEl('p');
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => (sel === '#fill-status' ? statusEl : null),
    });

    const addedLines: unknown[] = [];
    const ctx = {
      dom: {
        form: { querySelector: () => null },
        fakturaFields: { hidden: false },
        manualRow: { hidden: true },
        noteDetails: { open: false, dataset: {} as Record<string, string> },
        partySelect: { value: '' },
        linesBox: { querySelectorAll: () => [] },
      },
      state: {
        parties: [],
        untouched: {},
        buyerDraft: {
          buyer_orgnr: '',
          buyer_name: '',
          buyer_address_line: '',
          buyer_postal_code: '',
          buyer_city: '',
          buyer_country: 'NO',
        },
        buyerEditOpen: false,
        buyerSearchOpen: false,
      },
      actions: {
        addLine: (preset: unknown) => addedLines.push(preset),
        renumber: vi.fn(),
        recalculate: vi.fn(),
        updateBuyerContext: vi.fn(),
        updateNoteSummary: vi.fn(),
        updateAdvancedSummary: vi.fn(),
        lookupBuyerOrgnr: vi.fn(),
        syncInvoiceVatState: vi.fn(),
        buildPayload: () => ({ ok: false as const, message: 'incomplete', focus: () => {} }),
      },
    } as unknown as FakturaContext;

    const proposal: FakturaDraft = {
      party_id: null,
      party_match: null,
      buyer_name: 'Kunde AS',
      buyer_orgnr: null,
      buyer_orgnr_source: null,
      buyer_register_suggestion: null,
      buyer_address_line: null,
      buyer_postal_code: null,
      buyer_city: null,
      buyer_is_business: true,
      invoice_email: null,
      delivery_date: null,
      delivery_place: null,
      due_date: null,
      buyer_reference: null,
      order_reference: null,
      note: null,
      lines: [
        {
          description: 'Konsulent',
          quantity: '2',
          unit_code: 'HUR',
          unit_price: '1000.00',
          tax_code: '3',
          discount_percent: '12.5',
        },
      ],
      warnings: [],
    };

    completeProposalFill(ctx, proposal);

    expect(addedLines).toHaveLength(1);
    expect((addedLines[0] as { discount_percent: string }).discount_percent).toBe('12.5');
  });

  it('invalidates in-flight buyer search ticket when closing buyer results', () => {
    const searchInput = new StubEl('input');
    const results = new StubEl('div');
    const ctx = {
      dom: { buyerResults: results, buyerSearchInput: searchInput },
      state: { buyerSearchTimer: undefined, buyerSearchTicket: 5, buyerActiveIndex: 2 },
    } as unknown as FakturaContext;

    closeBuyerResults(ctx);

    expect(ctx.state.buyerSearchTicket).toBe(6);
    expect(results.hidden).toBe(true);
    expect(ctx.state.buyerActiveIndex).toBe(-1);
  });

  it('ignores double-submit and stale panel responses in submitPayment', async () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    class FakeFormData {
      private map = new Map<string, string>([
        ['paid_on', '2026-05-10'],
        ['amount', '500,00'],
        ['settled_foreign_amount', ''],
        ['payment_method', 'bank'],
      ]);
      get(key: string): string | null {
        return this.map.get(key) ?? null;
      }
    }
    vi.stubGlobal('FormData', FakeFormData);

    const req = deferred<Faktura>();
    registerInvoicePaymentMock.mockReturnValueOnce(req.promise);

    const paymentSubmit = new StubEl('button');
    const paymentStatus = new StubEl('p');
    const refreshAfterPayment = vi.fn().mockResolvedValue(undefined);
    const ctx = {
      dom: {
        paymentForm: { querySelector: () => null },
        paymentSubmit,
        paymentStatus,
      },
      state: {
        company: { id: 1 },
        paying: { id: 10, currency_code: 'NOK', document_number: '2026-001' } as unknown as Faktura,
      },
      actions: { refreshAfterPayment, refresh: vi.fn().mockResolvedValue(undefined) },
    } as unknown as FakturaContext;

    const p1 = submitPayment(ctx);
    expect(paymentSubmit.disabled).toBe(true);

    // Second concurrent submit must be ignored
    await submitPayment(ctx);
    expect(registerInvoicePaymentMock).toHaveBeenCalledTimes(1);

    // User closes payment panel before response arrives
    ctx.state.paying = null;
    req.resolve({
      id: 10,
      currency_code: 'NOK',
      document_number: '2026-001',
      payment_state: 'betalt',
      payments: [],
    } as unknown as Faktura);
    await p1;

    expect(ctx.state.paying).toBeNull();
    expect(paymentStatus.textContent).toBe('');
    expect(paymentSubmit.disabled).toBe(false);
  });

  it('does not falsely report reminder creation failure if panel closes or overview refresh fails', async () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    const createReq = deferred<{ kind: 'purring'; sequence_no: number; voucher_no: string | null }>();
    createInvoiceReminderMock.mockReturnValueOnce(createReq.promise);
    getInvoiceRemindersMock.mockRejectedValueOnce(new Error('network blip'));

    const reminderSubmit = new StubEl('button');
    const reminderStatus = new StubEl('p');
    const refreshAfterPayment = vi.fn().mockResolvedValue(undefined);
    const ctx = {
      dom: {
        reminderKindSelect: { value: 'purring' },
        reminderSentInput: { value: '2026-05-10' },
        reminderDueInput: { value: '2026-05-24' },
        reminderFeeInput: { value: '35,00' },
        reminderInterestInput: { checked: false },
        reminderNoteInput: { value: '' },
        reminderSubmit,
        reminderStatus,
      },
      state: {
        company: { id: 1 },
        reminding: { id: 55, document_number: '2026-055' } as unknown as Faktura,
      },
      actions: { refreshAfterPayment },
    } as unknown as FakturaContext;

    const p = submitReminder(ctx);
    expect(reminderSubmit.disabled).toBe(true);

    // Even if overview reload rejects after reminder was created, status stays ok!
    createReq.resolve({ kind: 'purring', sequence_no: 1, voucher_no: 'B-9' });
    await p;

    expect(reminderStatus.dataset.tone).toBe('ok');
    expect(reminderStatus.textContent).toContain('Purring nr. 1 er opprettet');
    expect(refreshAfterPayment).toHaveBeenCalledTimes(1);
  });

  it('drops stale recurring history responses when switching templates or closing history', async () => {
    const els: Record<string, StubEl> = {
      '#recurring-history-card': new StubEl(),
      '#recurring-history-body': new StubEl('tbody'),
      '#recurring-history-status': new StubEl('p'),
      '#recurring-history-empty': new StubEl('p'),
      '#recurring-history-table-wrap': new StubEl('div'),
      '#recurring-history-title': new StubEl('h3'),
      '#recurring-history-subtitle': new StubEl('p'),
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => els[sel] ?? null,
      createElement: (tag: string) => new StubEl(tag),
    });

    const reqA = deferred<Array<Record<string, unknown>>>();
    const reqB = deferred<Array<Record<string, unknown>>>();
    listRecurringRunsMock.mockReturnValueOnce(reqA.promise).mockReturnValueOnce(reqB.promise);

    const ctx = { state: { company: { id: 7 } } } as unknown as FakturaContext;
    const tplA = { id: 1, title: 'Avtale A', party_name: 'Kunde A' } as unknown as RecurringInvoice;
    const tplB = { id: 2, title: 'Avtale B', party_name: 'Kunde B' } as unknown as RecurringInvoice;

    const pA = openRecurringHistory(ctx, tplA);
    const pB = openRecurringHistory(ctx, tplB);

    reqB.resolve([
      {
        scheduled_for: '2026-06-01',
        executed_at: '2026-06-01T08:00:00Z',
        trigger: 'automatisk',
        status: 'sendt',
        sales_document_id: 99,
        document_number: '2026-099',
        error_message: null,
        delivery_summary: 'Sendt B',
      },
    ]);
    await pB;
    expect(els['#recurring-history-body']!.children).toHaveLength(1);

    // Older slower response for template A resolves later and must be ignored
    reqA.resolve([
      {
        scheduled_for: '2026-05-01',
        executed_at: '2026-05-01T08:00:00Z',
        trigger: 'manuell',
        status: 'utkast',
        sales_document_id: 88,
        document_number: null,
        error_message: null,
        delivery_summary: 'Stale A',
      },
    ]);
    await pA;
    expect(els['#recurring-history-body']!.children).toHaveLength(1);

    // Closing invalidates any future resolution too
    closeRecurringHistory();
    expect(els['#recurring-history-card']!.hidden).toBe(true);
  });

  it('rejects non-raster/unsafe logo data URLs in setLogoPreviewData for defense-in-depth', () => {
    vi.stubGlobal('HTMLImageElement', class FakeImg {});
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      getElementById: () => null,
      querySelector: () => null,
      createElement: (tag: string) => new StubEl(tag),
    });
    const logoPreviewBox = new StubEl('div');
    const advancedLogoThumb = new StubEl('div');
    const ctx = {
      dom: {
        logoActions: new StubEl(),
        advancedLogoDisclosure: new StubEl(),
        advancedLogoActions: new StubEl(),
        logoSelectorName: new StubEl(),
        logoSelectorOrgnr: new StubEl(),
        advancedLogoCurrent: new StubEl(),
        logoPreviewBox,
        advancedLogoThumb,
        logoPreviewWrap: new StubEl(),
        logoDropHint: new StubEl(),
        logoEmptyDrop: new StubEl(),
        logoEmptyHint: new StubEl(),
        logoDeleteBtn: new StubEl(),
        advancedLogoBar: new StubEl(),
        advancedLogoEmptyDrop: new StubEl(),
        advancedLogoDeleteBtn: new StubEl(),
        logoUploadBtn: new StubEl('button'),
        advancedLogoUploadBtn: new StubEl('button'),
        logoSelectorAvatar: new StubEl(),
      },
      state: {
        company: {
          id: 1,
          name: 'Test AS',
          orgnr: '938193045',
          has_logo: true,
          logo_layout: 'top_left',
          invoice_pdf_style: 'standard',
        },
        mayWriteBooks: true,
        currentLogoDataUrl: null,
      },
      widgets: {
        logoLayoutPicker: { sync: vi.fn() },
        advancedLogoLayoutPicker: { sync: vi.fn() },
        emailLogoLayoutPicker: { sync: vi.fn() },
      },
    } as unknown as FakturaContext;

    setLogoPreviewData(ctx, 'data:image/svg+xml;base64,PHN2Zz48c2NyaXB0Lz48L3N2Zz4=');
    expect(ctx.state.currentLogoDataUrl).toBeNull();
    expect(logoPreviewBox.children).toHaveLength(0);
    expect(advancedLogoThumb.children).toHaveLength(0);

    const safePng = 'data:image/png;base64,iVBORw0KGgo=';
    setLogoPreviewData(ctx, safePng);
    expect(ctx.state.currentLogoDataUrl).toBe(safePng);
    expect(logoPreviewBox.children).toHaveLength(1);
    expect((logoPreviewBox.children[0] as unknown as { src: string }).src).toBe(safePng);
  });
});
