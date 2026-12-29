import { afterEach, describe, expect, it, vi } from 'vitest';

const requestBlobMock = vi.fn();
const triggerBlobDownloadMock = vi.fn();
const deleteInvoiceExtraAttachmentMock = vi.fn();
const getFakturaMock = vi.fn();
const listRecurringInvoicesMock = vi.fn();
const getInvoiceNumberSeriesMock = vi.fn();

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>();
  return {
    ...actual,
    requestBlob: (...args: unknown[]) => requestBlobMock(...args),
    getFaktura: (...args: unknown[]) => getFakturaMock(...args),
    listRecurringInvoices: (...args: unknown[]) => listRecurringInvoicesMock(...args),
    getInvoiceNumberSeries: (...args: unknown[]) => getInvoiceNumberSeriesMock(...args),
  };
});

vi.mock('../api_portal', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api_portal')>();
  return {
    ...actual,
    deleteInvoiceExtraAttachment: (...args: unknown[]) =>
      deleteInvoiceExtraAttachmentMock(...args),
  };
});

vi.mock('../dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../dom')>();
  return {
    ...actual,
    triggerBlobDownload: (...args: unknown[]) => triggerBlobDownloadMock(...args),
  };
});

import { ApiError, type Company, type Faktura, type InvoiceAttachmentSummary, type RecurringInvoice } from '../api';
import {
  removeCardAttachment,
  renderDraftAttachments,
  renderReadOnlyAttachmentList,
} from './attachments';
import { formatCompactPercent, formatCompactQuantity } from './compact_review';
import {
  computeFxSettlementPreview,
  computeInvoiceTotalsExact,
  roundDecimalString,
} from './decimal_math';
import {
  downloadFakturaEhf,
  downloadFakturaPdf,
  downloadInvoiceExtraAttachment,
  downloadReminderPdf,
  sanitizeDownloadFilename,
} from './downloads';
import { renderCompactDraftCard } from './inline_invoice_compact';
import type { InlineInvoiceEnv } from './inline_invoice_payload';
import { renderIssuedReceiptCard } from './inline_invoice_views';
import { updatePaymentFxPreview } from './payments';
import { refreshRecurring } from './recurring';
import { updateRefundFxPreview } from './refunds';
import { openWriteOff } from './reminders_writeoff';
import { renderDone } from './review';
import { refreshNumberSeries } from './settings_series';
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

type Listener = (ev: unknown) => void;

class StubNode {
  tagName: string;
  id = '';
  className = '';
  textContent = '';
  value = '';
  href = '';
  type = '';
  min = '';
  max = '';
  checked = false;
  disabled = false;
  hidden = false;
  isConnected = true;
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: StubNode[] = [];
  onclick: ((ev: unknown) => void) | null = null;
  onchange: ((ev: unknown) => void) | null = null;
  private listeners = new Map<string, Listener[]>();

  classList = {
    add: () => {},
    remove: () => {},
    toggle: () => false,
  };

  constructor(tag = 'div') {
    this.tagName = tag.toUpperCase();
  }

