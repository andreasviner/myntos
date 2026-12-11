import { describe, expect, it } from 'vitest';
import { _resetTurnstileLoaderForTests, mountTurnstile } from './turnstile';

describe('mountTurnstile', () => {
  it('stays hidden and optional when no site key is configured', () => {
    _resetTurnstileLoaderForTests();
    const container = { hidden: false } as unknown as HTMLElement;
    const ctrl = mountTurnstile(container, { siteKey: null });
    expect(ctrl.required).toBe(false);
    expect(ctrl.getToken()).toBeNull();
    expect(container.hidden).toBe(true);
    ctrl.reset();
    ctrl.destroy();
  });

  it('stays optional for blank whitespace site keys or missing container', () => {
    const ctrl = mountTurnstile(null, { siteKey: '   ' });
    expect(ctrl.required).toBe(false);
    expect(ctrl.getToken()).toBeNull();
  });
});
