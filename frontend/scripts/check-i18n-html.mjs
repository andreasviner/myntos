/**
 * Built-HTML string extraction and untranslated `data-*` prompt/copy attribute
 * guard for `scripts/check-i18n.mjs`.
 *
 * Mirrors the exact normalization, skip-tag, and translatable-attribute rules
 * used by `src/lib/i18n.ts` at runtime, and catches Norwegian user-facing prose
 * duplicated into `data-*` attributes (like `data-suggestion` or
 * `data-copy-text`) that `i18n.ts` does not translate.
 */

import { decodeHtml, isNeutralText, normalizeTextKey } from './check-i18n-neutral.mjs';

export const SKIP_TAGS = new Set([
  'script',
  'style',
  'noscript',
  'code',
  'pre',
  'kbd',
  'samp',
  'var',
  'textarea',
]);

export const VOID_TAGS = new Set([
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

export const TRANSLATABLE_ATTRS = ['placeholder', 'aria-label', 'title', 'alt', 'data-label'];

/**
 * Data attributes that should never carry static Norwegian prose because
 * `i18n.ts` only translates visible text nodes and `TRANSLATABLE_ATTRS`.
 * Read visible `textContent` (or target a translated node) instead so English
 * users never click an English button and send or copy Norwegian prose.
 */
const GUARDED_PROMPT_DATA_ATTRS = [
  'data-suggestion',
  'data-prompt',
  'data-question',
  'data-example',
  'data-copy-text',
];

function readHtmlAttr(attrsRaw, attrName) {
  const attrRe = new RegExp(`(?:^|\\s)${attrName}\\s*=\\s*(?:"([^"]*)"|'([^']*)')`, 'i');
  const match = attrRe.exec(attrsRaw);
  if (!match) return null;
  return match[1] ?? match[2] ?? '';
}

function findTagClose(html, start) {
  let quote = '';
  for (let i = start; i < html.length; i++) {
    const ch = html[i];
    if (quote) {
      if (ch === quote) quote = '';
    } else if (ch === '"' || ch === "'") {
      quote = ch;
    } else if (ch === '>') {
      return i;
    }
  }
  return -1;
}

/**
 * Strip raw-text `<script>`/`<style>` blocks linearly without HTML tag regexes
 * (avoids CodeQL `js/bad-tag-filter` while keeping inline `<` operators from
 * desyncing `skipStack`).
 */
function stripRawTagBlocks(html, tagName) {
  const openNeedle = `<${tagName}`;
  const closeNeedle = `</${tagName}`;
  const lower = html.toLowerCase();
  let cursor = 0;
  let out = '';
  while (cursor < html.length) {
    const start = lower.indexOf(openNeedle, cursor);
    if (start === -1) {
      out += html.slice(cursor);
      break;
    }
    const afterOpen = lower[start + openNeedle.length] ?? '';
    if (afterOpen !== '>' && !/\s/.test(afterOpen) && afterOpen !== '/') {
      out += html.slice(cursor, start + openNeedle.length);
      cursor = start + openNeedle.length;
      continue;
    }
    const openEnd = findTagClose(html, start + openNeedle.length);
    if (openEnd === -1) {
      out += html.slice(cursor);
      break;
    }
    let closePos = openEnd + 1;
    let closeEnd = -1;
    while (closePos < lower.length) {
      const idx = lower.indexOf(closeNeedle, closePos);
      if (idx === -1) break;
      const afterClose = lower[idx + closeNeedle.length] ?? '';
      if (afterClose === '>' || /\s/.test(afterClose) || afterClose === '/') {
        closeEnd = html.indexOf('>', idx + closeNeedle.length);
        break;
      }
      closePos = idx + closeNeedle.length;
    }
    if (closeEnd === -1) {
      out += html.slice(cursor);
      break;
    }
    out += html.slice(cursor, start);
    cursor = closeEnd + 1;
  }
  return out;
}

export function extractStringsFromHtml(html) {
  const strings = new Set();

  // 1. <title>
  const titleMatch = /<title\b[^>]*>([\s\S]*?)<\/title>/i.exec(html);
  if (titleMatch) {
    const t = normalizeTextKey(decodeHtml(titleMatch[1]));
    if (!isNeutralText(t)) strings.add(t);
  }

  // 2. Body walk with tag stack (consume raw-text <script>/<style> blocks atomically
  //    so `<` operators or HTML literals inside inline scripts never desync skipStack)
  const bodyMatch = /<body\b[^>]*>([\s\S]*)<\/body>/i.exec(html);
  if (!bodyMatch) return strings;
  const body = stripRawTagBlocks(stripRawTagBlocks(bodyMatch[1], 'script'), 'style');

  const tokenRe =
    /<!--[\s\S]*?-->|<\/?([a-zA-Z][a-zA-Z0-9:-]*)(\s(?:[^<>"']|"[^"]*"|'[^']*')*?)?\/?>|([^<]+)/gi;
  const skipStack = []; // { tag: string, skipped: boolean }
  let match;
  while ((match = tokenRe.exec(body)) !== null) {
    const full = match[0];
    if (
      full.startsWith('<!--') ||
      (match[1] === undefined && match[3] === undefined)
    ) {
      continue;
    }

    if (match[3] !== undefined) {
      // Text node
      const skipped = skipStack.length > 0 && skipStack[skipStack.length - 1].skipped;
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
      for (let i = skipStack.length - 1; i >= 0; i--) {
        if (skipStack[i].tag === tag) {
          skipStack.length = i;
          break;
        }
      }
      continue;
    }

    const parentSkipped = skipStack.length > 0 && skipStack[skipStack.length - 1].skipped;
    const hasNoTranslateAttr =
      /(?:^|\s)(?:data-no-translate|data-session-company|data-session-name)(?=[\s=/]|$)/i.test(
        attrsRaw,
      );
    const selfSkipped = parentSkipped || SKIP_TAGS.has(tag) || hasNoTranslateAttr;
    const attrsSkipped =
      parentSkipped || hasNoTranslateAttr || (SKIP_TAGS.has(tag) && tag !== 'textarea');

    if (!attrsSkipped && attrsRaw) {
      for (const attrName of TRANSLATABLE_ATTRS) {
        const rawVal = readHtmlAttr(attrsRaw, attrName);
        if (rawVal !== null) {
          const val = normalizeTextKey(decodeHtml(rawVal));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
      if (tag === 'optgroup') {
        const rawVal = readHtmlAttr(attrsRaw, 'label');
        if (rawVal !== null) {
          const val = normalizeTextKey(decodeHtml(rawVal));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
      if (
        tag === 'input' &&
        /^(?:submit|button)$/i.test((readHtmlAttr(attrsRaw, 'type') ?? '').trim())
      ) {
        const rawVal = readHtmlAttr(attrsRaw, 'value');
        if (rawVal !== null) {
          const val = normalizeTextKey(decodeHtml(rawVal));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
    }

    if (!isSelfClosing) {
      skipStack.push({ tag, skipped: selfSkipped });
    }
  }

  return strings;
}

/**
 * Find any non-neutral prose stored in `GUARDED_PROMPT_DATA_ATTRS` in built HTML.
 * Returns `{ attr, value }` records so `--strict` rejects untranslated prompt
 * or copy-text attributes before they ship.
 */
export function findUntranslatedDataAttrPrompts(html) {
  const violations = [];
  const bodyMatch = /<body\b[^>]*>([\s\S]*)<\/body>/i.exec(html);
  if (!bodyMatch) return violations;
  const body = stripRawTagBlocks(stripRawTagBlocks(bodyMatch[1], 'script'), 'style');

  const tagRe =
    /<!--[\s\S]*?-->|<([a-zA-Z][a-zA-Z0-9:-]*)(\s(?:[^<>"']|"[^"]*"|'[^']*')*?)?\/?>/gi;
  let match;
  while ((match = tagRe.exec(body)) !== null) {
    if (match[1] === undefined) continue;
    const attrsRaw = match[2] ?? '';
    if (!attrsRaw || /(?:^|\s)data-no-translate(?=[\s=/]|$)/i.test(attrsRaw)) continue;
    for (const attrName of GUARDED_PROMPT_DATA_ATTRS) {
      const rawVal = readHtmlAttr(attrsRaw, attrName);
      if (rawVal === null) continue;
      const val = normalizeTextKey(decodeHtml(rawVal));
      if (!val || isNeutralText(val)) continue;
      // Ignore pure machine slugs/IDs without whitespace or Norwegian characters.
      if (!/\s/.test(val) && !/[æøåÆØÅ]/.test(val)) continue;
      violations.push({ attr: attrName, value: val });
    }
  }
  return violations;
}
