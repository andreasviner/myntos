/**
 * Unified, calm Batch Workbench / Stepper Stack for KI chat messages that
 * propose 2+ actions at once (multiple invoice drafts, quotes, order
 * confirmations, products, customers, vouchers, or mixed batches).
 *
 * - 1 proposal -> delegates directly to `renderChatActionCard` unchanged.
 * - 2+ proposals -> renders ONE `.compact-batch` container with hairline row
 *   dividers, live progress counter + slim bar, combined total (`Decimal` via
 *   exact BigInt øre arithmetic), `Vis alle`/`Skjul alle` toggle, Stage 1
 *   draft-only `Opprett alle (N)` button, and Stage 2 safe `Utsted og send
 *   alle (N)` button opening the mandatory anti-accident confirmation dialog
 *   once 2+ invoice drafts are saved and unissued.
 */

import { ApiError, type Faktura } from '../api';
import { executeKiChatAction, type ChatActionProposal } from '../api_autopost';
import { show } from '../dom';
import { t } from '../i18n';
import { renderChatActionCard, type ChatActionCardHost } from '../ki_chat_action_card';
import { canInCompany, isTestCompany, safeNext } from '../session';
import {
  openBatchInvoiceIssueDialog,
  type BatchIssueDraftRef,
} from './batch_invoice_issue_dialog';
import {
  batchHeadingLabel,
  computeBatchCombinedTotal,
  extractRowSummary,
  isBatchExecutable,
  isCreateLikeBatch,
  makeBatchCheckSvg,
  makeBatchChevronSvg,
  proposalCurrency,
  proposalKindKey,
  strOrEmpty,
} from './batch_stack_helpers';
import {
  releaseProposalExecution,
  tryAcquireProposalExecution,
} from './proposal_math';
import { buildExecuteActionBase } from './proposal_preview_edit';

export { batchHeadingLabel, computeBatchCombinedTotal, isBatchExecutable };

let batchSeq = 0;

interface BatchRowController {
  readonly index: number;
  readonly proposal: ChatActionProposal;
  readonly root: HTMLElement;
  isExpanded(): boolean;
  setExpanded(expanded: boolean): void;
  setBusy(busy: boolean): void;
  markIssued(issued: Faktura, sentEhf?: boolean): void;
  syncVisual(remountPanelIfMounted?: boolean): void;
}

/**
 * Render one or more KI chat action proposals.
 *
 * - Single proposal: returns the standard `renderChatActionCard` unchanged.
 * - 2+ proposals: returns the unified `.compact-batch` workbench.
 */
