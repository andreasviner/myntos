/** The small tags on the client rows of /klienter/. */

import type { ClientOverviewRow } from './api';
import { isoDate } from './format';
import { clientBankBadges } from './klienter';

export function lagMerke(
  text: string,
  tone?: 'ok' | 'varsel' | 'fare' | 'revisor' | 'sandkasse',
): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = 'klient-merke';
  if (tone !== undefined) span.dataset.tone = tone;
  span.textContent = text;
  return span;
}

/** How the client's bank is connected and when it was last read, or null without a connection. */
export function lagBankRad(row: ClientOverviewRow): HTMLDivElement | null {
  const badges = clientBankBadges(row);
  const syncedAt =
    [row.psd2_last_synced_at, row.direct_bank_last_synced_at]
      .filter((ts): ts is string => ts != null)
      .sort()
      .at(-1) ?? null;
  if (badges.length === 0 && syncedAt === null) return null;

  const rad = document.createElement('div');
  rad.className = 'klient-psd2';
  for (const badge of badges) {
    const merke = lagMerke(badge.label, badge.tone);
    if (
      badge.tone === 'varsel' &&
      row.psd2_consent_status === 'utlop_snart' &&
      row.psd2_consent_expires_at
    ) {
      merke.title = `Utløper ${isoDate(row.psd2_consent_expires_at)}`;
    }
    rad.append(merke);
  }
  if (syncedAt !== null) {
    const synkTekst = document.createElement('span');
    synkTekst.textContent = `Sist synket ${isoDate(syncedAt)}`;
    rad.append(synkTekst);
  }
  return rad;
}
