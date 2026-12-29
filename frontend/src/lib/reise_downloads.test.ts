import { beforeEach, describe, expect, it, vi } from 'vitest';

const requestBlobMock = vi.fn();
const triggerBlobDownloadMock = vi.fn();

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    requestBlob: (...args: unknown[]) => requestBlobMock(...args),
  };
});

vi.mock('./dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./dom')>();
  return {
    ...actual,
    triggerBlobDownload: (...args: unknown[]) => triggerBlobDownloadMock(...args),
  };
});

import { ApiError } from './api';
import { downloadTravelClaimAttachment, triggerReisePdfDownload } from './reise_editor';

function makeFakeButton(): HTMLButtonElement {
  const attrs = new Map<string, string>();
  return {
    tagName: 'BUTTON',
    disabled: false,
    dataset: {} as DOMStringMap,
    setAttribute(name: string, value: string) {
      attrs.set(name, value);
    },
    getAttribute(name: string) {
      return attrs.get(name) ?? null;
    },
    removeAttribute(name: string) {
      attrs.delete(name);
    },
  } as unknown as HTMLButtonElement;
}

function makeFakeStatus(): HTMLElement {
  const attrs = new Map<string, string>();
  return {
    textContent: '',
    hidden: true,
    dataset: {} as DOMStringMap,
    hasAttribute(name: string) {
      return attrs.has(name);
    },
    setAttribute(name: string, value: string) {
      attrs.set(name, value);
    },
  } as unknown as HTMLElement;
}

describe('reise secure blob downloads', () => {
  beforeEach(() => {
    requestBlobMock.mockReset();
    triggerBlobDownloadMock.mockReset();
  });

  it('downloads travel claim attachments through requestBlob with sanitized filename', async () => {
    const blob = new Blob(['pdf-bytes'], { type: 'application/pdf' });
    requestBlobMock.mockResolvedValueOnce(blob);
    const btn = makeFakeButton();
    const statusEl = makeFakeStatus();

    await downloadTravelClaimAttachment({
      companyId: 12,
      attachmentId: 41,
      filename: '../../kvittering\r\n"2026:01*?.pdf',
      trigger: btn,
      statusEl,
    });

    expect(requestBlobMock).toHaveBeenCalledWith('/api/v1/companies/12/dokument/41', {
      cache: 'no-store',
    });
    expect(triggerBlobDownloadMock).toHaveBeenCalledWith(blob, '_.._kvittering202601.pdf', 4000);
    expect(btn.disabled).toBe(false);
    expect(btn.dataset.downloading).toBeUndefined();
    expect(btn.getAttribute('aria-busy')).toBeNull();
    expect(statusEl.textContent).toBe('');
  });

  it('rejects non-positive or non-integer company/attachment IDs before calling fetch', async () => {
    const statusEl = makeFakeStatus();
    await downloadTravelClaimAttachment({
      companyId: 0,
      attachmentId: 41,
      filename: 'kvittering.pdf',
      statusEl,
    });
    await downloadTravelClaimAttachment({
      companyId: 12,
      attachmentId: -5,
      filename: 'kvittering.pdf',
      statusEl,
    });
    expect(requestBlobMock).not.toHaveBeenCalled();
    expect(triggerBlobDownloadMock).not.toHaveBeenCalled();
    expect(statusEl.textContent).toContain('Ugyldig');
  });

  it('blocks duplicate clicks while an attachment download is in flight and surfaces ApiError', async () => {
    let rejectPending!: (err: unknown) => void;
    requestBlobMock.mockImplementationOnce(
      () =>
        new Promise<Blob>((_resolve, reject) => {
          rejectPending = reject;
        }),
    );
    const btn = makeFakeButton();
    const statusEl = makeFakeStatus();

    const first = downloadTravelClaimAttachment({
      companyId: 12,
      attachmentId: 7,
      filename: 'tog.pdf',
      trigger: btn,
      statusEl,
    });
    expect(btn.disabled).toBe(true);
    expect(btn.getAttribute('aria-busy')).toBe('true');

    // Second click while in flight must be ignored.
    await downloadTravelClaimAttachment({
      companyId: 12,
      attachmentId: 7,
      filename: 'tog.pdf',
      trigger: btn,
      statusEl,
    });
    expect(requestBlobMock).toHaveBeenCalledTimes(1);

    rejectPending(new ApiError(403, 'Ingen tilgang til vedlegget.', 'forbidden'));
    await first;

    expect(btn.disabled).toBe(false);
    expect(statusEl.textContent).toBe('Ingen tilgang til vedlegget.');
    expect(triggerBlobDownloadMock).not.toHaveBeenCalled();
  });

  it('sanitizes filenames in triggerReisePdfDownload and delegates to triggerBlobDownload', () => {
    const blob = new Blob(['pdf'], { type: 'application/pdf' });
    triggerReisePdfDownload(blob, '../reiseregning\n-7.pdf');
    expect(triggerBlobDownloadMock).toHaveBeenCalledWith(blob, '_reiseregning-7.pdf', 4000);
  });
});