  hasAttribute(name: string): boolean {
    return this.attributes.has(name);
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  setAttribute(name: string, val: string): void {
    this.attributes.set(name, val);
  }

  removeAttribute(name: string): void {
    this.attributes.delete(name);
  }

  addEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  dispatch(type: string): void {
    const ev = { type, target: this, preventDefault: () => undefined };
    if (type === 'click' && this.onclick) this.onclick(ev);
    for (const fn of this.listeners.get(type) ?? []) {
      fn(ev);
    }
  }

  append(...nodes: Array<StubNode | string>): void {
    for (const node of nodes) {
      if (typeof node === 'string') {
        const span = new StubNode('span');
        span.textContent = node;
        this.children.push(span);
      } else {
        this.children.push(node);
      }
    }
  }

  replaceChildren(...nodes: Array<StubNode | string>): void {
    this.children = [];
    this.append(...nodes);
  }

  insertAdjacentElement(_where: string, node: StubNode): StubNode {
    this.children.push(node);
    return node;
  }

  scrollIntoView(): void {
    // no-op
  }

  findAll(predicate: (n: StubNode) => boolean): StubNode[] {
    const out: StubNode[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) {
      out.push(...child.findAll(predicate));
    }
    return out;
  }
}

afterEach(() => {
  requestBlobMock.mockReset();
  triggerBlobDownloadMock.mockReset();
  deleteInvoiceExtraAttachmentMock.mockReset();
  getFakturaMock.mockReset();
  listRecurringInvoicesMock.mockReset();
  getInvoiceNumberSeriesMock.mockReset();
  vi.unstubAllGlobals();
});

describe('faktura audit pass 2: safe requestBlob downloads & filename sanitization', () => {
  it('sanitizes server-supplied filenames against traversal, control chars, and dot-only names', () => {
    expect(sanitizeDownloadFilename('../../etc/passwd\r\n.pdf', 'fallback.pdf')).toBe(
      '_.._etc_passwd.pdf',
    );
    expect(sanitizeDownloadFilename('...///', 'fallback.pdf')).toBe('___');
    expect(sanitizeDownloadFilename('....', 'fallback.pdf')).toBe('fallback.pdf');
    expect(sanitizeDownloadFilename('invoice "2026:01*?.pdf', 'fallback.pdf')).toBe(
      'invoice 202601.pdf',
    );
    expect(sanitizeDownloadFilename(null, 'fast-faktura-forhandsvisning.pdf')).toBe(
      'fast-faktura-forhandsvisning.pdf',
    );
  });

  it('routes extra attachment downloads in attachments.ts through requestBlob with zero raw API hrefs', async () => {
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      createElement: (tag: string) => new StubNode(tag),
    });

    const blob = new Blob(['pdf-bytes'], { type: 'application/pdf' });
    requestBlobMock.mockResolvedValue(blob);

    const listEl = new StubNode('ul');
    const vedleggList = new StubNode('ul');
    const vedleggQuota = new StubNode('span');
    const pageStatus = new StubNode('p');
    const vedleggStatus = new StubNode('p');

    const att: InvoiceAttachmentSummary = {
      id: 91,
      filename: '../timeliste 2026.pdf',
      content_type: 'application/pdf',
      size_bytes: 2048,
      ehf_compatible: true,
      included_in_ehf: false,
      created_at: '2026-05-01T10:00:00Z',
    };
    const doc = { id: 42, status: 'utkast' } as unknown as Faktura;

    const ctx = {
      dom: {
        vedleggList,
        vedleggQuota,
        vedleggStatus,
        pageStatus,
      },
      state: {
        company: { id: 7 },
        mayWrite: true,
        editing: doc,
        draftAttachments: [att],
        pendingAttachments: [],
      },
    } as unknown as FakturaContext;

    renderReadOnlyAttachmentList(
      ctx,
      listEl as unknown as HTMLUListElement,
      doc,
      [att],
      undefined,
      pageStatus as unknown as HTMLElement,
    );
    renderDraftAttachments(ctx);

    // Zero raw <a href="/api/v1/..."> links exist in either rendered list!
    expect(listEl.findAll((n) => n.tagName === 'A')).toHaveLength(0);
    expect(vedleggList.findAll((n) => n.tagName === 'A')).toHaveLength(0);

    const buttons = listEl.findAll((n) => n.tagName === 'BUTTON');
    expect(buttons).toHaveLength(2); // filename button + "Last ned" button
    buttons[0]!.dispatch('click');
    await Promise.resolve();
    await Promise.resolve();

    expect(requestBlobMock).toHaveBeenCalledWith(
      '/api/v1/companies/7/utsendelse/faktura/42/vedlegg/91',
      { cache: 'no-store' },
    );
    expect(triggerBlobDownloadMock).toHaveBeenCalledWith(blob, '_timeliste 2026.pdf', 4000);
  });

