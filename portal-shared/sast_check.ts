/**
 * Shared static AST SAST scanner used by `ansatt` and `timelister` guardrail tests.
 *
 * Ensures zero raw HTML / script-execution sinks (`innerHTML`, `outerHTML`,
 * `insertAdjacentHTML`, `set:html`, `eval`, `new Function`, `document.write`)
 * exist anywhere in runtime portal TS/JS, Astro `<script>` blocks, or shared
 * `portal-shared/` modules.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import type * as TsApi from 'typescript';

const FORBIDDEN_PROPS = new Set([
  'innerHTML',
  'outerHTML',
  'insertAdjacentHTML',
  'dangerouslySetInnerHTML',
  'srcdoc',
  'createContextualFragment',
  'setHTMLUnsafe',
  'parseHTMLUnsafe',
]);
const FORBIDDEN_DOC_CALLS = new Set(['write', 'writeln']);
const FORBIDDEN_GLOBAL_EVAL_CALLS = new Set(['eval', 'Function']);
const GLOBAL_RECEIVERS = new Set(['window', 'globalThis', 'self']);

function walkRuntimeFiles(dir: string, skipSubdirs: ReadonlySet<string>): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (
      entry.name === 'node_modules' ||
      entry.name === 'dist' ||
      entry.name === '.astro' ||
      skipSubdirs.has(entry.name)
    ) {
      continue;
    }
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkRuntimeFiles(full, skipSubdirs));
    } else if (
      entry.isFile() &&
      (/\.(?:[cm]?ts|[cm]?js)$/.test(entry.name) || entry.name.endsWith('.astro')) &&
      !entry.name.endsWith('.test.ts') &&
      !entry.name.endsWith('.d.ts') &&
      entry.name !== 'sast_check.ts'
    ) {
      results.push(full);
    }
  }
  return results;
}

function extractAstroScripts(raw: string): string[] {
  const blocks: string[] = [];
  const lower = raw.toLowerCase();
  let cursor = 0;
  while (cursor < lower.length) {
    const open = lower.indexOf('<script', cursor);
    if (open === -1) break;
    const afterName = lower[open + 7];
    if (
      afterName !== '>' &&
      afterName !== ' ' &&
      afterName !== '\t' &&
      afterName !== '\n' &&
      afterName !== '\r'
    ) {
      cursor = open + 7;
      continue;
    }
    const tagEnd = lower.indexOf('>', open + 7);
    if (tagEnd === -1) break;
    const close = lower.indexOf('</script', tagEnd + 1);
    if (close === -1) break;
    const openTag = lower.slice(open, tagEnd + 1);
    const isJsonScript =
      openTag.includes('application/ld+json') || openTag.includes('application/json');
    if (!isJsonScript) {
      blocks.push(raw.slice(tagEnd + 1, close));
    }
    cursor = close + 8;
  }
  return blocks;
}

export function findUnsafeRuntimeSinks(
  ts: typeof TsApi,
  roots: { dir: string; baseDir: string; skipSubdirs?: readonly string[] }[],
): string[] {
  const violations: string[] = [];

  const scanCode = (rel: string, code: string): void => {
    const sf = ts.createSourceFile(rel, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
    const getStaticAccessName = (
      node: TsApi.PropertyAccessExpression | TsApi.ElementAccessExpression,
    ): string | null => {
      if (ts.isPropertyAccessExpression(node)) return node.name.text;
      if (ts.isStringLiteralLike(node.argumentExpression)) return node.argumentExpression.text;
      return null;
    };
    const visit = (node: TsApi.Node): void => {
      if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) {
        const propName = getStaticAccessName(node);
        if (propName !== null && FORBIDDEN_PROPS.has(propName)) {
          const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
          violations.push(`${rel}:${line + 1}: forbidden property .${propName}`);
        }
      }
      if (ts.isNewExpression(node)) {
        if (ts.isIdentifier(node.expression) && node.expression.text === 'Function') {
          const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
          violations.push(`${rel}:${line + 1}: forbidden new Function()`);
        } else if (
          ts.isPropertyAccessExpression(node.expression) ||
          ts.isElementAccessExpression(node.expression)
        ) {
          const recv = node.expression.expression.getText(sf);
          const propName = getStaticAccessName(node.expression);
          if (GLOBAL_RECEIVERS.has(recv) && propName === 'Function') {
            const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
            violations.push(`${rel}:${line + 1}: forbidden new ${recv}.Function()`);
          }
        }
      }
      if (ts.isCallExpression(node)) {
        if (ts.isIdentifier(node.expression) && FORBIDDEN_GLOBAL_EVAL_CALLS.has(node.expression.text)) {
          const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
          violations.push(`${rel}:${line + 1}: forbidden ${node.expression.text}()`);
        }
        if (
          ts.isPropertyAccessExpression(node.expression) ||
          ts.isElementAccessExpression(node.expression)
        ) {
          const recv = node.expression.expression.getText(sf);
          const propName = getStaticAccessName(node.expression);
          if (recv === 'document' && propName !== null && FORBIDDEN_DOC_CALLS.has(propName)) {
            const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
            violations.push(`${rel}:${line + 1}: forbidden document.${propName}()`);
          }
          if (
            GLOBAL_RECEIVERS.has(recv) &&
            propName !== null &&
            FORBIDDEN_GLOBAL_EVAL_CALLS.has(propName)
          ) {
            const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
            violations.push(`${rel}:${line + 1}: forbidden ${recv}.${propName}()`);
          }
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(sf);
  };

  for (const { dir, baseDir, skipSubdirs } of roots) {
    const skip = new Set(skipSubdirs ?? []);
    for (const filePath of walkRuntimeFiles(dir, skip)) {
      const raw = readFileSync(filePath, 'utf8');
      const rel = relative(baseDir, filePath);
      if (filePath.endsWith('.astro')) {
        if (/\bset:html\b/.test(raw)) {
          violations.push(`${rel}: forbidden Astro set:html directive`);
        }
        extractAstroScripts(raw).forEach((code, idx) => {
          scanCode(`${rel}#script${idx + 1}`, code);
        });
      } else {
        scanCode(rel, raw);
      }
    }
  }

  return violations;
}
