/**
 * Pure presentation & filtering helpers for third-party webshop, payment, and
 * POS connectors on `/organisasjon/#tilkoblinger` and `/oppgjor/`.
 */

import type {
  CatalogProvider,
  CommerceConnection,
  CommerceEventSummary,
  ConnectorCategory,
} from './api';
import { normaliseSearchText } from './format';
import { currentLocale, t } from './i18n';

export type CatalogCategoryFilter = 'alle' | ConnectorCategory;

export const CATALOG_CATEGORIES: ReadonlyArray<{
  value: CatalogCategoryFilter;
  labelNb: string;
  labelEn: string;
}> = [
  { value: 'alle', labelNb: 'Alle', labelEn: 'All' },
  { value: 'bank', labelNb: 'Bank', labelEn: 'Bank' },
  { value: 'nettbutikk', labelNb: 'Nettbutikk', labelEn: 'Webshop' },
  { value: 'betaling', labelNb: 'Betaling', labelEn: 'Payments' },
  { value: 'kassasystem', labelNb: 'Kassasystem', labelEn: 'POS' },
  { value: 'webhook', labelNb: 'Webhook', labelEn: 'Webhook' },
];

export const COMMERCE_TAX_CODE_OPTIONS: ReadonlyArray<{
  value: string;
  labelNb: string;
  labelEn: string;
}> = [
  {
    value: '',
    labelNb: 'Bruk satser fra leverandøren (bekreft ved tvil)',
    labelEn: 'Use provider rates (confirm when uncertain)',
  },
  { value: '3', labelNb: '3 – Utgående mva høy sats (25 %)', labelEn: '3 – Standard VAT (25%)' },
  { value: '31', labelNb: '31 – Utgående mva middels sats (15 %)', labelEn: '31 – Food VAT (15%)' },
  { value: '33', labelNb: '33 – Utgående mva lav sats (12 %)', labelEn: '33 – Low VAT (12%)' },
  { value: '5', labelNb: '5 – Fritatt for mva (0 %)', labelEn: '5 – Zero-rated exempt (0%)' },
  {
    value: '6',
    labelNb: '6 – Utenfor merverdiavgiftsloven (0 %)',
    labelEn: '6 – Outside VAT Act (0%)',
  },
  { value: '52', labelNb: '52 – Utførsel / eksport (0 %)', labelEn: '52 – Export (0%)' },
  { value: '0', labelNb: '0 – Ikke mva-pliktig selskap', labelEn: '0 – Not VAT-registered' },
];

export function categoryLabel(category: ConnectorCategory): string {
  switch (category) {
    case 'bank':
      return t('Bank', 'Bank');
    case 'nettbutikk':
      return t('Nettbutikk', 'Webshop');
    case 'betaling':
      return t('Betaling', 'Payments');
    case 'kassasystem':
      return t('Kassasystem', 'POS');
    case 'webhook':
      return t('Webhook', 'Webhook');
  }
}

type SvgShape =
  | { tag: 'path'; attrs: Record<string, string> }
  | { tag: 'rect'; attrs: Record<string, string> }
  | { tag: 'line'; attrs: Record<string, string> };

const SVG_NS = 'http://www.w3.org/2000/svg';

const CATEGORY_ICON_SHAPES: Record<ConnectorCategory, readonly SvgShape[]> = {
  bank: [
    { tag: 'path', attrs: { d: 'M3 9.5L12 4l9 5.5' } },
    { tag: 'line', attrs: { x1: '3', y1: '19.5', x2: '21', y2: '19.5' } },
    { tag: 'line', attrs: { x1: '6', y1: '10', x2: '6', y2: '17' } },
    { tag: 'line', attrs: { x1: '10', y1: '10', x2: '10', y2: '17' } },
    { tag: 'line', attrs: { x1: '14', y1: '10', x2: '14', y2: '17' } },
    { tag: 'line', attrs: { x1: '18', y1: '10', x2: '18', y2: '17' } },
  ],
  nettbutikk: [
    {
      tag: 'path',
      attrs: {
        d: 'M6 8h12a1 1 0 0 1 1 1.09l-.8 9.91a2 2 0 0 1-2 1.85H7.8a2 2 0 0 1-2-1.85L5 9.09A1 1 0 0 1 6 8z',
      },
    },
    { tag: 'path', attrs: { d: 'M9 8V6a3 3 0 0 1 6 0v2' } },
  ],
  betaling: [
    { tag: 'rect', attrs: { x: '3', y: '5.5', width: '18', height: '13', rx: '2.5' } },
    { tag: 'line', attrs: { x1: '3', y1: '10', x2: '21', y2: '10' } },
    { tag: 'line', attrs: { x1: '7', y1: '14.5', x2: '11', y2: '14.5' } },
  ],
  kassasystem: [
    {
      tag: 'path',
      attrs: {
        d: 'M6 3.5h12v17l-2.25-1.5L13.5 20.5 12 19l-1.5 1.5-2.25-1.5L6 20.5v-17z',
      },
    },
    { tag: 'line', attrs: { x1: '9', y1: '8.5', x2: '15', y2: '8.5' } },
    { tag: 'line', attrs: { x1: '9', y1: '12.5', x2: '13.5', y2: '12.5' } },
  ],
  webhook: [
    { tag: 'path', attrs: { d: 'M9.5 15.5H7a3.5 3.5 0 0 1 0-7h2.5' } },
    { tag: 'path', attrs: { d: 'M14.5 8.5H17a3.5 3.5 0 0 1 0 7h-2.5' } },
    { tag: 'line', attrs: { x1: '9', y1: '12', x2: '15', y2: '12' } },
  ],
};

