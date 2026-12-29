/**
 * Check what the build hands a search engine, after `pnpm build`.
 *
 *     pnpm build && pnpm check:seo
 *
 * Reads dist/client the way a crawler that does not run JavaScript reads it,
 * which is how most AI search crawlers read a page. Each rule below is here
 * because the site once broke it without anything else noticing:
 *
 * - The front page shipped the signed-in overview in the same HTML as the
 *   description of the product, hidden only by CSS. A crawler that reads the
 *   text saw two h1s («Myntos: …» and «Oversikt ubekreftet»), «Hei, der» and
 *   «Henter oversikten …» in the middle of the pitch, until 2026-10-22.
 * - The sitemap offered Google eighteen login redirects, because the list that
 *   kept application pages out was written before most of them existed
 *   (lib/indexing.ts has that story). Here the sitemap is held to the robots
 *   meta the pages actually carry.
 * - The front page's title was the bare name, so it described nothing.
 *
 * Rules for every indexable page (one without `noindex`): one non-empty title
 * and description, both unique across the site, one h1 outside a <template>,
 * a canonical that is the page's own https://myntos.no address, Open Graph
 * that agrees with it, parseable JSON-LD, a place in the sitemap, and internal
 * links (anchors included) that lead somewhere. A noindex page has no
 * canonical and is not in the sitemap. robots.txt refuses nothing.
 *
 * No dependencies: regular expressions over HTML Astro wrote itself, which is
 * regular enough. Exits 1 and lists every failure.
 */

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const SITE = 'https://myntos.no';
const DIST = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist', 'client');

/** Google cuts a title at roughly 60 characters and a description at roughly 160. */
const MAX_TITLE = 70;
const MAX_DESCRIPTION = 170;

/** Text the signed-in overview carries, which must never reach a crawler. */
const DASHBOARD_TEXT = [
  'Henter oversikten',
  'Siste bevegelser',
  'Ingen regnskap ennå',
  'Hei, der',
  'Hva kan jeg hjelpe med?',
];

const failures = [];
const fail = (where, message) => failures.push(`${where}: ${message}`);

if (!existsSync(DIST)) {
  console.error(`${DIST} does not exist. Run pnpm build first.`);
  process.exit(1);
}

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

/** dist/client/kom-i-gang/fiken/index.html → /kom-i-gang/fiken/ */
function urlPathOf(file) {
  const rel = relative(DIST, file).split(sep).join('/');
  if (rel === 'index.html') return '/';
  if (rel.endsWith('/index.html')) return `/${rel.slice(0, -'index.html'.length)}`;
  return `/${rel}`;
}

const HTML_ENTITIES = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&#x27;': "'",
};

