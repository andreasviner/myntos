/**
 * Official Norwegian occupation codes for A-melding reporting.
 *
 * Uses Statistics Norway's (SSB) Yrkeskatalogen (Klass 145, STYRK-98, 7-digit
 * codes), which is the code list Skatteetaten validates against in A-melding.
 * The dataset (~60 kB compressed) is lazy-loaded on first use.
 */

export interface Occupation {
  code: string;
  name: string;
}

/**
 * Former application default that maps to "Fylkesmann/statsforvalter" in STYRK-98.
 * Surfaced as a gentle verification hint on existing employments so employers can
 * replace accidental legacy defaults with their real occupation code (e.g.
 * `1310101` for managing director with < 10 employees or `1210203` with >= 10).
 */
export const LEGACY_DEFAULT_OCCUPATION_CODE = '1120105';

let loaded: Promise<readonly Occupation[]> | null = null;

export function parseOccupations(rows: readonly string[]): Occupation[] {
  return rows.map((row) => ({ code: row.slice(0, 7), name: row.slice(8) }));
}

export function loadOccupations(): Promise<readonly Occupation[]> {
  loaded ??= import('./data/yrkeskoder.json')
    .then((module) => parseOccupations(module.default as readonly string[]))
    .catch((error: unknown) => {
      // Allow a subsequent search to retry after a transient network error.
      loaded = null;
      throw error;
    });
  return loaded;
}

const fold = (text: string): string => text.toLocaleLowerCase('nb').replace(/\s+/g, ' ').trim();

/** Lower score is a better match; null means no match. */
function rank(
  name: string,
  words: readonly string[],
  phrase: string,
  wordStartRe: RegExp,
): number | null {
  const first = words[0];
  if (!first) return null;
  if (!words.every((word) => name.includes(word))) return null;
  if (name === phrase) return 0;
  if (name.startsWith(phrase)) return 1;
  if (name.startsWith(first)) return 2;
  return wordStartRe.test(name) ? 3 : 4;
}

/**
 * Search STYRK-98 occupations by Norwegian title (e.g. "daglig leder") or
 * numeric code prefix (e.g. "1310").
 */
export function searchOccupations(
  all: readonly Occupation[],
  query: string,
  limit = 30,
): Occupation[] {
  const text = fold(query);
  if (text === '') return [];
  if (/^\d+$/.test(text)) {
    return all.filter((item) => item.code.startsWith(text)).slice(0, limit);
  }
  const words = text.split(' ');
  const first = words[0] ?? '';
  const phrase = words.join(' ');
  const escaped = first.replace(/[^\p{L}\p{N}]/gu, '\\$&');
  const wordStartRe = new RegExp(`(^|[^\\p{L}])${escaped}`, 'u');
  const hits: Array<{ item: Occupation; score: number }> = [];
  for (const item of all) {
    const score = rank(fold(item.name), words, phrase, wordStartRe);
    if (score !== null) hits.push({ item, score });
  }
  return hits
    .sort((a, b) => a.score - b.score || a.item.name.length - b.item.name.length)
    .slice(0, limit)
    .map((hit) => hit.item);
}

export function occupationName(all: readonly Occupation[], code: string | null | undefined): string | null {
  if (!code) return null;
  return all.find((item) => item.code === code)?.name ?? null;
}

export function formatOccupationLabel(
  code: string | null | undefined,
  all?: readonly Occupation[] | null,
): string {
  if (!code) return '';
  const name = all ? occupationName(all, code) : null;
  return name ? `${code} \u2013 ${name}` : code;
}
