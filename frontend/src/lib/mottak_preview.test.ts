/**
 * Tests for `createMailPreviewController` (`lib/mottak_preview.ts`):
 * - Safe PDF & raster image preview rendering and cleanup
 * - Cancellation + zero objectURL leaks across rapid document switches or duplicate loads
 * - Strict rejection of non-previewable / scriptable MIME types before `createObjectURL`
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { createMailPreviewController } from './mottak_preview';

interface FakeElement {
  tagName: string;
  hidden: boolean;
  src: string;
  alt: string;
  children: FakeElement[];
  replaceChildren: (...nodes: FakeElement[]) => void;
  removeAttribute: (name: string) => void;
}

function makeEl(tag: string): FakeElement {
  return {
    tagName: tag.toUpperCase(),
    hidden: true,
    src: '',
    alt: '',
    children: [],
    replaceChildren(...nodes) {
      this.children = [...nodes];
    },
    removeAttribute(name) {
      if (name === 'src') this.src = '';
    },
  };
}

function installFakePreviewEnv() {
  let seq = 0;
  const created: string[] = [];
  const revoked: string[] = [];
  const listeners = new Map<string, Array<() => void>>();

  vi.stubGlobal('document', {
    documentElement: { dataset: { lang: 'nb' } },
    createElement: (tag: string) => makeEl(tag),
  });
  vi.stubGlobal('window', {
    addEventListener: (event: string, fn: () => void) => {
      const list = listeners.get(event) ?? [];
      list.push(fn);
      listeners.set(event, list);
    },
  });
  vi.stubGlobal('URL', {
    createObjectURL: () => {
      const url = `blob:mail-preview/${++seq}`;
      created.push(url);
      return url;
    },
    revokeObjectURL: (url: string) => {
      revoked.push(url);
    },
  });

  const dom = {
    wrap: makeEl('div'),
    imgSlot: makeEl('div'),
    pdfFrame: makeEl('iframe'),
    pdfFallback: makeEl('p'),
  };

  return {
    dom,
    created,
    revoked,
    triggerPagehide: () => {
      for (const fn of listeners.get('pagehide') ?? []) fn();
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('createMailPreviewController', () => {
  it('loads a PDF preview, revokes on switch, and releases on pagehide', async () => {
    const env = installFakePreviewEnv();
    let selectedId = 10;
    const ctrl = createMailPreviewController({
      dom: env.dom as unknown as Parameters<typeof createMailPreviewController>[0]['dom'],
      isStillSelected: (id) => id === selectedId,
      fetchBlob: async () => new Blob(['%PDF-1.7'], { type: 'application/pdf' }),
      inlinePdfSupported: () => true,
    });

    await ctrl.load(12, 10);
    expect(ctrl.getCurrentUrl()).toBe('blob:mail-preview/1');
    expect(env.dom.pdfFrame.src).toBe('blob:mail-preview/1#navpanes=0');
    expect(env.dom.pdfFrame.hidden).toBe(false);
    expect(env.dom.wrap.hidden).toBe(false);

    env.triggerPagehide();
    expect(env.revoked).toEqual(['blob:mail-preview/1']);
    expect(ctrl.getCurrentUrl()).toBeNull();
    expect(env.dom.pdfFrame.src).toBe('');
  });

  it('aborts and discards superseded concurrent loads for the same mailId without leaking URLs', async () => {
    const env = installFakePreviewEnv();
    const signals: AbortSignal[] = [];
    const resolvers: Array<(blob: Blob | null) => void> = [];

    const ctrl = createMailPreviewController({
      dom: env.dom as unknown as Parameters<typeof createMailPreviewController>[0]['dom'],
      isStillSelected: (id) => id === 10,
      fetchBlob: (_cid, _mid, signal) => {
        if (signal) signals.push(signal);
        return new Promise((resolve) => {
          resolvers.push(resolve);
        });
      },
      inlinePdfSupported: () => true,
    });

    const first = ctrl.load(12, 10);
    const second = ctrl.load(12, 10);

    // Starting the second load aborted the first load's fetch signal.
    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);

    // Resolve the second load first, then the stale first load afterwards.
    resolvers[1]?.(new Blob(['PNG'], { type: 'image/png' }));
    await second;
    resolvers[0]?.(new Blob(['%PDF-1.7'], { type: 'application/pdf' }));
    await first;

    // Only one object URL was created (for the second load); the stale first load never leaked.
    expect(env.created).toEqual(['blob:mail-preview/1']);
    expect(ctrl.getCurrentUrl()).toBe('blob:mail-preview/1');
    expect(env.dom.imgSlot.children[0]?.src).toBe('blob:mail-preview/1');
  });

  it('never creates an object URL for non-previewable or scriptable MIME types', async () => {
    const env = installFakePreviewEnv();
    const types = ['application/octet-stream', 'text/html', 'image/svg+xml'];

    for (const mime of types) {
      const ctrl = createMailPreviewController({
        dom: env.dom as unknown as Parameters<typeof createMailPreviewController>[0]['dom'],
        isStillSelected: () => true,
        fetchBlob: async () => new Blob(['<svg onload=alert(1)>'], { type: mime }),
        inlinePdfSupported: () => true,
      });
      await ctrl.load(12, 55);
      expect(ctrl.getCurrentUrl()).toBeNull();
      expect(env.dom.wrap.hidden).toBe(true);
    }

    expect(env.created).toEqual([]);
  });
});
