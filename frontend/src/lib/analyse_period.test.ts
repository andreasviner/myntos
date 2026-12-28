import { describe, expect, it, vi } from 'vitest';

import {
  ALL_TIME,
  choiceOf,
  datesOf,
  isDate,
  linkDates,
  namesPeriod,
  olderYears,
  osloToday,
  periodPhrase,
  rememberPeriod,
  rememberedPeriod,
  THIS_YEAR,
  tidyDates,
  wholeYear,
  yearBeforePhrase,
  yearEarlier,
} from './analyse_period';

const TODAY = '2026-11-27';

function english(): void {
  vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
}

describe('osloToday', () => {
  it('is already the new year in Oslo when it is still the old one in UTC', () => {
    expect(osloToday(new Date('2026-12-31T23:30:00Z'))).toBe('2027-01-01');
  });
});

describe('the choices as dates', () => {
  it('sends no dates for «Hittil i år», so the backend reads its own Oslo year', () => {
    expect(datesOf('i-ar', TODAY)).toEqual({ fra: null, til: null });
  });

  it('reads «Siste 12 måneder» from the day after this date a year ago', () => {
    expect(datesOf('siste-12', TODAY)).toEqual({ fra: '2025-11-28', til: '2026-11-27' });
    expect(datesOf('siste-12', '2026-12-31').fra).toBe('2026-01-01');
    expect(datesOf('siste-12', '2028-02-29').fra).toBe('2027-03-01');
    expect(yearEarlier('2028-02-29')).toBe('2027-02-28');
  });

  it('knows a choice from its dates, whoever set them', () => {
    expect(choiceOf(THIS_YEAR, TODAY)).toBe('i-ar');
    expect(choiceOf(ALL_TIME, TODAY)).toBe('all-tid');
    expect(datesOf('all-tid', TODAY)).toEqual(ALL_TIME);
    expect(choiceOf({ fra: '2025-01-01', til: '2025-12-31' }, TODAY)).toBe('i-fjor');
    expect(choiceOf({ fra: '2025-11-28', til: TODAY }, TODAY)).toBe('siste-12');
    expect(choiceOf(wholeYear(2023), TODAY)).toBe('egne');
    expect(choiceOf({ fra: '2026-03-01', til: '2026-03-31' }, TODAY)).toBe('egne');
  });

  it('leaves the dates out for this year so far, and only then', () => {
    expect(tidyDates('2026-01-01', TODAY, TODAY)).toBe(THIS_YEAR);
    expect(tidyDates('2026-01-01', '2026-12-31', TODAY)).toEqual({ fra: '2026-01-01', til: '2026-12-31' });
  });

  it('offers the years before last year, newest first', () => {
    expect(olderYears([2022, 2023, 2024, 2025, 2026], TODAY)).toEqual([2024, 2023, 2022]);
    expect(olderYears([2025, 2026], TODAY)).toEqual([]);
  });

  it('takes only dates that exist', () => {
    expect(isDate('2026-02-28')).toBe(true);
    for (const value of ['2026-02-29', '2026-13-01', '26-01-01', 'i går', null]) expect(isDate(value)).toBe(false);
  });
});

describe('linkDates', () => {
  it('fills in the date that is missing, as the search does', () => {
    expect(linkDates('2026-03-01', null, TODAY)).toEqual({ fra: '2026-03-01', til: TODAY });
    expect(linkDates(null, '2025-06-30', TODAY)).toEqual({ fra: '2025-01-01', til: '2025-06-30' });
  });

  it('is «Hittil i år» for dates that cannot be', () => {
    expect(linkDates('2026-13-01', 'i går', TODAY)).toBe(THIS_YEAR);
    expect(linkDates('2026-05-01', '2026-04-01', TODAY)).toBe(THIS_YEAR);
  });
});

describe('namesPeriod', () => {
  it('sees a period in a question, in both languages', () => {
    for (const question of [
      'Hvor mye papir kjøpte vi i fjor?',
      'Hva brukte vi i mars 2025',
      'Hva solgte vi de siste 3 månedene?',
      'How much did we spend last month?',
      'Salg i 2. kvartal',
    ]) {
      expect(namesPeriod(question), question).toBe(true);
    }
  });

  it('does not see one where there is none', () => {
    for (const question of ['Hvor mye papir kjøpte vi fra Staples?', 'Hva har prosjektet Hytta kostet?', 'maiskolber']) {
      expect(namesPeriod(question), question).toBe(false);
    }
  });
});

describe('periodPhrase', () => {
  const phrase = (fra: string, til: string): string => periodPhrase(fra, til, TODAY);

  it('names a period the way a person would', () => {
    expect(phrase('2026-01-01', TODAY)).toBe('hittil i år');
    expect(phrase('2025-01-01', '2025-12-31')).toBe('i 2025');
    expect(phrase('2026-03-01', '2026-03-31')).toBe('i mars 2026');
    expect(phrase('2026-04-01', '2026-06-30')).toBe('i 2. kvartal 2026');
    expect(phrase('2025-11-28', TODAY)).toBe('de siste 12 månedene');
    expect(phrase('2026-03-01', '2026-04-15')).toBe('fra 1. mars 2026 til 15. april 2026');
  });

  it('does so in English too', () => {
    english();
    expect(phrase('2026-01-01', TODAY)).toBe('so far this year');
    expect(phrase('2026-03-01', '2026-03-31')).toBe('in March 2026');
    expect(phrase('2026-03-01', '2026-04-15')).toBe('from 1 March 2026 to 15 April 2026');
    expect(yearBeforePhrase('2026-01-01', TODAY, TODAY)).toBe('At this time last year');
    vi.unstubAllGlobals();
  });
});

describe('what the page remembers', () => {
  function memory(): Pick<Storage, 'getItem' | 'setItem'> {
    const items = new Map<string, string>();
    return {
      getItem: (key) => items.get(key) ?? null,
      setItem: (key, value) => void items.set(key, value),
    };
  }

  it('keeps a choice per company, and never own dates', () => {
    const storage = memory();
    rememberPeriod(storage, 4, 'i-fjor');
    rememberPeriod(storage, 4, 'egne');
    expect(rememberedPeriod(storage, 4)).toBe('i-fjor');
    rememberPeriod(storage, 4, 'all-tid');
    expect(rememberedPeriod(storage, 4)).toBe('all-tid');
    expect(rememberedPeriod(storage, 5)).toBe('i-ar');
  });

  it('is «Hittil i år» when storage is missing, broken, older or throws', () => {
    expect(rememberedPeriod(null, 4)).toBe('i-ar');
    const storage = memory();
    for (const stored of ['{nei', '"tekst"', '{"periode":"2023","sammenlign":true}']) {
      storage.setItem('myntos.analyse.4', stored);
      expect(rememberedPeriod(storage, 4)).toBe('i-ar');
    }
    const throwing = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('full');
      },
    };
    expect(rememberedPeriod(throwing, 4)).toBe('i-ar');
    expect(() => rememberPeriod(throwing, 4, 'i-fjor')).not.toThrow();
  });
});
