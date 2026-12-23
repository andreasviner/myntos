import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  dismissCommunityCard,
  isCommunityCardDismissed,
  shouldShowCommunityCard,
} from './dashboard_community';

describe('dashboard_community', () => {
  const store = new Map<string, string>();

  beforeEach(() => {
    store.clear();
    vi.stubGlobal('window', {
      localStorage: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => {
          store.set(key, value);
        },
        removeItem: (key: string) => {
          store.delete(key);
        },
      },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows the bottom card only for active companies when not on Day-1 hub and not dismissed', () => {
    expect(
      shouldShowCommunityCard({
        summary: { entry_count: 3 },
        recentCount: 2,
        booksBehind: false,
        firstRunVisible: false,
        dismissed: false,
      }),
    ).toBe(true);

    // Imported previous-year books with 0 current-year entries still count as active use.
    expect(
      shouldShowCommunityCard({
        summary: { entry_count: 0 },
        recentCount: 0,
        booksBehind: true,
        firstRunVisible: false,
        dismissed: false,
      }),
    ).toBe(true);

    // Brand-new empty company stays quiet until the user has actual activity.
    expect(
      shouldShowCommunityCard({
        summary: { entry_count: 0 },
        recentCount: 0,
        booksBehind: false,
        firstRunVisible: false,
        dismissed: false,
      }),
    ).toBe(false);

    expect(
      shouldShowCommunityCard({
        summary: { entry_count: 5 },
        recentCount: 5,
        booksBehind: false,
        firstRunVisible: true,
        dismissed: false,
      }),
    ).toBe(false);

    expect(
      shouldShowCommunityCard({
        summary: { entry_count: 5 },
        recentCount: 5,
        booksBehind: false,
        firstRunVisible: false,
        dismissed: true,
      }),
    ).toBe(false);
  });

  it('persists browser-wide dismissal safely in localStorage', () => {
    expect(isCommunityCardDismissed()).toBe(false);
    dismissCommunityCard();
    expect(isCommunityCardDismissed()).toBe(true);
  });

  it('degrades quietly when localStorage throws', () => {
    vi.stubGlobal('window', {
      localStorage: {
        getItem: () => {
          throw new Error('blocked');
        },
        setItem: () => {
          throw new Error('blocked');
        },
      },
    });
    expect(isCommunityCardDismissed()).toBe(false);
    expect(() => dismissCommunityCard()).not.toThrow();
  });
});
