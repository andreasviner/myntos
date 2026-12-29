/**
 * ISO 3166-1 alpha-2 country helpers for party, invoice, quote, and payment forms.
 *
 * Uses the browser's built-in `Intl.DisplayNames` (CLDR) so Norwegian Bokmål and
 * English names stay complete and up to date without bundling a static world
 * table, while pinning Norway and common trading partners at the top.
 */

import { isEnglish } from './i18n';

export interface CountryOption {
  code: string;
  name: string;
}

/** Frequently used countries pinned at the top of selectors, Norway first. */
export const COMMON_COUNTRY_CODES: readonly string[] = [
  'NO',
  'SE',
  'DK',
  'FI',
  'IS',
  'DE',
  'GB',
  'US',
  'NL',
  'BE',
  'FR',
  'ES',
  'IT',
  'PL',
  'CH',
  'AT',
  'IE',
  'PT',
  'EE',
  'LV',
  'LT',
  'CA',
  'AU',
];

const FALLBACK_NAMES_NB: Record<string, string> = {
  NO: 'Norge',
  SE: 'Sverige',
  DK: 'Danmark',
  FI: 'Finland',
  IS: 'Island',
  DE: 'Tyskland',
  GB: 'Storbritannia',
  US: 'USA',
  NL: 'Nederland',
  BE: 'Belgia',
  FR: 'Frankrike',
  ES: 'Spania',
  IT: 'Italia',
  PL: 'Polen',
  CH: 'Sveits',
  AT: 'Østerrike',
  IE: 'Irland',
  PT: 'Portugal',
  EE: 'Estland',
  LV: 'Latvia',
  LT: 'Litauen',
  CA: 'Canada',
  AU: 'Australia',
};

const FALLBACK_NAMES_EN: Record<string, string> = {
  NO: 'Norway',
  SE: 'Sweden',
  DK: 'Denmark',
  FI: 'Finland',
  IS: 'Iceland',
  DE: 'Germany',
  GB: 'United Kingdom',
  US: 'United States',
  NL: 'Netherlands',
  BE: 'Belgium',
  FR: 'France',
  ES: 'Spain',
  IT: 'Italy',
  PL: 'Poland',
  CH: 'Switzerland',
  AT: 'Austria',
  IE: 'Ireland',
  PT: 'Portugal',
  EE: 'Estonia',
  LV: 'Latvia',
  LT: 'Lithuania',
  CA: 'Canada',
  AU: 'Australia',
};

// Non-country CLDR region codes (supranational, exceptional reservations, unknown).
const NON_COUNTRY_REGION_CODES = new Set([
  'AC',
  'CP',
  'CQ',
  'DG',
  'EA',
  'EU',
  'EZ',
  'IC',
  'QO',
  'TA',
  'UN',
  'XA',
  'XB',
  'ZZ',
]);

const displayNamesCache: Partial<Record<'nb' | 'en', Intl.DisplayNames | null>> = {};

function makeDisplayNames(lang: 'nb' | 'en'): Intl.DisplayNames | null {
  if (Object.hasOwn(displayNamesCache, lang)) {
    return displayNamesCache[lang] ?? null;
  }
  try {
    if (typeof Intl === 'undefined' || typeof Intl.DisplayNames !== 'function') {
      displayNamesCache[lang] = null;
      return null;
    }
    const created = new Intl.DisplayNames([lang === 'en' ? 'en' : 'nb'], {
      type: 'region',
      fallback: 'none',
    });
    displayNamesCache[lang] = created;
    return created;
  } catch {
    displayNamesCache[lang] = null;
    return null;
  }
}

/** Normalise a raw input into a 2-letter uppercase ISO code, or null if invalid. */
export function normaliseCountryCode(raw: string | null | undefined): string | null {
  const cleaned = (raw ?? '').trim().toUpperCase();
  return /^[A-Z]{2}$/.test(cleaned) ? cleaned : null;
}

