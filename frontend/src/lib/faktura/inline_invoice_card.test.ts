import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company, Faktura, FakturaDraft } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { invalidateInlineInvoiceEnv } from './inline_invoice_payload';

type Listener = (event: unknown) => void;

class FakeNode {
  tagName: string;
  className = '';
  textContent = '';
  type = '';
  href = '';
  hidden = false;
  disabled = false;
  isConnected = true;
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  children: FakeNode[] = [];
  private listeners = new Map<string, Listener[]>();

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
  }

  append(...nodes: Array<FakeNode | string>): void {
    for (const n of nodes) {
      if (typeof n === 'string') {
        const span = new FakeNode('span');
        span.textContent = n;
        this.children.push(span);
      } else {
        this.children.push(n);
      }
    }
  }

  replaceChildren(...nodes: Array<FakeNode | string>): void {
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

  focus(): void {
    // no-op
  }

  findAll(predicate: (node: FakeNode) => boolean): FakeNode[] {
    const out: FakeNode[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) {
      out.push(...child.findAll(predicate));
    }
    return out;
  }
}

function stubFakeDom(): void {
  vi.stubGlobal('document', {
    createElement: (tag: string) => new FakeNode(tag),
    createElementNS: (_ns: string, tag: string) => new FakeNode(tag),
    documentElement: { dataset: {} },
  });
  vi.stubGlobal('window', {
    localStorage: {
      getItem: () => null,
      setItem: () => undefined,
      removeItem: () => undefined,
      clear: () => undefined,
      key: () => null,
      length: 0,
    },
    location: { href: 'https://myntos.no/ki/', origin: 'https://myntos.no' },
  });
}

const COMPANY: Company = {
  id: 12,
  name: 'Eksempel AS',
  orgnr: '938386730',
  organisation_form: 'AS',
  city: 'Oslo',
  country: 'NO',
  vat_registered: true,
  vat_registered_from: '2026-01-01',
  bank_accounts: [
    {
      id: 1,
      ledger_account_number: '1920',
      bank_account: '42143341180',
      name: 'Driftskonto',
      currency_code: 'NOK',
      kind: 'driftskonto',
      is_primary: true,
      ocr_enabled: false,
    },
  ],
  is_test: false,
  ki_enabled: true,
  role: 'eier',
  permissions: ['ledger:read', 'ledger:write', 'organization:manage'],
} as unknown as Company;

const SAVED_DRAFT: Faktura = {
  id: 77,
  document_type: 'faktura',
  status: 'utkast',
  document_number: null,
  party_id: null,
  buyer_name: 'Kunde AS',
  buyer_orgnr: '938193045',
  buyer_address_line: 'Storgata 1',
  buyer_postal_code: '0155',
  buyer_city: 'Oslo',
  buyer_country: 'NO',
  buyer_is_business: true,
  seller_name: 'Eksempel AS',
  seller_orgnr: '938386730',
  seller_vat_registered: true,
  seller_in_foretaksregisteret: true,
  seller_bank_account: '42143341180',
  bank_account_id: 1,
  issue_date: '2026-05-01',
  delivery_date: '2026-05-01',
  delivery_place: 'Oslo',
  due_date: '2026-05-15',
  currency_code: 'NOK',
  buyer_reference: null,
  order_reference: null,
  payment_reference: null,
  payment_reference_auto: false,
  note: null,
  reverse_charge: false,
  document_discount_percent: '5',
  document_discount_amount: '0.00',
  language: 'nb',
  lines: [
    {
      line_no: 1,
      description: 'Konsulentbistand',
      quantity: '2',
      unit_code: 'HUR',
      unit_price: '1500.00',
      discount_percent: '12.5',
      tax_code: '3',
      tax_rate_percent: '25',
      net_amount: '2625.00',
      vat_amount: '656.25',
    },
  ],
  subtotals: [],
  net_total: '2493.75',
  vat_total: '623.44',
  gross_total: '3117.19',
  markings: [],
  violations: [],
  voucher_id: null,
  credits_document_id: null,
  credited_by_document_id: null,
  has_ehf: false,
  ehf_sending: null,
  payment_state: null,
  paid_amount: null,
  outstanding: null,
  overdue: false,
  payments: [],
};

const CATALOGUE = {
  tax_options: [],
  units: [
    { code: 'EA', label: 'stk' },
    { code: 'HUR', label: 'time' },
  ],
  default_unit: 'EA',
  default_payment_term_days: 14,
  e_invoice_mandatory_from: '2027-01-01',
  ai_available: true,
  ai_max_chars: 4000,
};

