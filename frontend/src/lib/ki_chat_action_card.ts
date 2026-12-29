/**
 * Action proposal card renderer and recurring-invoice prefill forwarder for `/ki/` chat.
 *
 * Keeps interactive proposal cards (`utkast_faktura`, `forhandsfyll_fast_faktura`,
 * `api_utfor`, etc.) modular and ensures freshly streamed recurring-invoice
 * prefills forward the user straight to `/faktura/#faste` with every parsed field
 * filled in and every missing field marked explicitly.
 */
import {
  ApiError,
  uploadDocument,
  type Company,
  type Faktura,
  type KiLevel,
  type RecurringFakturaDraft,
} from './api';
import { executeKiChatAction, type ChatActionProposal } from './api_autopost';
import {
  actionConfirmButtonLabel,
  actionOpenLinkLabel,
  actionTypeLabel,
  extractActionPreviewRows,
} from './autopost';
import { mountInlineEntityFromChatAction } from './chat_cards/inline_entity_card';
import { mountInlineQuoteFromChatAction } from './chat_cards/inline_quote_card';
import { canExecuteChatAction } from './chat_cards/preview_card_types';
import { show } from './dom';
import { mountInlineInvoiceFromChatAction } from './faktura/inline_invoice_card';
import { kroner } from './format';
import { t } from './i18n';
import { buildRecurringPrefillHandoff, storeKiHandoff } from './kirouter';
import { settleLimited } from './parallel';
import { canInCompany, safeNext } from './session';

export interface ChatActionCardHost {
  surface?: 'frontpage' | 'chat';
  getCompany: () => Company | undefined;
  getActiveThreadId: () => number | null;
  ensureThread?: () => Promise<number | null>;
  getLevel: () => KiLevel;
  pendingVoucherFiles: Map<number, File[]>;
  clearThreadVoucherFiles: () => void;
  onInvoiceDraftReady?: (draft: Faktura) => void;
  onInvoiceIssued?: (issued: Faktura) => void;
  onInvoiceDiscarded?: (draftId: number) => void;
  onActionExecuted?: (proposal: ChatActionProposal) => void;
  onProposalEdited?: (proposal: ChatActionProposal) => void;
  onClarificationReply?: (replyText: string) => void;
}

function isRecurringDraftPayload(raw: Record<string, unknown>): raw is Record<string, unknown> & RecurringFakturaDraft {
  return typeof raw === 'object' && raw !== null && Array.isArray(raw.customers) && Array.isArray(raw.lines);
}

function canWriteRecurringInvoices(company: Company | undefined): boolean {
  return (
    company !== undefined &&
    (canInCompany(company, 'invoices:write') || canInCompany(company, 'ledger:write'))
  );
}

/**
 * If a freshly streamed assistant reply contains a `forhandsfyll_fast_faktura`
 * proposal and the user can write invoices in this company, store the handoff
 * and navigate straight to `/faktura/#faste`.
 */
export function forwardRecurringPrefillFromChat(
  proposals: readonly ChatActionProposal[],
  company: Company | undefined,
  promptText: string,
  level: KiLevel,
): boolean {
  if (!canWriteRecurringInvoices(company) || company === undefined) return false;
  const match = proposals.find(
    (item) => item.action_type === 'forhandsfyll_fast_faktura' && !item.executed,
  );
  if (!match || !isRecurringDraftPayload(match.payload)) return false;
  const handoff = buildRecurringPrefillHandoff(company.id, match.payload, promptText, level);
  if (handoff === null) return false;
  storeKiHandoff(handoff);
  window.location.href = '/faktura/#faste';
  return true;
}

