import { el, setStatus, show } from '../dom';
import { t } from '../i18n';
import { message, node } from './state';

const SAFE_PREVIEW_IMAGE_TYPES: ReadonlySet<string> = new Set([
  'image/png',
  'image/jpeg',
  'image/gif',
  'image/webp',
  'image/heic',
]);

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
  let mottakPreviewSeq = 0;

  function clearMottakPreviewUrl(): void {
    if (mottakPreviewUrl !== null) {
      URL.revokeObjectURL(mottakPreviewUrl);
      mottakPreviewUrl = null;
    }
    mottakPreviewFrame.removeAttribute('src');
    mottakPreviewImgWrap.replaceChildren();
    show(mottakPreviewFrame, false);
    show(mottakPreviewImgWrap, false);
    show(mottakPreviewFallback, false);
    show(mottakPreviewStage, false);
    show(mottakPreviewDownload, false);
  }

  mottakPreviewDialog.addEventListener('close', () => {
    mottakPreviewSeq += 1;
    clearMottakPreviewUrl();
    setStatus(mottakPreviewStatus, '');
    show(mottakPreviewLoading, false);
  });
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
        mottakPreviewDownload.href = fallbackUrl;
        mottakPreviewDownload.download = filename;
        show(mottakPreviewDownload, true);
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
      mottakPreviewDownload.href = fallbackUrl;
      mottakPreviewDownload.download = filename;
      show(mottakPreviewDownload, true);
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
