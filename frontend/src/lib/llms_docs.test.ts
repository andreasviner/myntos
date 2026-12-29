import { describe, expect, it } from 'vitest';

import {
  ALL_AGENT_SKILLS,
  HELP_AREA_SUMMARIES,
  LLMS_DOC_STATS,
  LLMS_DOCS_VERIFIED,
  parseSkillFrontmatter,
} from './llms_docs';

describe('llms_docs build-time index', () => {
  it('parses single-line YAML frontmatter from SKILL.md files', () => {
    const sample = [
      '---',
      'name: myntos-faktura',
      'description: Draft, check and issue sales invoices.',
      '---',
      '',
      '# Faktura',
    ].join('\n');
    expect(parseSkillFrontmatter(sample)).toEqual({
      name: 'myntos-faktura',
      description: 'Draft, check and issue sales invoices.',
    });
    expect(parseSkillFrontmatter('---\nname: eof-skill\ndescription: Ends right at delimiter\n---')).toEqual({
      name: 'eof-skill',
      description: 'Ends right at delimiter',
    });
    expect(parseSkillFrontmatter('# No frontmatter')).toEqual({ name: '', description: '' });
  });

  it('indexes all agent skills and help areas with truthful live counts', () => {
    expect(LLMS_DOCS_VERIFIED).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(LLMS_DOC_STATS.helpArticleCount).toBeGreaterThanOrEqual(300);
    expect(LLMS_DOC_STATS.helpAreaCount).toBeGreaterThanOrEqual(20);
    expect(LLMS_DOC_STATS.skillCount).toBeGreaterThanOrEqual(60);

    const areaTotal = HELP_AREA_SUMMARIES.reduce((sum, area) => sum + area.count, 0);
    expect(areaTotal).toBe(LLMS_DOC_STATS.helpArticleCount);

    for (const area of HELP_AREA_SUMMARIES) {
      expect(area.label.length).toBeGreaterThan(0);
      expect(area.count).toBeGreaterThan(0);
      expect(area.sampleUrl).toMatch(/^\/llms\/help\/[a-z0-9-]+\/[a-z0-9-]+\.md$/);
    }

    for (const skill of ALL_AGENT_SKILLS) {
      expect(skill.slug).toMatch(/^myntos-[a-z0-9-]+$/);
      expect(skill.description.length).toBeGreaterThan(20);
      expect(skill.url).toBe(`/llms/skills/${skill.slug}.md`);
    }
  });
});