/** Resolve a human-readable country name in Bokmål or English, falling back to the code. */
export function countryDisplayName(code: string, lang: 'nb' | 'en' = isEnglish() ? 'en' : 'nb'): string {
  const norm = normaliseCountryCode(code);
  if (norm === null) return code;
  const dn = makeDisplayNames(lang);
  const resolved = dn?.of(norm);
  if (resolved && resolved !== norm) return resolved;
  const fallback = lang === 'en' ? FALLBACK_NAMES_EN : FALLBACK_NAMES_NB;
  return fallback[norm] ?? norm;
}

/** Format `Sverige (SE)` / `Sweden (SE)` for `<option>` labels. */
export function countryOptionLabel(
  code: string,
  lang: 'nb' | 'en' = isEnglish() ? 'en' : 'nb',
): string {
  const norm = normaliseCountryCode(code) ?? code.trim().toUpperCase();
  const name = countryDisplayName(norm, lang);
  return name === norm ? norm : `${name} (${norm})`;
}

/**
 * Return `{ common, other }` ISO 3166-1 alpha-2 country options for selectors.
 * Norway and frequent trading partners appear first; remaining countries follow
 * alphabetically using the active locale's collation.
 */
export function listCountryOptions(
  lang: 'nb' | 'en' = isEnglish() ? 'en' : 'nb',
): { common: CountryOption[]; other: CountryOption[] } {
  const dn = makeDisplayNames(lang);
  const commonSet = new Set(COMMON_COUNTRY_CODES);

  const common: CountryOption[] = COMMON_COUNTRY_CODES.map((code) => ({
    code,
    name: countryDisplayName(code, lang),
  }));

  const other: CountryOption[] = [];
  if (dn !== null) {
    for (let first = 65; first <= 90; first += 1) {
      for (let second = 65; second <= 90; second += 1) {
        const code = String.fromCharCode(first, second);
        if (commonSet.has(code) || NON_COUNTRY_REGION_CODES.has(code)) continue;
        // Skip ISO 3166-1 user-assigned ranges (AA, QM-QZ, XA-XZ, ZZ).
        if (
          code === 'AA' ||
          (first === 81 && second >= 77) ||
          first === 88 ||
          code === 'ZZ'
        ) {
          continue;
        }
        const name = dn.of(code);
        if (name && name !== code) {
          other.push({ code, name });
        }
      }
    }
    const locale = lang === 'en' ? 'en' : 'nb';
    other.sort((a, b) => a.name.localeCompare(b.name, locale));
  }

  return { common, other };
}

/**
 * Populate a `<select>` element with Norway, common trading partners, and all
 * remaining ISO 3166-1 alpha-2 countries, preserving `selectedCode` (default `NO`).
 */
export function populateCountrySelect(
  select: HTMLSelectElement,
  selectedCode = 'NO',
  lang: 'nb' | 'en' = isEnglish() ? 'en' : 'nb',
): void {
  const chosen = normaliseCountryCode(selectedCode) ?? 'NO';
  const { common, other } = listCountryOptions(lang);

  select.replaceChildren();
  const makeOption = (item: CountryOption): HTMLOptionElement => {
    const opt = document.createElement('option');
    opt.value = item.code;
    opt.textContent = item.name === item.code ? item.code : `${item.name} (${item.code})`;
    return opt;
  };

  if (other.length === 0) {
    for (const item of common) {
      select.append(makeOption(item));
    }
  } else {
    const commonGroup = document.createElement('optgroup');
    commonGroup.label = lang === 'en' ? 'Common countries' : 'Vanlige land';
    for (const item of common) {
      commonGroup.append(makeOption(item));
    }
    const otherGroup = document.createElement('optgroup');
    otherGroup.label = lang === 'en' ? 'All countries' : 'Alle land';
    for (const item of other) {
      otherGroup.append(makeOption(item));
    }
    select.append(commonGroup, otherGroup);
  }

  // Ensure an already-stored uncommon/custom 2-letter code stays selectable.
  const hasChosen = Array.from(select.options).some((opt) => opt.value === chosen);
  if (!hasChosen) {
    const fallbackOpt = document.createElement('option');
    fallbackOpt.value = chosen;
    fallbackOpt.textContent = countryOptionLabel(chosen, lang);
    select.append(fallbackOpt);
  }
  select.value = chosen;
}