export function renderChatActionCard(
  proposal: ChatActionProposal,
  host: ChatActionCardHost,
): HTMLElement {
  if (proposal.action_type === 'utkast_faktura') {
    return mountInlineInvoiceFromChatAction(proposal, {
      surface: host.surface ?? 'chat',
      getCompany: host.getCompany,
      getActiveThreadId: host.getActiveThreadId,
      ensureThread: host.ensureThread,
      onDraftReady: host.onInvoiceDraftReady,
      onDraftIssued: (issued) => host.onInvoiceIssued?.(issued),
      onDraftDiscarded: host.onInvoiceDiscarded,
      onActionUpdated: host.onActionExecuted,
      onProposalEdited: host.onProposalEdited,
      onClarificationReply: host.onClarificationReply,
    });
  }
  if (proposal.action_type === 'utkast_tilbud') {
    return mountInlineQuoteFromChatAction(proposal, {
      getCompany: host.getCompany,
      getActiveThreadId: host.getActiveThreadId,
      ensureThread: host.ensureThread,
      onExecuted: host.onActionExecuted,
      onProposalEdited: host.onProposalEdited,
      onClarificationReply: host.onClarificationReply,
    });
  }
  if (proposal.action_type === 'api_utfor') {
    const entityCard = mountInlineEntityFromChatAction(proposal, {
      getCompany: host.getCompany,
      getActiveThreadId: host.getActiveThreadId,
      ensureThread: host.ensureThread,
      onExecuted: host.onActionExecuted,
      onProposalEdited: host.onProposalEdited,
    });
    if (entityCard !== null) return entityCard;
  }

  const company = host.getCompany();
  const card = document.createElement('div');
  card.className = 'chat-action-card';

  const head = document.createElement('div');
  head.className = 'chat-action-head';

  const tags = document.createElement('div');
  tags.className = 'chat-action-tags';
  const typePill = document.createElement('span');
  typePill.className = 'chat-action-type';
  typePill.textContent = actionTypeLabel(proposal.action_type);

  const isRecurringPrefill = proposal.action_type === 'forhandsfyll_fast_faktura';
  const doneStateLabel =
    proposal.action_type === 'reverser_bilag'
      ? t('Reversert', 'Reversed')
      : proposal.action_type === 'api_utfor'
        ? t('Godkjent og utført', 'Approved and executed')
        : isRecurringPrefill
          ? t('Klar for gjennomgang', 'Ready to review')
          : t('Opprettet', 'Created');

  const statePill = document.createElement('span');
  statePill.className = 'chat-action-state';
  statePill.dataset.done = proposal.executed || isRecurringPrefill ? 'true' : 'false';
  statePill.textContent = isRecurringPrefill
    ? t('Klar til åpning', 'Ready to open')
    : proposal.executed
      ? doneStateLabel
      : t('Forslag – krever bekreftelse', 'Proposal – requires confirmation');
  tags.append(typePill, statePill);
  head.append(tags);

  if (proposal.preview_total !== null) {
    const totalSpan = document.createElement('span');
    totalSpan.className = 'chat-action-total';
    totalSpan.textContent = kroner(proposal.preview_total);
    head.append(totalSpan);
  }

  const title = document.createElement('h4');
  title.className = 'chat-action-title';
  title.textContent = proposal.title;

  const summary = document.createElement('p');
  summary.className = 'chat-action-summary';
  summary.textContent = proposal.summary;

  card.append(head, title, summary);

  const previewRows = extractActionPreviewRows(proposal);
  if (previewRows.length > 0) {
    const table = document.createElement('table');
    table.className = 'chat-action-table';
    const tbody = document.createElement('tbody');
    for (const row of previewRows) {
      const tr = document.createElement('tr');
      const tdLeft = document.createElement('td');
      const strong = document.createElement('strong');
      strong.textContent = row.label;
      tdLeft.append(strong);
      if (row.detail !== '') {
        const sub = document.createElement('span');
        sub.className = 'chat-action-row-sub';
        sub.textContent = row.detail;
        tdLeft.append(sub);
      }
      const tdRight = document.createElement('td');
      tdRight.className =
        proposal.action_type === 'api_utfor' && row.amount.length > 24 ? 'val' : 'num';
      tdRight.textContent = row.amount;
      tr.append(tdLeft, tdRight);
      tbody.append(tr);
    }
    table.append(tbody);
    card.append(table);
  }

  if (proposal.warnings.length > 0) {
    const warnList = document.createElement('ul');
    warnList.className = 'chat-action-warnings';
    for (const warning of proposal.warnings) {
      const li = document.createElement('li');
      li.textContent = warning;
      warnList.append(li);
    }
    card.append(warnList);
  }

  const attachableFiles = !proposal.executed ? (proposal.attachable_files ?? []) : [];
  let attachBox: HTMLDivElement | null = null;
  let attachCheckbox: HTMLInputElement | null = null;

  if (attachableFiles.length > 0) {
    attachBox = document.createElement('div');
    attachBox.className = 'chat-action-attach-box';
    const label = document.createElement('label');
    label.className = 'chat-action-attach-check';
    attachCheckbox = document.createElement('input');
    attachCheckbox.type = 'checkbox';
    attachCheckbox.checked = true;
    const textSpan = document.createElement('span');
    textSpan.textContent = t(
      'Legg ved opplastede filer som bilagsdokumentasjon',
      'Attach uploaded files as voucher documentation',
    );
    label.append(attachCheckbox, textSpan);

    const fileList = document.createElement('ul');
    fileList.className = 'chat-action-attach-files';
    for (const file of attachableFiles) {
      const li = document.createElement('li');
      li.textContent = file.filename;
      li.setAttribute('data-no-translate', '');
      fileList.append(li);
    }
    attachBox.append(label, fileList);
    card.append(attachBox);
  }

  const isVoucherAction =
    proposal.action_type === 'utkast_manuelt_bilag' ||
    proposal.action_type === 'utkast_kontantstrom';
  const filesToAttach =
    !proposal.executed &&
    attachableFiles.length === 0 &&
    isVoucherAction &&
    proposal.action_id !== null
      ? (host.pendingVoucherFiles.get(proposal.action_id) ?? [])
      : [];
  let filesNote: HTMLParagraphElement | null = null;
  if (filesToAttach.length > 0) {
    filesNote = document.createElement('p');
    filesNote.className = 'chat-action-files';
    const names = filesToAttach.map((file) => file.name).join(', ');
    filesNote.textContent = t(
      `Vedlegg som legges ved bilaget ved bekreftelse: ${names}`,
      `Attachments that will be added to the voucher on confirmation: ${names}`,
    );
    card.append(filesNote);
  }

  const attachWarnBox = document.createElement('ul');
  attachWarnBox.className = 'chat-action-attach-warnings';
  attachWarnBox.hidden = true;
  card.append(attachWarnBox);

  const errBox = document.createElement('p');
  errBox.className = 'chat-action-err';
  errBox.hidden = true;
  card.append(errBox);

  const foot = document.createElement('div');
  foot.className = 'chat-action-foot';

  const renderExecutedFoot = (
    resultKind: string | null,
    resultLabel: string | null,
    resultUrl: string | null,
    attachedCount = 0,
    attachedFilenames: string[] = [],
  ): void => {
    if (attachBox !== null) show(attachBox, false);
    if (filesNote !== null) show(filesNote, false);
    foot.replaceChildren();
    statePill.dataset.done = 'true';
    statePill.textContent = doneStateLabel;
    const note = document.createElement('span');
    note.className = 'chat-action-done-note';
    const baseLabel = resultLabel ?? doneStateLabel;
    const totalAttached = attachedFilenames.length > 0 ? attachedFilenames.length : attachedCount;
    note.textContent =
      totalAttached > 0
        ? `${baseLabel} · ${
            totalAttached === 1
              ? t('1 vedlegg arkivert', '1 attachment archived')
              : t(`${totalAttached} vedlegg arkivert`, `${totalAttached} attachments archived`)
          }`
        : baseLabel;
    foot.append(note);
    if (resultUrl) {
      const safeHref = safeNext(resultUrl);
      if (safeHref !== '/' || resultUrl === '/') {
        const link = document.createElement('a');
        link.className = 'btn btn-primary btn-small';
        link.href = safeHref;
        link.textContent = `${actionOpenLinkLabel(resultKind)} →`;
        foot.append(link);
      }
    }
  };

  if (isRecurringPrefill) {
    if (canWriteRecurringInvoices(company)) {
      const openBtn = document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'btn btn-primary btn-small';
      openBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
      openBtn.addEventListener('click', () => {
        const current = host.getCompany();
        if (
          current === undefined ||
          !canWriteRecurringInvoices(current) ||
          !isRecurringDraftPayload(proposal.payload)
        ) {
          return;
        }
        const handoff = buildRecurringPrefillHandoff(
          current.id,
          proposal.payload,
          undefined,
          host.getLevel(),
        );
        storeKiHandoff(handoff);
        window.location.href = '/faktura/#faste';
      });
      foot.append(openBtn);
    }
  } else if (proposal.executed) {
    renderExecutedFoot(proposal.result_kind, proposal.result_label, proposal.result_url);
  } else if (canExecuteChatAction(company, proposal)) {
    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'btn btn-primary btn-small';
    confirmBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
    confirmBtn.addEventListener('click', async () => {
      const current = host.getCompany();
      if (!canExecuteChatAction(current, proposal) || current === undefined || proposal.executed) {
        return;
      }
      let threadId = host.getActiveThreadId();
      if (threadId === null && host.ensureThread === undefined) return;
      errBox.hidden = true;
      errBox.textContent = '';
      attachWarnBox.hidden = true;
      attachWarnBox.replaceChildren();
      confirmBtn.disabled = true;
      confirmBtn.textContent =
        proposal.action_type === 'reverser_bilag'
          ? t('Reverserer …', 'Reversing …')
          : proposal.action_type === 'api_utfor'
            ? t('Utfører …', 'Executing …')
            : t('Oppretter …', 'Creating …');
      let res: Awaited<ReturnType<typeof executeKiChatAction>>;
      try {
        if (host.ensureThread !== undefined) {
          threadId = await host.ensureThread();
        }
        if (!confirmBtn.isConnected) return;
        const activeAfterThread = host.getCompany();
        if (
          threadId === null ||
          activeAfterThread === undefined ||
          activeAfterThread.id !== current.id ||
          proposal.executed
        ) {
          if (!proposal.executed) {
            confirmBtn.disabled = false;
            confirmBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
          }
          return;
        }
        const shouldAttachServerFiles =
          attachCheckbox !== null ? attachCheckbox.checked : true;
        const attachmentPayload =
          attachableFiles.length > 0
            ? {
                attach_chat_files: shouldAttachServerFiles,
                ...(shouldAttachServerFiles
                  ? { attachment_ids: attachableFiles.map((f) => f.attachment_id) }
                  : {}),
              }
            : {};
        res = await executeKiChatAction(
          current.id,
          threadId,
          proposal.action_id !== null
            ? { action_id: proposal.action_id, ...attachmentPayload }
            : {
                action_type: proposal.action_type,
                payload: proposal.payload,
                ...attachmentPayload,
              },
        );
      } catch (error) {
        confirmBtn.disabled = false;
        confirmBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
        errBox.textContent =
          error instanceof ApiError
            ? error.message
            : t(
                'Fikk ikke utført forslaget akkurat nå. Prøv igjen.',
                'Could not execute the proposal right now. Please try again.',
              );
        errBox.hidden = false;
        return;
      }

      // Proposal succeeded on the server: never re-enable the confirm button or report
      // execution failure if subsequent attachment archiving encounters an error.
      proposal.executed = true;
      proposal.result_kind = res.result_kind;
      proposal.result_id = res.result_id;
      proposal.result_label = res.result_label;
      proposal.result_url = res.result_url;
      host.onActionExecuted?.(proposal);

      const serverArchived = res.attached_documents ?? [];
      let attachedCount = serverArchived.length;
      const failedNames: string[] = [];
      if (
        attachableFiles.length === 0 &&
        filesToAttach.length > 0 &&
        (res.result_kind === 'manuelt_bilag' || res.result_kind === 'kontantstrom')
      ) {
        confirmBtn.textContent = t('Laster opp vedlegg …', 'Uploading attachments …');
        const uploads = await settleLimited(filesToAttach, 4, (file) =>
          uploadDocument(current.id, res.result_id, file),
        );
        uploads.forEach((outcome, index) => {
          if (outcome.status === 'fulfilled') {
            attachedCount += 1;
          } else {
            const failed = filesToAttach[index];
            if (failed !== undefined) failedNames.push(failed.name);
          }
        });
        if (proposal.action_id !== null) host.pendingVoucherFiles.delete(proposal.action_id);
        if (confirmBtn.isConnected) host.clearThreadVoucherFiles();
      } else if (proposal.action_id !== null) {
        host.pendingVoucherFiles.delete(proposal.action_id);
        if (confirmBtn.isConnected) host.clearThreadVoucherFiles();
      }

      renderExecutedFoot(
        res.result_kind,
        res.result_label,
        res.result_url,
        attachedCount,
        serverArchived.map((d) => d.filename),
      );
      const warnings = res.attachment_warnings ?? [];
      if (warnings.length > 0) {
        attachWarnBox.replaceChildren(
          ...warnings.map((w) => {
            const li = document.createElement('li');
            li.textContent = w;
            return li;
          }),
        );
        attachWarnBox.hidden = false;
      }
      if (failedNames.length > 0) {
        const joined = failedNames.join(', ');
        errBox.textContent = t(
          `Bilaget er bokført, men disse vedleggene ble ikke lagret: ${joined}. Du kan legge dem ved direkte på bilaget.`,
          `The voucher was posted, but these attachments could not be saved: ${joined}. You can attach them directly on the voucher.`,
        );
        errBox.hidden = false;
      }
    });
    foot.append(confirmBtn);
  }

  card.append(foot);
  return card;
}
