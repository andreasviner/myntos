import { describe, expect, it } from 'vitest';

import type { CashForecast, CashForecastEvent } from './api';
import {
  buildBalanceLineChart,
  buildCashFlowBarChart,
  categoryTone,
  filterEventsByCategory,
  formatOre,
  formatSignedKroner,
  groupEventsByMonth,
  isNegativeAmount,
  isPositiveAmount,
  monthLabel,
  parseOre,
  sourceRouteLabel,
  summariseForecastStatus,
} from './likviditet';

function sampleEvent(overrides: Partial<CashForecastEvent> = {}): CashForecastEvent {
  return {
    event_date: '2026-06-15',
    category: 'kundefordring',
    category_label: 'Kundefordring',
    description: 'Faktura 1001, Kunde AS',
    counterparty: 'Kunde AS',
    reference: '1001',
    amount: '25000.00',
    is_projected: false,
    is_overdue: false,
    source_route: '/faktura/',
    source_id: 1,
    currency_note: null,
    ...overrides,
  };
}

function sampleForecast(overrides: Partial<CashForecast> = {}): CashForecast {
  return {
    company_id: 1,
    as_of: '2026-06-01',
    horizon_days: 90,
    horizon_end: '2026-08-30',
    include_recurring: true,
    include_payroll: true,
    include_mva: true,
    opening_balance: '100000.00',
    ending_balance: '115000.00',
    lowest_balance: '85000.00',
    lowest_balance_date: '2026-06-10',
    goes_negative: false,
    total_inflows: '45000.00',
    total_outflows: '30000.00',
    net_change: '15000.00',
    overdue_receivables_total: '0.00',
    overdue_payables_total: '0.00',
    cash_accounts: [{ account_number: '1920', description: 'Bankinnskudd', balance: '100000.00' }],
    weekly_points: [
      {
        period: '2026-W23',
        label: 'Uke 23',
        start_date: '2026-06-01',
        end_date: '2026-06-07',
        opening_balance: '100000.00',
        inflows: '0.00',
        outflows: '0.00',
        net_change: '0.00',
        closing_balance: '100000.00',
        event_count: 0,
      },
      {
        period: '2026-W24',
        label: 'Uke 24',
        start_date: '2026-06-08',
        end_date: '2026-06-14',
        opening_balance: '100000.00',
        inflows: '0.00',
        outflows: '15000.00',
        net_change: '-15000.00',
        closing_balance: '85000.00',
        event_count: 1,
      },
      {
        period: '2026-W25',
        label: 'Uke 25',
        start_date: '2026-06-15',
        end_date: '2026-06-21',
        opening_balance: '85000.00',
        inflows: '45000.00',
        outflows: '15000.00',
        net_change: '30000.00',
        closing_balance: '115000.00',
        event_count: 2,
      },
    ],
    monthly_points: [
      {
        period: '2026-06',
        label: 'Juni 2026',
        start_date: '2026-06-01',
        end_date: '2026-06-30',
        opening_balance: '100000.00',
        inflows: '45000.00',
        outflows: '30000.00',
        net_change: '15000.00',
        closing_balance: '115000.00',
        event_count: 3,
      },
    ],
    events: [
      sampleEvent({
        event_date: '2026-06-10',
        category: 'mva',
        category_label: 'MVA',
        amount: '-15000.00',
        source_route: '/mva/',
      }),
      sampleEvent({
        event_date: '2026-06-15',
        category: 'kundefordring',
        amount: '45000.00',
      }),
      sampleEvent({
        event_date: '2026-07-10',
        category: 'leverandorgjeld',
        category_label: 'Leverandørgjeld',
        amount: '-15000.00',
        source_route: '/leverandorfaktura/',
      }),
    ],
    overdue_items: [],
    warnings: [],
    ...overrides,
  };
}

