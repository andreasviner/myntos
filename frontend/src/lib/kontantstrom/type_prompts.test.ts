import { describe, expect, it } from 'vitest';

import { isSeparateLegalEntityForm, mentionsOwnerWithdrawal } from './type_prompts';

describe('isSeparateLegalEntityForm', () => {
  it('flags AS and other separate legal entities as having no 2060 private account', () => {
    expect(isSeparateLegalEntityForm('AS')).toBe(true);
    expect(isSeparateLegalEntityForm('as')).toBe(true);
    expect(isSeparateLegalEntityForm('ASA')).toBe(true);
    expect(isSeparateLegalEntityForm('SA')).toBe(true);
    expect(isSeparateLegalEntityForm('NUF')).toBe(true);
    expect(isSeparateLegalEntityForm('STI')).toBe(true);
    expect(isSeparateLegalEntityForm('FLI')).toBe(true);
  });

  it('allows ENK, ANS, DA, PRIVAT, and unspecified forms', () => {
    expect(isSeparateLegalEntityForm('ENK')).toBe(false);
    expect(isSeparateLegalEntityForm('ANS')).toBe(false);
    expect(isSeparateLegalEntityForm('DA')).toBe(false);
    expect(isSeparateLegalEntityForm('PRIVAT')).toBe(false);
    expect(isSeparateLegalEntityForm(null)).toBe(false);
    expect(isSeparateLegalEntityForm('')).toBe(false);
  });
});

describe('mentionsOwnerWithdrawal', () => {
  it('detects Norwegian and English owner-withdrawal keywords', () => {
    expect(mentionsOwnerWithdrawal('Privatuttak til meg selv')).toBe(true);
    expect(mentionsOwnerWithdrawal('Uttak til eier mars')).toBe(true);
    expect(mentionsOwnerWithdrawal('Ta ut penger fra bedriften')).toBe(true);
    expect(mentionsOwnerWithdrawal('Overføring til privatkonto 2060')).toBe(true);
    expect(mentionsOwnerWithdrawal('Owner withdrawal January')).toBe(true);
  });

  it('ignores normal business expenses', () => {
    expect(mentionsOwnerWithdrawal('Kontorleie mars')).toBe(false);
    expect(mentionsOwnerWithdrawal('Programvareabonnement')).toBe(false);
    expect(mentionsOwnerWithdrawal('Varekjøp fra leverandør')).toBe(false);
  });
});
