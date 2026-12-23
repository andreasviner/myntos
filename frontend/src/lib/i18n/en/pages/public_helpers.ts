/**
 * Shared English formatting helpers and reusable patterns across public route bundles.
 */

import type { PatternRule } from '../../types';

export const NB_MONTHS: Readonly<Record<string, string>> = {
  januar: 'January',
  februar: 'February',
  mars: 'March',
  april: 'April',
  mai: 'May',
  juni: 'June',
  juli: 'July',
  august: 'August',
  september: 'September',
  oktober: 'October',
  november: 'November',
  desember: 'December',
};

export const PLAN_NAMES: Readonly<Record<string, string>> = {
  'KI Start': 'AI Start',
  'KI Pluss': 'AI Plus',
  'KI Pro': 'AI Pro',
  'KI Ekspert': 'AI Expert',
};

export const QUOTA_LABELS: Readonly<Record<string, string>> = {
  'Standard ukekvote': 'Standard weekly quota',
  '5× ukekvote': '5× weekly quota',
  '15× ukekvote': '15× weekly quota',
  '80× ukekvote': '80× weekly quota',
};

export function enPlan(name: string): string {
  return PLAN_NAMES[name] ?? name;
}

export function enDay(day: string): string {
  return day.replace(
    /(\d{1,2})\.\s+(januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember)/gi,
    (_m, d: string, mon: string) => `${d} ${NB_MONTHS[mon.toLowerCase()] ?? mon}`,
  );
}

export function enKr(amount: string): string {
  const cleaned = amount
    .trim()
    .replace(/\s*kr$/i, '')
    .replace(/\s+/g, ',')
    .replace(/,(\d{2})$/, '.$1');
  return `NOK ${cleaned}`;
}

export function enLevels(list: string): string {
  return list.replace(/\bog\b/g, 'and');
}

export function enDeliveryLower(label: string): string {
  const map: Readonly<Record<string, string>> = {
    'sending feilet (PDF klar her)': 'delivery failed (PDF ready here)',
    'levert som EHF': 'delivered via EHF',
    'sendt som EHF': 'sent via EHF',
    'sendt på e-post': 'sent by email',
    'klar for nedlasting': 'ready to download',
  };
  return map[label] ?? label;
}

export function translateNbLongDate(day: string, month: string, year: string): string {
  const enMonth = NB_MONTHS[month.toLowerCase()] ?? month;
  return `${day} ${enMonth} ${year}`;
}

export const KR_AMOUNT_PATTERN: PatternRule = {
  pattern: /^(\d+(?:[\s\u00a0]\d{3})*(?:,\d+)?)\s*kr$/,
  replace: (_match: string, amount: string) => {
    const [whole = '', dec] = amount.trim().split(',');
    const enWhole = whole.replace(/[\s\u00a0]+/g, ',');
    return dec !== undefined ? `NOK ${enWhole}.${dec}` : `NOK ${enWhole}`;
  },
};

export const GEO_DATE_PATTERNS: readonly PatternRule[] = [
  {
    pattern:
      /^Prisene er hentet fra (.+) sine egne sider (\d{1,2})\.\s+([a-zæøå]+)\s+(\d{4})\. Priser endrer seg, så sjekk kildene før du bestemmer deg: de er alltid ferskere enn vi er\.$/,
    replace: (_m, vendor, d, mon, y) =>
      `Prices are taken from ${vendor}'s own pages on ${translateNbLongDate(d, mon, y)}. Prices change, so check the sources before deciding: they are always fresher than we are.`,
  },
  {
    pattern: /^\.\s*Prisene er kontrollert (\d{1,2})\.\s+([a-zæøå]+)\s+(\d{4})\.$/,
    replace: (_m, d, mon, y) => `. Prices were verified on ${translateNbLongDate(d, mon, y)}.`,
  },
  {
    pattern: /^Oppdatert (\d{1,2})\.\s+([a-zæøå]+)\s+(\d{4})$/,
    replace: (_m, d, mon, y) => `Updated ${translateNbLongDate(d, mon, y)}`,
  },
];

export const COMPARE_LINK_PATTERNS: readonly PatternRule[] = [
  { pattern: /^Myntos mot (.+)$/, replace: "Myntos vs. $1" },
  { pattern: /^Myntos og (.+) sammenlignet$/, replace: "Myntos and $1 compared" },
];