  it('guards download helpers against double clicks, invalid IDs, and surfaces ApiError messages', async () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    const statusEl = new StubNode('p');
    const btn = new StubNode('button');

    // Invalid IDs are refused without touching fetch/requestBlob
    await downloadFakturaPdf(0, { id: 5 }, btn as unknown as HTMLElement, statusEl as unknown as HTMLElement);
    expect(requestBlobMock).not.toHaveBeenCalled();
    expect(statusEl.textContent).toBe('Ugyldig forespørselsadresse.');

    // Concurrent click while download is in flight is ignored
    const pending = deferred<Blob>();
    requestBlobMock.mockReturnValueOnce(pending.promise);
    const p1 = downloadFakturaEhf(
      3,
      { id: 88, document_number: '2026-0088', document_type: 'faktura' },
      btn as unknown as HTMLElement,
      statusEl as unknown as HTMLElement,
    );
    expect(btn.disabled).toBe(true);
    await downloadFakturaEhf(
      3,
      { id: 88, document_number: '2026-0088', document_type: 'faktura' },
      btn as unknown as HTMLElement,
      statusEl as unknown as HTMLElement,
    );
    expect(requestBlobMock).toHaveBeenCalledTimes(1);

    pending.reject(new ApiError(403, 'Manglende tilgang til filen.', 'permission_denied'));
    await p1;
    expect(btn.disabled).toBe(false);
    expect(statusEl.textContent).toBe('Manglende tilgang til filen.');

    // Reminder PDF and extra attachment routes use expected tenant-scoped API paths
    const remBlob = new Blob(['rem'], { type: 'application/pdf' });
    requestBlobMock.mockResolvedValueOnce(remBlob);
    await downloadReminderPdf(
      3,
      88,
      { id: 12, kind: 'purring', sequence_no: 2 },
      btn as unknown as HTMLElement,
      statusEl as unknown as HTMLElement,
    );
    expect(requestBlobMock).toHaveBeenLastCalledWith(
      '/api/v1/companies/3/faktura/88/purringer/12/pdf',
      { cache: 'no-store' },
    );
    expect(triggerBlobDownloadMock).toHaveBeenLastCalledWith(remBlob, 'purring-2.pdf', 4000);

    const attBlob = new Blob(['att'], { type: 'application/pdf' });
    requestBlobMock.mockResolvedValueOnce(attBlob);
    await downloadInvoiceExtraAttachment(
      3,
      88,
      { id: 44, filename: 'vedlegg.pdf' },
      btn as unknown as HTMLElement,
      statusEl as unknown as HTMLElement,
    );
    expect(requestBlobMock).toHaveBeenLastCalledWith(
      '/api/v1/companies/3/utsendelse/faktura/88/vedlegg/44',
      { cache: 'no-store' },
    );
  });
});

