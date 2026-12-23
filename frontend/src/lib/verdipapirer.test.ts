import { describe, expect, it } from 'vitest';

import {
  ASSET_KIND_LABELS,
  SECURITY_EVENT_TYPE_LABELS,
  SECURITY_TYPE_LABELS,
  computeFormueSummary,
  computeFritaksmetodenPreview,
  computeSecuritiesBookSummary,
  defaultFritaksmetodenForType,
  formatByteSize,
  formatQuantity,
  normalizePositiveQuantity,
  oreToDecimalString,
  parseDecimalToOre,
  previewDividendNetOre,
  previewPurchaseTotalOre,
  previewSaleEstimate,
  previewValuationDeltaOre,
  sumBrokerBalancesOre,
  threePercentOfOre,
  validateKommuneNr,
  validateOptionalOrgnr,
} from './verdipapirer';

describe('parseDecimalToOre and oreToDecimalString', () => {
  it('parses Norwegian comma and dot decimals into exact integer øre', () => {
    expect(parseDecimalToOre('12 500,50')).toBe(1250050n);
    expect(parseDecimalToOre('45.000')).toBe(4500000n);
    expect(parseDecimalToOre('12 500 kr')).toBe(1250000n);
    expect(parseDecimalToOre('-3400.25')).toBe(-340025n);
    expect(parseDecimalToOre('0')).toBe(0n);
    expect(parseDecimalToOre('')).toBe(0n);
    expect(parseDecimalToOre('abc')).toBeNull();
  });

  it('formats øre cleanly with two decimals', () => {
    expect(oreToDecimalString(1250050n)).toBe('12500.50');
    expect(oreToDecimalString(-50n)).toBe('-0.50');
    expect(oreToDecimalString(0n)).toBe('0.00');
  });
});

describe('computeFritaksmetodenPreview', () => {
  it('computes 100 % dividend exemption, 3 % taxable share, and gain/loss accurately', () => {
    const summary = computeFritaksmetodenPreview([
      {
        fritaksmetoden_eligible: true,
        dividends_received: '100000.00',
        realized_gain_loss: '25000.00',
      },
      {
        fritaksmetoden_eligible: true,
        dividends_received: '333.33',
        realized_gain_loss: '-4500.00',
      },
      {
        fritaksmetoden_eligible: false,
        dividends_received: '50000.00',
        realized_gain_loss: '10000.00',
      },
    ]);
    expect(summary.eligibleCount).toBe(2);
    expect(summary.exemptDividends).toBe('100333.33');
    // 3 % of 100333.33 = 3009.9999 -> rounds half-up to 3010.00.
    expect(summary.taxableThreePercent).toBe('3010.00');
    expect(summary.exemptRealizedGain).toBe('25000.00');
    expect(summary.nonDeductibleRealizedLoss).toBe('4500.00');
  });

  it('handles round-half-up on exact 3 % boundary', () => {
    // 50 øre * 3 = 150 -> (150 + 50) / 100 = 2 øre.
    expect(threePercentOfOre(50n)).toBe(2n);
    expect(threePercentOfOre(0n)).toBe(0n);
  });
});

describe('computeFormueSummary', () => {
  it('sums book vs tax-wealth formue values and computes exact delta', () => {
    const totals = computeFormueSummary([
      { book_value: '500000.00', formue_value: '900000.00' },
      { book_value: '200000.00', formue_value: '350000.00' },
    ]);
    expect(totals.count).toBe(2);
    expect(totals.totalBookValue).toBe('700000.00');
    expect(totals.totalFormueValue).toBe('1250000.00');
    expect(totals.difference).toBe('550000.00');
  });
});

