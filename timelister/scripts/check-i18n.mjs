/**
 * Verify 100% English UI translation coverage across the built Timelister portal.
 *
 * Usage:
 *   pnpm build && pnpm check:i18n
 *
 * Reads `dist/client/**\/*.html` using the same normalization, skip-tag, and
 * attribute rules as `src/lib/i18n.ts` and fails if any visible Norwegian
 * string or translatable attribute is missing from `EN_EXACT` / `EN_PATTERNS`.
 */

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist', 'client');

const SKIP_ATTR_TAGS = new Set([
  'script',
  'style',
  'noscript',
  'code',
  'pre',
  'kbd',
  'samp',
  'var',
]);
const SKIP_TEXT_TAGS = new Set([...SKIP_ATTR_TAGS, 'textarea']);
const VOID_TAGS = new Set([
  'area',
  'base',
  'br',
  'col',
  'embed',
  'hr',
  'img',
  'input',
  'link',
  'meta',
  'param',
  'source',
  'track',
  'wbr',
]);
const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt'];

const NAMED_ENTITIES = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00a0',
  ndash: '–',
  mdash: '\u2014',
  laquo: '«',
  raquo: '»',
  hellip: '…',
  rarr: '→',
  larr: '←',
  uarr: '↑',
  darr: '↓',
  times: '×',
  copy: '©',
  middot: '·',
  sect: '§',
  oslash: 'ø',
  Oslash: 'Ø',
  aring: 'å',
  Aring: 'Å',
  aelig: 'æ',
  AElig: 'Æ',
};

const NEUTRAL_EXACT = new Set([
  'Myntos',
  'myntos.no',
  'myntos.no/konto/ ↗',
  'EN',
  'NO',
  'NB',
  'PDF',
  'OK',
  'Send',
  'SMS',
  'TOTP',
  '2FA',
  'BankID',
  'Google',
  'Microsoft',
  'Apple',
  'NOK',
  'Status',
  'Type',
  'Løynd',
]);

function decodeHtml(raw) {
  return raw.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, (full, entity) => {
    if (entity.startsWith('#x') || entity.startsWith('#X')) {
      const cp = Number.parseInt(entity.slice(2), 16);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : full;
    }
    if (entity.startsWith('#')) {
      const cp = Number.parseInt(entity.slice(1), 10);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : full;
    }
    return NAMED_ENTITIES[entity] ?? full;
  });
}

function normalizeTextKey(text) {
  return text.replace(/\s+/g, ' ').trim();
}

function isNeutralText(text) {
  if (!text || NEUTRAL_EXACT.has(text)) return true;
  if (!/[a-zA-ZæøåÆØÅ]/.test(text)) return true;
  if (/^https?:\/\//i.test(text) || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text)) return true;
  if (/^[\d\s.,+\-\u2013\u2014/%()×:kr]+$/i.test(text)) return true;
  return false;
}

function extractStringsFromHtml(html) {
  const strings = new Set();
  const titleMatch = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(html);
  if (titleMatch) {
    const t = normalizeTextKey(decodeHtml(titleMatch[1]));
    if (!isNeutralText(t)) strings.add(t);
  }
  const bodyMatch = /<body\b[^>]*>([\s\S]*)<\/body>/i.exec(html);
  if (!bodyMatch) return strings;
  const body = bodyMatch[1];

  const tokenRe = /<!--[\s\S]*?-->|<\/?([a-zA-Z][a-zA-Z0-9:-]*)(\s[^<>]*?)?\/?>|([^<]+)/g;
  const skipStack = [];
  let match;
  while ((match = tokenRe.exec(body)) !== null) {
    const full = match[0];
    if (full.startsWith('<!--')) continue;
    if (match[3] !== undefined) {
      const skipped = skipStack.length > 0 && skipStack[skipStack.length - 1];
      if (!skipped) {
        const key = normalizeTextKey(decodeHtml(match[3]));
        if (!isNeutralText(key)) strings.add(key);
      }
      continue;
    }
    const tag = match[1].toLowerCase();
    const attrsRaw = match[2] ?? '';
    const isClosing = full.startsWith('</');
    const isSelfClosing = full.endsWith('/>') || VOID_TAGS.has(tag);
    if (isClosing) {
      if (skipStack.length > 0) skipStack.pop();
      continue;
    }
    const parentSkipped = skipStack.length > 0 && skipStack[skipStack.length - 1];
    const hasNoTranslate = /\bdata-no-translate\b/.test(attrsRaw);
    const selfSkippedAttrs = parentSkipped || SKIP_ATTR_TAGS.has(tag) || hasNoTranslate;
    const selfSkippedText = parentSkipped || SKIP_TEXT_TAGS.has(tag) || hasNoTranslate;
    if (!selfSkippedAttrs && attrsRaw) {
      const attrsToCheck = tag === 'optgroup' ? [...TRANSLATABLE_ATTRS, 'label'] : TRANSLATABLE_ATTRS;
      for (const attrName of attrsToCheck) {
        const attrRe = new RegExp(`\\b${attrName}\\s*=\\s*"([^"]*)"`, 'i');
        const am = attrRe.exec(attrsRaw);
        if (am) {
          const val = normalizeTextKey(decodeHtml(am[1]));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
    }
    if (!isSelfClosing) skipStack.push(selfSkippedText);
  }
  return strings;
}

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

async function loadI18nModule(fullPath) {
  let src = readFileSync(fullPath, 'utf8');
  src = src.replace(
    /import\s*\{[^}]*\}\s*from\s*['"]\.\/clienterrors['"];?/g,
    'const reportUnexpectedError = () => {};',
  );
  const transpiled = ts.transpileModule(src, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  });
  const url = `data:text/javascript;base64,${Buffer.from(transpiled.outputText, 'utf8').toString('base64')}`;
  return await import(url);
}

async function main() {
  if (!existsSync(DIST)) {
    console.error(`Missing ${DIST}. Run \`pnpm build\` first.`);
    process.exit(1);
  }
  const mod = await loadI18nModule(join(ROOT, 'src', 'lib', 'i18n.ts'));
  const { EN_EXACT, translateText } = mod;

  const htmlFiles = walk(DIST).filter((f) => f.endsWith('.html'));
  const allStrings = new Map();
  for (const file of htmlFiles) {
    const rel = relative(DIST, file).split(sep).join('/');
    for (const s of extractStringsFromHtml(readFileSync(file, 'utf8'))) {
      if (!allStrings.has(s)) allStrings.set(s, rel);
    }
  }

  const missing = [];
  for (const [s, firstFile] of allStrings.entries()) {
    const covered = Object.hasOwn(EN_EXACT, s) || translateText(s) !== s;
    if (!covered) missing.push({ s, firstFile });
  }

  const total = allStrings.size;
  const coveredCount = total - missing.length;
  console.log(`Timelister English i18n check: ${coveredCount} / ${total} covered, missing: ${missing.length}`);
  if (missing.length > 0) {
    console.error('FAIL: Missing English translations in timelister/src/lib/i18n.ts:');
    for (const { s, firstFile } of missing) {
      console.error(`  - ${firstFile}: ${JSON.stringify(s)}`);
    }
    process.exit(1);
  }
}

await main();
