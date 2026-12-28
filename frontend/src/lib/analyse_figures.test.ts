import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  against,
  amountSize,
  amountText,
  changeText,
  countText,
  decimalFrom,
  multipliesTo,
  percentChange,
  shareText,
  showsAsNothing,
  sumOf,
  toOre,
} from './analyse_figures';

const NBSP = '\u00a0';
const MINUS = '\u2212';

afterEach(() => vi.unstubAllGlobals());

function english(): void {
  vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
}

describe('toOre', () => {
  it('reads decimal strings without a float', () => {
    expect(toOre('412000.40')).toBe(41200040n);
    expect(toOre('-0.5')).toBe(-50n);
    expect(toOre('7')).toBe(700n);
    expect(toOre('9007199254740993.01')).toBe(900719925474099301n);
    expect(toOre('1.005')).toBe(101n);
    expect(toOre('')).toBeNull();
  });
});

describe('amountText', () => {
  it('gives whole kroner, rounded half away from zero', () => {
    expect(amountText('4210.49')).toBe(`4${NBSP}210${NBSP}kr`);
    expect(amountText('4210.5')).toBe(`4${NBSP}211${NBSP}kr`);
    expect(amountText('-1500.00')).toBe(`${MINUS}1${NBSP}500${NBSP}kr`);
    expect(amountText('-0.20')).toBe(`0${NBSP}kr`);
    expect(amountSize('-1500.00')).toBe(`1${NBSP}500${NBSP}kr`);
  });

  it('gives them the English way in English', () => {
    english();
    expect(amountText('1234567.00')).toBe(`NOK${NBSP}1,234,567`);
    expect(amountText('-1500.00')).toBe(`${MINUS}NOK${NBSP}1,500`);
    expect(countText(1200)).toBe('1,200');
  });
});

describe('showsAsNothing', () => {
  it('agrees with what the amount is written as', () => {
    for (const amount of ['0.00', '0.04', '-0.04', '0.49', '-0.49']) {
      expect(showsAsNothing(amount), amount).toBe(true);
      expect(amountText(amount)).toBe(`0${NBSP}kr`);
    }
    for (const amount of ['0.50', '-0.50', '1.00', '6825.00', 'x']) {
      expect(showsAsNothing(amount), amount).toBe(false);
    }
  });
});

describe('shareText', () => {
  it('gives whole per cent, and never nothing for something', () => {
    expect(shareText('0.1250')).toBe(`13${NBSP}%`);
    expect(shareText('1.0000')).toBe(`100${NBSP}%`);
    expect(shareText('0.0040')).toBe(`under 1${NBSP}%`);
    expect(shareText('0.0000')).toBe(`0${NBSP}%`);
    expect(shareText('-0.2000')).toBe(`${MINUS}20${NBSP}%`);
  });
});

describe('against', () => {
  it('names the comparison as the backend sentences do', () => {
    expect(against({ fra: '2026-01-01', til: '2026-11-27' }, '2026-11-27')).toBe('samme tid i fjor');
    expect(against({ fra: '2025-01-01', til: '2025-12-31' }, '2026-11-27')).toBe('2024');
    expect(against({ fra: '2025-11-28', til: '2026-11-27' }, '2026-11-27')).toBe('året før');
  });

  it('reads the year so far first on New Year’s Eve, when it is also a calendar year', () => {
    expect(against({ fra: '2026-01-01', til: '2026-12-31' }, '2026-12-31')).toBe('samme tid i fjor');
  });
});

describe('changeText', () => {
  const measured = 'samme tid i fjor';

  it('gives income and costs in per cent, rounded half away from zero', () => {
    expect(changeText('inntekter', '412000.00', '368000.00', measured)).toBe(`+12${NBSP}% fra samme tid i fjor`);
    expect(changeText('kostnader', '95.00', '100.00', measured)).toBe(`${MINUS}5${NBSP}% fra samme tid i fjor`);
    expect(percentChange('100.50', '100.00')).toBe(1n);
    expect(percentChange('99.50', '100.00')).toBe(-1n);
  });

  it('says a change that rounds to nothing in words', () => {
    expect(changeText('inntekter', '100.40', '100.00', measured)).toBe('Omtrent som samme tid i fjor');
    expect(changeText('resultat', '10.00', '10.20', measured)).toBe('Omtrent som samme tid i fjor');
  });

  it('gives kroner when there was nothing to take a percentage of, and always for the result', () => {
    expect(changeText('inntekter', '12000.00', '0.00', measured)).toBe(`+12${NBSP}000${NBSP}kr fra samme tid i fjor`);
    expect(changeText('kostnader', '50.00', '-20.00', measured)).toBe(`+70${NBSP}kr fra samme tid i fjor`);
    expect(changeText('resultat', '-1500.50', '2000.00', measured)).toBe(
      `${MINUS}3${NBSP}501${NBSP}kr fra samme tid i fjor`,
    );
  });

  it('leaves out what it cannot read, and speaks English', () => {
    expect(changeText('inntekter', 'mye', '1000.00', measured)).toBeNull();
    english();
    expect(changeText('kostnader', '110.00', '100.00', '2025')).toBe('+10% from 2025');
  });
});

describe('decimalFrom', () => {
  it('reads an amount the way people write it', () => {
    for (const [typed, value] of [
      ['1 250,50', '1250.50'],
      ['1.250,50', '1250.50'],
      ['1,250.50', '1250.50'],
      ['1.250', '1250'],
      ['12,5 kr', '12.5'],
      ['-40', '-40'],
      [',5', '0.5'],
      ['99,', '99'],
    ] as const) {
      expect(decimalFrom(typed, 2), typed).toBe(value);
    }
    expect(decimalFrom('1,125', 4)).toBe('1.125');
  });

  it('refuses what is not a number', () => {
    for (const typed of ['', 'mye', '12a', '1,2345', '-']) expect(decimalFrom(typed, 2), typed).toBeNull();
  });
});

describe('multipliesTo', () => {
  it('is exact to the øre', () => {
    expect(multipliesTo('3.0000', '33.3333', '100.00')).toBe(true);
    expect(multipliesTo('3', '33.33', '100.00')).toBe(false);
    expect(multipliesTo('0.5', '0.01', '0.01')).toBe(true);
    expect(multipliesTo('2', '-49.50', '-99')).toBe(true);
    expect(multipliesTo('100000000000', '9999.9999', '999999990000000')).toBe(true);
  });

  it('says no when there is nothing to multiply', () => {
    expect(multipliesTo(null, '100', '100')).toBe(false);
    expect(multipliesTo('1', null, '100')).toBe(false);
  });
});

describe('sumOf', () => {
  it('adds in øre', () => {
    expect(sumOf(['0.10', '0.20'])).toBe('0.30');
    expect(sumOf(['100', '-250.5'])).toBe('-150.50');
    expect(sumOf([])).toBe('0.00');
  });
});
