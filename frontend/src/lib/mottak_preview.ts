/**
 * Safe, race-free inline preview lifecycle for incoming email/uploaded
 * attachments on `/innkommende/`.
 *
 * Centralizes:
 * - Monotonic request sequencing + `AbortController` so rapid document switches
 *   or re-renders cancel superseded fetches and never leak an orphaned `blob:` URL.
 * - Strict MIME checking (`application/pdf` or safe raster images only) BEFORE
 *   calling `URL.createObjectURL(blob)` so non-previewable or fallback
 *   `application/octet-stream` blobs never allocate unused object URLs.
 * - Automatic `pagehide` revocation so object URLs are released on navigation.
 */

import { fetchIncomingMailBlob } from './api';
import { canPreviewPdfInline } from './chatpdf';
import { show } from './dom';
import { t } from './i18n';

const SAFE_PREVIEW_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
]);

export interface MailPreviewDom {
  wrap: HTMLElement;
  imgSlot: HTMLElement;
  pdfFrame: HTMLIFrameElement;
  pdfFallback: HTMLElement;
}

export interface MailPreviewController {
  load(companyId: number, mailId: number): Promise<void>;
  revoke(): void;
  getCurrentUrl(): string | null;
}

export function createMailPreviewController(options: {
  dom: MailPreviewDom;
  isStillSelected: (mailId: number) => boolean;
  fetchBlob?: (companyId: number, mailId: number, signal?: AbortSignal) => Promise<Blob | null>;
  inlinePdfSupported?: () => boolean;
}): MailPreviewController {
  const { dom, isStillSelected } = options;
  const fetchBlob = options.fetchBlob ?? fetchIncomingMailBlob;
  const inlinePdfSupported = options.inlinePdfSupported ?? canPreviewPdfInline;

  let currentUrl: string | null = null;
  let activeAbort: AbortController | null = null;
  let requestSeq = 0;

  const revokeUrlOnly = (): void => {
    if (currentUrl !== null) {
      URL.revokeObjectURL(currentUrl);
      currentUrl = null;
    }
  };

  const revoke = (): void => {
    requestSeq += 1;
    if (activeAbort !== null) {
      activeAbort.abort();
      activeAbort = null;
    }
    revokeUrlOnly();
    dom.imgSlot.replaceChildren();
    dom.pdfFrame.removeAttribute('src');
    show(dom.imgSlot, false);
    show(dom.pdfFrame, false);
    show(dom.pdfFallback, false);
    show(dom.wrap, false);
  };

  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('pagehide', revoke);
  }

  const load = async (companyId: number, mailId: number): Promise<void> => {
    revoke();
    const seq = ++requestSeq;
    const controller = new AbortController();
    activeAbort = controller;

    let blob: Blob | null;
    try {
      blob = await fetchBlob(companyId, mailId, controller.signal);
    } catch {
      return;
    } finally {
      if (activeAbort === controller) activeAbort = null;
    }

    // Discard stale responses if another preview started, preview was closed,
    // or the user switched to another document while fetching.
    if (seq !== requestSeq || controller.signal.aborted || !isStillSelected(mailId)) {
      return;
    }
    if (blob === null) return;

    const safeType = blob.type.toLowerCase().split(';', 1)[0]?.trim() ?? '';
    const isPdf = safeType === 'application/pdf';
    const isImage = SAFE_PREVIEW_IMAGE_TYPES.has(safeType);
    if (!isPdf && !isImage) return;

    // Defensively revoke any previous URL before assigning the new one.
    revokeUrlOnly();
    const objectUrl = URL.createObjectURL(blob);
    currentUrl = objectUrl;

    if (isPdf) {
      if (inlinePdfSupported()) {
        dom.pdfFrame.src = `${objectUrl}#navpanes=0`;
        show(dom.pdfFrame, true);
        show(dom.pdfFallback, false);
      } else {
        show(dom.pdfFrame, false);
        show(dom.pdfFallback, true);
      }
      show(dom.wrap, true);
    } else {
      const img = document.createElement('img');
      img.alt = t('Forhåndsvisning av mottatt vedlegg', 'Preview of received attachment');
      img.src = objectUrl;
      dom.imgSlot.replaceChildren(img);
      show(dom.imgSlot, true);
      show(dom.wrap, true);
    }
  };

  return {
    load,
    revoke,
    getCurrentUrl: () => currentUrl,
  };
}
