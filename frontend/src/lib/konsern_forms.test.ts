import { describe, expect, it } from 'vitest';

import { parseKonsernMemberDraft, parseSkattefunnDraft } from './konsern_forms';

describe('konsern_forms strict validation', () => {
  it('rejects invalid or non-positive company ids when adding a group member', () => {
    expect(
      parseKonsernMemberDraft({
        memberCompanyId: Number.NaN,
        role: 'datter',
        ownershipRaw: '100,00',
      }).ok,
    ).toBe(false);
    expect(
      parseKonsernMemberDraft({
        memberCompanyId: 0,
        role: 'datter',
        ownershipRaw: '100,00',
      }).ok,
    ).toBe(false);
    expect(
      parseKonsernMemberDraft({
        memberCompanyId: 42,
        role: 'datter',
        ownershipRaw: '80,50',
      }),
    ).toEqual({
      ok: true,
      value: {
        member_company_id: 42,
        role: 'datter',
        ownership_percent: '80.50',
      },
    });
  });

  it('rejects zero, negative, fractional, or empty SkatteFUNN employee counts instead of coercing to 1', () => {
    const base = {
      projectNumber: '345678',
      projectName: 'FoU',
      internalHoursRaw: '100',
      internalHourlyRateRaw: '700',
      externalRdCostsRaw: '0',
      otherDirectCostsRaw: '0',
      publicGrantsRaw: '0',
    };
    expect(parseSkattefunnDraft({ ...base, employeeCountRaw: '0' }).ok).toBe(false);
    expect(parseSkattefunnDraft({ ...base, employeeCountRaw: '-2' }).ok).toBe(false);
    expect(parseSkattefunnDraft({ ...base, employeeCountRaw: '1.5' }).ok).toBe(false);
    expect(parseSkattefunnDraft({ ...base, employeeCountRaw: '' }).ok).toBe(false);

    const ok = parseSkattefunnDraft({ ...base, employeeCountRaw: '3' });
    expect(ok.ok).toBe(true);
    if (ok.ok) {
      expect(ok.value.employee_count).toBe(3);
    }
  });
});
