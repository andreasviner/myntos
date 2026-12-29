/**
 * The accounts pivoted into rows, statutory report helpers, and "where do the books stop".
 *
 * See regnskap.ts for why these are asserted at all: both fail without a sound.
 */

import { describe, expect, it } from 'vitest';

import type { ReportLine, ReportYear, Summary } from './api';
import {
  accountTypeLabel,
  areDecimalTotalsEqual,
  booksBehind,
  defaultDateRange,
  formatVatRate,
  isNetVatRefund,
  isZeroAmount,
  parseReportTab,
  rowsOf,
  vatSideLabel,
  yearNote,
} from './regnskap';

function line(key: string, amount: string, accounts: [string, string][] = []): ReportLine {
  return {
    key,
    label: key,
    kind: accounts.length === 0 ? 'sum' : 'gruppe',
    amount,
    accounts: accounts.map(([number, value]) => ({
      account_number: number,
      description: `Konto ${number}`,
      amount: value,
    })),
  };
}

function year(value: number, resultat: ReportLine[], extra: Partial<ReportYear> = {}): ReportYear {
  return {
    year: value,
    start_date: `${value}-01-01`,
    end_date: `${value}-12-31`,
    closed: false,
    voucher_count: 1,
    last_entry: `${value}-12-31`,
    resultat,
    balanse: [],
    ...extra,
  };
}

describe('rowsOf', () => {
  it('keeps an account that only one year has', () => {
    const rows = rowsOf(
      [
        year(2026, [line('salgsinntekter', '100.00', [['3000', '100.00']])]),
        year(2025, [
          line('salgsinntekter', '250.00', [
            ['3000', '200.00'],
            ['3100', '50.00'],
          ]),
        ]),
      ],
      'resultat',
    );
    expect(rows).toHaveLength(1);
    const [sales] = rows;
    expect(sales?.amounts.get(2026)).toBe('100.00');
    expect(sales?.amounts.get(2025)).toBe('250.00');
    expect(sales?.accounts.map((a) => a.number)).toEqual(['3000', '3100']);
    expect(sales?.accounts[1]?.amounts.has(2026)).toBe(false);
    expect(sales?.accounts[1]?.amounts.get(2025)).toBe('50.00');
  });

  it('keeps the order the backend gave', () => {
    const rows = rowsOf(
      [year(2025, [line('driftsinntekter', '1'), line('driftsresultat', '1'), line('arsresultat', '1')])],
      'resultat',
    );
    expect(rows.map((r) => r.key)).toEqual(['driftsinntekter', 'driftsresultat', 'arsresultat']);
  });
});

describe('yearNote', () => {
  const format = (iso: string): string => iso;

  it('says a year is empty, closed, or how far it goes', () => {
    expect(yearNote(year(2026, [], { last_entry: null }), format)).toBe('ingen bilag');
    expect(yearNote(year(2024, [], { closed: true }), format)).toBe('avsluttet');
    expect(yearNote(year(2026, [], { last_entry: '2026-10-14' }), format)).toBe('ført til 2026-10-14');
    expect(yearNote(year(2025, []), format)).toBe('ikke avsluttet');
  });
});

describe('statutory report helpers', () => {
  it('parses known report tabs and falls back to resultat-balanse', () => {
    expect(parseReportTab('saldobalanse')).toBe('saldobalanse');
    expect(parseReportTab('hovedbok')).toBe('hovedbok');
    expect(parseReportTab('reskontro')).toBe('reskontro');
    expect(parseReportTab('mva')).toBe('mva');
    expect(parseReportTab('ukjent')).toBe('resultat-balanse');
    expect(parseReportTab(null)).toBe('resultat-balanse');
  });

  it('picks the latest year with vouchers for defaultDateRange', () => {
    expect(
      defaultDateRange(
        [
          year(2026, [], { voucher_count: 0, last_entry: null }),
          year(2025, [], { voucher_count: 14 }),
        ],
        2026,
      ),
    ).toEqual({ fra: '2025-01-01', til: '2025-12-31' });
    expect(defaultDateRange([], 2026)).toEqual({ fra: '2026-01-01', til: '2026-12-31' });
  });

  it('checks zero decimal strings, total equality, and VAT refund sign without float drift', () => {
    expect(isZeroAmount('0')).toBe(true);
    expect(isZeroAmount('0.00')).toBe(true);
    expect(isZeroAmount('-0.00')).toBe(true);
    expect(isZeroAmount('0.01')).toBe(false);
    expect(isZeroAmount('-1250.50')).toBe(false);
    expect(isZeroAmount(null)).toBe(true);

    expect(areDecimalTotalsEqual('0', '0.00')).toBe(true);
    expect(areDecimalTotalsEqual('-0.00', '0.00')).toBe(true);
    expect(areDecimalTotalsEqual('100.00', '100.01')).toBe(false);

    expect(isNetVatRefund('-0.00')).toBe(false);
    expect(isNetVatRefund('0.00')).toBe(false);
    expect(isNetVatRefund('250.00')).toBe(false);
    expect(isNetVatRefund('-0.01')).toBe(true);
    expect(isNetVatRefund('-1250.50')).toBe(true);
  });

  it('formats fractional VAT rates into Norwegian percentages without float drift', () => {
    expect(formatVatRate('0.250000')).toBe('25 %');
    expect(formatVatRate('0.150000')).toBe('15 %');
    expect(formatVatRate('0.120000')).toBe('12 %');
    expect(formatVatRate('0.111100')).toBe('11,11 %');
    expect(formatVatRate('0.000000')).toBe('0 %');
    expect(formatVatRate('-0.000000')).toBe('0 %');
  });

  it('maps account types and VAT sides to Norwegian labels', () => {
    expect(accountTypeLabel('eiendel')).toBe('Eiendel');
    expect(accountTypeLabel('egenkapital')).toBe('Egenkapital');
    expect(vatSideLabel('utgaaende')).toBe('Utgående mva');
    expect(vatSideLabel('inngaaende')).toBe('Inngående mva (fradrag)');
    expect(vatSideLabel('ikke_rapporterbar')).toBe('Ikke rapporterbar');
  });
});

describe('booksBehind', () => {
  function summary(financialYear: number, through: string | null, asOf: string | null): Summary {
    return {
      financial_year: financialYear,
      total_in: '0.00',
      total_out: '0.00',
      net: '0.00',
      entry_count: 0,
      output_vat: '0.00',
      input_vat: '0.00',
      vat_position: '-303471.00',
      vat_settled: '-303471.00',
      cash_position: '0.00',
      credit_card_balance: '0.00',
      books_through: through,
      positions_as_of: asOf,
      by_type: [],
    };
  }

  it('says nothing on 1 January, when last year still counts', () => {
    // The books end on New Year's Eve; the backend has not called them behind.
    expect(booksBehind(summary(2027, '2026-12-31', null))).toBeNull();
  });

  it('says where the books stop once the backend calls them behind', () => {
    expect(booksBehind(summary(2026, '2025-12-31', '2025-12-31'))).toEqual({
      through: '2025-12-31',
      emptyYear: true,
    });
    expect(booksBehind(summary(2026, '2026-03-14', '2026-03-14'))).toEqual({
      through: '2026-03-14',
      emptyYear: false,
    });
  });

  it('is nothing for empty books', () => {
    expect(booksBehind(summary(2026, null, null))).toBeNull();
  });
});
