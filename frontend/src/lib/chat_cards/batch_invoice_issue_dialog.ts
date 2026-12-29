/**
 * Two-stage safe Batch Invoice Issue & Send confirmation `<dialog>`.
 *
 * Stage 1 (`Opprett alle (N)`) creates drafts only. Stage 2 (`Utsted og send
 * alle (N)`) ALWAYS opens this native `<dialog>` which:
 * 1. Fetches live draft compliance (§ 5-1 violations) and Peppol/EHF recipient
 *    status for every saved draft in the batch.
 * 2. Presents a scannable per-invoice checklist (blocked drafts unchecked &
 *    disabled with exact reason + fix link) and an exact BigInt øre total.
 * 3. Requires an explicit, unchecked-by-default safety confirmation checkbox
 *    before enabling `Bekreft og utsted (N)` or `Utsted uten å sende`.
 * 4. Executes sequentially and transitions in place into a clear receipt
 *    panel (zero nested modals, Unslop #3).
 */

import {
  ApiError,
  issueFaktura,
  sendFaktura,
  WrongCompanyError,
  type Company,
  type EhfSending,
  type Faktura,
} from '../api';
import { show } from '../dom';
import { invalidateInlineInvoiceEnv } from '../faktura/inline_invoice_payload';
import { formatMoney } from '../faktura/labels';
import { isoDate, orgnummer } from '../format';
import { t } from '../i18n';
import { canInCompany, isTestCompany } from '../session';
import { activeCompanyId } from '../tenant';
import {
  computeSelectedBatchSummary,
  deliveryTagInfo,
  prepareBatchInvoiceItems,
  renderBatchIssueReceiptContent,
  type BatchIssueDraftRef,
  type BatchIssueItemResult,
  type BatchIssuePreparedItem,
  type BatchSelectionSummary,
} from './batch_invoice_issue_model';
import { closeModalSafe, showModalSafe } from './proposal_preview_dialog';

export {
  computeSelectedBatchSummary,
  prepareBatchInvoiceItems,
  type BatchIssueDraftRef,
  type BatchIssueItemResult,
  type BatchIssuePreparedItem,
  type BatchSelectionSummary,
};

export interface BatchIssueConfirmContentOptions {
  company: Company;
  items: readonly BatchIssuePreparedItem[];
  onCancel?: () => void;
  onConfirm?: (selectedItems: BatchIssuePreparedItem[], sendEhf: boolean) => void;
}

export interface BatchInvoiceIssueDialogOptions {
  company: Company;
  drafts: readonly BatchIssueDraftRef[];
  /** Optional preloaded review items (skips network fetch for tests & live showcase previews). */
  preloadedItems?: readonly BatchIssuePreparedItem[];
  onAlreadyIssued?: (issuedDocs: readonly Faktura[]) => void;
  onBatchIssued?: (results: readonly BatchIssueItemResult[]) => void;
}

function makeCloseSvg(): SVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const mk = (tag: string, attrs: Record<string, string>): SVGElement => {
    const node =
      typeof document.createElementNS === 'function'
        ? document.createElementNS(ns, tag)
        : (document.createElement(tag) as unknown as SVGElement);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const svg = mk('svg', {
    viewBox: '0 0 16 16',
    width: '15',
    height: '15',
    fill: 'none',
    'aria-hidden': 'true',
  });
  svg.append(
    mk('path', {
      d: 'M4 4l8 8M12 4l-8 8',
      stroke: 'currentColor',
      'stroke-width': '1.65',
      'stroke-linecap': 'round',
    }),
  );
  return svg;
}

function safeRemove(node: Element): void {
  if (typeof node.remove === 'function') node.remove();
}

/**
 * Pure interactive review & safety-gate content renderer for Batch Invoice
 * Issue & Send. Used directly inside `<dialog class="batch-issue-dialog">` and
 * reusable in unit tests and live showcase previews without network calls.
 */
