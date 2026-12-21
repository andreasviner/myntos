/** Shared TypeScript interfaces for Kontohjelp, route help, and help articles. */

export interface HelpArticleMeta {
  slug: string;
  area: string;
  areaLabel: string;
  title: string;
  description: string;
  pages: string[];
  url: string;
}

export interface ParsedHelpArticle {
  title: string;
  description: string;
  pages: string[];
  skill: string | null;
  body: string;
}

export interface RouteHelpFallback {
  route: string;
  pageTitle: string;
  summary: string;
  suggestedQueries: string[];
}

export interface HelpArticleButtonItem {
  url: string;
  title: string;
}
