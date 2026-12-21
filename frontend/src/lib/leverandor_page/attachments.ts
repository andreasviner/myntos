/**
 * Supplier invoice attachment list, upload control, and audit-trailed removal
 * controls for `/leverandorfaktura/`.
 */

import {
  ApiError,
  attachSupplierInvoiceDocument,
  documentUrl,
  removeDocument,
} from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import {
  buildRemovedAttachmentsDetails,
  createRemoveAttachmentButton,
  removeAttachmentErrorText,
} from '../bilag-attachments';
import { clearStatus, setStatus } from '../dom';
import { fileSize } from '../format';
import { t } from '../i18n';

export function appendSupplierInvoiceAttachments(
  details: HTMLElement,
  options: {
    companyId: number;
    invoice: SupplierInvoiceFx;
    mayWrite: boolean;
    listStatus: HTMLElement;
    refreshList: () => Promise<void>;
  },
): void {
  const { companyId, invoice, mayWrite, listStatus, refreshList } = options;
  if (invoice.attachments.length > 0) {
    const filesList = document.createElement('ul');
    filesList.className = 'inv-files-list';
    for (const att of invoice.attachments) {
      const li = document.createElement('li');
      const link = document.createElement('a');
      link.textContent = `${att.filename} (${fileSize(att.byte_size)})`;
      link.href = documentUrl(companyId, att.id);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      li.append(link);
      if (mayWrite) {
        li.append(
          createRemoveAttachmentButton({
            filename: att.filename,
            variant: 'link',
            onRemove: async () => {
              clearStatus(listStatus);
              await removeDocument(companyId, att.id);
              setStatus(
                listStatus,
                t(
                  'Vedlegget er fjernet fra bilaget og lagret i revisjonssporet.',
                  'Attachment removed from the voucher and kept in the audit trail.',
                ),
                'ok',
              );
              await refreshList();
            },
            onError: (error: unknown) => {
              setStatus(listStatus, removeAttachmentErrorText(error));
            },
          }),
        );
      }
      filesList.append(li);
    }
    details.append(filesList);
  }
  const removed = invoice.removed_attachments ?? [];
  if (removed.length > 0) {
    details.append(buildRemovedAttachmentsDetails(companyId, removed));
  }
}

export function createSupplierAttachControl(options: {
  companyId: number;
  invoice: SupplierInvoiceFx;
  listStatus: HTMLElement;
  refreshList: () => Promise<void>;
}): HTMLLabelElement {
  const { companyId, invoice, listStatus, refreshList } = options;
  const attachLabel = document.createElement('label');
  attachLabel.className = 'btn btn-ghost btn-small attach-label';
  attachLabel.append(t('Legg ved bilag', 'Attach document'));
  const attachInput = document.createElement('input');
  attachInput.className = 'attach-input';
  attachInput.type = 'file';
  attachInput.accept = '.pdf,image/*';
  attachInput.addEventListener('change', () => {
    const file = attachInput.files?.[0];
    attachInput.value = '';
    if (!file) return;
    clearStatus(listStatus);
    void attachSupplierInvoiceDocument(companyId, invoice.id, file)
      .then(async () => {
        setStatus(
          listStatus,
          t(
            `La ved ${file.name} på leverandørfaktura ${invoice.invoice_number}.`,
            `Attached ${file.name} to supplier invoice ${invoice.invoice_number}.`,
          ),
          'ok',
        );
        await refreshList();
      })
      .catch((error: unknown) => {
        setStatus(
          listStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke lagt ved filen.', 'Could not attach the file.'),
        );
      });
  });
  attachLabel.append(attachInput);
  return attachLabel;
}
