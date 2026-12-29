/**
 * Payment batch list renderer, approval / pain.001 export / pain.002 upload
 * handlers, and pagination controller for `/betalinger/`.
 */

import type { Company } from '../api';
import {
  approvePaymentBatch,
  downloadPain001Xml,
  exportPain001Xml,
  listPaymentBatches,
  uploadPain002Report,
  type PaymentBatch,
} from '../api_bank_payments';
import { createRequestSequence, refreshAfterWrite } from '../async_guards';
import {
  canExportPain001,
  canUploadPain002,
  evaluateBatchApproval,
} from '../bank_payments';
import { clearStatus, el, setStatus, show, triggerBlobDownload } from '../dom';
import {
  formatCurrencyAmount as formatBatchAmount,
  isoDate,
  kontonummer,
} from '../format';
import { t } from '../i18n';
import {
  buildTableHead,
  errorMessage,
  localizedApprovalReason,
  localizedBatchItemStatusBadge,
  localizedBatchKindLabel,
  localizedBatchStatusBadge,
  localizedItemKindLabel,
  makeBadge,
  safePain001Filename,
} from './labels';

export const BATCHES_PAGE_LIMIT = 50;

export interface BatchesListDeps {
  getCompany: () => Company | null;
  getCurrentUserId: () => number | null;
  mayWrite: () => boolean;
  mayManage: () => boolean;
}

export interface BatchesListController {
  setInitialBatches: (batches: PaymentBatch[]) => void;
  reloadBatches: () => Promise<void>;
}

