/**
 * On-demand download helper for invoice PDF merged with visual extra attachments
 * (`GET /api/v1/companies/{id}/faktura/{doc_id}/pdf-med-vedlegg`).
 */

import { ApiError, downloadFakturaMergedPdf, type Faktura } from '../api';
import { setStatus } from '../dom';
import { t } from '../i18n';

export async function triggerMergedFakturaPdfDownload(
  companyId: number,
  doc: Pick<Faktura, 'id' | 'document_number'>,
  button: HTMLButtonElement,
  statusEl: HTMLElement | null,
): Promise<void> {
  const prevLabel = button.textContent ?? t('Last ned PDF med vedlegg', 'Download PDF with attachments');
  button.disabled = true;
  button.textContent = t('Lager PDF …', 'Building PDF …');
  if (statusEl) setStatus(statusEl, '');

  const numPart = doc.document_number ? doc.document_number.replace(/[^A-Za-z0-9_-]+/g, '-') : `utkast-${doc.id}`;
  const fallbackName = `faktura-${numPart}-med-vedlegg.pdf`;

  try {
    const { blob, filename, skippedCount } = await downloadFakturaMergedPdf(
      companyId,
      doc.id,
      fallbackName,
    );
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.append(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 4000);

    if (statusEl && skippedCount > 0) {
      setStatus(
        statusEl,
        skippedCount === 1
          ? t(
              'PDF med vedlegg er lastet ned. 1 vedlegg ble hoppet over fordi filformatet ikke kan slås sammen i PDF.',
              'PDF with attachments downloaded. 1 attachment was skipped because its file format cannot be merged into PDF.',
            )
          : t(
              `PDF med vedlegg er lastet ned. ${skippedCount} vedlegg ble hoppet over fordi filformatet ikke kan slås sammen i PDF.`,
              `PDF with attachments downloaded. ${skippedCount} attachments were skipped because their file formats cannot be merged into PDF.`,
            ),
        'ok',
      );
    }
  } catch (error: unknown) {
    if (statusEl) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned PDF med vedlegg.', 'Could not download PDF with attachments.'),
      );
    }
  } finally {
    button.disabled = false;
    button.textContent = prevLabel;
  }
}
