import { describe, expect, it } from 'vitest';
import {
  DEFAULT_RATES_2026,
  DEFAULT_RATES_2027,
  allowedOutlayTaxCodes,
  canApproveClaim,
  canAttachReceipt,
  canBookClaim,
  canDeleteClaim,
  canEditClaim,
  canPayoutClaim,
  canReverseClaim,
  claimStatusLabel,
  claimStatusTone,
  claimTypeLabel,
  decimalToOre,
  defaultRatesForYear,
  diettTypeLabel,
  estimateDiett,
  estimateForeignOutlayNok,
  estimateKjoring,
  estimateNattillegg,
  estimateUtlegg,
  foreignRatesProvisionalMessage,
  formatKm,
  itemKindLabel,
  kjorebokCapTone,
  kjorebokProgressPercent,
  oreToDecimal,
  rateSchemeLabel,
  reiseVoucherUrl,
  statensSchemeOptionLabel,
  sumSplits,
  wouldExceedEnkCap,
} from './reise';

describe('integer øre helpers', () => {
  it('converts decimal strings to øre and back without float drift or -0', () => {
    expect(decimalToOre('3.50')).toBe(350);
    expect(decimalToOre('5,30')).toBe(530);
    expect(decimalToOre('1012')).toBe(101200);
    expect(Object.is(decimalToOre('-0.00'), 0)).toBe(true);
    expect(oreToDecimal(350)).toBe('3.50');
    expect(oreToDecimal(0)).toBe('0.00');
    expect(formatKm('-0.00')).toBe('0 km');
  });

  it('converts foreign outlays to NOK with exact BigInt half-up rounding', () => {
    expect(estimateForeignOutlayNok('100.00', '11.452500')).toMatchObject({
      gross: '1145.25',
      taxFree: '1145.25',
      taxable: '0.00',
    });
    // 1.00 * 10.005 = 10.005 -> half-up = 10.01 (IEEE-754 float gives 10.00)
    expect(estimateForeignOutlayNok('1.00', '10.005')).toMatchObject({
      gross: '10.01',
      taxFree: '10.01',
      taxable: '0.00',
    });
    expect(estimateForeignOutlayNok('-50', '11.5').gross).toBe('0.00');
    expect(estimateForeignOutlayNok('100', '0').gross).toBe('0.00');
    expect(decimalToOre('99999999999999999999')).toBe(0);
    expect(oreToDecimal(Number.POSITIVE_INFINITY)).toBe('0.00');
    expect(estimateKjoring({ km: '99999999999999999', scheme: 'statens_sats' }).gross).toBe('0.00');
    expect(estimateForeignOutlayNok('99999999999999999', '100').gross).toBe('0.00');
    expect(estimateNattillegg(Number.MAX_SAFE_INTEGER).gross).toBe('0.00');
  });
});

describe('2026 kilometergodtgjørelse estimator', () => {
  it('computes Skatteetaten tax-free 3.50 kr/km with supplements', () => {
    const split = estimateKjoring({
      km: '100',
      scheme: 'skatteetaten_trekkfri',
      passengers: 1,
      trailer: true,
      offRoad: false,
    });
    // 100 km * (3.50 + 1.00 passenger + 1.00 trailer) = 550.00, all tax-free
    expect(split.gross).toBe('550.00');
    expect(split.taxFree).toBe('550.00');
    expect(split.taxable).toBe('0.00');
  });

  it('splits Statens reiseregulativ 5.30 kr/km into 3.50 tax-free + 1.80 taxable', () => {
    const split = estimateKjoring({
      km: '100',
      scheme: 'statens_sats',
      passengers: 2,
      offRoad: true,
    });
    // Applied: 5.30 + 2.00 + 1.00 = 8.30 -> 830.00
    // Tax-free: 3.50 + 2.00 + 1.00 = 6.50 -> 650.00
    // Taxable excess: 1.80 * 100 = 180.00
    expect(split.gross).toBe('830.00');
    expect(split.taxFree).toBe('650.00');
    expect(split.taxable).toBe('180.00');
  });

  it('returns zero split for zero or invalid km', () => {
    expect(estimateKjoring({ km: '0', scheme: 'skatteetaten_trekkfri' }).gross).toBe('0.00');
    expect(estimateKjoring({ km: '', scheme: 'statens_sats' }).gross).toBe('0.00');
  });
});

