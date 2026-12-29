/**
 * Draft and issued invoice extra PDF/image attachment uploads, quotas, and removal.
 */
import {
  ApiError,
  getFaktura,
  type Faktura,
  type InvoiceAttachmentSummary,
} from '../api';
import {
  deleteInvoiceExtraAttachment,
  uploadInvoiceExtraAttachment,
} from '../api_portal';
import { refreshFailedNotice, refreshSafely } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { fileSize } from '../format';
import { t } from '../i18n';
import { button } from './dom';
import { createDownloadButton, downloadInvoiceExtraAttachment } from './downloads';
import { MAX_ATTACHMENTS, MAX_ATTACHMENT_BYTES, MAX_EHF_TOTAL_BYTES, attachmentBadge } from './labels';
import type { FakturaContext } from './state';

export function renderReadOnlyAttachmentList(ctx: FakturaContext, 
  target: HTMLUListElement,
  doc: Faktura,
  items: InvoiceAttachmentSummary[],
  onDelete?: (att: InvoiceAttachmentSummary) => void,
  statusTarget?: HTMLElement | null,
): void {
  target.replaceChildren();
  const isDraft = doc.status === 'utkast';
  const downloadStatus = statusTarget ?? ctx.dom.pageStatus;
  for (const att of items) {
    const li = document.createElement('li');
    const name = createDownloadButton(att.filename, 'btn-link att-name', (btn) =>
      downloadInvoiceExtraAttachment(ctx.state.company.id, doc.id, att, btn, downloadStatus),
    );
    name.setAttribute('data-no-translate', '');
    const meta = document.createElement('span');
    meta.className = 'att-meta';
    meta.textContent = fileSize(att.size_bytes);
    const badgeInfo = attachmentBadge(att, isDraft);
    const badge = document.createElement('span');
    badge.className = 'att-badge';
    if (badgeInfo.tone !== undefined) badge.dataset.tone = badgeInfo.tone;
    badge.textContent = badgeInfo.text;

    const actions = document.createElement('span');
    actions.className = 'att-actions';
    actions.append(
      createDownloadButton(t('Last ned', 'Download'), 'btn-link', (btn) =>
        downloadInvoiceExtraAttachment(ctx.state.company.id, doc.id, att, btn, downloadStatus),
      ),
    );
    if (onDelete !== undefined && ctx.state.mayWrite && !att.included_in_ehf) {
      const delBtn = button(t('Fjern', 'Remove'), () => {
        if (delBtn.disabled) return;
        delBtn.disabled = true;
        onDelete(att);
      });
      actions.append(delBtn);
    }
    li.append(name, meta, badge, actions);
    target.append(li);
  }
}