export function createBatchesListController(deps: BatchesListDeps): BatchesListController {
  const batchesPager = el<HTMLElement>('#batches-pager');
  const batchesPagerInfo = el<HTMLElement>('#batches-pager-info');
  const batchesMoreBtn = el<HTMLButtonElement>('#batches-more-btn');

  let loadedBatches: PaymentBatch[] = [];
  let batchesHasMore = false;
  const approvingBatchIds = new Set<number>();
  const exportingBatchIds = new Set<number>();
  const uploadingPain002Ids = new Set<number>();

  function renderBatches(batches: PaymentBatch[]): void {
    const container = el<HTMLElement>('#batches-list');
    container.replaceChildren();
    show(el<HTMLElement>('#batches-empty'), batches.length === 0);

    for (const batch of batches) {
      const card = document.createElement('article');
      card.className = 'item-card';

      const head = document.createElement('div');
      head.className = 'item-card-head';

      const titleWrap = document.createElement('div');
      const title = document.createElement('h3');
      title.className = 'item-card-title';
      title.textContent = `${batch.batch_reference} · ${localizedBatchKindLabel(batch.batch_kind)}`;
      const meta = document.createElement('p');
      meta.className = 'muted item-meta';
      meta.textContent = t(
        `Fra konto ${kontonummer(batch.source_account)} · Forfall ${isoDate(batch.execution_date)} · ${batch.item_count} linjer · Sum ${formatBatchAmount(batch.total_amount, batch.currency)}`,
        `From account ${kontonummer(batch.source_account)} · Execution ${isoDate(batch.execution_date)} · ${batch.item_count} ${batch.item_count === 1 ? 'line' : 'lines'} · Total ${formatBatchAmount(batch.total_amount, batch.currency)}`,
      );
      titleWrap.append(title, meta);

      const badge = localizedBatchStatusBadge(batch.status);
      const right = document.createElement('div');
      right.className = 'item-actions';
      right.append(makeBadge(badge.label, badge.tone));

      const approval = evaluateBatchApproval(batch, deps.getCurrentUserId(), deps.mayManage());
      if (batch.status === 'utkast') {
        if (approval.allowed) {
          const approveBtn = document.createElement('button');
          approveBtn.type = 'button';
          approveBtn.className = 'btn btn-primary btn-small';
          approveBtn.textContent = t('Godkjenn bunt', 'Approve batch');
          approveBtn.addEventListener('click', async () => {
            const company = deps.getCompany();
            if (company === null || !deps.mayManage() || approvingBatchIds.has(batch.id)) return;
            const st = el<HTMLElement>('#batches-status');
            clearStatus(st);
            approvingBatchIds.add(batch.id);
            approveBtn.disabled = true;
            approveBtn.textContent = t('Godkjenner …', 'Approving …');
            try {
              await approvePaymentBatch(company.id, batch.id);
              approveBtn.textContent = t('Godkjent', 'Approved');
              await refreshAfterWrite(
                reloadBatches,
                st,
                t(
                  `Betalingsbunt ${batch.batch_reference} er godkjent.`,
                  `Payment batch ${batch.batch_reference} has been approved.`,
                ),
              );
            } catch (error) {
              setStatus(
                st,
                errorMessage(
                  error,
                  t('Fikk ikke godkjent betalingsbunten.', 'Could not approve the payment batch.'),
                ),
              );
              approveBtn.disabled = false;
              approveBtn.textContent = t('Godkjenn bunt', 'Approve batch');
            } finally {
              approvingBatchIds.delete(batch.id);
            }
          });
          right.append(approveBtn);
        } else if (approval.reason) {
          const hint = document.createElement('span');
          hint.className = 'muted small-note';
          hint.textContent = localizedApprovalReason(approval.reason);
          right.append(hint);
        }
      }

      if (canExportPain001(batch) && (batch.status !== 'godkjent' || deps.mayWrite())) {
        const dlBtn = document.createElement('button');
        dlBtn.type = 'button';
        dlBtn.className = 'btn btn-primary btn-small';
        dlBtn.textContent = t('Last ned pain.001.xml', 'Download pain.001.xml');
        dlBtn.addEventListener('click', async () => {
          const company = deps.getCompany();
          if (company === null || exportingBatchIds.has(batch.id)) return;
          const isInitialExport = batch.status === 'godkjent';
          if (isInitialExport && !deps.mayWrite()) return;
          const st = el<HTMLElement>('#batches-status');
          clearStatus(st);
          exportingBatchIds.add(batch.id);
          dlBtn.disabled = true;
          dlBtn.textContent = t('Genererer XML …', 'Generating XML …');
          try {
            const blob = isInitialExport
              ? await exportPain001Xml(company.id, batch.id)
              : await downloadPain001Xml(company.id, batch.id);
            if (isInitialExport) {
              // Mark locally right away so a failed list reload cannot re-POST the initial export.
              batch.status = 'eksportert';
            }
            triggerBlobDownload(blob, safePain001Filename(batch.batch_reference));
            await refreshAfterWrite(
              reloadBatches,
              st,
              t(
                `pain.001-fil for ${batch.batch_reference} lastet ned.`,
                `pain.001 file for ${batch.batch_reference} downloaded.`,
              ),
            );
          } catch (error) {
            setStatus(
              st,
              errorMessage(
                error,
                t('Fikk ikke lastet ned pain.001-filen.', 'Could not download the pain.001 file.'),
              ),
            );
          } finally {
            exportingBatchIds.delete(batch.id);
            dlBtn.disabled = false;
            dlBtn.textContent = t('Last ned pain.001.xml', 'Download pain.001.xml');
          }
        });
        right.append(dlBtn);
      }

      if (canUploadPain002(batch) && deps.mayWrite()) {
        const p002Input = document.createElement('input');
        p002Input.type = 'file';
        p002Input.accept = '.xml,application/xml,text/xml';
        p002Input.hidden = true;
        const p002Btn = document.createElement('button');
        p002Btn.type = 'button';
        p002Btn.className = 'btn btn-ghost btn-small';
        p002Btn.textContent = t('Last opp pain.002-status', 'Upload pain.002 status');
        p002Btn.addEventListener('click', () => p002Input.click());
        p002Input.addEventListener('change', async () => {
          const company = deps.getCompany();
          if (
            company === null ||
            !deps.mayWrite() ||
            !p002Input.files?.[0] ||
            uploadingPain002Ids.has(batch.id)
          ) {
            return;
          }
          const st = el<HTMLElement>('#batches-status');
          clearStatus(st);
          uploadingPain002Ids.add(batch.id);
          p002Btn.disabled = true;
          p002Btn.textContent = t('Leser pain.002 …', 'Reading pain.002 …');
          try {
            await uploadPain002Report(company.id, batch.id, p002Input.files[0]);
            await refreshAfterWrite(
              reloadBatches,
              st,
              t(
                `Bankstatus (pain.002) oppdatert for ${batch.batch_reference}.`,
                `Bank status (pain.002) updated for ${batch.batch_reference}.`,
              ),
            );
          } catch (error) {
            setStatus(
              st,
              errorMessage(
                error,
                t('Fikk ikke lest pain.002-filen.', 'Could not read the pain.002 file.'),
              ),
            );
          } finally {
            uploadingPain002Ids.delete(batch.id);
            p002Input.value = '';
            p002Btn.disabled = false;
            p002Btn.textContent = t('Last opp pain.002-status', 'Upload pain.002 status');
          }
        });
        right.append(p002Input, p002Btn);
      }

      head.append(titleWrap, right);
      card.append(head);

      if (batch.pain002_reason) {
        const reason = document.createElement('p');
        reason.className = 'muted small-note';
        reason.textContent = t(
          `Bankmelding (${batch.pain002_status ?? ''}): ${batch.pain002_reason}`,
          `Bank message (${batch.pain002_status ?? ''}): ${batch.pain002_reason}`,
        );
        card.append(reason);
      }

      const details = document.createElement('details');
      details.className = 'inner-details';
      const summary = document.createElement('summary');
      summary.textContent = t(
        `Vis ${batch.items.length} betalingslinjer`,
        batch.items.length === 1
          ? 'Show 1 payment line'
          : `Show ${batch.items.length} payment lines`,
      );
      details.append(summary);

      const scroll = document.createElement('div');
      scroll.className = 'table-scroll';
      const table = document.createElement('table');
      table.className = 'data';
      table.append(
        buildTableHead([
          { label: t('Type', 'Type') },
          { label: t('Mottaker', 'Recipient') },
          { label: t('Konto / IBAN', 'Account / IBAN') },
          { label: t('BIC / Land', 'BIC / Country') },
          { label: t('KID / Melding', 'KID / Message') },
          { label: t('Beløp', 'Amount'), numeric: true },
          { label: t('Status', 'Status') },
        ]),
      );
      const tbody = document.createElement('tbody');
      for (const item of batch.items) {
        const tr = document.createElement('tr');
        const tdKind = document.createElement('td');
        tdKind.textContent = localizedItemKindLabel(item.item_kind);
        const tdName = document.createElement('td');
        tdName.textContent = item.creditor_name;
        const tdAcct = document.createElement('td');
        tdAcct.className = 'mono';
        tdAcct.textContent = kontonummer(item.creditor_account);
        const tdBicCountry = document.createElement('td');
        tdBicCountry.className = 'mono';
        const bicCountryParts = [
          item.creditor_bic,
          item.creditor_country && item.creditor_country !== 'NO' ? item.creditor_country : null,
        ].filter(Boolean);
        tdBicCountry.textContent = bicCountryParts.length > 0 ? bicCountryParts.join(' · ') : '–';
        const tdRef = document.createElement('td');
        tdRef.textContent = item.kid ? `KID ${item.kid}` : (item.remittance_info ?? '–');
        const tdAmt = document.createElement('td');
        tdAmt.className = 'num';
        tdAmt.textContent = formatBatchAmount(item.amount, item.currency);
        const tdSt = document.createElement('td');
        const ib = localizedBatchItemStatusBadge(item.status);
        tdSt.append(makeBadge(ib.label, ib.tone));
        if (item.bank_status_reason) {
          const r = document.createElement('div');
          r.className = 'muted small-note';
          r.textContent = item.bank_status_reason;
          tdSt.append(r);
        }
        tr.append(tdKind, tdName, tdAcct, tdBicCountry, tdRef, tdAmt, tdSt);
        tbody.append(tr);
      }
      table.append(tbody);
      scroll.append(table);
      details.append(scroll);
      card.append(details);
      container.append(card);
    }

    batchesPagerInfo.textContent = t(
      `Viser ${batches.length} betalingsbunter`,
      batches.length === 1 ? 'Showing 1 payment batch' : `Showing ${batches.length} payment batches`,
    );
    show(batchesPager, batchesHasMore && batches.length > 0);
  }

  const batchesSeq = createRequestSequence();
  async function reloadBatches(): Promise<void> {
    const company = deps.getCompany();
    if (company === null) return;
    const ticket = batchesSeq.next();
    batchesMoreBtn.disabled = true;
    try {
      const batches = await listPaymentBatches(company.id, undefined, {
        limit: BATCHES_PAGE_LIMIT,
        offset: 0,
      });
      if (!batchesSeq.isCurrent(ticket)) return;
      loadedBatches = batches;
      batchesHasMore = batches.length >= BATCHES_PAGE_LIMIT;
      renderBatches(loadedBatches);
    } finally {
      if (batchesSeq.isCurrent(ticket)) {
        batchesMoreBtn.disabled = false;
        batchesMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  }

  batchesMoreBtn.addEventListener('click', async () => {
    const company = deps.getCompany();
    if (company === null || batchesMoreBtn.disabled) return;
    const ticket = batchesSeq.next();
    const st = el<HTMLElement>('#batches-status');
    clearStatus(st);
    batchesMoreBtn.disabled = true;
    batchesMoreBtn.textContent = t('Laster flere …', 'Loading more …');
    try {
      const more = await listPaymentBatches(company.id, undefined, {
        limit: BATCHES_PAGE_LIMIT,
        offset: loadedBatches.length,
      });
      if (!batchesSeq.isCurrent(ticket)) return;
      const seen = new Set(loadedBatches.map((b) => b.id));
      for (const b of more) {
        if (!seen.has(b.id)) {
          loadedBatches.push(b);
          seen.add(b.id);
        }
      }
      batchesHasMore = more.length >= BATCHES_PAGE_LIMIT;
      renderBatches(loadedBatches);
    } catch (error) {
      if (!batchesSeq.isCurrent(ticket)) return;
      setStatus(
        st,
        errorMessage(
          error,
          t('Fikk ikke hentet flere betalingsbunter.', 'Could not load more payment batches.'),
        ),
      );
    } finally {
      if (batchesSeq.isCurrent(ticket)) {
        batchesMoreBtn.disabled = false;
        batchesMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  });

  function setInitialBatches(batches: PaymentBatch[]): void {
    loadedBatches = batches;
    batchesHasMore = batches.length >= BATCHES_PAGE_LIMIT;
    renderBatches(loadedBatches);
  }

  return { setInitialBatches, reloadBatches };
}
