/**
 * Shared English formatting helpers and reusable patterns across public route bundles.
 */

import type { PatternRule } from '../../types';
import { NB_MONTH_FULL, NB_MONTH_SHORT } from '../helpers';

export const NB_MONTHS: Readonly<Record<string, string>> = NB_MONTH_FULL;

export const PLAN_NAMES: Readonly<Record<string, string>> = {
  'KI Start': 'AI Start',
  'KI Pluss': 'AI Plus',
  'KI Pro': 'AI Pro',
  'KI Ekspert': 'AI Expert',
};

export const QUOTA_LABELS: Readonly<Record<string, string>> = {
  'Standard ukekvote': 'Standard weekly quota',
  '4× ukekvote': '4× weekly quota',
  '5× ukekvote': '5× weekly quota',
  '15× ukekvote': '15× weekly quota',
  '80× ukekvote': '80× weekly quota',
};

function ownLookup(dict: Readonly<Record<string, string>>, key: string): string | undefined {
  return Object.hasOwn(dict, key) ? dict[key] : undefined;
}

export function enPlan(name: string): string {
  return ownLookup(PLAN_NAMES, name) ?? name;
}

export function enDay(day: string): string {
  return day.replace(
    /(\d{1,2})\.\s+(januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember|jan\.?|feb\.?|mar\.?|apr\.?|jun\.?|jul\.?|aug\.?|sep\.?|okt\.?|nov\.?|des\.?)(?=$|[\s,.)])/gi,
    (_m, d: string, mon: string) => {
      const lower = mon.toLowerCase();
      const enMon =
        ownLookup(NB_MONTHS, lower) ??
        ownLookup(NB_MONTH_SHORT, lower.replace(/\.$/, '')) ??
        mon;
      return `${d} ${enMon}`;
    },
  );
}

export function enKr(amount: string): string {
  const trimmed = amount.trim();
  const alreadyNok = /^([+−-]?)\s*NOK[\s\u00a0]+(.+)$/i.exec(trimmed);
  if (alreadyNok !== null) {
    const sign = alreadyNok[1] ?? '';
    return `${sign}NOK ${alreadyNok[2]!.trim()}`;
  }
  const signMatch = /^([+−-])\s*(.+)$/.exec(trimmed);
  const sign = signMatch !== null ? signMatch[1]! : '';
  const body = signMatch !== null ? signMatch[2]! : trimmed;
  const cleaned = body
    .replace(/^kr[\s\u00a0]+/i, '')
    .replace(/[\s\u00a0]*kr$/i, '')
    .replace(/[\s\u00a0]+/g, ',')
    .replace(/,(\d{1,2})$/, '.$1');
  return `${sign}NOK ${cleaned}`;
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
  return ownLookup(map, label) ?? label;
}

export function translateNbLongDate(day: string, month: string, year: string): string {
  const enMonth = ownLookup(NB_MONTHS, month.toLowerCase()) ?? month;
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