describe('faktura audit pass 2: faktura-role permissions (canInCompany) & zero-books isolation', () => {
  const fakturaRoleCompany = {
    id: 15,
    name: 'Salg AS',
    orgnr: '938386730',
    city: 'Oslo',
    bank_accounts: [],
    is_test: false,
    permissions: ['invoices:read', 'invoices:write', 'customers:read'],
  } as unknown as Company;

  const issuedDoc = {
    id: 101,
    document_type: 'faktura',
    status: 'utstedt',
    document_number: '2026-0101',
    buyer_name: 'Kunde AS',
    buyer_orgnr: '911111111',
    buyer_is_business: true,
    currency_code: 'NOK',
    due_date: '2026-06-20',
    payment_reference: null,
    payment_reference_auto: false,
    gross_total: '1250.00',
    net_total: '1000.00',
    vat_total: '250.00',
    voucher_id: 500,
    has_ehf: true,
    ehf_sending: null,
    attachments: [],
    lines: [],
    subtotals: [],
    markings: [],
    violations: [],
    payments: [],
    seller_bank_account: '12345678901',
    bank_account_id: null,
    issue_date: '2026-06-06',
    delivery_date: '2026-06-06',
    delivery_place: 'Oslo',
    buyer_reference: null,
    order_reference: null,
    note: null,
    reverse_charge: false,
    overdue: false,
    payment_state: 'ubetalt',
    paid_amount: '0.00',
    outstanding: '1250.00',
  } as unknown as Faktura;

  it('hides /bilag/ link on done card when mayReadBooks is false and uses safe download handlers', () => {
    const els: Record<string, StubNode> = {
      '#done-title': new StubNode('h2'),
      '#done-hint': new StubNode('p'),
      '#done-status': new StubNode('p'),
      '#done-pdf': new StubNode('a'),
      '#done-ehf': new StubNode('a'),
      '#done-attachments-list': new StubNode('ul'),
      '#done-attachments': new StubNode('div'),
      '#done-bilag': new StubNode('a'),
      '#done-send': new StubNode('button'),
      '#done-sending': new StubNode('p'),
      '#done-card': new StubNode('div'),
      '#form-card': new StubNode('div'),
      '#cancel-edit-faktura': new StubNode('button'),
      '#review-card': new StubNode('div'),
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => els[sel] ?? null,
      getElementById: (id: string) => els[`#${id}`] ?? null,
      createElement: (tag: string) => new StubNode(tag),
    });

    const ctx = {
      dom: {
        reviewPdfDialog: { open: false, close: vi.fn() },
      },
      state: {
        company: fakturaRoleCompany,
        mayWrite: true,
        mayReadBooks: false,
        editing: null,
        shown: null,
        shownDelivery: 'pdf',
        deliveryAsk: 0,
        peppol: null,
      },
      widgets: {
        previewReview: { clear: vi.fn(), load: vi.fn() },
        previewDone: { clear: vi.fn(), load: vi.fn() },
      },
      actions: {
        closeDetail: vi.fn(),
        renderReadOnlyAttachmentList: vi.fn(),
      },
    } as unknown as FakturaContext;

    renderDone(ctx, issuedDoc, 'pdf', false);

    // Zero-books role must NOT see /bilag/ link
    expect(els['#done-bilag']!.hidden).toBe(true);
    expect(els['#done-bilag']!.href).toBe('');
    // Static PDF/EHF anchors must NOT carry direct API URLs in href
    expect(els['#done-pdf']!.href).toBe('#');
    expect(els['#done-ehf']!.href).toBe('#');
  });

  it('allows invoices:write (without ledger:write) on inline compact & receipt cards and gates /bilag/ on ledger:read', () => {
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      createElement: (tag: string) => new StubNode(tag),
      createElementNS: (_ns: string, tag: string) => new StubNode(tag),
    });

    const container = new StubNode('div');
    const env: InlineInvoiceEnv = {
      companyId: fakturaRoleCompany.id,
      catalogue: {
        tax_options: [],
        units: [{ code: 'EA', label: 'stk' }],
        default_unit: 'EA',
        default_payment_term_days: 14,
        e_invoice_mandatory_from: '2027-01-01',
        ai_available: false,
        ai_max_chars: 2000,
      },
      parties: [],
      peppol: { available: true, can_send: true, can_receive: false, company_confirmed: true } as unknown as InlineInvoiceEnv['peppol'],
      nextNumber: null,
    };

    // 1. Receipt card: EHF send offered via invoices:write, /bilag/ hidden without ledger:read, zero API hrefs
    renderIssuedReceiptCard(
      container as unknown as HTMLElement,
      fakturaRoleCompany,
      issuedDoc,
      'ehf',
      env,
    );
    const receiptAnchors = container.findAll((n) => n.tagName === 'A');
    expect(receiptAnchors.some((a) => a.href.includes('/bilag/'))).toBe(false);
    expect(receiptAnchors.some((a) => a.href.includes('/api/v1/'))).toBe(false);
    const receiptButtons = container.findAll((n) => n.tagName === 'BUTTON');
    expect(receiptButtons.some((b) => b.textContent === 'Send som EHF')).toBe(true);
    expect(receiptButtons.some((b) => b.textContent === 'Last ned PDF')).toBe(true);
    expect(receiptButtons.some((b) => b.textContent === 'Last ned EHF')).toBe(true);

    // 2. Compact draft card: Issue enabled & Discard visible via invoices:write, zero API hrefs
    const draftDoc = { ...issuedDoc, status: 'utkast', document_number: null, buyer_orgnr: null } as unknown as Faktura;
    renderCompactDraftCard(
      container as unknown as HTMLElement,
      fakturaRoleCompany,
      draftDoc,
      env,
      { surface: 'chat', getCompany: () => fakturaRoleCompany },
    );
    expect(container.findAll((n) => n.tagName === 'A' && n.href.includes('/api/v1/'))).toHaveLength(0);
    const issueBtn = container.findAll((n) => n.tagName === 'BUTTON' && n.textContent === 'Utsted fakturaen')[0];
    expect(issueBtn).toBeDefined();
    expect(issueBtn!.disabled).toBe(false);
    const discardBtn = container.findAll((n) => n.tagName === 'BUTTON' && n.textContent === 'Forkast utkast')[0];
    expect(discardBtn).toBeDefined();
    expect(discardBtn!.hidden).toBe(false);
  });
});