const decode = (text) =>
  text.replace(/&(?:amp|lt|gt|quot|#39|#x27);/g, (entity) => HTML_ENTITIES[entity] ?? entity);

function attr(tag, name) {
  const match = tag.match(new RegExp(`\\s${name}=(?:"([^"]*)"|'([^']*)')`, 'i'));
  return match === null ? null : decode(match[1] ?? match[2] ?? '');
}

function metas(html, key, value) {
  return [...html.matchAll(/<meta\b[^>]*>/gi)].map((m) => m[0]).filter((tag) => attr(tag, key) === value);
}

function stripTagBlock(html, tagName) {
  const openNeedle = `<${tagName}`;
  const closeNeedle = `</${tagName}`;
  const allowNesting = tagName === 'template' || tagName === 'svg';
  const lower = html.toLowerCase();
  let cursor = 0;
  let rebuilt = '';

  while (cursor < html.length) {
    const start = lower.indexOf(openNeedle, cursor);
    if (start === -1) {
      rebuilt += html.slice(cursor);
      break;
    }
    const afterOpen = lower[start + openNeedle.length] ?? '';
    if (afterOpen !== '>' && !/\s/.test(afterOpen) && afterOpen !== '/') {
      rebuilt += html.slice(cursor, start + openNeedle.length);
      cursor = start + openNeedle.length;
      continue;
    }
    const openEnd = html.indexOf('>', start + openNeedle.length);
    if (openEnd === -1) {
      rebuilt += html.slice(cursor);
      break;
    }
    if (html[openEnd - 1] === '/') {
      rebuilt += html.slice(cursor, start);
      cursor = openEnd + 1;
      continue;
    }

    let depth = 1;
    let scanPos = openEnd + 1;
    let closeEnd = -1;
    while (scanPos < lower.length && depth > 0) {
      const nextClose = lower.indexOf(closeNeedle, scanPos);
      if (nextClose === -1) break;
      const nextOpen = allowNesting ? lower.indexOf(openNeedle, scanPos) : -1;

      if (nextOpen !== -1 && nextOpen < nextClose) {
        const afterNestedOpen = lower[nextOpen + openNeedle.length] ?? '';
        if (afterNestedOpen === '>' || /\s/.test(afterNestedOpen) || afterNestedOpen === '/') {
          const nestedOpenEnd = html.indexOf('>', nextOpen + openNeedle.length);
          if (nestedOpenEnd === -1) break;
          if (html[nestedOpenEnd - 1] !== '/') depth += 1;
          scanPos = nestedOpenEnd + 1;
          continue;
        }
        scanPos = nextOpen + openNeedle.length;
        continue;
      }

      const afterClose = lower[nextClose + closeNeedle.length] ?? '';
      if (afterClose === '>' || /\s/.test(afterClose) || afterClose === '/') {
        const endGt = html.indexOf('>', nextClose + closeNeedle.length);
        if (endGt === -1) break;
        depth -= 1;
        scanPos = endGt + 1;
        if (depth === 0) closeEnd = endGt;
        continue;
      }
      scanPos = nextClose + closeNeedle.length;
    }

    if (closeEnd === -1) {
      rebuilt += html.slice(cursor);
      break;
    }
    rebuilt += html.slice(cursor, start);
    cursor = closeEnd + 1;
  }

  return rebuilt;
}

/** The document as a crawler that ignores <template>, <script> and <style> sees it. */
function visibleMarkup(html) {
  let out = html;
  for (const tag of ['template', 'script', 'style']) {
    out = stripTagBlock(out, tag);
  }
  return out;
}

const files = walk(DIST);
const htmlFiles = files.filter((file) => file.endsWith('.html') && !/google[0-9a-f]+\.html$/.test(file));
const filePaths = new Set(files.map(urlPathOf));

/** Extract JSON-LD script payloads linearly without `<script>` regexes (avoids CodeQL `js/bad-tag-filter`). */
function extractJsonLdBlocks(html) {
  const blocks = [];
  const lower = html.toLowerCase();
  let cursor = 0;
  while (cursor < html.length) {
    const start = lower.indexOf('<script', cursor);
    if (start === -1) break;
    const afterOpen = lower[start + 7] ?? '';
    if (afterOpen !== '>' && !/\s/.test(afterOpen) && afterOpen !== '/') {
      cursor = start + 7;
      continue;
    }
    const openEnd = html.indexOf('>', start + 7);
    if (openEnd === -1) break;
    let closePos = openEnd + 1;
    let closeStart = -1;
    let closeEnd = -1;
    while (closePos < lower.length) {
      const idx = lower.indexOf('</script', closePos);
      if (idx === -1) break;
      const afterClose = lower[idx + 8] ?? '';
      if (afterClose === '>' || /\s/.test(afterClose) || afterClose === '/') {
        closeStart = idx;
        closeEnd = html.indexOf('>', idx + 8);
        break;
      }
      closePos = idx + 8;
    }
    if (closeStart === -1 || closeEnd === -1) break;
    const openTag = html.slice(start, openEnd + 1);
    if (/\btype=["']application\/ld\+json["']/i.test(openTag)) {
      blocks.push(html.slice(openEnd + 1, closeStart));
    }
    cursor = closeEnd + 1;
  }
  return blocks;
}

const pages = htmlFiles.map((file) => {
  const html = readFileSync(file, 'utf8');
  const path = urlPathOf(file);
  const visible = visibleMarkup(html);
  const withoutSvg = stripTagBlock(visible, 'svg');
  const robots = metas(visible, 'name', 'robots').map((tag) => attr(tag, 'content') ?? '');
  return {
    path,
    html,
    visible,
    indexable: !robots.some((content) => content.includes('noindex')),
    titles: [...withoutSvg.matchAll(/<title\b[^>]*>([\s\S]*?)<\/title>/gi)].map((m) =>
      decode(m[1]).trim(),
    ),
    descriptions: metas(visible, 'name', 'description').map((tag) => attr(tag, 'content') ?? ''),
    canonicals: [...visible.matchAll(/<link\b[^>]*\brel=["']canonical["'][^>]*>/gi)].map((m) =>
      attr(m[0], 'href'),
    ),
    ids: new Set([...visible.matchAll(/\sid=(?:"([^"]+)"|'([^']+)')/g)].map((m) => m[1] ?? m[2])),
  };
});
const byPath = new Map(pages.map((page) => [page.path, page]));

// --- The sitemap ------------------------------------------------------------

const sitemapUrls = new Set(
  files
    .filter((file) => /sitemap-\d+\.xml$/.test(file))
    .flatMap((file) => [...readFileSync(file, 'utf8').matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1])),
);
if (sitemapUrls.size === 0) fail('sitemap', 'no addresses in sitemap-*.xml');
for (const url of sitemapUrls) {
  if (!url.startsWith(`${SITE}/`)) {
    fail('sitemap', `${url} is not on ${SITE}`);
    continue;
  }
  const page = byPath.get(url.slice(SITE.length));
  if (page === undefined) fail('sitemap', `${url} is not in the build`);
  else if (!page.indexable) fail('sitemap', `${url} is noindex but listed`);
}

// --- Every page -------------------------------------------------------------

const seenTitles = new Map();
const seenDescriptions = new Map();

for (const page of pages) {
  const where = page.path;
  if (page.titles.length !== 1 || page.titles[0] === '') fail(where, `${page.titles.length} non-empty <title>, expected one`);
  if (page.descriptions.length !== 1 || page.descriptions[0] === '') {
    fail(where, `${page.descriptions.length} meta descriptions, expected one`);
  }

  if (!page.indexable) {
    if (page.canonicals.length > 0) fail(where, 'noindex page with a canonical');
    continue;
  }

  const title = page.titles[0] ?? '';
  const description = page.descriptions[0] ?? '';
  if (title.length > MAX_TITLE) fail(where, `title is ${title.length} characters (max ${MAX_TITLE}): «${title}»`);
  if (description.length > MAX_DESCRIPTION) {
    fail(where, `description is ${description.length} characters (max ${MAX_DESCRIPTION})`);
  }
  if (seenTitles.has(title)) fail(where, `same title as ${seenTitles.get(title)}: «${title}»`);
  seenTitles.set(title, where);
  if (seenDescriptions.has(description)) fail(where, `same description as ${seenDescriptions.get(description)}`);
  seenDescriptions.set(description, where);

  const expected = `${SITE}${page.path}`;
  if (page.canonicals.length !== 1 || page.canonicals[0] !== expected) {
    fail(where, `canonical is ${JSON.stringify(page.canonicals)}, expected ${expected}`);
  }
  const ogUrl = metas(page.visible, 'property', 'og:url').map((tag) => attr(tag, 'content'));
  if (ogUrl.length !== 1 || ogUrl[0] !== expected) fail(where, `og:url is ${JSON.stringify(ogUrl)}`);
  const ogTitle = metas(page.visible, 'property', 'og:title').map((tag) => attr(tag, 'content'));
  if (ogTitle.length !== 1 || ogTitle[0] !== title) fail(where, 'og:title is not the page title');

  if (!sitemapUrls.has(expected)) fail(where, 'indexable but missing from the sitemap');

  const visible = page.visible;
  const h1s = visible.match(/<h1\b/gi)?.length ?? 0;
  if (h1s !== 1) fail(where, `${h1s} <h1> outside <template>, expected one`);

  for (const payload of extractJsonLdBlocks(page.html)) {
    try {
      const data = JSON.parse(payload);
      if (!Array.isArray(data['@graph']) || data['@graph'].length === 0) {
        fail(where, 'JSON-LD without @graph');
        continue;
      }
      for (const node of data['@graph']) {
        const types = Array.isArray(node?.['@type']) ? node['@type'] : [node?.['@type']];
        if (!types.includes('Dataset')) continue;
        // Google Search Console flags Dataset nodes missing `license` (and
        // requires `name` + a 50–5000 char `description`).
        if (typeof node.name !== 'string' || node.name.trim() === '') {
          fail(where, 'Dataset JSON-LD missing name');
        }
        if (typeof node.description !== 'string' || node.description.trim().length < 50) {
          fail(where, 'Dataset JSON-LD description must be at least 50 characters');
        }
        const hasLicense =
          (typeof node.license === 'string' && /^https?:\/\//.test(node.license)) ||
          (typeof node.license === 'object' &&
            node.license !== null &&
            typeof node.license.url === 'string' &&
            /^https?:\/\//.test(node.license.url));
        if (!hasLicense) {
          fail(where, 'Dataset JSON-LD missing license URL');
        }
      }
    } catch (error) {
      fail(where, `JSON-LD does not parse: ${error.message}`);
    }
  }

  for (const match of visible.matchAll(/<a\b[^>]*\shref=(?:"([^"]+)"|'([^']+)')/g)) {
    const href = decode(match[1] ?? match[2] ?? '');
    if (href.startsWith('#')) {
      const fragment = href.slice(1);
      if (fragment && !page.ids.has(fragment)) {
        fail(where, `links to ${href}, but ${where} has no id="${fragment}"`);
      }
      continue;
    }
    if (!href.startsWith('/') || href.startsWith('//')) continue;
    const [pathAndQuery, fragment] = href.split('#');
    const path = pathAndQuery.split('?')[0];
    const target = byPath.get(path);
    if (target === undefined && !filePaths.has(path)) {
      fail(where, `links to ${href}, which does not exist`);
    } else if (target !== undefined && fragment && !target.ids.has(fragment)) {
      fail(where, `links to ${href}, but ${path} has no id="${fragment}"`);
    }
  }

  // Signed-in app menus live inside `<template data-auth-inn-template>` on
  // public pages so search crawlers never burn crawl budget on ~65 noindex
  // login-redirecting app routes from every page in the sitemap.
  const visibleHeader = visible.match(/<header\b[\s\S]*?<\/header>/i)?.[0] ?? '';
  for (const match of visibleHeader.matchAll(/<a\b[^>]*\shref=(?:"([^"]+)"|'([^']+)')/gi)) {
    const href = decode(match[1] ?? match[2] ?? '');
    if (!href.startsWith('/') || href.startsWith('//')) continue;
    const path = href.split('#')[0].split('?')[0];
    const target = byPath.get(path);
    if (target !== undefined && !target.indexable) {
      fail(where, `public <header> links to noindex app page ${href} outside <template>`);
    }
  }
}

// --- The front page ---------------------------------------------------------

const home = byPath.get('/');
if (home === undefined) {
  fail('/', 'no front page');
} else {
  const text = visibleMarkup(home.html).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
  for (const phrase of DASHBOARD_TEXT) {
    if (text.includes(phrase)) fail('/', `«${phrase}», from the signed-in overview, is in the HTML outside <template>`);
  }
  if (!/<section\b[^>]*id="dashboard"[^>]*><\/section>/.test(home.html)) {
    fail('/', '<section id="dashboard"> must ship empty');
  }
  // Google OAuth brand review compares the consent-screen app name ("Myntos")
  // against every `name` in the home page JSON-LD graph (see APP_NAME in
  // BaseLayout.astro). Fail if any nested node introduces another `name`.
  function collectJsonLdNames(node, out = []) {
    if (Array.isArray(node)) {
      for (const item of node) collectJsonLdNames(item, out);
    } else if (node && typeof node === 'object') {
      if (typeof node.name === 'string') out.push(node.name);
      for (const val of Object.values(node)) collectJsonLdNames(val, out);
    }
    return out;
  }
  for (const payload of extractJsonLdBlocks(home.html)) {
    try {
      const wrongNames = collectJsonLdNames(JSON.parse(payload)).filter((n) => n !== 'Myntos');
      if (wrongNames.length > 0) {
        fail('/', `JSON-LD carries non-"Myntos" name(s) that break OAuth brand review: ${JSON.stringify(wrongNames)}`);
      }
    } catch {
      // Parse errors are already reported in the loop above.
    }
  }
}

if (!byPath.get('/404.html')?.html.includes('noindex')) fail('/404.html', 'missing, or not noindex');

// --- robots.txt & llms documents --------------------------------------------

const robotsPath = join(DIST, 'robots.txt');
if (!existsSync(robotsPath)) {
  fail('robots.txt', 'missing from build output');
} else {
  const robots = readFileSync(robotsPath, 'utf8');
  if (!robots.includes(`Sitemap: ${SITE}/sitemap-index.xml`)) fail('robots.txt', 'does not name sitemap-index.xml');
  for (const line of robots.split('\n')) {
    if (/^\s*Disallow:\s*\S/i.test(line)) fail('robots.txt', `refuses something: «${line.trim()}» (see the comment in the file)`);
  }
  for (const agent of ['Googlebot', 'Bingbot', 'OAI-SearchBot', 'PerplexityBot', 'ClaudeBot', 'Claude-SearchBot']) {
    if (!new RegExp(`^User-agent:\\s*${agent}\\s*$`, 'mi').test(robots)) {
      fail('robots.txt', `does not explicitly allow ${agent}`);
    }
  }
}

for (const llmsFile of ['llms.txt', 'llms-full.txt']) {
  const fullPath = join(DIST, llmsFile);
  if (!existsSync(fullPath)) {
    fail(llmsFile, 'missing from build output');
  } else if (readFileSync(fullPath, 'utf8').trim().length < 500) {
    fail(llmsFile, 'unexpectedly short in build output');
  }
}

// --- Built CSS --------------------------------------------------------------

// Astro only rewrites `:global(...)` inside scoped `<style>` blocks; inside
// `<style is:global>` it passes through verbatim into `_astro/*.css`, where
// browsers drop the rule and LightningCSS emits a warning.
const cssFiles = files.filter((file) => {
  const rel = relative(DIST, file).split(sep).join('/');
  return rel.startsWith('_astro/') && rel.endsWith('.css');
});
if (cssFiles.length === 0) {
  fail('_astro', 'no built CSS bundles found in dist/client/_astro/');
}
for (const file of cssFiles) {
  const rel = relative(DIST, file).split(sep).join('/');
  if (readFileSync(file, 'utf8').includes(':global(')) {
    fail(rel, 'contains literal ":global(" selector (invalid inside <style is:global>)');
  }
}

// --- Result -----------------------------------------------------------------

const indexed = pages.filter((page) => page.indexable).length;
if (failures.length > 0) {
  console.error(`${failures.length} problems in what search engines are given:\n`);
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log(`SEO: ${indexed} indexable pages and ${pages.length - indexed} noindex, no problems.`);
