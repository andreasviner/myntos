import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ChatPdfDocument } from './api';
import {
  createPdfUrlRegistry,
  formatPdfBytes,
  formatPdfMeta,
  pdfKindLabel,
  renderBuildingPdfCard,
  renderChatPdfCard,
} from './chatpdf';

interface FakeNode {
  tagName: string;
  className: string;
  textContent: string;
  hidden: boolean;
  disabled: boolean;
  href: string;
  download: string;
  src: string;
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

function installFakeDom(): { revoked: string[]; opened: Array<[string, string, string]> } {
  let urlSeq = 0;
  const revoked: string[] = [];
  const opened: Array<[string, string, string]> = [];
  class FakeSvgElement {
    tagName = 'SVG';
    className = '';
    textContent = '';
    children: FakeNode[] = [];
  }
  vi.stubGlobal('SVGSVGElement', FakeSvgElement);
  vi.stubGlobal(
    'DOMParser',
    class {
      parseFromString(): { documentElement: FakeSvgElement } {
        return { documentElement: new FakeSvgElement() };
      }
    },
  );
  vi.stubGlobal('document', {
    documentElement: { dataset: {} },
    createElement: (tag: string) => makeNode(tag),
    createElementNS: (_ns: string, tag: string) => makeNode(tag),
    importNode: <T>(node: T): T => node,
  });
  vi.stubGlobal('window', {
    open: (url: string, target: string, features: string) => {
      opened.push([url, target, features]);
      return null;
    },
  });
  vi.stubGlobal('URL', {
    createObjectURL: () => `blob:myntos-test/${++urlSeq}`,
    revokeObjectURL: (url: string) => revoked.push(url),
  });
  return { revoked, opened };
}

const flushMicrotasks = async (): Promise<void> => {
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
};

const sampleDoc = (overrides: Partial<ChatPdfDocument> = {}): ChatPdfDocument => ({
  document_id: 42,
  title: 'Kvartalsnotat Q4',
  subtitle: '01.10.2026 - 07.12.2026',
  filename: 'kvartalsnotat-q4.pdf',
  display_mode: 'forhandsvisning',
  doc_kind: 'dokument',
  page_count: 2,
  byte_size: 14_336,
  ...overrides,
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('chatpdf formatting helpers', () => {
  it('formats sizes, page counts, and kinds cleanly in Norwegian and English', () => {
    expect(formatPdfBytes(512)).toBe('512 B');
    expect(formatPdfBytes(14_336)).toBe('14 kB');
    expect(formatPdfBytes(1_572_864)).toBe('1,5 MB');
    expect(formatPdfMeta(sampleDoc({ page_count: 1 }))).toBe('1 side · 14 kB · kvartalsnotat-q4.pdf');
    expect(formatPdfMeta(sampleDoc({ page_count: 3 }))).toBe('3 sider · 14 kB · kvartalsnotat-q4.pdf');
    expect(pdfKindLabel('rapport')).toBe('Regnskapsrapport');
    expect(pdfKindLabel('dokument')).toBe('PDF-dokument');

    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(formatPdfBytes(1_572_864)).toBe('1.5 MB');
    expect(formatPdfMeta(sampleDoc({ page_count: 2 }))).toBe('2 pages · 14 kB · kvartalsnotat-q4.pdf');
    expect(pdfKindLabel('rapport')).toBe('Accounting report');
  });
});

describe('renderChatPdfCard', () => {
  it('auto-loads inline preview in forhandsvisning mode, supports toggle, and revokes blob URLs', async () => {
    const { revoked, opened } = installFakeDom();
    const fetchPdf = vi.fn(async () => new Blob(['%PDF-1.4'], { type: 'application/pdf' }));
    const registry = createPdfUrlRegistry();

    const card = renderChatPdfCard(sampleDoc({ display_mode: 'forhandsvisning' }), {
      companyId: 12,
      threadId: 7,
      urlRegistry: registry,
      fetchPdf,
      inlineViewerSupported: true,
    }) as unknown as FakeNode;

    await flushMicrotasks();

    expect(fetchPdf).toHaveBeenCalledWith(12, 7, 42);
    const iframe = findAll(card, (n) => n.tagName === 'IFRAME')[0];
    expect(iframe).toBeDefined();
    expect(iframe?.hidden).toBe(false);
    expect(iframe?.src).toBe('blob:myntos-test/1#navpanes=0&view=FitH');

    const downloadLink = findAll(card, (n) => n.tagName === 'A')[0];
    expect(downloadLink?.href).toContain('/api/v1/companies/12/ki/samtaler/7/dokumenter/42/pdf');
    expect(downloadLink?.download).toBe('kvartalsnotat-q4.pdf');

    const buttons = findAll(card, (n) => n.tagName === 'BUTTON');
    const toggleBtn = buttons[0];
    const openTabBtn = buttons[1];
    expect(toggleBtn?.textContent).toBe('Skjul forhåndsvisning');
    expect(toggleBtn?.getAttribute('aria-expanded')).toBe('true');

    // Collapsing hides the preview pane without re-fetching.
    toggleBtn?.click();
    const previewPane = findAll(card, (n) => n.className === 'chat-pdf-preview')[0];
    expect(previewPane?.hidden).toBe(true);
    expect(toggleBtn?.textContent).toBe('Forhåndsvis i chatten');

    // Open in new tab reuses the already-fetched verified object URL.
    openTabBtn?.click();
    await flushMicrotasks();
    expect(fetchPdf).toHaveBeenCalledTimes(1);
    expect(opened).toEqual([['blob:myntos-test/1', '_blank', 'noopener,noreferrer']]);

    registry.revokeAll();
    expect(revoked).toEqual(['blob:myntos-test/1']);
  });

  it('starts collapsed with primary download button in nedlasting mode and previews on demand', async () => {
    installFakeDom();
    const fetchPdf = vi.fn(async () => new Blob(['%PDF-1.4'], { type: 'application/pdf' }));

    const card = renderChatPdfCard(sampleDoc({ display_mode: 'nedlasting', doc_kind: 'rapport' }), {
      companyId: 12,
      threadId: 7,
      fetchPdf,
      inlineViewerSupported: true,
    }) as unknown as FakeNode;

    await flushMicrotasks();
    expect(fetchPdf).not.toHaveBeenCalled();

    const downloadLink = findAll(card, (n) => n.tagName === 'A')[0];
    expect(downloadLink?.className).toContain('btn-primary');

    const previewPane = findAll(card, (n) => n.className === 'chat-pdf-preview')[0];
    expect(previewPane?.hidden).toBe(true);

    // User clicks "Forhåndsvis i chatten" to expand inline preview on demand.
    const toggleBtn = findAll(card, (n) => n.tagName === 'BUTTON')[0];
    expect(toggleBtn?.textContent).toBe('Forhåndsvis i chatten');
    toggleBtn?.click();
    await flushMicrotasks();

    expect(fetchPdf).toHaveBeenCalledWith(12, 7, 42);
    expect(previewPane?.hidden).toBe(false);
    const iframe = findAll(card, (n) => n.tagName === 'IFRAME')[0];
    expect(iframe?.src).toBe('blob:myntos-test/1#navpanes=0&view=FitH');
  });

  it('omits empty iframe when browser lacks inline PDF viewer and keeps download primary', async () => {
    installFakeDom();
    const fetchPdf = vi.fn(async () => new Blob(['%PDF-1.4'], { type: 'application/pdf' }));

    const card = renderChatPdfCard(sampleDoc({ display_mode: 'forhandsvisning' }), {
      companyId: 12,
      threadId: 7,
      fetchPdf,
      inlineViewerSupported: false,
    }) as unknown as FakeNode;

    await flushMicrotasks();
    expect(fetchPdf).not.toHaveBeenCalled();
    expect(findAll(card, (n) => n.tagName === 'IFRAME')).toHaveLength(0);
    const downloadLink = findAll(card, (n) => n.tagName === 'A')[0];
    expect(downloadLink?.className).toContain('btn-primary');
    const note = findAll(card, (n) => n.className === 'chat-pdf-status')[0];
    expect(note?.textContent).toContain('Last ned PDF');
  });

  it('shows streaming placeholder without fetching before document_id exists', async () => {
    installFakeDom();
    const fetchPdf = vi.fn(async () => new Blob(['%PDF-1.4'], { type: 'application/pdf' }));

    const card = renderChatPdfCard(sampleDoc({ document_id: null }), {
      companyId: 12,
      threadId: 7,
      fetchPdf,
      inlineViewerSupported: true,
    }) as unknown as FakeNode;

    await flushMicrotasks();
    expect(fetchPdf).not.toHaveBeenCalled();
    const status = findAll(card, (n) => n.className === 'chat-pdf-status')[0];
    expect(status?.textContent).toBe('Klargjør PDF …');
  });

  it('renders an inline building-PDF status indicator with Norwegian and English labels', () => {
    installFakeDom();
    const nbCard = renderBuildingPdfCard() as unknown as FakeNode;
    expect(nbCard.className).toBe('chat-pdf-building');
    expect(nbCard.getAttribute('role')).toBe('status');
    const nbText = findAll(nbCard, (n) => n.className === 'chat-pdf-building-text')[0];
    expect(nbText?.textContent).toBe('Bygger PDF …');

    const enCard = renderBuildingPdfCard('Building PDF …') as unknown as FakeNode;
    const enText = findAll(enCard, (n) => n.className === 'chat-pdf-building-text')[0];
    expect(enText?.textContent).toBe('Building PDF …');
  });

  it('retries after a transient null fetch and refuses non-PDF blobs before creating object URLs', async () => {
    const { opened } = installFakeDom();
    const fetchPdf = vi
      .fn<() => Promise<Blob | null>>()
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(new Blob(['<html>xss</html>'], { type: 'text/html' }))
      .mockResolvedValueOnce(new Blob(['%PDF-1.4'], { type: 'application/pdf' }));

    const card = renderChatPdfCard(sampleDoc({ display_mode: 'nedlasting' }), {
      companyId: 12,
      threadId: 7,
      fetchPdf,
      inlineViewerSupported: true,
    }) as unknown as FakeNode;

    const openTabBtn = findAll(card, (n) => n.tagName === 'BUTTON')[1];
    // 1st click: transient null -> shows error without permanently caching null.
    openTabBtn?.click();
    await flushMicrotasks();
    expect(opened).toEqual([]);

    // 2nd click: HTML blob is rejected before URL.createObjectURL / window.open.
    openTabBtn?.click();
    await flushMicrotasks();
    expect(opened).toEqual([]);

    // 3rd click: valid PDF succeeds cleanly.
    openTabBtn?.click();
    await flushMicrotasks();
    expect(fetchPdf).toHaveBeenCalledTimes(3);
    expect(opened).toEqual([['blob:myntos-test/1', '_blank', 'noopener,noreferrer']]);
  });

  it('does not leak a blob URL if revokeAll runs while fetchPdf is still in flight', async () => {
    const { revoked } = installFakeDom();
    const createObjectUrlSpy = vi.spyOn(URL, 'createObjectURL');
    let resolveBlob!: (blob: Blob | null) => void;
    const fetchPdf = vi.fn(
      () =>
        new Promise<Blob | null>((resolve) => {
          resolveBlob = resolve;
        }),
    );
    const registry = createPdfUrlRegistry();

    const card = renderChatPdfCard(sampleDoc({ display_mode: 'forhandsvisning' }), {
      companyId: 12,
      threadId: 7,
      urlRegistry: registry,
      fetchPdf,
      inlineViewerSupported: true,
    }) as unknown as FakeNode;

    // User switches thread before the PDF arrives.
    registry.revokeAll();
    resolveBlob(new Blob(['%PDF-1.4'], { type: 'application/pdf' }));
    await flushMicrotasks();

    expect(createObjectUrlSpy).not.toHaveBeenCalled();
    expect(revoked).toEqual([]);
    const iframe = findAll(card, (n) => n.tagName === 'IFRAME')[0];
    expect(iframe?.src).toBe('');
  });
});
