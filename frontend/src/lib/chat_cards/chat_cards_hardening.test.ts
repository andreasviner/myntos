import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company, Faktura, QuoteResponse } from '../api';
import type { ChatActionProposal } from '../api_autopost';

type Listener = (event: unknown) => void;

class FakeNode {
  tagName: string;
  id = '';
  name = '';
  value = '';
  placeholder = '';
  inputMode = '';
  min = '';
  max = '';
  rows = 0;
  noValidate = false;
  scope = '';
  className = '';
  textContent = '';
  type = '';
  href = '';
  src = '';
  download = '';
  rel = '';
  title = '';
  hidden = false;
  disabled = false;
  open = false;
  checked = false;
  isConnected = true;
  style: Record<string, string> = {};
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: FakeNode[] = [];
  parent: FakeNode | null = null;
  private listeners = new Map<string, Listener[]>();

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
    if (name === 'id') this.id = value;
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  hasAttribute(name: string): boolean {
    return this.attributes.has(name);
  }

  removeAttribute(name: string): void {
    this.attributes.delete(name);
    if (name === 'href') this.href = '';
    if (name === 'src') this.src = '';
  }

  showModal(): void {
    this.open = true;
  }

  close(): void {
    this.open = false;
    this.dispatch('close');
  }

  click(): void {
    this.dispatch('click');
  }

  focus(): void {
    // No-op focus stub for tests.
  }

  remove(): void {
    this.isConnected = false;
    if (this.parent !== null) {
      this.parent.children = this.parent.children.filter((c) => c !== this);
      this.parent = null;
    }
  }

  append(...nodes: Array<FakeNode | string>): void {
    for (const n of nodes) {
      if (typeof n === 'string') {
        const span = new FakeNode('#text');
        span.textContent = n;
        span.parent = this;
        this.children.push(span);
      } else {
        n.parent = this;
        this.children.push(n);
      }
    }
  }

  replaceChildren(...nodes: Array<FakeNode | string>): void {
    for (const c of this.children) c.parent = null;
    this.children = [];
    this.append(...nodes);
  }

  addEventListener(type: string, fn: Listener): void {
    const list = this.listeners.get(type) ?? [];
    list.push(fn);
    this.listeners.set(type, list);
  }

  dispatch(type: string): void {
    for (const fn of this.listeners.get(type) ?? []) {
      fn({ type, target: this, preventDefault: () => undefined });
    }
  }

  querySelector(selector: string): FakeNode | null {
    if (selector.startsWith('#')) {
      const targetId = selector.slice(1);
      return this.findAll((n) => n.id === targetId)[0] ?? null;
    }
    const roleMatch = /^\[data-role="([^"]+)"\]$/.exec(selector);
    if (roleMatch !== null) {
      const role = roleMatch[1]!;
      return this.findAll((n) => n.dataset.role === role)[0] ?? null;
    }
    const inputNameMatch = /^input\[name="([^"]+)"\]$/.exec(selector);
    if (inputNameMatch !== null) {
      const nm = inputNameMatch[1]!;
      return this.findAll((n) => n.tagName === 'INPUT' && n.name === nm)[0] ?? null;
    }
    return null;
  }

  findAll(predicate: (node: FakeNode) => boolean): FakeNode[] {
    const out: FakeNode[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) {
      out.push(...child.findAll(predicate));
    }
    return out;
  }

  allText(): string {
    if (this.children.length === 0) return this.textContent;
    return [this.textContent, ...this.children.map((c) => c.allText())]
      .filter(Boolean)
      .join(' ');
  }
}

function stubFakeEnv(lang: 'nb' | 'en' = 'nb'): {
  body: FakeNode;
  setLang: (next: 'nb' | 'en') => void;
  fireWindowEvent: (type: string) => void;
  revokedUrls: string[];
} {
  const body = new FakeNode('body');
  const docEl = { dataset: { lang } };
  const winListeners = new Map<string, Listener[]>();
  const revokedUrls: string[] = [];
  let urlSeq = 0;

  vi.stubGlobal('document', {
    body,
    createElement: (tag: string) => new FakeNode(tag),
    createElementNS: (_ns: string, tag: string) => new FakeNode(tag),
    documentElement: docEl,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
  vi.stubGlobal('window', {
    confirm: () => true,
    setTimeout: (_fn: () => void) => 1,
    clearTimeout: () => undefined,
    addEventListener: (type: string, fn: Listener) => {
      const list = winListeners.get(type) ?? [];
      list.push(fn);
      winListeners.set(type, list);
    },
    removeEventListener: (type: string, fn: Listener) => {
      const list = winListeners.get(type);
      if (!list) return;
      winListeners.set(
        type,
        list.filter((item) => item !== fn),
      );
    },
    localStorage: {
      getItem: () => null,
      setItem: () => undefined,
      removeItem: () => undefined,
      clear: () => undefined,
      key: () => null,
      length: 0,
    },
    sessionStorage: {
      getItem: () => null,
      setItem: () => undefined,
      removeItem: () => undefined,
      clear: () => undefined,
      key: () => null,
      length: 0,
    },
    location: { href: 'https://myntos.no/ki/', origin: 'https://myntos.no' },
  });
  vi.spyOn(URL, 'createObjectURL').mockImplementation(
    () => `blob:https://myntos.no/fake-${++urlSeq}`,
  );
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
    revokedUrls.push(url);
  });

  return {
    body,
    setLang: (next) => {
      docEl.dataset.lang = next;
    },
    fireWindowEvent: (type) => {
      for (const fn of winListeners.get(type) ?? []) {
        fn({ type });
      }
    },
    revokedUrls,
  };
}

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 7,
    name: 'Fjord Konsult AS',
    orgnr: '938386730',
    role: 'eier',
    permissions: [
      'ledger:read',
      'ledger:write',
      'invoices:read',
      'invoices:write',
      'quotes:read',
      'quotes:write',
      'products:read',
      'products:write',
    ],
    vat_registered: true,
    is_test: false,
    bank_accounts: [],
    ...overrides,
  } as unknown as Company;
}