export function renderBatchIssueConfirmContent(
  options: BatchIssueConfirmContentOptions,
): HTMLElement {
  const { company, items } = options;
  const isTest = isTestCompany(company);
  const mayIssue =
    canInCompany(company, 'invoices:write') || canInCompany(company, 'ledger:write');
  const selectedIds = new Set<number>(
    mayIssue ? items.filter((i) => i.ready).map((i) => i.draftId) : [],
  );
  const hasReadyItem = mayIssue && items.some((i) => i.ready);

  const wrap = document.createElement('div');
  wrap.className = 'batch-issue-content';
  wrap.dataset.role = 'batch-issue-confirm-content';

  const body = document.createElement('div');
  body.className = 'batch-issue-dialog__body';

  const list = document.createElement('ul');
  list.className = 'batch-issue-list';
  list.setAttribute('aria-label', t('Fakturaer til utstedelse', 'Invoices to issue'));

  const summaryBar = document.createElement('div');
  summaryBar.className = 'batch-issue-summary';
  summaryBar.dataset.role = 'batch-issue-summary';
  summaryBar.setAttribute('aria-live', 'polite');

  const legal = document.createElement('p');
  legal.className = 'batch-issue-legal';
  legal.dataset.role = 'batch-issue-legal';
  legal.textContent = isTest
    ? t(
        'Testfakturaene bokføres bare i testregnskapet og merkes som TESTFAKTURA. Ingenting sendes til mottakerne.',
        'Test invoices are posted to the test ledger only and marked as TEST INVOICE. Nothing is sent to recipients.',
      )
    : t(
        'Utstedelse er endelig: fakturaene får fortløpende fakturanummer, bokføres i regnskapet og sendes elektronisk der mottaker kan motta EHF. De kan etterpå bare rettes med kreditnota.',
        'Issuing is final: the invoices receive sequential invoice numbers, are posted to the ledger, and are sent electronically where the recipient can receive EHF. Afterwards they can only be corrected with a credit note.',
      );

  const safetyLabel = document.createElement('label');
  safetyLabel.className = 'batch-issue-safety';
  const safetyCheck = document.createElement('input');
  safetyCheck.type = 'checkbox';
  safetyCheck.className = 'batch-issue-safety__check';
  safetyCheck.dataset.role = 'batch-issue-safety-check';
  safetyCheck.checked = false;
  safetyCheck.disabled = !hasReadyItem;
  const safetyText = document.createElement('span');
  safetyText.className = 'batch-issue-safety__text';
  safetyText.textContent = t(
    'Jeg har kontrollert mottakere, beløp og forfallsdato for alle valgte fakturaer',
    'I have verified recipients, amounts, and due dates for all selected invoices',
  );
  safetyLabel.append(safetyCheck, safetyText);

  const footer = document.createElement('footer');
  footer.className = 'batch-issue-dialog__footer';

  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost';
  cancelBtn.dataset.role = 'batch-issue-cancel';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', () => options.onCancel?.());

  const issueOnlyBtn = document.createElement('button');
  issueOnlyBtn.type = 'button';
  issueOnlyBtn.className = 'btn btn-ghost';
  issueOnlyBtn.dataset.role = 'batch-issue-only';
  issueOnlyBtn.textContent = t('Utsted uten å sende', 'Issue without sending');
  issueOnlyBtn.disabled = true;

  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'button';
  confirmBtn.className = 'btn btn-primary';
  confirmBtn.dataset.role = 'batch-issue-confirm';
  confirmBtn.disabled = true;

  const footRight = document.createElement('div');
  footRight.className = 'batch-issue-dialog__foot-right';
  footRight.append(issueOnlyBtn, confirmBtn);
  footer.append(cancelBtn, footRight);

  function syncState(): void {
    const summary = computeSelectedBatchSummary(items, selectedIds);
    const nbNoun = summary.totalCount === 1 ? 'faktura' : 'fakturaer';
    const enNoun = summary.totalCount === 1 ? 'invoice' : 'invoices';
    if (summary.selectedCount > 0 && summary.totalFormatted !== null) {
      summaryBar.textContent = t(
        `Valgt: ${summary.selectedCount} av ${summary.totalCount} ${nbNoun} · Totalt ${summary.totalFormatted}`,
        `Selected: ${summary.selectedCount} of ${summary.totalCount} ${enNoun} · Total ${summary.totalFormatted}`,
      );
    } else {
      summaryBar.textContent = t(
        `Valgt: ${summary.selectedCount} av ${summary.totalCount} ${nbNoun}`,
        `Selected: ${summary.selectedCount} of ${summary.totalCount} ${enNoun}`,
      );
    }

    const unlocked = mayIssue && safetyCheck.checked && summary.selectedCount >= 1;
    const showIssueOnly = !isTest && summary.selectedEhfCount >= 1;
    show(issueOnlyBtn, showIssueOnly);
    issueOnlyBtn.disabled = !unlocked;
    confirmBtn.disabled = !unlocked;
    confirmBtn.textContent =
      summary.selectedCount >= 1
        ? t(
            `Bekreft og utsted (${summary.selectedCount})`,
            `Confirm and issue (${summary.selectedCount})`,
          )
        : t('Bekreft og utsted', 'Confirm and issue');
  }

  for (const item of items) {
    const li = document.createElement('li');
    li.className = 'batch-issue-item';
    li.dataset.ready = String(item.ready);
    li.dataset.draftId = String(item.draftId);

    const checkWrap = document.createElement('label');
    checkWrap.className = 'batch-issue-item__check-wrap';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.className = 'batch-issue-item__check';
    checkbox.dataset.role = 'batch-issue-row-check';
    checkbox.dataset.draftId = String(item.draftId);
    checkbox.checked = mayIssue && item.ready;
    checkbox.disabled = !mayIssue || !item.ready;
    checkbox.setAttribute(
      'aria-label',
      t(
        `Velg faktura til ${item.buyerName} (${formatMoney(item.grossTotal, item.currencyCode)})`,
        `Select invoice to ${item.buyerName} (${formatMoney(item.grossTotal, item.currencyCode)})`,
      ),
    );
    checkbox.addEventListener('change', () => {
      if (!mayIssue || !item.ready) return;
      if (checkbox.checked) selectedIds.add(item.draftId);
      else selectedIds.delete(item.draftId);
      syncState();
    });
    checkWrap.append(checkbox);

    const info = document.createElement('div');
    info.className = 'batch-issue-item__info';

    const topRow = document.createElement('div');
    topRow.className = 'batch-issue-item__top';
    const buyerEl = document.createElement('span');
    buyerEl.className = 'batch-issue-item__buyer';
    buyerEl.textContent = item.buyerName;
    buyerEl.setAttribute('data-no-translate', '');

    const amountEl = document.createElement('span');
    amountEl.className = 'batch-issue-item__amount';
    amountEl.textContent = formatMoney(item.grossTotal, item.currencyCode);
    topRow.append(buyerEl, amountEl);

    const metaParts: string[] = [];
    if (item.buyerOrgnr) {
      metaParts.push(
        t(`Org.nr. ${orgnummer(item.buyerOrgnr)}`, `Org. no. ${orgnummer(item.buyerOrgnr)}`),
      );
    }
    if (item.dueDate) {
      metaParts.push(t(`Forfall ${isoDate(item.dueDate)}`, `Due ${isoDate(item.dueDate)}`));
    }

    const deliveryRow = document.createElement('div');
    deliveryRow.className = 'batch-issue-item__delivery-row';
    const tagInfo = deliveryTagInfo(item, isTest);
    const deliveryEl = document.createElement('span');
    deliveryEl.className = 'batch-issue-item__delivery';
    deliveryEl.dataset.kind = tagInfo.kind;
    deliveryEl.textContent = tagInfo.text;

    const inspectLink = document.createElement('a');
    inspectLink.className = 'batch-issue-item__link';
    inspectLink.href = item.alreadyIssued
      ? `/faktura/#faktura-${item.draftId}`
      : `/faktura/#utkast-${item.draftId}`;
    inspectLink.textContent =
      item.ready || item.alreadyIssued ? t('Åpne', 'Open') : t('Rett i Faktura', 'Fix in Invoices');
    deliveryRow.append(deliveryEl, inspectLink);

    info.append(topRow);
    if (metaParts.length > 0) {
      const metaEl = document.createElement('div');
      metaEl.className = 'batch-issue-item__meta';
      metaEl.textContent = metaParts.join(' · ');
      info.append(metaEl);
    }
    info.append(deliveryRow);

    if (item.blockingReasons.length > 0) {
      const reasonEl = document.createElement('p');
      reasonEl.className = 'batch-issue-item__reason';
      reasonEl.textContent = item.blockingReasons.join(' ');
      info.append(reasonEl);
    }

    li.append(checkWrap, info);
    list.append(li);
  }

  safetyCheck.addEventListener('change', syncState);

  const selectedTargets = (): BatchIssuePreparedItem[] =>
    items.filter((i) => i.ready && selectedIds.has(i.draftId));

  confirmBtn.addEventListener('click', () => {
    const targets = selectedTargets();
    if (!mayIssue || !safetyCheck.checked || targets.length === 0) return;
    options.onConfirm?.(targets, !isTest);
  });

  issueOnlyBtn.addEventListener('click', () => {
    const targets = selectedTargets();
    if (!mayIssue || !safetyCheck.checked || targets.length === 0) return;
    options.onConfirm?.(targets, false);
  });

  body.append(list, summaryBar, legal, safetyLabel);
  wrap.append(body, footer);
  syncState();
  return wrap;
}

