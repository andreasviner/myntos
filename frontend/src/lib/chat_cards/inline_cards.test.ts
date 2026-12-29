import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Company, QuoteResponse } from '../api';
import type { ChatActionProposal } from '../api_autopost';

type Listener = (event: unknown) => void;

class FakeNode {
  tagName: string;
  className = '';
  textContent = '';
  type = '';
  href = '';
  hidden = false;
  disabled = false;
  open = false;
  checked = false;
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
    confirm: () => true,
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

const SAMPLE_COMPANY = {
  id: 7,
  name: 'Fjord Konsult AS',
  orgnr: '938386730',
  role: 'eier',
  permissions: [
    'ledger:read',
    'ledger:write',
    'quotes:read',
    'quotes:write',
    'invoices:read',
    'invoices:write',
    'products:read',
    'products:write',
    'customers:read',
    'customers:write',
    'ledger:chart',
  ],
  vat_registered: true,
  is_test: false,
  bank_accounts: [],
} as unknown as Company;

const SAMPLE_QUOTE: QuoteResponse = {
  id: 42,
  company_id: 7,
  quote_number: 'T-42',
  kind: 'ordrebekreftelse',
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
  valid_until: null,
  delivery_date: '2026-06-15',
  language: 'nb',
  document_discount_percent: '0.00',
  document_discount_amount: '0.00',
  intro_text: null,
  terms_text: 'Leveres fritt lager.',
  lines: [
    {
      line_no: 1,
      product_id: null,
      description: 'Prosjektering',
      quantity: '10.00',
      unit: 'timer',
      unit_price: '1200.00',
      discount_percent: '0.00',
      tax_code: '3',
      tax_rate_percent: '25.00',
      income_account_number: '3000',
      net_amount: '12000.00',
      vat_amount: '3000.00',
    },
  ],
  subtotals: [],
  line_total: '12000.00',
  allowance_total: '0.00',
  net_total: '12000.00',
  vat_total: '3000.00',
  gross_total: '15000.00',
  converted_invoice_id: null,
  sent_at: null,
  accepted_at: null,
  declined_at: null,
  created_at: '2026-06-01T10:00:00Z',
  updated_at: '2026-06-01T10:00:00Z',
};

describe('Myntos collapsed inline chat preview cards', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it('renders a collapsed quote/order card without auto-POSTing and hydrates only on click', async () => {
    stubFakeDom();
    const executeSpy = vi.fn().mockResolvedValue({
      action_id: 91,
      action_type: 'utkast_tilbud',
      result_kind: 'tilbud_utkast',
      result_id: 42,
      result_label: 'Ordrebekreftelse T-42 til Solberg Bygg AS',
      result_url: '/tilbud/#tilbud-42',
      summary: 'Opprettet ordrebekreftelse T-42 til Solberg Bygg AS.',
      attached_documents: [],
      attachment_warnings: [],
    });
    const getQuoteSpy = vi.fn().mockResolvedValue(SAMPLE_QUOTE);

    vi.doMock('../api_autopost', () => ({
      executeKiChatAction: executeSpy,
    }));
    vi.doMock('../api', async (importOriginal) => {
      const actual = await importOriginal<typeof import('../api')>();
      return {
        ...actual,
        getQuote: getQuoteSpy,
      };
    });

    const { mountInlineQuoteFromChatAction } = await import('./inline_quote_card');

    const proposal: ChatActionProposal = {
      action_id: 91,
      action_type: 'utkast_tilbud',
      title: 'Ordrebekreftelse til Solberg Bygg AS',
      summary: 'Oppretter ordrebekreftelse til Solberg Bygg AS.',
      requires_confirmation: true,
      preview_total: '15000.00',
      warnings: [],
      payload: {
        kind: 'ordrebekreftelse',
        buyer_name: 'Solberg Bygg AS',
        lines: [{ description: 'Prosjektering', quantity: '10', unit_price: '1200.00', tax_code: '3', unit: 'timer' }],
        preview_card: {
          entity_kind: 'ordrebekreftelse',
          badge: 'Ordrebekreftelse',
          title: 'Solberg Bygg AS',
          subtitle: 'Utkast · ikke lagret · Levering 15.06.2026',
          amount: '15 000,00 kr',
          amount_caption: 'inkl. mva',
          initials: 'SB',
          lines: [{ description: 'Prosjektering', meta: '10 timer à 1 200,00 kr · 25 % mva', amount: '12 000,00 kr' }],
          primary_rows: [
            { label: 'Sum eks. mva', value: '12 000,00 kr', numeric: true },
            { label: 'Mva', value: '3 000,00 kr', numeric: true },
          ],
          detail_rows: [{ label: 'Betingelser', value: 'Leveres fritt lager.' }],
          callout: 'Endrer ingenting i regnskapet før et utkast eventuelt faktureres.',
          confirm_label: 'Opprett ordrebekreftelse',
          open_label: 'Åpne i Tilbud og ordre',
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const hostEl = mountInlineQuoteFromChatAction(proposal, {
      getCompany: () => SAMPLE_COMPANY,
      getActiveThreadId: () => 5,
    }) as unknown as FakeNode;

    // Must NOT execute or fetch on mount.
    expect(executeSpy).not.toHaveBeenCalled();
    expect(getQuoteSpy).not.toHaveBeenCalled();

    // Collapsed <details class="compact-more"> starts closed.
    const details = hostEl.findAll((n) => n.tagName === 'DETAILS');
    expect(details).toHaveLength(1);
    expect(details[0]?.open).toBe(false);

    // Explicit click executes and hydrates live quote card.
    const confirmBtns = hostEl.findAll((n) => n.dataset.role === 'confirm-quote-draft');
    expect(confirmBtns).toHaveLength(1);
    confirmBtns[0]?.dispatch('click');
    await vi.waitFor(() => expect(getQuoteSpy).toHaveBeenCalledWith(7, 42));
    expect(executeSpy).toHaveBeenCalledTimes(1);

    const links = hostEl.findAll((n) => n.tagName === 'A');
    expect(links.some((a) => a.href === '/tilbud/#tilbud-42')).toBe(true);
  });

  it('renders a collapsed product card and transitions in place after explicit confirmation', async () => {
    stubFakeDom();
    const executeSpy = vi.fn().mockResolvedValue({
      action_id: 92,
      action_type: 'api_utfor',
      result_kind: 'produkt',
      result_id: 11,
      result_label: 'Produkt 1001 · Konsulenttime',
      result_url: '/produkter/',
      summary: 'Opprettet produktet 1001 · Konsulenttime i produktregisteret.',
      attached_documents: [],
      attachment_warnings: [],
    });

    vi.doMock('../api_autopost', () => ({
      executeKiChatAction: executeSpy,
    }));

    const { mountInlineEntityFromChatAction } = await import('./inline_entity_card');

    const proposal: ChatActionProposal = {
      action_id: 92,
      action_type: 'api_utfor',
      title: 'Opprett produkt: Konsulenttime',
      summary: 'Oppretter produktet Konsulenttime.',
      requires_confirmation: true,
      preview_total: '1200.00',
      warnings: [],
      payload: {
        method: 'POST',
        path: '/api/v1/companies/7/produkter',
        body: { name: 'Konsulenttime', unit_price: '1200.00', unit: 'time', tax_code: '3' },
        preview_card: {
          entity_kind: 'produkt',
          badge: 'Produkt',
          title: 'Konsulenttime',
          subtitle: 'Per time · 25 % mva',
          amount: '1 200,00 kr',
          amount_caption: 'eks. mva',
          initials: 'KO',
          lines: [],
          primary_rows: [
            { label: 'Pris inkl. mva', value: '1 500,00 kr' },
            { label: 'Mva', value: '25 % mva (kode 3)' },
            { label: 'Enhet', value: 'time' },
          ],
          detail_rows: [
            { label: 'Produktnummer', value: 'Tildeles automatisk' },
            { label: 'Salgskonto', value: '3000 Salgsinntekt' },
          ],
          callout: 'Kun grunndata i produktregisteret, ingenting bokføres.',
          confirm_label: 'Opprett produkt',
          open_label: 'Åpne i Produkter',
        },
      },
      executed: false,
      result_kind: null,
      result_id: null,
      result_label: null,
      result_url: null,
    };

    const hostEl = mountInlineEntityFromChatAction(proposal, {
      getCompany: () => SAMPLE_COMPANY,
      getActiveThreadId: () => 5,
    }) as unknown as FakeNode;

    expect(hostEl).not.toBeNull();
    expect(executeSpy).not.toHaveBeenCalled();

    const details = hostEl.findAll((n) => n.tagName === 'DETAILS');
    expect(details).toHaveLength(1);
    expect(details[0]?.open).toBe(false);

    const confirmBtn = hostEl.findAll((n) => n.dataset.role === 'confirm-entity-action')[0];
    expect(confirmBtn?.textContent).toBe('Opprett produkt');
    confirmBtn?.dispatch('click');

    await vi.waitFor(() => expect(executeSpy).toHaveBeenCalledTimes(1));
    const openLinks = hostEl.findAll((n) => n.tagName === 'A');
    expect(openLinks.some((a) => a.href === '/produkter/' && a.textContent.includes('Produkter'))).toBe(true);
  });
});
