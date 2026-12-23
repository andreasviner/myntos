import { describe, expect, it } from 'vitest';

import type { ErasurePlan } from '../api';
import {
  buildErasureCredentials,
  canConfirmErasure,
  requiresErasureTotp,
} from './erasure';

function makePlan(overrides: Partial<ErasurePlan> = {}): ErasurePlan {
  return {
    companies: [],
    keeps_name: false,
    blocked: false,
    requires_password: true,
    recent_login_until: null,
    ...overrides,
  };
}

describe('account erasure 2FA confirmation rules', () => {
  it('detects 2FA requirement from plan.requires_totp or session.user.totp_enabled', () => {
    expect(requiresErasureTotp(makePlan({ requires_totp: true }), false)).toBe(true);
    expect(requiresErasureTotp(makePlan({ requires_totp: false }), true)).toBe(false);
    expect(requiresErasureTotp(makePlan(), true)).toBe(true);
    expect(requiresErasureTotp(makePlan(), false)).toBe(false);
  });

  it('requires a non-empty 2FA code alongside password when 2FA is enabled', () => {
    const plan = makePlan({ requires_password: true, requires_totp: true });

    expect(
      canConfirmErasure({
        plan,
        userTotpEnabled: true,
        understood: true,
        password: 'my-secret-password',
        totpCode: '',
      }),
    ).toBe(false);

    expect(
      canConfirmErasure({
        plan,
        userTotpEnabled: true,
        understood: true,
        password: 'my-secret-password',
        totpCode: '   ',
      }),
    ).toBe(false);

    expect(
      canConfirmErasure({
        plan,
        userTotpEnabled: true,
        understood: true,
        password: 'my-secret-password',
        totpCode: '123456',
      }),
    ).toBe(true);
  });

  it('allows password-only confirmation when 2FA is disabled', () => {
    const plan = makePlan({ requires_password: true, requires_totp: false });
    expect(
      canConfirmErasure({
        plan,
        userTotpEnabled: false,
        understood: true,
        password: 'my-secret-password',
        totpCode: '',
      }),
    ).toBe(true);
  });

  it('trims totp_code and omits it when 2FA is not required', () => {
    expect(
      buildErasureCredentials(
        makePlan({ requires_password: true, requires_totp: true }),
        true,
        'pw',
        ' 654321 ',
      ),
    ).toEqual({ password: 'pw', totpCode: '654321' });

    expect(
      buildErasureCredentials(
        makePlan({ requires_password: true, requires_totp: false }),
        false,
        'pw',
        '654321',
      ),
    ).toEqual({ password: 'pw', totpCode: null });

    expect(
      buildErasureCredentials(
        makePlan({ requires_password: false, requires_totp: false }),
        false,
        'ignored',
        '',
      ),
    ).toEqual({ password: null, totpCode: null });
  });
});
