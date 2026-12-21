import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  buildRemovedAttachmentsDetails,
  createRemoveAttachmentButton,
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
  hidden: boolean;
  open: boolean;
  disabled: boolean;
  href: string;
  download: string;
  type: string;
  attributes: Record<string, string>;
  children: FakeNode[];
  listeners: Record<string, Array<() => void>>;
  append: (...nodes: Array<FakeNode | string>) => void;
  replaceChildren: (...nodes: Array<FakeNode | string>) => void;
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
    open: false,
    disabled: false,
    href: '',
    download: '',
    type: '',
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

  it('builds and syncs collapsible removed-attachments audit drawer', () => {
    installFakeDom('nb');
    const empty = buildRemovedAttachmentsDetails(12, []) as unknown as FakeNode;
    expect(empty.hidden).toBe(true);
    expect(empty.children).toHaveLength(0);

    syncRemovedAttachmentsDetails(empty as unknown as HTMLDetailsElement, 12, [SAMPLE_REMOVED]);
    expect(empty.hidden).toBe(false);
    expect(empty.children).toHaveLength(2);
    expect(empty.children[0]?.textContent).toBe('Vis 1 fjernet vedlegg');
    const item = empty.children[1]?.children[0];
    expect(item?.children[0]?.href).toContain('/api/v1/companies/12/dokument/77');
    expect(item?.children[0]?.textContent).toBe('feil-faktura.pdf');
    expect(item?.children[2]?.textContent).toBe(
      `Fjernet ${isoDate('2026-12-16')} av Kari Nordmann · Feil PDF`,
    );
  });
});