describe('faktura audit pass 2: exact BigInt decimal arithmetic & zero float drift', () => {
  it('computes exact invoice totals with ROUND_HALF_UP, zero float drift, and zero -0.00', () => {
    const exact = computeInvoiceTotalsExact({
      lines: [
        { quantity: '1', unitPrice: '0,10', discountPercent: '0', ratePercent: '0' },
        { quantity: '1', unitPrice: '0,20', discountPercent: '0', ratePercent: '0' },
      ],
      discountMode: 'none',
      discountValueRaw: '',
      reverseCharge: false,
    });
    expect(exact.net).toBe('0.30');
    expect(exact.gross).toBe('0.30');

    // Classic IEEE-754 float trap: 1.005 * 100 = 100.49999999999999 -> Math.round gives 1.00
    const halfUp = computeInvoiceTotalsExact({
      lines: [{ quantity: '1', unitPrice: '1,005', discountPercent: '0', ratePercent: '0' }],
      discountMode: 'none',
      discountValueRaw: '',
      reverseCharge: false,
    });
    expect(halfUp.lineNets[0]).toBe('1.01');
    expect(halfUp.gross).toBe('1.01');

    // Zero times negative must never produce "-0.00"
    const negZero = computeInvoiceTotalsExact({
      lines: [{ quantity: '0', unitPrice: '-100,00', discountPercent: '0', ratePercent: '25' }],
      discountMode: 'none',
      discountValueRaw: '',
      reverseCharge: false,
    });
    expect(negZero.lineNets[0]).toBe('0.00');
    expect(negZero.net).toBe('0.00');
    expect(negZero.vat).toBe('0.00');
    expect(negZero.gross).toBe('0.00');

    // Large foreign-currency invoice with FX rate conversion
    const fx = computeInvoiceTotalsExact({
      lines: [{ quantity: '100', unitPrice: '99999,99', discountPercent: '0', ratePercent: '25' }],
      discountMode: 'none',
      discountValueRaw: '',
      reverseCharge: false,
      exchangeRateRaw: '11,4525',
    });
    expect(fx.net).toBe('9999999.00');
    expect(fx.vat).toBe('2499999.75');
    expect(fx.gross).toBe('12499998.75');
    expect(fx.vatNok).toBe('28631247.14');
    expect(fx.grossNok).toBe('143156235.68');
  });

  it('rounds compact percent and quantity strings deterministically without float bugs or -0', () => {
    expect(roundDecimalString('1.005', 2, { allowThousandsDot: false })).toBe('1.01');
    expect(roundDecimalString('-0.0000', 4)).toBe('0');
    expect(formatCompactPercent('1.005')).toBe('1,01');
    expect(formatCompactQuantity('-0.0000')).toBe('0');
  });

  it('computes exact FX settlement agio/disagio for payments and refunds without floats', () => {
    const partialPayment = computeFxSettlementPreview({
      paidNokRaw: '1 000,50',
      settledForeignRaw: '100,00',
      remainingForeign: '200.00',
      remainingNok: '2001.00',
      exchangeRate: '10.0050',
      direction: 'payment',
    });
    expect(partialPayment).toEqual({
      carryingNok: '1000.50',
      diffAbs: '0.00',
      sign: 0,
    });

    const refundGain = computeFxSettlementPreview({
      paidNokRaw: '950,00',
      settledForeignRaw: '100,00',
      remainingForeign: '100.00',
      remainingNok: '1000.00',
      exchangeRate: '10.0000',
      direction: 'refund',
    });
    expect(refundGain).toEqual({
      carryingNok: '1000.00',
      diffAbs: '50.00',
      sign: 1,
    });

    // Verify DOM wiring in payments.ts and refunds.ts
    const payPreview = new StubNode('p');
    const refundPreview = new StubNode('p');
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) =>
        sel === '#payment-fx-preview'
          ? payPreview
          : sel === '#refund-fx-preview'
            ? refundPreview
            : null,
    });

    const payCtx = {
      dom: {
        paymentForm: {
          querySelector: (sel: string) =>
            sel.includes('settled_foreign_amount')
              ? { value: '100,00' }
              : sel.includes('amount')
                ? { value: '1 050,00' }
                : null,
        },
      },
      state: {
        paying: {
          currency_code: 'EUR',
          outstanding: '100.00',
          outstanding_nok: '1000.00',
          exchange_rate: '10.0000',
        },
      },
    } as unknown as FakturaContext;
    updatePaymentFxPreview(payCtx);
    expect(payPreview.textContent.replace(/\u00a0/g, ' ')).toContain('agio, konto 8060): 50,00 kr');

    const refCtx = {
      dom: {
        refundForm: {
          querySelector: (sel: string) =>
            sel.includes('refund_settled_foreign')
              ? { value: '100,00' }
              : sel.includes('refund_amount')
                ? { value: '1 050,00' }
                : null,
        },
      },
      state: {
        refunding: {
          currency_code: 'EUR',
          remaining_refundable: '100.00',
          remaining_refundable_nok: '1000.00',
          exchange_rate: '10.0000',
        },
      },
    } as unknown as FakturaContext;
    updateRefundFxPreview(refCtx);
    expect(refundPreview.textContent.replace(/\u00a0/g, ' ')).toContain('disagio, konto 8160): 50,00 kr');
  });

  it('formats foreign-currency bad-debt write-off summary in invoice currency instead of kr', () => {
    const els: Record<string, StubNode> = {
      '#writeoff-title': new StubNode('h2'),
      '#writeoff-summary': new StubNode('dl'),
      '#writeoff-vat-hint': new StubNode('p'),
      '#writeoff-done': new StubNode('div'),
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => els[sel] ?? null,
      createElement: (tag: string) => new StubNode(tag),
    });

    const ctx = {
      dom: {
        listTableWrap: { dataset: {} },
        reminderCard: new StubNode('div'),
        writeOffStatus: new StubNode('p'),
        writeOffDateInput: new StubNode('input'),
        writeOffVatInput: new StubNode('input'),
        writeOffReasonInput: new StubNode('input'),
        writeOffForm: new StubNode('form'),
        writeOffSubmit: new StubNode('button'),
        writeOffCard: new StubNode('div'),
      },
      state: {
        company: { vat_registered: true, vat_registered_from: '2020-01-01' },
        writingOff: null,
      },
      actions: {
        closeDetail: vi.fn(),
        closePayment: vi.fn(),
        closeCredit: vi.fn(),
        closeRedate: vi.fn(),
        closeRefund: vi.fn(),
        closeAttachments: vi.fn(),
        syncOpenRowState: vi.fn(),
        focusActivePanel: vi.fn(),
      },
    } as unknown as FakturaContext;

    openWriteOff(ctx, {
      id: 22,
      document_number: '2026-0022',
      buyer_name: 'Berlin GmbH',
      currency_code: 'EUR',
      gross_total: '500.00',
      outstanding: '250.00',
      issue_date: '2026-01-10',
    } as unknown as Faktura);

    const summaryText = els['#writeoff-summary']!.children
      .map((c) => c.textContent.replace(/\u00a0/g, ' '))
      .join(' | ');
    expect(summaryText).toContain('EUR 500,00');
    expect(summaryText).toContain('EUR 250,00');
    expect(summaryText).not.toMatch(/\bkr\b/);
  });
});