function makeIssuedFaktura(id: number, docNo = '2026-0501'): Faktura {
  return {
    id,
    document_type: 'faktura',
    status: 'utstedt',
    document_number: docNo,
    party_id: null,
    buyer_name: 'Nordkapp Fisk AS',
    buyer_orgnr: '938193045',
    buyer_address_line: 'Storgata 1',
    buyer_postal_code: '0155',
    buyer_city: 'Oslo',
    buyer_is_business: true,
    seller_name: 'Fjord Konsult AS',
    seller_orgnr: '938386730',
    seller_vat_registered: true,
    seller_in_foretaksregisteret: true,
    seller_bank_account: '12345678901',
    bank_account_id: 1,
    issue_date: '2026-12-29',
    delivery_date: '2026-12-20',
    delivery_place: 'Oslo',
    due_date: '2027-01-12',
    currency_code: 'NOK',
    buyer_reference: null,
    order_reference: null,
    payment_reference: null,
    payment_reference_auto: false,
    note: null,
    reverse_charge: false,
    lines: [],
    subtotals: [],
    net_total: '10000.00',
    vat_total: '2500.00',
    gross_total: '12500.00',
    markings: [],
    violations: [],
    voucher_id: 901,
    credits_document_id: null,
    credited_by_document_id: null,
    has_ehf: true,
    ehf_sending: null,
    payment_state: 'ubetalt',
    paid_amount: '0.00',
    outstanding: '12500.00',
    overdue: false,
    payments: [],
  };
}

function makeQuote(overrides: Partial<QuoteResponse> = {}): QuoteResponse {
  return {
    id: 42,
    company_id: 7,
    quote_number: 'T-42',
    kind: 'tilbud',
    status: 'utkast',
    is_expired: false,
    party_id: null,
    buyer_name: 'Solberg Bygg AS',
    buyer_orgnr: '984851006',
    buyer_address_line: 'Storgata 5',
    buyer_postal_code: '0155',
    buyer_city: 'Oslo',
    buyer_country: 'NO',
    buyer_is_business: true,
    buyer_reference: null,
    issue_date: '2026-06-01',
    valid_until: '2026-07-01',
    delivery_date: null,
    language: 'nb',
    document_discount_percent: '0.00',
    document_discount_amount: '0.00',
    intro_text: null,
    terms_text: null,
    lines: [
      {
        line_no: 1,
        product_id: null,
        description: 'Bistand',
        quantity: '2.00',
        unit: 'timer',
        unit_price: '1000.00',
        discount_percent: '0.00',
        tax_code: '3',
        tax_rate_percent: '25.00',
        income_account_number: '3000',
        net_amount: '2000.00',
        vat_amount: '500.00',
      },
    ],
    subtotals: [],
    line_total: '2000.00',
    allowance_total: '0.00',
    net_total: '2000.00',
    vat_total: '500.00',
    gross_total: '2500.00',
    converted_invoice_id: null,
    sent_at: null,
    accepted_at: null,
    declined_at: null,
    created_at: '2026-06-01T10:00:00Z',
    updated_at: '2026-06-01T10:00:00Z',
    ...overrides,
  };
}