export function renderDraftAttachments(ctx: FakturaContext): void {
  ctx.dom.vedleggList.replaceChildren();
  const docId = ctx.state.editing?.id ?? null;
  for (const att of ctx.state.draftAttachments) {
    const li = document.createElement('li');
    if (docId !== null) {
      const name = createDownloadButton(att.filename, 'btn-link att-name', (btn) =>
        downloadInvoiceExtraAttachment(ctx.state.company.id, docId, att, btn, ctx.dom.vedleggStatus),
      );
      name.setAttribute('data-no-translate', '');
      li.append(name);
    } else {
      const name = document.createElement('span');
      name.className = 'att-name';
      name.textContent = att.filename;
      name.setAttribute('data-no-translate', '');
      li.append(name);
    }
    const meta = document.createElement('span');
    meta.className = 'att-meta';
    meta.textContent = fileSize(att.size_bytes);
    const badgeInfo = attachmentBadge(att, true);
    const badge = document.createElement('span');
    badge.className = 'att-badge';
    if (badgeInfo.tone !== undefined) badge.dataset.tone = badgeInfo.tone;
    badge.textContent = badgeInfo.text;
    const actions = document.createElement('span');
    actions.className = 'att-actions';
    if (docId !== null && !att.included_in_ehf) {
      const delBtn = button(t('Fjern', 'Remove'), () => {
        void removeDraftAttachment(ctx, docId, att, delBtn);
      });
      actions.append(delBtn);
    }
    li.append(meta, badge, actions);
    ctx.dom.vedleggList.append(li);
  }
  ctx.state.pendingAttachments.forEach((file, index) => {
    const li = document.createElement('li');
    const name = document.createElement('span');
    name.className = 'att-name';
    name.textContent = file.name;
    name.setAttribute('data-no-translate', '');
    const meta = document.createElement('span');
    meta.className = 'att-meta';
    meta.textContent = fileSize(file.size);
    const badge = document.createElement('span');
    badge.className = 'att-badge';
    badge.textContent = t('Lastes opp ved lagring (EHF)', 'Uploaded on save (EHF)');
    const actions = document.createElement('span');
    actions.className = 'att-actions';
    actions.append(
      button(t('Fjern', 'Remove'), () => {
        ctx.state.pendingAttachments.splice(index, 1);
        setStatus(ctx.dom.vedleggStatus, '');
        renderDraftAttachments(ctx);
      }),
    );
    li.append(name, meta, badge, actions);
    ctx.dom.vedleggList.append(li);
  });
  const totalCount = ctx.state.draftAttachments.length + ctx.state.pendingAttachments.length;
  const totalEhfBytes =
    ctx.state.draftAttachments
      .filter((a) => a.ehf_compatible)
      .reduce((sum, a) => sum + a.size_bytes, 0) +
    ctx.state.pendingAttachments.reduce((sum, f) => sum + f.size, 0);
  show(ctx.dom.vedleggList, totalCount > 0);
  if (totalCount > 0) {
    ctx.dom.vedleggQuota.textContent = t(
      `${totalCount} av ${MAX_ATTACHMENTS} filer · ${fileSize(totalEhfBytes)} av 15 MB for EHF`,
      `${totalCount} of ${MAX_ATTACHMENTS} files · ${fileSize(totalEhfBytes)} of 15 MB for EHF`,
    );
    show(ctx.dom.vedleggQuota, true);
  } else {
    ctx.dom.vedleggQuota.textContent = '';
    show(ctx.dom.vedleggQuota, false);
  }
}

export async function removeDraftAttachment(
  ctx: FakturaContext,
  documentId: number,
  att: InvoiceAttachmentSummary,
  trigger?: HTMLButtonElement,
): Promise<void> {
  if (trigger?.disabled) return;
  if (trigger) trigger.disabled = true;
  setStatus(ctx.dom.vedleggStatus, '');
  try {
    await deleteInvoiceExtraAttachment(ctx.state.company.id, documentId, att.id);
    if (ctx.state.editing?.id === documentId) {
      ctx.state.draftAttachments = ctx.state.draftAttachments.filter((item) => item.id !== att.id);
      renderDraftAttachments(ctx);
    }
    void ctx.actions.refresh().catch(() => undefined);
  } catch (error: unknown) {
    if (trigger) trigger.disabled = false;
    if (ctx.state.editing?.id !== documentId) return;
    setStatus(
      ctx.dom.vedleggStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke fjerne vedlegget.', 'Could not remove the attachment.'),
    );
  }
}

