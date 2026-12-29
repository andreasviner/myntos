/**
 * Controller for the «OCR og camt.054» tab on `/betalinger/`:
 * - KID/OCR settings bar & modal editor
 * - Nets OCR Giro & ISO 20022 camt.054 file import
 * - Matched invoice review and 1-click settlement with fail-closed & double-click guards
 */

import type { Company } from '../api';
import {
  importOcrFile,
  listOcrImports,
  settleOcrImport,
  type OcrImportFile,
} from '../api_bank_payments';
import { createRequestSequence, refreshAfterWrite } from '../async_guards';
import { ocrFormatLabel } from '../bank_payments';
import { clearStatus, el, setStatus, show } from '../dom';
import { isoDate, kontonummer, kroner } from '../format';
import { t } from '../i18n';
import {
  openKidSettingsDialog,
  resolveInitialBankAccount,
  summarizeAccountKidSettings,
} from '../ocr_kid_settings';
import { buildTableHead, errorMessage, localizedOcrMatchBadge, makeBadge } from './labels';

export const OCR_PAGE_LIMIT = 50;

export interface OcrControllerDeps {
  getCompany: () => Company | null;
  setCompany: (company: Company) => void;
  mayWrite: () => boolean;
}

export interface OcrController {
  renderOcrKidSummary: () => void;
  setInitialOcrFiles: (files: OcrImportFile[]) => void;
  reloadOcr: () => Promise<void>;
}

