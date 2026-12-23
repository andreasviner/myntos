import { describe, expect, it } from 'vitest';

import { YearRequestGuard } from './anlegg_year_guard';

describe('YearRequestGuard', () => {
  it('ignores stale responses when the user switches years rapidly', () => {
    const guard = new YearRequestGuard();
    const req2024 = guard.begin(2024);
    const req2023 = guard.begin(2023);

    expect(guard.isCurrent(req2024)).toBe(false);
    expect(guard.isCurrent(req2023)).toBe(true);
    expect(guard.getActiveYear()).toBe(2023);
  });

  it('invalidates in-flight requests when setActiveYear advances', () => {
    const guard = new YearRequestGuard();
    const req2025 = guard.begin(2025);
    guard.setActiveYear(2024);

    expect(guard.isCurrent(req2025)).toBe(false);
    expect(guard.matchesLoadedYear(2025)).toBe(false);
    expect(guard.matchesLoadedYear(2024)).toBe(true);
    expect(guard.matchesLoadedYear(null)).toBe(false);
  });
});