describe('chat_cards tenant-wall downloads, math accuracy, and race hardening', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('routes batch receipt PDF downloads through requestBlob (no direct API <a href>)', async () => {
    stubFakeEnv('nb');
    const requestBlobSpy = vi
      .fn()
      .mockResolvedValue(new Blob(['%PDF-1.4'], { type: 'application/pdf' }));

    vi.doMock('../api', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../api')>();
      return { ...actual, requestBlob: requestBlobSpy };
    });

    const { renderBatchIssueReceiptContent } = await import('./batch_invoice_issue_model');
    const issued = makeIssuedFaktura(501, '2026-0501');
    const receipt = renderBatchIssueReceiptContent(
      makeCompany(),
      [
        {
          draftId: 501,
          draft: issued,
          delivery: 'pdf',
          ready: true,
          alreadyIssued: false,
          blockingReasons: [],
          loadError: null,
          buyerName: issued.buyer_name,
          buyerOrgnr: issued.buyer_orgnr,
          dueDate: issued.due_date,
          grossTotal: issued.gross_total,
          currencyCode: issued.currency_code,
        },
      ],
      [
        {
          draftId: 501,
          ok: true,
          issued,
          delivery: 'pdf',
          sending: null,
          sentEhf: false,
          sendError: null,
          issueError: null,
        },
      ],
      () => undefined,
    ) as unknown as FakeNode;

    // Must NEVER expose a direct /api/v1/ link in <a href>
    const anchors = receipt.findAll((n) => n.tagName === 'A');
    expect(anchors.some((a) => a.href.includes('/api/v1/') || a.href.includes('/pdf'))).toBe(false);

    // Download button routes through requestBlob with company-scoped path
    const pdfBtn = receipt.findAll((n) => n.dataset.role === 'batch-receipt-download-pdf')[0];
    expect(pdfBtn?.tagName).toBe('BUTTON');
    pdfBtn?.dispatch('click');
    await vi.waitFor(() =>
      expect(requestBlobSpy).toHaveBeenCalledWith('/api/v1/companies/7/faktura/501/pdf', {
        cache: 'no-store',
      }),
    );
  });

  it('routes quote card and PDF dialog downloads through requestBlob, sanitizes editHref, refreshes i18n, and revokes blob on pagehide', async () => {
    const env = stubFakeEnv('nb');
    const requestBlobSpy = vi
      .fn()
      .mockResolvedValue(new Blob(['%PDF-1.4'], { type: 'application/pdf' }));
    const fetchQuotePdfSpy = vi
      .fn()
      .mockResolvedValue(new Blob(['%PDF-1.4'], { type: 'application/pdf' }));
    const getQuoteSpy = vi.fn().mockResolvedValue(makeQuote());

    vi.doMock('../api', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../api')>();
      return {
        ...actual,
        requestBlob: requestBlobSpy,
        fetchQuotePdf: fetchQuotePdfSpy,
        getQuote: getQuoteSpy,
      };
    });

    const { mountInlineQuoteFromChatAction } = await import('./inline_quote_card');
    const { openInlineQuotePdfDialog } = await import('./preview_card_types');

    const proposal: ChatActionProposal = {
      action_id: 91,
      action_type: 'utkast_tilbud',
      title: 'Tilbud til Solberg Bygg AS',
      summary: 'Tilbud',
      requires_confirmation: true,
      preview_total: '2500.00',
      warnings: [],
      payload: {},
      executed: true,
      result_kind: 'tilbud_utkast',
      result_id: 42,
      result_label: 'Tilbud T-42',
      result_url: '/tilbud/#tilbud-42',
    };

    const card = mountInlineQuoteFromChatAction(proposal, {
      getCompany: () => makeCompany(),
      getActiveThreadId: () => 5,
    }) as unknown as FakeNode;

    await vi.waitFor(() => expect(card.findAll((n) => n.dataset.role === 'quote-download-pdf')).toHaveLength(1));

    // Zero direct /pdf anchors on saved quote card
    const anchors = card.findAll((n) => n.tagName === 'A');
    expect(anchors.some((a) => a.href.includes('/api/v1/') || a.href.includes('/pdf'))).toBe(false);

    // Clicking download button routes through requestBlob
    const dlBtn = card.findAll((n) => n.dataset.role === 'quote-download-pdf')[0]!;
    dlBtn.dispatch('click');
    await vi.waitFor(() =>
      expect(requestBlobSpy).toHaveBeenCalledWith('/api/v1/companies/7/tilbud/42/pdf', {
        cache: 'no-store',
      }),
    );

    // Dialog sanitizes unsafe editHref and uses button + requestBlob for download
    openInlineQuotePdfDialog({
      companyId: 7,
      quoteId: 42,
      title: 'Tilbud T-42 · Solberg Bygg AS',
      editHref: 'javascript:alert(1)',
      quoteNumber: 'T-42',
      kind: 'tilbud',
    });

    const dialog = env.body.findAll((n) => n.tagName === 'DIALOG')[0]!;
    const editEl = dialog.querySelector('[data-role="edit"]')!;
    expect(editEl.hidden).toBe(true);
    expect(editEl.href).toBe('');

    const dialogDlBtn = dialog.querySelector('[data-role="download"]')!;
    expect(dialogDlBtn.tagName).toBe('BUTTON');
    requestBlobSpy.mockClear();
    dialogDlBtn.dispatch('click');
    await vi.waitFor(() =>
      expect(requestBlobSpy).toHaveBeenCalledWith('/api/v1/companies/7/tilbud/42/pdf', {
        cache: 'no-store',
      }),
    );

    // Wait for inline PDF frame URL creation, then verify pagehide revokes it
    await vi.waitFor(() =>
      expect(dialog.querySelector('[data-role="frame"]')?.src).toContain('blob:'),
    );
    const frameUrl = dialog.querySelector('[data-role="frame"]')?.src;
    env.fireWindowEvent('pagehide');
    expect(env.revokedUrls).toContain(frameUrl);

    // Live language switch updates cached dialog chrome on next open
    env.setLang('en');
    openInlineQuotePdfDialog({
      companyId: 7,
      quoteId: 42,
      title: 'Quote T-42 · Solberg Bygg AS',
      editHref: '/tilbud/#tilbud-42',
    });
    expect(dialogDlBtn.textContent).toBe('Download PDF');
    expect(dialog.querySelector('[data-role="close"]')?.textContent).toBe('Close');
    expect(editEl.hidden).toBe(false);
    expect(editEl.textContent).toBe('Edit');
    expect(editEl.href).toBe('/tilbud/#tilbud-42');
  });

  it('surfaces localized message instead of raw no_thread code on entity and quote cards', async () => {
    stubFakeEnv('nb');
    const { mountInlineEntityFromChatAction } = await import('./inline_entity_card');
    const { mountInlineQuoteFromChatAction } = await import('./inline_quote_card');

    const entityProp: ChatActionProposal = {
      action_id: 1,
      action_type: 'api_utfor',
      title: 'Opprett produkt: Test',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '100.00',
      warnings: [],
      payload: {
        preview_card: {
          entity_kind: 'produkt',
          badge: 'Produkt',
          title: 'Test',
          subtitle: 'Per stk',
          amount: '100,00 kr',
          amount_caption: 'eks. mva',
          initials: 'TE',
          lines: [],
          primary_rows: [],
          detail_rows: [],
          callout: null,
          confirm_label: 'Opprett produkt',
          open_label: 'Åpne',
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const entityCard = mountInlineEntityFromChatAction(entityProp, {
      getCompany: () => makeCompany(),
      getActiveThreadId: () => null,
    }) as unknown as FakeNode;
    entityCard.findAll((n) => n.dataset.role === 'confirm-entity-action')[0]?.dispatch('click');
    await vi.waitFor(() =>
      expect(entityCard.allText()).toContain('Ingen aktiv samtale.'),
    );
    expect(entityCard.allText()).not.toContain('no_thread');

    const quoteProp: ChatActionProposal = {
      action_id: 2,
      action_type: 'utkast_tilbud',
      title: 'Tilbud til Kunde AS',
      summary: 'Tilbud',
      requires_confirmation: true,
      preview_total: '100.00',
      warnings: [],
      payload: { kind: 'tilbud', buyer_name: 'Kunde AS', lines: [] },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const quoteCard = mountInlineQuoteFromChatAction(quoteProp, {
      getCompany: () => makeCompany(),
      getActiveThreadId: () => null,
    }) as unknown as FakeNode;
    quoteCard.findAll((n) => n.dataset.role === 'confirm-quote-draft')[0]?.dispatch('click');
    await vi.waitFor(() =>
      expect(quoteCard.allText()).toContain('Ingen aktiv samtale.'),
    );
    expect(quoteCard.allText()).not.toContain('no_thread');
  });

  it('prevents 1000x quantity inflation on 3-decimal quantities, preserves due_days=0, validates calendar dates, and guards line deletion & buyer rename', async () => {
    const env = stubFakeEnv('nb');
    const {
      calculateDocumentTotals,
      applyInvoiceQuickEdit,
      applyQuoteQuickEdit,
      getSalesVatSelectOptions,
    } = await import('./proposal_math');
    const { openProposalPreviewDialog } = await import('./proposal_preview_dialog');
    const { openProposalQuickEditDialog } = await import('./proposal_preview_edit');

    // Exact BigInt math: "1.500" hours * 100.00 kr = 150.00 kr net (NEVER 150 000.00!)
    const totals = calculateDocumentTotals([
      { description: 'Timer', quantity: '1.500', unit_price: '100.00', tax_code: '3' },
    ]);
    expect(totals.totalEksMva).toBe('150.00');
    expect(totals.totalMva).toBe('37.50');
    expect(totals.totalInklMva).toBe('187.50');

    // due_days = 0 preserved in preview dialog & Quick Edit validation rejects "14abc"
    const invProposal: ChatActionProposal = {
      action_id: 10,
      action_type: 'utkast_faktura',
      title: 'Faktura til Gammel Kunde AS',
      summary: 'Utkast',
      requires_confirmation: true,
      preview_total: '500.00',
      warnings: [],
      payload: {
        party_id: 99,
        buyer_name: 'Gammel Kunde AS',
        buyer_orgnr: '938193045',
        buyer_address_line: 'Gammelgata 1',
        due_days: 0,
        lines: [
          {
            description: 'Linje A med rabatt',
            quantity: '1.000',
            unit_price: '100.00',
            tax_code: '3',
            discount_percent: '20',
            product_id: 55,
          },
          {
            description: 'Linje B uten rabatt',
            quantity: '2.000',
            unit_price: '200.00',
            tax_code: '3',
            product_id: 77,
          },
        ],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const previewDialog = openProposalPreviewDialog(invProposal, makeCompany()) as unknown as FakeNode;
    expect(previewDialog.allText()).toContain('På fakturadato (0 dager)');
    expect(previewDialog.allText()).not.toContain('Om 14 dager');
    previewDialog.close();
    // Dialog DOM cleared on close
    expect(previewDialog.children).toHaveLength(0);

    // Reject garbage due_days
    expect(
      applyInvoiceQuickEdit(invProposal, {
        buyerName: 'Gammel Kunde AS',
        dueDays: '14abc',
        note: '',
        lines: [{ description: 'A', quantity: '1', unit_price: '100', tax_code: '3' }],
      }).ok,
    ).toBe(false);

    // Quick Edit: deleting line 0 must NOT copy line 0's discount_percent or product_id onto line 1,
    // and renaming buyer clears old buyer_orgnr/address so EHF cannot route to Gammel Kunde AS!
    const onUpdated = vi.fn();
    const editDialog = openProposalQuickEditDialog(invProposal, makeCompany(), {
      onUpdated,
    }) as unknown as FakeNode;

    // Verify due_days input starts at "0", not "14"
    const dueInp = editDialog.findAll((n) => n.name === 'due_days')[0]!;
    expect(dueInp.value).toBe('0');

    // Remove line 0 ("Linje A med rabatt")
    const removeBtns = editDialog.findAll((n) => n.className.includes('compact-edit-line__remove'));
    expect(removeBtns).toHaveLength(2);
    removeBtns[0]!.dispatch('click');

    // Rename buyer to Ny Kunde AS and save
    const buyerInp = editDialog.findAll((n) => n.name === 'buyer_name')[0]!;
    buyerInp.value = 'Ny Kunde AS';
    editDialog.findAll((n) => n.tagName === 'FORM')[0]!.dispatch('submit');

    expect(onUpdated).toHaveBeenCalledTimes(1);
    const savedLines = invProposal.payload.lines as Array<Record<string, unknown>>;
    expect(savedLines).toHaveLength(1);
    expect(savedLines[0]?.description).toBe('Linje B uten rabatt');
    expect(savedLines[0]?.product_id).toBe(77);
    expect(savedLines[0]?.discount_percent).toBeUndefined();
    expect(savedLines[0]?.quantity).toBe('2');
    expect(invProposal.payload.due_days).toBe(0);
    expect(invProposal.payload.party_id).toBeUndefined();
    expect(invProposal.payload.buyer_orgnr).toBeUndefined();
    expect(invProposal.payload.buyer_address_line).toBeUndefined();
    // Dialog DOM cleared on close
    expect(editDialog.children).toHaveLength(0);

    // Non-VAT-registered company (Rule 12): only 0% VAT options & new lines default to '0'
    const unregOpts = getSalesVatSelectOptions(false);
    expect(unregOpts.every((o) => o.code === '0')).toBe(true);
    const unregEdit = openProposalQuickEditDialog(invProposal, makeCompany({ vat_registered: false }), {
      onUpdated: () => undefined,
    }) as unknown as FakeNode;
    unregEdit.findAll((n) => n.dataset.role === 'edit-add-line')[0]?.dispatch('click');
    const addedVatSel = unregEdit.findAll((n) => n.name === 'line_vat_1')[0]!;
    expect(addedVatSel.value).toBe('0');
    unregEdit.close();

    // Invalid calendar date rejected on order confirmation
    const orderProp: ChatActionProposal = {
      action_id: 11,
      action_type: 'utkast_tilbud',
      title: 'Ordrebekreftelse',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '100.00',
      warnings: [],
      payload: { kind: 'ordrebekreftelse', buyer_name: 'Kunde AS', lines: [] },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    expect(
      applyQuoteQuickEdit(orderProp, {
        buyerName: 'Kunde AS',
        validDays: '',
        deliveryDate: '2026-02-31',
        introText: '',
        termsText: '',
        lines: [{ description: 'Arbeid', quantity: '1', unit_price: '100', tax_code: '3' }],
      }).ok,
    ).toBe(false);
    expect(env.body.children.length).toBeGreaterThanOrEqual(1);
  });

  it('prevents stale pending panel on re-expand after Opprett alle and blocks concurrent double execution', async () => {
    stubFakeEnv('nb');
    let resolveFirst: () => void = () => undefined;
    const executeSpy = vi.fn().mockImplementation(
      async (_cid: number, _tid: number, req: { action_id?: number }) => {
        if (req.action_id === 101) {
          await new Promise<void>((r) => {
            resolveFirst = r;
          });
        }
        return {
          company_id: 7,
          thread_id: 12,
          action_id: req.action_id ?? 101,
          action_type: 'api_utfor',
          result_kind: 'produkt',
          result_id: req.action_id ?? 101,
          result_label: `Produkt #${req.action_id}`,
          result_url: '/produkter/',
          summary: 'Opprettet',
          attached_documents: [],
          attachment_warnings: [],
        };
      },
    );
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const mkProd = (id: number): ChatActionProposal => ({
      action_id: id,
      action_type: 'api_utfor',
      title: `Opprett produkt: P${id}`,
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '500.00',
      warnings: [],
      payload: {
        method: 'POST',
        path: '/api/v1/companies/7/produkter',
        body: { name: `P${id}`, unit_price: '500.00', unit: 'stk', tax_code: '3' },
        preview_card: {
          entity_kind: 'produkt',
          badge: 'Produkt',
          title: `P${id}`,
          subtitle: 'Per stk',
          amount: '500,00 kr',
          amount_caption: 'eks. mva',
          initials: 'P1',
          lines: [],
          primary_rows: [],
          detail_rows: [],
          callout: null,
          confirm_label: 'Opprett produkt',
          open_label: 'Åpne',
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    });

    const p1 = mkProd(101);
    const p2 = mkProd(102);
    const batch = renderChatActionGroup([p1, p2], {
      getCompany: () => makeCompany(),
      getActiveThreadId: () => 12,
      getLevel: () => 'free',
      pendingVoucherFiles: new Map(),
      clearThreadVoucherFiles: () => {},
    }) as unknown as FakeNode;

    // Row 0 is expanded by default with its confirm button mounted
    const row0Confirm = batch.findAll((n) => n.dataset.role === 'confirm-entity-action')[0]!;
    const executeAllBtn = batch.findAll((n) => n.dataset.role === 'batch-execute-all')[0]!;

    // Start Opprett alle AND immediately click row 0's confirm button while in flight
    executeAllBtn.dispatch('click');
    row0Confirm.dispatch('click');
    resolveFirst();

    await vi.waitFor(() => expect(p2.executed).toBe(true));
    // Must have executed each item ONCE (2 calls total, NOT 3!)
    expect(executeSpy).toHaveBeenCalledTimes(2);

    // Row 0 was collapsed by Opprett alle. Re-expanding row 0 MUST show executed state,
    // NEVER the stale pre-execution confirm button!
    const row0Head = batch.findAll((n) => n.dataset.role === 'batch-row-head')[0]!;
    expect(row0Head.getAttribute('aria-expanded')).toBe('false');
    row0Head.dispatch('click');
    expect(row0Head.getAttribute('aria-expanded')).toBe('true');
    const row0Panel = batch.findAll((n) => n.className === 'compact-batch__panel')[0]!;
    expect(row0Panel.findAll((n) => n.dataset.role === 'confirm-entity-action')).toHaveLength(0);
    expect(row0Panel.findAll((n) => n.tagName === 'A')).toHaveLength(1);
  });

  it('deduplicates draftIds, rethrows WrongCompanyError in batch issue dialog, blocks read-only issuing, and catches query-string high-risk API paths', async () => {
    const env = stubFakeEnv('nb');
    const getFakturaSpy = vi.fn();
    vi.doMock('../api', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../api')>();
      getFakturaSpy.mockRejectedValue(new actual.WrongCompanyError('Feil selskap', 99, 7));
      return { ...actual, getFaktura: getFakturaSpy };
    });
    vi.doMock('../faktura/inline_invoice_payload', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../faktura/inline_invoice_payload')>();
      return { ...actual, loadInlineInvoiceEnv: vi.fn().mockResolvedValue(null) };
    });

    const { isBatchExecutable } = await import('./batch_stack_helpers');

    // High-risk paths with query strings or irreversible endpoints are excluded from batch
    const highRiskPaths = [
      '/api/v1/companies/7/faktura/1/send?force=1',
      '/api/v1/companies/7/faktura/1/krediter',
      '/api/v1/companies/7/faktura/1/tapsfor',
      '/api/v1/companies/7/faktura/1/utsted#top',
    ];
    for (const path of highRiskPaths) {
      expect(
        isBatchExecutable(
          {
            action_id: 50,
            action_type: 'api_utfor',
            title: 'Test',
            summary: 'Test',
            requires_confirmation: true,
            preview_total: null,
            warnings: [],
            payload: { method: 'POST', path },
            executed: false,
            result_kind: null,
            result_id: null,
            result_label: null,
            result_url: null,
          },
          makeCompany(),
        ),
      ).toBe(false);
    }

    const { openBatchInvoiceIssueDialog, renderBatchIssueConfirmContent } = await import(
      './batch_invoice_issue_dialog'
    );

    // Passing duplicate draftId 501 only calls getFaktura once!
    const dialog = openBatchInvoiceIssueDialog({
      company: makeCompany(),
      drafts: [{ draftId: 501 }, { draftId: 501 }],
    }) as unknown as FakeNode;
    await vi.waitFor(() =>
      expect(dialog.findAll((n) => n.dataset.role === 'batch-issue-error')).toHaveLength(1),
    );
    expect(getFakturaSpy).toHaveBeenCalledTimes(1);
    expect(dialog.allText()).toContain('Feil selskap');
    dialog.close();

    // Read-only company cannot check safety gate or enable confirm button
    const roContent = renderBatchIssueConfirmContent({
      company: makeCompany({ permissions: ['invoices:read', 'ledger:read'] }),
      items: [
        {
          draftId: 501,
          draft: makeIssuedFaktura(501),
          delivery: 'pdf',
          ready: true,
          alreadyIssued: false,
          blockingReasons: [],
          loadError: null,
          buyerName: 'Test AS',
          buyerOrgnr: null,
          dueDate: null,
          grossTotal: '100.00',
          currencyCode: 'NOK',
        },
      ],
    }) as unknown as FakeNode;
    expect(roContent.findAll((n) => n.dataset.role === 'batch-issue-safety-check')[0]?.disabled).toBe(
      true,
    );
    expect(roContent.findAll((n) => n.dataset.role === 'batch-issue-confirm')[0]?.disabled).toBe(
      true,
    );
    expect(env.body.children.length).toBeGreaterThanOrEqual(0);
  });

  it('prevents concurrent quote status and discard mutations on saved quote cards', async () => {
    stubFakeEnv('nb');
    let resolveStatus: (q: QuoteResponse) => void = () => undefined;
    const updateStatusSpy = vi.fn().mockImplementation(
      () =>
        new Promise<QuoteResponse>((resolve) => {
          resolveStatus = resolve;
        }),
    );
    const deleteSpy = vi.fn().mockResolvedValue(undefined);
    const getQuoteSpy = vi.fn().mockResolvedValue(makeQuote());

    vi.doMock('../api', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../api')>();
      return {
        ...actual,
        getQuote: getQuoteSpy,
        updateQuoteStatus: updateStatusSpy,
        deleteQuote: deleteSpy,
      };
    });

    const { mountInlineQuoteFromChatAction } = await import('./inline_quote_card');
    const card = mountInlineQuoteFromChatAction(
      {
        action_id: 91,
        action_type: 'utkast_tilbud',
        title: 'Tilbud',
        summary: 'Tilbud',
        requires_confirmation: true,
        preview_total: '2500.00',
        warnings: [],
        payload: {},
        executed: true,
        result_kind: 'tilbud_utkast',
        result_id: 42,
        result_label: 'Tilbud T-42',
        result_url: '/tilbud/#tilbud-42',
      },
      {
        getCompany: () => makeCompany(),
        getActiveThreadId: () => 5,
      },
    ) as unknown as FakeNode;

    await vi.waitFor(() =>
      expect(card.findAll((n) => n.textContent === 'Marker som sendt')).toHaveLength(1),
    );
    const sentBtn = card.findAll((n) => n.textContent === 'Marker som sendt')[0]!;
    const discardBtn = card.findAll((n) => n.textContent === 'Forkast utkast')[0]!;

    sentBtn.dispatch('click');
    expect(sentBtn.disabled).toBe(true);
    expect(discardBtn.disabled).toBe(true);

    // Even a programmatic click on discardBtn while updateQuoteStatus is in flight is blocked
    discardBtn.dispatch('click');
    expect(deleteSpy).not.toHaveBeenCalled();

    resolveStatus(makeQuote({ status: 'sendt' }));
    await vi.waitFor(() => expect(card.allText()).toContain('Markert som sendt.'));
    expect(updateStatusSpy).toHaveBeenCalledTimes(1);
    expect(deleteSpy).not.toHaveBeenCalled();
  });

  it('prevents 1000x inflation on 3-decimal prices/totals, groups VAT per rate (§ 5-1-5), clamps >100% discounts, preserves 4-decimal prices, and enforces Rule 12 in preview', async () => {
    stubFakeEnv('nb');
    const {
      calculateDocumentTotals,
      applyInvoiceQuickEdit,
      applyQuoteQuickEdit,
      parseCanonicalDecimalToOreBigInt,
    } = await import('./proposal_math');
    const { computeBatchCombinedTotal } = await import('./batch_stack_helpers');
    const { computeSelectedBatchSummary } = await import('./batch_invoice_issue_model');
    const { openProposalPreviewDialog } = await import('./proposal_preview_dialog');

    // Canonical 3-decimal unit_price "1.500" must NOT inflate 1000x in NB locale
    const priceTotals = calculateDocumentTotals([
      { description: 'Strøm', quantity: '100', unit_price: '1.500', tax_code: '3' },
    ]);
    expect(priceTotals.totalEksMva).toBe('150.00');
    expect(priceTotals.totalMva).toBe('37.50');
    expect(priceTotals.totalInklMva).toBe('187.50');

    // § 5-1-5 grouped VAT: two lines of 10.02 kr at 25% = 20.04 * 25% = 5.01 (not 2.51 + 2.51 = 5.02)
    const groupedVat = calculateDocumentTotals([
      { description: 'A', quantity: '1', unit_price: '10.02', tax_code: '3' },
      { description: 'B', quantity: '1', unit_price: '10.02', tax_code: '3' },
    ]);
    expect(groupedVat.totalEksMva).toBe('20.04');
    expect(groupedVat.totalMva).toBe('5.01');
    expect(groupedVat.totalInklMva).toBe('25.05');

    // Discounts: >100% clamps to 100% (0.00 net), 3-decimal "12.500" applies 12.5%, negative clamps to 0%
    const discTotals = calculateDocumentTotals([
      { description: 'Gratis', quantity: '1', unit_price: '100.00', discount_percent: '120', tax_code: '0' },
      { description: 'Rabatt', quantity: '1', unit_price: '100.00', discount_percent: '12.500', tax_code: '0' },
      { description: 'Neg', quantity: '1', unit_price: '100.00', discount_percent: '-10', tax_code: '0' },
    ]);
    expect(discTotals.lines[0]?.net).toBe('0.00');
    expect(discTotals.lines[1]?.net).toBe('87.50');
    expect(discTotals.lines[2]?.net).toBe('100.00');
    expect(discTotals.totalEksMva).toBe('187.50');

    // Canonical 3-decimal totals in batch & issue summary must NOT inflate 1000x
    expect(parseCanonicalDecimalToOreBigInt('1.500')).toBe(150n);
    expect(parseCanonicalDecimalToOreBigInt('25.000')).toBe(2500n);
    expect(parseCanonicalDecimalToOreBigInt('-10.005')).toBe(-1001n);
    const makeSmallProp = (total: string): ChatActionProposal => ({
      action_id: 1,
      action_type: 'utkast_faktura',
      title: 'Faktura',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: total,
      warnings: [],
      payload: { currency_code: 'NOK' },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    });
    const batchSum = computeBatchCombinedTotal([makeSmallProp('1.500'), makeSmallProp('25.000')]);
    expect(batchSum).toContain('26,50');
    expect(batchSum).not.toContain('26 500');

    const selSummary = computeSelectedBatchSummary(
      [
        {
          draftId: 1,
          draft: null,
          delivery: 'pdf',
          ready: true,
          alreadyIssued: false,
          blockingReasons: [],
          loadError: null,
          buyerName: 'A',
          buyerOrgnr: null,
          dueDate: null,
          grossTotal: '1.500',
          currencyCode: 'NOK',
        },
        {
          draftId: 2,
          draft: null,
          delivery: 'pdf',
          ready: true,
          alreadyIssued: false,
          blockingReasons: [],
          loadError: null,
          buyerName: 'B',
          buyerOrgnr: null,
          dueDate: null,
          grossTotal: '25.000',
          currencyCode: 'NOK',
        },
      ],
      new Set([1, 2]),
    );
    expect(selSummary.totalFormatted).toContain('26,50');
    expect(selSummary.totalFormatted).not.toContain('26 500');

    // Sub-øre 4-decimal unit_price survives Quick Edit, refreshes preview_card, clears buyer_is_business/invoice_email, and blocks edits on executed proposals
    const invProp: ChatActionProposal = {
      action_id: 55,
      action_type: 'utkast_faktura',
      title: 'Faktura til Gammel AS',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '125.00',
      warnings: [],
      payload: {
        buyer_name: 'Gammel AS',
        buyer_orgnr: '938193045',
        buyer_is_business: true,
        invoice_email: 'old@example.no',
        lines: [{ description: 'kWh', quantity: '100', unit_price: '0.125', tax_code: '3' }],
        preview_card: {
          entity_kind: 'faktura',
          badge: 'Faktura',
          title: 'Gammel AS',
          subtitle: 'Utkast · Org.nr. 938 193 045',
          amount: '15,63 kr',
          amount_caption: 'inkl. mva',
          initials: 'GA',
          lines: [{ description: 'kWh', meta: 'old', amount: '12,50 kr' }],
          primary_rows: [{ label: 'Sum eks. mva', value: '12,50 kr', numeric: true }],
          detail_rows: [],
          callout: null,
          confirm_label: 'Opprett',
          open_label: 'Åpne',
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const editRes = applyInvoiceQuickEdit(invProp, {
      buyerName: 'Privat Person',
      dueDays: '14',
      note: 'Ny merknad',
      lines: [{ description: 'kWh', quantity: '100', unit_price: '0,125', tax_code: '3', sourceIndex: 0 }],
      defaultTaxCode: '3',
    });
    expect(editRes.ok).toBe(true);
    const lines = invProp.payload.lines as Array<Record<string, unknown>>;
    expect(lines[0]?.unit_price).toBe('0.125');
    expect(invProp.payload.buyer_is_business).toBeUndefined();
    expect(invProp.payload.invoice_email).toBeUndefined();
    const updatedCard = invProp.payload.preview_card as Record<string, unknown>;
    expect(updatedCard.subtitle).not.toContain('938');
    expect(updatedCard.title).toBe('Privat Person');

    // Already-executed proposal rejects Quick Edit mutations
    invProp.executed = true;
    expect(
      applyInvoiceQuickEdit(invProp, {
        buyerName: 'Endret',
        dueDays: '14',
        note: '',
        lines: [{ description: 'A', quantity: '1', unit_price: '10', tax_code: '3' }],
      }).ok,
    ).toBe(false);

    // Order confirmation without deliveryDate must NOT show Gyldighet row
    const ordProp: ChatActionProposal = {
      action_id: 56,
      action_type: 'utkast_tilbud',
      title: 'Ordrebekreftelse',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '100.00',
      warnings: [],
      payload: { kind: 'ordrebekreftelse', buyer_name: 'Kunde AS', lines: [] },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    expect(
      applyQuoteQuickEdit(ordProp, {
        buyerName: 'Kunde AS',
        validDays: '',
        deliveryDate: '',
        introText: '',
        termsText: '',
        lines: [{ description: 'Arbeid', quantity: '1', unit_price: '100', tax_code: '0' }],
        defaultTaxCode: '0',
      }).ok,
    ).toBe(true);
    const ordCard = ordProp.payload.preview_card as { primary_rows: Array<{ label: string }> };
    expect(ordCard.primary_rows.some((r) => r.label === 'Gyldighet')).toBe(false);

    // Rule 12: Preview dialog for non-VAT-registered company defaults missing tax_code to 0% VAT
    const unregProposal: ChatActionProposal = {
      action_id: 57,
      action_type: 'utkast_faktura',
      title: 'Faktura til Kunde AS',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '1000.00',
      warnings: [],
      payload: {
        buyer_name: 'Kunde AS',
        lines: [{ description: 'Bistand', quantity: '1', unit_price: '1000.00' }],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    const preview = openProposalPreviewDialog(
      unregProposal,
      makeCompany({ vat_registered: false }),
    ) as unknown as FakeNode;
    expect(preview.allText()).toContain('0 %');
    expect(preview.allText()).not.toContain('250,00');
    preview.close();
  });

  it('enforces mount-company binding on entity & batch cards, aborts batch issue on company switch, fixes stuck quote button, and blocks compound/encoded high-risk batch paths', async () => {
    const env = stubFakeEnv('nb');
    const executeSpy = vi.fn().mockResolvedValue({
      company_id: 7,
      thread_id: 12,
      action_id: 201,
      action_type: 'api_utfor',
      result_kind: 'produkt',
      result_id: 1,
      result_label: 'Produkt 1',
      result_url: '/produkter/',
      summary: 'Opprettet',
      attached_documents: [],
      attachment_warnings: [],
    });
    vi.doMock('../api_autopost', () => ({ executeKiChatAction: executeSpy }));

    let activeCo = makeCompany({ id: 7 });
    const company8 = makeCompany({ id: 8, name: 'Annet Selskap AS' });

    const { mountInlineEntityFromChatAction } = await import('./inline_entity_card');
    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const { isBatchExecutable } = await import('./batch_stack_helpers');
    const { canExecuteChatAction, requiredPermissionForEntityKind } = await import(
      './preview_card_types'
    );
    const { mountInlineQuoteFromChatAction } = await import('./inline_quote_card');
    const { renderPendingQuoteCard } = await import('./inline_quote_pending');

    // RBAC: fast_faktura maps to invoices:write so faktura-only role can execute it
    expect(requiredPermissionForEntityKind('fast_faktura')).toBe('invoices:write');
    const fakturaRole = makeCompany({ permissions: ['invoices:read', 'invoices:write'] });
    expect(
      canExecuteChatAction(fakturaRole, {
        action_id: 1,
        action_type: 'api_utfor',
        title: 'Fast faktura',
        summary: 'Test',
        requires_confirmation: true,
        preview_total: null,
        warnings: [],
        payload: {
          preview_card: {
            entity_kind: 'fast_faktura',
            badge: 'Fast faktura',
            title: 'Kunde AS',
          },
        },
        executed: false,
        result_kind: null,
        result_id: null,
        result_label: null,
        result_url: null,
      }),
    ).toBe(true);

    // High-risk compound & double-encoded paths + GET method are excluded from batch execution
    for (const bad of [
      { method: 'POST', path: '/api/v1/companies/7/faktura/1/send-epost' },
      { method: 'POST', path: '/api/v1/companies/7/faktura/1/kreditnota' },
      { method: 'POST', path: '/api/v1/companies/7/faktura/1/betalinger' },
      { method: 'POST', path: '/api/v1/companies/7/mva/melding' },
      { method: 'POST', path: '/api/v1/companies/7/bilag/1/reverser' },
      { method: 'POST', path: '/api/v1/companies/7/autopost/kjor' },
      { method: 'POST', path: '/api/v1/companies/7/faktura/1/%2573end' },
      { method: 'GET', path: '/api/v1/companies/7/produkter' },
    ]) {
      expect(
        isBatchExecutable(
          {
            action_id: 99,
            action_type: 'api_utfor',
            title: 'Test',
            summary: 'Test',
            requires_confirmation: true,
            preview_total: null,
            warnings: [],
            payload: bad,
            executed: false,
            result_kind: null,
            result_id: null,
            result_label: null,
            result_url: null,
          },
          activeCo,
        ),
      ).toBe(false);
    }

    // Mount entity card for company 7, switch to company 8 -> clicking confirm must NOT execute against company 8
    const mkProd = (id: number): ChatActionProposal => ({
      action_id: id,
      action_type: 'api_utfor',
      title: `Produkt ${id}`,
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '100.00',
      warnings: [],
      payload: {
        method: 'POST',
        path: '/api/v1/companies/7/produkter',
        preview_card: {
          entity_kind: 'produkt',
          badge: 'Produkt',
          title: `Produkt ${id}`,
          subtitle: 'Per stk',
          amount: '100,00 kr',
          amount_caption: 'eks. mva',
          initials: 'PR',
          lines: [],
          primary_rows: [],
          detail_rows: [],
          callout: null,
          confirm_label: 'Opprett produkt',
          open_label: 'Åpne',
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    });

    const entityCard = mountInlineEntityFromChatAction(mkProd(201), {
      getCompany: () => activeCo,
      getActiveThreadId: () => 12,
    }) as unknown as FakeNode;
    const batchCard = renderChatActionGroup([mkProd(202), mkProd(203)], {
      getCompany: () => activeCo,
      getActiveThreadId: () => 12,
      getLevel: () => 'free',
      pendingVoucherFiles: new Map(),
      clearThreadVoucherFiles: () => {},
    }) as unknown as FakeNode;

    activeCo = company8;
    entityCard.findAll((n) => n.dataset.role === 'confirm-entity-action')[0]?.dispatch('click');
    batchCard.findAll((n) => n.dataset.role === 'batch-execute-all')[0]?.dispatch('click');
    await Promise.resolve();
    expect(executeSpy).not.toHaveBeenCalled();

    // Pending quote button recovers (not permanently disabled) when onConfirm returns early without executing
    activeCo = makeCompany({ id: 7 });
    const pendingHost = new FakeNode('div');
    const pendingQuoteProp: ChatActionProposal = {
      action_id: 301,
      action_type: 'utkast_tilbud',
      title: 'Tilbud til Kunde AS',
      summary: 'Test',
      requires_confirmation: true,
      preview_total: '500.00',
      warnings: [],
      payload: { kind: 'tilbud', buyer_name: 'Kunde AS', lines: [] },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };
    renderPendingQuoteCard(pendingHost as unknown as HTMLElement, pendingQuoteProp, activeCo, {
      onConfirm: async () => undefined,
      onPreview: () => undefined,
    });
    const qConfirm = pendingHost.findAll((n) => n.dataset.role === 'confirm-quote-draft')[0]!;
    qConfirm.dispatch('click');
    await vi.waitFor(() => expect(qConfirm.disabled).toBe(false));

    // Executed quote without result_id renders executed pill (never pending draft confirm button)
    const executedNoId = mountInlineQuoteFromChatAction(
      {
        ...pendingQuoteProp,
        executed: true,
        result_id: null,
        result_label: 'Tilbud opprettet',
      },
      { getCompany: () => activeCo, getActiveThreadId: () => 5 },
    ) as unknown as FakeNode;
    expect(executedNoId.findAll((n) => n.dataset.role === 'confirm-quote-draft')).toHaveLength(0);
    expect(executedNoId.allText()).toContain('Tilbud opprettet');

    // Batch invoice issue dialog aborts and closes cleanly on WrongCompanyError (no fake "0 av 0" receipt)
    vi.resetModules();
    const issueSpy = vi.fn();
    vi.doMock('../api', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../api')>();
      issueSpy.mockRejectedValue(new actual.WrongCompanyError('Feil selskap', 8, 7));
      return { ...actual, issueFaktura: issueSpy };
    });
    const { openBatchInvoiceIssueDialog, renderBatchIssueConfirmContent } = await import(
      './batch_invoice_issue_dialog'
    );

    const onBatchIssued = vi.fn();
    const preloadedItems = [
      {
        draftId: 801,
        draft: makeIssuedFaktura(801),
        delivery: 'pdf' as const,
        ready: true,
        alreadyIssued: false,
        blockingReasons: [],
        loadError: null,
        buyerName: 'Kunde 1 AS',
        buyerOrgnr: null,
        dueDate: null,
        grossTotal: '100.00',
        currencyCode: 'NOK',
      },
      {
        draftId: 802,
        draft: makeIssuedFaktura(802),
        delivery: 'pdf' as const,
        ready: true,
        alreadyIssued: false,
        blockingReasons: [],
        loadError: null,
        buyerName: 'Kunde 2 AS',
        buyerOrgnr: null,
        dueDate: null,
        grossTotal: '200.00',
        currencyCode: 'NOK',
      },
    ];
    const issueDialog = openBatchInvoiceIssueDialog({
      company: activeCo,
      drafts: [{ draftId: 801 }, { draftId: 802 }],
      preloadedItems,
      onBatchIssued,
    }) as unknown as FakeNode;
    const safety = issueDialog.findAll((n) => n.dataset.role === 'batch-issue-safety-check')[0]!;
    safety.checked = true;
    safety.dispatch('change');
    issueDialog.findAll((n) => n.dataset.role === 'batch-issue-confirm')[0]!.dispatch('click');
    await vi.waitFor(() => expect(issueDialog.open).toBe(false));
    expect(issueSpy).toHaveBeenCalledTimes(1);
    expect(onBatchIssued).not.toHaveBeenCalled();

    // Fail-closed RBAC: programmatic click with read-only company never fires onConfirm
    const roConfirmSpy = vi.fn();
    const roContent = renderBatchIssueConfirmContent({
      company: makeCompany({ permissions: ['invoices:read'] }),
      items: preloadedItems,
      onConfirm: roConfirmSpy,
    }) as unknown as FakeNode;
    const roSafety = roContent.findAll((n) => n.dataset.role === 'batch-issue-safety-check')[0]!;
    roSafety.checked = true;
    roContent.findAll((n) => n.dataset.role === 'batch-issue-confirm')[0]!.dispatch('click');
    expect(roConfirmSpy).not.toHaveBeenCalled();
    expect(env.body.children.length).toBeGreaterThanOrEqual(0);
  });
});
