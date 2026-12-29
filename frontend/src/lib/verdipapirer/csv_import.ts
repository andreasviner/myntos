/**
 * Brokerage trade-history CSV preview & atomic VERD import controller for `/verdipapirer/`.
 */

import {
  ApiError,
  importBrokerCsv,
  previewBrokerCsv,
  type BrokerCsvImportRowPayload,
  type BrokerCsvPreview,
  type BrokerCsvPreviewRow,
  type BrokerCsvRowStatus,
} from '../api';
import { createRequestSequence, refreshAfterWrite } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { fileSize, formatDecimalDisplay, isoDate, kroner } from '../format';
import { t } from '../i18n';
import {
  isFritaksmetodenIneligibleType,
  parseApiDecimalToMicros,
  parseApiDecimalToOre,
  resolveCsvRowFritaksmetoden,
} from '../verdipapirer';
import { cell, markNoTranslate, populatePaymentAccountSelect, type VerdipapirContext } from './state';

function isImportableKind(
  kind: BrokerCsvPreviewRow['event_kind'],
): kind is 'kjop' | 'salg' | 'utbytte' {
  return kind === 'kjop' || kind === 'salg' || kind === 'utbytte';
}

function eventKindLabel(kind: BrokerCsvPreviewRow['event_kind']): string {
  switch (kind) {
    case 'kjop':
      return t('Kjøp', 'Buy');
    case 'salg':
      return t('Salg', 'Sell');
    case 'utbytte':
      return t('Utbytte', 'Dividend');
    case 'cash_transfer':
    case 'overforing':
      return t('Overføring', 'Transfer');
    default:
      return t('Annet', 'Other');
  }
}

function statusBadgeLabel(status: BrokerCsvRowStatus): string {
  switch (status) {
    case 'ready':
      return t('klar', 'ready');
    case 'duplicate':
      return t('duplikat', 'duplicate');
    case 'skipped':
      return t('hoppet over', 'skipped');
    case 'needs_review':
      return t('trenger kontroll', 'needs review');
  }
}

