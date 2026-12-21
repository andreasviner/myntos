/**
 * Verify 100% English UI translation coverage across the built Ansatt portal
 * and its dynamic `<script>` / `src/lib/*.ts` DOM sinks.
 *
 * Usage:
 *   pnpm build && pnpm check:i18n
 *
 * 1. Built HTML scan: reads `dist/client/**\/*.html` using the same
 *    normalization, skip-tag, and attribute rules as `src/lib/i18n.ts` and
 *    fails if any visible Norwegian string or translatable attribute is missing
 *    from `EN_EXACT` / `EN_PATTERNS`.
 * 2. Script DOM sink scan: parses `<script>` blocks in `src/**\/*.astro` and
 *    DOM sinks in `src/lib/**\/*.ts` with TypeScript's AST, failing if any
 *    hardcoded user-visible string or Norwegian template literal is neither
 *    wrapped in `t(nb, en)` / `isEnglish()` nor covered by `EN_EXACT` /
 *    `EN_PATTERNS`.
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
  const opts = { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } };
  const dictOut = ts.transpileModule(readFileSync(join(dirname(fullPath), 'i18n_en.ts'), 'utf8'), opts).outputText;
  const dictUrl = `data:text/javascript;base64,${Buffer.from(dictOut, 'utf8').toString('base64')}`;
  const src = readFileSync(fullPath, 'utf8')
    .replace(/import\s*\{[^}]*\}\s*from\s*['"]\.\/clienterrors['"];?/g, 'const reportUnexpectedError = () => {};')
    .replace(/from\s*['"]\.\/i18n_en['"]/g, `from '${dictUrl}'`);
  const out = ts.transpileModule(src, opts).outputText;
  return await import(`data:text/javascript;base64,${Buffer.from(out, 'utf8').toString('base64')}`);
}

const SCRIPT_NEUTRAL_EXACT = new Set([
  'OK',
  'PDF',
  'CSV',
  'XML',
  'NOK',
  'EUR',
  'USD',
  'kr',
  'nb',
  'en',
  'nb-NO',
  'en-GB',
  'Send',
  'Status',
  'Type',
  'HTTP',
  'SMS',
  'TOTP',
  '2FA',
  'Portal',
]);

const DOM_PROPS = new Set(['textContent', 'innerText', 'placeholder', 'title', 'ariaLabel']);
const DOM_ATTRS = new Set(['placeholder', 'aria-label', 'title', 'alt', 'label']);
const NON_DOM_APPEND_RECEIVERS = /(?:form|params|query|headers|search|fd|sp|qs|url)/i;

function isScriptNeutral(raw) {
  const text = normalizeTextKey(raw);
  if (!text) return true;
  if (SCRIPT_NEUTRAL_EXACT.has(text)) return true;
  if (isNeutralText(text)) return true;
  if (/^[a-z0-9._-]+\.(?:pdf|csv|xml|json|zip|xlsx|txt|png|jpg|jpeg|svg|html)$/i.test(text)) {
    return true;
  }
  if (/^[/?#.]/.test(text) && !/\s/.test(text)) return true;
  if (!/\s/.test(text) && !/[æøåÆØÅ]/.test(text)) {
    if (/^[a-z0-9_.:/-]+$/.test(text) && (/[_.:/-]/.test(text) || text.length <= 1)) return true;
    if (/^[a-z]+[A-Z][a-zA-Z0-9]*$/.test(text)) return true;
    if (/^[A-Z0-9_]+$/.test(text)) return true;
  }
  return false;
}

function unwrapExpr(expr) {
  while (
    ts.isParenthesizedExpression(expr) ||
    ts.isAsExpression(expr) ||
    ts.isNonNullExpression(expr) ||
    ts.isSatisfiesExpression(expr)
  ) {
    expr = expr.expression;
  }
  return expr;
}

function isLanguageCondition(expr) {
  return /\b(?:isEnglish|currentLanguage|getLanguage|lang)\b/.test(expr.getText());
}

function hasEarlyLangReturnGuard(fnNode) {
  if (!fnNode.body || !ts.isBlock(fnNode.body)) return false;
  for (const stmt of fnNode.body.statements.slice(0, 4)) {
    if (ts.isIfStatement(stmt) && isLanguageCondition(stmt.expression)) {
      if (/\breturn\b/.test(stmt.thenStatement.getText())) return true;
    }
  }
  return false;
}

function unescapeRegexSource(src) {
  return src.replace(/\\([.()[\]{}+*?^$|/\\])/g, '$1').toLowerCase();
}

function sampleForTemplateExpr(expr) {
  expr = unwrapExpr(expr);
  if (ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr)) return [expr.text];
  if (ts.isNumericLiteral(expr)) return [expr.text];
  if (ts.isConditionalExpression(expr)) {
    return [
      ...new Set([...sampleForTemplateExpr(expr.whenTrue), ...sampleForTemplateExpr(expr.whenFalse)]),
    ].slice(0, 2);
  }
  if (ts.isBinaryExpression(expr) && expr.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    if (ts.isNumericLiteral(unwrapExpr(expr.left)) || ts.isNumericLiteral(unwrapExpr(expr.right))) {
      return ['1', '3'];
    }
  }
  const txt = expr.getText();
  if (/kroner\(|formatKr\(|formatAmount\(/i.test(txt)) return ['1 234,56 kr'];
  if (/start_time|end_time/i.test(txt)) return ['08:00'];
  if (/isoDate\(|formatDate|date/i.test(txt)) return ['01.01.2026', '2026-01-15'];
  if (/hours|timer/i.test(txt)) return ['7,5', '7,50'];
  if (/\.length\b|count|total|index|days|year|aar|num/i.test(txt)) return ['3', '2026', '1'];
  return ['Eksempel', '3'];
}

function isCoveredByPortal(raw, exact, translateText) {
  const key = normalizeTextKey(raw);
  return Object.hasOwn(exact, key) || translateText(key) !== key;
}

function templateIsCovered(tmpl, exact, patterns, translateText, localStringMaps) {
  const staticParts = [tmpl.head.text, ...tmpl.templateSpans.map((s) => s.literal.text)];
  const anchors = staticParts
    .map((p) => normalizeTextKey(p).replace(/^[\s·:,.;()\-–|]+|[\s·:,.;()\-–|]+$/g, ''))
    .filter(
      (p) => /[a-zA-ZæøåÆØÅ]/.test(p) && (p === 't' || (p.length >= 2 && !isScriptNeutral(p))),
    );
  if (anchors.length === 0) return true;

  const spanSamples = tmpl.templateSpans.map((span) => {
    const e = unwrapExpr(span.expression);
    if (
      ts.isElementAccessExpression(e) &&
      ts.isIdentifier(e.expression) &&
      localStringMaps.has(e.expression.text)
    ) {
      return localStringMaps.get(e.expression.text).slice(0, 2);
    }
    return sampleForTemplateExpr(e);
  });
  let combos = [tmpl.head.text];
  for (let i = 0; i < tmpl.templateSpans.length; i++) {
    const samples = spanSamples[i];
    const lit = tmpl.templateSpans[i].literal.text;
    const next = [];
    for (const prefix of combos) {
      for (const s of samples) {
        next.push(prefix + s + lit);
        if (next.length >= 8) break;
      }
      if (next.length >= 8) break;
    }
    combos = next;
  }
  for (const c of combos) {
    const k = normalizeTextKey(c);
    if (isScriptNeutral(k) || isCoveredByPortal(k, exact, translateText)) return true;
  }

  const longAnchors = anchors.filter((a) => a.length >= 2);
  if (longAnchors.length > 0 && longAnchors.length === anchors.length) {
    for (const rule of patterns ?? []) {
      const src = unescapeRegexSource(rule.pattern.source);
      if (longAnchors.every((a) => src.includes(a.toLowerCase()))) return true;
    }
  }
  return false;
}

function scanScriptAst(code, fileLabel, lineOffset, exact, patterns, translateText) {
  const sf = ts.createSourceFile(fileLabel, code, ts.ScriptTarget.ESNext, true, ts.ScriptKind.TS);

  const localConstStrings = new Map();
  const localStringMaps = new Map();

  function flattenStaticString(expr, bindings) {
    expr = unwrapExpr(expr);
    if (ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr)) return expr.text;
    if (ts.isIdentifier(expr) && bindings.has(expr.text)) return bindings.get(expr.text);
    if (ts.isBinaryExpression(expr) && expr.operatorToken.kind === ts.SyntaxKind.PlusToken) {
      const l = flattenStaticString(expr.left, bindings);
      const r = flattenStaticString(expr.right, bindings);
      if (l !== null && r !== null) return l + r;
    }
    return null;
  }

  function collectBindings(node) {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
      const init = unwrapExpr(node.initializer);
      const flat = flattenStaticString(init, localConstStrings);
      if (flat !== null) {
        localConstStrings.set(node.name.text, flat);
      } else if (ts.isObjectLiteralExpression(init)) {
        const vals = [];
        let allStrings = init.properties.length > 0;
        for (const prop of init.properties) {
          if (ts.isPropertyAssignment(prop)) {
            const v = flattenStaticString(unwrapExpr(prop.initializer), localConstStrings);
            if (v !== null) vals.push(v);
            else allStrings = false;
          } else {
            allStrings = false;
          }
        }
        if (allStrings && vals.length > 0) localStringMaps.set(node.name.text, vals);
      }
    }
    ts.forEachChild(node, collectBindings);
  }
  collectBindings(sf);

  const localFns = new Map();
  function collectFns(node) {
    if (ts.isFunctionDeclaration(node) && node.name && node.body) {
      localFns.set(node.name.text, {
        node,
        params: node.parameters.map((p) => (ts.isIdentifier(p.name) ? p.name.text : null)),
        sinkParams: new Set(),
      });
    } else if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.initializer &&
      (ts.isArrowFunction(node.initializer) || ts.isFunctionExpression(node.initializer))
    ) {
      const fn = node.initializer;
      localFns.set(node.name.text, {
        node: fn,
        params: fn.parameters.map((p) => (ts.isIdentifier(p.name) ? p.name.text : null)),
        sinkParams: new Set(),
      });
    }
    ts.forEachChild(node, collectFns);
  }
  collectFns(sf);

  function visitDomSinks(node, onSink) {
    if (
      ts.isBinaryExpression(node) &&
      (node.operatorToken.kind === ts.SyntaxKind.EqualsToken ||
        node.operatorToken.kind === ts.SyntaxKind.PlusEqualsToken) &&
      ts.isPropertyAccessExpression(node.left)
    ) {
      const prop = node.left.name.text;
      const recv = node.left.expression.getText();
      if (DOM_PROPS.has(prop) || (prop === 'label' && /group|opt/i.test(recv))) {
        onSink(node.right, `.${prop}`, false);
      } else if (prop === 'innerHTML') {
        onSink(node.right, '.innerHTML', true);
      }
    }
    if (ts.isCallExpression(node)) {
      const callee = node.expression;
      if (ts.isPropertyAccessExpression(callee)) {
        const method = callee.name.text;
        const recv = callee.expression.getText();
        if (method === 'setAttribute' && node.arguments.length >= 2) {
          const attrArg = unwrapExpr(node.arguments[0]);
          if (ts.isStringLiteral(attrArg) && DOM_ATTRS.has(attrArg.text.toLowerCase())) {
            onSink(node.arguments[1], `setAttribute(${attrArg.text})`, false);
          }
        } else if (method === 'createTextNode' && node.arguments.length >= 1) {
          onSink(node.arguments[0], 'createTextNode()', false);
        } else if (
          (method === 'append' || method === 'prepend' || method === 'replaceChildren') &&
          !NON_DOM_APPEND_RECEIVERS.test(recv)
        ) {
          const looksLikeKeyValueAppend =
            method === 'append' &&
            node.arguments.length === 2 &&
            ts.isStringLiteral(unwrapExpr(node.arguments[0])) &&
            /^[a-z][a-z0-9_-]*$/.test(unwrapExpr(node.arguments[0]).text) &&
            !ts.isStringLiteral(unwrapExpr(node.arguments[1]));
          if (!looksLikeKeyValueAppend) {
            for (const arg of node.arguments) onSink(arg, `.${method}()`, false);
          }
        } else if (
          (method === 'confirm' || method === 'alert' || method === 'prompt') &&
          (recv === 'window' || recv === 'globalThis') &&
          node.arguments.length >= 1
        ) {
          onSink(node.arguments[0], `window.${method}()`, false);
        }
      } else if (ts.isIdentifier(callee)) {
        const fnName = callee.text;
        if (localFns.has(fnName)) {
          for (const idx of localFns.get(fnName).sinkParams) {
            if (idx < node.arguments.length) {
              onSink(node.arguments[idx], `${fnName}(arg${idx})`, false);
            }
          }
        } else if (fnName === 'setStatus' && node.arguments.length >= 2) {
          onSink(node.arguments[1], 'setStatus(arg1)', false);
        } else if (
          (fnName === 'confirm' || fnName === 'alert' || fnName === 'prompt') &&
          node.arguments.length >= 1
        ) {
          onSink(node.arguments[0], `${fnName}()`, false);
        }
      }
    }
    if (
      ts.isNewExpression(node) &&
      ts.isIdentifier(node.expression) &&
      node.expression.text === 'Option' &&
      node.arguments &&
      node.arguments.length >= 1
    ) {
      onSink(node.arguments[0], 'new Option()', false);
    }
  }

  function directParamRefs(expr, paramMap) {
    expr = unwrapExpr(expr);
    if (ts.isIdentifier(expr)) return paramMap.has(expr.text) ? [expr.text] : [];
    if (ts.isConditionalExpression(expr)) {
      if (isLanguageCondition(expr.condition)) return [];
      return [
        ...directParamRefs(expr.whenTrue, paramMap),
        ...directParamRefs(expr.whenFalse, paramMap),
      ];
    }
    if (
      ts.isBinaryExpression(expr) &&
      (expr.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken ||
        expr.operatorToken.kind === ts.SyntaxKind.BarBarToken)
    ) {
      return [...directParamRefs(expr.left, paramMap), ...directParamRefs(expr.right, paramMap)];
    }
    return [];
  }

  let changed = true;
  for (let iter = 0; iter < 6 && changed; iter++) {
    changed = false;
    for (const [, info] of localFns) {
      if (hasEarlyLangReturnGuard(info.node)) continue;
      const paramIndex = new Map();
      info.params.forEach((p, i) => {
        if (p) paramIndex.set(p, i);
      });
      if (paramIndex.size === 0) continue;
      function visitBody(n) {
        if (ts.isFunctionLike(n) && n !== info.node) return;
        visitDomSinks(n, (expr, _label, isHtml) => {
          if (isHtml) return;
          for (const pName of directParamRefs(expr, paramIndex)) {
            const idx = paramIndex.get(pName);
            if (!info.sinkParams.has(idx)) {
              info.sinkParams.add(idx);
              changed = true;
            }
          }
        });
        ts.forEachChild(n, visitBody);
      }
      visitBody(info.node.body);
    }
  }

  const findings = [];
  let checkedCount = 0;

  function reportFinding(posNode, sinkLabel, text) {
    const { line } = sf.getLineAndCharacterOfPosition(posNode.getStart(sf));
    findings.push({
      file: fileLabel,
      line: lineOffset + line + 1,
      sink: sinkLabel,
      text,
    });
  }

  function checkHtmlSink(expr, sinkLabel) {
    expr = unwrapExpr(expr);
    const flat = flattenStaticString(expr, localConstStrings);
    if (flat !== null) {
      for (const s of extractStringsFromHtml(`<body>${flat}</body>`)) {
        checkedCount += 1;
        if (!isScriptNeutral(s) && !isCoveredByPortal(s, exact, translateText)) {
          reportFinding(expr, sinkLabel, s);
        }
      }
      return;
    }
    if (ts.isTemplateExpression(expr)) {
      // Check standalone static `<tag>text</tag>` nodes inside static template chunks
      const chunks = [expr.head.text, ...expr.templateSpans.map((sp) => sp.literal.text)];
      for (const chunk of chunks) {
        const tagRe = /<(?:th|td|p|span|strong|em|button|label|h[1-6]|dt|dd|li|option)\b([^>]*)>([^<]+)<\/(?:th|td|p|span|strong|em|button|label|h[1-6]|dt|dd|li|option)>/gi;
        let m;
        while ((m = tagRe.exec(chunk)) !== null) {
          if (/\bdata-no-translate\b/.test(m[1] ?? '')) continue;
          const s = normalizeTextKey(decodeHtml(m[2]));
          if (isScriptNeutral(s)) continue;
          checkedCount += 1;
          if (!isCoveredByPortal(s, exact, translateText)) {
            reportFinding(expr, sinkLabel, s);
          }
        }
      }
    }
  }

  function checkTextSink(expr, sinkLabel, visitedIdents = new Set()) {
    expr = unwrapExpr(expr);
    if (ts.isCallExpression(expr)) {
      const c = expr.expression;
      if (
        (ts.isIdentifier(c) && (c.text === 't' || c.text === 'translateText')) ||
        (ts.isPropertyAccessExpression(c) &&
          (c.name.text === 't' || c.name.text === 'translateText'))
      ) {
        return;
      }
      return;
    }
    const flat = flattenStaticString(expr, localConstStrings);
    if (flat !== null) {
      const key = normalizeTextKey(flat);
      if (isScriptNeutral(key)) return;
      checkedCount += 1;
      if (!isCoveredByPortal(key, exact, translateText)) reportFinding(expr, sinkLabel, key);
      return;
    }
    if (ts.isTemplateExpression(expr)) {
      checkedCount += 1;
      if (!templateIsCovered(expr, exact, patterns, translateText, localStringMaps)) {
        reportFinding(expr, sinkLabel, expr.getText(sf));
      }
      return;
    }
    if (ts.isConditionalExpression(expr)) {
      if (isLanguageCondition(expr.condition)) return;
      checkTextSink(expr.whenTrue, sinkLabel, visitedIdents);
      checkTextSink(expr.whenFalse, sinkLabel, visitedIdents);
      return;
    }
    if (
      ts.isBinaryExpression(expr) &&
      (expr.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken ||
        expr.operatorToken.kind === ts.SyntaxKind.BarBarToken)
    ) {
      checkTextSink(expr.left, sinkLabel, visitedIdents);
      checkTextSink(expr.right, sinkLabel, visitedIdents);
      return;
    }
    if (
      ts.isElementAccessExpression(expr) &&
      ts.isIdentifier(expr.expression) &&
      localStringMaps.has(expr.expression.text) &&
      !visitedIdents.has(expr.expression.text)
    ) {
      visitedIdents.add(expr.expression.text);
      for (const val of localStringMaps.get(expr.expression.text)) {
        const key = normalizeTextKey(val);
        if (isScriptNeutral(key)) continue;
        checkedCount += 1;
        if (!isCoveredByPortal(key, exact, translateText)) {
          reportFinding(expr, `${sinkLabel} via ${expr.expression.text}[]`, key);
        }
      }
    }
  }

  function walkAst(node) {
    if (ts.isFunctionLike(node) && hasEarlyLangReturnGuard(node)) return;
    if (ts.isIfStatement(node) && isLanguageCondition(node.expression)) return;
    visitDomSinks(node, (expr, sinkLabel, isHtml) => {
      if (isHtml) checkHtmlSink(expr, sinkLabel);
      else checkTextSink(expr, sinkLabel);
    });
    ts.forEachChild(node, walkAst);
  }
  walkAst(sf);
  return { findings, checkedCount };
}

function extractScriptsFromAstro(astroSource) {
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

function scanPortalScripts(exact, patterns, translateText) {
  const srcDir = join(ROOT, 'src');
  const findings = [];
  let totalChecked = 0;
  for (const file of walk(srcDir)) {
    const rel = relative(ROOT, file).split(sep).join('/');
    if (file.endsWith('.astro')) {
      for (const blk of extractScriptsFromAstro(readFileSync(file, 'utf8'))) {
        const res = scanScriptAst(blk.body, rel, blk.lineOffset, exact, patterns, translateText);
        totalChecked += res.checkedCount;
        findings.push(...res.findings);
      }
    } else if (
      file.endsWith('.ts') &&
      !file.endsWith('.test.ts') &&
      !rel.endsWith('/i18n.ts') &&
      !rel.endsWith('/i18n_en.ts')
    ) {
      const res = scanScriptAst(readFileSync(file, 'utf8'), rel, 0, exact, patterns, translateText);
      totalChecked += res.checkedCount;
      findings.push(...res.findings);
    }
  }
  return { findings, totalChecked };
}

async function main() {
  if (!existsSync(DIST)) {
    console.error(`Missing ${DIST}. Run \`pnpm build\` first.`);
    process.exit(1);
  }
  const mod = await loadI18nModule(join(ROOT, 'src', 'lib', 'i18n.ts'));
  const { EN_EXACT, EN_PATTERNS, translateText } = mod;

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

  const { findings: scriptMissing, totalChecked: scriptChecked } = scanPortalScripts(
    EN_EXACT,
    EN_PATTERNS,
    translateText,
  );

  const total = allStrings.size;
  const coveredCount = total - missing.length;
  console.log(
    `Ansatt English i18n check: ${coveredCount} / ${total} HTML covered (missing: ${missing.length}), ${scriptChecked - scriptMissing.length} / ${scriptChecked} script sinks covered (missing: ${scriptMissing.length})`,
  );
  if (missing.length > 0 || scriptMissing.length > 0) {
    if (missing.length > 0) {
      console.error('FAIL: Missing English HTML translations in ansatt/src/lib/i18n.ts:');
      for (const { s, firstFile } of missing) {
        console.error(`  - ${firstFile}: ${JSON.stringify(s)}`);
      }
    }
    if (scriptMissing.length > 0) {
      console.error('FAIL: Untranslated <script> / src/lib DOM sink string(s) in ansatt/:');
      for (const f of scriptMissing) {
        console.error(`  - ${f.file}:${f.line} [${f.sink}]: ${JSON.stringify(f.text)}`);
      }
    }
    process.exit(1);
  }
}

await main();
