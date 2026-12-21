import { describe, expect, it, vi } from 'vitest';

import {
  MAX_FEEDBACK_SCREENSHOT_BYTES,
  extractClipboardImage,
  mountFeedbackScreenshot,
  normalizeRedactionBox,
  validateFeedbackImageFile,
} from './feedback_screenshot';

describe('validateFeedbackImageFile', () => {
  it('accepts supported PNG, JPEG, and WebP images within 5 MB', () => {
    expect(validateFeedbackImageFile({ type: 'image/png', size: 12_345 })).toBeNull();
    expect(validateFeedbackImageFile({ type: 'image/jpeg', size: 120_000 })).toBeNull();
    expect(validateFeedbackImageFile({ type: 'image/webp', size: 512_000 })).toBeNull();
    expect(
      validateFeedbackImageFile({ type: 'IMAGE/PNG', size: MAX_FEEDBACK_SCREENSHOT_BYTES }),
    ).toBeNull();
  });

  it('rejects empty files, files over 5 MB, and unsupported MIME types', () => {
    expect(validateFeedbackImageFile({ type: 'image/png', size: 0 })).toContain('tomt');
    expect(
      validateFeedbackImageFile({ type: 'image/png', size: MAX_FEEDBACK_SCREENSHOT_BYTES + 1 }),
    ).toContain('5 MB');
    expect(validateFeedbackImageFile({ type: 'application/pdf', size: 1024 })).toContain(
      'PNG-, JPEG- eller WebP',
    );
    expect(validateFeedbackImageFile({ type: 'image/svg+xml', size: 1024 })).toContain(
      'PNG-, JPEG- eller WebP',
    );
  });
});

describe('extractClipboardImage', () => {
  it('extracts the first supported image file from clipboard items or files', () => {
    const pngFile = new File(['abc'], 'paste.png', { type: 'image/png' });
    const pdfFile = new File(['%PDF'], 'invoice.pdf', { type: 'application/pdf' });

    const fromItems = {
      items: [
        { kind: 'string', type: 'text/plain', getAsFile: () => null },
        { kind: 'file', type: 'application/pdf', getAsFile: () => pdfFile },
        { kind: 'file', type: 'image/png', getAsFile: () => pngFile },
      ],
      files: [],
    } as unknown as DataTransfer;
    expect(extractClipboardImage(fromItems)).toBe(pngFile);

    const fromFiles = {
      items: [],
      files: [pdfFile, pngFile],
    } as unknown as DataTransfer;
    expect(extractClipboardImage(fromFiles)).toBe(pngFile);

    expect(extractClipboardImage(null)).toBeNull();
  });
});

describe('normalizeRedactionBox', () => {
  it('clamps to canvas bounds, handles reverse drags, and ignores tiny accidental clicks', () => {
    expect(normalizeRedactionBox(100, 80, 40, 20, 400, 300)).toEqual({
      x: 40,
      y: 20,
      w: 60,
      h: 60,
    });
    expect(normalizeRedactionBox(-20, -10, 500, 350, 400, 300)).toEqual({
      x: 0,
      y: 0,
      w: 400,
      h: 300,
    });
    expect(normalizeRedactionBox(50, 50, 52, 51, 400, 300)).toBeNull();
  });
});

describe('mountFeedbackScreenshot fail-closed export', () => {
  it('throws instead of falling back to the raw unredacted file when canvas export fails', async () => {
    const listeners = new Map<string, Array<(ev: unknown) => void>>();
    const makeEl = (extra: Record<string, unknown> = {}) => ({
      hidden: false,
      disabled: false,
      open: false,
      textContent: '',
      value: '',
      width: 0,
      height: 0,
      files: null as FileList | null,
      classList: { add: vi.fn(), remove: vi.fn() },
      addEventListener: (type: string, fn: (ev: unknown) => void) => {
        const list = listeners.get(type) ?? [];
        list.push(fn);
        listeners.set(type, list);
      },
      setPointerCapture: vi.fn(),
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }),
      click: vi.fn(),
      ...extra,
    });

    const fileInput = makeEl();
    const canvas = makeEl({
      getContext: () => null,
      toBlob: (cb: (b: Blob | null) => void) => cb(null),
    });
    const map: Record<string, ReturnType<typeof makeEl>> = {
      '[data-fb-shot-details]': makeEl(),
      '[data-fb-shot-badge]': makeEl(),
      '[data-fb-shot-drop]': makeEl(),
      '[data-fb-shot-pick]': makeEl(),
      '[data-fb-shot-input]': fileInput,
      '[data-fb-shot-preview]': makeEl(),
      '[data-fb-shot-canvas]': canvas,
      '[data-fb-shot-undo]': makeEl(),
      '[data-fb-shot-remove]': makeEl(),
      '[data-fb-shot-error]': makeEl(),
    };
    const container = {
      querySelector: (sel: string) => map[sel] ?? null,
    } as unknown as HTMLElement;
    const pasteTarget = makeEl() as unknown as HTMLElement;

    const origImage = globalThis.Image;
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    class FakeImage {
      naturalWidth = 200;
      naturalHeight = 100;
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) {
        queueMicrotask(() => this.onload?.());
      }
    }
    vi.stubGlobal('Image', FakeImage);
    URL.createObjectURL = vi.fn(() => 'blob:fake-shot');
    URL.revokeObjectURL = vi.fn();

    try {
      const ctrl = mountFeedbackScreenshot({ container, pasteTarget });
      expect(ctrl).not.toBeNull();
      const rawFile = new File([new Uint8Array([1, 2, 3])], 'privat-lonn.png', {
        type: 'image/png',
      });
      fileInput.files = [rawFile] as unknown as FileList;
      for (const fn of listeners.get('change') ?? []) fn({});
      await new Promise((resolve) => setTimeout(resolve, 10));

      expect(ctrl!.hasFile()).toBe(true);
      await expect(ctrl!.exportFile()).rejects.toThrow();
    } finally {
      vi.stubGlobal('Image', origImage);
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });
});
