/**
 * Build-time index of every Myntos help article in `docs/agents/help/`.
 *
 * IMPORT ONLY FROM ASTRO FRONTMATTER, STATIC API ROUTES OR TESTS.
 * Importing this file in a client `<script>` would pull all 260+ markdown
 * files (~1.7 MB) into the browser bundle. At build time, `BaseLayout.astro`
 * calls `helpArticlesForRoute(Astro.url.pathname)` to embed only the few
 * metadata entries relevant to the current page (~500 bytes), and
 * `/llms/help/index.json` ships the full lightweight metadata index for
 * `/kontohjelp/`.
 */

import {
  HELP_AREA_LABELS,
  normalizeRoutePath,
  parseHelpFrontmatter,
  type HelpArticleMeta,
} from './kontohjelp';

const rawArticles = import.meta.glob<string>('../../../docs/agents/help/*/*.md', {
  query: '?raw',
  import: 'default',
  eager: true,
});

export const ALL_HELP_ARTICLES: readonly HelpArticleMeta[] = Object.entries(rawArticles)
  .map(([filePath, content]) => {
    const parts = filePath.split('/').slice(-2);
    const area = parts[0] ?? 'overview';
    const stem = (parts[1] ?? '').replace(/\.md$/, '');
    const slug = `${area}/${stem}`;
    const parsed = parseHelpFrontmatter(content);
    return {
      slug,
      area,
      areaLabel: HELP_AREA_LABELS[area] ?? area,
      title: parsed.title || stem,
      description: parsed.description,
      pages: parsed.pages.map(normalizeRoutePath),
      url: `/llms/help/${slug}.md`,
    };
  })
  .sort((a, b) => a.area.localeCompare(b.area) || a.title.localeCompare(b.title, 'en'));

/** Primary help area for routes whose articles span multiple areas (so niche areas like agriculture rank after core workflows). */
const PRIMARY_AREA_FOR_ROUTE: Readonly<Record<string, string>> = {
  '/kontantstrom/': 'payments',
  '/faktura/': 'invoices',
  '/tilbud/': 'invoices',
  '/timer/': 'invoices',
  '/produkter/': 'invoices',
  '/leverandorfaktura/': 'invoices',
  '/innkommende/': 'payments',
  '/bilag/': 'vouchers',
  '/manuelt-bilag/': 'vouchers',
  '/bank/': 'bank',
  '/mva/': 'vat',
  '/mva-registrering/': 'vat',
  '/mva-justeringer/': 'vat',
  '/lonn/': 'payroll',
  '/amelding/': 'payroll',
  '/reise/': 'travel',
  '/aksjonaer/': 'shareholders',
  '/aarsregnskap/': 'annual-accounts',
  '/skattemelding/': 'tax-return',
  '/arsavslutning/': 'opening-balance-and-year-end',
  '/inngaende-balanse/': 'opening-balance-and-year-end',
  '/periodisering/': 'opening-balance-and-year-end',
  '/anlegg/': 'opening-balance-and-year-end',
  '/avstemming/': 'opening-balance-and-year-end',
  '/perioder/': 'opening-balance-and-year-end',
  '/regnskap/': 'reports',
  '/budsjett/': 'reports',
  '/likviditet/': 'reports',
  '/analyse/': 'analysis',
  '/ki/': 'ai',
  '/godkjenning/': 'ai',
  '/kontoplan/': 'chart-of-accounts',
  '/avdelinger/': 'departments',
  '/parter/': 'customers-and-suppliers',
  '/saft/': 'saf-t',
  '/tidligere-program/': 'getting-started',
  '/organisasjon/': 'company-and-access',
  '/konto/': 'your-account',
  '/frister/': 'overview',
  '/meldinger/': 'overview',
  '/oppgjor/': 'payments',
  '/buskap/': 'farming',
  '/private-uttak/': 'farming',
};

function sortForRoute(articles: readonly HelpArticleMeta[], normRoute: string): HelpArticleMeta[] {
  const primaryArea = PRIMARY_AREA_FOR_ROUTE[normRoute];
  if (primaryArea === undefined) return [...articles];
  return [...articles].sort((a, b) => {
    const rank = (art: HelpArticleMeta): number => {
      if (art.area === primaryArea) return 0;
      if (art.area === 'farming') return 2;
      return 1;
    };
    return rank(a) - rank(b) || a.area.localeCompare(b.area) || a.title.localeCompare(b.title, 'en');
  });
}

/** Every help article whose `pages:` frontmatter names `routePath`. */
export function helpArticlesForRoute(routePath: string): HelpArticleMeta[] {
  const norm = normalizeRoutePath(routePath);
  const direct = ALL_HELP_ARTICLES.filter((article) => article.pages.includes(norm));
  if (direct.length > 0) return sortForRoute(direct, norm);
  // Sub-pages (e.g. /kom-i-gang/fiken/) fall back to their parent section if any.
  const segments = norm.split('/').filter(Boolean);
  while (segments.length > 0) {
    segments.pop();
    const candidate = segments.length === 0 ? '/' : `/${segments.join('/')}/`;
    const parentMatches = ALL_HELP_ARTICLES.filter((article) => article.pages.includes(candidate));
    if (parentMatches.length > 0) return sortForRoute(parentMatches, candidate);
  }
  return [];
}
