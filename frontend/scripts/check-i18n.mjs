/**
 * Audit and extract English UI translation coverage across the built frontend
 * and dynamic `<script>` / `src/lib/*.ts` DOM sinks.
 *
 * Usage:
 *   node scripts/check-i18n.mjs
 *   node scripts/check-i18n.mjs --extract /tmp/out
 *   node scripts/check-i18n.mjs --strict
 *
 * 1. Built HTML scan: reads `dist/client/**\/*.html` (produced by `pnpm build`)
 *    using the exact same normalization, skip-tag, and attribute rules as
 *    `src/lib/i18n.ts`, checking every visible static text node, `<title>`,
 *    `<template>`, and UI attribute against `common.ts` + the route's
 *    `pages/*.ts` bundle.
 * 2. Script DOM sink scan: parses `<script>` blocks in `src/pages/**\/*.astro`,
 *    `src/components/**\/*.astro`, `src/layouts/**\/*.astro`, and direct DOM
 *    sinks in `src/lib/**\/*.ts` with TypeScript's AST, verifying that user-
 *    visible string literals and Norwegian template literals assigned to DOM
 *    sinks (including via local helpers) are either wrapped in `t(nb, en)` /
 *    `isEnglish()` or covered by the target bundle.
 */

import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { scanAllScripts } from './check-i18n-ast.mjs';
import { BUNDLE_NAMES, bundleForPath } from './check-i18n-routes.mjs';
import { normalizeTextKey } from './check-i18n-neutral.mjs';
import {
  extractStringsFromHtml,
  findUntranslatedDataAttrPrompts,
} from './check-i18n-html.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist', 'client');
const TYPES_FILE = resolve(ROOT, 'src', 'lib', 'i18n', 'types.ts');
const transpileCache = new Map();

/** Loaded at startup from `src/lib/i18n/audit.ts` for exact runtime parity. */
let looksLikeUntranslatedNorwegian = () => false;

