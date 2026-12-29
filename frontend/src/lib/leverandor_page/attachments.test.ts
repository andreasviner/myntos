import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const requestBlobMock = vi.fn();
const removeDocumentMock = vi.fn();
const attachSupplierInvoiceDocumentMock = vi.fn();
const triggerBlobDownloadMock = vi.fn();

vi.mock('../api', async () => {
  const actual = await vi.importActual<typeof import('../api')>('../api');
  return {
    ...actual,
    requestBlob: (...args: unknown[]) => requestBlobMock(...args),
    removeDocument: (...args: unknown[]) => removeDocumentMock(...args),
    attachSupplierInvoiceDocument: (...args: unknown[]) =>
      attachSupplierInvoiceDocumentMock(...args),
  };
});

vi.mock('../dom', async () => {
  const actual = await vi.importActual<typeof import('../dom')>('../dom');
  return {
    ...actual,
    triggerBlobDownload: (...args: unknown[]) => triggerBlobDownloadMock(...args),
  };
});

import { ApiError } from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import {
  appendSupplierInvoiceAttachments,
  downloadSupplierAttachment,
  sanitizeAttachmentFilename,
} from './attachments';

type Listener = (ev?: unknown) => void;

class FakeEl {
  tagName: string;
  className = '';
  type = '';
  textContent = '';
  title = '';
  disabled = false;
  hidden = false;
  dataset: Record<string, string> = {};
  attrs = new Map<string, string>();
  children: FakeEl[] = [];
  listeners = new Map<string, Listener[]>();

  constructor(tag: string) {
    this.tagName = tag.toUpperCase();
  }
  setAttribute(name: string, value: string): void {
    this.attrs.set(name, value);
  }
  getAttribute(name: string): string | null {
    return this.attrs.get(name) ?? null;
  }
  hasAttribute(name: string): boolean {
    return this.attrs.has(name);
  }
  removeAttribute(name: string): void {
    this.attrs.delete(name);
  }
  append(...nodes: FakeEl[]): void {
    this.children.push(...nodes);
  }
  addEventListener(event: string, fn: Listener): void {
    const list = this.listeners.get(event) ?? [];
    list.push(fn);
    this.listeners.set(event, list);
  }
  click(): void {
    for (const fn of this.listeners.get('click') ?? []) fn({ target: this });
  }
  findAll(predicate: (el: FakeEl) => boolean): FakeEl[] {
    const out: FakeEl[] = [];
    if (predicate(this)) out.push(this);
    for (const child of this.children) out.push(...child.findAll(predicate));
    return out;
  }
}

