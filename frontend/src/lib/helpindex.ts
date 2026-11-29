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

/** Every help article whose `pages:` frontmatter names `routePath`. */
export function helpArticlesForRoute(routePath: string): HelpArticleMeta[] {
  const norm = normalizeRoutePath(routePath);
  const direct = ALL_HELP_ARTICLES.filter((article) => article.pages.includes(norm));
  if (direct.length > 0) return direct;
  // Sub-pages (e.g. /kom-i-gang/fiken/) fall back to their parent section if any.
  const segments = norm.split('/').filter(Boolean);
  while (segments.length > 0) {
    segments.pop();
    const candidate = segments.length === 0 ? '/' : `/${segments.join('/')}/`;
    const parentMatches = ALL_HELP_ARTICLES.filter((article) => article.pages.includes(candidate));
    if (parentMatches.length > 0) return parentMatches;
  }
  return [];
}
