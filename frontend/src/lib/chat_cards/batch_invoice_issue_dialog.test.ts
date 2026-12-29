import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company, EhfSending, Faktura, PeppolStanding } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import type { BatchIssuePreparedItem } from './batch_invoice_issue_dialog';

type Listener = (event: unknown) => void;

class FakeNode {
  tagName: string;
  id = '';
  name = '';
  value = '';
  className = '';
  textContent = '';
  type = '';
  href = '';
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

  showModal(): void {
    this.open = true;
  }

  close(): void {
    this.open = false;
    this.dispatch('close');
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

function stubFakeDom(lang: 'nb' | 'en' = 'nb'): { body: FakeNode } {
  const body = new FakeNode('body');
  vi.stubGlobal('document', {
    body,
    createElement: (tag: string) => new FakeNode(tag),
    createElementNS: (_ns: string, tag: string) => new FakeNode(tag),
    documentElement: { dataset: { lang } },
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  });
  vi.stubGlobal('window', {
    confirm: () => true,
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
  return { body };
}

function makeCompany(overrides: Partial<Company> = {}): Company {
  return {
    id: 7,
    name: 'Fjord Konsult AS',
    orgnr: '938386730',
    role: 'eier',
    permissions: ['ledger:read', 'ledger:write', 'invoices:read', 'invoices:write'],
    vat_registered: true,
    is_test: false,
    bank_accounts: [],
    ...overrides,
  } as unknown as Company;
}

function makeSavedInvoiceProposal(
  index: number,
  draftId: number,
  overrides: Partial<ChatActionProposal> = {},
): ChatActionProposal {
  return {
    action_id: 200 + index,
    action_type: 'utkast_faktura',
    title: `Faktura til Kunde ${index} AS`,
    summary: `Fakturautkast til Kunde ${index} AS`,
    requires_confirmation: true,
    preview_total: '12500.00',
    warnings: [],
    payload: {
      buyer_name: `Kunde ${index} AS`,
      buyer_orgnr: '938193045',
      currency_code: 'NOK',
      lines: [{ description: 'Bistand', quantity: '10', unit_price: '1000.00', tax_code: '3' }],
    },
    executed: true,
    result_kind: 'faktura_utkast',
    result_id: draftId,
    result_label: `Fakturautkast #${draftId}`,
    result_url: `/faktura/#utkast-${draftId}`,
    ...overrides,
  };
}

function makeDraftFaktura(id: number, overrides: Partial<Faktura> = {}): Faktura {
  return {
    id,
    document_type: 'faktura',
    status: 'utkast',
    document_number: null,
    party_id: null,
    buyer_name: `Kunde ${id} AS`,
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
    issue_date: null,
    delivery_date: '2026-12-20',
    delivery_place: 'Oslo',
    due_date: '2027-01-03',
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
    voucher_id: null,
    credits_document_id: null,
    credited_by_document_id: null,
    has_ehf: true,
    ehf_sending: null,
    payment_state: null,
    paid_amount: null,
    outstanding: null,
    overdue: false,
    payments: [],
    ...overrides,
  };
}

describe('Two-stage safe Batch Invoice Issue & Send', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('shows Utsted og send alle (N) once 2+ invoice drafts are saved, gates confirm behind safety checkbox, updates exact BigInt sum, and issues+sends sequentially', async () => {
    const dom = stubFakeDom('nb');
    const calls: string[] = [];

    const draft501 = makeDraftFaktura(501, {
      buyer_name: 'Nordkapp Fisk AS',
      buyer_orgnr: '938193045',
      gross_total: '50000.00',
    });
    const draft502 = makeDraftFaktura(502, {
      buyer_name: 'Viken Design AS',
      buyer_orgnr: '912345678',
      gross_total: '68750.00',
    });
    const draft503 = makeDraftFaktura(503, {
      buyer_name: 'Mangler Adresse AS',
      buyer_orgnr: '987654321',
      gross_total: '15000.00',
      violations: [
        {
          rule: 'bokføringsforskriften § 5-1-1 nr. 2',
          field: 'buyer_address',
          message: 'Kjøpers adresse mangler.',
          severity: 'blokkerende',
        },
      ],
    });

    const peppolStanding: PeppolStanding = {
      available: true,
      company_confirmed: true,
      registered: true,
      verified: true,
      can_send: true,
      can_receive: true,
    };

    const issueSpy = vi.fn().mockImplementation(async (_cid: number, id: number) => {
      calls.push(`issue-${id}`);
      const base = id === 501 ? draft501 : draft502;
      return {
        ...base,
        status: 'utstedt',
        document_number: `2026-0${id}`,
        voucher_id: 900 + id,
      } satisfies Faktura;
    });

    const sendSpy = vi.fn().mockImplementation(async (_cid: number, id: number) => {
      calls.push(`send-${id}`);
      return {
        status: 'pending',
        recipient: '0192:938193045',
        sent_at: '2026-12-29T12:00:00Z',
        status_checked_at: null,
        failure_category: null,
        failure_message: null,
      } satisfies EhfSending;
    });

    vi.doMock('../api', async () => {
      const actual = await vi.importActual<typeof import('../api')>('../api');
      return {
        ...actual,
        getFaktura: vi.fn().mockImplementation(async (_cid: number, id: number) => {
          if (id === 501) return draft501;
          if (id === 502) return draft502;
          return draft503;
        }),
        getPeppolRecipient: vi.fn().mockImplementation(async (_cid: number, orgnr: string) => ({
          orgnr,
          can_receive: orgnr === '938193045',
        })),
        issueFaktura: issueSpy,
        sendFaktura: sendSpy,
      };
    });

    vi.doMock('../faktura/inline_invoice_payload', async () => {
      const actual = await vi.importActual<typeof import('../faktura/inline_invoice_payload')>(
        '../faktura/inline_invoice_payload',
      );
      return {
        ...actual,
        loadInlineInvoiceEnv: vi.fn().mockResolvedValue({
          companyId: 7,
          catalogue: {
            tax_options: [],
            units: [],
            default_unit: 'EA',
            default_payment_term_days: 14,
            e_invoice_mandatory_from: '2027-01-01',
            ai_available: true,
            ai_max_chars: 4000,
          },
          parties: [],
          peppol: peppolStanding,
          nextNumber: null,
        }),
      };
    });

    const { renderChatActionGroup } = await import('./inline_batch_stack');
    const onInvoiceIssued = vi.fn();

    const p1 = makeSavedInvoiceProposal(1, 501, { preview_total: '50000.00' });
    const p2 = makeSavedInvoiceProposal(2, 502, { preview_total: '68750.00' });
    const p3 = makeSavedInvoiceProposal(3, 503, { preview_total: '15000.00' });

    const batch = renderChatActionGroup([p1, p2, p3], {
      getCompany: () => makeCompany(),
      getActiveThreadId: () => 12,
      getLevel: () => 'free',
      pendingVoucherFiles: new Map(),
      clearThreadVoucherFiles: () => {},
      onInvoiceIssued,
    }) as unknown as FakeNode;

    // Stage 2 button appears in header with clean wording (no "med EHF")
    const issueAllBtn = batch.findAll((n) => n.dataset.role === 'batch-issue-all')[0];
    expect(issueAllBtn).toBeDefined();
    expect(issueAllBtn?.hidden).toBe(false);
    expect(issueAllBtn?.textContent).toBe('Utsted og send alle (3)');

    // Clicking opens confirm dialog, NEVER issues directly
    issueAllBtn?.dispatch('click');
    expect(issueSpy).not.toHaveBeenCalled();
    expect(sendSpy).not.toHaveBeenCalled();

    const dialog = dom.body.findAll((n) => n.className === 'batch-issue-dialog')[0];
    expect(dialog?.open).toBe(true);

    // Wait for live verification checklist to load
    await vi.waitFor(() =>
      expect(dialog?.findAll((n) => n.dataset.role === 'batch-issue-confirm-content')).toHaveLength(1),
    );

    // 3 rows: 501 (EHF, ready), 502 (PDF, ready), 503 (blocked -> unchecked & disabled!)
    const rowChecks = dialog!.findAll((n) => n.dataset.role === 'batch-issue-row-check');
    expect(rowChecks).toHaveLength(3);
    expect(rowChecks[0]?.checked).toBe(true);
    expect(rowChecks[0]?.disabled).toBe(false);
    expect(rowChecks[1]?.checked).toBe(true);
    expect(rowChecks[1]?.disabled).toBe(false);
    expect(rowChecks[2]?.checked).toBe(false);
    expect(rowChecks[2]?.disabled).toBe(true);

    expect(dialog!.allText()).toContain('Elektronisk (EHF)');
    expect(dialog!.allText()).toContain('PDF (sendes selv)');
    expect(dialog!.allText()).toContain('Må rettes først');
    expect(dialog!.allText()).toContain('Kjøpers adresse mangler.');
    expect(dialog!.allText()).not.toContain('\u2014');

    // Summary bar shows exact BigInt sum of the 2 ready selected invoices: 50 000 + 68 750 = 118 750,00 kr
    const summaryBar = dialog!.findAll((n) => n.dataset.role === 'batch-issue-summary')[0];
    expect(summaryBar?.textContent).toContain('Valgt: 2 av 3 fakturaer');
    expect(summaryBar?.textContent).toContain('118');
    expect(summaryBar?.textContent).toContain('750,00');

    // Mandatory safety checkbox starts unchecked; BOTH confirm & issue-only buttons stay disabled!
    const safetyCheck = dialog!.findAll((n) => n.dataset.role === 'batch-issue-safety-check')[0]!;
    const confirmBtn = dialog!.findAll((n) => n.dataset.role === 'batch-issue-confirm')[0]!;
    const issueOnlyBtn = dialog!.findAll((n) => n.dataset.role === 'batch-issue-only')[0]!;
    expect(safetyCheck.checked).toBe(false);
    expect(confirmBtn.disabled).toBe(true);
    expect(confirmBtn.textContent).toBe('Bekreft og utsted (2)');
    expect(issueOnlyBtn.hidden).toBe(false);
    expect(issueOnlyBtn.disabled).toBe(true);

    // Unchecking row #2 (68 750) updates exact BigInt total immediately to 50 000,00 kr
    rowChecks[1]!.checked = false;
    rowChecks[1]!.dispatch('change');
    expect(summaryBar?.textContent).toContain('Valgt: 1 av 3 fakturaer');
    expect(summaryBar?.textContent).toContain('50');
    expect(summaryBar?.textContent).toContain('000,00');
    expect(confirmBtn.textContent).toBe('Bekreft og utsted (1)');

    // Re-check row #2 -> back to 2 selected (118 750,00 kr)
    rowChecks[1]!.checked = true;
    rowChecks[1]!.dispatch('change');
    expect(confirmBtn.textContent).toBe('Bekreft og utsted (2)');

    // Ticking safety checkbox unlocks both confirm buttons
    safetyCheck.checked = true;
    safetyCheck.dispatch('change');
    expect(confirmBtn.disabled).toBe(false);
    expect(issueOnlyBtn.disabled).toBe(false);

    // Clicking Bekreft og utsted (2) sequentially issues 501 + sends EHF, then issues 502 (PDF only)
    confirmBtn.dispatch('click');
    await vi.waitFor(() =>
      expect(dialog!.findAll((n) => n.dataset.role === 'batch-issue-receipt')).toHaveLength(1),
    );

    expect(calls).toEqual(['issue-501', 'send-501', 'issue-502']);
    expect(onInvoiceIssued).toHaveBeenCalledTimes(2);

    // Receipt shows document numbers + statuses + links in-place (zero nested dialogs!)
    expect(dom.body.findAll((n) => n.tagName === 'DIALOG')).toHaveLength(1);
    const receiptText = dialog!.allText();
    expect(receiptText).toContain('2026-0501');
    expect(receiptText).toContain('Utstedt og sendt');
    expect(receiptText).toContain('2026-0502');
    expect(receiptText).toContain('Utstedt (PDF)');

    // Batch workbench updated rows 501 & 502 and hid Utsted og send alle (only 1 unissued left)
    expect(issueAllBtn?.hidden).toBe(true);
    expect(p1.result_label).toContain('Utstedt og sendt');
    expect(p2.result_label).toContain('Utstedt');
  });

  it('supports Utsted uten å sende, test company labels, and standalone renderBatchIssueConfirmContent preview without network', async () => {
    const dom = stubFakeDom('nb');
    const issueSpy = vi.fn().mockResolvedValue(
      makeDraftFaktura(601, { status: 'utstedt', document_number: '2026-0601' }),
    );
    const sendSpy = vi.fn();

    vi.doMock('../api', async () => {
      const actual = await vi.importActual<typeof import('../api')>('../api');
      return {
        ...actual,
        issueFaktura: issueSpy,
        sendFaktura: sendSpy,
      };
    });

    const { openBatchInvoiceIssueDialog, renderBatchIssueConfirmContent } = await import(
      './batch_invoice_issue_dialog'
    );
    const { renderChatActionGroup } = await import('./inline_batch_stack');

    const preloaded: BatchIssuePreparedItem[] = [
      {
        draftId: 601,
        draft: makeDraftFaktura(601, { gross_total: '10000.00' }),
        delivery: 'ehf',
        ready: true,
        alreadyIssued: false,
        blockingReasons: [],
        loadError: null,
        buyerName: 'Fjell Bygg AS',
        buyerOrgnr: '938193045',
        dueDate: '2027-01-10',
        grossTotal: '10000.00',
        currencyCode: 'NOK',
      },
    ];

    // Pure preview renderer works cleanly with zero network calls
    const preview = renderBatchIssueConfirmContent({
      company: makeCompany(),
      items: preloaded,
    }) as unknown as FakeNode;
    expect(preview.allText()).toContain('Fjell Bygg AS');
    expect(preview.allText()).toContain('Elektronisk (EHF)');

    // Opening with preloadedItems + clicking Utsted uten å sende calls issueFaktura ONLY
    const dialog = openBatchInvoiceIssueDialog({
      company: makeCompany(),
      drafts: [{ draftId: 601 }],
      preloadedItems: preloaded,
    }) as unknown as FakeNode;

    const safety = dialog.findAll((n) => n.dataset.role === 'batch-issue-safety-check')[0]!;
    safety.checked = true;
    safety.dispatch('change');

    const issueOnlyBtn = dialog.findAll((n) => n.dataset.role === 'batch-issue-only')[0]!;
    expect(issueOnlyBtn.disabled).toBe(false);
    issueOnlyBtn.dispatch('click');

    await vi.waitFor(() => expect(issueSpy).toHaveBeenCalledTimes(1));
    expect(sendSpy).not.toHaveBeenCalled();

    // Test company batch shows Utsted testfakturaer (2)
    const testBatch = renderChatActionGroup(
      [makeSavedInvoiceProposal(1, 701), makeSavedInvoiceProposal(2, 702)],
      {
        getCompany: () => makeCompany({ is_test: true }),
        getActiveThreadId: () => 5,
        getLevel: () => 'free',
        pendingVoucherFiles: new Map(),
        clearThreadVoucherFiles: () => {},
      },
    ) as unknown as FakeNode;
    const testBtn = testBatch.findAll((n) => n.dataset.role === 'batch-issue-all')[0];
    expect(testBtn?.hidden).toBe(false);
    expect(testBtn?.textContent).toBe('Utsted testfakturaer (2)');
    expect(dom.body.children.length).toBeGreaterThanOrEqual(1);
  });
});
