/**
 * Unit tests for Kontohjelp route mapping, offline search, build-time help
 * article index, keyboard shortcut guard and safe DOM markdown rendering.
 */

import { describe, expect, it } from 'vitest';

import { ALL_HELP_ARTICLES, helpArticlesForRoute } from './helpindex';
import {
  appPathLabel,
  appliesToLabel,
  fallbackRouteHelp,
  normalizeNorwegianSearch,
  normalizeRoutePath,
  parseHelpFrontmatter,
  ROUTE_HELP_FALLBACK,
  safeMarkdownHref,
  searchHelpArticles,
  searchOfflineScenarios,
  shouldHandleHelpShortcut,
  taxDeductibleLabel,
} from './kontohjelp';

describe('normalizeRoutePath and fallbackRouteHelp', () => {
  it('normalises slashes, queries and hashes cleanly', () => {
    expect(normalizeRoutePath('')).toBe('/');
    expect(normalizeRoutePath('/')).toBe('/');
    expect(normalizeRoutePath('/kontantstrom')).toBe('/kontantstrom/');
    expect(normalizeRoutePath('faktura?tab=utkast#top')).toBe('/faktura/');
    expect(normalizeRoutePath('/mva-justeringer/')).toBe('/mva-justeringer/');
  });

  it('resolves exact working pages and falls back cleanly for unknown paths', () => {
    expect(fallbackRouteHelp('/kontantstrom/').pageTitle).toBe('Betaling (kontantstrøm)');
    expect(fallbackRouteHelp('/reise').pageTitle).toBe('Reise, utlegg og kjørebok');
    expect(fallbackRouteHelp('/periodisering/').suggestedQueries).toContain('periodisering');
    expect(fallbackRouteHelp('/ukjent/sti/').route).toBe('/');
  });

  it('covers every major Myntos working page', () => {
    for (const route of [
      '/',
      '/kontantstrom/',
      '/faktura/',
      '/tilbud/',
      '/produkter/',
      '/timer/',
      '/leverandorfaktura/',
      '/innkommende/',
      '/bank/',
      '/reise/',
      '/lonn/',
      '/amelding/',
      '/mva/',
      '/mva-justeringer/',
      '/regnskap/',
      '/budsjett/',
      '/analyse/',
      '/periodisering/',
      '/perioder/',
      '/anlegg/',
      '/arsavslutning/',
      '/skattemelding/',
      '/aksjonaer/',
      '/aarsregnskap/',
      '/kontoplan/',
      '/avdelinger/',
      '/parter/',
      '/frister/',
      '/meldinger/',
      '/saft/',
      '/klienter/',
      '/webhooks/',
      '/organisasjon/',
      '/kontohjelp/',
    ]) {
      expect(ROUTE_HELP_FALLBACK[route]).toBeDefined();
    }
  });
});

describe('Norwegian search normalisation and offline fallback', () => {
  it('folds æ/ø/å and ae/oe/aa consistently', () => {
    expect(normalizeNorwegianSearch('Mva-oppgjør')).toBe(normalizeNorwegianSearch('mva-oppgjoer'));
    expect(normalizeNorwegianSearch('Kjørebok')).toBe(normalizeNorwegianSearch('kjorebok'));
    expect(normalizeNorwegianSearch('30 000')).toBe('30000');
  });

  it('finds offline scenarios by Norwegian term, ASCII fallback and account number', () => {
    expect(searchOfflineScenarios('overtidsmat').map((s) => s.id)).toContain('overtidsmat');
    expect(searchOfflineScenarios('programvare utland').map((s) => s.id)).toContain(
      'programvare-utland',
    );
    expect(searchOfflineScenarios('7770').map((s) => s.id)).toContain('bankgebyr-kortgebyr');
    expect(searchOfflineScenarios('mva oppgjor').map((s) => s.id)).toContain('mva-oppgjor');
  });
});

