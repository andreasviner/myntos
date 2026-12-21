/**
 * Guardrails for the public GEO/SEO data modules (free accounting overview,
 * legal-form landing pages, competitor comparisons, and accounting glossary).
 *
 * Enforces Myntos text conventions (never "åpen kildekode" / "open source",
 * never stressed "én"/"Én", never the em dash U+2014) and SEO length budgets before a full Astro build.
 */

import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import {
  gratisAlternativer,
  kilder as gratisKilder,
  sjekkpunkter,
  sporsmal as gratisSporsmal,
} from '../data/gratisRegnskap';
import { ordbokBegreper, ordbokKategorier, ordbokMetaBeskrivelse, ordbokRelaterte } from '../data/ordbok';
import { ordbokUtdypning } from '../data/ordbok_utdypning';
import { myntosFelles, sammenligninger } from '../data/sammenligning';
import { selskapsformer } from '../data/selskapsformer';

const BANNED_SOURCE_TERMS = /\b(?:åpen kildekode|open[\s-]source)\b/i;
const STRESSED_EN = /(?:^|[\s(«"])[Éé]n(?=$|[\s.,;:!?)"»])/;
const EM_DASH = /\u2014/;

function collectStrings(value: unknown): string[] {
  if (typeof value === 'string') return [value];
  if (Array.isArray(value)) return value.flatMap(collectStrings);
  if (value !== null && typeof value === 'object') {
    return Object.values(value).flatMap(collectStrings);
  }
  return [];
}

describe('public GEO/SEO content modules', () => {
  it('follows Myntos wording rules across all GEO data modules', () => {
    const allStrings = collectStrings([
      gratisAlternativer,
      sjekkpunkter,
      gratisSporsmal,
      gratisKilder,
      selskapsformer,
      myntosFelles,
      sammenligninger,
      ordbokKategorier,
      ordbokBegreper,
      ordbokUtdypning,
    ]);
    expect(allStrings.length).toBeGreaterThan(100);
    expect(allStrings.filter((s) => BANNED_SOURCE_TERMS.test(s))).toEqual([]);
    expect(allStrings.filter((s) => STRESSED_EN.test(s))).toEqual([]);
    expect(allStrings.filter((s) => EM_DASH.test(s))).toEqual([]);
  });

  it('keeps comparison and legal-form titles and descriptions within SEO budgets', () => {
    for (const s of sammenligninger) {
      expect(`${s.tittel} | Myntos`.length).toBeLessThanOrEqual(70);
      expect(s.beskrivelse.length).toBeLessThanOrEqual(170);
      expect(s.kilder.length).toBeGreaterThan(0);
    }
    for (const f of selskapsformer) {
      expect(`${f.tittel} | Myntos`.length).toBeLessThanOrEqual(70);
      expect(f.beskrivelse.length).toBeLessThanOrEqual(170);
      expect(f.sporsmal.length).toBeGreaterThanOrEqual(3);
    }
  });

  it('produces unique slugs, titles and descriptions within SEO budgets for every glossary term', () => {
    expect(ordbokBegreper.length).toBeGreaterThanOrEqual(40);
    const slugs = new Set<string>();
    const descriptions = new Set<string>();
    for (const b of ordbokBegreper) {
      expect(slugs.has(b.slug)).toBe(false);
      slugs.add(b.slug);

      const extra = ordbokUtdypning[b.slug];
      expect(extra, `missing ordbokUtdypning for ${b.slug}`).toBeDefined();
      expect(extra.regler.length).toBeGreaterThan(40);
      expect(extra.tips.length).toBeGreaterThan(40);
      expect(extra.iMyntos.length).toBeGreaterThan(40);

      const title = `${b.begrep} – ordbok | Myntos`;
      expect(title.length).toBeLessThanOrEqual(70);

      const desc = ordbokMetaBeskrivelse(b);
      expect(desc.length).toBeLessThanOrEqual(170);
      expect(desc.endsWith('…')).toBe(false);
      expect(descriptions.has(desc)).toBe(false);
      descriptions.add(desc);
    }
  });

  it('distributes sibling glossary links evenly so no term is isolated', () => {
    const inboundCount = new Map<string, number>();
    for (const b of ordbokBegreper) inboundCount.set(b.slug, 0);
    for (const b of ordbokBegreper) {
      const related = ordbokRelaterte(b, 6);
      expect(related.length).toBeGreaterThanOrEqual(4);
      expect(related.some((other) => other.slug === b.slug)).toBe(false);
      for (const other of related) {
        inboundCount.set(other.slug, (inboundCount.get(other.slug) ?? 0) + 1);
      }
    }
    for (const [slug, count] of inboundCount) {
      expect(count, `glossary term ${slug} has too few sibling inbound links`).toBeGreaterThanOrEqual(4);
    }
  });

  it('keeps ordbok.ts glossary slugs in sync with backend catalogue.py GLOSSARY_TERMS', () => {
    const here = dirname(fileURLToPath(import.meta.url));
    const cataloguePath = resolve(here, '../../../backend/src/myntos/domain/kontohjelp/catalogue.py');
    if (!existsSync(cataloguePath)) return;
    const src = readFileSync(cataloguePath, 'utf8');
    const start = src.indexOf('GLOSSARY_TERMS:');
    const end = src.indexOf('GLOSSARY_BY_ID:');
    expect(start).toBeGreaterThan(-1);
    expect(end).toBeGreaterThan(start);
    const backendIds = [...src.slice(start, end).matchAll(/id="([^"]+)"/g)].map((m) => m[1]);
    expect(ordbokBegreper.map((b) => b.slug)).toEqual(backendIds);
  });
});
