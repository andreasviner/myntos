/**
 * Audit and extract English UI translation coverage across the built frontend
 * and dynamic `<script>` / `src/lib/*.ts` DOM sinks.
 *
 * Usage:
 *   node scripts/check-i18n.mjs
 *   node scripts/check-i18n.mjs --extract /tmp/out
 *   node scripts/check-i18n.mjs --strict
 *
 * 1. Built HTML scan: reads `dist/client/**\/*.html` (produced by `pnpm build`)
 *    using the exact same normalization, skip-tag, and attribute rules as
 *    `src/lib/i18n.ts`, checking every visible static text node, `<title>`,
 *    `<template>`, and UI attribute against `common.ts` + the route's
 *    `pages/*.ts` bundle.
 * 2. Script DOM sink scan: parses `<script>` blocks in `src/pages/**\/*.astro`,
 *    `src/components/**\/*.astro`, `src/layouts/**\/*.astro`, and direct DOM
 *    sinks in `src/lib/**\/*.ts` with TypeScript's AST, verifying that user-
 *    visible string literals and Norwegian template literals assigned to DOM
 *    sinks (including via local helpers) are either wrapped in `t(nb, en)` /
 *    `isEnglish()` or covered by the target bundle.
 */

import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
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
    path === '/betalte-tillegg/' ||
    path === '/planer/' ||
    path === '/bankpriser/' ||
    path === '/kid-og-ocr/' ||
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
    path.startsWith('/kalkulator/') ||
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
    path === '/frigjor-epost/' ||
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
    path === '/dokumentarkiv/' ||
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

// ============================================================================
// AST `<script>` and `src/lib/*.ts` DOM sink scanner
// ============================================================================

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
const DOM_ATTRS = new Set(['placeholder', 'aria-label', 'title', 'alt', 'label']);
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

function templateIsCovered(tmpl, bundle, localStringMaps) {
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

function scanScriptAst(code, fileLabel, lineOffset, bundle) {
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
        } else if (
          (fnName === 'createLoaderElement' || fnName === 'createMascotElement') &&
          node.arguments.length >= 1
        ) {
          const opt = unwrapExpr(node.arguments[0]);
          if (ts.isObjectLiteralExpression(opt)) {
            for (const prop of opt.properties) {
              if (
                ts.isPropertyAssignment(prop) &&
                ts.isIdentifier(prop.name) &&
                (prop.name.text === 'label' || prop.name.text === 'alt')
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
      if (!templateIsCovered(expr, bundle, localStringMaps)) {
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

function extractScriptsFromAstro(astroSource) {
  const blocks = [];
  const re = /<script\b([^>]*)>([\s\S]*?)<\/script>/gi;
  let m;
  while ((m = re.exec(astroSource)) !== null) {
    const attrs = m[1] ?? '';
    const body = m[2] ?? '';
    if (/type\s*=\s*["']application\/ld\+json["']/i.test(attrs)) continue;
    if (!body.trim()) continue;
    const prefix = astroSource.slice(0, m.index + m[0].indexOf('>') + 1);
    blocks.push({ body, lineOffset: prefix.split('\n').length - 1 });
  }
  return blocks;
}

function scanAllScripts(common, bundles) {
  const libBundles = new Map();
  const libDir = join(ROOT, 'src', 'lib');

  function recordImports(srcText, fromDir, bName) {
    for (const m of srcText.matchAll(/from\s+['"](\.[^'"]+)['"]/g)) {
      const target = resolve(fromDir, m[1].endsWith('.ts') ? m[1] : `${m[1]}.ts`);
      if (target.startsWith(libDir + sep) && existsSync(target)) {
        if (!libBundles.has(target)) libBundles.set(target, new Set());
        libBundles.get(target).add(bName);
      }
    }
  }

  const findings = [];
  let totalChecked = 0;

  const pagesDir = join(ROOT, 'src', 'pages');
  for (const file of walk(pagesDir).filter((f) => f.endsWith('.astro'))) {
    const rel = relative(pagesDir, file).split(sep).join('/');
    const bName = bundleForPath(astroPageToUrl(rel));
    if (bName === null || bName === 'UNMAPPED') continue;
    const src = readFileSync(file, 'utf8');
    recordImports(src, dirname(file), bName);
    for (const blk of extractScriptsFromAstro(src)) {
      const res = scanScriptAst(blk.body, `src/pages/${rel}`, blk.lineOffset, bundles[bName]);
      totalChecked += res.checkedCount;
      for (const f of res.findings) findings.push({ ...f, bundle: bName });
    }
  }

  for (const sub of ['components', 'layouts']) {
    const dir = join(ROOT, 'src', sub);
    if (!existsSync(dir)) continue;
    for (const file of walk(dir).filter((f) => f.endsWith('.astro'))) {
      const rel = relative(dir, file).split(sep).join('/');
      const src = readFileSync(file, 'utf8');
      recordImports(src, dirname(file), 'common');
      for (const blk of extractScriptsFromAstro(src)) {
        const res = scanScriptAst(blk.body, `src/${sub}/${rel}`, blk.lineOffset, common);
        totalChecked += res.checkedCount;
        for (const f of res.findings) findings.push({ ...f, bundle: 'common' });
      }
    }
  }

  // Propagate lib -> lib imports so transitive shared helpers are checked against common.ts
  for (let pass = 0; pass < 4; pass++) {
    for (const [libFile, bSet] of [...libBundles.entries()]) {
      const src = readFileSync(libFile, 'utf8');
      for (const bName of bSet) recordImports(src, dirname(libFile), bName);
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
    const res = scanScriptAst(readFileSync(file, 'utf8'), `src/lib/${rel}`, 0, targetBundle);
    totalChecked += res.checkedCount;
    for (const f of res.findings) findings.push({ ...f, bundle: targetName });
  }

  return { findings, totalChecked };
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

  // Static AST scan of `<script>` blocks and `src/lib/*.ts` DOM sinks
  const { findings: scriptMissing, totalChecked: scriptChecked } = scanAllScripts(common, bundles);
  console.log(
    `  SCRIPT SINKS      ${String(scriptChecked - scriptMissing.length).padStart(4)} / ${String(scriptChecked).padStart(4)}  missing: ${scriptMissing.length}`,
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

  if (strict && (totalTranslated < totalUnique || missingCommon.length > 0 || scriptMissing.length > 0)) {
    console.error(
      `\nFAIL: ${totalUnique - totalTranslated} untranslated HTML string(s), ${missingCommon.length} shared-missing string(s), and ${scriptMissing.length} untranslated <script> DOM string(s) remain (100% required).`,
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
    if (scriptMissing.length > 0) {
      console.error('  Untranslated <script> / src/lib DOM sink string(s) (wrap in t(nb, en) or add to bundle):');
      for (const f of scriptMissing) {
        const target =
          f.bundle === 'common' ? 'src/lib/i18n/en/common.ts' : `src/lib/i18n/en/pages/${f.bundle}.ts`;
        console.error(`    - ${f.file}:${f.line} [${f.sink} -> ${target}]: ${JSON.stringify(f.text)}`);
      }
    }
    process.exit(1);
  }
}

await main();
