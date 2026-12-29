/**
 * Pure sorting, filtering, and derived-statistics helpers for `/bankpriser/`.
 *
 * Lives in `src/lib/` so both build-time rendering in `bankpriser.astro`,
 * client-side table sorting/filtering, and Vitest assertions share one
 * source of truth.
 */

import { gebyrRangering, type Bank } from '../data/bankpriser';

export type BankSortKey = 'api' | 'nettbank' | 'oppstart' | 'ocr' | 'gebyr' | 'navn';
export type SortDirection = 'asc' | 'desc';
export type BankFilter = 'alle' | 'kid' | 'gratis-oppstart';

function compareNullableNumber(a: number | null, b: number | null, dir: SortDirection): number {
  if (a === null && b === null) return 0;
  // Unlisted / unsupported entries always sink to the bottom so they never
  // pose as cheapest or most expensive when flipping sort direction.
  if (a === null) return 1;
  if (b === null) return -1;
  return dir === 'asc' ? a - b : b - a;
}

export function compareBanks(a: Bank, b: Bank, key: BankSortKey, dir: SortDirection = 'asc'): number {
  let primary = 0;

  switch (key) {
    case 'navn':
      primary = a.navn.localeCompare(b.navn, 'nb');
      if (dir === 'desc') primary = -primary;
      break;
    case 'nettbank':
      primary = compareNullableNumber(a.nettbank.nok, b.nettbank.nok, dir);
      break;
    case 'api':
      primary = compareNullableNumber(a.nettbankApi.nok, b.nettbankApi.nok, dir);
      break;
    case 'oppstart':
      primary = compareNullableNumber(a.oppstart.nok, b.oppstart.nok, dir);
      break;
    case 'ocr': {
      if (a.ocr.stottet !== b.ocr.stottet) {
        return a.ocr.stottet ? -1 : 1;
      }
      primary = compareNullableNumber(a.ocr.maned, b.ocr.maned, dir);
      if (primary === 0) {
        primary = compareNullableNumber(a.ocr.perKid, b.ocr.perKid, dir);
      }
      if (primary === 0) {
        primary = compareNullableNumber(a.ocr.etablering, b.ocr.etablering, dir);
      }
      break;
    }
    case 'gebyr': {
      const diff = gebyrRangering[a.skjulteGebyrer] - gebyrRangering[b.skjulteGebyrer];
      primary = dir === 'asc' ? diff : -diff;
      break;
    }
  }

  if (primary !== 0) return primary;

  // Deterministic tie-breakers: API price ascending, fee level ascending, name.
  const apiTie = compareNullableNumber(a.nettbankApi.nok, b.nettbankApi.nok, 'asc');
  if (apiTie !== 0) return apiTie;
  const feeTie = gebyrRangering[a.skjulteGebyrer] - gebyrRangering[b.skjulteGebyrer];
  if (feeTie !== 0) return feeTie;
  return a.navn.localeCompare(b.navn, 'nb');
}

export function sortBanks(
  banks: readonly Bank[],
  key: BankSortKey = 'api',
  dir: SortDirection = 'asc',
): Bank[] {
  return [...banks].sort((a, b) => compareBanks(a, b, key, dir));
}

export function matchesBankFilter(bank: Bank, filter: BankFilter): boolean {
  switch (filter) {
    case 'alle':
      return true;
    case 'kid':
      return bank.ocr.stottet;
    case 'gratis-oppstart':
      return bank.oppstart.nok === 0;
  }
}

export interface BankSummaryStats {
  totalCount: number;
  withKidCount: number;
  zeroSetupCount: number;
  apiMin: number;
  apiMax: number;
  apiRatioNb: string;
  ocrMonthlyMin: number;
  ocrMonthlyPaidMin: number;
  ocrMonthlyMax: number;
  ocrSetupMin: number;
  ocrSetupPaidMin: number;
  ocrSetupMax: number;
  ocrPerKidMin: number;
  ocrPerKidMax: number;
  withoutKidBanks: Bank[];
}

function minOrZero(values: readonly number[]): number {
  return values.length > 0 ? Math.min(...values) : 0;
}

function maxOrZero(values: readonly number[]): number {
  return values.length > 0 ? Math.max(...values) : 0;
}

export function computeBankSummary(banks: readonly Bank[]): BankSummaryStats {
  const apiPrices = banks
    .map((b) => b.nettbankApi.nok)
    .filter((v): v is number => v !== null);
  const ocrSupported = banks.filter((b) => b.ocr.stottet);
  const ocrMonthly = ocrSupported
    .map((b) => b.ocr.maned)
    .filter((v): v is number => v !== null);
  const ocrMonthlyPaid = ocrMonthly.filter((v) => v > 0);
  const ocrSetup = ocrSupported
    .map((b) => b.ocr.etablering)
    .filter((v): v is number => v !== null);
  const ocrSetupPaid = ocrSetup.filter((v) => v > 0);
  const ocrPerKid = ocrSupported
    .map((b) => b.ocr.perKid)
    .filter((v): v is number => v !== null);

  const apiMin = minOrZero(apiPrices);
  const apiMax = maxOrZero(apiPrices);

  return {
    totalCount: banks.length,
    withKidCount: ocrSupported.length,
    zeroSetupCount: banks.filter((b) => b.oppstart.nok === 0).length,
    apiMin,
    apiMax,
    apiRatioNb:
      apiMin > 0
        ? (apiMax / apiMin).toLocaleString('nb-NO', { maximumFractionDigits: 1 })
        : '0',
    ocrMonthlyMin: minOrZero(ocrMonthly),
    ocrMonthlyPaidMin: minOrZero(ocrMonthlyPaid),
    ocrMonthlyMax: maxOrZero(ocrMonthly),
    ocrSetupMin: minOrZero(ocrSetup),
    ocrSetupPaidMin: minOrZero(ocrSetupPaid),
    ocrSetupMax: maxOrZero(ocrSetup),
    ocrPerKidMin: minOrZero(ocrPerKid),
    ocrPerKidMax: maxOrZero(ocrPerKid),
    withoutKidBanks: banks.filter((b) => !b.ocr.stottet),
  };
}
