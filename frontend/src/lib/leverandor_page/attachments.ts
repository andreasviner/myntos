/**
 * Supplier invoice attachment list, tenant-wall-checked blob downloads, upload
 * control, and audit-trailed removal controls for `/leverandorfaktura/`.
 *
 * Every document download (both active and removed § 13 attachments) flows
 * through `requestBlob()` so `assertActiveCompany()` before/after fetch,
 * explicit `Accept-Language: nb|en`, non-scriptable MIME neutralization, and
 * `pagehide`-safe object URL revocation are enforced instead of raw API hrefs.
 */

import {
  ApiError,
  attachSupplierInvoiceDocument,
  removeDocument,
  requestBlob,
} from '../api';
import type { SupplierInvoiceFx } from '../api_valuta_oppgjor';
import { refreshAfterWrite } from '../async_guards';
import {
  createRemoveAttachmentButton,
  removeAttachmentErrorText,
  removedAttachmentMetaText,
  removedAttachmentsSummaryLabel,
  type RemovedAttachmentLike,
} from '../bilag-attachments';
import { clearStatus, setStatus, triggerBlobDownload } from '../dom';
import { fileSize } from '../format';
import { t } from '../i18n';

const MAX_DOWNLOAD_FILENAME_LEN = 180;

/**
 * Sanitize a server- or user-supplied filename before handing it to `<a download>`.
 * Strips ASCII control characters, path separators, shell/OS-reserved characters,
 * and leading dots.
 */
export function sanitizeAttachmentFilename(
  raw: string | null | undefined,
  fallback: string,
): string {
  const safeFallback = fallback.trim() || 'vedlegg';
  if (typeof raw !== 'string') return safeFallback;
  const cleaned = raw
    .replace(/[\u0000-\u001f\u007f]/g, '')
    .replace(/[/\\]/g, '_')
    .replace(/["<>|:*?]/g, '')
    .replace(/^\.+/, '')
    .trim();
  return cleaned !== '' ? cleaned.slice(0, MAX_DOWNLOAD_FILENAME_LEN) : safeFallback;
}

function isPositiveSafeInt(value: number): boolean {
  return Number.isSafeInteger(value) && value >= 1;
}

/**
 * Download one company-scoped voucher attachment through `requestBlob()`,
 * enforcing the active-company tenant wall and safe MIME handling.
 */
export async function downloadSupplierAttachment(options: {
  companyId: number;
  attachmentId: number;
  filename: string;
  trigger?: HTMLButtonElement | null;
  statusEl?: HTMLElement | null;
}): Promise<void> {
  const { companyId, attachmentId, filename, trigger = null, statusEl = null } = options;
  if (trigger?.disabled || trigger?.dataset.downloading === 'true') return;

  if (!isPositiveSafeInt(companyId) || !isPositiveSafeInt(attachmentId)) {
    if (statusEl) {
      setStatus(
        statusEl,
        t('Ugyldig vedleggsadresse.', 'Invalid attachment address.'),
      );
    }
    return;
  }

  if (trigger !== null) {
    trigger.dataset.downloading = 'true';
    trigger.disabled = true;
    trigger.setAttribute('aria-busy', 'true');
  }
  if (statusEl) clearStatus(statusEl);

  try {
    const blob = await requestBlob(
      `/api/v1/companies/${companyId}/dokument/${attachmentId}`,
      { cache: 'no-store' },
    );
    const safeName = sanitizeAttachmentFilename(filename, `vedlegg-${attachmentId}`);
    triggerBlobDownload(blob, safeName, 4000);
  } catch (error: unknown) {
    if (statusEl) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke lastet ned vedlegget.', 'Could not download the attachment.'),
      );
    }
  } finally {
    if (trigger !== null) {
      delete trigger.dataset.downloading;
      trigger.disabled = false;
      trigger.removeAttribute('aria-busy');
    }
  }
}

function createSafeAttachmentDownloadButton(options: {
  companyId: number;
  attachmentId: number;
  filename: string;
  label: string;
  className?: string;
  statusEl: HTMLElement;
}): HTMLButtonElement {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = options.className ?? 'btn-link';
  btn.setAttribute('data-no-translate', '');
  btn.textContent = options.label;
  btn.title = t(`Last ned ${options.filename}`, `Download ${options.filename}`);
  btn.addEventListener('click', () => {
    void downloadSupplierAttachment({
      companyId: options.companyId,
      attachmentId: options.attachmentId,
      filename: options.filename,
      trigger: btn,
      statusEl: options.statusEl,
    });
  });
  return btn;
}