describe('leverandor_page/attachments safe requestBlob downloads', () => {
  const origDoc = globalThis.document;

  beforeEach(() => {
    requestBlobMock.mockReset();
    removeDocumentMock.mockReset();
    attachSupplierInvoiceDocumentMock.mockReset();
    triggerBlobDownloadMock.mockReset();
    Object.defineProperty(globalThis, 'document', {
      value: {
        createElement: (tag: string) => new FakeEl(tag),
        documentElement: { lang: 'nb' },
      },
      configurable: true,
      writable: true,
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, 'document', {
      value: origDoc,
      configurable: true,
      writable: true,
    });
  });

  it('sanitizes filenames by stripping control chars, path separators, reserved chars, and leading dots', () => {
    expect(sanitizeAttachmentFilename('../../secret/inv:2026*.pdf\x00', 'fallback.pdf')).toBe(
      '_.._secret_inv2026.pdf',
    );
    expect(sanitizeAttachmentFilename('...hidden.pdf', 'fallback.pdf')).toBe('hidden.pdf');
    expect(sanitizeAttachmentFilename('   ', 'vedlegg-7')).toBe('vedlegg-7');
    expect(sanitizeAttachmentFilename(null, 'vedlegg-7')).toBe('vedlegg-7');
  });

  it('routes both active and removed § 13 attachments through requestBlob with zero raw <a> links', async () => {
    const blob = new Blob(['%PDF-1.7'], { type: 'application/pdf' });
    requestBlobMock.mockResolvedValue(blob);

    const details = new FakeEl('div');
    const listStatus = new FakeEl('p');
    const invoice = {
      id: 10,
      attachments: [
        {
          id: 41,
          filename: '../faktura-41.pdf',
          content_type: 'application/pdf',
          byte_size: 2048,
          sha256: 'abc',
        },
      ],
      removed_attachments: [
        {
          id: 42,
          filename: 'feil\\fil.pdf',
          content_type: 'application/pdf',
          byte_size: 1024,
          sha256: 'def',
          removed_at: '2026-04-01T10:00:00Z',
          removed_by_name: 'Kari',
          removed_reason: 'Feil fil',
        },
      ],
    } as unknown as SupplierInvoiceFx;

    appendSupplierInvoiceAttachments(details as unknown as HTMLElement, {
      companyId: 12,
      invoice,
      mayWrite: () => false,
      listStatus: listStatus as unknown as HTMLElement,
      refreshList: async () => undefined,
    });

    // Zero raw API <a> links anywhere in active or removed attachment markup.
    expect(details.findAll((n) => n.tagName === 'A')).toHaveLength(0);

    const buttons = details.findAll((n) => n.tagName === 'BUTTON');
    expect(buttons).toHaveLength(2);

    // Click active attachment download button.
    buttons[0]!.click();
    await vi.waitFor(() => expect(triggerBlobDownloadMock).toHaveBeenCalledTimes(1));
    expect(requestBlobMock).toHaveBeenNthCalledWith(
      1,
      '/api/v1/companies/12/dokument/41',
      { cache: 'no-store' },
    );
    expect(triggerBlobDownloadMock).toHaveBeenNthCalledWith(1, blob, '_faktura-41.pdf', 4000);

    // Click removed § 13 attachment download button.
    buttons[1]!.click();
    await vi.waitFor(() => expect(triggerBlobDownloadMock).toHaveBeenCalledTimes(2));
    expect(requestBlobMock).toHaveBeenNthCalledWith(
      2,
      '/api/v1/companies/12/dokument/42',
      { cache: 'no-store' },
    );
    expect(triggerBlobDownloadMock).toHaveBeenNthCalledWith(2, blob, 'feil_fil.pdf', 4000);
  });

  it('refuses invalid IDs, prevents double downloads, and surfaces ApiError in statusEl', async () => {
    const statusEl = new FakeEl('p');
    const trigger = new FakeEl('button');

    await downloadSupplierAttachment({
      companyId: 0,
      attachmentId: 5,
      filename: 'test.pdf',
      trigger: trigger as unknown as HTMLButtonElement,
      statusEl: statusEl as unknown as HTMLElement,
    });
    expect(requestBlobMock).not.toHaveBeenCalled();
    expect(statusEl.textContent).not.toBe('');

    let resolveBlob!: (b: Blob) => void;
    requestBlobMock.mockReturnValueOnce(
      new Promise<Blob>((resolve) => {
        resolveBlob = resolve;
      }),
    );

    const first = downloadSupplierAttachment({
      companyId: 12,
      attachmentId: 55,
      filename: 'ok.pdf',
      trigger: trigger as unknown as HTMLButtonElement,
      statusEl: statusEl as unknown as HTMLElement,
    });
    expect(trigger.disabled).toBe(true);
    expect(trigger.getAttribute('aria-busy')).toBe('true');

    // Overlapping second call while first is in flight is ignored.
    await downloadSupplierAttachment({
      companyId: 12,
      attachmentId: 55,
      filename: 'ok.pdf',
      trigger: trigger as unknown as HTMLButtonElement,
      statusEl: statusEl as unknown as HTMLElement,
    });
    expect(requestBlobMock).toHaveBeenCalledTimes(1);

    resolveBlob(new Blob(['ok'], { type: 'application/pdf' }));
    await first;
    expect(trigger.disabled).toBe(false);
    expect(trigger.getAttribute('aria-busy')).toBeNull();

    requestBlobMock.mockRejectedValueOnce(
      new ApiError(0, 'Vi stoppet en forespørsel for et annet selskap.', 'wrong-company'),
    );
    await downloadSupplierAttachment({
      companyId: 99,
      attachmentId: 55,
      filename: 'ok.pdf',
      trigger: trigger as unknown as HTMLButtonElement,
      statusEl: statusEl as unknown as HTMLElement,
    });
    expect(statusEl.textContent).toBe('Vi stoppet en forespørsel for et annet selskap.');
    expect(trigger.disabled).toBe(false);
  });
});
