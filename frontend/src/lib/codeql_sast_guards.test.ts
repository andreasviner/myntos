/**
 * Static AST and runtime guardrails preventing past frontend CodeQL SAST alert
 * classes (`js/xss-through-dom`, DOM-based XSS via markdown links) from returning.
 */

import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';

import { renderMarkdown, safeInternalMarkdownHref } from './kichat';

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(LIB_DIR, '../../..');

const CODEQL_SCAN_ROOTS = [
  resolve(REPO_ROOT, 'frontend', 'src'),
  resolve(REPO_ROOT, 'frontend', 'scripts'),
  resolve(REPO_ROOT, 'ansatt', 'src'),
  resolve(REPO_ROOT, 'ansatt', 'scripts'),
  resolve(REPO_ROOT, 'timelister', 'src'),
  resolve(REPO_ROOT, 'timelister', 'scripts'),
  resolve(REPO_ROOT, 'portal-shared'),
] as const;

function walkSourceFiles(dir: string, includeAstro = false): string[] {
  if (!existsSync(dir)) return [];
  const results: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === 'dist' || entry.name === '.astro') {
      continue;
    }
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkSourceFiles(full, includeAstro));
    } else if (
      entry.isFile() &&
      (/\.(?:[cm]?ts|[cm]?js)$/.test(entry.name) || (includeAstro && entry.name.endsWith('.astro')))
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

function extractStaticRegex(node: ts.Expression): { source: string; flags: string } | null {
  if (ts.isRegularExpressionLiteral(node)) {
    const lastSlash = node.text.lastIndexOf('/');
    if (lastSlash <= 0) return null;
    return {
      source: node.text.slice(1, lastSlash),
      flags: node.text.slice(lastSlash + 1),
    };
  }
  if (
    (ts.isNewExpression(node) || ts.isCallExpression(node)) &&
    ts.isIdentifier(node.expression) &&
    node.expression.text === 'RegExp' &&
    node.arguments &&
    node.arguments.length > 0 &&
    ts.isStringLiteralLike(node.arguments[0]!)
  ) {
    const flagsArg = node.arguments[1];
    return {
      source: node.arguments[0]!.text,
      flags: flagsArg && ts.isStringLiteralLike(flagsArg) ? flagsArg.text : '',
    };
  }
  return null;
}

function isFixpointSelfReplaceLoop(call: ts.CallExpression): boolean {
  if (!ts.isPropertyAccessExpression(call.expression)) return false;
  if (!ts.isIdentifier(call.expression.expression)) return false;
  const receiver = call.expression.expression.text;
  let assignedBack = false;
  let cur: ts.Node | undefined = call.parent;
  while (cur) {
    if (
      ts.isBinaryExpression(cur) &&
      cur.operatorToken.kind === ts.SyntaxKind.EqualsToken &&
      ts.isIdentifier(cur.left) &&
      cur.left.text === receiver
    ) {
      assignedBack = true;
    }
    if (
      assignedBack &&
      (ts.isWhileStatement(cur) || ts.isDoStatement(cur) || ts.isForStatement(cur))
    ) {
      return true;
    }
    if (ts.isFunctionLike(cur)) break;
    cur = cur.parent;
  }
  return false;
}

const HTML_ELEMENT_PREFIXES = ['<script', '<iframe', '<style', '<scrip', '<cript'] as const;
const HTML_ELEMENT_PROBES = [
  '<script>x</script>',
  '<script>',
  '<iframe src=x>',
  '<style>x</style>',
  '<scrip>',
  '<cript>',
] as const;
const HTML_COMMENT_PROBES = ['<!-- -->', '<!--', '<!--x-->'] as const;
const PATH_TRAVERSAL_PROBES = ['../', '/..', '/../'] as const;
const HTML_ATTR_PROBES = [
  'onclick',
  'onerror',
  'onload',
  'ng-bind',
  'ng:bind',
  'data-ng-bind',
  'x-ng-bind',
] as const;

/**
 * Mirrors CodeQL's `js/incomplete-multi-character-sanitization` query
 * (`IncompleteMultiCharacterSanitizationQuery.qll`): flags single-pass empty
 * replacements whose regex matches a multi-character dangerous prefix.
 */
function detectIncompleteMultiCharSanitization(source: string, flags: string): string | null {
  let re: RegExp;
  try {
    re = new RegExp(source, flags.replace(/[gy]/g, ''));
  } catch {
    return null;
  }

  if (source.includes('<')) {
    for (const probe of HTML_ELEMENT_PROBES) {
      const m = re.exec(`x${probe}x`);
      if (m) {
        const lower = m[0].toLowerCase();
        const hit = HTML_ELEMENT_PREFIXES.find((prefix) => lower.startsWith(prefix));
        if (hit !== undefined) return `HTML element prefix ${hit}`;
      }
    }
    for (const probe of HTML_COMMENT_PROBES) {
      const m = re.exec(`x${probe}x`);
      if (m && m[0].startsWith('<!--')) {
        return 'HTML comment prefix <!--';
      }
    }
  }

  if (source.includes('.') && source.includes('/')) {
    for (const probe of PATH_TRAVERSAL_PROBES) {
      const m = re.exec(`x${probe}x`);
      if (m && (m[0].startsWith('../') || m[0].startsWith('/..'))) {
        return `path traversal prefix ${m[0].slice(0, 3)}`;
      }
    }
  }

  if (/(?:on|ng[-:])/i.test(source)) {
    for (const probe of HTML_ATTR_PROBES) {
      const m = re.exec(` ${probe} `);
      if (m && m[0].toLowerCase().includes(probe)) {
        return `HTML attribute prefix ${probe}`;
      }
    }
  }

  return null;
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

  it('keeps user prompt text completely isolated from renderMarkdown in the shared conversation', () => {
    const userMessage = parseTsFile('chat_user_message.ts');
    const userMessageText = userMessage.getText(userMessage);
    expect(userMessageText).not.toContain('renderMarkdown');
    expect(userMessageText).not.toContain('kichat');
    expect(userMessageText).toContain('.textContent =');

    // `ask` receives DOM text from the box and draws it with `createUserMessage`,
    // which only hands it on to the `textContent` builder above.
    const conversation = parseTsFile('ki_conversation/conversation.ts');
    expect(conversation.getText(conversation)).not.toContain('renderMarkdown');
    const userFn = findFunctionDeclaration(conversation, 'createUserMessage');
    expect(userFn).toBeDefined();
    expect(collectCallNames(userFn!)).toEqual(['createUserChatMessageElement']);
    const mount = findFunctionDeclaration(conversation, 'mountConversation');
    const ask = findFunctionDeclaration(conversation, 'ask');
    expect(mount).toBeDefined();
    expect(ask).toBeDefined();
    expect(collectCallNames(ask!)).toContain('createUserMessage');

    // The assistant's builder is never given a message a person wrote.
    const saved = findFunctionDeclaration(conversation, 'show');
    expect(saved!.getText(conversation)).toContain("message.role === 'user'");
    const assistant = findFunctionDeclaration(
      parseTsFile('ki_conversation/message.ts'),
      'createAssistantMessage',
    );
    expect(assistant).toBeDefined();
    expect(collectCallNames(assistant!)).toContain('renderMarkdown');
  });

  it('has every KI conversation go through the shared module, and none render messages itself', () => {
    for (const path of [
      'ki_chat_page.ts',
      'helpdrawer.ts',
      'analyse_page/talk.ts',
      'kontohjelp_page/main.ts',
    ]) {
      const source = readFileSync(resolve(LIB_DIR, path), 'utf8');
      expect(source, path).toContain('mountConversation(');
      expect(source, path).not.toContain('streamKiChatMessage');
      expect(source, path).not.toMatch(/\brenderMarkdown\b/);
    }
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

  it('forbids HTML dangerous-tag regexes across all portals, scripts, and Astro blocks (prevents CodeQL js/bad-tag-filter)', () => {
    // CodeQL flags `<script>...</script>` (and similar HTML-tag regexes) even inside
    // Vitest files and build scripts. Scan every JS/TS file and Astro script block
    // across all 3 portals and portal-shared via TypeScript AST.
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
    const scanText = (rel: string, code: string): void => {
      if (hasDangerousTagPattern(code) === null) return;
      const sf = ts.createSourceFile(rel, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
      const visit = (node: ts.Node): void => {
        let pattern: string | null = null;
        if (ts.isRegularExpressionLiteral(node)) {
          pattern = node.text;
        } else if (
          (ts.isNewExpression(node) || ts.isCallExpression(node)) &&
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
    };

    for (const rootDir of CODEQL_SCAN_ROOTS) {
      for (const filePath of walkSourceFiles(rootDir, true)) {
        const text = readFileSync(filePath, 'utf8');
        const rel = relative(REPO_ROOT, filePath);
        if (filePath.endsWith('.astro')) {
          extractAstroScripts(text).forEach((code, idx) => {
            scanText(`${rel}#script${idx + 1}`, code);
          });
        } else {
          scanText(rel, text);
        }
      }
    }
    expect(violations).toEqual([]);
  });

  it('catches known CodeQL js/incomplete-multi-character-sanitization patterns', () => {
    expect(detectIncompleteMultiCharSanitization('<[^>]*>', 'g')).toContain('<script');
    expect(detectIncompleteMultiCharSanitization('<[^>]+>', 'g')).toContain('<script');
    expect(detectIncompleteMultiCharSanitization('<!--|--!?>', 'g')).toContain('<!--');
    expect(detectIncompleteMultiCharSanitization('\\.\\.\\/', 'g')).toContain('../');
    expect(detectIncompleteMultiCharSanitization('on[a-z]+', 'gi')).toContain('onclick');
    expect(detectIncompleteMultiCharSanitization('data-ng-[a-z-]+', 'gi')).toContain('data-ng-bind');

    // Safe single-character removals, anchored trims, and non-dangerous regexes stay allowed.
    expect(detectIncompleteMultiCharSanitization('["<>|:*?]', 'g')).toBeNull();
    expect(detectIncompleteMultiCharSanitization('^\\.+', 'g')).toBeNull();
    expect(detectIncompleteMultiCharSanitization('\\r\\n', 'g')).toBeNull();
    expect(detectIncompleteMultiCharSanitization('^\\s+|\\s+$', 'g')).toBeNull();
  });

  it('forbids incomplete multi-character sanitization regexes across all portals and scripts (prevents CodeQL js/incomplete-multi-character-sanitization)', () => {
    // CodeQL flags single-pass `.replace(re, '')` (including in tests and scripts)
    // whenever `re` removes multi-character HTML tags, comments, path traversal
    // segments, or event/Angular attribute prefixes without a fixpoint loop.
    const violations: string[] = [];
    const scanText = (rel: string, code: string): void => {
      if (!code.includes('.replace')) return;
      const sf = ts.createSourceFile(rel, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
      const visit = (node: ts.Node): void => {
        if (
          ts.isCallExpression(node) &&
          ts.isPropertyAccessExpression(node.expression) &&
          (node.expression.name.text === 'replace' || node.expression.name.text === 'replaceAll') &&
          node.arguments.length >= 2
        ) {
          const replacement = node.arguments[1]!;
          if (ts.isStringLiteralLike(replacement) && replacement.text === '') {
            const parsed = extractStaticRegex(node.arguments[0]!);
            if (parsed !== null && !isFixpointSelfReplaceLoop(node)) {
              const reason = detectIncompleteMultiCharSanitization(parsed.source, parsed.flags);
              if (reason !== null) {
                const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
                violations.push(
                  `${rel}:${line + 1}: single-pass .${node.expression.name.text}(/${parsed.source}/${parsed.flags}, '') removes ${reason} (triggers CodeQL js/incomplete-multi-character-sanitization)`,
                );
              }
            }
          }
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
    };

    for (const rootDir of CODEQL_SCAN_ROOTS) {
      for (const filePath of walkSourceFiles(rootDir, true)) {
        const text = readFileSync(filePath, 'utf8');
        const rel = relative(REPO_ROOT, filePath);
        if (filePath.endsWith('.astro')) {
          extractAstroScripts(text).forEach((code, idx) => {
            scanText(`${rel}#script${idx + 1}`, code);
          });
        } else {
          scanText(rel, text);
        }
      }
    }
    expect(violations).toEqual([]);
  });

  it('forbids raw HTML/script execution sinks across all runtime frontend/src TS and Astro scripts', () => {
    const forbiddenProps = new Set([
      'innerHTML',
      'outerHTML',
      'insertAdjacentHTML',
      'dangerouslySetInnerHTML',
    ]);
    const forbiddenCalls = new Set(['eval', 'write', 'writeln']);

    const walkRuntimeFiles = (dir: string): string[] => {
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
    };

    const frontendSrc = resolve(LIB_DIR, '..');
    const candidatePattern =
      /\b(?:innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML|eval|Function|write|writeln)\b|\\u/;
    const violations: string[] = [];
    const scanCode = (rel: string, code: string): void => {
      if (!candidatePattern.test(code)) return;
      const sf = ts.createSourceFile(rel, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
      const visit = (node: ts.Node): void => {
        if (ts.isPropertyAccessExpression(node) && forbiddenProps.has(node.name.text)) {
          const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
          violations.push(`${rel}:${line + 1}: forbidden property .${node.name.text}`);
        }
        if (ts.isNewExpression(node) && ts.isIdentifier(node.expression) && node.expression.text === 'Function') {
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
            forbiddenCalls.has(node.expression.name.text)
          ) {
            const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf));
            violations.push(`${rel}:${line + 1}: forbidden document.${node.expression.name.text}()`);
          }
        }
        ts.forEachChild(node, visit);
      };
      visit(sf);
    };

    for (const filePath of walkRuntimeFiles(frontendSrc)) {
      const raw = readFileSync(filePath, 'utf8');
      const rel = relative(REPO_ROOT, filePath);
      if (filePath.endsWith('.astro')) {
        extractAstroScripts(raw).forEach((code, i) => {
          scanCode(`${rel}#script${i + 1}`, code);
        });
      } else {
        scanCode(rel, raw);
      }
    }
    expect(violations).toEqual([]);
  });
});
