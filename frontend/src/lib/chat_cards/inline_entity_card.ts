/**
 * Collapsed inline chat preview card for products, customers, suppliers,
 * projects, departments/dimensions, recurring invoices, agreements, CRM, and
 * generic `api_utfor` proposals across `/ki/`, `/`, and help chat.
 *
 * Uses the same `.compact-card` language as `inline_invoice_compact.ts`:
 * shows only the 2-3 essential fields up front, folds secondary fields inside
 * collapsed `<details class="compact-more">` ("Alle detaljer"), and provides
 * `Forhåndsvis` (always) and `Rediger` (for editable entities like products)
 * before explicit confirmation.
 */
import { ApiError, type Company } from '../api';
import { executeKiChatAction, type ChatActionProposal } from '../api_autopost';
import { actionOpenLinkLabel } from '../autopost';
import { setStatus, show } from '../dom';
import { makeCheckCircleSvg, makePencilSvg } from '../faktura/inline_invoice_views';
import { t } from '../i18n';
import { canInCompany, safeNext } from '../session';
import {
  buildCollapsedDetails,
  buildCompactLinesList,
  buildCompactRowsList,
  extractPreviewCard,
  requiredPermissionForEntityKind,
} from './preview_card_types';
import {
  buildExecuteActionBase,
  canQuickEditProposal,
  openProposalPreviewDialog,
  openProposalQuickEditDialog,
} from './proposal_preview_edit';
import {
  isProposalExecuting,
  releaseProposalExecution,
  tryAcquireProposalExecution,
} from './proposal_math';

export interface InlineEntityHost {
  getCompany: () => Company | null | undefined;
  getActiveThreadId: () => number | null;
  ensureThread?: () => Promise<number | null>;
  onExecuted?: (proposal: ChatActionProposal) => void;
  onProposalEdited?: (proposal: ChatActionProposal) => void;
}

/**
 * Mount a collapsed `.compact-card` for any `api_utfor` proposal carrying a
 * server-validated `preview_card`. Returns `null` if no `preview_card` exists.
 */