export function createOcrController(deps: OcrControllerDeps): OcrController {
  const ocrPager = el<HTMLElement>('#ocr-pager');
  const ocrPagerInfo = el<HTMLElement>('#ocr-pager-info');
  const ocrMoreBtn = el<HTMLButtonElement>('#ocr-more-btn');

  let loadedOcrFiles: OcrImportFile[] = [];
  let ocrHasMore = false;
  let isUploadingOcr = false;
  const settlingFileIds = new Set<number>();

  function renderOcrKidSummary(): void {
    const company = deps.getCompany();
    const summaryEl = document.querySelector<HTMLElement>('#ocr-kid-summary');
    if (summaryEl === null || company === null) return;
    const primary = resolveInitialBankAccount(company);
    summaryEl.textContent = summarizeAccountKidSettings(primary);
  }

  el<HTMLButtonElement>('#ocr-kid-settings-open').addEventListener('click', () => {
    const company = deps.getCompany();
    if (company === null) return;
    const primary = resolveInitialBankAccount(company);
    openKidSettingsDialog({
      company,
      bankAccountId: primary?.id ?? null,
      onSaved: (saved) => {
        deps.setCompany(saved);
        renderOcrKidSummary();
      },
    });
  });

  el<HTMLFormElement>('#ocr-upload-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    if (company === null || !deps.mayWrite() || isUploadingOcr) return;
    const input = el<HTMLInputElement>('#ocr-file-input');
    const statusNode = el<HTMLElement>('#ocr-upload-status');
    const submitBtn = el<HTMLButtonElement>('#ocr-upload-submit');
    clearStatus(statusNode);

    const file = input.files?.[0];
    if (!file) {
      setStatus(
        statusNode,
        t(
          'Velg en Nets OCR Giro- eller camt.054-fil først.',
          'Select a Nets OCR Giro or camt.054 file first.',
        ),
      );
      return;
    }

    isUploadingOcr = true;
    submitBtn.disabled = true;
    submitBtn.textContent = t('Importerer …', 'Importing …');
    try {
      const imported = await importOcrFile(company.id, file);
      input.value = '';
      const msg = imported.already_imported
        ? t(
            'Denne filen er allerede importert tidligere (deduplisert med SHA-256).',
            'This file has already been imported previously (deduplicated with SHA-256).',
          )
        : t(
            `Importerte ${imported.total_count} betalinger (${imported.matched_count} treff på åpne fakturaer).`,
            imported.total_count === 1
              ? `Imported 1 payment (${imported.matched_count} matched to open invoices).`
              : `Imported ${imported.total_count} payments (${imported.matched_count} matched to open invoices).`,
          );
      await refreshAfterWrite(reloadOcr, statusNode, msg);
    } catch (error) {
      setStatus(
        statusNode,
        errorMessage(error, t('Fikk ikke importert filen.', 'Could not import the file.')),
      );
    } finally {
      isUploadingOcr = false;
      submitBtn.disabled = false;
      submitBtn.textContent = t('Importer fil', 'Import file');
    }
  });

  function renderOcrImports(files: OcrImportFile[]): void {
    const container = el<HTMLElement>('#ocr-list');
    container.replaceChildren();
    show(el<HTMLElement>('#ocr-empty'), files.length === 0);

    for (const file of files) {
      const card = document.createElement('article');
      card.className = 'item-card';

      const head = document.createElement('div');
      head.className = 'item-card-head';

      const titleWrap = document.createElement('div');
      const title = document.createElement('h3');
      title.className = 'item-card-title';
      title.textContent = `${file.filename} · ${ocrFormatLabel(file.file_format)}`;
      const meta = document.createElement('p');
      meta.className = 'muted item-meta';
      meta.textContent = t(
        `${file.total_count} linjer · ${file.matched_count} fakturatreff · ${file.settled_count} bokført · Sum ${kroner(file.total_amount)}`,
        `${file.total_count} ${file.total_count === 1 ? 'line' : 'lines'} · ${file.matched_count} ${file.matched_count === 1 ? 'invoice match' : 'invoice matches'} · ${file.settled_count} posted · Total ${kroner(file.total_amount)}`,
      );
      titleWrap.append(title, meta);

      const right = document.createElement('div');
      right.className = 'item-actions';
      const openMatches = file.items.filter((i) => i.match_status === 'treff').length;
      if (file.status === 'bokfort') {
        right.append(makeBadge(t('Fullført', 'Completed'), 'ok'));
      } else if (openMatches > 0 && deps.mayWrite()) {
        const settleBtn = document.createElement('button');
        settleBtn.type = 'button';
        settleBtn.className = 'btn btn-primary btn-small';
        settleBtn.textContent = t(
          `Bokfør alle treff (${openMatches})`,
          `Post all matches (${openMatches})`,
        );
        settleBtn.addEventListener('click', async () => {
          const company = deps.getCompany();
          if (company === null || !deps.mayWrite() || settlingFileIds.has(file.id)) return;
          const st = el<HTMLElement>('#ocr-list-status');
          clearStatus(st);
          settlingFileIds.add(file.id);
          settleBtn.disabled = true;
          settleBtn.textContent = t('Bokfører …', 'Posting …');
          try {
            const res = await settleOcrImport(company.id, file.id, {});
            settleBtn.textContent = t('Bokført', 'Posted');
            await refreshAfterWrite(
              reloadOcr,
              st,
              t(
                `Bokførte ${res.newly_settled_count} fakturainnbetalinger (${kroner(res.settled_total)}).`,
                res.newly_settled_count === 1
                  ? `Posted 1 invoice payment (${kroner(res.settled_total)}).`
                  : `Posted ${res.newly_settled_count} invoice payments (${kroner(res.settled_total)}).`,
              ),
            );
          } catch (error) {
            setStatus(
              st,
              errorMessage(
                error,
                t('Fikk ikke bokført innbetalingene.', 'Could not post the payments.'),
              ),
            );
            settleBtn.disabled = false;
            settleBtn.textContent = t(
              `Bokfør alle treff (${openMatches})`,
              `Post all matches (${openMatches})`,
            );
          } finally {
            settlingFileIds.delete(file.id);
          }
        });
        right.append(settleBtn);
      } else {
        right.append(makeBadge(t('Ingen åpne treff', 'No open matches'), 'neutral'));
      }

      head.append(titleWrap, right);
      card.append(head);

      const scroll = document.createElement('div');
      scroll.className = 'table-scroll';
      const table = document.createElement('table');
      table.className = 'data';
      table.append(
        buildTableHead([
          { label: t('Dato', 'Date') },
          { label: 'KID' },
          { label: t('Betaler', 'Payer') },
          { label: t('Beløp', 'Amount'), numeric: true },
          { label: t('Matchet faktura', 'Matched invoice') },
          { label: t('Status', 'Status') },
        ]),
      );
      const tbody = document.createElement('tbody');
      for (const item of file.items) {
        const tr = document.createElement('tr');
        const tdDate = document.createElement('td');
        tdDate.textContent = isoDate(item.payment_date);
        const tdKid = document.createElement('td');
        tdKid.className = 'mono';
        tdKid.textContent = item.kid ?? '–';
        const tdPayer = document.createElement('td');
        tdPayer.textContent =
          item.payer_name ?? (item.payer_account ? kontonummer(item.payer_account) : '–');
        const tdAmt = document.createElement('td');
        tdAmt.className = 'num';
        tdAmt.textContent = kroner(item.amount);
        const tdDoc = document.createElement('td');
        if (item.document_number) {
          const rest = item.invoice_outstanding
            ? t(
                ` (gjenstår ${kroner(item.invoice_outstanding)})`,
                ` (remaining ${kroner(item.invoice_outstanding)})`,
              )
            : '';
          tdDoc.textContent = t(
            `Faktura ${item.document_number} · ${item.buyer_name ?? ''}${rest}`,
            `Invoice ${item.document_number} · ${item.buyer_name ?? ''}${rest}`,
          );
        } else {
          tdDoc.textContent = '–';
        }
        const tdStatus = document.createElement('td');
        const badge = localizedOcrMatchBadge(item.match_status);
        tdStatus.append(makeBadge(badge.label, badge.tone));
        if (item.settled_voucher_no) {
          const v = document.createElement('div');
          v.className = 'muted small-note';
          v.textContent = t(
            `Bilag ${item.settled_voucher_no}`,
            `Voucher ${item.settled_voucher_no}`,
          );
          tdStatus.append(v);
        }
        tr.append(tdDate, tdKid, tdPayer, tdAmt, tdDoc, tdStatus);
        tbody.append(tr);
      }
      table.append(tbody);
      scroll.append(table);
      card.append(scroll);
      container.append(card);
    }

    ocrPagerInfo.textContent = t(
      `Viser ${files.length} importerte KID-filer`,
      files.length === 1
        ? 'Showing 1 imported KID file'
        : `Showing ${files.length} imported KID files`,
    );
    show(ocrPager, ocrHasMore && files.length > 0);
  }

  const ocrSeq = createRequestSequence();
  async function reloadOcr(): Promise<void> {
    const company = deps.getCompany();
    if (company === null) return;
    const ticket = ocrSeq.next();
    ocrMoreBtn.disabled = true;
    try {
      const files = await listOcrImports(company.id, OCR_PAGE_LIMIT, 0);
      if (!ocrSeq.isCurrent(ticket)) return;
      loadedOcrFiles = files;
      ocrHasMore = files.length >= OCR_PAGE_LIMIT;
      renderOcrImports(loadedOcrFiles);
    } finally {
      if (ocrSeq.isCurrent(ticket)) {
        ocrMoreBtn.disabled = false;
        ocrMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  }

  ocrMoreBtn.addEventListener('click', async () => {
    const company = deps.getCompany();
    if (company === null || ocrMoreBtn.disabled) return;
    const ticket = ocrSeq.next();
    const st = el<HTMLElement>('#ocr-list-status');
    clearStatus(st);
    ocrMoreBtn.disabled = true;
    ocrMoreBtn.textContent = t('Laster flere …', 'Loading more …');
    try {
      const more = await listOcrImports(company.id, OCR_PAGE_LIMIT, loadedOcrFiles.length);
      if (!ocrSeq.isCurrent(ticket)) return;
      const seen = new Set(loadedOcrFiles.map((f) => f.id));
      for (const f of more) {
        if (!seen.has(f.id)) {
          loadedOcrFiles.push(f);
          seen.add(f.id);
        }
      }
      ocrHasMore = more.length >= OCR_PAGE_LIMIT;
      renderOcrImports(loadedOcrFiles);
    } catch (error) {
      if (!ocrSeq.isCurrent(ticket)) return;
      setStatus(
        st,
        errorMessage(
          error,
          t('Fikk ikke hentet flere KID-filer.', 'Could not load more KID files.'),
        ),
      );
    } finally {
      if (ocrSeq.isCurrent(ticket)) {
        ocrMoreBtn.disabled = false;
        ocrMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  });

  function setInitialOcrFiles(files: OcrImportFile[]): void {
    loadedOcrFiles = files;
    ocrHasMore = files.length >= OCR_PAGE_LIMIT;
    renderOcrImports(loadedOcrFiles);
  }

  return {
    renderOcrKidSummary,
    setInitialOcrFiles,
    reloadOcr,
  };
}