export function renderChatActionGroup(
  proposals: readonly ChatActionProposal[],
  host: ChatActionCardHost,
): HTMLElement {
  if (proposals.length === 0) {
    const empty = document.createElement('div');
    empty.hidden = true;
    return empty;
  }
  if (proposals.length === 1) {
    return renderChatActionCard(proposals[0]!, host);
  }

  const batchId = ++batchSeq;
  const mountCompanyId = host.getCompany()?.id ?? null;
  const isSameMountCompany = (company: ReturnType<ChatActionCardHost['getCompany']>): boolean =>
    company !== undefined &&
    company !== null &&
    (mountCompanyId === null || company.id === mountCompanyId);
  const isMixedBatch = new Set(proposals.map(proposalKindKey)).size > 1;
  const workbench = document.createElement('section');
  workbench.className = 'compact-batch';
  workbench.dataset.batchCount = String(proposals.length);
  workbench.dataset.mixedBatch = String(isMixedBatch);
  workbench.setAttribute('aria-label', batchHeadingLabel(proposals));

  // --- Batch Header --------------------------------------------------------
  const header = document.createElement('header');
  header.className = 'compact-batch__header';

  const headerTop = document.createElement('div');
  headerTop.className = 'compact-batch__header-top';

  const summaryWrap = document.createElement('div');
  summaryWrap.className = 'compact-batch__summary';

  const titleRow = document.createElement('div');
  titleRow.className = 'compact-batch__title-row';

  const titleEl = document.createElement('h3');
  titleEl.className = 'compact-batch__title';
  titleEl.dataset.role = 'batch-title';
  titleEl.textContent = batchHeadingLabel(proposals);

  const progressPill = document.createElement('span');
  progressPill.className = 'compact-batch__progress-pill';
  progressPill.dataset.role = 'batch-progress';

  titleRow.append(titleEl, progressPill);
  summaryWrap.append(titleRow);

  const totalEl = document.createElement('p');
  totalEl.className = 'compact-batch__total';
  totalEl.dataset.role = 'batch-total';
  summaryWrap.append(totalEl);

  function syncBatchTotal(): void {
    const combinedTotal = computeBatchCombinedTotal(proposals);
    if (combinedTotal !== null) {
      totalEl.textContent = t(`Totalt ${combinedTotal}`, `Total ${combinedTotal}`);
      show(totalEl, true);
    } else {
      totalEl.textContent = '';
      show(totalEl, false);
    }
  }
  syncBatchTotal();

  const controls = document.createElement('div');
  controls.className = 'compact-batch__controls';

  const toggleAllBtn = document.createElement('button');
  toggleAllBtn.type = 'button';
  toggleAllBtn.className = 'btn btn-ghost btn-small';
  toggleAllBtn.dataset.role = 'batch-toggle-all';

  const executeAllBtn = document.createElement('button');
  executeAllBtn.type = 'button';
  executeAllBtn.className = 'btn btn-primary btn-small';
  executeAllBtn.dataset.role = 'batch-execute-all';
  executeAllBtn.hidden = true;

  const issueAllBtn = document.createElement('button');
  issueAllBtn.type = 'button';
  issueAllBtn.className = 'btn btn-primary btn-small';
  issueAllBtn.dataset.role = 'batch-issue-all';
  issueAllBtn.hidden = true;

  controls.append(toggleAllBtn, executeAllBtn, issueAllBtn);
  headerTop.append(summaryWrap, controls);

  const progressBar = document.createElement('div');
  progressBar.className = 'compact-batch__bar';
  progressBar.setAttribute('aria-hidden', 'true');
  const progressBarFill = document.createElement('div');
  progressBarFill.className = 'compact-batch__bar-fill';
  progressBar.append(progressBarFill);

  const errorBox = document.createElement('p');
  errorBox.className = 'compact-batch__error';
  errorBox.dataset.role = 'batch-error';
  errorBox.setAttribute('role', 'alert');
  errorBox.hidden = true;

  header.append(headerTop, progressBar, errorBox);

  // --- Numbered Rows -------------------------------------------------------
  const rowsContainer = document.createElement('div');
  rowsContainer.className = 'compact-batch__rows';

  const rows: BatchRowController[] = [];
  const issuedInvoiceIds = new Set<number>();
  const discardedInvoiceIds = new Set<number>();
  let runningBatch = false;
  let userExpandedAll = false;

  const firstPendingIndex = proposals.findIndex((p) => !p.executed);

  function eligibleRows(): BatchRowController[] {
    const company = host.getCompany();
    if (!isSameMountCompany(company)) return [];
    return rows.filter((row) => isBatchExecutable(row.proposal, company));
  }

  function savedUnissuedInvoiceRows(): BatchRowController[] {
    return rows.filter(
      (row) =>
        row.proposal.action_type === 'utkast_faktura' &&
        row.proposal.executed &&
        row.proposal.result_kind === 'faktura_utkast' &&
        row.proposal.result_id !== null &&
        row.proposal.result_id > 0 &&
        !issuedInvoiceIds.has(row.proposal.result_id) &&
        !discardedInvoiceIds.has(row.proposal.result_id),
    );
  }

  function syncToggleAllLabel(): void {
    const allExpanded = rows.every((row) => row.isExpanded());
    toggleAllBtn.textContent = allExpanded
      ? t('Skjul alle', 'Collapse all')
      : t('Vis alle', 'Expand all');
  }

  function syncHeader(): void {
    const company = host.getCompany();
    const total = rows.length;
    const done = rows.filter((row) => row.proposal.executed).length;
    const issuedCount = rows.filter(
      (row) =>
        row.proposal.action_type === 'utkast_faktura' &&
        row.proposal.result_id !== null &&
        issuedInvoiceIds.has(row.proposal.result_id),
    ).length;
    const allInvoices = rows.every((row) => row.proposal.action_type === 'utkast_faktura');
    const allIssued = allInvoices && issuedCount === total && total > 0;
    const allDone = done === total;

    progressPill.dataset.complete = String(allDone || allIssued);
    titleEl.textContent = allIssued
      ? t(`${total} fakturaer utstedt`, `${total} invoices issued`)
      : batchHeadingLabel(proposals);
    if (allIssued) {
      progressPill.textContent = t(`${issuedCount} av ${total} utstedt`, `${issuedCount} of ${total} issued`);
    } else if (allDone && allInvoices) {
      progressPill.textContent = t(`${done} av ${total} utkast lagret`, `${done} of ${total} drafts saved`);
    } else if (allDone) {
      progressPill.textContent = t(`${done} av ${total} fullført`, `${done} of ${total} completed`);
    } else {
      progressPill.textContent = t(`${done} av ${total} lagret`, `${done} of ${total} saved`);
    }

    const pct = total > 0 ? Math.round((done / total) * 100) : 0;
    if (progressBarFill.style !== undefined) {
      progressBarFill.style.width = `${pct}%`;
    }

    const eligible = eligibleRows();
    const showBatchBtn = !runningBatch && eligible.length >= 2;
    const unissuedInvoices = savedUnissuedInvoiceRows();
    const canWriteInvoices =
      isSameMountCompany(company) &&
      (canInCompany(company, 'ledger:write') || canInCompany(company, 'invoices:write'));
    const showIssueAllBtn =
      !runningBatch && !showBatchBtn && canWriteInvoices && unissuedInvoices.length >= 2;

    const hasBatchPrimary = runningBatch || showBatchBtn || showIssueAllBtn;
    workbench.dataset.hasBatchPrimary = String(hasBatchPrimary);

    if (!runningBatch) {
      show(executeAllBtn, showBatchBtn);
      executeAllBtn.disabled = false;
      if (showBatchBtn) {
        const createLike = isCreateLikeBatch(eligible.map((r) => r.proposal));
        executeAllBtn.textContent = createLike
          ? t(`Opprett alle (${eligible.length})`, `Create all (${eligible.length})`)
          : t(`Godkjenn alle (${eligible.length})`, `Approve all (${eligible.length})`);
      }
    }

    show(issueAllBtn, showIssueAllBtn);
    issueAllBtn.disabled = false;
    if (showIssueAllBtn && company !== undefined) {
      const count = unissuedInvoices.length;
      issueAllBtn.textContent = isTestCompany(company)
        ? t(`Utsted testfakturaer (${count})`, `Issue test invoices (${count})`)
        : t(`Utsted og send alle (${count})`, `Issue and send all (${count})`);
    }
    syncToggleAllLabel();
  }

  function handleManualItemExecuted(executedIndex: number): void {
    const row = rows[executedIndex];
    if (row !== undefined) {
      row.syncVisual(false);
    }
    syncHeader();

    if (runningBatch) return;
    // Smoothly step to the next unexecuted item so reviewing 3–10 proposals stays effortless.
    const nextAfter = rows.findIndex((r, idx) => idx > executedIndex && !r.proposal.executed);
    const nextIndex = nextAfter >= 0 ? nextAfter : rows.findIndex((r) => !r.proposal.executed);
    if (nextIndex >= 0 && nextIndex !== executedIndex) {
      if (!userExpandedAll && row !== undefined) {
        row.setExpanded(false);
      }
      rows[nextIndex]?.setExpanded(true);
      syncToggleAllLabel();
    }
  }

  proposals.forEach((proposal, index) => {
    const panelId = `compact-batch-panel-${batchId}-${index}`;
    const rowEl = document.createElement('div');
    rowEl.className = 'compact-batch__row';
    rowEl.dataset.rowIndex = String(index);

    const rowTop = document.createElement('div');
    rowTop.className = 'compact-batch__row-top';

    const headBtn = document.createElement('button');
    headBtn.type = 'button';
    headBtn.className = 'compact-batch__row-head';
    headBtn.dataset.role = 'batch-row-head';
    headBtn.setAttribute('aria-controls', panelId);

    const lead = document.createElement('span');
    lead.className = 'compact-batch__row-lead';

    const numBadge = document.createElement('span');
    numBadge.className = 'compact-batch__num';
    numBadge.dataset.role = 'batch-row-num';

    const mainCol = document.createElement('span');
    mainCol.className = 'compact-batch__row-main';

    const topLine = document.createElement('span');
    topLine.className = 'compact-batch__row-line';

    // Only show per-row type pills in mixed batches (Unslop #6).
    let entityBadge: HTMLSpanElement | null = null;
    if (isMixedBatch) {
      entityBadge = document.createElement('span');
      entityBadge.className = 'compact-batch__badge';
    }

    const itemTitle = document.createElement('span');
    itemTitle.className = 'compact-batch__row-title';
    itemTitle.setAttribute('data-no-translate', '');

    const itemSub = document.createElement('span');
    itemSub.className = 'compact-batch__row-sub';

    if (entityBadge !== null) {
      topLine.append(entityBadge, itemTitle);
    } else {
      topLine.append(itemTitle);
    }
    mainCol.append(topLine, itemSub);
    lead.append(numBadge, mainCol);

    const rightCol = document.createElement('span');
    rightCol.className = 'compact-batch__row-right';

    const amountEl = document.createElement('span');
    amountEl.className = 'compact-batch__row-amount';

    const chevron = makeBatchChevronSvg();
    rightCol.append(amountEl, chevron);

    headBtn.append(lead, rightCol);

    const openLink = document.createElement('a');
    openLink.className = 'compact-batch__row-link';
    openLink.dataset.role = 'batch-row-link';
    openLink.textContent = t('Åpne', 'Open');
    openLink.hidden = true;

    rowTop.append(headBtn, openLink);

    const panel = document.createElement('div');
    panel.className = 'compact-batch__panel';
    panel.id = panelId;
    panel.hidden = true;

    let expanded = false;
    let panelMounted = false;
    let panelDirty = false;

    const markIssued = (issued: Faktura, sentEhf = false): void => {
      if (proposal.result_id !== null) issuedInvoiceIds.add(proposal.result_id);
      issuedInvoiceIds.add(issued.id);
      rowEl.dataset.issued = 'true';
      const docNo = issued.document_number;
      proposal.result_label = docNo
        ? sentEhf
          ? t(`Utstedt og sendt · ${docNo}`, `Issued and sent · ${docNo}`)
          : t(`Utstedt · ${docNo}`, `Issued · ${docNo}`)
        : t('Utstedt', 'Issued');
      proposal.result_url = `/faktura/#faktura-${issued.id}`;
      syncVisual(true);
    };

    const rowHost: ChatActionCardHost = {
      ...host,
      onActionExecuted: (updated) => {
        host.onActionExecuted?.(updated);
        handleManualItemExecuted(index);
      },
      onInvoiceIssued: (issued) => {
        markIssued(issued, issued.ehf_sending?.status === 'pending' || issued.ehf_sending?.status === 'delivered');
        syncHeader();
        host.onInvoiceIssued?.(issued);
      },
      onInvoiceDiscarded: (draftId) => {
        discardedInvoiceIds.add(draftId);
        rowEl.dataset.discarded = 'true';
        itemSub.textContent = t('Utkast slettet', 'Draft deleted');
        show(itemSub, true);
        show(openLink, false);
        syncHeader();
        host.onInvoiceDiscarded?.(draftId);
      },
      onProposalEdited: (updated) => {
        syncVisual(false);
        syncBatchTotal();
        syncHeader();
        host.onProposalEdited?.(updated);
      },
    };

    const mountPanel = (): void => {
      panel.replaceChildren(renderChatActionCard(proposal, rowHost));
      panelMounted = true;
      panelDirty = false;
    };

    const setExpanded = (next: boolean): void => {
      expanded = next;
      rowEl.dataset.expanded = String(next);
      headBtn.setAttribute('aria-expanded', String(next));
      if (next && (!panelMounted || panelDirty)) {
        mountPanel();
      }
      show(panel, next);
    };

    const syncVisual = (remountPanelIfMounted = false): void => {
      const meta = extractRowSummary(proposal);
      rowEl.dataset.executed = String(proposal.executed);
      if (entityBadge !== null) entityBadge.textContent = meta.badge;
      itemTitle.textContent = meta.title;

      if (proposal.executed) {
        numBadge.replaceChildren(makeBatchCheckSvg());
        const isDiscarded =
          proposal.result_id !== null && discardedInvoiceIds.has(proposal.result_id);
        itemSub.textContent = isDiscarded
          ? t('Utkast slettet', 'Draft deleted')
          : proposal.result_label?.trim() || t('Lagret', 'Saved');
        show(itemSub, true);
        if (!isDiscarded && proposal.result_url) {
          const safeHref = safeNext(proposal.result_url);
          if (safeHref !== '/' || proposal.result_url === '/') {
            openLink.href = safeHref;
            show(openLink, true);
          } else {
            show(openLink, false);
          }
        } else {
          show(openLink, false);
        }
      } else {
        numBadge.replaceChildren(String(index + 1));
        itemSub.textContent = meta.subtitle;
        show(itemSub, meta.subtitle !== '');
        show(openLink, false);
      }

      if (meta.amount !== null) {
        amountEl.textContent = meta.amount;
        show(amountEl, true);
      } else {
        amountEl.textContent = '';
        show(amountEl, false);
      }

      if (remountPanelIfMounted && panelMounted) {
        if (expanded) {
          mountPanel();
        } else {
          panelDirty = true;
        }
      }
    };

    headBtn.addEventListener('click', () => {
      setExpanded(!expanded);
      if (!expanded) userExpandedAll = false;
      syncToggleAllLabel();
    });

    rowEl.append(rowTop, panel);
    rowsContainer.append(rowEl);

    const controller: BatchRowController = {
      index,
      proposal,
      root: rowEl,
      isExpanded: () => expanded,
      setExpanded,
      setBusy: (busy: boolean) => {
        rowEl.dataset.busy = String(busy);
      },
      markIssued,
      syncVisual,
    };

    syncVisual(false);
    setExpanded(index === firstPendingIndex);
    rows.push(controller);
  });

  toggleAllBtn.addEventListener('click', () => {
    const allExpanded = rows.every((row) => row.isExpanded());
    const next = !allExpanded;
    userExpandedAll = next;
    for (const row of rows) {
      row.setExpanded(next);
    }
    syncToggleAllLabel();
  });

  executeAllBtn.addEventListener('click', async () => {
    if (runningBatch) return;
    const company = host.getCompany();
    if (!isSameMountCompany(company) || company === undefined) return;
    const targets = eligibleRows();
    if (targets.length < 2) return;

    runningBatch = true;
    show(errorBox, false);
    errorBox.textContent = '';
    executeAllBtn.disabled = true;
    show(issueAllBtn, false);
    const createLike = isCreateLikeBatch(targets.map((r) => r.proposal));
    const total = targets.length;
    let completed = 0;

    try {
      let threadId = host.getActiveThreadId();
      if (threadId === null && host.ensureThread !== undefined) {
        threadId = await host.ensureThread();
      }
      if (threadId === null) {
        throw new ApiError(
          400,
          t('Ingen aktiv samtale.', 'No active conversation.'),
          'no_thread',
        );
      }

      for (const row of targets) {
        const active = host.getCompany();
        if (active === undefined || active.id !== company.id) break;
        const currentThread = host.getActiveThreadId();
        if (currentThread !== null && currentThread !== threadId) break;
        if (!isBatchExecutable(row.proposal, active)) continue;
        if (!tryAcquireProposalExecution(row.proposal)) continue;

        executeAllBtn.textContent = createLike
          ? t(`Oppretter ${completed + 1} av ${total} …`, `Creating ${completed + 1} of ${total} …`)
          : t(`Utfører ${completed + 1} av ${total} …`, `Executing ${completed + 1} of ${total} …`);
        row.setBusy(true);
        try {
          const attachable = row.proposal.attachable_files ?? [];
          const attachmentPayload =
            attachable.length > 0
              ? {
                  attach_chat_files: true,
                  attachment_ids: attachable.map((f) => f.attachment_id),
                }
              : {};
          const res = await executeKiChatAction(active.id, threadId, {
            ...buildExecuteActionBase(row.proposal),
            ...attachmentPayload,
          });
          row.proposal.executed = true;
          row.proposal.result_kind = res.result_kind;
          row.proposal.result_id = res.result_id;
          row.proposal.result_label = res.result_label;
          row.proposal.result_url = res.result_url;
          completed += 1;
          row.setBusy(false);
          if (host.getCompany()?.id !== active.id) break;
          if (!userExpandedAll) {
            row.setExpanded(false);
          }
          // Mark any mounted panel dirty (or remount if visible) so re-expanding
          // never shows a stale pre-execution card with an active confirm button.
          row.syncVisual(true);
          host.onActionExecuted?.(row.proposal);
          syncHeader();
        } catch (err: unknown) {
          row.setBusy(false);
          if (host.getCompany()?.id !== active.id) break;
          row.setExpanded(true);
          const detail =
            err instanceof ApiError
              ? err.message
              : t('Kunne ikke utføre punktet.', 'Could not execute this item.');
          errorBox.textContent = t(
            `Stoppet ved punkt ${row.index + 1}: ${detail}`,
            `Stopped at item ${row.index + 1}: ${detail}`,
          );
          show(errorBox, true);
          break;
        } finally {
          releaseProposalExecution(row.proposal);
        }
      }
    } catch (err: unknown) {
      if (host.getCompany()?.id !== company.id) return;
      errorBox.textContent =
        err instanceof ApiError
          ? err.message
          : t('Kunne ikke fullføre alle punktene.', 'Could not complete all items.');
      show(errorBox, true);
    } finally {
      runningBatch = false;
      syncHeader();
    }
  });

  issueAllBtn.addEventListener('click', () => {
    const company = host.getCompany();
    if (
      !isSameMountCompany(company) ||
      company === undefined ||
      runningBatch ||
      (!canInCompany(company, 'ledger:write') && !canInCompany(company, 'invoices:write'))
    ) {
      return;
    }
    const unissued = savedUnissuedInvoiceRows();
    if (unissued.length < 2) return;

    const draftRefs: BatchIssueDraftRef[] = unissued.map((row) => ({
      draftId: row.proposal.result_id!,
      fallbackBuyerName: strOrEmpty(row.proposal.payload?.buyer_name) || row.proposal.title,
      fallbackGrossTotal: row.proposal.preview_total,
      fallbackCurrency: proposalCurrency(row.proposal),
    }));

    openBatchInvoiceIssueDialog({
      company,
      drafts: draftRefs,
      onAlreadyIssued: (alreadyIssuedDocs) => {
        if (host.getCompany()?.id !== company.id) return;
        for (const doc of alreadyIssuedDocs) {
          issuedInvoiceIds.add(doc.id);
          const matchedRow = rows.find((r) => r.proposal.result_id === doc.id);
          if (matchedRow !== undefined) {
            matchedRow.markIssued(
              doc,
              doc.ehf_sending?.status === 'pending' || doc.ehf_sending?.status === 'delivered',
            );
          }
        }
        syncHeader();
      },
      onBatchIssued: (results) => {
        if (host.getCompany()?.id !== company.id) return;
        for (const res of results) {
          if (!res.ok || res.issued === null) continue;
          issuedInvoiceIds.add(res.draftId);
          issuedInvoiceIds.add(res.issued.id);
          const matchedRow = rows.find((r) => r.proposal.result_id === res.draftId);
          if (matchedRow !== undefined) {
            matchedRow.markIssued(res.issued, res.sentEhf && res.sendError === null);
          }
          host.onInvoiceIssued?.(res.issued);
        }
        syncHeader();
      },
    });
  });

  workbench.append(header, rowsContainer);
  syncHeader();
  return workbench;
}
