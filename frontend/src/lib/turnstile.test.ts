import { afterEach, describe, expect, it, vi } from 'vitest';
import { _resetTurnstileLoaderForTests, mountTurnstile } from './turnstile';

afterEach(() => {
  _resetTurnstileLoaderForTests();
  vi.unstubAllGlobals();
});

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

  it('captures tokens, clears on expiry/reset, and never throws if Turnstile API throws', async () => {
    let capturedCallbacks: {
      callback?: (token: string) => void;
      'expired-callback'?: () => void;
    } = {};
    const turnstileApi = {
      render: vi.fn((_el: HTMLElement, opts: typeof capturedCallbacks) => {
        capturedCallbacks = opts;
        return 'widget-1';
      }),
      reset: vi.fn(() => {
        throw new Error('widget detached');
      }),
      remove: vi.fn(() => {
        throw new Error('widget already removed');
      }),
    };
    vi.stubGlobal('window', { turnstile: turnstileApi });
    vi.stubGlobal('document', {});

    const container = { hidden: true } as unknown as HTMLElement;
    const ctrl = mountTurnstile(container, { siteKey: '0x4AAAAAA_test' });
    expect(ctrl.required).toBe(true);
    expect(container.hidden).toBe(false);

    await Promise.resolve();
    expect(turnstileApi.render).toHaveBeenCalledTimes(1);

    capturedCallbacks.callback?.('  cf-token-123  ');
    expect(ctrl.getToken()).toBe('cf-token-123');

    // Throwing reset() must still clear the cached token and never propagate.
    expect(() => ctrl.reset()).not.toThrow();
    expect(ctrl.getToken()).toBeNull();

    capturedCallbacks.callback?.('cf-token-456');
    capturedCallbacks['expired-callback']?.();
    expect(ctrl.getToken()).toBeNull();

    expect(() => ctrl.destroy()).not.toThrow();
    expect(container.hidden).toBe(true);
  });

  it('removes a failed script element so a later mount can retry loading cleanly', async () => {
    const listeners = new Map<string, () => void>();
    const removed = vi.fn();
    const fakeScript = {
      src: '',
      async: false,
      defer: false,
      addEventListener: vi.fn((event: string, cb: () => void) => {
        listeners.set(event, cb);
      }),
      remove: removed,
    };
    const headAppend = vi.fn();
    vi.stubGlobal('window', {});
    vi.stubGlobal('document', {
      querySelector: vi.fn(() => null),
      createElement: vi.fn(() => fakeScript),
      head: { appendChild: headAppend },
    });

    const container = { hidden: true } as unknown as HTMLElement;
    mountTurnstile(container, { siteKey: '0x4AAAAAA_retry' });
    expect(headAppend).toHaveBeenCalledTimes(1);

    listeners.get('error')?.();
    await Promise.resolve();
    expect(removed).toHaveBeenCalledTimes(1);
  });

  it('remounts cleanly into the same container after destroy (bfcache pageshow recovery)', async () => {
    let latestCallback: ((token: string) => void) | undefined;
    let renderCount = 0;
    const turnstileApi = {
      render: vi.fn((_el: HTMLElement, opts: { callback?: (token: string) => void }) => {
        renderCount += 1;
        latestCallback = opts.callback;
        return `widget-${renderCount}`;
      }),
      reset: vi.fn(),
      remove: vi.fn(),
    };
    vi.stubGlobal('window', { turnstile: turnstileApi });
    vi.stubGlobal('document', {});

    const container = { hidden: true } as unknown as HTMLElement;
    const first = mountTurnstile(container, { siteKey: '0x4AAAAAA_bfcache' });
    await Promise.resolve();
    latestCallback?.('token-first');
    expect(first.getToken()).toBe('token-first');

    first.destroy();
    expect(container.hidden).toBe(true);
    expect(first.getToken()).toBeNull();
    expect(turnstileApi.remove).toHaveBeenCalledWith('widget-1');

    const remounted = mountTurnstile(container, { siteKey: '0x4AAAAAA_bfcache' });
    expect(remounted.required).toBe(true);
    expect(container.hidden).toBe(false);
    await Promise.resolve();
    expect(turnstileApi.render).toHaveBeenCalledTimes(2);
    latestCallback?.('token-second');
    expect(remounted.getToken()).toBe('token-second');
  });
});
