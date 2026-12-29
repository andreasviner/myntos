import { afterEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  requestBlob: vi.fn(),
}));
const domMocks = vi.hoisted(() => ({
  triggerBlobDownload: vi.fn(),
}));

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    requestBlob: (...args: unknown[]) => apiMocks.requestBlob(...args),
  };
});

vi.mock('./dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./dom')>();
  return {
    ...actual,
    triggerBlobDownload: (...args: unknown[]) => domMocks.triggerBlobDownload(...args),
  };
});

import {
  buildRemovedAttachmentsDetails,
  createRemoveAttachmentButton,
  createVoucherDocumentDownloadButton,
  downloadVoucherDocument,
  removeAttachmentConfirmMessage,
  removedAttachmentMetaText,
  removedAttachmentsSummaryLabel,
  syncRemovedAttachmentsDetails,
  type RemovedAttachmentLike,
} from './bilag-attachments';
import { isoDate } from './format';

interface FakeNode {
  tagName: string;
  className: string;
  textContent: string;
  title: string;
  hidden: boolean;
  open: boolean;
  disabled: boolean;
  href: string;
  download: string;
  type: string;
  dataset: Record<string, string>;
  attributes: Record<string, string>;
  children: FakeNode[];
  listeners: Record<string, Array<() => void>>;
  append: (...nodes: Array<FakeNode | string>) => void;
  replaceChildren: (...nodes: Array<FakeNode | string>) => void;
  setAttribute: (name: string, value: string) => void;
  getAttribute: (name: string) => string | null;
  removeAttribute: (name: string) => void;
  addEventListener: (event: string, fn: () => void) => void;
  click: () => void;
}

