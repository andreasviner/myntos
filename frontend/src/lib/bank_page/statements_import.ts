import {
  ApiError,
  UNKNOWN_STATEMENT_ACCOUNT,
  fetchBankStatementFile,
  importBankStatement,
  importBankStatementCsv,
  listBankStatements,
  previewBankStatementCsv,
  type BankImport,
  type BankStatement,
  type CsvColumnMapping,
  type CsvStatementPreview,
} from '../api';
import {
  bankAccountDisplayName,
  bankAccountKindOf,
  formatAccountReference,
} from '../bank_account_kinds';
import { el, setStatus, show, triggerBlobDownload } from '../dom';
import { fileSize, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { computeVisibleCount, shouldOpenImportByDefault } from './line_display';
import {
  STATEMENTS_INITIAL_VISIBLE,
  STATEMENTS_PAGE_SIZE,
  STATEMENTS_VISIBLE_STEP,
  formatApiErrorSentence,
  mayRead,
  mayWrite,
  message,
  node,
  type BankPageContext,
} from './state';

export interface StatementsImportController {
  refreshStatements(append?: boolean): Promise<void>;
  updateStatementsPager(): void;
  updateStatementsSummary(): void;
  syncCsvOnLangChange(): void;
  syncImportDisclosureDefault(): void;
}

export function createStatementsImportController(
  ctx: BankPageContext,
  options?: { onPdfFileSelected?: (file: File) => void },
): StatementsImportController {
  function statementRow(statement: BankStatement): HTMLTableRowElement {
    const row = node('tr');
    const account =
      formatAccountReference(statement.account) +
      (statement.account_label ? ` (${statement.account_label})` : '');
    const downloadBtn = node('button', statement.filename, 'btn-link');
    downloadBtn.type = 'button';
    downloadBtn.addEventListener('click', () => {
      if (!ctx.company || downloadBtn.disabled) return;
      const companyId = ctx.company.id;
      downloadBtn.disabled = true;
      setStatus(ctx.statementsStatus, '');
      void fetchBankStatementFile(companyId, statement.id)
        .then((blob) => {
          if (ctx.company?.id !== companyId) return;
          triggerBlobDownload(blob, statement.filename);
        })
        .catch((error: unknown) => {
          if (ctx.company?.id !== companyId) return;
          setStatus(
            ctx.statementsStatus,
            message(
              error,
              t('Vi fikk ikke lastet ned kontoutskriften.', 'Could not download the bank statement.'),
            ),
          );
        })
        .finally(() => {
          downloadBtn.disabled = false;
        });
    });
    const file = node('td');
    file.append(downloadBtn);
    const totalLines = statement.lines_new + statement.lines_known;
    const hasBalance = statement.has_verified_balance !== false;
    row.append(
      node('td', account),
      node('td', `${isoDate(statement.from_date)} – ${isoDate(statement.to_date)}`),
      node('td', hasBalance ? kroner(statement.opening_balance) : '–', 'num'),
      node('td', hasBalance ? kroner(statement.closing_balance) : '–', 'num'),
      node(
        'td',
        t(`${statement.lines_new} av ${totalLines}`, `${statement.lines_new} of ${totalLines}`),
        'num',
      ),
      file,
    );
    return row;
  }

  const statementsTbody = el<HTMLTableSectionElement>('#statements');

  const importSummaryEl = ctx.importDetails.querySelector('summary');
  importSummaryEl?.addEventListener('click', () => {
    ctx.importDetailsTouchedByUser = true;
  });

  function syncImportDisclosureDefault(): void {
    if (ctx.importDetailsTouchedByUser) return;
    const hasActivity = ctx.currentLines.length > 0 || ctx.currentStatements.length > 0;
    ctx.importDetails.open = shouldOpenImportByDefault(ctx.hasPsd2Accounts, hasActivity);
  }

  function updateStatementsSummary(): void {
    const count = ctx.currentStatements.length;
    if (count === 0) {
      show(ctx.statementsCountPill, false);
      return;
    }
    const plus = ctx.statementsHasMore ? '+' : '';
    ctx.statementsCountPill.textContent =
      count === 1 && !ctx.statementsHasMore
        ? t('1 utskrift', '1 statement')
        : t(`${count}${plus} utskrifter`, `${count}${plus} statements`);
    show(ctx.statementsCountPill, true);
  }

  function updateStatementsPager(): void {
    updateStatementsSummary();
    const totalLoaded = ctx.currentStatements.length;
    const shown = Math.min(ctx.statementsVisibleCount, totalLoaded);
    const hasMore = shown < totalLoaded || ctx.statementsHasMore;
    show(ctx.statementsPager, hasMore && totalLoaded > 0);
    if (!hasMore || totalLoaded === 0) return;

    ctx.statementsPagerInfo.textContent = ctx.statementsHasMore
      ? t(
          `Viser ${shown} av ${totalLoaded}+ kontoutskrifter`,
          `Showing ${shown} of ${totalLoaded}+ statements`,
        )
      : t(
          `Viser ${shown} av ${totalLoaded} kontoutskrifter`,
          `Showing ${shown} of ${totalLoaded} statements`,
        );
  }

  let statementsRequestSeq = 0;

  async function refreshStatements(append = false): Promise<void> {
    if (!ctx.company || !mayRead(ctx)) return;
    setStatus(ctx.statementsStatus, '');
    const companyId = ctx.company.id;
    const requestSeq = ++statementsRequestSeq;
    const nextOffset = append ? ctx.statementsOffset : 0;
    if (append) {
      ctx.statementsMoreBtn.disabled = true;
      ctx.statementsMoreBtn.textContent = t('Laster …', 'Loading …');
    }
    try {
      const page = await listBankStatements(companyId, {
        limit: STATEMENTS_PAGE_SIZE,
        offset: nextOffset,
      });
      if (requestSeq !== statementsRequestSeq || ctx.company?.id !== companyId) return;
      if (append) {
        const prevRendered = statementsTbody.childElementCount;
        const seen = new Set(ctx.currentStatements.map((s) => s.id));
        const fresh = page.filter((s) => !seen.has(s.id));
        ctx.currentStatements = [...ctx.currentStatements, ...fresh];
        ctx.statementsOffset = nextOffset + page.length;
        const slice = ctx.currentStatements.slice(prevRendered, ctx.statementsVisibleCount);
        statementsTbody.append(...slice.map(statementRow));
      } else {
        ctx.currentStatements = page;
        ctx.statementsOffset = page.length;
        ctx.statementsVisibleCount = computeVisibleCount(
          ctx.statementsVisibleCount,
          page.length,
          STATEMENTS_INITIAL_VISIBLE,
          STATEMENTS_VISIBLE_STEP,
          'keep',
        );
        const visible = page.slice(0, ctx.statementsVisibleCount);
        statementsTbody.replaceChildren(...visible.map(statementRow));
      }
      ctx.statementsHasMore = page.length === STATEMENTS_PAGE_SIZE;
      show(el('#statements-card'), ctx.currentStatements.length > 0);
      updateStatementsPager();
      syncImportDisclosureDefault();
    } catch (error: unknown) {
      if (requestSeq !== statementsRequestSeq || ctx.company?.id !== companyId) return;
      setStatus(
        ctx.statementsStatus,
        message(
          error,
          t('Vi fikk ikke hentet kontoutskriftene.', 'Could not load bank statements.'),
        ),
      );
    } finally {
      if (requestSeq === statementsRequestSeq) {
        ctx.statementsMoreBtn.disabled = false;
        ctx.statementsMoreBtn.textContent = t('Vis flere', 'Show more');
      }
    }
  }

  function showMoreStatements(): void {
    const prevRendered = statementsTbody.childElementCount;
    ctx.statementsVisibleCount = computeVisibleCount(
      ctx.statementsVisibleCount,
      ctx.currentStatements.length,
      STATEMENTS_INITIAL_VISIBLE,
      STATEMENTS_VISIBLE_STEP,
      'more',
    );
    if (prevRendered < ctx.currentStatements.length) {
      const nextSlice = ctx.currentStatements.slice(prevRendered, ctx.statementsVisibleCount);
      statementsTbody.append(...nextSlice.map(statementRow));
      updateStatementsPager();
    }
    if (ctx.statementsVisibleCount > ctx.currentStatements.length && ctx.statementsHasMore) {
      void refreshStatements(true);
    }
  }

  ctx.statementsMoreBtn.addEventListener('click', () => showMoreStatements());

  const importForm = el<HTMLFormElement>('#import-form');
  const importStatus = el<HTMLParagraphElement>('#import-status');
  const importFileInput = el<HTMLInputElement>('#import-file');
  const importDropzone = el<HTMLLabelElement>('#import-dropzone');
  const importFileTitle = el<HTMLSpanElement>('#import-file-title');
  const importFileHint = el<HTMLSpanElement>('#import-file-hint');
  const importChosen = el<HTMLDivElement>('#import-chosen');
  const importChosenName = el<HTMLSpanElement>('#import-chosen-name');
  const importSubmitBtn = el<HTMLButtonElement>('#import-submit');

  const csvPreviewPanel = el<HTMLDivElement>('#csv-preview-panel');
  const csvPreviewTitle = el<HTMLElement>('#csv-preview-title');
  const csvPreviewSummary = el<HTMLParagraphElement>('#csv-preview-summary');
  const csvBalancePill = el<HTMLSpanElement>('#csv-balance-pill');
  const csvBankAccountSelect = el<HTMLSelectElement>('#csv-bank-account');
  const csvNoAccountsNotice = el<HTMLParagraphElement>('#csv-no-accounts');
  const csvFxWrap = el<HTMLLabelElement>('#csv-fx-wrap');
  const csvExchangeRateInput = el<HTMLInputElement>('#csv-exchange-rate');
  const csvPreviewWarnings = el<HTMLUListElement>('#csv-preview-warnings');
  const csvOverlapWrap = el<HTMLLabelElement>('#csv-overlap-wrap');
  const csvSkipExistingInput = el<HTMLInputElement>('#csv-skip-existing');
  const csvSampleWrap = el<HTMLDivElement>('#csv-sample-wrap');
  const csvPreviewTbody = el<HTMLTableSectionElement>('#csv-preview-tbody');
  const csvSampleNote = el<HTMLParagraphElement>('#csv-sample-note');
  const csvMappingDetails = el<HTMLDetailsElement>('#csv-mapping-details');
  const csvMapDelimiter = el<HTMLSelectElement>('#csv-map-delimiter');
  const csvMapDate = el<HTMLSelectElement>('#csv-map-date');
  const csvMapAmount = el<HTMLSelectElement>('#csv-map-amount');
  const csvMapIn = el<HTMLSelectElement>('#csv-map-in');
  const csvMapOut = el<HTMLSelectElement>('#csv-map-out');
  const csvMapDescription = el<HTMLSelectElement>('#csv-map-description');
  const csvMapCounterparty = el<HTMLSelectElement>('#csv-map-counterparty');
  const csvMapKid = el<HTMLSelectElement>('#csv-map-kid');
  const csvMapReference = el<HTMLSelectElement>('#csv-map-reference');
  const csvMapBalance = el<HTMLSelectElement>('#csv-map-balance');
  const csvMapInvert = el<HTMLInputElement>('#csv-map-invert');
  const csvRemapBtn = el<HTMLButtonElement>('#csv-remap-btn');

  let droppedFile: File | null = null;
  let currentCsvPreview: CsvStatementPreview | null = null;
  let currentCsvMappingOverride: CsvColumnMapping | null = null;
  let csvPreviewRequestSeq = 0;
  let isImporting = false;

  function selectedImportFile(): File | null {
    return importFileInput.files?.[0] ?? droppedFile;
  }

  function isPdfImportFile(file: File): boolean {
    const name = file.name.toLowerCase();
    if (name.endsWith('.pdf')) return true;
    return (file.type || '').toLowerCase() === 'application/pdf';
  }

  function isCsvImportFile(file: File): boolean {
    const name = file.name.toLowerCase();
    if (name.endsWith('.csv') || name.endsWith('.txt')) return true;
    if (name.endsWith('.xml')) return false;
    const type = (file.type || '').toLowerCase();
    return type === 'text/csv' || type === 'application/vnd.ms-excel' || type === 'text/plain';
  }

  function populateCsvAccountSelect(selectedId: number | null): void {
    csvBankAccountSelect.replaceChildren();
    const accounts = ctx.company?.bank_accounts ?? [];
    if (accounts.length === 0) {
      csvBankAccountSelect.disabled = true;
      show(csvNoAccountsNotice, true);
      return;
    }
    csvBankAccountSelect.disabled = false;
    show(csvNoAccountsNotice, false);
    for (const acc of accounts) {
      const opt = document.createElement('option');
      opt.value = String(acc.id);
      const formatted = formatAccountReference(acc.account, bankAccountKindOf(acc));
      const displayName = bankAccountDisplayName(acc);
      opt.textContent = displayName ? `${formatted} (${displayName})` : formatted;
      csvBankAccountSelect.append(opt);
    }
    const targetId =
      selectedId && accounts.some((a) => a.id === selectedId)
        ? selectedId
        : (accounts.find((a) => a.is_primary)?.id ?? accounts[0].id);
    csvBankAccountSelect.value = String(targetId);
  }

  function fillCsvColumnSelect(
    select: HTMLSelectElement,
    headers: string[],
    selected: string | null | undefined,
  ): void {
    select.replaceChildren();
    const none = document.createElement('option');
    none.value = '';
    none.textContent = t('Ikke valgt', 'Not selected');
    select.append(none);
    for (const h of headers) {
      const opt = document.createElement('option');
      opt.value = h;
      opt.textContent = h;
      select.append(opt);
    }
    select.value = selected && headers.includes(selected) ? selected : '';
  }

  function readCsvMappingOverrideFromForm(): CsvColumnMapping {
    return {
      delimiter: csvMapDelimiter.value || null,
      date_column: csvMapDate.value || null,
      amount_column: csvMapAmount.value || null,
      in_column: csvMapIn.value || null,
      out_column: csvMapOut.value || null,
      description_column: csvMapDescription.value || null,
      counterparty_column: csvMapCounterparty.value || null,
      kid_column: csvMapKid.value || null,
      reference_column: csvMapReference.value || null,
      balance_column: csvMapBalance.value || null,
      invert_amount_sign: csvMapInvert.checked,
    };
  }

  function updateImportSubmitButton(): void {
    if (isImporting) {
      importSubmitBtn.disabled = true;
      importSubmitBtn.textContent = t('Importerer …', 'Importing …');
      return;
    }
    const file = selectedImportFile();
    if (file === null || !isCsvImportFile(file)) {
      importSubmitBtn.textContent = t('Importer', 'Import');
      importSubmitBtn.disabled = false;
      return;
    }
    if (currentCsvPreview === null) {
      importSubmitBtn.textContent = t('Importer CSV', 'Import CSV');
      importSubmitBtn.disabled = true;
      return;
    }
    const hasAccounts = (ctx.company?.bank_accounts ?? []).length > 0;
    importSubmitBtn.disabled = !hasAccounts;
    if (currentCsvPreview.already_imported) {
      importSubmitBtn.textContent = t('Importer CSV', 'Import CSV');
      return;
    }
    const n = currentCsvPreview.new_rows;
    importSubmitBtn.textContent = t(`Importer ${n} nye bevegelser`, `Import ${n} new transactions`);
  }

  function clearCsvPreview(): void {
    csvPreviewRequestSeq += 1;
    currentCsvPreview = null;
    currentCsvMappingOverride = null;
    csvMappingDetails.open = false;
    csvExchangeRateInput.value = '';
    csvSkipExistingInput.checked = true;
    csvPreviewWarnings.replaceChildren();
    csvPreviewTbody.replaceChildren();
    show(csvPreviewPanel, false);
    show(csvPreviewWarnings, false);
    show(csvOverlapWrap, false);
    show(csvSampleWrap, false);
    show(csvSampleNote, false);
    show(csvBalancePill, false);
    show(csvFxWrap, false);
    show(csvNoAccountsNotice, false);
    updateImportSubmitButton();
  }

  function renderCsvPreview(preview: CsvStatementPreview): void {
    currentCsvPreview = preview;
    csvPreviewTitle.textContent = t(
      `Forhåndsvisning av CSV (${preview.detected_bank})`,
      `CSV preview (${preview.detected_bank})`,
    );
    const periodText = `${isoDate(preview.from_date)} – ${isoDate(preview.to_date)}`;
    const countText = t(
      `${preview.total_rows} bokførte bevegelser (${preview.new_rows} nye)`,
      `${preview.total_rows} booked transactions (${preview.new_rows} new)`,
    );
    csvPreviewSummary.textContent = `${periodText} · ${countText}`;

    if (preview.has_verified_balance && preview.closing_balance !== null) {
      csvBalancePill.textContent = t(
        `Bekreftet utgående saldo ${kroner(preview.closing_balance)}`,
        `Verified closing balance ${kroner(preview.closing_balance)}`,
      );
      show(csvBalancePill, true);
    } else {
      show(csvBalancePill, false);
    }

    const currentAccountVal = csvBankAccountSelect.value ? Number(csvBankAccountSelect.value) : null;
    populateCsvAccountSelect(currentAccountVal ?? preview.suggested_bank_account_id);
    show(csvFxWrap, preview.currency !== 'NOK');

    csvPreviewWarnings.replaceChildren();
    for (const warning of preview.warnings) {
      csvPreviewWarnings.append(node('li', warning));
    }
    show(csvPreviewWarnings, preview.warnings.length > 0);
    show(csvOverlapWrap, preview.existing_in_period_rows > 0 && !preview.already_imported);

    csvPreviewTbody.replaceChildren();
    for (const line of preview.sample_lines) {
      const tr = document.createElement('tr');
      const descParts = [line.counterparty_name, line.remittance, line.additional_info].filter(
        (v): v is string => Boolean(v),
      );
      if (
        line.original_currency &&
        line.original_amount &&
        line.original_currency.toUpperCase() !== 'NOK' &&
        !descParts.some((p) => p.includes(line.original_currency!))
      ) {
        descParts.push(`${line.original_amount} ${line.original_currency.toUpperCase()}`);
      }
      const descText = descParts.join(' · ') || t('Bankbevegelse', 'Bank transaction');
      const signedAmount =
        line.direction === 'inn' ? `+${kroner(line.amount)}` : `−${kroner(line.amount)}`;

      const statusLabel =
        line.status === 'ny'
          ? t('Ny', 'New')
          : line.status === 'overlapp'
            ? t('Overlapp', 'Overlap')
            : t('Finnes', 'Exists');
      const pill = node('span', statusLabel, 'csv-status-pill');
      pill.dataset.status = line.status;
      const statusCell = document.createElement('td');
      statusCell.append(pill);

      tr.append(
        node('td', isoDate(line.booking_date), 'csv-date-cell'),
        node('td', descText),
        node('td', signedAmount, 'num'),
        statusCell,
      );
      csvPreviewTbody.append(tr);
    }
    show(csvSampleWrap, preview.sample_lines.length > 0);
    if (preview.total_rows > preview.sample_lines.length) {
      csvSampleNote.textContent = t(
        `Viser de første ${preview.sample_lines.length} av ${preview.total_rows} bevegelser.`,
        `Showing the first ${preview.sample_lines.length} of ${preview.total_rows} transactions.`,
      );
      show(csvSampleNote, true);
    } else {
      show(csvSampleNote, false);
    }

    csvMapDelimiter.value = preview.mapping.delimiter || preview.delimiter || '';
    fillCsvColumnSelect(csvMapDate, preview.headers, preview.mapping.date_column);
    fillCsvColumnSelect(csvMapAmount, preview.headers, preview.mapping.amount_column);
    fillCsvColumnSelect(csvMapIn, preview.headers, preview.mapping.in_column);
    fillCsvColumnSelect(csvMapOut, preview.headers, preview.mapping.out_column);
    fillCsvColumnSelect(csvMapDescription, preview.headers, preview.mapping.description_column);
    fillCsvColumnSelect(csvMapCounterparty, preview.headers, preview.mapping.counterparty_column);
    fillCsvColumnSelect(csvMapKid, preview.headers, preview.mapping.kid_column);
    fillCsvColumnSelect(csvMapReference, preview.headers, preview.mapping.reference_column);
    fillCsvColumnSelect(csvMapBalance, preview.headers, preview.mapping.balance_column);
    csvMapInvert.checked = Boolean(preview.mapping.invert_amount_sign);

    show(csvPreviewPanel, true);
    updateImportSubmitButton();
  }

  async function runCsvPreview(useFormMapping = false): Promise<void> {
    const file = selectedImportFile();
    if (!ctx.company || !mayWrite(ctx) || isImporting || file === null || !isCsvImportFile(file)) {
      return;
    }
    const companyId = ctx.company.id;
    const seq = ++csvPreviewRequestSeq;
    show(el('#unknown-account'), false);
    setStatus(importStatus, t('Leser CSV-filen …', 'Reading CSV file …'));
    importSubmitBtn.disabled = true;
    csvRemapBtn.disabled = true;

    const chosenAccountId =
      csvBankAccountSelect.value && !csvBankAccountSelect.disabled
        ? Number(csvBankAccountSelect.value)
        : null;
    const mapping = useFormMapping ? readCsvMappingOverrideFromForm() : currentCsvMappingOverride;
    if (useFormMapping) {
      currentCsvMappingOverride = mapping;
    }
    const rawRate = csvExchangeRateInput.value.trim().replace(',', '.');
    try {
      const preview = await previewBankStatementCsv(companyId, file, {
        bank_account_id: chosenAccountId,
        mapping,
        skip_existing_matches: csvSkipExistingInput.checked,
        exchange_rate: rawRate || null,
      });
      if (seq !== csvPreviewRequestSeq || ctx.company?.id !== companyId || isImporting) return;
      setStatus(importStatus, '');
      renderCsvPreview(preview);
    } catch (error: unknown) {
      if (seq !== csvPreviewRequestSeq || ctx.company?.id !== companyId) return;
      currentCsvPreview = null;
      show(csvPreviewPanel, currentCsvMappingOverride !== null || csvMappingDetails.open);
      setStatus(
        importStatus,
        message(error, t('Vi fikk ikke lest CSV-filen.', 'Could not read the CSV file.')),
      );
      updateImportSubmitButton();
    } finally {
      if (seq === csvPreviewRequestSeq) {
        csvRemapBtn.disabled = false;
      }
    }
  }

  function syncImportFileDisplay(): void {
    const file = selectedImportFile();
    if (file !== null && isPdfImportFile(file) && options?.onPdfFileSelected) {
      importFileInput.value = '';
      droppedFile = null;
      options.onPdfFileSelected(file);
      syncImportFileDisplay();
      return;
    }
    if (file === null) {
      delete importDropzone.dataset.hasFile;
      importFileTitle.textContent = t(
        'Velg camt.053-, CSV- eller PDF-fil fra nettbanken, eller dra den hit',
        'Choose a camt.053, CSV, or PDF file from online banking, or drag it here',
      );
      importFileHint.textContent = t(
        'ISO 20022 XML (.xml), CSV (.csv) eller PDF (.pdf) · Klikk for å velge fil',
        'ISO 20022 XML (.xml), CSV (.csv), or PDF (.pdf) · Click to choose a file',
      );
      importChosenName.textContent = '';
      show(importChosen, false);
      clearCsvPreview();
      return;
    }
    importDropzone.dataset.hasFile = 'true';
    importFileTitle.textContent = isCsvImportFile(file)
      ? t('CSV-fil valgt', 'CSV file selected')
      : t('Fil klar for import', 'File ready for import');
    importFileHint.textContent = t(
      'Klikk eller dra en ny fil hit for å bytte',
      'Click or drag a new file here to replace',
    );
    importChosenName.textContent = `${file.name} (${fileSize(file.size)})`;
    show(importChosen, true);

    if (isCsvImportFile(file)) {
      currentCsvMappingOverride = null;
      csvBankAccountSelect.value = '';
      void runCsvPreview(false);
    } else {
      clearCsvPreview();
    }
  }

  csvBankAccountSelect.addEventListener('change', () => {
    if (currentCsvPreview !== null && !isImporting) void runCsvPreview(false);
  });
  csvSkipExistingInput.addEventListener('change', () => {
    if (currentCsvPreview !== null && !isImporting) void runCsvPreview(false);
  });
  csvExchangeRateInput.addEventListener('change', () => {
    if (currentCsvPreview !== null && !isImporting) void runCsvPreview(false);
  });
  csvRemapBtn.addEventListener('click', () => {
    if (!isImporting) void runCsvPreview(true);
  });

  importFileInput.addEventListener('change', () => {
    if (isImporting) return;
    droppedFile = null;
    setStatus(importStatus, '');
    syncImportFileDisplay();
  });

  el<HTMLButtonElement>('#import-clear-file').addEventListener('click', () => {
    if (isImporting) return;
    importFileInput.value = '';
    droppedFile = null;
    setStatus(importStatus, '');
    syncImportFileDisplay();
  });

  for (const dragEvent of ['dragenter', 'dragover'] as const) {
    importDropzone.addEventListener(dragEvent, (event) => {
      event.preventDefault();
      if (!isImporting) importDropzone.dataset.over = 'true';
    });
  }
  importDropzone.addEventListener('dragleave', (event) => {
    if (!importDropzone.contains(event.relatedTarget as Node | null)) {
      delete importDropzone.dataset.over;
    }
  });
  importDropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    delete importDropzone.dataset.over;
    if (isImporting) return;
    const file = event.dataTransfer?.files?.[0];
    if (!file) return;
    droppedFile = file;
    setStatus(importStatus, '');
    try {
      const transfer = new DataTransfer();
      transfer.items.add(file);
      importFileInput.files = transfer.files;
    } catch {
      // Fallback to droppedFile when DataTransfer cannot be constructed.
    }
    syncImportFileDisplay();
  });

  importForm.addEventListener('reset', () => {
    droppedFile = null;
    window.setTimeout(syncImportFileDisplay, 0);
  });

  importForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!ctx.company || !mayWrite(ctx) || isImporting || importSubmitBtn.disabled) return;
    const file = selectedImportFile();
    show(el('#unknown-account'), false);
    if (file === null) {
      setStatus(
        importStatus,
        t(
          'Velg filen du lastet ned fra nettbanken.',
          'Choose the file you downloaded from online banking.',
        ),
      );
      return;
    }
    const companyId = ctx.company.id;
    const isCsv = isCsvImportFile(file);
    let requestPromise: Promise<BankImport>;
    if (isCsv) {
      const selectedAccountId = Number(csvBankAccountSelect.value);
      if (!selectedAccountId || Number.isNaN(selectedAccountId)) {
        show(csvNoAccountsNotice, true);
        return;
      }
      const rawRate = csvExchangeRateInput.value.trim().replace(',', '.');
      requestPromise = importBankStatementCsv(companyId, file, selectedAccountId, {
        mapping: currentCsvMappingOverride,
        skip_existing_matches: csvSkipExistingInput.checked,
        exchange_rate: rawRate || null,
      });
    } else {
      requestPromise = importBankStatement(companyId, file);
    }

    isImporting = true;
    csvPreviewRequestSeq += 1;
    updateImportSubmitButton();
    setStatus(importStatus, '');
    requestPromise
      .then(async (result) => {
        if (ctx.company?.id !== companyId) return;
        const added = result.statements.reduce((sum, s) => sum + s.lines_new, 0);
        const known = result.statements.reduce((sum, s) => sum + s.lines_known, 0);
        let text = result.already_imported
          ? t(
              'Denne filen er importert fra før. Ingenting nytt ble lagret.',
              'This file has already been imported. Nothing new was saved.',
            )
          : t(
              `Importert: ${added} nye bevegelser${known > 0 ? `, ${known} fantes fra før` : ''}.`,
              `Imported: ${added} new transactions${known > 0 ? `, ${known} already existed` : ''}.`,
            );
        if (result.skipped_unbooked > 0) {
          text +=
            ' ' +
            t(
              `${result.skipped_unbooked} som banken ikke har bokført ennå, ble utelatt.`,
              `${result.skipped_unbooked} not yet booked by the bank were skipped.`,
            );
        }
        isImporting = false;
        setStatus(importStatus, text, 'ok');
        droppedFile = null;
        importForm.reset();
        syncImportFileDisplay();
        await Promise.all([ctx.actions.refreshLines(), refreshStatements()]);
      })
      .catch((error: unknown) => {
        if (ctx.company?.id !== companyId) return;
        if (error instanceof ApiError && error.code === UNKNOWN_STATEMENT_ACCOUNT) {
          el('#unknown-account-text').textContent = formatApiErrorSentence(error.message);
          show(el('#unknown-account'), true);
          return;
        }
        setStatus(
          importStatus,
          message(error, t('Vi fikk ikke importert filen.', 'Could not import the file.')),
        );
      })
      .finally(() => {
        isImporting = false;
        updateImportSubmitButton();
      });
  });

  function syncCsvOnLangChange(): void {
    if (currentCsvPreview !== null) {
      renderCsvPreview(currentCsvPreview);
    } else {
      updateImportSubmitButton();
    }
  }

  return {
    refreshStatements,
    updateStatementsPager,
    updateStatementsSummary,
    syncCsvOnLangChange,
    syncImportDisclosureDefault,
  };
}
