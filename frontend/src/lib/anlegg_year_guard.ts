/**
 * Monotonic request-generation & active-year race guard for `/anlegg/`.
 *
 * When a user switches years rapidly (e.g. 2025 -> 2024 -> 2023), a slow
 * response for 2024 must never overwrite the UI for 2023 or let depreciation
 * choices from 2024 be posted against 2023.
 */

export interface YearRequestToken {
  readonly gen: number;
  readonly year: number;
}

export class YearRequestGuard {
  private currentYear = 0;
  private generation = 0;

  setActiveYear(year: number): void {
    this.currentYear = year;
    this.generation += 1;
  }

  getActiveYear(): number {
    return this.currentYear;
  }

  /** Capture a token for a new async operation bound to the current active year. */
  begin(year: number = this.currentYear): YearRequestToken {
    this.currentYear = year;
    this.generation += 1;
    return { gen: this.generation, year };
  }

  /** True only if no newer request or year switch has superseded `token`. */
  isCurrent(token: YearRequestToken): boolean {
    return token.gen === this.generation && token.year === this.currentYear;
  }

  /**
   * Guard a write action (review/post/reverse): the loaded plan's year must
   * match the active year on screen so choices for one year can never be
   * posted to another year.
   */
  matchesLoadedYear(loadedYear: number | null | undefined): boolean {
    return loadedYear !== null && loadedYear !== undefined && loadedYear === this.currentYear;
  }
}
