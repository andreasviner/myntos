/**
 * Static AST SAST guardrails for `timelister.myntos.no`.
 *
 * Ensures zero raw HTML / script-execution sinks (`innerHTML`, `outerHTML`,
 * `insertAdjacentHTML`, `set:html`, `eval`, `new Function`, `document.write`)
 * exist anywhere in runtime `timelister/src` TS/JS or Astro `<script>` blocks.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const PORTAL_SRC = resolve(LIB_DIR, '..');
const PORTAL_ROOT = resolve(PORTAL_SRC, '..');

const FORBIDDEN_PROPS = new Set([
  'innerHTML',
  'outerHTML',
  'insertAdjacentHTML',
  'dangerouslySetInnerHTML',
]);
const FORBIDDEN_DOC_CALLS = new Set(['write', 'writeln']);

function walkRuntimeFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === 'dist' || entry.name === '.astro') {
      continue;
    }
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkRuntimeFiles(full));
    } else if (
      entry.isFile() &&
      (/\.(?:[cm]?ts|[cm]?js)$/.test(entry.name) || entry.name.endsWith('.astro')) &&
      !entry.name.endsWith('.test.ts') &&
      !entry.name.endsWith('.d.ts')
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

describe('timelister SAST guardrails', () => {
  it('forbids raw HTML and dynamic code execution sinks across all runtime timelister/src files', () => {
    const violations: string[] = [];
    const scanCode = (rel: string, code: string): void => {
      const sf = ts.createSourceFile(rel, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
      const visit = (node: ts.Node): void => {
        if (ts.isPropertyAccessExpression(node) && FORBIDDEN_PROPS.has(node.name.text)) {
          const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
          violations.push(`${rel}:${line + 1}: forbidden property .${node.name.text}`);
        }
        if (
          ts.isNewExpression(node) &&
          ts.isIdentifier(node.expression) &&
          node.expression.text === 'Function'
        ) {
          const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
          violations.push(`${rel}:${line + 1}: forbidden new Function()`);
        }
        if (ts.isCallExpression(node)) {
          if (ts.isIdentifier(node.expression) && node.expression.text === 'eval') {
            const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
            violations.push(`${rel}:${line + 1}: forbidden eval()`);
          }
          if (
            ts.isPropertyAccessExpression(node.expression) &&
            node.expression.expression.getText(sf) === 'document' &&
            FORBIDDEN_DOC_CALLS.has(node.expression.name.text)
          ) {
            const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
            violations.push(`${rel}:${line + 1}: forbidden document.${node.expression.name.text}()`);
          }
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
    };

    for (const filePath of walkRuntimeFiles(PORTAL_SRC)) {
      const raw = readFileSync(filePath, 'utf8');
      const rel = relative(PORTAL_ROOT, filePath);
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
    expect(violations).toEqual([]);
  });
});
