/**
 * The sitemap once listed every application page by default, because the list
 * that kept them out was written before most of them existed. These hold the
 * list in lib/indexing.ts to what the pages actually do.
 */

import { describe, expect, it } from 'vitest';

import { isIndexable, PUBLIC_PAGES } from './indexing';
import { GETTING_STARTED_FEATURED, NAV_FEATURES } from './layout_nav';

/**
 * Every page's source, read the way Vite reads it for the build. `?raw` hands
 * over the text without compiling the `.astro`, which is all a grep needs.
 */
const sources = import.meta.glob<string>('../pages/**/*.astro', {
  query: '?raw',
  import: 'default',
  eager: true,
});

const publicHomeSources = import.meta.glob<string>(
  [
    '../components/home/*.astro',
    '../components/HomeAiAgentsSection.astro',
    '../components/HomeSiblingSection.astro',
    '../components/SiteFooter.astro',
  ],
  {
    query: '?raw',
    import: 'default',
    eager: true,
  },
);

/** `../pages/kom-i-gang/index.astro` → `/kom-i-gang/`, `../pages/mva.astro` → `/mva/`. */
function pathOf(file: string): string {
  const route = file.replace('../pages/', '').replace(/\.astro$/, '').replace(/(^|\/)index$/, '');
  return route === '' ? '/' : `/${route}/`;
}

const pages = Object.entries(sources).map(([file, source]) => ({ path: pathOf(file), source }));

describe('isIndexable', () => {
  it('never indexes a page that sends a signed-out visitor to the login', () => {
    const redirecting = pages.filter((page) => page.source.includes('redirectToLogin'));
    // If this ever finds nothing, the grep is broken, not the site.
    expect(redirecting.length).toBeGreaterThan(10);
    expect(redirecting.filter((page) => isIndexable(page.path)).map((page) => page.path)).toEqual([]);
  });

  it('lists only pages that exist', () => {
    const onDisk = new Set(pages.map((page) => page.path));
    expect(PUBLIC_PAGES.filter((path) => !onDisk.has(path))).toEqual([]);
  });

  it('keeps out the pages a mailed link lands on', () => {
    for (const path of [
      '/bekreft-epost/',
      '/frigjor-epost/',
      '/nytt-passord/',
      '/invitasjon/',
      '/fullfor-registrering/',
    ]) {
      expect(isIndexable(path)).toBe(false);
    }
  });

  it('indexes every moving guide, with or without the trailing slash', () => {
    expect(isIndexable('/kom-i-gang/fiken/')).toBe(true);
    expect(isIndexable('/kom-i-gang/fiken')).toBe(true);
    expect(isIndexable('/')).toBe(true);
  });

  it('indexes every comparison with another program', () => {
    expect(isIndexable('/sammenlign/')).toBe(true);
    expect(isIndexable('/sammenlign/tripletex/')).toBe(true);
    expect(isIndexable('/sammenlign/conta/')).toBe(true);
    expect(isIndexable('/sammenlign/poweroffice-go/')).toBe(true);
    expect(isIndexable('/sammenlign/visma-eaccounting/')).toBe(true);
    expect(isIndexable('/sammenlign/gratisregnskap/')).toBe(true);
    expect(isIndexable('/sammenlign/easypeasy/')).toBe(true);
    expect(isIndexable('/sammenlign/regnio/')).toBe(true);
    expect(isIndexable('/sammenlign/reai/')).toBe(true);
  });

  it('indexes the free accounting guide, legal-form landing pages and glossary', () => {
    expect(isIndexable('/gratis-regnskapsprogram/')).toBe(true);
    expect(isIndexable('/regnskapsprogram/')).toBe(true);
    expect(isIndexable('/regnskapsprogram/as/')).toBe(true);
    expect(isIndexable('/regnskapsprogram/enk/')).toBe(true);
    expect(isIndexable('/regnskapsprogram/holding/')).toBe(true);
    expect(isIndexable('/regnskapsprogram/forening/')).toBe(true);
    expect(isIndexable('/regnskapsprogram/landbruk/')).toBe(true);
    expect(isIndexable('/ordbok/')).toBe(true);
    expect(isIndexable('/ordbok/mva-melding/')).toBe(true);
    expect(isIndexable('/databehandleravtale/')).toBe(true);
    expect(isIndexable('/kid-og-ocr/')).toBe(true);
    expect(isIndexable('/llms/')).toBe(true);
  });

  it('keeps every internal link on the signed-out home page accessible without login', () => {
    const internalHrefs: { source: string; href: string }[] = [];

    for (const [file, source] of Object.entries(publicHomeSources)) {
      // Ignore the signed-in-only slim footer links when checking signed-out access.
      const cleaned = source.replace(
        /<span class="footer-auth-link" data-auth-only="inn">[\s\S]*?<\/span>/g,
        '',
      );
      for (const match of cleaned.matchAll(/(?:href=["']|href:\s*["'])(\/[^"']*)["']/g)) {
        internalHrefs.push({ source: file, href: match[1]! });
      }
    }
    for (const item of [...NAV_FEATURES, ...GETTING_STARTED_FEATURED]) {
      internalHrefs.push({ source: 'layout_nav.ts', href: item.href });
    }

    const nonPublic = internalHrefs.filter(({ href }) => {
      const pathOnly = href.split('#')[0]!.split('?')[0]!;
      return pathOnly !== '' && !isIndexable(pathOnly);
    });
    expect(nonPublic).toEqual([]);
  });
});
