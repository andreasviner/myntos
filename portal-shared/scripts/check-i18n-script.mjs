/**
 * TypeScript AST DOM-sink scanner for portal i18n checks.
 * Shared by `ansatt/scripts/check-i18n.mjs` and `timelister/scripts/check-i18n.mjs`.
 *
 * Accepts the caller's `ts` (`typescript`) module as an argument so portals
 * resolve `typescript` from their own `node_modules` without extra lockfiles.
 */

import {
  decodeHtml,
  extractStringsFromHtml,
  isNeutralText,
  normalizeTextKey,
} from './check-i18n-html.mjs';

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
const DOM_ATTRS = new Set(['placeholder', 'aria-label', 'title', 'alt', 'label', 'data-label']);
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

function unescapeRegexSource(src) {
  return src.replace(/\\([.()[\]{}+*?^$|/\\])/g, '$1').toLowerCase();
}

function isCoveredByPortal(raw, exact, translateText) {
  const key = normalizeTextKey(raw);
  return Object.hasOwn(exact, key) || translateText(key) !== key;
}

export function scanScriptAst(ts, code, fileLabel, lineOffset, exact, patterns, translateText) {
  const sf = ts.createSourceFile(fileLabel, code, ts.ScriptTarget.ESNext, true, ts.ScriptKind.TS);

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

  function templateIsCovered(tmpl, localStringMaps) {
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
      if (!templateIsCovered(expr, localStringMaps)) {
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