describe('faktura audit pass 2: async race & stale-response guards', () => {
  it('does not overwrite attachment card status when user switched invoices before delete finished', async () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'nb' } } });
    const delReq = deferred<void>();
    deleteInvoiceExtraAttachmentMock.mockReturnValueOnce(delReq.promise);
    getFakturaMock.mockResolvedValueOnce({ id: 10, attachments: [] });

    const invoiceVedleggStatus = new StubNode('p');
    const ctx = {
      dom: { invoiceVedleggStatus },
      state: {
        company: { id: 1 },
        mayWrite: true,
        viewingAttachments: { id: 10 } as unknown as Faktura,
        editing: null,
      },
      actions: { refresh: vi.fn().mockResolvedValue(undefined) },
    } as unknown as FakturaContext;

    const p = removeCardAttachment(
      ctx,
      { id: 10 } as unknown as Faktura,
      { id: 5, filename: 'a.pdf' } as unknown as InvoiceAttachmentSummary,
    );

    // User switches attachments card to invoice 20 while invoice 10 delete is in flight
    ctx.state.viewingAttachments = { id: 20 } as unknown as Faktura;
    delReq.resolve(undefined);
    await p;

    expect(invoiceVedleggStatus.textContent).toBe('');
  });

  it('drops stale overlapping refreshRecurring and refreshNumberSeries responses', async () => {
    const els: Record<string, StubNode> = {
      '#recurring-due-badge': new StubNode('span'),
      '#recurring-table-wrap': new StubNode('div'),
      '#recurring-empty': new StubNode('div'),
      '#recurring-setup-gate': new StubNode('div'),
      '#recurring-list-card': new StubNode('div'),
      '#recurring-top-actions': new StubNode('div'),
      '#recurring-empty-actions': new StubNode('div'),
      '#recurring-form-card': new StubNode('div'),
    };
    vi.stubGlobal('document', {
      documentElement: { dataset: { lang: 'nb' } },
      querySelector: (sel: string) => els[sel] ?? null,
      getElementById: () => null,
      createElement: (tag: string) => new StubNode(tag),
    });

    const req1 = deferred<RecurringInvoice[]>();
    const req2 = deferred<RecurringInvoice[]>();
    listRecurringInvoicesMock.mockReturnValueOnce(req1.promise).mockReturnValueOnce(req2.promise);

    const seriesSeparatorSelect = Object.assign(new StubNode('select'), {
      querySelector: () => null,
    });

    const ctx = {
      dom: {
        recurringBody: new StubNode('tbody'),
        recurringGenerateDueBtn: new StubNode('button'),
        seriesFmtYear: new StubNode('input'),
        seriesFmtSeq: new StubNode('input'),
        seriesPreview: new StubNode('div'),
        seriesPrefixInput: new StubNode('input'),
        seriesPrefixHint: new StubNode('span'),
        seriesDigitsSelect: new StubNode('select'),
        seriesSeparatorField: new StubNode('label'),
        seriesSeparatorSelect,
        seriesExampleYear: new StubNode('span'),
        seriesExampleSeq: new StubNode('span'),
        seriesNextLabel: new StubNode('span'),
        seriesNextInput: new StubNode('input'),
        seriesNextHint: new StubNode('p'),
        seriesPreviewNumber: new StubNode('span'),
        seriesPreviewKid: new StubNode('span'),
        seriesActions: new StubNode('div'),
      },
      state: {
        company: {
          id: 9,
          bank_accounts: [],
          recurring_setup_completed: true,
        },
        catalogue: { tax_options: [] },
        mayWrite: false,
        mayWriteBooks: false,
        mayRegister: false,
        recurringTemplates: [],
        pendingRecurringHandoff: null,
        currentSeries: null,
        settingsKidController: null,
      },
    } as unknown as FakturaContext;

    const p1 = refreshRecurring(ctx);
    const p2 = refreshRecurring(ctx);

    const newer = [{ id: 2, title: 'Ny', party_name: 'Kunde B', active: true, interval: 'maanedlig', next_issue_date: '2099-01-01', automation_mode: 'auto_utkast', delivery_channel: 'auto', lines: [], failure_count: 0 }] as unknown as RecurringInvoice[];
    const older = [{ id: 1, title: 'Gammel', party_name: 'Kunde A', active: true, interval: 'maanedlig', next_issue_date: '2099-01-01', automation_mode: 'auto_utkast', delivery_channel: 'auto', lines: [], failure_count: 0 }] as unknown as RecurringInvoice[];

    req2.resolve(newer);
    await p2;
    expect(ctx.state.recurringTemplates.map((t) => t.id)).toEqual([2]);

    req1.resolve(older);
    await p1;
    expect(ctx.state.recurringTemplates.map((t) => t.id)).toEqual([2]);

    // Also verify refreshNumberSeries drops stale earlier failure/response
    const s1 = deferred<Record<string, unknown>>();
    const s2 = deferred<Record<string, unknown>>();
    getInvoiceNumberSeriesMock.mockReturnValueOnce(s1.promise).mockReturnValueOnce(s2.promise);

    const sp1 = refreshNumberSeries(ctx);
    const sp2 = refreshNumberSeries(ctx);

    s2.resolve({
      number_format: 'sequential',
      prefix: 'INV-',
      can_change_prefix: true,
      sequence_digits: 4,
      year_digits: 4,
      year_separator: '-',
      sequential_digits: 4,
      current_year: 2026,
      next_number: 50,
      next_document_number: 'INV-0050',
      next_payment_reference: '00505',
      minimum_next_number: 1,
      highest_issued_number: null,
      sequential_next_number: 50,
      sequential_minimum_next_number: 1,
      sequential_highest_issued: null,
      year_next_number: 1,
      year_minimum_next_number: 1,
      year_highest_issued: null,
      issued_count: 0,
    });
    await sp2;
    expect(ctx.state.currentSeries?.next_number).toBe(50);

    s1.reject(new Error('late timeout'));
    await sp1;
    expect(ctx.state.currentSeries?.next_number).toBe(50);
  });
});