export async function handleDraftAttachmentPick(ctx: FakturaContext, files: FileList | null): Promise<void> {
  if (!ctx.state.mayWrite || files === null || files.length === 0) return;
  setStatus(ctx.dom.vedleggStatus, '');
  const picked = Array.from(files);
  ctx.dom.vedleggInput.value = '';
  const targetDocId = ctx.state.editing?.id ?? null;

  ctx.dom.vedleggInput.disabled = true;
  try {
    for (const file of picked) {
      if ((ctx.state.editing?.id ?? null) !== targetDocId) break;
      if (file.size === 0) {
        setStatus(
          ctx.dom.vedleggStatus,
          t(`Filen «${file.name}» er tom.`, `File "${file.name}" is empty.`),
        );
        continue;
      }
      if (file.size > MAX_ATTACHMENT_BYTES) {
        setStatus(
          ctx.dom.vedleggStatus,
          t(`Filen «${file.name}» er over 10 MB.`, `File "${file.name}" exceeds 10 MB.`),
        );
        continue;
      }
      if (ctx.state.draftAttachments.length + ctx.state.pendingAttachments.length >= MAX_ATTACHMENTS) {
        setStatus(
          ctx.dom.vedleggStatus,
          t(
            `En faktura kan ha maks ${MAX_ATTACHMENTS} vedlegg.`,
            `An invoice can have at most ${MAX_ATTACHMENTS} attachments.`,
          ),
        );
        break;
      }
      const currentEhfBytes =
        ctx.state.draftAttachments
          .filter((a) => a.ehf_compatible)
          .reduce((sum, a) => sum + a.size_bytes, 0) +
        ctx.state.pendingAttachments.reduce((sum, f) => sum + f.size, 0);
      if (currentEhfBytes + file.size > MAX_EHF_TOTAL_BYTES) {
        setStatus(
          ctx.dom.vedleggStatus,
          t(
            'Samlet størrelse på vedlegg til EHF-faktura kan være maks 15 MB.',
            'Total size of attachments for an EHF invoice cannot exceed 15 MB.',
          ),
        );
        break;
      }
      if (targetDocId !== null) {
        setStatus(
          ctx.dom.vedleggStatus,
          t(`Laster opp ${file.name} …`, `Uploading ${file.name} …`),
          'ok',
        );
        try {
          const uploaded = await uploadInvoiceExtraAttachment(ctx.state.company.id, targetDocId, file);
          if (ctx.state.editing?.id !== targetDocId) {
            void ctx.actions.refresh().catch(() => undefined);
            break;
          }
          ctx.state.draftAttachments.push({
            id: uploaded.id,
            filename: uploaded.filename,
            content_type: uploaded.content_type,
            size_bytes: uploaded.size_bytes,
            description: uploaded.description ?? null,
            ehf_compatible: uploaded.ehf_compatible ?? true,
            included_in_ehf: uploaded.included_in_ehf ?? false,
            created_at: uploaded.created_at,
          });
          setStatus(ctx.dom.vedleggStatus, '');
          renderDraftAttachments(ctx);
          void ctx.actions.refresh().catch(() => undefined);
        } catch (error: unknown) {
          if (ctx.state.editing?.id !== targetDocId) break;
          setStatus(
            ctx.dom.vedleggStatus,
            error instanceof ApiError
              ? error.message
              : t('Kunne ikke laste opp vedlegget.', 'Could not upload the attachment.'),
          );
          break;
        }
      } else {
        ctx.state.pendingAttachments.push(file);
        renderDraftAttachments(ctx);
      }
    }
  } finally {
    ctx.dom.vedleggInput.disabled = false;
  }
}

export function closeAttachments(ctx: FakturaContext): void {
  ctx.state.viewingAttachments = null;
  show(ctx.dom.vedleggCard, false);
  ctx.actions.syncOpenRowState();
}

