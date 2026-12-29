/**
 * How an account signs in, said the way /konto/ says it.
 *
 * The rule behind it is the backend's: an account with a BankID identity signs
 * in with BankID and nothing else, because BankID's terms forbid using a BankID
 * login to set up or restore a sign-in of our own (docs/integrations/bankid.md).
 * The backend keeps the two apart, so a BankID account never also has a
 * password or a Google sign-in, and this file only has to read which kind of
 * account it is. Kept here rather than in the page so it is tested: a page that
 * offered «Koble til Google» to a BankID account would be offering a button the
 * backend refuses.
 */

import type { User } from './api';
import { isEnglish } from './i18n';

type SignInFacts = Pick<User, 'has_password' | 'providers'>;

const LABELS: Record<string, string> = {
  google: 'Google',
  microsoft: 'Microsoft',
  apple: 'Apple',
  bankid: 'BankID',
};

/** Display name for a federated sign-in provider code (falls back to raw code). */
export function providerLabel(code: string): string {
  return Object.hasOwn(LABELS, code) ? LABELS[code]! : code;
}

/** Whether this account signs in with BankID, and so with nothing else. */
export function isBankidAccount(user: SignInFacts): boolean {
  return user.providers.includes('bankid');
}

function joinedWithOr(names: string[], en: boolean): string {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} ${en ? 'or' : 'eller'} ${names[names.length - 1]}`;
}

/**
 * One sentence: «Du logger inn med …» / "You sign in with …".
 *
 * BankID is named alone even if something else were somehow left beside it,
 * because the backend no longer lets anything else in.
 */
export function describeSignIn(user: SignInFacts): string {
  const en = isEnglish();
  if (isBankidAccount(user)) {
    return en ? 'You sign in with BankID.' : 'Du logger inn med BankID.';
  }
  const ways = [
    ...(user.has_password ? [en ? 'email and password' : 'e-post og passord'] : []),
    ...user.providers.map(providerLabel),
  ];
  if (ways.length === 0) {
    return en ? 'This account has no sign-in method.' : 'Kontoen har ingen innlogging.';
  }
  return en
    ? `You sign in with ${joinedWithOr(ways, true)}.`
    : `Du logger inn med ${joinedWithOr(ways, false)}.`;
}
