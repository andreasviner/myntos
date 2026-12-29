import { afterEach, describe, expect, it, vi } from 'vitest';

import { CHROME_HYDRATED_EVENT, hydrateSignedInChrome, initThemeToggle } from './chrome';

describe('hydrateSignedInChrome', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('unwraps deferred signed-in chrome templates once and dispatches CHROME_HYDRATED_EVENT', () => {
    const replaced: unknown[] = [];
    const dispatched: string[] = [];
    let remaining: Array<{ content: { cloneNode: (deep: boolean) => unknown }; replaceWith: (node: unknown) => void }> = [
      {
        content: { cloneNode: () => ({ nodeType: 11 }) },
        replaceWith(node: unknown) {
          replaced.push(node);
          remaining = [];
        },
      },
    ];

    vi.stubGlobal('document', {
      documentElement: { dataset: {} },
      querySelectorAll: (selector: string) =>
        selector === 'template[data-auth-inn-template]' ? remaining : [],
      dispatchEvent: (event: Event) => {
        dispatched.push(event.type);
        return true;
      },
    });

    expect(hydrateSignedInChrome()).toBe(true);
    expect(replaced).toHaveLength(1);
    expect(dispatched).toEqual([CHROME_HYDRATED_EVENT]);

    // Calling again is a no-op once every template has been unwrapped.
    expect(hydrateSignedInChrome()).toBe(false);
    expect(dispatched).toEqual([CHROME_HYDRATED_EVENT]);
  });

  it('keeps initThemeToggle idempotent so repeated calls do not double-bind click handlers', () => {
    const dataset: Record<string, string> = {};
    const buttonListeners: Array<() => void> = [];
    const docListeners: Array<() => void> = [];
    const button = {
      dataset: {} as Record<string, string>,
      title: '',
      setAttribute: vi.fn(),
      addEventListener: (_type: string, fn: () => void) => {
        buttonListeners.push(fn);
      },
    };
    vi.stubGlobal('document', {
      documentElement: { dataset },
      querySelector: () => null,
      querySelectorAll: (sel: string) => (sel === '[data-theme-toggle]' ? [button] : []),
      addEventListener: (_type: string, fn: () => void) => {
        docListeners.push(fn);
      },
    });

    initThemeToggle();
    initThemeToggle();

    expect(buttonListeners).toHaveLength(1);
    expect(docListeners).toHaveLength(1);
    buttonListeners[0]!();
    expect(dataset.theme).toBe('dark');
  });
});
