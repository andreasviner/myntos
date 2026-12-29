/**
 * Shared XSS-safe DOM renderer for AI-generated PDF cards inside KI chat
 * windows (`/ki/`, the «? Hjelp» drawer, and `/kontohjelp/`).
 *
 * Follows docs/frontend-conventions.md:
 * - Zero `innerHTML` (pure `document.createElement` + `textContent`).
 * - Never frames the API URL directly (every API route sends
 *   `X-Frame-Options: DENY` and `Content-Disposition: attachment`); instead
 *   fetches a verified `application/pdf` Blob through `fetchKiChatDocumentPdf`
 *   and frames its object URL only when `navigator.pdfViewerEnabled !== false`.
 * - Keeps a working «Last ned PDF» download button beside every preview, and
 *   tracks every created object URL for clean revocation on thread switches.
 */

import {
  ApiError,
  fetchKiChatDocumentPdf,
  kiChatDocumentPdfUrl,
  type ChatPdfDocument,
  type ChatPdfKind,
} from './api';
import { show } from './dom';
import { isEnglish, t } from './i18n';
import { createLoaderMarkSvg } from './mascot';

export interface PdfUrlRegistry {
  track(url: string): string;
  revokeAll(): void;
  /** Optional abort signal triggered on `revokeAll()` so in-flight PDF fetches abort cleanly. */
  signal?: () => AbortSignal;
}

/** Tracks `blob:` object URLs created inside a chat panel so switching threads frees memory. */
export function createPdfUrlRegistry(): PdfUrlRegistry {
  const urls = new Set<string>();
  let controller = new AbortController();
  return {
    track(url: string): string {
      urls.add(url);
      return url;
    },
    revokeAll(): void {
      controller.abort();
      controller = new AbortController();
      for (const url of urls) {
        URL.revokeObjectURL(url);
      }
      urls.clear();
    },
    signal(): AbortSignal {
      return controller.signal;
    },
  };
}

/** Human-readable file size label (for example `14 kB` or `1,2 MB`). */
export function formatPdfBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 kB';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${Math.max(1, Math.round(kb))} kB`;
  const mb = kb / 1024;
  const formatted = mb.toFixed(1);
  return `${isEnglish() ? formatted : formatted.replace('.', ',')} MB`;
}

/** Human-readable page count + file size metadata separated by middle dots. */
export function formatPdfMeta(doc: Pick<ChatPdfDocument, 'page_count' | 'byte_size' | 'filename'>): string {
  const pages = Math.max(1, doc.page_count);
  const pageLabel =
    pages === 1
      ? t('1 side', '1 page')
      : t(`${pages} sider`, `${pages} pages`);
  return `${pageLabel} · ${formatPdfBytes(doc.byte_size)} · ${doc.filename}`;
}

export function pdfKindLabel(kind: ChatPdfKind): string {
  return kind === 'rapport'
    ? t('Regnskapsrapport', 'Accounting report')
    : t('PDF-dokument', 'PDF document');
}

export function canPreviewPdfInline(): boolean {
  return typeof navigator !== 'undefined' && navigator.pdfViewerEnabled !== false;
}

/**
 * Compact live status indicator shown below streamed prose while the model is
 * composing and rendering a `myntos-pdf` block.
 */
export function renderBuildingPdfCard(label?: string | null): HTMLElement {
  const row = document.createElement('div');
  row.className = 'chat-pdf-building';
  row.setAttribute('role', 'status');
  row.setAttribute('aria-live', 'polite');

  const icon = document.createElement('span');
  icon.className = 'chat-pdf-building-icon';
  icon.setAttribute('aria-hidden', 'true');
  icon.append(createLoaderMarkSvg({ size: 22, shadow: false, label: '' }));

  const text = document.createElement('span');
  text.className = 'chat-pdf-building-text';
  const cleaned = label?.trim() ?? '';
  text.textContent = cleaned !== '' ? cleaned : t('Bygger PDF …', 'Building PDF …');

  row.append(icon, text);
  return row;
}

export interface RenderChatPdfOptions {
  companyId: number | null;
  threadId: number | null;
  /** Compact height variant for the narrow «? Hjelp» side drawer. */
  compact?: boolean;
  /** Registry that revokes created object URLs when the chat list resets. */
  urlRegistry?: PdfUrlRegistry;
  /** Override for unit tests. */
  fetchPdf?: (companyId: number, threadId: number, documentId: number) => Promise<Blob | null>;
  /** Override for unit tests. */
  inlineViewerSupported?: boolean;
}

