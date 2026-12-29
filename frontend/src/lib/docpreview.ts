/**
 * Shared XSS-safe inline document preview (PDF and raster images) for voucher
 * attachments on `/manuelt-bilag/` and `/kontantstrom/`.
 *
 * Follows docs/frontend-conventions.md:
 * - Zero `innerHTML` (pure `document.createElement` + `textContent`).
 * - Never frames API URLs directly (`GET /api/v1/companies/{id}/dokument/{id}`
 *   sends `X-Frame-Options: DENY` and `Content-Disposition: attachment`).
 *   Instead fetches a company-walled, content-type-verified Blob through
 *   `fetchDocumentBlob`, creates a tracked `blob:` URL, and revokes it via
 *   `PdfUrlRegistry` when the list re-renders or the page unloads.
 * - Checks `canPreviewPdfInline()` before offering an inline PDF iframe and
 *   always keeps a working download link beside the preview.
 */

import { ApiError, documentUrl, fetchDocumentBlob, type AttachmentInfo } from './api';
import { createRemoveAttachmentButton } from './bilag-attachments';
import { canPreviewPdfInline, type PdfUrlRegistry } from './chatpdf';
import { show } from './dom';
import { fileSize } from './format';
import { t } from './i18n';

export type AttachmentPreviewKind = 'pdf' | 'image' | null;

const PREVIEWABLE_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/jpg',
  'image/webp',
  'image/gif',
  'image/heic',
  'image/heif',
]);

/** Determine whether a voucher attachment can be previewed safely inline. */
export function attachmentPreviewKind(
  attachment: Pick<AttachmentInfo, 'content_type' | 'filename'>,
): AttachmentPreviewKind {
  const mime = attachment.content_type.toLowerCase().split(';', 1)[0]?.trim() ?? '';
  if (mime === 'application/pdf') return 'pdf';
  if (PREVIEWABLE_IMAGE_TYPES.has(mime)) return 'image';
  if ((mime === '' || mime === 'application/octet-stream') && /\.pdf$/i.test(attachment.filename)) {
    return 'pdf';
  }
  return null;
}

export interface AttachmentPreviewOptions {
  companyId: number;
  attachment: AttachmentInfo;
  /** Registry that revokes created `blob:` URLs when the list re-renders or unloads. */
  urlRegistry?: PdfUrlRegistry;
  /** Open the inline preview immediately (used when deep-linking to `#bilag-<id>`). */
  autoOpen?: boolean;
  /** Compact height variant for table detail rows (`/kontantstrom/`). */
  compact?: boolean;
  /** Override for unit tests. */
  fetchBlob?: (companyId: number, attachmentId: number) => Promise<Blob | null>;
  /** Override for unit tests. */
  inlinePdfSupported?: boolean;
  /** Optional audit-trailed removal action shown beside «Last ned». */
  onRemove?: () => Promise<void>;
  /** Called if `onRemove` rejects. */
  onRemoveError?: (error: unknown) => void;
}

export interface AttachmentPreviewElements {
  kind: AttachmentPreviewKind;
  toggleButton: HTMLButtonElement | null;
  openTabButton: HTMLButtonElement | null;
  downloadLink: HTMLAnchorElement;
  errorNote: HTMLParagraphElement;
  pane: HTMLDivElement;
  setOpen(open: boolean): void;
}

