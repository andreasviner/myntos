/**
 * Build-time index of Myntos's public LLM documentation (`docs/agents/`).
 *
 * IMPORT ONLY FROM ASTRO FRONTMATTER, STATIC API ROUTES, OR TESTS.
 * Like `lib/helpindex.ts`, this reads raw markdown files from `docs/agents/`
 * at build time so `/llms/` and `/llms-full.txt` always publish exact live
 * counts of help articles, topic areas, and API skills without duplicating
 * numbers that drift out of sync.
 */

import { ALL_HELP_ARTICLES } from './helpindex';
import { HELP_AREA_LABELS } from './kontohjelp';

/** ISO date when `/llms/` documentation overview copy was last verified. */
export const LLMS_DOCS_VERIFIED = '2026-12-21';

export interface AgentSkillMeta {
  slug: string;
  name: string;
  description: string;
  url: string;
}

export interface HelpAreaSummary {
  area: string;
  label: string;
  count: number;
  sampleTitle: string;
  sampleUrl: string;
}

export interface LlmsDocStats {
  helpArticleCount: number;
  helpAreaCount: number;
  skillCount: number;
}

/**
 * Extracts single-line YAML frontmatter fields (`name`, `description`) from a
 * `SKILL.md` file without pulling a full YAML parser into the frontend build.
 */
export function parseSkillFrontmatter(markdown: string): { name: string; description: string } {
  const normalized = markdown.replace(/\r\n/g, '\n');
  if (!normalized.startsWith('---\n')) {
    return { name: '', description: '' };
  }
  const rest = normalized.slice(4);
  const closeMatch = /\n---[ \t]*(?:\n|$)/.exec(rest);
  if (closeMatch === null) {
    return { name: '', description: '' };
  }
  const header = rest.slice(0, closeMatch.index);
  let name = '';
  let description = '';
  for (const line of header.split('\n')) {
    const colon = line.indexOf(':');
    if (colon === -1) continue;
    const key = line.slice(0, colon).trim();
    const value = line
      .slice(colon + 1)
      .trim()
      .replace(/^["']|["']$/g, '');
    if (key === 'name') name = value;
    else if (key === 'description') description = value;
  }
  return { name, description };
}

const rawSkills = import.meta.glob<string>('../../../docs/agents/skills/*/SKILL.md', {
  query: '?raw',
  import: 'default',
  eager: true,
});

export const ALL_AGENT_SKILLS: readonly AgentSkillMeta[] = Object.entries(rawSkills)
  .map(([filePath, content]) => {
    const slug = filePath.split('/').at(-2) ?? '';
    const parsed = parseSkillFrontmatter(content);
    return {
      slug,
      name: parsed.name || slug,
      description: parsed.description,
      url: `/llms/skills/${slug}.md`,
    };
  })
  .filter((skill) => skill.slug.length > 0)
  .sort((a, b) => a.slug.localeCompare(b.slug, 'en'));

const areaOrder = Object.keys(HELP_AREA_LABELS);
const areaMap = new Map<string, { label: string; count: number; sampleTitle: string; sampleUrl: string }>();

for (const article of ALL_HELP_ARTICLES) {
  const existing = areaMap.get(article.area);
  if (existing !== undefined) {
    existing.count += 1;
  } else {
    areaMap.set(article.area, {
      label: article.areaLabel,
      count: 1,
      sampleTitle: article.title,
      sampleUrl: article.url,
    });
  }
}

export const HELP_AREA_SUMMARIES: readonly HelpAreaSummary[] = [...areaMap.entries()]
  .map(([area, entry]) => ({
    area,
    label: entry.label,
    count: entry.count,
    sampleTitle: entry.sampleTitle,
    sampleUrl: entry.sampleUrl,
  }))
  .sort((a, b) => {
    const ia = areaOrder.indexOf(a.area);
    const ib = areaOrder.indexOf(b.area);
    const rankA = ia === -1 ? 999 : ia;
    const rankB = ib === -1 ? 999 : ib;
    return rankA - rankB || a.label.localeCompare(b.label, 'nb');
  });

export const LLMS_DOC_STATS: LlmsDocStats = {
  helpArticleCount: ALL_HELP_ARTICLES.length,
  helpAreaCount: HELP_AREA_SUMMARIES.length,
  skillCount: ALL_AGENT_SKILLS.length,
};