async function flushPromises(): Promise<void> {
  for (let i = 0; i < 8; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

afterEach(() => {
  invalidateInlineInvoiceEnv();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('inline_invoice_card (Bug #38)', () => {
  it('does NOT auto-POST/create a draft when mounting an unexecuted KI chat proposal, and creates only on explicit click', async () => {
    stubFakeDom();
    const calls: Array<{ method: string; url: string }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      calls.push({ method, url });
      if (url.endsWith('/utfor-forslag')) {
        return new Response(
          JSON.stringify({
            company_id: 12,
            result_kind: 'faktura_utkast',
            result_id: 77,
            result_label: 'Fakturautkast #77',
            result_url: '/faktura/#utkast-77',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.endsWith('/faktura/77')) {
        return new Response(JSON.stringify(SAVED_DRAFT), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.endsWith('/faktura/katalog')) {
        return new Response(JSON.stringify(CATALOGUE), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('/parties')) {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify(null), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const { mountInlineInvoiceFromChatAction } = await import('./inline_invoice_card');
    const proposal: ChatActionProposal = {
      action_id: 42,
      action_type: 'utkast_faktura',
      title: 'Fakturautkast til Kunde AS',
      summary: '2 timer konsulentbistand',
      requires_confirmation: true,
      preview_total: '3750.00',
      warnings: [],
      payload: {
        buyer_name: 'Kunde AS',
        lines: [{ description: 'Konsulentbistand', quantity: '2', unit_price: '1500.00' }],
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const container = mountInlineInvoiceFromChatAction(proposal, {
      surface: 'chat',
      getCompany: () => COMPANY,
      getActiveThreadId: () => 5,
    }) as unknown as FakeNode;

    await flushPromises();

    // Opening an old chat with an unexecuted invoice proposal MUST NOT fire ANY POST!
    expect(calls.filter((c) => c.method === 'POST')).toEqual([]);
    expect(proposal.executed).toBe(false);

    // Explicit confirm button is rendered; clicking it executes the proposal once.
    const createBtn = container.findAll((n) => n.dataset.role === 'create-inline-draft')[0];
    expect(createBtn).toBeDefined();
    createBtn!.dispatch('click');

    await flushPromises();

    expect(calls.filter((c) => c.method === 'POST' && c.url.endsWith('/utfor-forslag'))).toHaveLength(
      1,
    );
    expect(proposal.executed).toBe(true);
    expect(proposal.result_id).toBe(77);
  });

  it('preserves line discount_percent and document_discount_percent when editing a draft via mountInlineInvoiceFromDraft', async () => {
    stubFakeDom();
    let patchBody: Record<string, unknown> | null = null;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? 'GET').toUpperCase();
      if (method === 'GET' && url.endsWith('/faktura/77')) {
        return new Response(JSON.stringify(SAVED_DRAFT), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (method === 'PATCH' && url.endsWith('/faktura/77')) {
        patchBody = JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>;
        return new Response(JSON.stringify(SAVED_DRAFT), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.endsWith('/faktura/katalog')) {
        return new Response(JSON.stringify(CATALOGUE), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (url.includes('/parties')) {
        return new Response(JSON.stringify([]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      return new Response(JSON.stringify(null), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    });
    vi.stubGlobal('fetch', fetchMock);
    vi.resetModules();

    const { mountInlineInvoiceFromDraft } = await import('./inline_invoice_card');
    const revisionProposal: FakturaDraft = {
      party_id: null,
      party_match: null,
      buyer_name: 'Kunde AS',
      buyer_orgnr: '938193045',
      buyer_orgnr_source: 'tekst',
      buyer_register_suggestion: null,
      buyer_address_line: 'Storgata 1',
      buyer_postal_code: '0155',
      buyer_city: 'Oslo',
      buyer_is_business: true,
      invoice_email: null,
      delivery_date: '2026-05-01',
      delivery_place: 'Oslo',
      due_date: '2026-06-01',
      buyer_reference: null,
      order_reference: null,
      note: null,
      currency_code: 'NOK',
      language: 'nb',
      edit_draft_id: 77,
      lines: [
        {
          description: 'Konsulentbistand',
          quantity: '2',
          unit_code: 'HUR',
          unit_price: '1600.00',
          tax_code: '3',
        },
      ],
      warnings: [],
      ki_level: 'free',
    };

    mountInlineInvoiceFromDraft(revisionProposal, {
      surface: 'frontpage',
      getCompany: () => COMPANY,
    });

    await flushPromises();

    expect(patchBody).not.toBeNull();
    expect(patchBody!.document_discount_percent).toBe('5');
    expect(patchBody!.document_discount_amount).toBe('0.00');
    const lines = patchBody!.lines as Array<{ discount_percent: string; unit_price: string }>;
    expect(lines[0]?.unit_price).toBe('1600.00');
    expect(lines[0]?.discount_percent).toBe('12.5');
  });
});
