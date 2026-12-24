/**
 * Static AST and runtime guardrails preventing past frontend CodeQL SAST alert
 * classes (`js/xss-through-dom`, DOM-based XSS via markdown links) from returning.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

import { renderMarkdown, safeInternalMarkdownHref } from './kichat';

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(LIB_DIR, '../../..');

function walkSourceFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === 'dist' || entry.name === '.astro') {
      continue;
    }
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkSourceFiles(full));
    } else if (entry.isFile() && /\.(?:[cm]?ts|[cm]?js)$/.test(entry.name)) {
      results.push(full);
    }
  }
  return results;
}

function parseTsFile(relPath: string): ts.SourceFile {
  const fullPath = resolve(LIB_DIR, relPath);
  const text = readFileSync(fullPath, 'utf8');
  return ts.createSourceFile(fullPath, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
}

function findFunctionDeclaration(
  root: ts.Node,
  name: string,
): ts.FunctionDeclaration | undefined {
  let found: ts.FunctionDeclaration | undefined;
  const visit = (node: ts.Node): void => {
    if (found !== undefined) return;
    if (ts.isFunctionDeclaration(node) && node.name?.text === name) {
      found = node;
      return;
    }
    ts.forEachChild(node, visit);
  };
  visit(root);
  return found;
}

function collectCallNames(root: ts.Node): string[] {
  const names: string[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node)) {
      if (ts.isIdentifier(node.expression)) {
        names.push(node.expression.text);
      } else if (ts.isPropertyAccessExpression(node.expression)) {
        names.push(node.expression.name.text);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(root);
  return names;
}

describe('CodeQL SAST guardrails for markdown rendering and chat input isolation', () => {
  it('forbids raw HTML sinks in markdown renderers (kichat.ts and kontohjelp/markdown.ts)', () => {
    const forbiddenProps = new Set([
      'innerHTML',
      'outerHTML',
      'insertAdjacentHTML',
      'dangerouslySetInnerHTML',
    ]);
    const forbiddenCalls = new Set(['eval', 'write', 'writeln']);

    for (const relPath of ['kichat.ts', 'kontohjelp/markdown.ts']) {
      const sf = parseTsFile(relPath);
      const violations: string[] = [];
      const visit = (node: ts.Node): void => {
        if (ts.isPropertyAccessExpression(node) && forbiddenProps.has(node.name.text)) {
          violations.push(`${relPath}: forbidden property access .${node.name.text}`);
        }
        if (ts.isCallExpression(node)) {
          if (ts.isIdentifier(node.expression) && forbiddenCalls.has(node.expression.text)) {
            violations.push(`${relPath}: forbidden call ${node.expression.text}()`);
          }
          if (
            ts.isPropertyAccessExpression(node.expression) &&
            node.expression.expression.getText(sf) === 'document' &&
            forbiddenCalls.has(node.expression.name.text)
          ) {
            violations.push(`${relPath}: forbidden call document.${node.expression.name.text}()`);
          }
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
      expect(violations).toEqual([]);
    }
  });

  it('guards every anchor href assignment in kichat.ts with a literal leading slash after validation', () => {
    const sf = parseTsFile('kichat.ts');
    const appendInline = findFunctionDeclaration(sf, 'appendInline');
    expect(appendInline).toBeDefined();

    const hrefAssignments: ts.BinaryExpression[] = [];
    const visit = (node: ts.Node): void => {
      if (
        ts.isBinaryExpression(node) &&
        node.operatorToken.kind === ts.SyntaxKind.EqualsToken &&
        ts.isPropertyAccessExpression(node.left) &&
        node.left.name.text === 'href'
      ) {
        hrefAssignments.push(node);
      }
      ts.forEachChild(node, visit);
    };
    visit(sf);

    expect(hrefAssignments.length).toBeGreaterThanOrEqual(1);
    for (const assign of hrefAssignments) {
      // Right-hand side must start with a literal `/` (e.g. `/${safeHref.slice(1)}`),
      // ensuring CodeQL sees a safe relative prefix and no scheme can ever be injected.
      const rhs = assign.right;
      const hasLiteralLeadingSlash =
        (ts.isTemplateExpression(rhs) && rhs.head.text.startsWith('/')) ||
        (ts.isStringLiteral(rhs) && rhs.text.startsWith('/') && !rhs.text.startsWith('//'));
      expect(hasLiteralLeadingSlash).toBe(true);
    }

    // appendInline itself must re-validate via safeInternalMarkdownHref before assigning href.
    expect(collectCallNames(appendInline!)).toContain('safeInternalMarkdownHref');
  });

  it('keeps user prompt text completely isolated from renderMarkdown in ki_chat_page.ts', () => {
    const sf = parseTsFile('ki_chat_page.ts');

    const userElFn = findFunctionDeclaration(sf, 'createUserMessageElement');
    expect(userElFn).toBeDefined();
    expect(collectCallNames(userElFn!)).not.toContain('renderMarkdown');
    expect(userElFn!.getText(sf)).toContain('.textContent =');

    const dispatchFn = findFunctionDeclaration(sf, 'createMessageElement');
    expect(dispatchFn).toBeDefined();
    expect(collectCallNames(dispatchFn!)).not.toContain('renderMarkdown');
    expect(collectCallNames(dispatchFn!)).toContain('createUserMessageElement');

    // sendQuestion receives DOM text from chatInput.value and must construct the
    // optimistic user message with createUserMessageElement, never createMessageElement.
    const sendQuestion = findFunctionDeclaration(sf, 'sendQuestion');
    expect(sendQuestion).toBeDefined();
    const userMessageCalls: string[] = [];
    const inspect = (node: ts.Node): void => {
      if (
        ts.isCallExpression(node) &&
        ts.isIdentifier(node.expression) &&
        node.expression.text === 'createMessageElement' &&
        node.arguments.length > 0 &&
        ts.isObjectLiteralExpression(node.arguments[0]!)
      ) {
        const argText = node.arguments[0]!.getText(sf);
        if (argText.includes("'user'") || argText.includes('"user"')) {
          userMessageCalls.push(argText);
        }
      }
      ts.forEachChild(node, inspect);
    };
    inspect(sendQuestion!);
    expect(userMessageCalls).toEqual([]);
    expect(collectCallNames(sendQuestion!)).toContain('createUserMessageElement');
  });

  it('keeps user prompt text isolated from renderMarkdown in helpdrawer.ts and kontohjelp.astro', () => {
    const userMsgSf = parseTsFile('chat_user_message.ts');
    const userMsgText = userMsgSf.getText(userMsgSf);
    expect(userMsgText).not.toContain('renderMarkdown');
    expect(userMsgText).not.toContain('kichat');
    expect(userMsgText).toContain('.textContent =');

    const helpDrawerSf = parseTsFile('helpdrawer.ts');
    const askQuestion = findFunctionDeclaration(helpDrawerSf, 'askQuestion');
    expect(askQuestion).toBeDefined();
    expect(collectCallNames(askQuestion!)).toContain('createUserChatMessageElement');
    expect(collectCallNames(askQuestion!)).not.toContain('createChatMessageEl');
    const drawerAssistantFn = findFunctionDeclaration(helpDrawerSf, 'createAssistantChatMessageEl');
    expect(drawerAssistantFn).toBeDefined();
    expect(drawerAssistantFn!.getText(helpDrawerSf)).not.toContain("msg.role === 'user'");

    const kontohjelpRaw = readFileSync(resolve(LIB_DIR, '../pages/kontohjelp.astro'), 'utf8');
    // Use plain string indexing instead of a `<script>...</script>` regex so CodeQL's
    // `js/bad-tag-filter` query never flags this test file.
    const openTag = '<script>';
    const closeTag = '</script>';
    const scriptStart = kontohjelpRaw.indexOf(openTag);
    expect(scriptStart).toBeGreaterThanOrEqual(0);
    const scriptEnd = kontohjelpRaw.indexOf(closeTag, scriptStart + openTag.length);
    expect(scriptEnd).toBeGreaterThan(scriptStart);
    const kontohjelpScript = kontohjelpRaw.slice(scriptStart + openTag.length, scriptEnd);
    const kontohjelpSf = ts.createSourceFile(
      'kontohjelp.astro.ts',
      kontohjelpScript,
      ts.ScriptTarget.Latest,
      true,
      ts.ScriptKind.TS,
    );
    const askKi = findFunctionDeclaration(kontohjelpSf, 'askKi');
    expect(askKi).toBeDefined();
    expect(collectCallNames(askKi!)).toContain('createUserChatMessageElement');
    expect(collectCallNames(askKi!)).not.toContain('createAmaMessageEl');
    const amaAssistantFn = findFunctionDeclaration(kontohjelpSf, 'createAssistantAmaMessageEl');
    expect(amaAssistantFn).toBeDefined();
    expect(amaAssistantFn!.getText(kontohjelpSf)).not.toContain("msg.role === 'user'");
  });

  it('blocks XSS, protocol-relative, external, and obfuscated URLs across renderMarkdown', () => {
    const unsafeHrefs = [
      'javascript:alert(1)',
      'JavaScript:alert(1)',
      '  javascript:alert(1)',
      '\tjavascript:alert(1)',
      'data:text/html,<script>alert(1)</script>',
      'vbscript:msgbox(1)',
      'blob:https://myntos.no/abc',
      '//evil.example/phish',
      '///evil.example/phish',
      '/\\evil.example/phish',
      'https://evil.example/mva/',
      'http://evil.example/',
      'https://myntos.no@evil.example/mva/',
      'https://myntos.no.evil.example/mva/',
      '/mva/\u0000evil',
      '/mva/\u001fevil',
      '/llms/skills/vat/SKILL.md',
      'https://myntos.no/llms/help/vat/mva.md',
      '/guide.md',
    ];

    for (const bad of unsafeHrefs) {
      expect(safeInternalMarkdownHref(bad), `expected null for ${JSON.stringify(bad)}`).toBeNull();
    }

    interface FakeNode {
      tag?: string;
      text?: string;
      className?: string;
      href?: string;
      textContent?: string;
      children: FakeNode[];
      append: (...nodes: FakeNode[]) => void;
    }
    const makeNode = (tag?: string): FakeNode => ({
      tag,
      children: [],
      append(...nodes: FakeNode[]) {
        this.children.push(...nodes);
      },
    });
    const origDocument = globalThis.document;
    globalThis.document = {
      createDocumentFragment: () => makeNode('#fragment'),
      createElement: (tag: string) => makeNode(tag),
      createTextNode: (text: string) => ({ text, children: [], append: () => {} }),
    } as unknown as Document;

    try {
      const markdown = [
        ...unsafeHrefs.map((u, idx) => `- [lenke ${idx}](${u})`),
        '',
        '**<img src=x onerror=alert(1)>** og *<svg onload=alert(1)>*',
        '',
        '1. [Gyldig](/mva/?aar=2026#termin)',
        '   - [Også gyldig](https://myntos.no/frister/)',
        '',
        '| Kolonne | Verdi |',
        '| --- | --- |',
        '| [Bad](javascript:alert(1)) | [Ok](/bilag/) |',
      ].join('\n');

      const frag = renderMarkdown(markdown) as unknown as FakeNode;
      const anchors: FakeNode[] = [];
      const tags: string[] = [];
      const walk = (node: FakeNode): void => {
        if (node.tag !== undefined) tags.push(node.tag);
        if (node.tag === 'a') anchors.push(node);
        for (const child of node.children) walk(child);
      };
      walk(frag);

      // No injected script/img/svg elements, only safe structural markdown tags.
      expect(tags).not.toContain('script');
      expect(tags).not.toContain('img');
      expect(tags).not.toContain('svg');

      // Exactly the 3 safe internal links survive, and every href starts with a single `/`.
      expect(anchors.map((a) => a.href)).toEqual(['/mva/?aar=2026#termin', '/frister/', '/bilag/']);
      for (const a of anchors) {
        expect(a.href).toMatch(/^\/(?!\/)/);
      }
    } finally {
      globalThis.document = origDocument;
    }
  });

  it('forbids HTML dangerous-tag regexes across all 3 portals (prevents CodeQL js/bad-tag-filter)', () => {
    // CodeQL flags `<script>...</script>` (and similar HTML-tag regexes) even inside
    // Vitest files. Scan every JS/TS file under frontend/src, ansatt/src, and
    // timelister/src via TypeScript AST so these never reach GitHub CodeQL.
    const dangerousTags = ['script', 'style', 'iframe', 'object', 'embed', 'applet', 'svg'];
    const hasDangerousTagPattern = (rawPattern: string): string | null => {
      const normalized = rawPattern.toLowerCase().replace(/\\\//g, '/');
      for (const tag of dangerousTags) {
        if (normalized.includes(`<${tag}`) || normalized.includes(`</${tag}`)) {
          return tag;
        }
      }
      return null;
    };

    const violations: string[] = [];
    for (const portal of ['frontend', 'ansatt', 'timelister']) {
      const srcDir = resolve(REPO_ROOT, portal, 'src');
      for (const filePath of walkSourceFiles(srcDir)) {
        const text = readFileSync(filePath, 'utf8');
        // Fast pre-filter: skip AST parsing for files that never mention any
        // dangerous tag substring at all (keeps the full 3-portal scan <50ms).
        if (hasDangerousTagPattern(text) === null) continue;
        const sf = ts.createSourceFile(filePath, text, ts.ScriptTarget.Latest, true);
        const rel = relative(REPO_ROOT, filePath);
        const visit = (node: ts.Node): void => {
          let pattern: string | null = null;
          if (ts.isRegularExpressionLiteral(node)) {
            pattern = node.text;
          } else if (
            ts.isNewExpression(node) &&
            ts.isIdentifier(node.expression) &&
            node.expression.text === 'RegExp' &&
            node.arguments &&
            node.arguments.length > 0 &&
            ts.isStringLiteralLike(node.arguments[0]!)
          ) {
            pattern = node.arguments[0]!.text;
          }
          if (pattern !== null) {
            const matchedTag = hasDangerousTagPattern(pattern);
            if (matchedTag !== null) {
              const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
              violations.push(
                `${rel}:${line + 1}: regex matches <${matchedTag}> tag (triggers CodeQL js/bad-tag-filter)`,
              );
            }
          }
          ts.forEachChild(node, visit);
        };
        visit(sf);
      }
    }
    expect(violations).toEqual([]);
  });
});
