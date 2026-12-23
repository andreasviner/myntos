/**
 * Visibility and dismissal controller for the quiet feedback/Trustpilot card
 * at the bottom of the signed-in overview (`/`).
 *
 * Shown only once the active company has real bookkeeping activity (not on a
 * blank Day-1 workspace) and hidden permanently per browser once the user
 * clicks «Skjul» so accountants managing multiple clients do not have to
 * dismiss it for every company.
 */

import type { Summary } from './api';
import { maybe, show } from './dom';

const DISMISSED_KEY = 'myntos.community-card-dismissed';

export interface CommunityCardDecisionInput {
  summary: Pick<Summary, 'entry_count'>;
  recentCount: number;
  booksBehind: boolean;
  firstRunVisible: boolean;
  dismissed: boolean;
}

export function isCommunityCardDismissed(): boolean {
  try {
    return window.localStorage.getItem(DISMISSED_KEY) === '1';
  } catch {
    return false;
  }
}

export function dismissCommunityCard(): void {
  try {
    window.localStorage.setItem(DISMISSED_KEY, '1');
  } catch {
    // Locked-down storage should never block hiding a voluntary card.
  }
}

/** Decide whether `/` should reveal the bottom feedback and Trustpilot card. */
export function shouldShowCommunityCard(input: CommunityCardDecisionInput): boolean {
  if (input.dismissed) return false;
  if (input.firstRunVisible) return false;
  return input.summary.entry_count > 0 || input.recentCount > 0 || input.booksBehind;
}

export interface DashboardCommunityCardController {
  wire: () => void;
  reset: () => void;
  update: (params: {
    summary: Pick<Summary, 'entry_count'>;
    recentCount: number;
    booksBehind: boolean;
    firstRunVisible: boolean;
  }) => boolean;
}

export function createDashboardCommunityCard(): DashboardCommunityCardController {
  function cardNode(): HTMLElement | null {
    return maybe<HTMLElement>('#dashboard-community');
  }

  function wire(): void {
    const dismissBtn = maybe<HTMLButtonElement>('#dashboard-community-dismiss');
    dismissBtn?.addEventListener('click', () => {
      dismissCommunityCard();
      const card = cardNode();
      if (card !== null) show(card, false);
    });
  }

  function reset(): void {
    const card = cardNode();
    if (card !== null) show(card, false);
  }

  function update(params: {
    summary: Pick<Summary, 'entry_count'>;
    recentCount: number;
    booksBehind: boolean;
    firstRunVisible: boolean;
  }): boolean {
    const card = cardNode();
    const visible = shouldShowCommunityCard({
      ...params,
      dismissed: isCommunityCardDismissed(),
    });
    if (card !== null) show(card, visible);
    return visible;
  }

  return {
    wire,
    reset,
    update,
  };
}