export function renderInvoiceAttachmentsCard(ctx: FakturaContext, item: Faktura): void {
  const kindNb = item.document_type === 'kreditnota' ? 'kreditnota' : 'faktura';
  const kindEn = item.document_type === 'kreditnota' ? 'credit note' : 'invoice';
  el('#invoice-vedlegg-title').textContent =
    item.document_number !== null
      ? t(
          `Vedlegg på ${kindNb} ${item.document_number} til ${item.buyer_name}`,
          `Attachments on ${kindEn} ${item.document_number} to ${item.buyer_name}`,
        )
      : t(
          `Vedlegg på utkast til ${item.buyer_name || 'kjøper'}`,
          `Attachments on draft to ${item.buyer_name || 'buyer'}`,
        );
  el('#invoice-vedlegg-hint').textContent =
    item.status === 'utstedt'
      ? t(
          'Vedlegg merket «Inkludert i EHF» er bakt inn i den utstedte EHF-filen og kan ikke slettes. Nye vedlegg du laster opp etter utstedelse, følger kundeportalen og e-post.',
          'Attachments marked "Included in EHF" are embedded in the issued EHF file and cannot be deleted. New attachments uploaded after issue are included in the customer portal and email.',
        )
      : t(
          'Vedlegg i PDF, PNG, JPEG, CSV, XLSX eller ODS som legges til før utstedelse, bakes inn i EHF-filen når fakturaen utstedes.',
          'PDF, PNG, JPEG, CSV, XLSX or ODS attachments added before issue are embedded in the EHF file when the invoice is issued.',
        );
  const items = item.attachments ?? [];
  const list = el<HTMLUListElement>('#invoice-vedlegg-list');
  renderReadOnlyAttachmentList(
    ctx,
    list,
    item,
    items,
    (att) => {
      void removeCardAttachment(ctx, item, att);
    },
    ctx.dom.invoiceVedleggStatus,
  );
  show(list, items.length > 0);
  show(el('#invoice-vedlegg-empty'), items.length === 0);
  el('#invoice-vedlegg-upload-label').textContent =
    item.status === 'utstedt'
      ? t(
          'Legg til vedlegg for kundeportal og e-post',
          'Add attachment for customer portal and email',
        )
      : t(
          'Legg til vedlegg (inkluderes i EHF ved utstedelse)',
          'Add attachment (included in EHF on issue)',
        );
  show(el('#invoice-vedlegg-upload-wrap'), ctx.state.mayWrite);
}

export function openAttachments(ctx: FakturaContext, item: Faktura): void {
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  ctx.actions.closeDetail();
  ctx.actions.closePayment();
  ctx.actions.closeReminder();
  ctx.actions.closeWriteOff();
  ctx.actions.closeCredit();
  ctx.actions.closeRedate();
  ctx.actions.closeRefund();
  ctx.state.viewingAttachments = item;
  setStatus(ctx.dom.invoiceVedleggStatus, '');
  ctx.dom.invoiceVedleggInput.value = '';
  renderInvoiceAttachmentsCard(ctx, item);
  show(ctx.dom.vedleggCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.vedleggCard, wasCompact);
}

export async function removeCardAttachment(
  ctx: FakturaContext,
  item: Faktura,
  att: InvoiceAttachmentSummary,
): Promise<void> {
  if (!ctx.state.mayWrite) return;
  setStatus(ctx.dom.invoiceVedleggStatus, '');
  try {
    await deleteInvoiceExtraAttachment(ctx.state.company.id, item.id, att.id);
    const okMsg = t('Vedlegget er fjernet.', 'Attachment removed.');
    const refreshed = await refreshSafely(async () => {
      const updated = await getFaktura(ctx.state.company.id, item.id);
      if (ctx.state.viewingAttachments?.id === updated.id) {
        ctx.state.viewingAttachments = updated;
        renderInvoiceAttachmentsCard(ctx, updated);
      }
      if (ctx.state.editing?.id === updated.id) {
        ctx.state.editing = updated;
        ctx.state.draftAttachments = [...(updated.attachments ?? [])];
        renderDraftAttachments(ctx);
      }
      await ctx.actions.refresh();
    });
    if (ctx.state.viewingAttachments?.id === item.id) {
      setStatus(ctx.dom.invoiceVedleggStatus, refreshed ? okMsg : refreshFailedNotice(okMsg), 'ok');
    }
  } catch (error: unknown) {
    if (ctx.state.viewingAttachments?.id !== item.id) return;
    renderInvoiceAttachmentsCard(ctx, ctx.state.viewingAttachments);
    setStatus(
      ctx.dom.invoiceVedleggStatus,
      error instanceof ApiError
        ? error.message
        : t('Kunne ikke fjerne vedlegget.', 'Could not remove the attachment.'),
    );
  }
}

