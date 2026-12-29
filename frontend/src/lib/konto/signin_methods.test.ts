import { describe, expect, it } from 'vitest';

import { canConfirmBankidSwitch } from './signin_methods';
import { isScrollableKontoTarget, kontoTabForHash } from './tabs';

describe('canConfirmBankidSwitch', () => {
  it('requires password, non-empty 2FA code, and acknowledgement when 2FA is active', () => {
    expect(
      canConfirmBankidSwitch({
        hasPassword: true,
        totpEnabled: true,
        understood: true,
        password: 'correct-horse-battery-staple',
        totpCode: '',
      }),
    ).toBe(false);

    expect(
      canConfirmBankidSwitch({
        hasPassword: true,
        totpEnabled: true,
        understood: true,
        password: 'correct-horse-battery-staple',
        totpCode: '   ',
      }),
    ).toBe(false);

    expect(
      canConfirmBankidSwitch({
        hasPassword: true,
        totpEnabled: true,
        understood: true,
        password: 'correct-horse-battery-staple',
        totpCode: 'AB12C-DE34F',
      }),
    ).toBe(true);
  });

  it('requires password and checkbox when 2FA is disabled on a password account', () => {
    expect(
      canConfirmBankidSwitch({
        hasPassword: true,
        totpEnabled: false,
        understood: true,
        password: '',
        totpCode: '',
      }),
    ).toBe(false);

    expect(
      canConfirmBankidSwitch({
        hasPassword: true,
        totpEnabled: false,
        understood: false,
        password: 'pw',
        totpCode: '',
      }),
    ).toBe(false);

    expect(
      canConfirmBankidSwitch({
        hasPassword: true,
        totpEnabled: false,
        understood: true,
        password: 'pw',
        totpCode: '',
      }),
    ).toBe(true);
  });

  it('allows passwordless federated accounts with only the acknowledgement checkbox', () => {
    expect(
      canConfirmBankidSwitch({
        hasPassword: false,
        totpEnabled: false,
        understood: true,
        password: '',
        totpCode: '',
      }),
    ).toBe(true);

    expect(
      canConfirmBankidSwitch({
        hasPassword: false,
        totpEnabled: false,
        understood: false,
        password: '',
        totpCode: '',
      }),
    ).toBe(false);
  });
});

describe('konto tab hash routing', () => {
  it('maps account sub-anchors to the owning tab and marks section targets scrollable', () => {
    expect(kontoTabForHash('#innloggingsmater')).toBe('sikkerhet');
    expect(kontoTabForHash('#epost-bytte-kort')).toBe('sikkerhet');
    expect(kontoTabForHash('#passnokler')).toBe('sikkerhet');
    expect(kontoTabForHash('#innlogginger')).toBe('enheter');
    expect(kontoTabForHash('#mobilenheter')).toBe('enheter');
    expect(kontoTabForHash('#slettede')).toBe('slett');
    expect(kontoTabForHash('#ukjent')).toBeNull();

    expect(isScrollableKontoTarget('#innloggingsmater')).toBe(true);
    expect(isScrollableKontoTarget('#innlogginger')).toBe(true);
    expect(isScrollableKontoTarget('#passnokler')).toBe(true);
    expect(isScrollableKontoTarget('#sikkerhet')).toBe(false);
  });
});
