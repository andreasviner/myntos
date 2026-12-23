/**
 * Post-write refresh helper for ansatt.myntos.no.
 *
 * Ensures a committed write (leave request, expense, shift claim) is never
 * reported as failed if the subsequent list reload encounters a network error.
 */

import { t } from './i18n';

export async function refreshAfterWrite(
  refresh: () => Promise<unknown>,
  onBanner: (msg: string, kind?: 'ok' | 'warn' | 'err') => void,
  successMsg?: string,
): Promise<boolean> {
  try {
    await refresh();
    return true;
  } catch {
    const suffix = t(
      'Listen kunne ikke oppdateres automatisk. Last siden på nytt.',
      'The list could not refresh automatically. Reload the page.',
    );
    onBanner(successMsg ? `${successMsg} ${suffix}` : suffix, 'warn');
    return false;
  }
}
