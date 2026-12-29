import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AttachmentInfo } from './api';
import { createPdfUrlRegistry } from './chatpdf';
import {
  attachmentPreviewKind,
  createAttachmentPreview,
  renderAttachmentItem,
} from './docpreview';

interface FakeNode {
  tagName: string;
  className: string;
  textContent: string;
  hidden: boolean;
  disabled: boolean;
  href: string;
  download: string;
  src: string;
  alt: string;
  decoding: string;
  title: string;
  type: string;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: FakeNode[];
  listeners: Record<string, Array<() => void>>;
  append: (...nodes: Array<FakeNode | string>) => void;
  setAttribute: (name: string, value: string) => void;
  getAttribute: (name: string) => string | null;
  addEventListener: (event: string, fn: () => void) => void;
  click: () => void;
}

function makeNode(tag: string): FakeNode {
  const node: FakeNode = {
    tagName: tag.toUpperCase(),
    className: '',
    textContent: '',
    hidden: false,
    disabled: false,
    href: '',
    download: '',
    src: '',
    alt: '',
    decoding: '',
    title: '',
    type: '',
    dataset: {},
    attributes: {},
    children: [],
    listeners: {},
    append(...nodes) {
      for (const child of nodes) {
        if (typeof child !== 'string') node.children.push(child);
      }
    },
    setAttribute(name, value) {
      node.attributes[name] = value;
    },
    getAttribute(name) {
      return node.attributes[name] ?? null;
    },
    addEventListener(event, fn) {
      (node.listeners[event] ??= []).push(fn);
    },
    click() {
      for (const fn of node.listeners['click'] ?? []) fn();
    },
  };
  return node;
}

function findAll(root: FakeNode, pred: (n: FakeNode) => boolean): FakeNode[] {
  const out: FakeNode[] = [];
  const walk = (n: FakeNode): void => {
    if (pred(n)) out.push(n);
    for (const child of n.children) walk(child);
  };
  walk(root);
  return out;
}

function installFakeDom(lang: 'nb' | 'en' = 'nb'): {
  revoked: string[];
  opened: Array<[string, string, string]>;
} {
  let urlSeq = 0;
  const revoked: string[] = [];
  const opened: Array<[string, string, string]> = [];
  vi.stubGlobal('document', {
    documentElement: { dataset: { lang } },
    createElement: (tag: string) => makeNode(tag),
  });
  vi.stubGlobal('window', {
    open: (url: string, target: string, features: string) => {
      opened.push([url, target, features]);
      return null;
    },
  });
  vi.stubGlobal('URL', {
    createObjectURL: () => `blob:myntos-doc-test/${++urlSeq}`,
    revokeObjectURL: (url: string) => revoked.push(url),
  });
  return { revoked, opened };
}

const flushMicrotasks = async (): Promise<void> => {
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
};

afterEach(() => {
  vi.unstubAllGlobals();
});

const samplePdf: AttachmentInfo = {
  id: 42,
  filename: 'laneavtale.pdf',
  content_type: 'application/pdf',
  byte_size: 48_000,
  sha256: 'a'.repeat(64),
};

const sampleImage: AttachmentInfo = {
  id: 43,
  filename: 'kvittering.png',
  content_type: 'image/png',
  byte_size: 12_000,
  sha256: 'b'.repeat(64),
};