function makeNode(tag: string): FakeNode {
  const node: FakeNode = {
    tagName: tag.toUpperCase(),
    className: '',
    textContent: '',
    title: '',
    hidden: false,
    open: false,
    disabled: false,
    href: '',
    download: '',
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
    replaceChildren(...nodes) {
      node.children = [];
      node.append(...nodes);
    },
    setAttribute(name, value) {
      node.attributes[name] = value;
    },
    getAttribute(name) {
      return node.attributes[name] ?? null;
    },
    removeAttribute(name) {
      delete node.attributes[name];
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

function installFakeDom(lang: 'nb' | 'en' = 'nb'): void {
  vi.stubGlobal('document', {
    documentElement: { lang, dataset: { lang } },
    createElement: (tag: string) => makeNode(tag),
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  apiMocks.requestBlob.mockReset();
  domMocks.triggerBlobDownload.mockReset();
});

const SAMPLE_REMOVED: RemovedAttachmentLike = {
  id: 77,
  filename: 'feil-faktura.pdf',
  content_type: 'application/pdf',
  byte_size: 4096,
  removed_at: '2026-12-16T18:30:00+00:00',
  removed_by_name: 'Kari Nordmann',
  removed_reason: 'Feil PDF',
};

describe('bilag-attachments helpers', () => {
  it('formats confirmation, summary, and metadata in Norwegian and English', () => {
    installFakeDom('nb');
    const nbDate = isoDate('2026-12-16');
    expect(removeAttachmentConfirmMessage('test.pdf')).toContain('bokføringsloven § 13');
    expect(removedAttachmentsSummaryLabel(1)).toBe('Vis 1 fjernet vedlegg');
    expect(removedAttachmentsSummaryLabel(3)).toBe('Vis 3 fjernede vedlegg');
    expect(removedAttachmentMetaText(SAMPLE_REMOVED)).toBe(
      `Fjernet ${nbDate} av Kari Nordmann · Feil PDF`,
    );

    installFakeDom('en');
    const enDate = isoDate('2026-12-16');
    expect(removeAttachmentConfirmMessage('test.pdf')).toContain('Bookkeeping Act § 13');
    expect(removedAttachmentsSummaryLabel(1)).toBe('Show 1 removed attachment');
    expect(removedAttachmentsSummaryLabel(2)).toBe('Show 2 removed attachments');
    expect(removedAttachmentMetaText(SAMPLE_REMOVED)).toBe(
      `Removed ${enDate} by Kari Nordmann · Feil PDF`,
    );
  });

  it('aborts when user cancels confirmation and invokes onRemove when confirmed', async () => {
    installFakeDom('nb');
    const onRemove = vi.fn().mockResolvedValue(undefined);
    const btn = createRemoveAttachmentButton({
      filename: 'feil.pdf',
      variant: 'link',
      onRemove,
      confirm: () => false,
    }) as unknown as FakeNode;
    expect(btn.textContent).toBe('Fjern');
    expect(btn.getAttribute('aria-label')).toBe('Fjern feil.pdf');
    btn.click();
    expect(onRemove).not.toHaveBeenCalled();
    expect(btn.disabled).toBe(false);

    const confirmedBtn = createRemoveAttachmentButton({
      filename: 'feil.pdf',
      variant: 'ghost',
      onRemove,
      confirm: () => true,
    }) as unknown as FakeNode;
    confirmedBtn.click();
    expect(confirmedBtn.disabled).toBe(true);
    expect(confirmedBtn.textContent).toBe('Fjerner …');
    await Promise.resolve();
    expect(onRemove).toHaveBeenCalledTimes(1);
  });

  it('re-enables button and calls onError when removal rejects', async () => {
    installFakeDom('nb');
    const err = new Error('boom');
    const onError = vi.fn();
    const btn = createRemoveAttachmentButton({
      filename: 'feil.pdf',
      onRemove: () => Promise.reject(err),
      onError,
      confirm: () => true,
    }) as unknown as FakeNode;

    btn.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(btn.disabled).toBe(false);
    expect(btn.textContent).toBe('Fjern');
    expect(onError).toHaveBeenCalledWith(err);
  });

  it('builds and syncs collapsible removed-attachments audit drawer with tenant-walled blob downloads', async () => {
    installFakeDom('nb');
    const blob = new Blob(['%PDF-1.7'], { type: 'application/pdf' });
    apiMocks.requestBlob.mockResolvedValue(blob);
    const onDownloadError = vi.fn();

    const empty = buildRemovedAttachmentsDetails(12, []) as unknown as FakeNode;
    expect(empty.hidden).toBe(true);
    expect(empty.children).toHaveLength(0);

    syncRemovedAttachmentsDetails(
      empty as unknown as HTMLDetailsElement,
      12,
      [{ ...SAMPLE_REMOVED, filename: '../../feil\r\n-faktura.pdf' }],
      { onDownloadError },
    );
    expect(empty.hidden).toBe(false);
    expect(empty.children).toHaveLength(2);
    expect(empty.children[0]?.textContent).toBe('Vis 1 fjernet vedlegg');
    const item = empty.children[1]?.children[0];
    const btn = item?.children[0];
    expect(btn?.tagName).toBe('BUTTON');
    expect(btn?.href).toBe('');
    expect(btn?.textContent).toBe('../../feil\r\n-faktura.pdf');
    expect(btn?.getAttribute('data-no-translate')).toBe('');
    expect(item?.children[2]?.textContent).toBe(
      `Fjernet ${isoDate('2026-12-16')} av Kari Nordmann · Feil PDF`,
    );

    btn?.click();
    await vi.waitFor(() => expect(domMocks.triggerBlobDownload).toHaveBeenCalledTimes(1));
    expect(apiMocks.requestBlob).toHaveBeenCalledWith('/api/v1/companies/12/dokument/77', {
      cache: 'no-store',
    });
    expect(domMocks.triggerBlobDownload).toHaveBeenCalledWith(blob, '_.._feil-faktura.pdf', 4000);
    expect(onDownloadError).not.toHaveBeenCalled();
  });

  it('guards voucher document downloads against invalid IDs, double-clicks, and network errors', async () => {
    installFakeDom('nb');
    const onError = vi.fn();
    await downloadVoucherDocument({
      companyId: 0,
      attachmentId: 77,
      filename: 'bad.pdf',
      onError,
    });
    expect(apiMocks.requestBlob).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);

    let resolveBlob!: (blob: Blob) => void;
    apiMocks.requestBlob.mockImplementation(
      () => new Promise<Blob>((resolve) => { resolveBlob = resolve; }),
    );
    const btn = createVoucherDocumentDownloadButton({
      companyId: 12,
      attachmentId: 88,
      filename: 'kvittering.pdf',
      onError,
    }) as unknown as FakeNode;
    btn.click();
    btn.click();
    expect(apiMocks.requestBlob).toHaveBeenCalledTimes(1);
    expect(btn.disabled).toBe(true);
    expect(btn.getAttribute('aria-busy')).toBe('true');
    const blob = new Blob(['ok'], { type: 'application/pdf' });
    resolveBlob(blob);
    await vi.waitFor(() => expect(domMocks.triggerBlobDownload).toHaveBeenCalledTimes(1));
    expect(btn.disabled).toBe(false);
    expect(btn.getAttribute('aria-busy')).toBeNull();
  });

  it('prevents double-click re-entrancy and recovers if onRemove throws synchronously', async () => {
    installFakeDom('nb');
    let resolveRemove!: () => void;
    const onRemove = vi.fn(() => new Promise<void>((res) => { resolveRemove = res; }));
    const btn = createRemoveAttachmentButton({
      filename: 'feil.pdf',
      onRemove,
      confirm: () => true,
    }) as unknown as FakeNode;

    btn.click();
    btn.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(onRemove).toHaveBeenCalledTimes(1);
    resolveRemove();

    const onError = vi.fn();
    const syncThrowBtn = createRemoveAttachmentButton({
      filename: 'feil.pdf',
      onRemove: () => {
        throw new Error('sync failure');
      },
      onError,
      confirm: () => true,
    }) as unknown as FakeNode;

    syncThrowBtn.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(syncThrowBtn.disabled).toBe(false);
    expect(syncThrowBtn.textContent).toBe('Fjern');
    expect(onError).toHaveBeenCalledTimes(1);
  });
});
