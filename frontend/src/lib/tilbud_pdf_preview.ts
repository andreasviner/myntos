/**
 * Inline PDF preview card controller for `/tilbud/`.
 *
 * Extracted from `tilbud_controller.ts` so blob-URL lifecycle and inline PDF
 * error handling stay cohesive and `tilbud_controller.ts` stays below the
 * frontend file-size soft cap.
 */

import { ApiError, fetchQuotePdf, quotePdfUrl, type QuoteResponse } from './api';
import { createRequestSequence } from './async_guards';
import { setStatus, show } from './dom';
import { t } from './i18n';
import { localizedKindLabel } from './tilbud_list_render';

export interface TilbudPdfPreviewElements {
  card: HTMLDivElement;
  title: HTMLHeadingElement;
  download: HTMLAnchorElement;
  close: HTMLButtonElement;
  status: HTMLParagraphElement;
  frame: HTMLIFrameElement;
}

export interface TilbudPdfPreviewController {
  open: (companyId: number, quote: QuoteResponse) => Promise<void>;
  close: () => void;
}

export function createTilbudPdfPreview(
  elements: TilbudPdfPreviewElements,
): TilbudPdfPreviewController {
  let previewObjectUrl: string | null = null;
  const previewSeq = createRequestSequence();

  function revokePreviewUrl(): void {
    if (previewObjectUrl !== null) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }
  }

  function close(): void {
    previewSeq.invalidate();
    revokePreviewUrl();
    elements.frame.src = 'about:blank';
    show(elements.frame, false);
    show(elements.card, false);
    setStatus(elements.status, '');
  }

  async function open(companyId: number, quote: QuoteResponse): Promise<void> {
    close();
    const ticket = previewSeq.next();
    elements.title.textContent = `${localizedKindLabel(quote.kind)} ${quote.quote_number} (PDF)`;
    elements.download.href = quotePdfUrl(companyId, quote.id);
    show(elements.card, true);

    if (!navigator.pdfViewerEnabled) {
      setStatus(
        elements.status,
        t(
          'Nettleseren din viser ikke PDF direkte inne på siden. Bruk «Last ned PDF» i stedet.',
          'Your browser does not display PDFs inline. Use "Download PDF" instead.',
        ),
      );
      return;
    }

    setStatus(elements.status, t('Henter PDF …', 'Loading PDF …'), 'ok');
    try {
      const blob = await fetchQuotePdf(companyId, quote.id);
      if (!previewSeq.isCurrent(ticket)) return;
      if (blob === null) {
        setStatus(
          elements.status,
          t(
            'Vi fikk ikke vist PDF-en her. Bruk «Last ned PDF» i stedet.',
            'Could not display the PDF here. Use "Download PDF" instead.',
          ),
        );
        return;
      }
      revokePreviewUrl();
      previewObjectUrl = URL.createObjectURL(blob);
      elements.frame.src = previewObjectUrl;
      setStatus(elements.status, '');
      show(elements.frame, true);
      elements.card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (error: unknown) {
      if (!previewSeq.isCurrent(ticket)) return;
      setStatus(
        elements.status,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke hente PDF.', 'Could not load PDF.'),
      );
    }
  }

  elements.close.addEventListener('click', close);
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('pagehide', revokePreviewUrl);
  }

  return { open, close };
}