describe('docpreview', () => {
  it('classifies PDFs and safe raster images while rejecting scriptable types', () => {
    expect(attachmentPreviewKind(samplePdf)).toBe('pdf');
    expect(attachmentPreviewKind(sampleImage)).toBe('image');
    expect(
      attachmentPreviewKind({ filename: 'signed.PDF', content_type: 'application/octet-stream' }),
    ).toBe('pdf');
    expect(attachmentPreviewKind({ filename: 'xss.svg', content_type: 'image/svg+xml' })).toBeNull();
    expect(attachmentPreviewKind({ filename: 'page.html', content_type: 'text/html' })).toBeNull();
  });

  it('auto-opens a PDF preview via a tracked blob URL and revokes it on cleanup', async () => {
    const { revoked, opened } = installFakeDom('nb');
    const registry = createPdfUrlRegistry();
    const fetchBlob = vi.fn(async () => new Blob(['%PDF-1.7'], { type: 'application/pdf' }));

    const item = renderAttachmentItem({
      companyId: 12,
      attachment: samplePdf,
      urlRegistry: registry,
      autoOpen: true,
      fetchBlob,
      inlinePdfSupported: true,
    }) as unknown as FakeNode;

    await flushMicrotasks();

    expect(fetchBlob).toHaveBeenCalledTimes(1);
    expect(fetchBlob).toHaveBeenCalledWith(12, 42);

    const frame = findAll(item, (n) => n.tagName === 'IFRAME')[0];
    expect(frame).toBeDefined();
    expect(frame?.hidden).toBe(false);
    expect(frame?.src).toBe('blob:myntos-doc-test/1#navpanes=0&view=FitH');

    const toggle = findAll(item, (n) => n.tagName === 'BUTTON' && n.textContent === 'Skjul PDF')[0];
    expect(toggle).toBeDefined();
    expect(toggle?.getAttribute('aria-expanded')).toBe('true');

    const openTab = findAll(
      item,
      (n) => n.tagName === 'BUTTON' && n.textContent === 'Åpne i ny fane',
    )[0];
    expect(openTab).toBeDefined();
    openTab?.click();
    await flushMicrotasks();
    // Reuses the cached blob URL rather than fetching twice.
    expect(fetchBlob).toHaveBeenCalledTimes(1);
    expect(opened).toEqual([['blob:myntos-doc-test/1', '_blank', 'noopener,noreferrer']]);

    const download = findAll(item, (n) => n.tagName === 'A')[0];
    expect(download?.download).toBe('laneavtale.pdf');
    expect(download?.href).toContain('/api/v1/companies/12/dokument/42');

    // Collapsing hides the pane without losing the cached frame.
    toggle?.click();
    expect(toggle?.textContent).toBe('Vis PDF');
    const pane = findAll(item, (n) => n.className.includes('doc-preview'))[0];
    expect(pane?.hidden).toBe(true);

    registry.revokeAll();
    expect(revoked).toEqual(['blob:myntos-doc-test/1']);
  });

  it('omits inline PDF toggle when browser lacks inline PDF support, while keeping tab and download', () => {
    installFakeDom('nb');
    const preview = createAttachmentPreview({
      companyId: 12,
      attachment: samplePdf,
      autoOpen: true,
      inlinePdfSupported: false,
    });

    expect(preview.toggleButton).toBeNull();
    expect(preview.openTabButton).not.toBeNull();
    expect(preview.downloadLink.download).toBe('laneavtale.pdf');
    expect(preview.pane.hidden).toBe(true);
  });

  it('previews raster images inline even when inline PDF viewer is disabled', async () => {
    installFakeDom('en');
    const fetchBlob = vi.fn(async () => new Blob(['PNG'], { type: 'image/png' }));
    const preview = createAttachmentPreview({
      companyId: 12,
      attachment: sampleImage,
      fetchBlob,
      inlinePdfSupported: false,
    });

    expect(preview.toggleButton?.textContent).toBe('View image');
    (preview.toggleButton as unknown as FakeNode).click();
    await flushMicrotasks();

    const img = findAll(preview.pane as unknown as FakeNode, (n) => n.tagName === 'IMG')[0];
    expect(img?.hidden).toBe(false);
    expect(img?.src).toBe('blob:myntos-doc-test/1');
    expect(preview.toggleButton?.textContent).toBe('Hide image');
  });

  it('shows a helpful message when fetching the document fails', async () => {
    installFakeDom('nb');
    const fetchBlob = vi.fn(async () => null);
    const preview = createAttachmentPreview({
      companyId: 12,
      attachment: samplePdf,
      fetchBlob,
      inlinePdfSupported: true,
    });

    (preview.toggleButton as unknown as FakeNode).click();
    await flushMicrotasks();

    const status = findAll(
      preview.pane as unknown as FakeNode,
      (n) => n.className === 'doc-preview-status',
    )[0];
    expect(status?.hidden).toBe(false);
    expect(status?.textContent).toContain('Last ned');
  });

  it('refuses scriptable or mismatched Blob MIME types without creating a blob URL', async () => {
    installFakeDom('nb');
    const createSpy = vi.fn(() => 'blob:should-not-happen');
    vi.stubGlobal('URL', {
      createObjectURL: createSpy,
      revokeObjectURL: vi.fn(),
    });

    const preview = createAttachmentPreview({
      companyId: 12,
      attachment: samplePdf,
      fetchBlob: vi.fn(async () => new Blob(['<script>alert(1)</script>'], { type: 'text/html' })),
      inlinePdfSupported: true,
    });

    (preview.toggleButton as unknown as FakeNode).click();
    await flushMicrotasks();

    expect(createSpy).not.toHaveBeenCalled();
    const frame = findAll(preview.pane as unknown as FakeNode, (n) => n.tagName === 'IFRAME')[0];
    expect(frame?.src).toBe('');
    expect(frame?.hidden).toBe(true);
  });

  it('does not leak a blob URL if urlRegistry.revokeAll() fires while fetch is in flight', async () => {
    const { revoked } = installFakeDom('nb');
    const registry = createPdfUrlRegistry();
    const createSpy = vi.fn(() => 'blob:leaked-after-revoke');
    vi.stubGlobal('URL', {
      createObjectURL: createSpy,
      revokeObjectURL: (url: string) => revoked.push(url),
    });

    let resolveFetch!: (blob: Blob | null) => void;
    const fetchBlob = vi.fn(
      () =>
        new Promise<Blob | null>((resolve) => {
          resolveFetch = resolve;
        }),
    );

    const preview = createAttachmentPreview({
      companyId: 12,
      attachment: samplePdf,
      urlRegistry: registry,
      fetchBlob,
      inlinePdfSupported: true,
    });

    (preview.toggleButton as unknown as FakeNode).click();
    registry.revokeAll();
    resolveFetch(new Blob(['%PDF-1.7'], { type: 'application/pdf' }));
    await flushMicrotasks();

    expect(createSpy).not.toHaveBeenCalled();
    const frame = findAll(preview.pane as unknown as FakeNode, (n) => n.tagName === 'IFRAME')[0];
    expect(frame?.src).toBe('');
  });
});
