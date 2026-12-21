/**
 * Shared UI helpers for audit-trailed removal of mistakenly attached voucher
 * documents (bokføringsloven § 13) across `/bilag/`, `/kontantstrom/`,
 * `/manuelt-bilag/`, and `/leverandorfaktura/`.
 *
 * Follows docs/frontend-conventions.md:
 * - Pure `document.createElement` + `textContent` (zero `innerHTML`).
 * - Visibility toggled exclusively via the `hidden` attribute.
 * - Full Norwegian Bokmål (`nb`) and English (`en`) copy via `t(...)`.
 */

import { ApiError, documentUrl } from './api';
import { fileSize, isoDate } from './format';
import { t } from './i18n';

export interface RemovedAttachmentLike {
  id: number;
  filename: string;
  content_type: string;
  byte_size: number;
  removed_at: string;
  removed_by_name: string | null;
  removed_reason: string | null;
}

export function removeAttachmentConfirmMessage(filename: string): string {
  return t(
    `Fjerne «${filename}» fra bilaget?\n\n` +
      'Filen skjules fra bilaget og regnes ikke lenger som aktiv dokumentasjon, ' +
      'men beholdes i revisjonssporet slik bokføringsloven § 13 krever.',
    `Remove "${filename}" from this voucher?\n\n` +
      'The file is hidden from the voucher and no longer counted as active documentation, ' +
      'while kept in the audit trail as required by the Norwegian Bookkeeping Act § 13.',
  );
}

export function removedAttachmentsSummaryLabel(count: number): string {
  return count === 1
    ? t('Vis 1 fjernet vedlegg', 'Show 1 removed attachment')
    : t(`Vis ${count} fjernede vedlegg`, `Show ${count} removed attachments`);
}

export function removedAttachmentMetaText(
  item: Pick<RemovedAttachmentLike, 'removed_at' | 'removed_by_name' | 'removed_reason'>,
): string {
  const datePart = item.removed_at.length >= 10 ? isoDate(item.removed_at.slice(0, 10)) : '';
  const removedPart = datePart
    ? t(`Fjernet ${datePart}`, `Removed ${datePart}`)
    : t('Fjernet', 'Removed');
  const actorPart = item.removed_by_name
    ? t(` av ${item.removed_by_name}`, ` by ${item.removed_by_name}`)
    : '';
  const reasonPart = item.removed_reason ? ` · ${item.removed_reason}` : '';
  return `${removedPart}${actorPart}${reasonPart}`;
}

export function removeAttachmentErrorText(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : t('Vi fikk ikke fjernet vedlegget.', 'We could not remove the attachment.');
}

export interface RemoveAttachmentButtonOptions {
  filename: string;
  variant?: 'link' | 'ghost';
  onRemove: () => Promise<void>;
  onError?: (error: unknown) => void;
  confirm?: (message: string) => boolean;
}

/**
 * Create a quiet, keyboard-accessible «Fjern» control for one voucher attachment.
 * Asks for confirmation before calling `onRemove` and disables itself while in flight.
 */
export function createRemoveAttachmentButton(
  options: RemoveAttachmentButtonOptions,
): HTMLButtonElement {
  const button = document.createElement('button');
  button.type = 'button';
  button.className =
    options.variant === 'ghost'
      ? 'btn btn-ghost btn-small doc-remove-btn'
      : 'btn-link doc-remove-btn';
  const idleLabel = t('Fjern', 'Remove');
  button.textContent = idleLabel;
  button.setAttribute('aria-label', t(`Fjern ${options.filename}`, `Remove ${options.filename}`));
  button.addEventListener('click', () => {
    const ask = options.confirm ?? ((msg: string) => window.confirm(msg));
    if (!ask(removeAttachmentConfirmMessage(options.filename))) return;
    button.disabled = true;
    button.textContent = t('Fjerner …', 'Removing …');
    void options
      .onRemove()
      .catch((error: unknown) => {
        button.disabled = false;
        button.textContent = idleLabel;
        options.onError?.(error);
      });
  });
  return button;
}

/**
 * Populate or update a collapsible `<details class="removed-docs">` block
 * showing audit-trailed removed attachments for one voucher.
 */
export function syncRemovedAttachmentsDetails(
  details: HTMLDetailsElement,
  companyId: number,
  removed: readonly RemovedAttachmentLike[],
): void {
  if (removed.length === 0) {
    details.hidden = true;
    details.open = false;
    details.replaceChildren();
    return;
  }
  const summary = document.createElement('summary');
  summary.textContent = removedAttachmentsSummaryLabel(removed.length);

  const list = document.createElement('ul');
  list.className = 'removed-docs-list';
  for (const item of removed) {
    const li = document.createElement('li');
    const link = document.createElement('a');
    link.href = documentUrl(companyId, item.id);
    link.download = item.filename;
    link.textContent = item.filename;

    const size = document.createElement('span');
    size.className = 'removed-docs-size';
    size.textContent = fileSize(item.byte_size);

    const meta = document.createElement('span');
    meta.className = 'removed-docs-meta';
    meta.textContent = removedAttachmentMetaText(item);

    li.append(link, size, meta);
    list.append(li);
  }
  details.replaceChildren(summary, list);
  details.hidden = false;
}

export function buildRemovedAttachmentsDetails(
  companyId: number,
  removed: readonly RemovedAttachmentLike[],
): HTMLDetailsElement {
  const details = document.createElement('details');
  details.className = 'removed-docs';
  syncRemovedAttachmentsDetails(details, companyId, removed);
  return details;
}
