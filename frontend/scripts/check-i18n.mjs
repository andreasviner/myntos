/**
 * Audit and extract English UI translation coverage across the built frontend.
 *
 * Usage:
 *   node --experimental-strip-types scripts/check-i18n.mjs
 *   node --experimental-strip-types scripts/check-i18n.mjs --extract /tmp/out
 *   node --experimental-strip-types scripts/check-i18n.mjs --strict
 *
 * Reads `dist/client/**\/*.html` (produced by `pnpm build`) using the exact same
 * normalization, skip-tag, and attribute rules as `src/lib/i18n.ts`, then checks
 * every visible static text node, `<title>`, `<template>`, and UI attribute
 * against `src/lib/i18n/en/common.ts` + the route's `src/lib/i18n/en/pages/*.ts`
 * bundle.
 */

import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const DIST = join(ROOT, 'dist', 'client');

const SKIP_TAGS = new Set([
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

function bundleForPath(pathname) {
  const path = !pathname || pathname === '/' ? '/' : pathname.endsWith('/') ? pathname : `${pathname}/`;
  if (path === '/about/' || /^\/google[0-9a-f]+\.html\/?$/.test(path)) return null;
  if (
    path === '/' ||
    path === '/funksjoner/' ||
    path === '/gratis-regnskapsprogram/' ||
    path === '/priser/' ||
    path === '/planer/' ||
    path === '/bankpriser/' ||
    path === '/ki/about/' ||
    path === '/ki/selvhosting/' ||
    path === '/selvhosting/' ||
    path === '/datadeling/' ||
    path === '/personvern/' ||
    path === '/databehandleravtale/' ||
    path === '/sikkerhet/' ||
    path === '/status/' ||
    path === '/vilkar/' ||
    path === '/ansvar/' ||
    path === '/tilbakemelding/' ||
    path === '/404/' ||
    path === '/404.html/' ||
    path.startsWith('/kom-i-gang/') ||
    path.startsWith('/ordbok/') ||
    path.startsWith('/regnskapsprogram/') ||
    path.startsWith('/sammenlign/')
  ) {
    return 'public';
  }
  if (
    path === '/logg-inn/' ||
    path === '/registrer/' ||
    path === '/registrert/' ||
    path === '/glemt-passord/' ||
    path === '/nytt-passord/' ||
    path === '/bekreft-epost/' ||
    path === '/bytt-til-epost/' ||
    path === '/fullfor-registrering/' ||
    path === '/invitasjon/' ||
    path === '/konto/' ||
    path === '/oauth-godkjenn/'
  ) {
    return 'auth_account';
  }
  if (
    path === '/nytt-selskap/' ||
    path === '/organisasjon/' ||
    path === '/slett-selskap/' ||
    path === '/klienter/' ||
    path === '/byraa/' ||
    path === '/utvikler/' ||
    path === '/webhooks/' ||
    path === '/api/' ||
    path === '/drift/' ||
    path === '/godkjenning/' ||
    path === '/kontohjelp/'
  ) {
    return 'company_admin';
  }
  if (
    path === '/kontantstrom/' ||
    path === '/bilag/' ||
    path === '/manuelt-bilag/' ||
    path === '/regnskap/' ||
    path === '/kontoplan/' ||
    path === '/avdelinger/' ||
    path === '/perioder/' ||
    path === '/periodisering/' ||
    path === '/anlegg/' ||
    path === '/avstemming/' ||
    path === '/inngaende-balanse/' ||
    path === '/tidligere-program/'
  ) {
    return 'bookkeeping';
  }
  if (
    path === '/faktura/' ||
    path === '/tilbud/' ||
    path === '/massefakturering/' ||
    path === '/vis-dokument/' ||
    path === '/parter/' ||
    path === '/produkter/' ||
    path === '/innkommende/' ||
    path === '/leverandorfaktura/' ||
    path === '/attestering/' ||
    path === '/autopost/'
  ) {
    return 'invoicing_sales';
  }
  if (
    path === '/bank/' ||
    path === '/betalinger/' ||
    path === '/firmakort/' ||
    path === '/oppgjor/' ||
    path === '/budsjett/' ||
    path === '/likviditet/' ||
    path === '/laan/' ||
    path === '/verdipapirer/'
  ) {
    return 'bank_finance';
  }
  if (
    path === '/mva/' ||
    path === '/mva-justeringer/' ||
    path === '/toll-og-mva/' ||
    path === '/skattemelding/' ||
    path === '/arsavslutning/' ||
    path === '/aksjonaer/' ||
    path === '/aarsregnskap/' ||
    path === '/saft/' ||
    path === '/frister/' ||
    path === '/meldinger/' ||
    path === '/buskap/' ||
    path === '/private-uttak/'
  ) {
    return 'tax_yearend';
  }
  if (
    path === '/lonn/' ||
    path === '/amelding/' ||
    path === '/min-lonn/' ||
    path === '/reise/' ||
    path === '/timer/' ||
    path === '/timelister/' ||
    path === '/fravaer/' ||
    path === '/vaktplan/' ||
    path === '/hr/'
  ) {
    return 'payroll_hr';
  }
  if (
    path === '/analyse/' ||
    path === '/ki/' ||
    path === '/crm/' ||
    path === '/lager/' ||
    path === '/avtaler/' ||
    path === '/forening/' ||
    path === '/klimaregnskap/' ||
    path === '/konsern/' ||
    path === '/avvikling/'
  ) {
    return 'ai_extended';
  }
  return 'UNMAPPED';
}

const NEUTRAL_EXACT = new Set([
  'Myntos',
  'Myntos AS',
  'Lindeman Technologies',
  'BankID',
  'ID-porten',
  'Altinn',
  'Altinn 3',
  'Skatteetaten',
  'Brønnøysundregistrene',
  'Enhetsregisteret',
  'Regnskapsregisteret',
  'NAV',
  'Peppol',
  'EHF',
  'EHF 3.0',
  'SAF-T',
  'SAF-T Financial',
  'NS 4102',
  'KID',
  'OCR',
  'PSD2',
  'SEPA',
  'IBAN',
  'BIC',
  'SWIFT',
  'NOK',
  'EUR',
  'USD',
  'GBP',
  'SEK',
  'DKK',
  'PDF',
  'CSV',
  'XML',
  'JSON',
  'ZIP',
  'PNG',
  'JPG',
  'JPEG',
  'API',
  'MCP',
  'OAuth',
  'OAuth 2.0',
  'PKCE',
  'WebAuthn',
  'TOTP',
  '2FA',
  'SMS',
  'HTTPS',
  'TLS',
  'SHA-256',
  'HDMI',
  'OK',
  'EN',
  'NO',
  'NB',
  'AS',
  'ENK',
  'ANS',
  'DA',
  'NUF',
  'SA',
  'B2B',
  'B2C',
  'CRM',
  'HR',
  'ERP',
  'ESG',
  'CO2',
  'CO2e',
  'CO₂',
  'CO₂e',
  'FIFO',
  'WIP',
  'AML',
  'KYC',
  'GRFS',
  'OSS',
  'VOEC',
  'OTP',
  'AGA',
  'RF-1086',
  'RR-0002',
  'RF-1321',
  'A02',
  'A03',
  'A07',
  'A-melding',
  'pain.001',
  'camt.053',
  'camt.054',
  'Google',
  'Microsoft',
  'Apple',
  'GitHub',
  'Claude',
  'ChatGPT',
  'OpenAI',
  'Anthropic',
  'Mistral',
  'Gemini',
  'Ollama',
  'LM Studio',
  'vLLM',
  'Løynd',
  'Mollie',
  'Vipps',
  'Stripe',
  'Klarna',
  'Zettle',
  'SumUp',
  'Shopify',
  'WooCommerce',
  'Fiken',
  'Tripletex',
  'PowerOffice Go',
  'PowerOffice',
  'Conta',
  '24SevenOffice',
  'Visma',
  'Visma eAccounting',
  'Gratisregnskap.no',
  'Regnio',
  'Unimicro',
  'DNB',
  'Nordea',
  'SpareBank 1',
  'Handelsbanken',
  'Folio',
  'Sbanken',
  'Danske Bank',
  'Cultura Bank',
  'Bulder',
  'Excel',
  'Google Authenticator',
  '1Password',
  'Bitwarden',
  'OpenAPI 3.1',
  'Elastic License 2.0',
  'Medium',
  'Smart',
  'Ultra',
  'Pro',
  'Basic',
  'Standard',
  'Scope 1',
  'Scope 2',
  'Scope 3',
  'ISO 20022',
  'GDPR',
  'EU',
  'Oslo',
  'About Myntos (in English)',
  'Send',
  'Status',
  'Type',
  'Bank',
  'April',
  'August',
  'September',
  'November',
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Nov',
  'Scenario',
  'ISIN',
  'GET',
  'POST',
  'PUT',
  'PATCH',
  'DELETE',
  'cURL',
  'Webhooks',
  'Idempotency-Key',
  'PKCE S256',
  'JSON-RPC 2.0',
  'HTTP 202',
  '(HMAC-SHA256)',
  'OpenAPI ↗',
  'OpenAPI 3.1 JSON ↗',
  'TypeScript / fetch',
  'Python / httpx',
  'Løynd on-prem ↗',
  'myntos_op_…',
  'llms.txt',
  'loynd.no/developers ↗',
  'ansatt.myntos.no',
  'timelister.myntos.no',
  '/faktura/',
  'KID/OCR',
  'GBAT10',
  '0 km',
  'sending',
  'EUR (euro)',
  'Idura',
  'Ademico Software',
  'Cloudflare',
  'Google Cloud (Vertex AI)',
  'Mollie (Mollie B.V.)',
  'Google, Microsoft',
  'Microsoft 365 / Outlook',
  'imap.domeneshop.no',
  'Google API Services User Data Policy',
  'BN Bank',
  'SpareBank 1 Nord-Norge',
  'SpareBank 1 SMN',
  'SpareBank 1 Østlandet',
  'SpareBank 1 Sør-Norge',
  'Landkreditt Bank',
  'Lunar Business',
  'Lunar Business.',
  'Sparebanken Norge',
]);

function isNeutralText(text) {
  if (!text) return true;
  if (NEUTRAL_EXACT.has(text)) return true;
  // Pure punctuation, numbers, currency amounts, dates, codes, arrows, shortcuts, symbols
  if (!/[a-zA-ZæøåÆØÅ]/.test(text)) return true;
  if (text.length <= 2 && /^[A-Z0-9§+%#?×\-\u2013\u2014·]+$/i.test(text) && !['KI', 'Ny', 'Ja', 'Av', 'På', 'Ut', 'År', 'Må', 'Se', 'Gi'].includes(text)) {
    return true;
  }
  if (/^https?:\/\//i.test(text) || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text)) return true;
  // Domain / URL path segments (e.g. `bnbank.no/`, `prisliste-bedrift`, `no/`)
  if (/^[a-z0-9-]+(?:\.[a-z]{2,})\/$/i.test(text) || /^[a-z0-9-]+\/$/i.test(text)) return true;
  if (/^[\d\s.,+\-\u2013\u2014/%()×:kr]+$/i.test(text)) return true;
  if (/^(?:19|20)\d{2}(?:[-\u2013\u2014](?:19|20)?\d{2})?$/.test(text)) return true;
  if (/^\d{4}\s*[-\u2013\u2014]\s*\d{4}$/.test(text)) return true;
  // Pure example placeholders like "912 345 678", "1234.56.78901", "NO912345678MVA"
  if (/^(?:NO)?\d[\d\s.\-/]+(?:MVA)?$/.test(text)) return true;
  return false;
}

function extractStringsFromHtml(html) {
  const strings = new Set();

  // 1. <title>
  const titleMatch = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(html);
  if (titleMatch) {
    const t = normalizeTextKey(decodeHtml(titleMatch[1]));
    if (!isNeutralText(t)) strings.add(t);
  }

  // 2. Body walk with tag stack
  const bodyMatch = /<body\b[^>]*>([\s\S]*)<\/body>/i.exec(html);
  if (!bodyMatch) return strings;
  const body = bodyMatch[1];

  const tokenRe = /<!--[\s\S]*?-->|<\/?([a-zA-Z][a-zA-Z0-9:-]*)(\s[^<>]*?)?\/?>|([^<]+)/g;
  const skipStack = []; // booleans: true if this element or ancestor is skipped
  let match;
  while ((match = tokenRe.exec(body)) !== null) {
    const full = match[0];
    if (full.startsWith('<!--')) continue;

    if (match[3] !== undefined) {
      // Text node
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
    const hasNoTranslateAttr = /\b(?:data-no-translate|data-session-company|data-session-name)\b/.test(
      attrsRaw,
    );
    const selfSkipped = parentSkipped || SKIP_TAGS.has(tag) || hasNoTranslateAttr;
    const attrsSkipped =
      parentSkipped ||
      hasNoTranslateAttr ||
      (SKIP_TAGS.has(tag) && tag !== 'textarea');

    if (!attrsSkipped && attrsRaw) {
      for (const attrName of TRANSLATABLE_ATTRS) {
        const attrRe = new RegExp(`\\b${attrName}\\s*=\\s*"([^"]*)"`, 'i');
        const am = attrRe.exec(attrsRaw);
        if (am) {
          const val = normalizeTextKey(decodeHtml(am[1]));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
      if (tag === 'optgroup') {
        const lm = /\blabel\s*=\s*"([^"]*)"/i.exec(attrsRaw);
        if (lm) {
          const val = normalizeTextKey(decodeHtml(lm[1]));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
      if (tag === 'input' && /\btype\s*=\s*"(?:submit|button)"/i.test(attrsRaw)) {
        const vm = /\bvalue\s*=\s*"([^"]*)"/i.exec(attrsRaw);
        if (vm) {
          const val = normalizeTextKey(decodeHtml(vm[1]));
          if (!isNeutralText(val)) strings.add(val);
        }
      }
    }

    if (!isSelfClosing) {
      skipStack.push(selfSkipped);
    }
  }

  return strings;
}

function translateText(raw, bundle) {
  const key = normalizeTextKey(raw);
  if (key === '') return raw;
  const direct = bundle.exact[key];
  if (direct !== undefined) return direct;

  const punctMatch = /^([\s\S]+?)([:!?…]|\s*…|\s*→|\s*↗)$/.exec(key);
  if (punctMatch !== null) {
    const [, stem = '', suffix = ''] = punctMatch;
    const stemHit = bundle.exact[stem.trim()];
    if (stemHit !== undefined) return `${stemHit}${suffix}`;
  }

  const arrowMatch = /^(←\s*)([\s\S]+)$/.exec(key);
  if (arrowMatch !== null) {
    const [, prefix = '', rest = ''] = arrowMatch;
    const restHit = bundle.exact[rest.trim()];
    if (restHit !== undefined) return `${prefix}${restHit}`;
  }

  if (bundle.patterns) {
    for (const rule of bundle.patterns) {
      if (rule.pattern.test(key)) {
        const replaced =
          typeof rule.replace === 'function'
            ? key.replace(rule.pattern, rule.replace)
            : key.replace(rule.pattern, rule.replace);
        if (replaced !== key) return replaced;
      }
    }
  }
  return raw;
}

function isCovered(raw, bundle) {
  const key = normalizeTextKey(raw);
  if (Object.prototype.hasOwnProperty.call(bundle.exact, key)) return true;
  return translateText(raw, bundle) !== raw;
}

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    return statSync(p).isDirectory() ? walk(p) : [p];
  });
}

function urlPathOf(file) {
  const rel = relative(DIST, file).split(sep).join('/');
  if (rel === 'index.html') return '/';
  if (rel.endsWith('/index.html')) return `/${rel.slice(0, -'index.html'.length)}`;
  return `/${rel}`;
}

async function transpileToDataUrl(fullPath) {
  let src = readFileSync(fullPath, 'utf8');
  // Resolve relative local module imports (e.g. `./public_core`) so composite
  // bundles work inside standalone data: URL imports without external bundlers.
  const dir = dirname(fullPath);
  const importMatches = [...src.matchAll(/from\s+['"](\.[^'"]+)['"]/g)];
  for (const m of importMatches) {
    const spec = m[1];
    if (spec.includes('types')) continue;
    const candidate = spec.endsWith('.ts') ? join(dir, spec) : join(dir, `${spec}.ts`);
    if (existsSync(candidate)) {
      const subUrl = await transpileToDataUrl(candidate);
      src = src.replace(m[0], `from '${subUrl}'`);
    }
  }
  const transpiled = ts.transpileModule(src, {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
  });
  return `data:text/javascript;base64,${Buffer.from(transpiled.outputText, 'utf8').toString('base64')}`;
}

async function loadBundle(relPath) {
  const full = join(ROOT, 'src', 'lib', 'i18n', 'en', relPath);
  const url = await transpileToDataUrl(full);
  const mod = await import(url);
  return mod.default ?? mod.EN_COMMON;
}

async function main() {
  if (!existsSync(DIST)) {
    console.error(`Missing ${DIST}. Run \`pnpm build\` first.`);
    process.exit(1);
  }

  const args = process.argv.slice(2);
  const extractIdx = args.indexOf('--extract');
  const extractDir = extractIdx >= 0 ? args[extractIdx + 1] : null;
  const strict = args.includes('--strict');

  const common = await loadBundle('common.ts');
  const bundleNames = [
    'public',
    'auth_account',
    'company_admin',
    'bookkeeping',
    'invoicing_sales',
    'bank_finance',
    'tax_yearend',
    'payroll_hr',
    'ai_extended',
  ];
  const bundles = {};
  for (const name of bundleNames) {
    const pageBundle = await loadBundle(`pages/${name}.ts`);
    bundles[name] = {
      exact: { ...common.exact, ...pageBundle.exact },
      patterns: [...(pageBundle.patterns ?? []), ...(common.patterns ?? [])],
    };
  }

  const htmlFiles = walk(DIST).filter((f) => f.endsWith('.html'));
  const unmappedRoutes = [];
  /** @type {Record<string, Map<string, Set<string>>>} */
  const bundleStrings = Object.fromEntries(bundleNames.map((n) => [n, new Map()]));
  const stringBundles = new Map(); // str -> Set<bundleName>

  for (const file of htmlFiles) {
    const urlPath = urlPathOf(file);
    const bName = bundleForPath(urlPath);
    if (bName === null) continue; // /about/
    if (bName === 'UNMAPPED') {
      unmappedRoutes.push(urlPath);
      continue;
    }
    const html = readFileSync(file, 'utf8');
    const extracted = extractStringsFromHtml(html);
    const map = bundleStrings[bName];
    for (const s of extracted) {
      if (!map.has(s)) map.set(s, new Set());
      map.get(s).add(urlPath);
      if (!stringBundles.has(s)) stringBundles.set(s, new Set());
      stringBundles.get(s).add(bName);
    }
  }

  if (unmappedRoutes.length > 0) {
    console.error('Unmapped routes (add to src/lib/i18n/en/routes.ts):', unmappedRoutes);
    process.exit(1);
  }

  let totalUnique = 0;
  let totalTranslated = 0;
  const missingCommon = [];
  const missingByBundle = Object.fromEntries(bundleNames.map((n) => [n, {}]));

  // Check shared strings (in 2+ bundles) first
  for (const [s, bSet] of stringBundles.entries()) {
    if (bSet.size >= 2) {
      const translated = isCovered(s, common);
      if (!translated) {
        // Also check if all containing bundles cover it
        const coveredEverywhere = [...bSet].every((bn) => isCovered(s, bundles[bn]));
        if (!coveredEverywhere) missingCommon.push(s);
      }
    }
  }

  console.log('\nMyntos English i18n Coverage Audit (built HTML):');
  console.log('------------------------------------------------');
  for (const bName of bundleNames) {
    const map = bundleStrings[bName];
    const b = bundles[bName];
    let covered = 0;
    const missing = {};
    for (const [s, pages] of map.entries()) {
      const hit = isCovered(s, b);
      if (hit) {
        covered += 1;
      } else {
        const firstPage = [...pages].sort()[0];
        if (!missing[firstPage]) missing[firstPage] = [];
        missing[firstPage].push(s);
      }
    }
    const total = map.size;
    totalUnique += total;
    totalTranslated += covered;
    const pct = total === 0 ? 100 : (covered / total) * 100;
    console.log(
      `  ${bName.padEnd(17)} ${String(covered).padStart(4)} / ${String(total).padStart(4)} (${pct.toFixed(1).padStart(5)}%)  missing: ${total - covered}`,
    );
    missingByBundle[bName] = missing;
  }

  const overallPct = totalUnique === 0 ? 100 : (totalTranslated / totalUnique) * 100;
  console.log('------------------------------------------------');
  console.log(
    `  TOTAL             ${String(totalTranslated).padStart(4)} / ${String(totalUnique).padStart(4)} (${overallPct.toFixed(1).padStart(5)}%)  shared-missing: ${missingCommon.length}`,
  );

  if (extractDir) {
    mkdirSync(extractDir, { recursive: true });
    writeFileSync(
      join(extractDir, 'common_missing.json'),
      JSON.stringify(missingCommon.sort(), null, 2),
      'utf8',
    );
    const commonSet = new Set(missingCommon);
    for (const bName of bundleNames) {
      const filtered = {};
      for (const [page, list] of Object.entries(missingByBundle[bName])) {
        const unique = list.filter((s) => !commonSet.has(s));
        if (unique.length > 0) filtered[page] = unique;
      }
      writeFileSync(
        join(extractDir, `${bName}_missing.json`),
        JSON.stringify(filtered, null, 2),
        'utf8',
      );
    }
    console.log(`\nExtracted untranslated string inventories to ${extractDir}`);
  }

  if (strict && (totalTranslated < totalUnique || missingCommon.length > 0)) {
    console.error(
      `\nFAIL: ${totalUnique - totalTranslated} untranslated string(s) and ${missingCommon.length} shared-missing string(s) remain (100% required).`,
    );
    if (missingCommon.length > 0) {
      console.error('  Add to src/lib/i18n/en/common.ts (used across multiple bundles):');
      for (const s of missingCommon.sort()) console.error(`    - ${JSON.stringify(s)}`);
    }
    const commonSet = new Set(missingCommon);
    for (const bName of bundleNames) {
      for (const [page, list] of Object.entries(missingByBundle[bName])) {
        const unique = list.filter((s) => !commonSet.has(s));
        if (unique.length > 0) {
          console.error(`  Add to src/lib/i18n/en/pages/${bName}.ts (${page}):`);
          for (const s of unique) console.error(`    - ${JSON.stringify(s)}`);
        }
      }
    }
    process.exit(1);
  }
}

await main();
