/**
 * Start-year (`fra_aar`) validation, datalist suggestions, and review note
 * helpers for `/tidligere-program/`.
 */

import type { DetectedImportFile } from '../api';
import { t } from '../i18n';

export const MIN_START_YEAR = 1900;
export const MAX_START_YEAR = 2100;

export type StartYearParseResult =
  | { ok: true; year: number | null }
  | { ok: false; error: string };

/**
 * Parse and validate the optional «Fra og med år» input before uploading.
 * Rejects malformed values or a start year after «Til og med» locally so the
 * browser never spends minutes uploading a large archive only to get 422 back.
 */
export function parseStartYear(raw: string, tilIso: string | null): StartYearParseResult {
  const trimmed = raw.trim();
  if (trimmed === '') return { ok: true, year: null };
  if (!/^\d{4}$/.test(trimmed)) {
    return {
      ok: false,
      error: t(
        'Skriv et gyldig startår (fire siffer, f.eks. 2022), eller la feltet stå tomt.',
        'Enter a valid start year (four digits, e.g. 2022), or leave the field blank.',
      ),
    };
  }
  const year = Number(trimmed);
  if (year < MIN_START_YEAR || year > MAX_START_YEAR) {
    return {
      ok: false,
      error: t(
        `Startåret må være mellom ${MIN_START_YEAR} og ${MAX_START_YEAR}.`,
        `The start year must be between ${MIN_START_YEAR} and ${MAX_START_YEAR}.`,
      ),
    };
  }
  if (tilIso && /^\d{4}-\d{2}-\d{2}$/.test(tilIso)) {
    const tilYear = Number(tilIso.slice(0, 4));
    if (year > tilYear) {
      return {
        ok: false,
        error: t(
          `Startåret (${year}) kan ikke være etter «Til og med»-datoen (${tilIso}).`,
          `The start year (${year}) cannot be after the "Through date" (${tilIso}).`,
        ),
      };
    }
  }
  return { ok: true, year };
}

/** Collect unique sorted years reported by file detection across the queued ledger files. */
export function collectDetectedYears(
  files: readonly File[],
  detectedByKey: ReadonlyMap<string, DetectedImportFile>,
  keyOf: (file: File) => string,
): number[] {
  const unique = new Set<number>();
  for (const file of files) {
    const det = detectedByKey.get(keyOf(file));
    if (det === undefined) continue;
    for (const year of det.years) {
      if (Number.isInteger(year) && year >= MIN_START_YEAR && year <= MAX_START_YEAR) {
        unique.add(year);
      }
    }
  }
  return [...unique].sort((a, b) => a - b);
}

/** Populate the start-year `<datalist>` when detected files span multiple years. */
export function syncStartYearOptions(datalist: HTMLDataListElement, years: readonly number[]): void {
  datalist.replaceChildren(
    ...(years.length > 1
      ? years.map((year) => {
          const opt = document.createElement('option');
          opt.value = String(year);
          return opt;
        })
      : []),
  );
}

/** Short factual note shown on the review card when the upload narrowed by start year. */
export function startYearNote(fraAar: number | null | undefined): string | null {
  if (fraAar == null) return null;
  return t(
    `Startår valgt: fra og med ${fraAar}. Eventuelle tidligere år i opplastingen er hoppet over.`,
    `Start year chosen: from ${fraAar} onwards. Any earlier years in the upload were skipped.`,
  );
}