describe('likviditet helpers', () => {
  it('handles exact øre parsing and formatting without float drift', () => {
    expect(parseOre('12345.67')).toBe(1234567n);
    expect(parseOre('-0.01')).toBe(-1n);
    expect(parseOre('0.00')).toBe(0n);
    expect(formatOre(1234567n)).toBe('12345.67');
    expect(formatOre(-1n)).toBe('-0.01');
    expect(isNegativeAmount('-0.01')).toBe(true);
    expect(isNegativeAmount('0.00')).toBe(false);
    expect(isPositiveAmount('0.01')).toBe(true);
    expect(formatSignedKroner('1500.00').startsWith('+')).toBe(true);
    expect(formatSignedKroner('-1500.00').startsWith('+')).toBe(false);
  });

  it('assigns semantic category tones for inflows, outflows, and tax items', () => {
    expect(categoryTone('kundefordring', '1000.00')).toBe('in');
    expect(categoryTone('leverandorgjeld', '-1000.00')).toBe('out');
    expect(categoryTone('leverandorgjeld', '500.00')).toBe('in');
    expect(categoryTone('mva', '-5000.00')).toBe('tax');
    expect(categoryTone('mva', '5000.00')).toBe('in');
    expect(categoryTone('forskuddstrekk', '-8000.00')).toBe('tax');
    expect(categoryTone('aga', '-4000.00')).toBe('tax');
  });

  it('filters events by category and groups into exact monthly buckets', () => {
    const forecast = sampleForecast();
    expect(filterEventsByCategory(forecast.events, 'alle')).toHaveLength(3);
    expect(filterEventsByCategory(forecast.events, 'mva')).toHaveLength(1);

    const grouped = groupEventsByMonth(forecast.events);
    expect(grouped).toHaveLength(2);
    expect(grouped[0]?.period).toBe('2026-06');
    expect(grouped[0]?.label).toBe('Juni 2026');
    expect(grouped[0]?.inflows).toBe('45000.00');
    expect(grouped[0]?.outflows).toBe('15000.00');
    expect(grouped[0]?.net).toBe('30000.00');
    expect(grouped[1]?.period).toBe('2026-07');
    expect(grouped[1]?.net).toBe('-15000.00');
    expect(monthLabel('2026-12')).toBe('Desember 2026');
  });

  it('builds valid Chart specs for both weekly and monthly granularity', () => {
    const forecast = sampleForecast();

    const weekLine = buildBalanceLineChart(forecast, 'uke');
    expect(weekLine.view).toBe('linje');
    expect(weekLine.x?.kind).toBe('kategori');
    expect(weekLine.x?.labels).toEqual(['Uke 23', 'Uke 24', 'Uke 25']);
    expect(weekLine.series[0]?.values).toEqual(['100000.00', '85000.00', '115000.00']);

    const monthLine = buildBalanceLineChart(forecast, 'maned');
    expect(monthLine.view).toBe('linje');
    expect(monthLine.x?.kind).toBe('maned');
    expect(monthLine.x?.labels).toEqual(['2026-06']);

    const weekBars = buildCashFlowBarChart(forecast, 'uke');
    expect(weekBars.view).toBe('kolonner');
    expect(weekBars.series).toHaveLength(2);
    expect(weekBars.series[0]?.values).toEqual(['0.00', '0.00', '45000.00']);
    expect(weekBars.series[1]?.values).toEqual(['0.00', '15000.00', '15000.00']);
  });

  it('summarises forecast status into ok, warn, and danger tones', () => {
    expect(summariseForecastStatus(sampleForecast()).tone).toBe('ok');
    expect(
      summariseForecastStatus(sampleForecast({ overdue_receivables_total: '5000.00' })).tone,
    ).toBe('warn');
    const neg = summariseForecastStatus(
      sampleForecast({ goes_negative: true, lowest_balance: '-12000.00' }),
    );
    expect(neg.tone).toBe('danger');
    expect(neg.headline).toContain('Laveste saldo');
    expect(sourceRouteLabel('/leverandorfaktura/')).toBe('Leverandørfakturaer');
  });
});