export function mountInlineEntityFromChatAction(
  proposal: ChatActionProposal,
  host: InlineEntityHost,
): HTMLElement | null {
  if (extractPreviewCard(proposal) === null) return null;

  const container = document.createElement('div');
  container.className = 'inline-invoice-host';
  const mountCompanyId = host.getCompany()?.id ?? null;

  const isSameMountCompany = (active: Company | null | undefined): active is Company =>
    active !== null &&
    active !== undefined &&
    (mountCompanyId === null || active.id === mountCompanyId);

  const renderCard = (): void => {
    const card = extractPreviewCard(proposal);
    if (card === null) return;
    const company = host.getCompany();
    const requiredPerm = requiredPermissionForEntityKind(card.entity_kind);
    const mayWrite = isSameMountCompany(company) && canInCompany(company, requiredPerm);
    const editable = mayWrite && canQuickEditProposal(proposal);

    const article = document.createElement('article');
    article.className = 'compact-card';
    article.dataset.pending = proposal.executed ? 'false' : 'true';

    const errStatus = document.createElement('p');
    errStatus.className = 'status compact-card__status';
    errStatus.hidden = true;

    const badgeRow = document.createElement('div');
    badgeRow.className = 'compact-card__badge-row';

    const aiBadge = document.createElement('span');
    aiBadge.className = 'compact-badge';
    aiBadge.textContent = t('Fylt ut med KI', 'Filled with AI');

    const stateBadge = document.createElement('span');
    stateBadge.className = proposal.executed
      ? 'compact-badge compact-badge--ok'
      : 'compact-badge compact-badge--muted';
    stateBadge.textContent = proposal.executed
      ? `${card.badge} · ${t('opprettet', 'created')}`
      : `${card.badge} · ${t('utkast', 'draft')}`;

    badgeRow.append(aiBadge, stateBadge);

    const head = document.createElement('header');
    head.className = 'compact-card__head';
    const identity = document.createElement('div');
    identity.className = 'compact-card__identity';
    const avatar = document.createElement('span');
    avatar.className = 'compact-avatar';
    avatar.setAttribute('aria-hidden', 'true');
    avatar.textContent = card.initials;

    const titles = document.createElement('div');
    titles.className = 'compact-card__titles';
    const h2 = document.createElement('h3');
    h2.className = 'compact-card__title';
    h2.textContent = card.title;
    h2.setAttribute('data-no-translate', '');
    titles.append(h2);
    if (card.subtitle !== '') {
      const sub = document.createElement('p');
      sub.className = 'compact-card__sub';
      sub.textContent = card.subtitle;
      titles.append(sub);
    }
    identity.append(avatar, titles);
    head.append(identity);

    if (card.amount !== null) {
      const amountStack = document.createElement('div');
      amountStack.className = 'compact-card__amount-stack';
      const amt = document.createElement('div');
      amt.className = 'compact-card__amount';
      amt.textContent = card.amount;
      amountStack.append(amt);
      if (card.amount_caption !== null) {
        const cap = document.createElement('span');
        cap.className = 'compact-card__amount-sub';
        cap.textContent = card.amount_caption;
        amountStack.append(cap);
      }
      head.append(amountStack);
    }

    const body = document.createElement('div');
    body.className = 'compact-card__body';

    if (card.lines.length > 0) {
      body.append(buildCompactLinesList(card.lines, t('Linjer', 'Lines')));
    }
    if (card.primary_rows.length > 0) {
      body.append(buildCompactRowsList(card.primary_rows));
    }
    if (card.callout !== null) {
      const callout = document.createElement('div');
      callout.className = 'compact-callout compact-callout--ok';
      callout.append(makeCheckCircleSvg());
      const span = document.createElement('span');
      span.textContent = card.callout;
      callout.append(span);
      body.append(callout);
    }
    if (proposal.warnings.length > 0) {
      const findings = document.createElement('div');
      findings.className = 'compact-findings';
      findings.dataset.tone = 'warn';
      const ul = document.createElement('ul');
      ul.className = 'violations';
      for (const w of proposal.warnings) {
        const li = document.createElement('li');
        li.dataset.severity = 'advarsel';
        li.textContent = w;
        ul.append(li);
      }
      findings.append(ul);
      body.append(findings);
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
        'Legg ved opplastede filer som dokumentasjon',
        'Attach uploaded files as documentation',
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
      body.append(attachBox);
    }

    const moreDetails = buildCollapsedDetails(card.detail_rows);

    const footer = document.createElement('footer');
    footer.className = 'compact-card__footer';

    const renderConfirmedFooter = (
      resultKind: string | null,
      resultLabel: string | null,
      resultUrl: string | null,
      attachedCount = 0,
    ): void => {
      article.dataset.pending = 'false';
      if (attachBox !== null) show(attachBox, false);
      stateBadge.className = 'compact-badge compact-badge--ok';
      stateBadge.textContent = `${card.badge} · ${t('lagret', 'saved')}`;
      footer.replaceChildren();

      const footLeft = document.createElement('div');
      footLeft.className = 'compact-card__footer-left';
      const doneSpan = document.createElement('span');
      doneSpan.className = 'compact-card__done-label';
      const baseLabel = resultLabel ?? t('Godkjent og utført', 'Approved and executed');
      doneSpan.textContent =
        attachedCount > 0
          ? `${baseLabel} · ${
              attachedCount === 1
                ? t('1 vedlegg arkivert', '1 attachment archived')
                : t(`${attachedCount} vedlegg arkivert`, `${attachedCount} attachments archived`)
            }`
          : baseLabel;
      footLeft.append(doneSpan);

      const footRight = document.createElement('div');
      footRight.className = 'compact-card__footer-right';
      if (resultUrl) {
        const safeHref = safeNext(resultUrl);
        if (safeHref !== '/' || resultUrl === '/') {
          const link = document.createElement('a');
          link.className = 'btn btn-primary btn-small';
          link.href = safeHref;
          link.textContent =
            resultKind && resultKind !== 'api_handling'
              ? actionOpenLinkLabel(resultKind)
              : card.open_label;
          footRight.append(link);
        }
      }
      footer.append(footLeft, footRight);
    };

    if (proposal.executed) {
      renderConfirmedFooter(proposal.result_kind, proposal.result_label, proposal.result_url);
    } else {
      const footLeft = document.createElement('div');
      footLeft.className = 'compact-card__footer-left';
      const footRight = document.createElement('div');
      footRight.className = 'compact-card__footer-right';

      let editBtn: HTMLButtonElement | null = null;

      const openEdit = (): void => {
        const active = host.getCompany();
        if (
          !isSameMountCompany(active) ||
          !canInCompany(active, requiredPerm) ||
          !canQuickEditProposal(proposal) ||
          isProposalExecuting(proposal)
        ) {
          return;
        }
        openProposalQuickEditDialog(proposal, active, {
          onUpdated: () => {
            if (!isSameMountCompany(host.getCompany())) return;
            renderCard();
            host.onProposalEdited?.(proposal);
          },
        });
      };

      if (editable) {
        editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'compact-edit-btn';
        editBtn.dataset.role = 'edit-proposal';
        editBtn.append(makePencilSvg());
        const editSpan = document.createElement('span');
        editSpan.textContent = t('Rediger', 'Edit');
        editBtn.append(editSpan);
        editBtn.addEventListener('click', openEdit);
        footLeft.append(editBtn);
      }

      const previewBtn = document.createElement('button');
      previewBtn.type = 'button';
      previewBtn.className = 'btn btn-ghost btn-small';
      previewBtn.dataset.role = 'preview-proposal';
      previewBtn.textContent = t('Forhåndsvis', 'Preview');
      previewBtn.addEventListener('click', () => {
        const active = host.getCompany();
        if (!isSameMountCompany(active)) return;
        const canEditNow =
          canInCompany(active, requiredPerm) &&
          canQuickEditProposal(proposal) &&
          !isProposalExecuting(proposal);
        openProposalPreviewDialog(proposal, active, {
          mayWrite: canEditNow,
          onEdit: canEditNow ? openEdit : undefined,
        });
      });
      footLeft.append(previewBtn);

      if (mayWrite) {
        const confirmBtn = document.createElement('button');
        confirmBtn.type = 'button';
        confirmBtn.className = 'btn btn-primary btn-small';
        confirmBtn.dataset.role = 'confirm-entity-action';
        confirmBtn.textContent = card.confirm_label;
        confirmBtn.addEventListener('click', async () => {
          const active = host.getCompany();
          if (
            !isSameMountCompany(active) ||
            !canInCompany(active, requiredPerm) ||
            proposal.executed
          ) {
            return;
          }
          if (!tryAcquireProposalExecution(proposal)) return;
          confirmBtn.disabled = true;
          if (editBtn !== null) editBtn.disabled = true;
          show(errStatus, false);
          try {
            let threadId = host.getActiveThreadId();
            if (threadId === null && host.ensureThread !== undefined) {
              threadId = await host.ensureThread();
            }
            if (host.getCompany()?.id !== active.id) {
              confirmBtn.disabled = false;
              if (editBtn !== null) editBtn.disabled = false;
              return;
            }
            if (threadId === null) {
              throw new ApiError(
                400,
                t('Ingen aktiv samtale.', 'No active conversation.'),
                'no_thread',
              );
            }
            const attachSelected = attachCheckbox !== null ? attachCheckbox.checked : true;
            const res = await executeKiChatAction(active.id, threadId, {
              ...buildExecuteActionBase(proposal),
              attach_chat_files: attachSelected,
              ...(attachSelected && attachableFiles.length > 0
                ? { attachment_ids: attachableFiles.map((f) => f.attachment_id) }
                : {}),
            });
            proposal.executed = true;
            proposal.result_kind = res.result_kind;
            proposal.result_id = res.result_id;
            proposal.result_label = res.result_label;
            proposal.result_url = res.result_url;
            if (host.getCompany()?.id !== active.id) return;
            const attachedDocs = res.attached_documents ?? [];
            const attachWarns = res.attachment_warnings ?? [];
            renderConfirmedFooter(
              res.result_kind,
              res.result_label,
              res.result_url,
              attachedDocs.length,
            );
            if (attachWarns.length > 0) {
              setStatus(errStatus, attachWarns.join(' '), 'ok');
            }
            host.onExecuted?.(proposal);
          } catch (err: unknown) {
            if (proposal.executed || host.getCompany()?.id !== active.id) return;
            confirmBtn.disabled = false;
            if (editBtn !== null) editBtn.disabled = false;
            setStatus(
              errStatus,
              err instanceof ApiError
                ? err.message
                : t('Kunne ikke utføre handlingen.', 'Could not execute the action.'),
            );
          } finally {
            releaseProposalExecution(proposal);
          }
        });
        footRight.append(confirmBtn);
      } else {
        const ro = document.createElement('span');
        ro.className = 'compact-card__sub';
        ro.textContent = t('Kun lesetilgang i dette selskapet.', 'Read-only access in this company.');
        footRight.append(ro);
      }
      footer.append(footLeft, footRight);
    }

    article.append(errStatus, badgeRow, head, body);
    if (moreDetails !== null) article.append(moreDetails);
    article.append(footer);
    container.replaceChildren(article);
  };

  renderCard();
  return container;
}