function isAbortError(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (
    typeof DOMException !== 'undefined' &&
    error instanceof DOMException &&
    error.name === 'AbortError'
  ) {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

function isSafePreviewBlobForKind(blob: Blob, kind: AttachmentPreviewKind): boolean {
  const mime = blob.type.toLowerCase().split(';', 1)[0]?.trim() ?? '';
  if (kind === 'pdf') return mime === 'application/pdf';
  if (kind === 'image') return PREVIEWABLE_IMAGE_TYPES.has(mime);
  return false;
}

/**
 * Create the interactive controls and inline preview pane for one voucher
 * attachment without assuming a specific surrounding layout.
 */
export function createAttachmentPreview(
  options: AttachmentPreviewOptions,
): AttachmentPreviewElements {
  const { companyId, attachment } = options;
  const kind = attachmentPreviewKind(attachment);
  const inlinePdfSupported = options.inlinePdfSupported ?? canPreviewPdfInline();
  const canPreviewInline = kind === 'image' || (kind === 'pdf' && inlinePdfSupported);
  const customFetcher = options.fetchBlob;
  const regSignal = options.urlRegistry?.signal?.();

  let blobUrl: string | null = null;
  let blobPromise: Promise<string | null> | null = null;
  let untrackedPagehideRegistered = false;

  const trackUrl = (created: string): string => {
    if (options.urlRegistry !== undefined) {
      return options.urlRegistry.track(created);
    }
    if (
      !untrackedPagehideRegistered &&
      typeof window !== 'undefined' &&
      typeof window.addEventListener === 'function'
    ) {
      untrackedPagehideRegistered = true;
      window.addEventListener(
        'pagehide',
        () => {
          if (blobUrl !== null) {
            URL.revokeObjectURL(blobUrl);
            blobUrl = null;
          }
        },
        { once: true },
      );
    }
    return created;
  };

  const ensureBlobUrl = (): Promise<string | null> => {
    if (regSignal?.aborted) return Promise.resolve(null);
    if (blobUrl !== null) return Promise.resolve(blobUrl);
    if (blobPromise !== null) return blobPromise;
    const req =
      customFetcher !== undefined
        ? customFetcher(companyId, attachment.id)
        : fetchDocumentBlob(companyId, attachment.id, regSignal);
    blobPromise = req
      .then((blob) => {
        if (regSignal?.aborted) {
          blobPromise = null;
          return null;
        }
        if (blob === null || !isSafePreviewBlobForKind(blob, kind)) {
          blobPromise = null;
          return null;
        }
        const created = URL.createObjectURL(blob);
        blobUrl = trackUrl(created);
        return blobUrl;
      })
      .catch((error: unknown) => {
        blobPromise = null;
        if (isAbortError(error, regSignal)) return null;
        throw error;
      });
    return blobPromise;
  };

  const downloadLink = document.createElement('a');
  downloadLink.className = 'btn btn-ghost btn-small';
  downloadLink.href = documentUrl(companyId, attachment.id);
  downloadLink.download = attachment.filename;
  downloadLink.textContent = t('Last ned', 'Download');

  const errorNote = document.createElement('p');
  errorNote.className = 'doc-preview-err';
  errorNote.hidden = true;

  const pane = document.createElement('div');
  pane.className = options.compact ? 'doc-preview doc-preview--compact' : 'doc-preview';
  pane.hidden = true;

  const status = document.createElement('p');
  status.className = 'doc-preview-status';
  status.hidden = true;

  let mediaEl: HTMLIFrameElement | HTMLImageElement | null = null;
  if (kind === 'pdf') {
    const frame = document.createElement('iframe');
    frame.className = 'doc-preview-frame';
    frame.title = attachment.filename;
    frame.hidden = true;
    mediaEl = frame;
    pane.append(status, frame);
  } else if (kind === 'image') {
    const img = document.createElement('img');
    img.className = 'doc-preview-img';
    img.alt = attachment.filename;
    img.decoding = 'async';
    img.hidden = true;
    mediaEl = img;
    pane.append(status, img);
  } else {
    pane.append(status);
  }

  let previewOpen = false;
  let toggleButton: HTMLButtonElement | null = null;

  const closedLabel = (): string =>
    kind === 'image' ? t('Vis bilde', 'View image') : t('Vis PDF', 'View PDF');
  const openLabel = (): string =>
    kind === 'image' ? t('Skjul bilde', 'Hide image') : t('Skjul PDF', 'Hide PDF');

  const loadPreview = (): void => {
    if (mediaEl === null) return;
    if (mediaEl.src !== '' && !mediaEl.hidden) return;
    show(mediaEl, false);
    status.textContent = t('Laster forhåndsvisning …', 'Loading preview …');
    show(status, true);
    void ensureBlobUrl()
      .then((url) => {
        if (regSignal?.aborted) return;
        if (url === null) {
          status.textContent = t(
            'Vi fikk ikke vist dokumentet her. Bruk «Last ned» i stedet.',
            'Could not display the document here. Use "Download" instead.',
          );
          show(status, true);
          return;
        }
        mediaEl.src = kind === 'pdf' ? `${url}#navpanes=0&view=FitH` : url;
        show(status, false);
        show(mediaEl, true);
      })
      .catch((error: unknown) => {
        if (regSignal?.aborted) return;
        status.textContent =
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke vist dokumentet her. Bruk «Last ned» i stedet.',
                'Could not display the document here. Use "Download" instead.',
              );
        show(status, true);
      });
  };

  const setOpen = (open: boolean): void => {
    if (!canPreviewInline) return;
    previewOpen = open;
    show(pane, open);
    if (toggleButton !== null) {
      toggleButton.setAttribute('aria-expanded', open ? 'true' : 'false');
      toggleButton.textContent = open ? openLabel() : closedLabel();
    }
    if (open) {
      loadPreview();
    }
  };

  if (canPreviewInline) {
    toggleButton = document.createElement('button');
    toggleButton.type = 'button';
    toggleButton.className = 'btn btn-ghost btn-small';
    toggleButton.dataset.docPreviewToggle = String(attachment.id);
    toggleButton.setAttribute('aria-expanded', 'false');
    toggleButton.textContent = closedLabel();
    toggleButton.addEventListener('click', () => {
      setOpen(!previewOpen);
    });
  }

  let openTabButton: HTMLButtonElement | null = null;
  if (kind === 'pdf' || kind === 'image') {
    openTabButton = document.createElement('button');
    openTabButton.type = 'button';
    openTabButton.className = 'btn btn-ghost btn-small';
    openTabButton.textContent = t('Åpne i ny fane', 'Open in new tab');
    openTabButton.addEventListener('click', () => {
      show(errorNote, false);
      errorNote.textContent = '';
      openTabButton!.disabled = true;
      void ensureBlobUrl()
        .then((url) => {
          if (regSignal?.aborted) return;
          if (url === null) {
            errorNote.textContent = t(
              'Fikk ikke åpnet dokumentet i ny fane. Bruk «Last ned».',
              'Could not open the document in a new tab. Use "Download".',
            );
            show(errorNote, true);
            return;
          }
          window.open(url, '_blank', 'noopener,noreferrer');
        })
        .catch((error: unknown) => {
          if (regSignal?.aborted) return;
          errorNote.textContent =
            error instanceof ApiError
              ? error.message
              : t(
                  'Fikk ikke hentet dokumentet akkurat nå.',
                  'Could not fetch the document right now.',
                );
          show(errorNote, true);
        })
        .finally(() => {
          openTabButton!.disabled = false;
        });
    });
  }

  if (options.autoOpen && canPreviewInline) {
    setOpen(true);
  }

  return {
    kind,
    toggleButton,
    openTabButton,
    downloadLink,
    errorNote,
    pane,
    setOpen,
  };
}

/**
 * Render a full voucher attachment list item (`<li class="doc-item">`) with
 * badge, filename, size, inline preview toggle, open-in-new-tab, and download
 * controls, plus its collapsible inline PDF/image preview pane.
 */
export function renderAttachmentItem(options: AttachmentPreviewOptions): HTMLLIElement {
  const { attachment } = options;
  const preview = createAttachmentPreview(options);

  const item = document.createElement('li');
  item.className = 'doc-item';

  const row = document.createElement('div');
  row.className = 'doc-item-row';

  const meta = document.createElement('div');
  meta.className = 'doc-item-meta';

  const badge = document.createElement('span');
  badge.className = 'badge';
  badge.textContent =
    preview.kind === 'pdf'
      ? 'PDF'
      : preview.kind === 'image'
        ? t('Bilde', 'Image')
        : t('Fil', 'File');

  const name = document.createElement('span');
  name.className = 'doc-item-name';
  name.textContent = attachment.filename;

  const size = document.createElement('span');
  size.className = 'doc-item-size muted';
  size.textContent = fileSize(attachment.byte_size);

  meta.append(badge, name, size);

  const actions = document.createElement('div');
  actions.className = 'doc-item-actions';
  if (preview.toggleButton !== null) actions.append(preview.toggleButton);
  if (preview.openTabButton !== null) actions.append(preview.openTabButton);
  actions.append(preview.downloadLink);
  if (options.onRemove !== undefined) {
    actions.append(
      createRemoveAttachmentButton({
        filename: attachment.filename,
        variant: 'ghost',
        onRemove: options.onRemove,
        onError: options.onRemoveError,
      }),
    );
  }

  row.append(meta, actions);
  item.append(row, preview.errorNote, preview.pane);
  return item;
}
