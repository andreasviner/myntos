import { describe, expect, it } from 'vitest';

import { billingTypeLabel, formatMarginPercent } from './timelister';

describe('timelister pure helpers', () => {
  it('formats billing types and margin percentages in Norwegian bokmål', () => {
    expect(billingTypeLabel('fastpris')).toBe('Fastpris');
    expect(billingTypeLabel('timepris')).toBe('Timepris');

    expect(formatMarginPercent('42.50')).toBe('42,5 %');
    expect(formatMarginPercent(null)).toBe('–');
  });
});
