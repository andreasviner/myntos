import { describe, expect, it } from 'vitest';

import { revaluationVoucherUrl } from './revaluation';

describe('leverandor_page/revaluation', () => {
  it('builds a /bilag/ link with journal=BILAG, sok=<voucher>, and aar=<year>', () => {
    expect(revaluationVoucherUrl('2026-0042', '2026-12-31')).toBe(
      '/bilag/?journal=BILAG&sok=2026-0042&aar=2026',
    );
    expect(revaluationVoucherUrl('2025-0019')).toBe(
      '/bilag/?journal=BILAG&sok=2025-0019&aar=2025',
    );
    expect(revaluationVoucherUrl('MAN-7')).toBe('/bilag/?journal=BILAG&sok=MAN-7');
  });
});
