/**
 * Thin barrel re-exporting client-side Kontohjelp helpers, route-to-help
 * fallback metadata, bilingual search, keyboard shortcut guard, and safe DOM
 * markdown rendering.
 *
 * Kept lightweight so BaseLayout can import it on every page without pulling
 * the 260+ raw markdown help articles into every bundle. Build-time article
 * indexing lives in `lib/helpindex.ts` (server/frontmatter only), and full
 * article bodies are fetched on demand from the same-origin prerendered
 * `/llms/help/<area>/<topic>.md` files when a user clicks an article.
 */

export {
  formatArticleSummary,
  mergeDrawerHelpArticles,
  renderMarkdownToFragment,
  safeMarkdownHref,
} from './kontohjelp/markdown';
export {
  KONTOHJELP_ACCOUNT_CLASSES,
  KONTOHJELP_QUICK_PROMPTS,
  OFFLINE_GLOSSARY,
  OFFLINE_SCENARIOS,
} from './kontohjelp/offline_data';
export {
  APP_PATH_LABELS,
  HELP_AREA_LABELS,
  ROUTE_HELP_FALLBACK,
  appPathLabel,
  appliesToLabel,
  fallbackRouteHelp,
  normalizeRoutePath,
  shouldHandleHelpShortcut,
  taxDeductibleLabel,
} from './kontohjelp/route_help';
export {
  normalizeNorwegianSearch,
  parseHelpFrontmatter,
  searchHelpArticles,
  searchOfflineScenarios,
} from './kontohjelp/search';
export type {
  HelpArticleButtonItem,
  HelpArticleMeta,
  ParsedHelpArticle,
  RouteHelpFallback,
} from './kontohjelp/types';