export async function handleCardAttachmentUpload(ctx: FakturaContext, files: FileList | null): Promise<void> {
  const target = ctx.state.viewingAttachments;
  if (!ctx.state.mayWrite || target === null || files === null || files.length === 0) return;
  setStatus(ctx.dom.invoiceVedleggStatus, '');
  const picked = Array.from(files);
  ctx.dom.invoiceVedleggInput.value = '';
  ctx.dom.invoiceVedleggInput.disabled = true;
  let uploadedAny = false;
  try {
    for (const file of picked) {
      if (ctx.state.viewingAttachments?.id !== target.id) break;
      if (file.size === 0) {
        if (ctx.state.viewingAttachments?.id === target.id) {
          setStatus(
            ctx.dom.invoiceVedleggStatus,
            t(`Filen «${file.name}» er tom.`, `File "${file.name}" is empty.`),
          );
        }
        continue;
      }
      if (file.size > MAX_ATTACHMENT_BYTES) {
        if (ctx.state.viewingAttachments?.id === target.id) {
          setStatus(
            ctx.dom.invoiceVedleggStatus,
            t(`Filen «${file.name}» er over 10 MB.`, `File "${file.name}" exceeds 10 MB.`),
          );
        }
        continue;
      }
      if (ctx.state.viewingAttachments?.id === target.id) {
        setStatus(
          ctx.dom.invoiceVedleggStatus,
          t(`Laster opp ${file.name} …`, `Uploading ${file.name} …`),
          'ok',
        );
      }
      try {
        await uploadInvoiceExtraAttachment(ctx.state.company.id, target.id, file);
        uploadedAny = true;
      } catch (error: unknown) {
        if (ctx.state.viewingAttachments?.id === target.id) {
          setStatus(
            ctx.dom.invoiceVedleggStatus,
            error instanceof ApiError
              ? error.message
              : t('Kunne ikke laste opp vedlegget.', 'Could not upload the attachment.'),
          );
        }
        if (uploadedAny) break;
        return;
      }
    }
    if (!uploadedAny) return;
    try {
      const updated = await getFaktura(ctx.state.company.id, target.id);
      if (ctx.state.viewingAttachments?.id === updated.id) {
        ctx.state.viewingAttachments = updated;
        renderInvoiceAttachmentsCard(ctx, updated);
      }
      if (ctx.state.editing?.id === updated.id) {
        ctx.state.editing = updated;
        ctx.state.draftAttachments = [...(updated.attachments ?? [])];
        renderDraftAttachments(ctx);
      }
      await ctx.actions.refresh();
      if (ctx.state.viewingAttachments?.id === target.id) {
        setStatus(ctx.dom.invoiceVedleggStatus, t('Vedlegget er lastet opp.', 'Attachment uploaded.'), 'ok');
      }
    } catch {
      if (ctx.state.viewingAttachments?.id === target.id) {
        setStatus(
          ctx.dom.invoiceVedleggStatus,
          t(
            'Vedlegget ble lastet opp, men listen ble ikke oppdatert. Last inn siden på nytt.',
            'The attachment was uploaded, but the list could not be refreshed. Reload the page.',
          ),
        );
      }
    }
  } finally {
    ctx.dom.invoiceVedleggInput.disabled = false;
  }
}

export function bindAttachmentsEvents(ctx: FakturaContext): void {
  ctx.dom.vedleggInput.addEventListener('change', () => {
    void handleDraftAttachmentPick(ctx, ctx.dom.vedleggInput.files);
  });

  ctx.dom.invoiceVedleggInput.addEventListener('change', () => {
    void handleCardAttachmentUpload(ctx, ctx.dom.invoiceVedleggInput.files);
  });

  for (const close of document.querySelectorAll<HTMLButtonElement>('[data-vedlegg-close]')) {
    close.addEventListener('click', () => closeAttachments(ctx));
  }
}
