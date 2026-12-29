/**
 * Client-side Norwegian/English search normalisation, offline scenario search,
 * help-article search (with bilingual synonym expansion and graceful multi-word
 * fallback), and help-article frontmatter parsing.
 */

import type { KontohjelpScenario } from '../api';
import { OFFLINE_SCENARIOS } from './offline_data';
import type { HelpArticleMeta, ParsedHelpArticle } from './types';

/** Unambiguous English filler words skipped when substantive search terms exist. */
const ENGLISH_STOP_WORDS = new Set([
  'about',
  'also',
  'and',
  'are',
  'based',
  'can',
  'could',
  'does',
  'from',
  'have',
  'here',
  'how',
  'into',
  'more',
  'much',
  'must',
  'need',
  'our',
  'should',
  'some',
  'support',
  'system',
  'that',
  'the',
  'their',
  'them',
  'there',
  'they',
  'this',
  'use',
  'used',
  'using',
  'want',
  'what',
  'when',
  'where',
  'which',
  'with',
  'would',
  'your',
]);

/** Bidirectional EN/NB token synonyms (already folded via `normalizeNorwegianSearch`). */
const BILINGUAL_SYNONYMS: Record<string, readonly string[]> = {
  uk: ['storbritannia', 'foreign', 'cross', 'utland', 'gbp'],
  britain: ['storbritannia', 'uk', 'foreign', 'utland'],
  british: ['storbritannia', 'uk', 'foreign', 'utland'],
  storbritannia: ['uk', 'gbp', 'foreign', 'utland'],
  gbp: ['currency', 'foreign', 'valuta', 'utland', 'uk'],
  eur: ['currency', 'foreign', 'valuta', 'utland'],
  usd: ['currency', 'foreign', 'valuta', 'utland'],
  foreign: ['utland', 'utenlandsk', 'cross', 'currency'],
  abroad: ['utland', 'utenlandsk', 'foreign', 'cross'],
  international: ['utland', 'utenlandsk', 'foreign', 'cross'],
  utland: ['foreign', 'cross', 'international', 'export'],
  utenlandsk: ['foreign', 'cross', 'international'],
  freelance: ['freelancer', 'consultant', 'frilanser', 'konsulent', 'supplier'],
  freelancer: ['freelance', 'consultant', 'frilanser', 'konsulent'],
  freelancers: ['freelance', 'consultant', 'frilanser', 'konsulent'],
  contractor: ['consultant', 'freelance', 'konsulent', 'supplier'],
  contractors: ['consultant', 'freelance', 'konsulent', 'supplier'],
  consultant: ['konsulent', 'freelance', 'frilanser', 'supplier'],
  consultants: ['konsulent', 'freelance', 'frilanser', 'supplier'],
  frilanser: ['freelance', 'consultant', 'konsulent'],
  konsulent: ['consultant', 'freelance', 'frilanser'],
  supplier: ['leverandor', 'vendor', 'bill'],
  suppliers: ['leverandor', 'supplier', 'vendor'],
  leverandor: ['supplier', 'vendor'],
  customer: ['kunde', 'client'],
  customers: ['kunde', 'customer', 'client'],
  kunde: ['customer', 'client'],
  invoice: ['faktura', 'billing'],
  invoices: ['faktura', 'invoice', 'billing'],
  invoicing: ['faktura', 'invoice', 'billing'],
  faktura: ['invoice', 'billing'],
  export: ['eksport', 'utforsel', 'foreign'],
  eksport: ['export', 'utforsel', 'foreign'],
  utforsel: ['export', 'eksport', 'foreign'],
  reverse: ['omvendt', 'snudd'],
  omvendt: ['reverse', 'charge'],
  vat: ['mva', 'merverdiavgift'],
  mva: ['vat'],
  return: ['melding', 'mva', 'mva-melding', 'skattemelding'],
  nok: ['kr'],
  ehf: ['faktura', 'peppol', 'invoice'],
  currency: ['valuta', 'fx'],
  valuta: ['currency', 'fx'],
  fx: ['valuta', 'currency'],
  payment: ['betaling', 'psd2', 'pain001'],
  payments: ['betaling', 'payment', 'psd2'],
  betaling: ['payment'],
  payroll: ['lonn', 'amelding'],
  salary: ['lonn', 'payroll'],
  lonn: ['payroll', 'salary'],
  credit: ['kreditnota'],
  kreditnota: ['credit'],
  dividend: ['utbytte'],
  dividends: ['utbytte', 'dividend'],
  utbytte: ['dividend'],
  software: ['programvare', 'lisens', 'saas', 'abonnement'],
  overtime: ['overtid', 'overtidsmat'],
  meals: ['mat', 'overtidsmat', 'bevertning', 'diett'],
  home: ['hjemmekontor', 'hjemme'],
  office: ['kontor', 'hjemmekontor', 'kontorrekvisita'],
  mileage: ['kjorebok', 'bilgodtgjorelse', 'kilometer'],
  log: ['kjorebok', 'bilgodtgjorelse'],
  travel: ['reise', 'diett'],
  reise: ['travel'],
  bank: ['psd2', 'camt', 'pain001', 'iban'],
  swift: ['iban', 'bic', 'psd2', 'pain001'],
  iban: ['bic', 'swift', 'foreign', 'cross'],
};