describe('2027 statutory travel rates (PM-2026-11)', () => {
  it('selects confirmed 2026/2027 tables and marks 2028+ provisional', () => {
    expect(defaultRatesForYear(2026)).toBe(DEFAULT_RATES_2026);
    expect(defaultRatesForYear(2027)).toBe(DEFAULT_RATES_2027);
    expect(defaultRatesForYear(2027).provisional).toBe(false);
    expect(defaultRatesForYear(2028).provisional).toBe(true);
    expect(statensSchemeOptionLabel('5.71')).toBe('Statens reiseregulativ (5,71 kr/km)');
    expect(foreignRatesProvisionalMessage(2027)).toContain('2027');
    expect(foreignRatesProvisionalMessage(2027)).toContain('foreløpige');
  });

  it('splits 2027 Statens reiseregulativ 5.71 kr/km into 3.50 tax-free + 2.21 taxable', () => {
    const split = estimateKjoring(
      { km: '100', scheme: 'statens_sats', passengers: 1 },
      DEFAULT_RATES_2027,
    );
    expect(split.gross).toBe('671.00');
    expect(split.taxFree).toBe('450.00');
    expect(split.taxable).toBe('221.00');
  });

  it('calculates 2027 Statens diett rates (422 / 782 / 1080, hotel tax-free 712, hybel 110)', () => {
    const dag612 = estimateDiett({ diettType: 'dag_6_12', scheme: 'statens_sats' }, DEFAULT_RATES_2027);
    expect(dag612.gross).toBe('422.00');
    expect(dag612.taxFree).toBe('200.00');
    expect(dag612.taxable).toBe('222.00');

    const dag12 = estimateDiett(
      { diettType: 'dag_over_12', scheme: 'statens_sats' },
      DEFAULT_RATES_2027,
    );
    expect(dag12.gross).toBe('782.00');
    expect(dag12.taxFree).toBe('400.00');
    expect(dag12.taxable).toBe('382.00');

    const hotell = estimateDiett(
      { diettType: 'over_hotell', scheme: 'statens_sats' },
      DEFAULT_RATES_2027,
    );
    expect(hotell.gross).toBe('1080.00');
    expect(hotell.taxFree).toBe('712.00');
    expect(hotell.taxable).toBe('368.00');

    const hybel = estimateDiett(
      { diettType: 'over_hybel_med_kok', scheme: 'skatteetaten_trekkfri' },
      DEFAULT_RATES_2027,
    );
    expect(hybel.gross).toBe('110.00');
  });
});

describe('2026 diett and nattillegg estimator', () => {
  it('calculates all 2026 diett types under Skatteetaten and Statens rates', () => {
    expect(estimateDiett({ diettType: 'dag_6_12', scheme: 'skatteetaten_trekkfri' }).gross).toBe(
      '200.00',
    );
    const dag612Statens = estimateDiett({ diettType: 'dag_6_12', scheme: 'statens_sats' });
    expect(dag612Statens.gross).toBe('397.00');
    expect(dag612Statens.taxFree).toBe('200.00');
    expect(dag612Statens.taxable).toBe('197.00');

    const dag12Statens = estimateDiett({ diettType: 'dag_over_12', scheme: 'statens_sats' });
    expect(dag12Statens.gross).toBe('736.00');
    expect(dag12Statens.taxFree).toBe('400.00');
    expect(dag12Statens.taxable).toBe('336.00');

    const hotell = estimateDiett({ diettType: 'over_hotell', scheme: 'statens_sats', quantity: 2 });
    expect(hotell.gross).toBe('2024.00');
    expect(hotell.taxFree).toBe('1386.00');
    expect(hotell.taxable).toBe('638.00');

    expect(
      estimateDiett({ diettType: 'over_hybel_uten_kok', scheme: 'skatteetaten_trekkfri' }).gross,
    ).toBe('400.00');
    expect(
      estimateDiett({ diettType: 'over_hybel_med_kok', scheme: 'skatteetaten_trekkfri' }).gross,
    ).toBe('107.00');
    expect(
      estimateDiett({ diettType: 'langtransport', scheme: 'skatteetaten_trekkfri' }).gross,
    ).toBe('400.00');
  });

  it('applies statutory meal deductions (20% breakfast, 30% lunch, 50% dinner)', () => {
    // Breakfast (-20%) + lunch (-30%) => 50% remaining
    const halfDay = estimateDiett({
      diettType: 'over_hotell',
      scheme: 'statens_sats',
      breakfastCovered: true,
      lunchCovered: true,
    });
    expect(halfDay.gross).toBe('506.00'); // 1012 * 0.50
    expect(halfDay.taxFree).toBe('346.50'); // 693 * 0.50
    expect(halfDay.taxable).toBe('159.50');

    // All three meals covered => 0% remaining
    const zero = estimateDiett({
      diettType: 'over_hotell',
      scheme: 'skatteetaten_trekkfri',
      breakfastCovered: true,
      lunchCovered: true,
      dinnerCovered: true,
    });
    expect(zero.gross).toBe('0.00');
  });

  it('calculates ulegitimert nattillegg at 452 kr per night tax-free', () => {
    const nights = estimateNattillegg(3);
    expect(nights.gross).toBe('1356.00');
    expect(nights.taxFree).toBe('1356.00');
    expect(nights.taxable).toBe('0.00');
  });

  it('sums multiple line splits accurately', () => {
    const total = sumSplits([
      estimateKjoring({ km: '50', scheme: 'statens_sats' }),
      estimateUtlegg('425.50'),
    ]);
    // 50 * 5.30 = 265.00 (175.00 tax-free, 90.00 taxable) + 425.50 outlay
    expect(total.gross).toBe('690.50');
    expect(total.taxFree).toBe('600.50');
    expect(total.taxable).toBe('90.00');
  });
});

