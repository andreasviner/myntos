import { API_BASE_URL, WrongCompanyError, requestBlob } from '../api';
import { el, setStatus, show, triggerBlobDownload } from '../dom';
import { t } from '../i18n';
import { message, node } from './state';

const SAFE_PREVIEW_IMAGE_TYPES: ReadonlySet<string> = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/heic',
]);

/** Convert an API download URL from `lib/api` into a relative path for `requestBlob()`. */
export function apiRelativeDownloadPath(url: string, apiBaseUrl = API_BASE_URL): string | null {
  const base = apiBaseUrl.replace(/\/+$/, '');
  const path = base !== '' && url.startsWith(`${base}/`) ? url.slice(base.length) : url;
  return path.startsWith('/') && !path.startsWith('//') ? path : null;
}

export interface MottakPreviewController {
  openBlobPreview(
    blobPromise: Promise<Blob | null>,
    fallbackUrl: string,
    title: string,
    filename: string,
  ): Promise<void>;
}

export function createMottakPreviewController(): MottakPreviewController {
  const mottakPreviewDialog = el<HTMLDialogElement>('#mottak-preview-dialog');
  const mottakPreviewTitle = el('#mottak-preview-title');
  const mottakPreviewSub = el('#mottak-preview-sub');
  const mottakPreviewLoading = el('#mottak-preview-loading');
  const mottakPreviewStatus = el<HTMLParagraphElement>('#mottak-preview-status');
  const mottakPreviewStage = el('#mottak-preview-stage');
  const mottakPreviewFrame = el<HTMLIFrameElement>('#mottak-preview-frame');
  const mottakPreviewImgWrap = el<HTMLDivElement>('#mottak-preview-img-wrap');
  const mottakPreviewFallback = el('#mottak-preview-fallback');
  const mottakPreviewDownload = el<HTMLAnchorElement>('#mottak-preview-download');
  let mottakPreviewUrl: string | null = null;
  let activeFallbackPath: string | null = null;
  let activeFilename = 'bilag.pdf';
  let fallbackDownloadBusy = false;
  let mottakPreviewSeq = 0;

  function clearMottakPreviewUrl(): void {
    if (mottakPreviewUrl !== null) {
      URL.revokeObjectURL(mottakPreviewUrl);
      mottakPreviewUrl = null;
    }
    activeFallbackPath = null;
    mottakPreviewFrame.removeAttribute('src');
    mottakPreviewImgWrap.replaceChildren();
    mottakPreviewDownload.href = '#';
    mottakPreviewDownload.removeAttribute('download');
    show(mottakPreviewFrame, false);
    show(mottakPreviewImgWrap, false);
    show(mottakPreviewFallback, false);
    show(mottakPreviewStage, false);
    show(mottakPreviewDownload, false);
  }

  mottakPreviewDownload.addEventListener('click', (event) => {
    // When we already hold a tenant-verified blob: URL, allow native anchor download.
    if (mottakPreviewUrl !== null) return;
    event.preventDefault();
    if (fallbackDownloadBusy || activeFallbackPath === null) return;
    const downloadPath = activeFallbackPath;
    const downloadName = activeFilename;
    const seq = mottakPreviewSeq;
    fallbackDownloadBusy = true;
    setStatus(mottakPreviewStatus, '');
    void requestBlob(downloadPath)
      .then((blob) => {
        if (seq !== mottakPreviewSeq) return;
        triggerBlobDownload(blob, downloadName);
      })
      .catch((error: unknown) => {
        if (seq !== mottakPreviewSeq) return;
        if (error instanceof WrongCompanyError) {
          show(mottakPreviewDownload, false);
        }
        setStatus(
          mottakPreviewStatus,
          message(error, t('Fikk ikke lastet ned filen.', 'Could not download the file.')),
        );
      })
      .finally(() => {
        fallbackDownloadBusy = false;
      });
  });

  mottakPreviewDialog.addEventListener('close', () => {
    mottakPreviewSeq += 1;
    clearMottakPreviewUrl();
    setStatus(mottakPreviewStatus, '');
    show(mottakPreviewLoading, false);
  });
  window.addEventListener('pagehide', clearMottakPreviewUrl);
  el('#mottak-preview-close').addEventListener('click', () => mottakPreviewDialog.close());
  el('#mottak-preview-done').addEventListener('click', () => mottakPreviewDialog.close());

  async function openBlobPreview(
    blobPromise: Promise<Blob | null>,
    fallbackUrl: string,
    title: string,
    filename: string,
  ): Promise<void> {
    const seq = ++mottakPreviewSeq;
    clearMottakPreviewUrl();
    const fallbackPath = apiRelativeDownloadPath(fallbackUrl);
    activeFilename = filename;
    mottakPreviewTitle.textContent = title;
    mottakPreviewSub.textContent = filename;
    setStatus(mottakPreviewStatus, '');
    show(mottakPreviewLoading, true);
    if (!mottakPreviewDialog.open) {
      mottakPreviewDialog.showModal();
    }
    try {
      const blob = await blobPromise;
      if (seq !== mottakPreviewSeq || !mottakPreviewDialog.open) return;
      show(mottakPreviewLoading, false);
      if (blob === null) {
        activeFallbackPath = fallbackPath;
        show(mottakPreviewDownload, fallbackPath !== null);
        setStatus(
          mottakPreviewStatus,
          t(
            'Fikk ikke forhåndsvist dokumentet. Bruk Last ned fil under for å åpne det.',
            'Could not preview the document. Use Download file below to open it.',
          ),
        );
        return;
      }
      const url = URL.createObjectURL(blob);
      mottakPreviewUrl = url;
      mottakPreviewDownload.href = url;
      mottakPreviewDownload.download = filename;
      show(mottakPreviewDownload, true);
      show(mottakPreviewStage, true);
      const normalizedType = blob.type.split(';', 1)[0].trim().toLowerCase();
      if (SAFE_PREVIEW_IMAGE_TYPES.has(normalizedType)) {
        const img = node('img', undefined, 'mottak-preview-img');
        img.src = url;
        img.alt = title;
        mottakPreviewImgWrap.replaceChildren(img);
        show(mottakPreviewImgWrap, true);
      } else if (normalizedType === 'application/pdf' && navigator.pdfViewerEnabled !== false) {
        mottakPreviewFrame.src = url;
        show(mottakPreviewFrame, true);
      } else {
        show(mottakPreviewFallback, true);
      }
    } catch (error: unknown) {
      if (seq !== mottakPreviewSeq || !mottakPreviewDialog.open) return;
      show(mottakPreviewLoading, false);
      if (error instanceof WrongCompanyError) {
        activeFallbackPath = null;
        show(mottakPreviewDownload, false);
      } else {
        activeFallbackPath = fallbackPath;
        show(mottakPreviewDownload, fallbackPath !== null);
      }
      setStatus(
        mottakPreviewStatus,
        message(
          error,
          t(
            'Fikk ikke hentet dokumentet for forhåndsvisning.',
            'Could not load the document for preview.',
          ),
        ),
      );
    }
  }

  return { openBlobPreview };
}