function buildSafeRemovedAttachmentsDetails(
  companyId: number,
  removed: readonly RemovedAttachmentLike[],
  listStatus: HTMLElement,
): HTMLDetailsElement {
  const details = document.createElement('details');
  details.className = 'removed-docs';

  const summary = document.createElement('summary');
  summary.textContent = removedAttachmentsSummaryLabel(removed.length);

  const list = document.createElement('ul');
  list.className = 'removed-docs-list';
  for (const item of removed) {
    const li = document.createElement('li');
    const btn = createSafeAttachmentDownloadButton({
      companyId,
      attachmentId: item.id,
      filename: item.filename,
      label: item.filename,
      className: 'btn-link removed-doc-btn',
      statusEl: listStatus,
    });

    const size = document.createElement('span');
    size.className = 'removed-docs-size';
    size.textContent = fileSize(item.byte_size);

    const meta = document.createElement('span');
    meta.className = 'removed-docs-meta';
    meta.textContent = removedAttachmentMetaText(item);

    li.append(btn, size, meta);
    list.append(li);
  }
  details.append(summary, list);
  return details;
}

export function appendSupplierInvoiceAttachments(
  details: HTMLElement,
  options: {
    companyId: number;
    invoice: SupplierInvoiceFx;
    mayWrite: () => boolean;
    listStatus: HTMLElement;
    refreshList: (throwOnError?: boolean) => Promise<void>;
  },
): void {
  const { companyId, invoice, mayWrite, listStatus, refreshList } = options;
  if (invoice.attachments.length > 0) {
    const filesList = document.createElement('ul');
    filesList.className = 'inv-files-list';
    for (const att of invoice.attachments) {
      const li = document.createElement('li');
      const downloadBtn = createSafeAttachmentDownloadButton({
        companyId,
        attachmentId: att.id,
        filename: att.filename,
        label: `${att.filename} (${fileSize(att.byte_size)})`,
        statusEl: listStatus,
      });
      li.append(downloadBtn);
      if (mayWrite()) {
        li.append(
          createRemoveAttachmentButton({
            filename: att.filename,
            variant: 'link',
            onRemove: async () => {
              if (!mayWrite()) return;
              clearStatus(listStatus);
              await removeDocument(companyId, att.id);
              await refreshAfterWrite(
                () => refreshList(true),
                listStatus,
                t(
                  'Vedlegget er fjernet fra bilaget og lagret i revisjonssporet.',
                  'Attachment removed from the voucher and kept in the audit trail.',
                ),
              );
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
    details.append(buildSafeRemovedAttachmentsDetails(companyId, removed, listStatus));
  }
}

export function createSupplierAttachControl(options: {
  companyId: number;
  invoice: SupplierInvoiceFx;
  mayWrite: () => boolean;
  listStatus: HTMLElement;
  refreshList: (throwOnError?: boolean) => Promise<void>;
}): HTMLLabelElement {
  const { companyId, invoice, mayWrite, listStatus, refreshList } = options;
  const attachLabel = document.createElement('label');
  attachLabel.className = 'btn btn-ghost btn-small attach-label';
  const labelText = document.createElement('span');
  labelText.textContent = t('Legg ved bilag', 'Attach document');
  const attachInput = document.createElement('input');
  attachInput.className = 'attach-input';
  attachInput.type = 'file';
  attachInput.accept = '.pdf,image/*';
  let uploading = false;
  attachInput.addEventListener('change', () => {
    const file = attachInput.files?.[0];
    attachInput.value = '';
    if (!file || uploading || !mayWrite()) return;
    uploading = true;
    attachInput.disabled = true;
    labelText.textContent = t('Laster opp …', 'Uploading …');
    clearStatus(listStatus);
    void attachSupplierInvoiceDocument(companyId, invoice.id, file)
      .then(() =>
        refreshAfterWrite(
          () => refreshList(true),
          listStatus,
          t(
            `La ved ${file.name} på leverandørfaktura ${invoice.invoice_number}.`,
            `Attached ${file.name} to supplier invoice ${invoice.invoice_number}.`,
          ),
        ),
      )
      .catch((error: unknown) => {
        setStatus(
          listStatus,
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke lagt ved filen.', 'Could not attach the file.'),
        );
      })
      .finally(() => {
        uploading = false;
        attachInput.disabled = false;
        labelText.textContent = t('Legg ved bilag', 'Attach document');
      });
  });
  attachLabel.append(labelText, attachInput);
  return attachLabel;
}