export function categoryIconShapes(category: ConnectorCategory): readonly SvgShape[] {
  return CATEGORY_ICON_SHAPES[category] ?? CATEGORY_ICON_SHAPES.webhook;
}

export interface SvgDocumentLike {
  createElementNS(namespaceURI: string, qualifiedName: string): Element;
}

/**
 * Build a minimal, trademark-free inline SVG icon representing a connector's
 * functional category (webshop, payments, POS, or webhook).
 */
export function createCategoryIcon(
  category: ConnectorCategory,
  doc: SvgDocumentLike = document,
): SVGSVGElement {
  const svg = doc.createElementNS(SVG_NS, 'svg') as SVGSVGElement;
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.75');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');

  for (const shape of categoryIconShapes(category)) {
    const node = doc.createElementNS(SVG_NS, shape.tag);
    for (const [k, v] of Object.entries(shape.attrs)) {
      node.setAttribute(k, v);
    }
    svg.append(node);
  }
  return svg;
}

export function authMethodLabel(provider: CatalogProvider): string {
  const hasApiKey = provider.auth_modes.includes('api_key');
  const hasOAuth = provider.oauth_available;
  const hasWebhook = provider.auth_modes.includes('webhook');
  if (hasWebhook && !hasApiKey && !hasOAuth) {
    return t('Signert webhook', 'Signed webhook');
  }
  if (hasOAuth) {
    if (hasApiKey) return t('OAuth / API-nøkkel', 'OAuth / API key');
    return provider.supports_webhooks
      ? t('OAuth / webhook', 'OAuth / webhook')
      : t('OAuth', 'OAuth');
  }
  if (provider.supports_webhooks) {
    return t('API-nøkkel / webhook', 'API key / webhook');
  }
  return t('API-nøkkel', 'API key');
}

export function connectionStatusBadge(conn: CommerceConnection): {
  label: string;
  tone: 'ok' | 'warn' | 'err' | 'neutral';
} {
  if (conn.status === 'error') {
    return { label: t('Feil ved synk', 'Sync error'), tone: 'err' };
  }
  if (conn.status === 'pending_oauth') {
    return { label: t('Venter på godkjenning', 'Pending authorisation'), tone: 'warn' };
  }
  if (conn.status === 'paused') {
    return { label: t('Pauset', 'Paused'), tone: 'neutral' };
  }
  if (conn.needs_review_events > 0) {
    return {
      label: t(
        `${conn.needs_review_events} trenger gjennomsyn`,
        `${conn.needs_review_events} need review`,
      ),
      tone: 'warn',
    };
  }
  if (conn.pending_events > 0) {
    return {
      label: t(
        `${conn.pending_events} klare i Oppgjør`,
        `${conn.pending_events} ready in Settlements`,
      ),
      tone: 'ok',
    };
  }
  return { label: t('Aktiv', 'Active'), tone: 'ok' };
}

export function eventStatusBadge(ev: CommerceEventSummary): {
  label: string;
  tone: 'ok' | 'warn' | 'err' | 'neutral';
} {
  switch (ev.status) {
    case 'booked':
      return {
        label: ev.booked_voucher_no
          ? t(`Bokført (${ev.booked_voucher_no})`, `Booked (${ev.booked_voucher_no})`)
          : t('Bokført', 'Booked'),
        tone: 'ok',
      };
    case 'needs_review':
      return { label: t('Trenger gjennomsyn', 'Needs review'), tone: 'warn' };
    case 'error':
      return { label: t('Feil', 'Error'), tone: 'err' };
    case 'ignored':
      return { label: t('Ignorert', 'Ignored'), tone: 'neutral' };
    default:
      return { label: t('Klar til bokføring', 'Ready to book'), tone: 'ok' };
  }
}

export function filterCatalogProviders(
  providers: readonly CatalogProvider[],
  category: CatalogCategoryFilter,
  query: string,
): CatalogProvider[] {
  const q = normaliseSearchText(query);
  return providers.filter((p) => {
    if (category !== 'alle' && p.category !== category) return false;
    if (!q) return true;
    const haystack = normaliseSearchText(
      `${p.name} ${p.slug} ${p.category} ${categoryLabel(p.category)} ${p.tagline} ${p.description}`,
    );
    return haystack.includes(q);
  });
}

export function formatSyncTimestamp(iso: string | null): string {
  if (!iso) return t('Ikke synkronisert ennå', 'Not synced yet');
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return t('Synkronisert', 'Synced');
  return dt.toLocaleString(currentLocale(), {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function webhookSamplePayloadJson(): string {
  return JSON.stringify(
    {
      external_event_id: 'Z-2026-12-18-01',
      kind: 'daily_sales',
      event_date: '2026-12-18',
      reference: 'Z-0042',
      description: 'Dagsoppgjør kasse 1',
      currency: 'NOK',
      sales_lines: [
        { gross_amount: '10000.00', vat_rate_pct: '25', description: 'Varesalg 25 %' },
        { gross_amount: '2300.00', vat_rate_pct: '15', description: 'Mat og drikke 15 %' },
      ],
      payment_lines: [
        { method: 'bankkort', amount: '9800.00' },
        { method: 'vipps', amount: '2500.00' },
      ],
    },
    null,
    2,
  );
}
