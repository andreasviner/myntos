import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CatalogProvider, CommerceConnection, CommerceEventSummary } from './api';
import {
  COMMERCE_TAX_CODE_OPTIONS,
  authMethodLabel,
  categoryIconShapes,
  categoryLabel,
  connectionStatusBadge,
  createCategoryIcon,
  eventStatusBadge,
  filterCatalogProviders,
  formatSyncTimestamp,
  webhookSamplePayloadJson,
} from './koblinger';

function makeProvider(overrides: Partial<CatalogProvider>): CatalogProvider {
  return {
    slug: 'shopify',
    name: 'Shopify',
    category: 'nettbutikk',
    monogram: 'SH',
    tagline: 'Daglig salg og utbetalinger',
    description: 'Synkroniserer daglig nettbutikksalg.',
    setup_steps: [],
    auth_modes: ['api_key'],
    oauth_available: false,
    supports_polling: true,
    supports_webhooks: false,
    default_event_kind: 'daily_sales',
    credential_fields: [],
    config_fields: [],
    active_count: 0,
    ...overrides,
  };
}

function makeConnection(overrides: Partial<CommerceConnection>): CommerceConnection {
  return {
    id: 1,
    company_id: 10,
    public_id: 'pub_123',
    provider: 'stripe',
    provider_name: 'Stripe',
    category: 'betaling',
    monogram: 'ST',
    display_name: 'Stripe Nettbutikk',
    status: 'active',
    auth_mode: 'api_key',
    has_credentials: true,
    config: {},
    auto_post: false,
    sync_interval_minutes: 360,
    supports_polling: true,
    supports_webhooks: true,
    webhook_url: 'https://api.myntos.no/api/v1/webhooks/koblinger/pub_123',
    webhook_secret_prefix: 'myntos_whk_ab',
    last_synced_at: null,
    last_sync_status: null,
    last_error_code: null,
    last_error_message: null,
    pending_events: 0,
    needs_review_events: 0,
    created_at: '2026-12-18T10:00:00Z',
    updated_at: '2026-12-18T10:00:00Z',
    ...overrides,
  };
}

function makeEvent(overrides: Partial<CommerceEventSummary>): CommerceEventSummary {
  return {
    id: 5,
    company_id: 10,
    connection_id: 1,
    provider: 'shopify',
    provider_name: 'Shopify',
    external_event_id: 'shopify_day_2026-12-18',
    event_kind: 'daily_sales',
    event_date: '2026-12-18',
    reference: 'SH-20261218',
    description: 'Shopify dagssalg',
    currency: 'NOK',
    gross_sales: '1250.00',
    refunds: '0.00',
    fees: '0.00',
    net_amount: '1250.00',
    transaction_count: 3,
    status: 'pending',
    needs_review: false,
    warnings: [],
    booked_voucher_id: null,
    booked_voucher_no: null,
    booked_at: null,
    auto_booked: false,
    error_message: null,
    received_at: '2026-12-18T12:00:00Z',
    ...overrides,
  };
}