let activeBatchDialogEl: HTMLDialogElement | null = null;
let batchIssueInFlight = false;
let batchDialogTicket = 0;

/**
 * Open the native `<dialog>` for Stage 2 Batch Invoice Issue & Send.
 * Always requires live compliance check + explicit user safety confirmation.
 */
export function openBatchInvoiceIssueDialog(
  options: BatchInvoiceIssueDialogOptions,
): HTMLDialogElement {
  if (batchIssueInFlight && activeBatchDialogEl !== null && activeBatchDialogEl.isConnected) {
    return activeBatchDialogEl;
  }
  if (activeBatchDialogEl !== null && activeBatchDialogEl.isConnected) {
    closeModalSafe(activeBatchDialogEl);
    safeRemove(activeBatchDialogEl);
  }

  const { company, drafts } = options;
  const isTest = isTestCompany(company);
  const ticket = ++batchDialogTicket;
  let closed = false;

  const dialog = document.createElement('dialog');
  dialog.className = 'batch-issue-dialog';
  dialog.setAttribute('aria-labelledby', 'batch-issue-dialog-title');

  const head = document.createElement('header');
  head.className = 'batch-issue-dialog__head';
  const titleEl = document.createElement('h2');
  titleEl.className = 'batch-issue-dialog__title';
  titleEl.id = 'batch-issue-dialog-title';
  titleEl.textContent = isTest
    ? t('Kontroller og utsted testfakturaer', 'Review and issue test invoices')
    : t('Kontroller før utstedelse og sending', 'Review before issuing and sending');

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'batch-issue-dialog__close';
  const closeLabel = t('Lukk', 'Close');
  closeBtn.setAttribute('aria-label', closeLabel);
  closeBtn.title = closeLabel;
  closeBtn.append(makeCloseSvg());
  closeBtn.addEventListener('click', () => {
    if (!batchIssueInFlight) closeModalSafe(dialog);
  });
  head.append(titleEl, closeBtn);

  const stageHost = document.createElement('div');
  stageHost.className = 'batch-issue-dialog__stage';

  dialog.append(head, stageHost);

  dialog.addEventListener('cancel', (event) => {
    if (batchIssueInFlight) event.preventDefault();
  });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog && !batchIssueInFlight) closeModalSafe(dialog);
  });
  dialog.addEventListener('close', () => {
    closed = true;
    batchDialogTicket += 1;
    safeRemove(dialog);
    if (activeBatchDialogEl === dialog) activeBatchDialogEl = null;
  });

  async function executeBatch(
    allItems: readonly BatchIssuePreparedItem[],
    selected: readonly BatchIssuePreparedItem[],
    sendEhf: boolean,
  ): Promise<void> {
    if (
      batchIssueInFlight ||
      selected.length === 0 ||
      (!canInCompany(company, 'invoices:write') && !canInCompany(company, 'ledger:write'))
    ) {
      return;
    }
    const activeId = activeCompanyId();
    if (activeId !== null && activeId !== company.id) return;

    batchIssueInFlight = true;
    closeBtn.disabled = true;

    const progressBox = document.createElement('div');
    progressBox.className = 'batch-issue-progress';
    progressBox.dataset.role = 'batch-issue-progress';
    const progressText = document.createElement('p');
    progressText.className = 'batch-issue-progress__text';
    progressText.setAttribute('role', 'status');
    progressText.setAttribute('aria-live', 'polite');
    progressText.setAttribute('data-no-translate', '');
    const bar = document.createElement('div');
    bar.className = 'compact-batch__bar';
    bar.setAttribute('aria-hidden', 'true');
    const barFill = document.createElement('div');
    barFill.className = 'compact-batch__bar-fill';
    bar.append(barFill);
    progressBox.append(progressText, bar);
    stageHost.replaceChildren(progressBox);

    const results: BatchIssueItemResult[] = [];
    const total = selected.length;
    let abortedByCompanySwitch = false;

    try {
      for (let i = 0; i < total; i += 1) {
        const currentActiveId = activeCompanyId();
        if (currentActiveId !== null && currentActiveId !== company.id) {
          abortedByCompanySwitch = true;
          break;
        }
        const item = selected[i]!;
        progressText.textContent = t(
          `Utsteder ${i + 1} av ${total} (${item.buyerName}) …`,
          `Issuing ${i + 1} of ${total} (${item.buyerName}) …`,
        );
        if (barFill.style !== undefined) {
          barFill.style.width = `${Math.round((i / total) * 100)}%`;
        }

        try {
          const issued = await issueFaktura(company.id, item.draftId);
          let sending: EhfSending | null = issued.ehf_sending;
          let sentEhf = false;
          let sendError: string | null = null;

          if (sendEhf && item.delivery === 'ehf' && !isTest) {
            const activeBeforeSend = activeCompanyId();
            if (activeBeforeSend !== null && activeBeforeSend !== company.id) {
              results.push({
                draftId: item.draftId,
                ok: true,
                issued,
                delivery: item.delivery,
                sending,
                sentEhf: false,
                sendError: null,
                issueError: null,
              });
              abortedByCompanySwitch = true;
              break;
            }
            progressText.textContent = t(
              `Sender EHF ${i + 1} av ${total} (${item.buyerName}) …`,
              `Sending EHF ${i + 1} of ${total} (${item.buyerName}) …`,
            );
            try {
              sending = await sendFaktura(company.id, issued.id);
              sentEhf = sending.status !== 'failed';
              if (sending.status === 'failed') {
                sendError =
                  sending.failure_message || t('EHF-sendingen feilet.', 'EHF delivery failed.');
              }
            } catch (err: unknown) {
              if (err instanceof WrongCompanyError) {
                results.push({
                  draftId: item.draftId,
                  ok: true,
                  issued,
                  delivery: item.delivery,
                  sending,
                  sentEhf: false,
                  sendError: null,
                  issueError: null,
                });
                abortedByCompanySwitch = true;
                break;
              }
              sendError =
                err instanceof ApiError
                  ? err.message
                  : t('Fakturaen ble ikke sendt som EHF.', 'The invoice was not sent as EHF.');
            }
          }

          results.push({
            draftId: item.draftId,
            ok: true,
            issued: sending !== null ? { ...issued, ehf_sending: sending } : issued,
            delivery: item.delivery,
            sending,
            sentEhf,
            sendError,
            issueError: null,
          });
        } catch (err: unknown) {
          if (err instanceof WrongCompanyError) {
            abortedByCompanySwitch = true;
            break;
          }
          results.push({
            draftId: item.draftId,
            ok: false,
            issued: null,
            delivery: item.delivery,
            sending: null,
            sentEhf: false,
            sendError: null,
            issueError:
              err instanceof ApiError
                ? err.message
                : t('Utstedelsen feilet.', 'Issuing failed.'),
          });
        }
      }
      if (barFill.style !== undefined) {
        barFill.style.width = '100%';
      }
    } finally {
      batchIssueInFlight = false;
      closeBtn.disabled = false;
    }

    invalidateInlineInvoiceEnv(company.id);

    const postActiveId = activeCompanyId();
    if (abortedByCompanySwitch || (postActiveId !== null && postActiveId !== company.id)) {
      if (!closed) closeModalSafe(dialog);
      return;
    }

    options.onBatchIssued?.(results);

    if (closed) return;
    const okCount = results.filter((r) => r.ok).length;
    titleEl.textContent =
      results.length > 0 && okCount === results.length
        ? t('Fakturaene er utstedt', 'Invoices issued')
        : t('Resultat av utstedelse', 'Issuing summary');
    stageHost.replaceChildren(
      renderBatchIssueReceiptContent(company, allItems, results, () => closeModalSafe(dialog)),
    );
  }

  function mountConfirm(items: readonly BatchIssuePreparedItem[]): void {
    if (closed || ticket !== batchDialogTicket) return;
    const currentActiveId = activeCompanyId();
    if (currentActiveId !== null && currentActiveId !== company.id) {
      closeModalSafe(dialog);
      return;
    }
    const alreadyIssuedDocs = items
      .filter((item): item is BatchIssuePreparedItem & { draft: Faktura } => item.alreadyIssued && item.draft !== null)
      .map((item) => item.draft);
    if (alreadyIssuedDocs.length > 0) {
      options.onAlreadyIssued?.(alreadyIssuedDocs);
    }
    stageHost.replaceChildren(
      renderBatchIssueConfirmContent({
        company,
        items,
        onCancel: () => closeModalSafe(dialog),
        onConfirm: (selected, sendEhf) => {
          void executeBatch(items, selected, sendEhf);
        },
      }),
    );
  }

  function mountLoadError(err: unknown): void {
    if (closed || ticket !== batchDialogTicket) return;
    const errWrap = document.createElement('div');
    errWrap.className = 'batch-issue-content';
    errWrap.dataset.role = 'batch-issue-error';
    const body = document.createElement('div');
    body.className = 'batch-issue-dialog__body';
    const msg = document.createElement('p');
    msg.className = 'batch-issue-receipt__status';
    msg.dataset.tone = 'error';
    msg.setAttribute('role', 'alert');
    msg.textContent =
      err instanceof ApiError
        ? err.message
        : t(
            'Kunne ikke kontrollere fakturautkastene akkurat nå. Prøv igjen.',
            'Could not verify the invoice drafts right now. Please try again.',
          );
    body.append(msg);
    const footer = document.createElement('footer');
    footer.className = 'batch-issue-dialog__footer';
    const doneBtn = document.createElement('button');
    doneBtn.type = 'button';
    doneBtn.className = 'btn btn-primary';
    doneBtn.textContent = t('Lukk', 'Close');
    doneBtn.addEventListener('click', () => closeModalSafe(dialog));
    footer.append(doneBtn);
    errWrap.append(body, footer);
    stageHost.replaceChildren(errWrap);
  }

  if (document.body && typeof document.body.append === 'function') {
    document.body.append(dialog);
  }
  activeBatchDialogEl = dialog;
  showModalSafe(dialog);

  if (options.preloadedItems !== undefined) {
    mountConfirm(options.preloadedItems);
    return dialog;
  }

  const loadingBox = document.createElement('div');
  loadingBox.className = 'batch-issue-loading';
  loadingBox.dataset.role = 'batch-issue-loading';
  const loadingBar = document.createElement('div');
  loadingBar.className = 'batch-issue-loading__skeleton';
  const loadingText = document.createElement('p');
  loadingText.className = 'batch-issue-loading__text';
  loadingText.setAttribute('role', 'status');
  loadingText.setAttribute('aria-live', 'polite');
  loadingText.textContent = t(
    'Kontrollerer fakturautkast og EHF-mottakere …',
    'Checking invoice drafts and EHF recipients …',
  );
  loadingBox.append(loadingBar, loadingText);
  stageHost.replaceChildren(loadingBox);

  void prepareBatchInvoiceItems(company, drafts).then(mountConfirm, mountLoadError);
  return dialog;
}
