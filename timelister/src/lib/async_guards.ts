/**
 * Post-write refresh helper for timelister.myntos.no.
 *
 * Ensures a committed write (approval, rejection, time entry, invite, preset)
 * is never reported as failed if the follow-up list reload fails.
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
      'Oversikten kunne ikke oppdateres automatisk. Last siden på nytt.',
      'The overview could not refresh automatically. Reload the page.',
    );
    onBanner(successMsg ? `${successMsg} ${suffix}` : suffix, 'warn');
    return false;
  }
}