/** Fold Norwegian characters to ASCII variants so client-side search matches æ/ø/å and ae/oe/aa. */
export function normalizeNorwegianSearch(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/(\d)\s+(?=\d{3}\b)/g, '$1')
    .replace(/æ/g, 'a')
    .replace(/ø/g, 'o')
    .replace(/å/g, 'a')
    .replace(/ae/g, 'a')
    .replace(/oe/g, 'o')
    .replace(/aa/g, 'a');
}

function buildSearchGroups(query: string): string[][] {
  const norm = normalizeNorwegianSearch(query);
  if (norm === '') return [];
  const rawTokens = [...new Set(norm.split(/[^0-9a-z]+/).filter(Boolean))];
  if (rawTokens.length === 0) return [];
  const substantive = rawTokens.filter((tok) => !ENGLISH_STOP_WORDS.has(tok));
  const active = substantive.length > 0 ? substantive : rawTokens;
  return active.map((tok) => {
    const syns = BILINGUAL_SYNONYMS[tok];
    return syns ? [tok, ...syns] : [tok];
  });
}

function matchesVariantInBlob(variant: string, blob: string, words: readonly string[]): boolean {
  if (variant.length < 3 && !/^\d+$/.test(variant)) {
    return words.includes(variant);
  }
  return blob.includes(variant);
}

export function searchOfflineScenarios(query: string): KontohjelpScenario[] {
  const groups = buildSearchGroups(query);
  if (groups.length === 0) return [...OFFLINE_SCENARIOS];

  const scored: Array<{ matched: number; scenario: KontohjelpScenario }> = [];
  for (const scenario of OFFLINE_SCENARIOS) {
    const blob = normalizeNorwegianSearch(
      [
        scenario.title,
        scenario.recommended_account,
        scenario.recommended_account_name,
        scenario.summary,
        scenario.vat_rule,
        ...scenario.keywords,
        ...scenario.alternative_accounts.map((a) => `${a.number} ${a.description}`),
      ].join(' '),
    );
    const words = blob.split(/[^0-9a-z]+/).filter(Boolean);
    let matched = 0;
    for (const group of groups) {
      if (group.some((variant) => matchesVariantInBlob(variant, blob, words))) {
        matched += 1;
      }
    }
    if (matched > 0) {
      scored.push({ matched, scenario });
    }
  }

  const exact = scored.filter((item) => item.matched === groups.length);
  if (exact.length > 0) return exact.map((item) => item.scenario);
  if (groups.length >= 2) {
    const minNeeded = Math.max(2, Math.ceil(groups.length * 0.5));
    return scored
      .filter((item) => item.matched >= Math.min(minNeeded, groups.length))
      .sort((a, b) => b.matched - a.matched)
      .map((item) => item.scenario);
  }
  return [];
}

