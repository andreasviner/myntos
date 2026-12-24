import { describe, expect, it } from 'vitest';

import { buildRunConfirmDetails } from './run_confirm_dialog';

describe('Payroll run confirmation dialog details', () => {
  const sampleRun = {
    year: 2026,
    month: 12,
    total_net: '35000.00',
    total_forskuddstrekk: '15000.00',
  };

  it('builds post confirmation summary with period, net pay, withholding tax, and irreversibility notice', () => {
    const nb = buildRunConfirmDetails('post', sampleRun, false);
    expect(nb.title).toBe('Bokfør lønnskjøring');
    expect(nb.periodLabel).toBe('Desember 2026');
    expect(nb.netPayDisplay).toContain('35');
    expect(nb.withholdingDisplay).toContain('15');
    expect(nb.lead).toContain('ikke endres eller slettes');
    expect(nb.lead).toContain('reverseres');
    expect(nb.isDestructive).toBe(false);

    const en = buildRunConfirmDetails('post', sampleRun, true);
    expect(en.title).toBe('Post payroll run');
    expect(en.periodLabel).toBe('December 2026');
    expect(en.lead).toContain('cannot be edited or deleted');
    expect(en.isDestructive).toBe(false);
  });

  it('builds destructive delete draft confirmation summary', () => {
    const nb = buildRunConfirmDetails('delete', sampleRun, false);
    expect(nb.title).toBe('Slett utkast til lønnskjøring');
    expect(nb.confirmLabel).toBe('Slett utkast');
    expect(nb.periodLabel).toBe('Desember 2026');
    expect(nb.lead).toContain('Regnskapet påvirkes ikke');
    expect(nb.isDestructive).toBe(true);

    const en = buildRunConfirmDetails('delete', sampleRun, true);
    expect(en.title).toBe('Delete payroll draft');
    expect(en.confirmLabel).toBe('Delete draft');
    expect(en.periodLabel).toBe('December 2026');
    expect(en.isDestructive).toBe(true);
  });
});