describe('ENK 6 000 km progress and cap guards', () => {
  it('computes progress percentage clamped to 100%', () => {
    expect(kjorebokProgressPercent('0')).toBe(0);
    expect(kjorebokProgressPercent('3000')).toBe(50);
    expect(kjorebokProgressPercent('6500')).toBe(100);
  });

  it('assigns ok, warn (>= 5 000 km), and danger (>= 6 000 km) tones', () => {
    expect(kjorebokCapTone('4999')).toBe('ok');
    expect(kjorebokCapTone('5000')).toBe('warn');
    expect(kjorebokCapTone('5999.9')).toBe('warn');
    expect(kjorebokCapTone('6000')).toBe('danger');
  });

  it('detects when a new trip would reach or exceed 6 000 km', () => {
    expect(wouldExceedEnkCap('5900', '99.5')).toBe(false);
    expect(wouldExceedEnkCap('5900', '100')).toBe(true);
    expect(wouldExceedEnkCap('5950', '80')).toBe(true);
  });
});

describe('labels, workflow eligibility, and voucher links', () => {
  it('returns Norwegian bokmål labels and tones', () => {
    expect(claimTypeLabel('kjorebok')).toBe('Kjørebok (ENK)');
    expect(claimStatusLabel('utbetalt')).toBe('Utbetalt');
    expect(claimStatusTone('reversert')).toBe('danger');
    expect(rateSchemeLabel('statens_sats')).toBe('Statens reiseregulativ');
    expect(itemKindLabel('nattillegg')).toBe('Nattillegg');
    expect(diettTypeLabel('over_hotell')).toContain('hotell');
    expect(formatKm('125')).toContain('125');
  });

  it('enforces claim lifecycle action permissions', () => {
    const draft = { status: 'utkast' as const, claim_type: 'reiseregning' as const, transaction_id: null };
    expect(canEditClaim(draft)).toBe(true);
    expect(canDeleteClaim(draft)).toBe(true);
    expect(canApproveClaim(draft)).toBe(true);
    expect(canBookClaim(draft)).toBe(false);
    expect(canPayoutClaim(draft)).toBe(false);
    expect(canReverseClaim(draft)).toBe(false);
    expect(canAttachReceipt(draft)).toBe(false);

    const approved = { status: 'godkjent' as const, claim_type: 'reiseregning' as const, transaction_id: null };
    expect(canBookClaim(approved)).toBe(true);

    const draftKjorebok = { status: 'utkast' as const, claim_type: 'kjorebok' as const, transaction_id: null };
    expect(canBookClaim(draftKjorebok)).toBe(true);

    const bookedAs = { status: 'bokfort' as const, claim_type: 'reiseregning' as const, transaction_id: 42 };
    expect(canEditClaim(bookedAs)).toBe(false);
    expect(canDeleteClaim(bookedAs)).toBe(false);
    expect(canPayoutClaim(bookedAs)).toBe(true);
    expect(canReverseClaim(bookedAs)).toBe(true);
    expect(canAttachReceipt(bookedAs)).toBe(true);

    // ENK kjørebok settles against 2060 Privatkonto on booking, so no separate payout step
    const bookedEnk = { status: 'bokfort' as const, claim_type: 'kjorebok' as const, transaction_id: 43 };
    expect(canPayoutClaim(bookedEnk)).toBe(false);
    expect(canReverseClaim(bookedEnk)).toBe(true);

    // Claims linked to a payroll run cannot be separately booked, paid out, reversed, or deleted
    const linked = {
      status: 'bokfort' as const,
      claim_type: 'reiseregning' as const,
      transaction_id: 44,
      payroll_run_id: 9,
    };
    expect(canPayoutClaim(linked)).toBe(false);
    expect(canReverseClaim(linked)).toBe(false);
    expect(canBookClaim({ status: 'godkjent', claim_type: 'reiseregning', payroll_run_id: 9 })).toBe(
      false,
    );
    expect(canDeleteClaim({ status: 'godkjent', payroll_run_id: 9 })).toBe(false);
  });

  it('builds a /bilag/ URL filtered to the REISE journal and year', () => {
    expect(reiseVoucherUrl('2026-0007')).toBe('/bilag/?journal=REISE&sok=2026-0007&aar=2026');
  });

  it('restricts outlay VAT codes to code 0 when VAT is inactive or foreign currency is chosen', () => {
    expect(allowedOutlayTaxCodes(false, false).map((c) => c.code)).toEqual(['0']);
    expect(allowedOutlayTaxCodes(true, true).map((c) => c.code)).toEqual(['0']);
    expect(allowedOutlayTaxCodes(true, false).map((c) => c.code)).toContain('1');
  });
});