export function bindBrokerCsvImport(ctx: VerdipapirContext): { syncVisibility: () => void } {
  const details = el<HTMLDetailsElement>('#csv-import-details');
  const fileInput = el<HTMLInputElement>('#verd-csv-file');
  const fileNameEl = el<HTMLSpanElement>('#verd-csv-filename');
  const previewBtn = el<HTMLButtonElement>('#verd-csv-preview-btn');
  const statusEl = el<HTMLParagraphElement>('#verd-csv-status');
  const previewPanel = el<HTMLDivElement>('#verd-csv-preview-panel');
  const brokerTitle = el<HTMLElement>('#verd-csv-broker-title');
  const summaryEl = el<HTMLParagraphElement>('#verd-csv-summary');
  const countsEl = el<HTMLDivElement>('#verd-csv-counts');
  const warningsList = el<HTMLUListElement>('#verd-csv-warnings');
  const newSecBox = el<HTMLDivElement>('#verd-csv-new-sec-box');
  const newSecList = el<HTMLUListElement>('#verd-csv-new-sec-list');
  const createMissingCb = el<HTMLInputElement>('#verd-csv-create-missing');
  const cashAccountSel = el<HTMLSelectElement>('#verd-csv-cash-account');
  const costMethodSel = el<HTMLSelectElement>('#verd-csv-cost-method');
  const tbody = el<HTMLTableSectionElement>('#verd-csv-rows-tbody');
  const importBtn = el<HTMLButtonElement>('#verd-csv-import-btn');

  let currentFile: File | null = null;
  let currentPreview: BrokerCsvPreview | null = null;
  let includedIndices = new Set<number>();
  let newSecurityFritakOptIn = new Set<string>();
  let importInFlight = false;
  const previewSeq = createRequestSequence();

  function syncVisibility(): void {
    show(details, ctx.mayWrite());
    if (ctx.overview !== null && currentPreview === null) {
      populatePaymentAccountSelect(cashAccountSel, ctx.overview.broker_accounts, {
        preferNonDomestic: true,
      });
    }
  }

  function updateImportButtonState(): void {
    if (!currentPreview || importInFlight || !ctx.mayWrite()) {
      importBtn.disabled = true;
      return;
    }
    const selectedRows = currentPreview.rows.filter(
      (r) =>
        includedIndices.has(r.row_index) &&
        isImportableKind(r.event_kind) &&
        r.event_date !== null,
    );
    const needsNewSecurity = selectedRows.some(
      (r) => r.matched_security_id === null && r.will_create_security,
    );
    importBtn.disabled =
      selectedRows.length === 0 || (needsNewSecurity && !createMissingCb.checked);
  }

  function renderPreview(preview: BrokerCsvPreview): void {
    currentPreview = preview;
    includedIndices = new Set<number>();
    newSecurityFritakOptIn = new Set<string>();
    createMissingCb.checked = false;

    brokerTitle.textContent = t(
      `Forhåndsvisning (${preview.broker_label})`,
      `Preview (${preview.broker_label})`,
    );
    summaryEl.textContent = t(
      `${preview.filename} · ${preview.total_raw_rows} linjer i filen (${preview.encoding})`,
      `${preview.filename} · ${preview.total_raw_rows} raw rows (${preview.encoding})`,
    );

    countsEl.replaceChildren();
    const badges: Array<[string, BrokerCsvRowStatus]> = [
      [t(`${preview.ready_count} klar`, `${preview.ready_count} ready`), 'ready'],
      [
        t(`${preview.needs_review_count} trenger kontroll`, `${preview.needs_review_count} needs review`),
        'needs_review',
      ],
      [t(`${preview.duplicate_count} duplikat`, `${preview.duplicate_count} duplicate`), 'duplicate'],
      [t(`${preview.skipped_count} hoppet over`, `${preview.skipped_count} skipped`), 'skipped'],
    ];
    for (const [label, tone] of badges) {
      const span = document.createElement('span');
      span.className = 'verd-csv-pill';
      span.dataset.status = tone;
      span.textContent = label;
      countsEl.append(span);
    }

    warningsList.replaceChildren();
    for (const w of preview.warnings) {
      const li = document.createElement('li');
      li.textContent = w;
      warningsList.append(li);
    }
    show(warningsList, preview.warnings.length > 0);

    newSecList.replaceChildren();
    for (const sec of preview.new_securities) {
      const li = document.createElement('li');
      const strong = document.createElement('strong');
      strong.textContent = sec.name;
      markNoTranslate(strong);
      const meta = document.createElement('span');
      meta.className = 'muted';
      const isinPart = sec.isin ? ` · ISIN ${sec.isin}` : '';
      meta.textContent = `${isinPart} · ${sec.country_code} · ${sec.suggested_account_code} (${sec.row_count})`;
      li.append(strong, meta);

      // Rule 12 safe default: every new security starts with fritaksmetoden = false;
      // users explicitly opt in per security after checking sktl. § 2-38 eligibility.
      if (!isFritaksmetodenIneligibleType(sec.suggested_security_type)) {
        const optInLabel = document.createElement('label');
        optInLabel.className = 'verd-csv-check';
        const optInCb = document.createElement('input');
        optInCb.type = 'checkbox';
        optInCb.checked = false;
        optInCb.addEventListener('change', () => {
          if (optInCb.checked) newSecurityFritakOptIn.add(sec.key);
          else newSecurityFritakOptIn.delete(sec.key);
        });
        const optInText = document.createElement('span');
        optInText.textContent = t(
          'Omfattet av fritaksmetoden (skatteloven § 2-38, standard nei)',
          'Covered by the exemption method (Tax Act § 2-38, default no)',
        );
        optInLabel.append(optInCb, optInText);
        li.append(optInLabel);
      }

      if (sec.warning) {
        const warn = document.createElement('div');
        warn.className = 'verd-csv-row-note';
        warn.textContent = sec.warning;
        li.append(warn);
      }
      newSecList.append(li);
    }
    show(newSecBox, preview.new_securities.length > 0);

    if (ctx.overview !== null) {
      populatePaymentAccountSelect(cashAccountSel, ctx.overview.broker_accounts, {
        preferred: preview.default_cash_account_code,
        preferNonDomestic: true,
      });
    }

    tbody.replaceChildren();
    for (const row of preview.rows) {
      const selectable =
        isImportableKind(row.event_kind) &&
        row.event_date !== null &&
        row.status !== 'skipped' &&
        row.status !== 'duplicate';
      // Rule 12 safe default: only pre-check clean 'ready' rows; leave 'needs_review' unchecked until verified.
      if (selectable && row.status === 'ready') {
        includedIndices.add(row.row_index);
      }

      const tr = document.createElement('tr');
      if (!selectable) tr.className = 'verd-csv-row-muted';

      const cbTd = document.createElement('td');
      cbTd.className = 'verd-csv-check-col';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = includedIndices.has(row.row_index);
      cb.disabled = !selectable;
      cb.setAttribute(
        'aria-label',
        t(`Ta med rad ${row.row_index}`, `Include row ${row.row_index}`),
      );
      cb.addEventListener('change', () => {
        if (cb.checked) includedIndices.add(row.row_index);
        else includedIndices.delete(row.row_index);
        updateImportButtonState();
      });
      cbTd.append(cb);

      const secTd = document.createElement('td');
      const secTitle = document.createElement('div');
      secTitle.textContent = row.matched_security_name ?? row.security_name;
      markNoTranslate(secTitle);
      secTd.append(secTitle);
      if (row.isin || row.will_create_security) {
        const sub = document.createElement('div');
        sub.className = 'verd-csv-row-note';
        const parts: string[] = [];
        if (row.isin) parts.push(row.isin);
        if (row.will_create_security) parts.push(t('nytt verdipapir', 'new security'));
        if (row.combined_withholding_tax) {
          parts.push(t('slått sammen med kildeskatt', 'combined with withholding tax'));
        }
        sub.textContent = parts.join(' · ');
        secTd.append(sub);
      }
      const notes = [row.skip_reason, ...row.warnings].filter((s): s is string => Boolean(s));
      if (notes.length > 0) {
        const warnDiv = document.createElement('div');
        warnDiv.className = 'verd-csv-row-note';
        warnDiv.textContent = notes.join(' · ');
        secTd.append(warnDiv);
      }

      const feeParts: string[] = [];
      if ((parseApiDecimalToOre(row.fee_amount) ?? 0n) > 0n) feeParts.push(kroner(row.fee_amount));
      if ((parseApiDecimalToOre(row.withholding_tax) ?? 0n) > 0n) {
        feeParts.push(
          t(`kildeskatt ${kroner(row.withholding_tax)}`, `withholding ${kroner(row.withholding_tax)}`),
        );
      }

      const statusTd = document.createElement('td');
      const pill = document.createElement('span');
      pill.className = 'verd-csv-pill';
      pill.dataset.status = row.status;
      pill.textContent = statusBadgeLabel(row.status);
      statusTd.append(pill);

      const qtyPositive = (parseApiDecimalToMicros(row.quantity) ?? 0n) > 0n;
      const grossPositive = (parseApiDecimalToOre(row.gross_amount) ?? 0n) > 0n;

      tr.append(
        cbTd,
        cell(row.event_date ? isoDate(row.event_date) : '–', 'num'),
        cell(eventKindLabel(row.event_kind)),
        secTd,
        cell(qtyPositive ? formatDecimalDisplay(row.quantity) : '–', 'num'),
        cell(grossPositive ? kroner(row.gross_amount) : '–', 'num'),
        cell(feeParts.length > 0 ? feeParts.join(' / ') : '–', 'num'),
        statusTd,
      );
      tbody.append(tr);
    }

    show(previewPanel, true);
    updateImportButtonState();
  }

  async function runPreview(): Promise<void> {
    if (!ctx.mayWrite() || importInFlight || !currentFile) return;
    const ticket = previewSeq.next();
    setStatus(statusEl, t('Forhåndsviser megler-CSV …', 'Previewing broker CSV …'));
    previewBtn.disabled = true;
    importBtn.disabled = true;
    try {
      const preview = await previewBrokerCsv(ctx.company.id, currentFile);
      if (!previewSeq.isCurrent(ticket)) return;
      setStatus(statusEl, '');
      renderPreview(preview);
    } catch (error: unknown) {
      if (!previewSeq.isCurrent(ticket)) return;
      currentPreview = null;
      show(previewPanel, false);
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke lese CSV-filen fra megler.', 'Could not read the broker CSV file.'),
      );
    } finally {
      if (previewSeq.isCurrent(ticket)) {
        previewBtn.disabled = importInFlight || currentFile === null;
      }
    }
  }

  fileInput.addEventListener('change', () => {
    if (importInFlight) return;
    previewSeq.invalidate();
    const file = fileInput.files?.[0] ?? null;
    currentFile = file;
    currentPreview = null;
    show(previewPanel, false);
    setStatus(statusEl, '');
    if (file === null) {
      fileNameEl.removeAttribute('data-no-translate');
      fileNameEl.textContent = t('Ingen fil valgt', 'No file selected');
      previewBtn.disabled = true;
      return;
    }
    markNoTranslate(fileNameEl);
    fileNameEl.textContent = `${file.name} (${fileSize(file.size)})`;
    previewBtn.disabled = false;
    void runPreview();
  });

  previewBtn.addEventListener('click', () => {
    void runPreview();
  });

  createMissingCb.addEventListener('change', () => {
    updateImportButtonState();
  });

  importBtn.addEventListener('click', () => {
    if (!ctx.mayWrite() || importInFlight || !currentPreview) return;
    const rowsToImport: BrokerCsvImportRowPayload[] = [];
    for (const row of currentPreview.rows) {
      if (!includedIndices.has(row.row_index)) continue;
      if (!isImportableKind(row.event_kind) || row.event_date === null) continue;
      rowsToImport.push({
        row_index: row.row_index,
        event_kind: row.event_kind,
        event_date: row.event_date,
        security_id: row.matched_security_id,
        security_name: row.security_name,
        isin: row.isin,
        security_type: row.suggested_security_type,
        account_code: row.suggested_account_code,
        country_code: row.suggested_country_code,
        fritaksmetoden_eligible: resolveCsvRowFritaksmetoden(
          row,
          currentPreview.new_securities,
          newSecurityFritakOptIn,
        ),
        quantity: row.quantity,
        gross_amount: row.gross_amount,
        fee_amount: row.fee_amount,
        withholding_tax: row.withholding_tax,
        cost_method: costMethodSel.value === 'snitt' ? 'snitt' : 'fifo',
        external_id: row.external_id,
        note: row.note,
        include: true,
      });
    }
    if (rowsToImport.length === 0) return;

    const prevLabel =
      importBtn.textContent ??
      t('Importer valgte transaksjoner', 'Import selected transactions');
    importInFlight = true;
    previewSeq.invalidate();
    fileInput.disabled = true;
    previewBtn.disabled = true;
    importBtn.disabled = true;
    importBtn.textContent = t('Importerer …', 'Importing …');
    setStatus(statusEl, '');

    void importBrokerCsv(ctx.company.id, {
      rows: rowsToImport,
      cash_account_code: cashAccountSel.value || null,
      create_missing_securities: createMissingCb.checked,
      cost_method: costMethodSel.value === 'snitt' ? 'snitt' : 'fifo',
      skip_duplicates: true,
    })
      .then(async (res) => {
        currentFile = null;
        currentPreview = null;
        fileInput.value = '';
        fileNameEl.removeAttribute('data-no-translate');
        fileNameEl.textContent = t('Ingen fil valgt', 'No file selected');
        previewBtn.disabled = true;
        show(previewPanel, false);
        const createdSecNote =
          res.created_securities.length > 0
            ? t(
                ` (${res.created_securities.length} nye verdipapirer opprettet)`,
                ` (${res.created_securities.length} new securities created)`,
              )
            : '';
        const dupNote =
          res.skipped_duplicates > 0
            ? t(
                `, ${res.skipped_duplicates} duplikater hoppet over`,
                `, ${res.skipped_duplicates} duplicates skipped`,
              )
            : '';
        await refreshAfterWrite(
          () => ctx.refresh(true),
          statusEl,
          t(
            `Importerte ${res.imported_count} transaksjoner i ${res.journal}${createdSecNote}${dupNote}.`,
            `Imported ${res.imported_count} transactions in ${res.journal}${createdSecNote}${dupNote}.`,
          ),
        );
      })
      .catch((error: unknown) => {
        setStatus(
          statusEl,
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke importere transaksjonene.', 'Could not import the transactions.'),
        );
      })
      .finally(() => {
        importInFlight = false;
        fileInput.disabled = false;
        previewBtn.disabled = currentFile === null;
        importBtn.textContent = prevLabel;
        updateImportButtonState();
      });
  });

  return { syncVisibility };
}
