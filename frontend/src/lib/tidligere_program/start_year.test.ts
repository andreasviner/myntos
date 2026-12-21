import { afterEach, describe, expect, it } from 'vitest';

import type { DetectedImportFile } from '../api';
import { LANG_STORAGE_KEY } from '../i18n';
import { collectDetectedYears, parseStartYear, startYearNote } from './start_year';

const originalWindow = (globalThis as { window?: unknown }).window;

function withLanguage(lang: 'nb' | 'en', fn: () => void): void {
  const store = new Map<string, string>([[LANG_STORAGE_KEY, lang]]);
  (globalThis as { window?: unknown }).window = {
    localStorage: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => store.set(k, v),
      removeItem: (k: string) => store.delete(k),
    },
  };
  try {
    fn();
  } finally {
    if (originalWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = originalWindow;
    }
  }
}

afterEach(() => {
  if (originalWindow === undefined) {
    delete (globalThis as { window?: unknown }).window;
  } else {
    (globalThis as { window?: unknown }).window = originalWindow;
  }
});

describe('parseStartYear', () => {
  it('accepts empty input as null', () => {
    expect(parseStartYear('', null)).toEqual({ ok: true, year: null });
    expect(parseStartYear('   ', '2026-06-30')).toEqual({ ok: true, year: null });
  });

  it('accepts valid 4-digit years and rejects invalid formats or out-of-range years', () => {
    expect(parseStartYear('2022', null)).toEqual({ ok: true, year: 2022 });
    expect(parseStartYear(' 2020 ', '2026-12-31')).toEqual({ ok: true, year: 2020 });
    expect(parseStartYear('202', null).ok).toBe(false);
    expect(parseStartYear('2022.5', null).ok).toBe(false);
    expect(parseStartYear('1899', null).ok).toBe(false);
    expect(parseStartYear('2101', null).ok).toBe(false);
  });

  it('rejects a start year after the through date in both Norwegian and English', () => {
    const nb = parseStartYear('2026', '2025-12-31');
    expect(nb.ok).toBe(false);
    if (!nb.ok) expect(nb.error).toContain('kan ikke være etter');

    withLanguage('en', () => {
      const en = parseStartYear('2026', '2025-12-31');
      expect(en.ok).toBe(false);
      if (!en.ok) expect(en.error).toContain('cannot be after');
    });
  });
});

describe('collectDetectedYears', () => {
  it('deduplicates and sorts valid years across detected files', () => {
    const f1 = new File(['a'], 'fiken.zip');
    const f2 = new File(['b'], '2026.xml');
    const detected = new Map<string, DetectedImportFile>([
      [
        'fiken.zip',
        {
          filename: 'fiken.zip',
          size: 1,
          export_type: 'complete_export_zip',
          export_type_label: 'Komplett eksport',
          target_route: 'ledger_import',
          ledger_format: 'saft',
          program_slug: 'fiken',
          program_name: 'Fiken',
          confidence: 'high',
          years: [2024, 2022, 2025, 2023],
          orgnr: '999999999',
          orgnr_matches: true,
          summary: '',
          details: {},
        },
      ],
      [
        '2026.xml',
        {
          filename: '2026.xml',
          size: 1,
          export_type: 'saft_xml',
          export_type_label: 'SAF-T',
          target_route: 'ledger_import',
          ledger_format: 'saft',
          program_slug: 'fiken',
          program_name: 'Fiken',
          confidence: 'high',
          years: [2025, 2026],
          orgnr: '999999999',
          orgnr_matches: true,
          summary: '',
          details: {},
        },
      ],
    ]);
    expect(collectDetectedYears([f1, f2], detected, (f) => f.name)).toEqual([
      2022, 2023, 2024, 2025, 2026,
    ]);
  });
});

describe('startYearNote', () => {
  it('returns null when unset and localized text when set', () => {
    expect(startYearNote(null)).toBeNull();
    expect(startYearNote(undefined)).toBeNull();
    expect(startYearNote(2022)).toContain('2022');
    expect(startYearNote(2022)).toContain('Startår valgt');

    withLanguage('en', () => {
      expect(startYearNote(2022)).toContain('Start year chosen: from 2022 onwards.');
    });
  });
});
