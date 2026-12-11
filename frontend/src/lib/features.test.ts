import { afterEach, describe, expect, it } from 'vitest';
import {
  applyFeatures,
  areFeaturesResolved,
  isKiAvailable,
  resetFeaturesForTests,
} from './features';

describe('backend feature discovery (self-hosted vs KI plugin)', () => {
  afterEach(() => {
    resetFeaturesForTests();
  });

  it('defaults to KI available before the backend responds', () => {
    expect(areFeaturesResolved()).toBe(false);
    expect(isKiAvailable()).toBe(true);
  });

  it('marks KI off when the backend reports an empty features map (self-hosted core)', () => {
    const enabled = applyFeatures({});
    expect(enabled).toBe(false);
    expect(areFeaturesResolved()).toBe(true);
    expect(isKiAvailable()).toBe(false);
  });

  it('marks KI on when the backend reports ki: true', () => {
    const enabled = applyFeatures({ ki: true });
    expect(enabled).toBe(true);
    expect(areFeaturesResolved()).toBe(true);
    expect(isKiAvailable()).toBe(true);
  });

  it('updates availability cleanly when features change', () => {
    applyFeatures({ ki: true });
    expect(isKiAvailable()).toBe(true);
    applyFeatures({ ki: false });
    expect(isKiAvailable()).toBe(false);
  });
});