describe('labels and validators', () => {
  it('exposes labels for every security type and asset kind', () => {
    expect(SECURITY_TYPE_LABELS.aksje_norsk).toBe('Norsk aksje');
    expect(ASSET_KIND_LABELS.eiendom).toBe('Fast eiendom');
  });

  it('validates kommunenummer and optional orgnr', () => {
    expect(validateKommuneNr('')).toBeNull();
    expect(validateKommuneNr('0301')).toBeNull();
    expect(validateKommuneNr('301')).not.toBeNull();
    expect(validateOptionalOrgnr('')).toBeNull();
    expect(validateOptionalOrgnr('915 933 149')).toBeNull();
    expect(validateOptionalOrgnr('12345')).not.toBeNull();
  });

  it('formats byte sizes with Norwegian decimal comma', () => {
    expect(formatByteSize(512)).toBe('512 B');
    expect(formatByteSize(2048)).toBe('2,0 kB');
    expect(formatByteSize(1572864)).toBe('1,50 MB');
  });

  it('provides event labels and fritaksmetoden type defaults', () => {
    expect(SECURITY_EVENT_TYPE_LABELS.kjop).toBe('Kjøp');
    expect(SECURITY_EVENT_TYPE_LABELS.verdiendring).toBe('Verdiendring');
    expect(defaultFritaksmetodenForType('aksje_norsk')).toBe(true);
    expect(defaultFritaksmetodenForType('obligasjon')).toBe(false);
    expect(defaultFritaksmetodenForType('rentefond')).toBe(false);
  });

  it('normalizes and formats fractional quantities cleanly', () => {
    expect(normalizePositiveQuantity('12,5')).toBe('12.5');
    expect(normalizePositiveQuantity('0')).toBeNull();
    expect(normalizePositiveQuantity('-5')).toBeNull();
    expect(formatQuantity('100.000000')).toBe('100');
    expect(formatQuantity('12.340000')).toBe('12,34');
  });
});

describe('securities ledger previews and aggregations', () => {
  it('computes purchase total including capitalised brokerage fee', () => {
    expect(previewPurchaseTotalOre('25 000,00', '49,00')).toEqual({
      grossOre: 2500000n,
      feeOre: 4900n,
      totalOre: 2504900n,
    });
    expect(previewPurchaseTotalOre('0', '49')).toBeNull();
    expect(previewPurchaseTotalOre('1000', '-10')).toBeNull();
  });

  it('computes exact proportional sale cost basis and gain/loss preview', () => {
    const partial = previewSaleEstimate({
      ownedQty: '100',
      ownedCost: '20050.00',
      sellQtyRaw: '40',
      grossRaw: '12000,00',
      feeRaw: '39,00',
    });
    expect(partial).toEqual({
      netProceedsOre: 1196100n,
      estimatedCostBasisOre: 802000n,
      estimatedGainLossOre: 394100n,
    });
    expect(
      previewSaleEstimate({
        ownedQty: '100',
        ownedCost: '20050.00',
        sellQtyRaw: '101',
        grossRaw: '12000',
        feeRaw: '0',
      }),
    ).toBeNull();
  });

  it('computes dividend net after foreign withholding tax and valuation deltas', () => {
    expect(previewDividendNetOre('4000,00', '600,00')).toEqual({
      grossOre: 400000n,
      taxOre: 60000n,
      netOre: 340000n,
    });
    expect(previewDividendNetOre('100', '150')).toBeNull();
    expect(previewValuationDeltaOre('10000.00', '7500,00')).toEqual({
      currentOre: 1000000n,
      nextOre: 750000n,
      deltaOre: -250000n,
    });
  });

  it('aggregates securities book values and 1960 brokerage balances', () => {
    const book = computeSecuritiesBookSummary([
      {
        quantity: '100',
        acquisition_cost: '20000.00',
        book_value: '17500.00',
        book_value_adjustment: '-2500.00',
      },
      {
        quantity: '0',
        acquisition_cost: '0.00',
        book_value: '0.00',
        book_value_adjustment: '0.00',
      },
    ]);
    expect(book).toEqual({
      totalCost: '20000.00',
      totalBookValue: '17500.00',
      totalAdjustment: '-2500.00',
      activeCount: 1,
    });

    const brokers = sumBrokerBalancesOre([
      { account_kind: 'norsk_bank', gl_balance: '100000.00' },
      { account_kind: 'aksjemegler', gl_balance: '50000.50' },
      { account_kind: 'utenlandsk_bank', gl_balance: '12000.25' },
    ]);
    expect(brokers).toEqual({ totalOre: 6200075n, count: 2 });
  });
});