describe('koblinger helpers', () => {
  it('filters catalog providers by category and search query', () => {
    const providers = [
      makeProvider({ slug: 'folio', name: 'Folio', category: 'bank' }),
      makeProvider({ slug: 'shopify', name: 'Shopify', category: 'nettbutikk' }),
      makeProvider({
        slug: 'stripe',
        name: 'Stripe',
        category: 'betaling',
        tagline: 'Kortgebyrer og utbetalinger',
      }),
      makeProvider({ slug: 'zettle', name: 'Zettle (PayPal)', category: 'kassasystem' }),
      makeProvider({ slug: 'generic_webhook', name: 'Webhook', category: 'webhook' }),
    ];

    expect(filterCatalogProviders(providers, 'alle', '').map((p) => p.slug)).toEqual([
      'folio',
      'shopify',
      'stripe',
      'zettle',
      'generic_webhook',
    ]);
    expect(filterCatalogProviders(providers, 'bank', '').map((p) => p.slug)).toEqual(['folio']);
    expect(categoryLabel('bank')).toBe('Bank');
    expect(categoryIconShapes('bank').length).toBeGreaterThan(0);
    expect(filterCatalogProviders(providers, 'kassasystem', '').map((p) => p.slug)).toEqual([
      'zettle',
    ]);
    expect(filterCatalogProviders(providers, 'alle', 'kortgebyrer').map((p) => p.slug)).toEqual([
      'stripe',
    ]);
    expect(filterCatalogProviders(providers, 'nettbutikk', 'stripe')).toEqual([]);
  });

  it('derives accurate category and auth labels', () => {
    expect(categoryLabel('nettbutikk')).toBe('Nettbutikk');
    expect(categoryLabel('betaling')).toBe('Betaling');
    expect(categoryLabel('kassasystem')).toBe('Kassasystem');
    expect(categoryLabel('webhook')).toBe('Webhook');

    expect(authMethodLabel(makeProvider({ auth_modes: ['webhook'] }))).toBe('Signert webhook');
    expect(authMethodLabel(makeProvider({ oauth_available: true }))).toBe('OAuth / API-nøkkel');
    expect(
      authMethodLabel(
        makeProvider({ auth_modes: ['oauth2'], oauth_available: true, supports_webhooks: false }),
      ),
    ).toBe('OAuth');
    expect(
      authMethodLabel(
        makeProvider({
          auth_modes: ['oauth2', 'webhook'],
          oauth_available: true,
          supports_webhooks: true,
        }),
      ),
    ).toBe('OAuth / webhook');
    expect(authMethodLabel(makeProvider({ supports_webhooks: true }))).toBe('API-nøkkel / webhook');
    expect(authMethodLabel(makeProvider({}))).toBe('API-nøkkel');
  });

  it('prioritizes connection and event status badges properly', () => {
    expect(connectionStatusBadge(makeConnection({ status: 'error' })).tone).toBe('err');
    expect(connectionStatusBadge(makeConnection({ status: 'pending_oauth' }))).toEqual({
      label: 'Venter på godkjenning',
      tone: 'warn',
    });
    expect(connectionStatusBadge(makeConnection({ status: 'paused' })).tone).toBe('neutral');
    expect(
      connectionStatusBadge(makeConnection({ needs_review_events: 2, pending_events: 5 })).tone,
    ).toBe('warn');
    expect(connectionStatusBadge(makeConnection({ pending_events: 3 })).tone).toBe('ok');
    expect(connectionStatusBadge(makeConnection({})).label).toBe('Aktiv');

    expect(eventStatusBadge(makeEvent({ status: 'booked', booked_voucher_no: 'BILAG-42' }))).toEqual({
      label: 'Bokført (BILAG-42)',
      tone: 'ok',
    });
    expect(eventStatusBadge(makeEvent({ status: 'needs_review' })).tone).toBe('warn');
    expect(eventStatusBadge(makeEvent({ status: 'error' })).tone).toBe('err');
    expect(eventStatusBadge(makeEvent({ status: 'ignored' })).tone).toBe('neutral');
    expect(eventStatusBadge(makeEvent({ status: 'pending' })).tone).toBe('ok');
  });

  it('produces valid balanced canonical JSON sample and includes all Norwegian sales VAT codes', () => {
    const sample = JSON.parse(webhookSamplePayloadJson());
    expect(sample.currency).toBe('NOK');
    expect(sample.kind).toBe('daily_sales');
    expect(sample.sales_lines).toHaveLength(2);
    expect(sample.payment_lines).toHaveLength(2);

    const codes = COMMERCE_TAX_CODE_OPTIONS.map((o) => o.value);
    expect(codes).toEqual(['', '3', '31', '33', '5', '6', '52', '0']);
    expect(formatSyncTimestamp(null)).toBe('Ikke synkronisert ennå');
    expect(formatSyncTimestamp('invalid-date')).toBe('Synkronisert');
  });

  it('builds accessible minimal inline SVG icons for every connector category', () => {
    interface FakeEl {
      tagName: string;
      ns: string;
      attrs: Record<string, string>;
      children: FakeEl[];
      setAttribute: (k: string, v: string) => void;
      append: (...nodes: FakeEl[]) => void;
    }
    const fakeDoc = {
      createElementNS(ns: string, tag: string): Element {
        const node: FakeEl = {
          tagName: tag,
          ns,
          attrs: {},
          children: [],
          setAttribute(k, v) {
            this.attrs[k] = v;
          },
          append(...nodes) {
            this.children.push(...nodes);
          },
        };
        return node as unknown as Element;
      },
    };

    for (const cat of ['nettbutikk', 'betaling', 'kassasystem', 'webhook'] as const) {
      const shapes = categoryIconShapes(cat);
      expect(shapes.length).toBeGreaterThanOrEqual(2);
      const svg = createCategoryIcon(cat, fakeDoc) as unknown as FakeEl;
      expect(svg.tagName).toBe('svg');
      expect(svg.ns).toBe('http://www.w3.org/2000/svg');
      expect(svg.attrs.viewBox).toBe('0 0 24 24');
      expect(svg.attrs['aria-hidden']).toBe('true');
      expect(svg.children).toHaveLength(shapes.length);
    }
  });
});

describe('api/koblinger startCommerceOAuth URL encoding', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('percent-encodes the provider slug in the OAuth start path', async () => {
    const urls: string[] = [];
    const data = new Map<string, string>([
      ['myntos.company', JSON.stringify({ id: 10, name: 'Test AS', verified: true })],
    ]);
    vi.stubGlobal('window', {
      localStorage: {
        get length() {
          return data.size;
        },
        clear: () => data.clear(),
        getItem: (k: string) => data.get(k) ?? null,
        key: (i: number) => [...data.keys()][i] ?? null,
        removeItem: (k: string) => data.delete(k),
        setItem: (k: string, v: string) => data.set(k, v),
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        urls.push(String(input));
        return new Response(JSON.stringify({ authorize_url: 'https://provider.example/auth' }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
    vi.resetModules();
    const { startCommerceOAuth } = await import('./api/koblinger');
    await startCommerceOAuth(10, '../evil/slug', {});
    expect(urls[0]).toMatch(/\/api\/v1\/companies\/10\/koblinger\/oauth\/\.\.%2Fevil%2Fslug\/start$/);
  });
});
