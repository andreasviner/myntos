/**
 * HTML string extraction and text normalization helpers for portal i18n checks.
 * Shared by `ansatt/scripts/check-i18n.mjs` and `timelister/scripts/check-i18n.mjs`.
 */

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
const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt', 'data-label'];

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

export function decodeHtml(raw) {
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

export function normalizeTextKey(text) {
  return text.replace(/\s+/g, ' ').trim();
}

export function isNeutralText(text) {
  if (!text || NEUTRAL_EXACT.has(text)) return true;
  if (!/[a-zA-ZæøåÆØÅ]/.test(text)) return true;
  if (/^https?:\/\//i.test(text) || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text)) return true;
  if (/^[\d\s.,+\-\u2013\u2014/%()×:kr]+$/i.test(text)) return true;
  return false;
}

export function extractStringsFromHtml(html) {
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
        const attrRe = new RegExp(`(?:^|\\s)${attrName}\\s*=\\s*"([^"]*)"`, 'i');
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

export function extractScriptsFromAstro(astroSource) {
  const blocks = [];
  const lower = astroSource.toLowerCase();
  let cursor = 0;
  while (cursor < astroSource.length) {
    const start = lower.indexOf('<script', cursor);
    if (start === -1) break;
    const afterOpen = lower[start + 7] ?? '';
    if (afterOpen !== '>' && !/\s/.test(afterOpen) && afterOpen !== '/') {
      cursor = start + 7;
      continue;
    }
    const openEnd = astroSource.indexOf('>', start + 7);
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
        closeEnd = astroSource.indexOf('>', idx + 8);
        break;
      }
      closePos = idx + 8;
    }
    if (closeStart === -1 || closeEnd === -1) break;
    const attrs = astroSource.slice(start + 7, openEnd);
    const body = astroSource.slice(openEnd + 1, closeStart);
    cursor = closeEnd + 1;
    if (/type\s*=\s*["']application\/ld\+json["']/i.test(attrs)) continue;
    if (!body.trim()) continue;
    blocks.push({ body, lineOffset: astroSource.slice(0, openEnd + 1).split('\n').length - 1 });
  }
  return blocks;
}
