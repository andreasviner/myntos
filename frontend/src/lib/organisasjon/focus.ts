/**
 * Visual spotlight controller for `?focus=...` deep-links on `/organisasjon/`.
 *
 * When a user arrives via `/organisasjon/?focus=ki-invite#tilgang` (for example
 * from the `/ki/` sidebar or the `KI i Myntos` settings card), we promote the
 * «Inviter en KI» button (`#agent-vis`) to solid ledger-green primary emphasis
 * with a crisp focus ring and subtle entrance motion so it is unmistakable.
 */

import { maybe } from '../dom';
import { type OrgFocusTarget } from '../orgsearch';

/** Build a relative `/organisasjon/` URL with the target hash and optional focus param. */
export function buildOrgUrl(hash: string, focus: OrgFocusTarget | null = null): string {
  const url = new URL(window.location.href);
  if (focus !== null) url.searchParams.set('focus', focus);
  else url.searchParams.delete('focus');
  url.hash = hash.startsWith('#') ? hash : `#${hash}`;
  return `${url.pathname}${url.search}${url.hash}`;
}

/** Highlight and scroll to the requested focus target on `/organisasjon/`. */
export function applyOrgFocus(
  target: OrgFocusTarget,
  options: { instant?: boolean } = {},
): boolean {
  if (target !== 'ki-invite') return false;
  const button = maybe<HTMLButtonElement>('#agent-vis');
  if (button === null || button.hidden) return false;

  button.classList.remove('btn-ghost', 'org-agent-spotlight');
  button.classList.add('btn-primary');
  button.dataset.focusHighlight = 'true';
  // Force a reflow so re-triggering the shortcut replays the entrance pulse cleanly.
  void button.offsetWidth;
  button.classList.add('org-agent-spotlight');

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  button.scrollIntoView({
    behavior: options.instant || reduced ? 'auto' : 'smooth',
    block: 'center',
  });
  button.focus({ preventScroll: true });
  return true;
}

/** Dismiss the outer focus ring once the user clicks «Inviter en KI». */
export function dismissOrgFocusPulse(): void {
  const button = maybe<HTMLButtonElement>('#agent-vis');
  if (button === null) return;
  button.classList.remove('org-agent-spotlight');
}

/** Reset «Inviter en KI» back to its calm default secondary button style. */
export function clearOrgFocus(): void {
  const button = maybe<HTMLButtonElement>('#agent-vis');
  if (button === null) return;
  button.classList.remove('btn-primary', 'org-agent-spotlight');
  button.classList.add('btn-ghost');
  delete button.dataset.focusHighlight;
}
