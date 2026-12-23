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
import { show } from './dom';
import { mountInlineInvoiceFromChatAction } from './faktura/inline_invoice_card';
import { kroner } from './format';
import { t } from './i18n';
import { buildRecurringPrefillHandoff, storeKiHandoff } from './kirouter';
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
  onClarificationReply?: (replyText: string) => void;
}

function isRecurringDraftPayload(raw: Record<string, unknown>): raw is Record<string, unknown> & RecurringFakturaDraft {
  return typeof raw === 'object' && raw !== null && Array.isArray(raw.customers) && Array.isArray(raw.lines);
}

/**
 * If a freshly streamed assistant reply contains a `forhandsfyll_fast_faktura`
 * proposal and the user can write in this company, store the handoff and
 * navigate straight to `/faktura/#faste`.
 */
export function forwardRecurringPrefillFromChat(
  proposals: readonly ChatActionProposal[],
  company: Company | undefined,
  promptText: string,
  level: KiLevel,
): boolean {
  if (company === undefined || !canInCompany(company, 'ledger:write')) return false;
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
      onClarificationReply: host.onClarificationReply,
    });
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

  const isVoucherAction =
    proposal.action_type === 'utkast_manuelt_bilag' ||
    proposal.action_type === 'utkast_kontantstrom';
  const filesToAttach =
    !proposal.executed && isVoucherAction && proposal.action_id !== null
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
  ): void => {
    if (filesNote !== null) show(filesNote, false);
    foot.replaceChildren();
    statePill.dataset.done = 'true';
    statePill.textContent = doneStateLabel;
    const note = document.createElement('span');
    note.className = 'chat-action-done-note';
    const baseLabel = resultLabel ?? doneStateLabel;
    note.textContent =
      attachedCount > 0
        ? `${baseLabel} · ${
            attachedCount === 1
              ? t('vedlegg lagret', 'attachment saved')
              : t(`${attachedCount} vedlegg lagret`, `${attachedCount} attachments saved`)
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
    if (company !== undefined && canInCompany(company, 'ledger:write')) {
      const openBtn = document.createElement('button');
      openBtn.type = 'button';
      openBtn.className = 'btn btn-primary btn-small';
      openBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
      openBtn.addEventListener('click', () => {
        const current = host.getCompany();
        if (current === undefined || !isRecurringDraftPayload(proposal.payload)) return;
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
  } else if (company !== undefined && canInCompany(company, 'ledger:write')) {
    const confirmBtn = document.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'btn btn-primary btn-small';
    confirmBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
    confirmBtn.addEventListener('click', async () => {
      const current = host.getCompany();
      if (current === undefined) return;
      let threadId = host.getActiveThreadId();
      if (threadId === null && host.ensureThread === undefined) return;
      errBox.hidden = true;
      errBox.textContent = '';
      confirmBtn.disabled = true;
      confirmBtn.textContent =
        proposal.action_type === 'reverser_bilag'
          ? t('Reverserer …', 'Reversing …')
          : proposal.action_type === 'api_utfor'
            ? t('Utfører …', 'Executing …')
            : t('Oppretter …', 'Creating …');
      try {
        if (threadId === null && host.ensureThread !== undefined) {
          threadId = await host.ensureThread();
        }
        if (threadId === null) {
          confirmBtn.disabled = false;
          confirmBtn.textContent = actionConfirmButtonLabel(proposal.action_type);
          return;
        }
        const res = await executeKiChatAction(
          current.id,
          threadId,
          proposal.action_id !== null
            ? { action_id: proposal.action_id }
            : { action_type: proposal.action_type, payload: proposal.payload },
        );
        proposal.executed = true;
        proposal.result_kind = res.result_kind;
        proposal.result_id = res.result_id;
        proposal.result_label = res.result_label;
        proposal.result_url = res.result_url;

        let attachedCount = 0;
        const failedNames: string[] = [];
        if (
          filesToAttach.length > 0 &&
          (res.result_kind === 'manuelt_bilag' || res.result_kind === 'kontantstrom')
        ) {
          confirmBtn.textContent = t('Laster opp vedlegg …', 'Uploading attachments …');
          const uploads = await Promise.allSettled(
            filesToAttach.map((file) => uploadDocument(current.id, res.result_id, file)),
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
          host.clearThreadVoucherFiles();
        }

        renderExecutedFoot(res.result_kind, res.result_label, res.result_url, attachedCount);
        if (failedNames.length > 0) {
          const joined = failedNames.join(', ');
          errBox.textContent = t(
            `Bilaget er bokført, men disse vedleggene ble ikke lagret: ${joined}. Du kan legge dem ved direkte på bilaget.`,
            `The voucher was posted, but these attachments could not be saved: ${joined}. You can attach them directly on the voucher.`,
          );
          errBox.hidden = false;
        }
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
      }
    });
    foot.append(confirmBtn);
  }

  card.append(foot);
  return card;
}