function lookupExact(dict, key) {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

function lookupExactWithAffixes(dict, key) {
  const direct = lookupExact(dict, key);
  if (direct !== undefined) return direct;

  const lastChar = key[key.length - 1];
  if (key.length > 1 && lastChar !== undefined) {
    let stem = '';
    let suffix = '';
    if (lastChar === ':' || lastChar === '!' || lastChar === '?') {
      stem = key.slice(0, -1).trim();
      suffix = lastChar;
    } else if (lastChar === '…' || lastChar === '→' || lastChar === '↗') {
      stem = key.slice(0, -1).trimEnd();
      suffix = key.slice(stem.length);
    }
    if (stem !== '') {
      const stemHit = lookupExact(dict, stem);
      if (stemHit !== undefined) return `${stemHit}${suffix}`;
    }
  }

  if (key.startsWith('←') && key.length > 1) {
    const rest = key.slice(1).trimStart();
    if (rest !== '') {
      const prefix = key.slice(0, key.length - rest.length);
      const restHit = lookupExact(dict, rest);
      if (restHit !== undefined) return `${prefix}${restHit}`;
    }
  }

  return undefined;
}

function translateText(raw, bundle) {
  const key = normalizeTextKey(raw);
  if (key === '') return raw;
  const exactHit = lookupExactWithAffixes(bundle.exact, key);
  if (exactHit !== undefined) return exactHit;

  if (bundle.patterns) {
    for (const rule of bundle.patterns) {
      if (rule.pattern.global || rule.pattern.sticky) rule.pattern.lastIndex = 0;
      if (rule.pattern.test(key)) {
        if (rule.pattern.global || rule.pattern.sticky) rule.pattern.lastIndex = 0;
        const replaced =
          typeof rule.replace === 'function'
            ? key.replace(rule.pattern, rule.replace)
            : key.replace(rule.pattern, rule.replace);
        if (replaced !== key && !looksLikeUntranslatedNorwegian(replaced)) return replaced;
      }
    }
  }
  return raw;
}

function isCovered(raw, bundle) {
  const key = normalizeTextKey(raw);
  if (key === '') return true;
  if (lookupExactWithAffixes(bundle.exact, key) !== undefined) return true;
  return translateText(raw, bundle) !== raw;
}

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

function urlPathOf(file) {
  const rel = relative(DIST, file).split(sep).join('/');
  if (rel === 'index.html') return '/';
  if (rel.endsWith('/index.html')) return `/${rel.slice(0, -'index.html'.length)}`;
  return `/${rel}`;
}

async function transpileToDataUrl(fullPath) {
  const absPath = resolve(fullPath);
  if (transpileCache.has(absPath)) return transpileCache.get(absPath);

  const pending = (async () => {
    let src = readFileSync(absPath, 'utf8');
    // Resolve relative local module imports (e.g. `./public_core`) so composite
    // bundles work inside standalone data: URL imports without external bundlers.
    const dir = dirname(absPath);
    const importMatches = [...src.matchAll(/from\s+['"](\.[^'"]+)['"]/g)];
    for (const m of importMatches) {
      const spec = m[1];
      let candidate = resolve(dir, spec.endsWith('.ts') ? spec : `${spec}.ts`);
      if (!existsSync(candidate)) {
        const idx = resolve(dir, spec, 'index.ts');
        if (existsSync(idx)) candidate = idx;
      }
      if (candidate === TYPES_FILE) continue;
      if (existsSync(candidate)) {
        const subUrl = await transpileToDataUrl(candidate);
        src = src.replace(m[0], () => `from '${subUrl}'`);
      }
    }
    const transpiled = ts.transpileModule(src, {
      compilerOptions: {
        module: ts.ModuleKind.ESNext,
        target: ts.ScriptTarget.ES2022,
      },
    });
    return `data:text/javascript;base64,${Buffer.from(transpiled.outputText, 'utf8').toString('base64')}`;
  })();
  transpileCache.set(absPath, pending);
  return pending;
}

async function loadBundle(relPath) {
  const full = join(ROOT, 'src', 'lib', 'i18n', 'en', relPath);
  const url = await transpileToDataUrl(full);
  const mod = await import(url);
  return mod.default ?? mod.EN_COMMON;
}

async function main() {
  if (!existsSync(DIST)) {
    console.error(`Missing ${DIST}. Run \`pnpm build\` first.`);
    process.exit(1);
  }

  const args = process.argv.slice(2);
  const extractIdx = args.indexOf('--extract');
  const extractDir = extractIdx >= 0 ? args[extractIdx + 1] : null;
  if (extractIdx >= 0 && (!extractDir || extractDir.startsWith('-'))) {
    console.error('Usage: node scripts/check-i18n.mjs --extract <output-dir>');
    process.exit(1);
  }
  const strict = args.includes('--strict');

  const auditUrl = await transpileToDataUrl(join(ROOT, 'src', 'lib', 'i18n', 'audit.ts'));
  const auditMod = await import(auditUrl);
  looksLikeUntranslatedNorwegian = auditMod.looksLikeUntranslatedNorwegian;

  const common = await loadBundle('common.ts');
  const bundleNames = BUNDLE_NAMES;
  const bundles = {};
  for (const name of bundleNames) {
    const pageBundle = await loadBundle(`pages/${name}.ts`);
    bundles[name] = {
      exact: { ...common.exact, ...pageBundle.exact },
      patterns: [...(pageBundle.patterns ?? []), ...(common.patterns ?? [])],
    };
  }

  const htmlFiles = walk(DIST).filter((f) => f.endsWith('.html'));
  const unmappedRoutes = [];
  const dataAttrPromptViolations = [];
  /** @type {Record<string, Map<string, Set<string>>>} */
  const bundleStrings = Object.fromEntries(bundleNames.map((n) => [n, new Map()]));
  const stringBundles = new Map(); // str -> Set<bundleName>

  for (const file of htmlFiles) {
    const urlPath = urlPathOf(file);
    const bName = bundleForPath(urlPath);
    if (bName === null) continue; // /about/
    if (bName === 'UNMAPPED') {
      unmappedRoutes.push(urlPath);
      continue;
    }
    const html = readFileSync(file, 'utf8');
    for (const v of findUntranslatedDataAttrPrompts(html)) {
      dataAttrPromptViolations.push({ page: urlPath, ...v });
    }
    const extracted = extractStringsFromHtml(html);
    const map = bundleStrings[bName];
    for (const s of extracted) {
      if (!map.has(s)) map.set(s, new Set());
      map.get(s).add(urlPath);
      if (!stringBundles.has(s)) stringBundles.set(s, new Set());
      stringBundles.get(s).add(bName);
    }
  }

  if (unmappedRoutes.length > 0) {
    console.error(
      'Unmapped routes (add to src/lib/i18n/en/routes.ts and scripts/check-i18n-routes.mjs):',
      unmappedRoutes,
    );
    process.exit(1);
  }

  let totalUnique = 0;
  let totalTranslated = 0;
  const missingCommon = [];
  const missingByBundle = Object.fromEntries(bundleNames.map((n) => [n, {}]));

  // Check shared strings (in 2+ bundles) first
  for (const [s, bSet] of stringBundles.entries()) {
    if (bSet.size >= 2) {
      const translated = isCovered(s, common);
      if (!translated) {
        // Also check if all containing bundles cover it
        const coveredEverywhere = [...bSet].every((bn) => isCovered(s, bundles[bn]));
        if (!coveredEverywhere) missingCommon.push(s);
      }
    }
  }

  console.log('\nMyntos English i18n Coverage Audit (built HTML):');
  console.log('------------------------------------------------');
  for (const bName of bundleNames) {
    const map = bundleStrings[bName];
    const b = bundles[bName];
    let covered = 0;
    const missing = {};
    for (const [s, pages] of map.entries()) {
      const hit = isCovered(s, b);
      if (hit) {
        covered += 1;
      } else {
        const firstPage = [...pages].sort()[0];
        if (!missing[firstPage]) missing[firstPage] = [];
        missing[firstPage].push(s);
      }
    }
    const total = map.size;
    totalUnique += total;
    totalTranslated += covered;
    const rawPct = total === 0 ? 100 : (covered / total) * 100;
    const pct = covered < total && rawPct >= 99.95 ? 99.9 : rawPct;
    console.log(
      `  ${bName.padEnd(17)} ${String(covered).padStart(4)} / ${String(total).padStart(4)} (${pct.toFixed(1).padStart(5)}%)  missing: ${total - covered}`,
    );
    missingByBundle[bName] = missing;
  }

  const rawOverallPct = totalUnique === 0 ? 100 : (totalTranslated / totalUnique) * 100;
  const overallPct = totalTranslated < totalUnique && rawOverallPct >= 99.95 ? 99.9 : rawOverallPct;
  console.log('------------------------------------------------');
  console.log(
    `  TOTAL             ${String(totalTranslated).padStart(4)} / ${String(totalUnique).padStart(4)} (${overallPct.toFixed(1).padStart(5)}%)  shared-missing: ${missingCommon.length}`,
  );

  // Static AST scan of `<script>` blocks and `src/lib/*.ts` DOM sinks
  const { findings: scriptMissing, totalChecked: scriptChecked } = scanAllScripts({
    root: ROOT,
    walk,
    common,
    bundles,
    isCovered,
  });
  console.log(
    `  SCRIPT SINKS      ${String(scriptChecked - scriptMissing.length).padStart(4)} / ${String(scriptChecked).padStart(4)}  missing: ${scriptMissing.length}`,
  );

  if (extractDir) {
    mkdirSync(extractDir, { recursive: true });
    writeFileSync(
      join(extractDir, 'common_missing.json'),
      JSON.stringify(missingCommon.sort(), null, 2),
      'utf8',
    );
    const commonSet = new Set(missingCommon);
    for (const bName of bundleNames) {
      const filtered = {};
      for (const [page, list] of Object.entries(missingByBundle[bName])) {
        const unique = list.filter((s) => !commonSet.has(s));
        if (unique.length > 0) filtered[page] = unique;
      }
      writeFileSync(
        join(extractDir, `${bName}_missing.json`),
        JSON.stringify(filtered, null, 2),
        'utf8',
      );
    }
    console.log(`\nExtracted untranslated string inventories to ${extractDir}`);
  }

  if (
    strict &&
    (totalTranslated < totalUnique ||
      missingCommon.length > 0 ||
      scriptMissing.length > 0 ||
      dataAttrPromptViolations.length > 0)
  ) {
    console.error(
      `\nFAIL: ${totalUnique - totalTranslated} untranslated HTML string(s), ${missingCommon.length} shared-missing string(s), ${scriptMissing.length} untranslated <script> DOM string(s), and ${dataAttrPromptViolations.length} untranslated data-* prompt/copy attribute(s) remain (100% required).`,
    );
    if (dataAttrPromptViolations.length > 0) {
      console.error(
        '  Remove static Norwegian prose from data-* prompt/copy attributes (read visible textContent or target a translated element instead):',
      );
      for (const v of dataAttrPromptViolations) {
        console.error(`    - ${v.page} [${v.attr}]: ${JSON.stringify(v.value)}`);
      }
    }
    if (missingCommon.length > 0) {
      console.error('  Add to src/lib/i18n/en/common.ts (used across multiple bundles):');
      for (const s of missingCommon.sort()) console.error(`    - ${JSON.stringify(s)}`);
    }
    const commonSet = new Set(missingCommon);
    for (const bName of bundleNames) {
      for (const [page, list] of Object.entries(missingByBundle[bName])) {
        const unique = list.filter((s) => !commonSet.has(s));
        if (unique.length > 0) {
          console.error(`  Add to src/lib/i18n/en/pages/${bName}.ts (${page}):`);
          for (const s of unique) console.error(`    - ${JSON.stringify(s)}`);
        }
      }
    }
    if (scriptMissing.length > 0) {
      console.error('  Untranslated <script> / src/lib DOM sink string(s) (wrap in t(nb, en) or add to bundle):');
      for (const f of scriptMissing) {
        const target =
          f.bundle === 'common' ? 'src/lib/i18n/en/common.ts' : `src/lib/i18n/en/pages/${f.bundle}.ts`;
        console.error(`    - ${f.file}:${f.line} [${f.sink} -> ${target}]: ${JSON.stringify(f.text)}`);
      }
    }
    process.exit(1);
  }
}

await main();