export function searchHelpArticles(
  articles: readonly HelpArticleMeta[],
  query: string,
): HelpArticleMeta[] {
  const groups = buildSearchGroups(query);
  if (groups.length === 0) return [...articles];

  const exact: Array<{ score: number; article: HelpArticleMeta }> = [];
  const partial: Array<{ matched: number; score: number; article: HelpArticleMeta }> = [];

  for (const article of articles) {
    const title = normalizeNorwegianSearch(article.title);
    const desc = normalizeNorwegianSearch(article.description);
    const area = normalizeNorwegianSearch(
      `${article.areaLabel} ${article.area} ${article.pages.join(' ')}`,
    );
    const titleWords = title.split(/[^0-9a-z]+/).filter(Boolean);
    const descWords = desc.split(/[^0-9a-z]+/).filter(Boolean);
    const areaWords = area.split(/[^0-9a-z]+/).filter(Boolean);

    let score = 0;
    let matched = 0;
    for (const group of groups) {
      let best = 0;
      for (const variant of group) {
        if (matchesVariantInBlob(variant, title, titleWords)) best = Math.max(best, 100);
        if (matchesVariantInBlob(variant, desc, descWords)) best = Math.max(best, 60);
        if (matchesVariantInBlob(variant, area, areaWords)) best = Math.max(best, 40);
      }
      if (best > 0) {
        matched += 1;
        score += best;
      }
    }
    if (matched === groups.length) {
      exact.push({ score, article });
    } else if (matched > 0) {
      partial.push({ matched, score, article });
    }
  }

  if (exact.length > 0) {
    exact.sort((a, b) => b.score - a.score || a.article.title.localeCompare(b.article.title, 'nb'));
    return exact.map((entry) => entry.article);
  }

  // Graceful fallback for natural-language multi-word queries where not every
  // word appears verbatim in one article's frontmatter.
  if (groups.length >= 2) {
    const minNeeded = groups.length >= 3 ? Math.max(2, Math.ceil(groups.length * 0.4)) : 1;
    const ranked = partial
      .filter((entry) => entry.matched >= minNeeded && entry.score >= 60)
      .sort(
        (a, b) =>
          b.matched - a.matched ||
          b.score - a.score ||
          a.article.title.localeCompare(b.article.title, 'nb'),
      );
    return ranked.slice(0, 12).map((entry) => entry.article);
  }

  return [];
}

/** Parse the single-line `---` frontmatter block used by every help article in docs/agents/help/. */
export function parseHelpFrontmatter(raw: string): ParsedHelpArticle {
  const lines = raw.replace(/\r\n/g, '\n').split('\n');
  let title = '';
  let description = '';
  let pages: string[] = [];
  let skill: string | null = null;
  let bodyStart = 0;

  if (lines[0]?.trim() === '---') {
    for (let i = 1; i < lines.length; i += 1) {
      const line = lines[i] ?? '';
      if (line.trim() === '---') {
        bodyStart = i + 1;
        break;
      }
      const colon = line.indexOf(':');
      if (colon > 0 && !line.startsWith(' ') && !line.startsWith('\t')) {
        const key = line.slice(0, colon).trim();
        const value = line.slice(colon + 1).trim();
        if (key === 'title') title = value;
        else if (key === 'description') description = value;
        else if (key === 'pages') pages = value.split(/\s+/).filter(Boolean);
        else if (key === 'skill') skill = value || null;
      }
    }
  }

  return {
    title,
    description,
    pages,
    skill,
    body: lines.slice(bodyStart).join('\n').trim(),
  };
}
