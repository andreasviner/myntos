/**
 * TypeScript AST `<script>` and `src/lib/*.ts` DOM sink scanner for
 * `scripts/check-i18n.mjs`.
 *
 * Traces user-visible DOM sinks (`.textContent`, `.innerText`, `.placeholder`,
 * `.title`, `.ariaLabel`, `.innerHTML`, `setAttribute`, `createTextNode`,
 * `new Option`, `append`/`prepend`/`replaceChildren`, `setStatus`,
 * `window.confirm`/`alert`/`prompt`, `createLoaderElement`, local `const`
 * string/lookup bindings, and transitive local helper functions) and verifies
 * every non-neutral literal or template is either wrapped in `t(nb, en)` /
 * `isEnglish()` or covered by its target English bundle.
 */

import { existsSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import ts from 'typescript';
import { extractStringsFromHtml } from './check-i18n-html.mjs';
import { isNeutralText, normalizeTextKey } from './check-i18n-neutral.mjs';
import { bundleForPath } from './check-i18n-routes.mjs';

const SCRIPT_NEUTRAL_EXACT = new Set([
  '/ rev.',
  'rev.',
  'SN:',
  'HTTP',
  'XML',
  'CSV',
  'PDF',
  'EHF',
  'KID',
  'IBAN',
  'BIC',
  'IBAN / BIC',
  'A02 XML',
  'iOS · Face ID',
  'OK',
  'ms',
  'px',
  'kb',
  'MB',
  'GB',
  'NOK',
  'EUR',
  'USD',
  'kr',
  'nb',
  'en',
  'nb-NO',
  'en-GB',
  'Ref.:',
  'Ref.',
  'Via',
  'Bonus for',
  'Live PSD2',
  'Live PSD2:',
  'Metadata-URL',
  'Metadata-URL:',
  'operationId',
  'operationId:',
  'skill',
  'skill:',
  'under',
  'per',
  'Send',
]);

const DOM_PROPS = new Set(['textContent', 'innerText', 'placeholder', 'title', 'ariaLabel']);
const DOM_ATTRS = new Set(['placeholder', 'aria-label', 'title', 'alt', 'label', 'data-label']);
const NON_DOM_APPEND_RECEIVERS = /(?:form|params|query|headers|search|fd|sp|qs|url|cfparams)/i;

function isScriptNeutral(raw) {
  const text = normalizeTextKey(raw);
  if (!text) return true;
  if (SCRIPT_NEUTRAL_EXACT.has(text)) return true;
  if (isNeutralText(text)) return true;
  // Filenames like saldobalanse.pdf, rapport.csv
  if (/^[a-z0-9._-]+\.(?:pdf|csv|xml|json|zip|xlsx|txt|png|jpg|jpeg|svg|html)$/i.test(text)) {
    return true;
  }
  // URL paths, hashes, query strings, CSS selectors without whitespace
  if (/^[/?#.]/.test(text) && !/\s/.test(text)) return true;
  // Pure ASCII technical identifiers without spaces (camelCase, snake_case, CONSTANTS, mime/keys)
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
  if (/formatHours\(/i.test(txt)) return ['7,5 t', '7,5'];
  if (/hours|timer/i.test(txt)) return ['7,5', '7,50'];
  if (/\.length\b|count|total|index|page|months|days|year|aar|num/i.test(txt)) {
    return ['3', '2026', '1'];
  }
  if (/formatPercent|rate|percent/i.test(txt)) return ['14,1 %'];
  if (/code|number|nr|voucher/i.test(txt)) return ['1920', 'a', '01'];
  return ['Eksempel', '3'];
}

function templateIsCovered(tmpl, bundle, localStringMaps, isCovered) {
  const staticParts = [tmpl.head.text, ...tmpl.templateSpans.map((s) => s.literal.text)];
  const anchors = staticParts
    .map((p) => normalizeTextKey(p).replace(/^[\s·:,.;()\-–|]+|[\s·:,.;()\-–|]+$/g, ''))
    .filter(
      (p) => /[a-zA-ZæøåÆØÅ]/.test(p) && (p === 't' || (p.length >= 2 && !isScriptNeutral(p))),
    );
  if (anchors.length === 0) return true;

  // Stage 1: test realistic type-inferred sample expansions against exact + patterns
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
    if (isScriptNeutral(k) || isCovered(k, bundle)) return true;
  }

  // Stage 2: for narrow domain patterns (e.g. `KI (Start|Pluss|Pro|Ekspert)` or
  // `Saldogruppe [a-j]`), verify that all multi-char static anchors appear in a bundle pattern.
  const longAnchors = anchors.filter((a) => a.length >= 2);
  if (longAnchors.length > 0 && longAnchors.length === anchors.length) {
    for (const rule of bundle.patterns ?? []) {
      const src = unescapeRegexSource(rule.pattern.source);
      if (longAnchors.every((a) => src.includes(a.toLowerCase()))) return true;
    }
  }
  return false;
}

export function scanScriptAst(code, fileLabel, lineOffset, bundle, isCovered) {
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
        } else if (fnName === 'createLoaderElement' && node.arguments.length >= 1) {
          const opt = unwrapExpr(node.arguments[0]);
          if (ts.isObjectLiteralExpression(opt)) {
            for (const prop of opt.properties) {
              if (
                ts.isPropertyAssignment(prop) &&
                ts.isIdentifier(prop.name) &&
                (prop.name.text === 'label' || prop.name.text === 'hint' || prop.name.text === 'alt')
              ) {
                onSink(prop.initializer, `${fnName}({${prop.name.text}})`, false);
              }
            }
          }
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

  // Fixed-point propagation of local helper parameters that flow into DOM sinks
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

  function reportFinding(posNode, sinkLabel, text, kind) {
    const { line } = sf.getLineAndCharacterOfPosition(posNode.getStart(sf));
    findings.push({
      file: fileLabel,
      line: lineOffset + line + 1,
      sink: sinkLabel,
      text,
      kind,
    });
  }

  function checkHtmlSink(expr, sinkLabel) {
    expr = unwrapExpr(expr);
    const flat = flattenStaticString(expr, localConstStrings);
    if (flat !== null) {
      for (const s of extractStringsFromHtml(`<body>${flat}</body>`)) {
        checkedCount += 1;
        if (!isScriptNeutral(s) && !isCovered(s, bundle)) {
          reportFinding(expr, sinkLabel, s, 'exact');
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
      if (!isCovered(key, bundle)) reportFinding(expr, sinkLabel, key, 'exact');
      return;
    }
    if (ts.isTemplateExpression(expr)) {
      checkedCount += 1;
      if (!templateIsCovered(expr, bundle, localStringMaps, isCovered)) {
        reportFinding(expr, sinkLabel, expr.getText(sf), 'template');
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
        if (!isCovered(key, bundle)) {
          reportFinding(expr, `${sinkLabel} via ${expr.expression.text}[]`, key, 'exact');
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

function astroPageToUrl(relPage) {
  const noExt = relPage.replace(/\.astro$/, '');
  if (noExt === 'index') return '/';
  if (noExt.endsWith('/index')) return `/${noExt.slice(0, -'/index'.length)}/`;
  return `/${noExt.replace(/\/\[[^\]]+\]$/, '')}/`;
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
    if (astroSource[openEnd - 1] === '/') {
      cursor = openEnd + 1;
      continue;
    }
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

export function scanAllScripts({ root, walk, common, bundles, isCovered }) {
  const libBundles = new Map();
  const libDir = join(root, 'src', 'lib');

  function recordImports(srcText, fromDir, bName) {
    let added = false;
    // Match static `from './x'`, dynamic `import('./x')`, and side-effect `import './x'`.
    for (const m of srcText.matchAll(/(?:from\s+|import\(\s*|import\s+)['"](\.[^'"]+)['"]/g)) {
      const spec = m[1];
      let target = resolve(fromDir, spec.endsWith('.ts') ? spec : `${spec}.ts`);
      if (!existsSync(target)) {
        const idx = resolve(fromDir, spec, 'index.ts');
        if (existsSync(idx)) target = idx;
      }
      if (target.startsWith(libDir + sep) && existsSync(target)) {
        let set = libBundles.get(target);
        if (!set) {
          set = new Set();
          libBundles.set(target, set);
        }
        if (!set.has(bName)) {
          set.add(bName);
          added = true;
        }
      }
    }
    return added;
  }

  const findings = [];
  let totalChecked = 0;

  const pagesDir = join(root, 'src', 'pages');
  for (const file of walk(pagesDir).filter((f) => f.endsWith('.astro'))) {
    const rel = relative(pagesDir, file).split(sep).join('/');
    const bName = bundleForPath(astroPageToUrl(rel));
    if (bName === null || bName === 'UNMAPPED') continue;
    const src = readFileSync(file, 'utf8');
    recordImports(src, dirname(file), bName);
    for (const blk of extractScriptsFromAstro(src)) {
      const res = scanScriptAst(blk.body, `src/pages/${rel}`, blk.lineOffset, bundles[bName], isCovered);
      totalChecked += res.checkedCount;
      for (const f of res.findings) findings.push({ ...f, bundle: bName });
    }
  }

  for (const sub of ['components', 'layouts']) {
    const dir = join(root, 'src', sub);
    if (!existsSync(dir)) continue;
    for (const file of walk(dir).filter((f) => f.endsWith('.astro'))) {
      const rel = relative(dir, file).split(sep).join('/');
      const src = readFileSync(file, 'utf8');
      recordImports(src, dirname(file), 'common');
      for (const blk of extractScriptsFromAstro(src)) {
        const res = scanScriptAst(blk.body, `src/${sub}/${rel}`, blk.lineOffset, common, isCovered);
        totalChecked += res.checkedCount;
        for (const f of res.findings) findings.push({ ...f, bundle: 'common' });
      }
    }
  }

  // Propagate lib -> lib imports to fixed point so transitive shared helpers are checked against common.ts
  let propagated = true;
  while (propagated) {
    propagated = false;
    for (const [libFile, bSet] of [...libBundles.entries()]) {
      const src = readFileSync(libFile, 'utf8');
      for (const bName of bSet) {
        if (recordImports(src, dirname(libFile), bName)) propagated = true;
      }
    }
  }

  for (const file of walk(libDir).filter(
    (f) => f.endsWith('.ts') && !f.endsWith('.test.ts') && !f.endsWith('.fixtures.ts'),
  )) {
    const rel = relative(libDir, file).split(sep).join('/');
    if (rel.startsWith('i18n/')) continue;
    const bSet = libBundles.get(file);
    if (!bSet || bSet.size === 0) continue;
    const isShared = bSet.has('common') || bSet.size >= 2;
    const targetName = isShared ? 'common' : [...bSet][0];
    const targetBundle = isShared ? common : bundles[targetName];
    const res = scanScriptAst(readFileSync(file, 'utf8'), `src/lib/${rel}`, 0, targetBundle, isCovered);
    totalChecked += res.checkedCount;
    for (const f of res.findings) findings.push({ ...f, bundle: targetName });
  }

  return { findings, totalChecked };
}
