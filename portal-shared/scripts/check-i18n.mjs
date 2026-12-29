/**
 * Shared portal English i18n coverage runner.
 *
 * 1. Built HTML scan: reads `dist/client/**\/*.html` using the same
 *    normalization, skip-tag, and attribute rules as `src/lib/i18n.ts` and
 *    fails if any visible Norwegian string or translatable attribute is missing
 *    from `EN_EXACT` / `EN_PATTERNS`.
 * 2. Script DOM sink scan: parses `<script>` blocks in `src/**\/*.astro`,
 *    DOM sinks in `src/lib/**\/*.ts`, and shared runtime modules under
 *    `portal-shared/*.ts` with TypeScript's AST.
 */

import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { extractScriptsFromAstro, extractStringsFromHtml } from './check-i18n-html.mjs';
import { scanScriptAst } from './check-i18n-script.mjs';

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

async function loadI18nModule(ts, fullPath) {
  const opts = { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } };
  const sharedDir = resolve(dirname(fullPath), '..', '..', '..', 'portal-shared');
  const sharedI18nOut = ts.transpileModule(
    readFileSync(join(sharedDir, 'i18n.ts'), 'utf8'),
    opts,
  ).outputText;
  const sharedI18nUrl = `data:text/javascript;base64,${Buffer.from(sharedI18nOut, 'utf8').toString('base64')}`;

  const sharedDictSrc = readFileSync(join(sharedDir, 'i18n_en.ts'), 'utf8').replace(
    /from\s*['"]\.\/i18n['"]/g,
    `from '${sharedI18nUrl}'`,
  );
  const sharedDictOut = ts.transpileModule(sharedDictSrc, opts).outputText;
  const sharedDictUrl = `data:text/javascript;base64,${Buffer.from(sharedDictOut, 'utf8').toString('base64')}`;

  const dictSrc = readFileSync(join(dirname(fullPath), 'i18n_en.ts'), 'utf8').replace(
    /from\s*['"]\.\.\/\.\.\/\.\.\/portal-shared\/i18n_en['"]/g,
    `from '${sharedDictUrl}'`,
  );
  const dictOut = ts.transpileModule(dictSrc, opts).outputText;
  const dictUrl = `data:text/javascript;base64,${Buffer.from(dictOut, 'utf8').toString('base64')}`;

  const src = readFileSync(fullPath, 'utf8')
    .replace(
      /import\s*\{[^}]*\}\s*from\s*['"]\.\/clienterrors['"];?/g,
      'const reportUnexpectedError = () => {};',
    )
    .replace(/from\s*['"]\.\/i18n_en['"]/g, `from '${dictUrl}'`)
    .replace(/from\s*['"]\.\.\/\.\.\/\.\.\/portal-shared\/i18n['"]/g, `from '${sharedI18nUrl}'`);
  const out = ts.transpileModule(src, opts).outputText;
  return await import(`data:text/javascript;base64,${Buffer.from(out, 'utf8').toString('base64')}`);
}

const SHARED_RUNTIME_SKIP = new Set(['worker.ts', 'sast_check.ts', 'i18n.ts', 'i18n_en.ts']);

function walkSharedRuntime(dir) {
  const results = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'scripts' || entry.name === 'styles') continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...walkSharedRuntime(full));
    } else if (entry.isFile()) {
      results.push(full);
    }
  }
  return results;
}

function scanPortalScripts(ts, rootDir, exact, patterns, translateText) {
  const srcDir = join(rootDir, 'src');
  const findings = [];
  let totalChecked = 0;

  for (const file of walk(srcDir)) {
    const rel = relative(rootDir, file).split(sep).join('/');
    if (file.endsWith('.astro')) {
      for (const blk of extractScriptsFromAstro(readFileSync(file, 'utf8'))) {
        const res = scanScriptAst(ts, blk.body, rel, blk.lineOffset, exact, patterns, translateText);
        totalChecked += res.checkedCount;
        findings.push(...res.findings);
      }
    } else if (
      file.endsWith('.ts') &&
      !file.endsWith('.test.ts') &&
      !rel.endsWith('/i18n.ts') &&
      !rel.endsWith('/i18n_en.ts')
    ) {
      const res = scanScriptAst(ts, readFileSync(file, 'utf8'), rel, 0, exact, patterns, translateText);
      totalChecked += res.checkedCount;
      findings.push(...res.findings);
    }
  }

  const sharedDir = resolve(rootDir, '..', 'portal-shared');
  if (existsSync(sharedDir)) {
    for (const full of walkSharedRuntime(sharedDir)) {
      const relFromShared = relative(sharedDir, full).split(sep).join('/');
      if (SHARED_RUNTIME_SKIP.has(relFromShared) || full.endsWith('.test.ts')) continue;
      const rel = `../portal-shared/${relFromShared}`;
      if (full.endsWith('.astro')) {
        for (const blk of extractScriptsFromAstro(readFileSync(full, 'utf8'))) {
          const res = scanScriptAst(
            ts,
            blk.body,
            rel,
            blk.lineOffset,
            exact,
            patterns,
            translateText,
          );
          totalChecked += res.checkedCount;
          findings.push(...res.findings);
        }
      } else if (full.endsWith('.ts')) {
        const res = scanScriptAst(
          ts,
          readFileSync(full, 'utf8'),
          rel,
          0,
          exact,
          patterns,
          translateText,
        );
        totalChecked += res.checkedCount;
        findings.push(...res.findings);
      }
    }
  }

  return { findings, totalChecked };
}

export async function runPortalI18nCheck({ ts, rootDir, portalLabel, portalSlug }) {
  const distDir = join(rootDir, 'dist', 'client');
  if (!existsSync(distDir)) {
    console.error(`Missing ${distDir}. Run \`pnpm build\` first.`);
    process.exit(1);
  }

  const mod = await loadI18nModule(ts, join(rootDir, 'src', 'lib', 'i18n.ts'));
  const { EN_EXACT, EN_PATTERNS, translateText } = mod;

  const htmlFiles = walk(distDir).filter((f) => f.endsWith('.html'));
  const allStrings = new Map();
  for (const file of htmlFiles) {
    const rel = relative(distDir, file).split(sep).join('/');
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
    ts,
    rootDir,
    EN_EXACT,
    EN_PATTERNS,
    translateText,
  );

  const total = allStrings.size;
  const coveredCount = total - missing.length;
  console.log(
    `${portalLabel} English i18n check: ${coveredCount} / ${total} HTML covered (missing: ${missing.length}), ${scriptChecked - scriptMissing.length} / ${scriptChecked} script sinks covered (missing: ${scriptMissing.length})`,
  );
  if (missing.length > 0 || scriptMissing.length > 0) {
    if (missing.length > 0) {
      console.error(`FAIL: Missing English HTML translations in ${portalSlug}/src/lib/i18n.ts:`);
      for (const { s, firstFile } of missing) {
        console.error(`  - ${firstFile}: ${JSON.stringify(s)}`);
      }
    }
    if (scriptMissing.length > 0) {
      console.error(`FAIL: Untranslated <script> / src/lib DOM sink string(s) in ${portalSlug}/:`);
      for (const f of scriptMissing) {
        console.error(`  - ${f.file}:${f.line} [${f.sink}]: ${JSON.stringify(f.text)}`);
      }
    }
    process.exit(1);
  }
}
