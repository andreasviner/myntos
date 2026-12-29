import { describe, expect, it } from 'vitest';

import { billingTypeLabel, formatMarginPercent } from './timelister';

describe('timelister pure helpers', () => {
  it('formats billing types and margin percentages in Norwegian bokmål', () => {
    expect(billingTypeLabel('fastpris')).toBe('Fastpris');
    expect(billingTypeLabel('timepris')).toBe('Timepris');

    expect(formatMarginPercent('42.50')).toBe('42,5 %');
    expect(formatMarginPercent('42.5000')).toBe('42,5 %');
    expect(formatMarginPercent('-0.00')).toBe('0,0 %');
    expect(formatMarginPercent('-0.01')).toBe('0,0 %');
    expect(formatMarginPercent('-0.04')).toBe('0,0 %');
    expect(formatMarginPercent('-0.05')).toBe('−0,1 %');
    expect(formatMarginPercent(null)).toBe('–');
  });
});
