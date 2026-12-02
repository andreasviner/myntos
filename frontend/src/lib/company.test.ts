import { describe, expect, it } from 'vitest';
import { shouldRedirectEmployeeToTimelister } from './company';

describe('shouldRedirectEmployeeToTimelister', () => {
  it('allows employee-only accounts to stay on auth, OAuth consent, password reset, and shared document routes', () => {
    for (const path of [
      '/konto/',
      '/invitasjon/',
      '/logg-inn/',
      '/nytt-passord/',
      '/oauth-godkjenn/',
      '/vis-dokument/',
      '/fullfor-registrering/',
      '/oauth-godkjenn',
    ]) {
      expect(shouldRedirectEmployeeToTimelister(path)).toBe(false);
    }
  });

  it('redirects employee-only accounts away from accounting pages', () => {
    for (const path of ['/', '/faktura/', '/kontantstrom/', '/utvikler/']) {
      expect(shouldRedirectEmployeeToTimelister(path)).toBe(true);
    }
  });
});