/**
 * Build an interactive PDF card supporting both inline chat preview
 * (`display_mode === 'forhandsvisning'`) and compact download mode
 * (`display_mode === 'nedlasting'`), with toggleable inline preview and
 * open-in-new-tab actions.
 */
export function renderChatPdfCard(
  doc: ChatPdfDocument,
  options: RenderChatPdfOptions,
): HTMLElement {
  const inlineSupported = options.inlineViewerSupported ?? canPreviewPdfInline();
  const customFetcher = options.fetchPdf;
  const regSignal = options.urlRegistry?.signal?.();
  const ready =
    doc.document_id !== null && options.companyId !== null && options.threadId !== null;

  const card = document.createElement('div');
  card.className = options.compact ? 'chat-pdf-card chat-pdf-card--compact' : 'chat-pdf-card';
  card.dataset.displayMode = doc.display_mode;
  card.dataset.docKind = doc.doc_kind;
  if (doc.document_id !== null) {
    card.dataset.documentId = String(doc.document_id);
  }

  // Header: badges + title + subtitle + file metadata
  const head = document.createElement('div');
  head.className = 'chat-pdf-head';

  const badges = document.createElement('div');
  badges.className = 'chat-pdf-badges';

  const pdfBadge = document.createElement('span');
  pdfBadge.className = 'chat-pdf-badge';
  pdfBadge.textContent = 'PDF';

  const kindBadge = document.createElement('span');
  kindBadge.className = 'chat-pdf-kind';
  kindBadge.textContent = pdfKindLabel(doc.doc_kind);

  badges.append(pdfBadge, kindBadge);
  head.append(badges);

  const meta = document.createElement('span');
  meta.className = 'chat-pdf-meta';
  meta.textContent = formatPdfMeta(doc);
  head.append(meta);

  const title = document.createElement('h4');
  title.className = 'chat-pdf-title';
  title.textContent = doc.title;

  card.append(head, title);

  if (doc.subtitle !== null && doc.subtitle.trim() !== '') {
    const subtitle = document.createElement('p');
    subtitle.className = 'chat-pdf-subtitle';
    subtitle.textContent = doc.subtitle;
    card.append(subtitle);
  }

  // Streaming placeholder before `ferdig` returns the persisted document_id.
  if (!ready) {
    const preparing = document.createElement('p');
    preparing.className = 'chat-pdf-status';
    preparing.textContent = t('Klargjør PDF …', 'Preparing PDF …');
    card.append(preparing);
    return card;
  }

  const companyId = options.companyId!;
  const threadId = options.threadId!;
  const documentId = doc.document_id!;
  const downloadHref = kiChatDocumentPdfUrl(companyId, threadId, documentId);

  let blobUrl: string | null = null;
  let blobPromise: Promise<string | null> | null = null;

  const ensureBlobUrl = (): Promise<string | null> => {
    if (regSignal?.aborted) return Promise.resolve(null);
    if (blobUrl !== null) return Promise.resolve(blobUrl);
    if (blobPromise !== null) return blobPromise;
    const req =
      customFetcher !== undefined
        ? customFetcher(companyId, threadId, documentId)
        : fetchKiChatDocumentPdf(companyId, threadId, documentId, regSignal);
    blobPromise = req
      .then((blob) => {
        if (regSignal?.aborted) {
          blobPromise = null;
          return null;
        }
        if (blob === null || blob.type.toLowerCase() !== 'application/pdf') {
          blobPromise = null;
          return null;
        }
        const created = URL.createObjectURL(blob);
        blobUrl = options.urlRegistry ? options.urlRegistry.track(created) : created;
        return blobUrl;
      })
      .catch((error: unknown) => {
        blobPromise = null;
        throw error;
      });
    return blobPromise;
  };

  // Actions bar
  const actions = document.createElement('div');
  actions.className = 'chat-pdf-actions';

  const downloadLink = document.createElement('a');
  downloadLink.className =
    doc.display_mode === 'nedlasting' || !inlineSupported
      ? 'btn btn-primary btn-small'
      : 'btn btn-ghost btn-small';
  downloadLink.href = downloadHref;
  downloadLink.download = doc.filename;
  downloadLink.textContent = t('Last ned PDF', 'Download PDF');
  actions.append(downloadLink);

  // Preview pane (built upfront so toggling is instant and preserves loaded frame)
  const previewPane = document.createElement('div');
  previewPane.className = 'chat-pdf-preview';
  previewPane.hidden = true;

  const previewStatus = document.createElement('p');
  previewStatus.className = 'chat-pdf-status';
  previewStatus.hidden = true;

  const previewFrame = document.createElement('iframe');
  previewFrame.className = 'chat-pdf-frame';
  previewFrame.title = doc.title;
  previewFrame.hidden = true;

  previewPane.append(previewStatus, previewFrame);

  let previewOpen = false;
  let toggleBtn: HTMLButtonElement | null = null;

  const loadPreviewIntoFrame = (): void => {
    if (previewFrame.src !== '' && !previewFrame.hidden) return;
    show(previewFrame, false);
    previewStatus.textContent = t('Lager forhåndsvisning …', 'Loading preview …');
    show(previewStatus, true);
    void ensureBlobUrl()
      .then((url) => {
        if (regSignal?.aborted) return;
        if (url === null) {
          previewStatus.textContent = t(
            'Vi fikk ikke vist PDF-en her. Last den ned i stedet.',
            'Could not display the PDF here. Download it instead.',
          );
          show(previewStatus, true);
          return;
        }
        previewFrame.src = `${url}#navpanes=0&view=FitH`;
        show(previewStatus, false);
        show(previewFrame, true);
      })
      .catch((error: unknown) => {
        if (regSignal?.aborted) return;
        previewStatus.textContent =
          error instanceof ApiError
            ? error.message
            : t(
                'Vi fikk ikke vist PDF-en her. Last den ned i stedet.',
                'Could not display the PDF here. Download it instead.',
              );
        show(previewStatus, true);
      });
  };

  const setPreviewOpen = (open: boolean): void => {
    previewOpen = open;
    show(previewPane, open);
    if (toggleBtn !== null) {
      toggleBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      toggleBtn.textContent = open
        ? t('Skjul forhåndsvisning', 'Hide preview')
        : t('Forhåndsvis i chatten', 'Preview in chat');
    }
    if (open) {
      loadPreviewIntoFrame();
    }
  };

  if (inlineSupported) {
    toggleBtn = document.createElement('button');
    toggleBtn.type = 'button';
    toggleBtn.className =
      doc.display_mode === 'forhandsvisning'
        ? 'btn btn-primary btn-small'
        : 'btn btn-ghost btn-small';
    toggleBtn.setAttribute('aria-expanded', 'false');
    toggleBtn.textContent = t('Forhåndsvis i chatten', 'Preview in chat');
    toggleBtn.addEventListener('click', () => {
      setPreviewOpen(!previewOpen);
    });
    actions.append(toggleBtn);
  }

  const openTabBtn = document.createElement('button');
  openTabBtn.type = 'button';
  openTabBtn.className = 'btn btn-ghost btn-small';
  openTabBtn.textContent = t('Åpne i ny fane', 'Open in new tab');
  const openErr = document.createElement('p');
  openErr.className = 'chat-pdf-err';
  openErr.setAttribute('role', 'alert');
  openErr.hidden = true;

  openTabBtn.addEventListener('click', () => {
    openErr.hidden = true;
    openErr.textContent = '';
    openTabBtn.disabled = true;
    void ensureBlobUrl()
      .then((url) => {
        if (regSignal?.aborted) return;
        if (url === null) {
          openErr.textContent = t(
            'Fikk ikke åpnet PDF-en i ny fane. Bruk «Last ned PDF».',
            'Could not open the PDF in a new tab. Use "Download PDF".',
          );
          openErr.hidden = false;
          return;
        }
        window.open(url, '_blank', 'noopener,noreferrer');
      })
      .catch((error: unknown) => {
        if (regSignal?.aborted) return;
        openErr.textContent =
          error instanceof ApiError
            ? error.message
            : t('Fikk ikke hentet PDF-en akkurat nå.', 'Could not fetch the PDF right now.');
        openErr.hidden = false;
      })
      .finally(() => {
        openTabBtn.disabled = false;
      });
  });
  actions.append(openTabBtn);

  card.append(actions, openErr);

  if (inlineSupported) {
    card.append(previewPane);
    if (doc.display_mode === 'forhandsvisning') {
      setPreviewOpen(true);
    }
  } else if (doc.display_mode === 'forhandsvisning') {
    const mobileNote = document.createElement('p');
    mobileNote.className = 'chat-pdf-status';
    mobileNote.textContent = t(
      'Nettleseren din viser ikke PDF inne på siden. Bruk «Last ned PDF» for å åpne dokumentet.',
      'Your browser does not display PDFs inline. Use "Download PDF" to open the document.',
    );
    card.append(mobileNote);
  }

  return card;
}