describe('build-time help article index (docs/agents/help/)', () => {
  it('indexes all help articles with non-empty titles and /llms/help/ URLs', () => {
    expect(ALL_HELP_ARTICLES.length).toBeGreaterThan(200);
    for (const article of ALL_HELP_ARTICLES) {
      expect(article.title.length).toBeGreaterThan(2);
      expect(article.url.startsWith('/llms/help/')).toBe(true);
      expect(article.url.endsWith('.md')).toBe(true);
    }
  });

  it('maps key working pages to their real help articles', () => {
    expect(helpArticlesForRoute('/kontantstrom/').length).toBeGreaterThan(5);
    expect(helpArticlesForRoute('/faktura/').length).toBeGreaterThan(10);
    expect(helpArticlesForRoute('/reise/').some((a) => a.slug === 'travel/keep-a-kjorebok-for-enk')).toBe(
      true,
    );
    expect(helpArticlesForRoute('/lonn/').some((a) => a.slug === 'payroll/run-monthly-payroll')).toBe(
      true,
    );
    expect(helpArticlesForRoute('/mva/').some((a) => a.slug === 'vat/send-the-vat-return')).toBe(
      true,
    );
  });

  it('searches help articles across title, description and area', () => {
    const hits = searchHelpArticles(ALL_HELP_ARTICLES, 'kreditnota');
    expect(hits.length).toBeGreaterThan(0);
    expect(hits.some((a) => a.slug === 'invoices/credit-an-invoice')).toBe(true);
  });
});

describe('parseHelpFrontmatter and safeMarkdownHref', () => {
  it('extracts title, description, pages, skill and markdown body', () => {
    const sample = [
      '---',
      'title: Issue an invoice',
      'description: How to issue a sales invoice in Myntos.',
      'pages: /faktura/ /tilbud/',
      'skill: myntos-faktura',
      '---',
      '',
      '# Issue an invoice',
      '',
      'Open «Faktura» and press **Lag faktura**.',
    ].join('\n');

    const parsed = parseHelpFrontmatter(sample);
    expect(parsed.title).toBe('Issue an invoice');
    expect(parsed.pages).toEqual(['/faktura/', '/tilbud/']);
    expect(parsed.skill).toBe('myntos-faktura');
    expect(parsed.body).toContain('# Issue an invoice');
  });

  it('normalises myntos.no links to site-relative and rejects javascript: URLs', () => {
    expect(safeMarkdownHref('https://myntos.no/llms/help/vat/send-the-vat-return.md')).toBe(
      '/llms/help/vat/send-the-vat-return.md',
    );
    expect(safeMarkdownHref('/faktura/')).toBe('/faktura/');
    expect(safeMarkdownHref('https://skatteetaten.no')).toBe('https://skatteetaten.no');
    expect(safeMarkdownHref('javascript:alert(1)')).toBeNull();
    expect(safeMarkdownHref('//evil.example/x')).toBeNull();
  });
});

describe('shouldHandleHelpShortcut and UI labels', () => {
  it('only handles bare ? outside editable fields', () => {
    expect(shouldHandleHelpShortcut({ key: '?', target: null })).toBe(true);
    expect(shouldHandleHelpShortcut({ key: '?', target: { tagName: 'BODY' } as unknown as EventTarget })).toBe(true);
    expect(shouldHandleHelpShortcut({ key: '?', ctrlKey: true, target: null })).toBe(false);
    expect(shouldHandleHelpShortcut({ key: 'h', target: null })).toBe(false);
    expect(
      shouldHandleHelpShortcut({ key: '?', target: { tagName: 'INPUT' } as unknown as EventTarget }),
    ).toBe(false);
    expect(
      shouldHandleHelpShortcut({ key: '?', target: { tagName: 'TEXTAREA' } as unknown as EventTarget }),
    ).toBe(false);
    expect(
      shouldHandleHelpShortcut({
        key: '?',
        target: { tagName: 'DIV', isContentEditable: true } as unknown as EventTarget,
      }),
    ).toBe(false);
  });

  it('returns plain Bokmål labels for badges and app links', () => {
    expect(taxDeductibleLabel('ja')).toBe('Skattefradrag: Ja');
    expect(taxDeductibleLabel('nei')).toBe('Skattefradrag: Nei');
    expect(appliesToLabel('AS')).toBe('Gjelder AS');
    expect(appliesToLabel('ENK')).toBe('Gjelder ENK');
    expect(appPathLabel('/kontantstrom/')).toBe('Før under Betaling');
  });
});
