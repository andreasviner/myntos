import { describe, expect, it } from 'vitest';

import { endsAfterBooks, monthsChart, periodHasBooks, startsBeforeBooks } from './analyse_months';
import type { AnalysisAnswer } from './api';

function answer(year: number, months: number): AnalysisAnswer {
  return {
    periode: { fra: `${year}-01-01`, til: `${year}-12-31` },
    maneder: Array.from({ length: months }, (_, at) => ({
      maned: `${year}-${String(at + 1).padStart(2, '0')}`,
      inntekter: '0.00',
      kostnader: `${at * 100}.00`,
    })),
  } as AnalysisAnswer;
}

describe('monthsChart', () => {
  it('draws the period, with the year before behind it', () => {
    const chart = monthsChart(answer(2026, 3), 'kostnader', answer(2025, 3));
    expect(chart?.series.map((series) => [series.label, series.role])).toEqual([
      ['2026', 'hoved'],
      ['2025', 'sammenligning'],
    ]);
    expect(chart?.x?.labels).toEqual(['2026-01', '2026-02', '2026-03']);
    expect(chart?.series[0]?.values).toEqual(['0.00', '100.00', '200.00']);
  });

  it('leaves the year before out when it has other months, and draws no chart of one month', () => {
    expect(monthsChart(answer(2026, 3), 'kostnader', answer(2025, 2))?.series).toHaveLength(1);
    expect(monthsChart(answer(2026, 1), 'kostnader', null)).toBeNull();
  });
});

describe('where the books begin and end', () => {
  it('tells a period with no books from one that came to zero', () => {
    expect(periodHasBooks([null, null])).toBe(false);
    expect(periodHasBooks([null, '0.00'])).toBe(true);
  });

  it('names the first month with books only when the period starts before it', () => {
    expect(startsBeforeBooks(['2026-01', '2026-02'], [null, '5.00'])).toBe('2026-02');
    expect(startsBeforeBooks(['2026-01', '2026-02'], ['0.00', '5.00'])).toBeNull();
  });

  it('notices a period that runs past the last voucher', () => {
    expect(endsAfterBooks('2026-09-30', '2026-11-27')).toBe(true);
    expect(endsAfterBooks('2026-11-02', '2026-11-27')).toBe(false);
  });
});
