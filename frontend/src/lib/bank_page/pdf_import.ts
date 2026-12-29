import {
  ApiError,
  UNKNOWN_STATEMENT_ACCOUNT,
  importBankStatementPdf,
  previewBankStatementPdf,
  type PdfStatementPreview,
  type PdfTransactionOverride,
} from '../api';
import {
  bankAccountDisplayName,
  bankAccountKindOf,
  formatAccountReference,
} from '../bank_account_kinds';
import { el, setStatus, show } from '../dom';
import { fileSize, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { formatApiErrorSentence, mayWrite, message, node, type BankPageContext } from './state';

export interface PdfImportController {
  loadPdfFile(file: File): void;
  syncOnLangChange(): void;
}

/**
 * Build options for `POST .../bank/pdf` from a preview without double-applying FX.
 *
 * `/bank/pdf/forhandsvis` already converts preview amounts and balances to NOK
 * (`transactions[].currency === 'NOK'` with `original_currency` and
 * `original_amount` preserving the pre-conversion foreign figures). Sending
 * NOK-converted balances or foreign-tagged NOK rows back to `/bank/pdf` would
 * double-convert FX, while dropping `original_currency` / `original_amount` on
 * partial overrides would lose foreign-currency metadata and cross-source dedup:
 * - When all rows are kept (`excludedIndices.size === 0`), omit `transactions`,
 *   `opening_balance`, and `closing_balance` so the backend parses the raw PDF
 *   and applies FX once consistently.
 * - When the user excluded rows (`excludedIndices.size > 0`), send the kept
 *   NOK-converted rows tagged as `'NOK'` alongside any non-NOK
 *   `original_currency` / `original_amount`, and omit `opening_balance`,
 *   `closing_balance`, and `exchange_rate`.
 */
export function buildPdfImportRequestOptions(
  preview: PdfStatementPreview,
  args: {
    bankAccountId: number;
    excludedIndices: ReadonlySet<number>;
    skipExistingMatches: boolean;
    rawExchangeRate: string;
  },
): {
  bank_account_id: number;
  transactions: PdfTransactionOverride[] | null;
  opening_balance: string | null;
  closing_balance: string | null;
  skip_existing_matches: boolean;
  exchange_rate: string | null;
} {
  const normalizedRate = args.rawExchangeRate.trim().replace(',', '.') || null;
  if (args.excludedIndices.size === 0) {
    return {
      bank_account_id: args.bankAccountId,
      transactions: null,
      opening_balance: null,
      closing_balance: null,
      skip_existing_matches: args.skipExistingMatches,
      exchange_rate: normalizedRate,
    };
  }
  const kept: PdfTransactionOverride[] = preview.transactions
    .filter((_, idx) => !args.excludedIndices.has(idx))
    .map((row) => {
      const origCcy =
        row.original_currency && row.original_currency.trim().toUpperCase() !== 'NOK'
          ? row.original_currency.trim().toUpperCase()
          : null;
      return {
        booking_date: row.booking_date,
        value_date: row.value_date,
        direction: row.direction,
        amount: row.amount,
        // Preview amounts are already converted to NOK by `/bank/pdf/forhandsvis`.
        currency: 'NOK',
        ...(origCcy !== null ? { original_currency: origCcy } : {}),
        ...(origCcy !== null && row.original_amount != null
          ? { original_amount: row.original_amount }
          : {}),
        counterparty_name: row.counterparty_name,
        remittance: row.remittance,
        kid: row.kid,
        bank_reference: row.bank_reference,
        additional_info: row.additional_info,
      };
    });
  return {
    bank_account_id: args.bankAccountId,
    transactions: kept,
    opening_balance: null,
    closing_balance: null,
    skip_existing_matches: args.skipExistingMatches,
    exchange_rate: null,
  };
}

export function createPdfImportController(ctx: BankPageContext): PdfImportController {
  const fileInput = el<HTMLInputElement>('#pdf-import-file');
  const chosenName = el<HTMLSpanElement>('#pdf-chosen-name');
  const clearBtn = el<HTMLButtonElement>('#pdf-clear-file');
  const previewBtn = el<HTMLButtonElement>('#pdf-preview-btn');
  const previewPanel = el<HTMLDivElement>('#pdf-preview-panel');
  const previewTitle = el<HTMLElement>('#pdf-preview-title');
  const previewSummary = el<HTMLParagraphElement>('#pdf-preview-summary');
  const balancePill = el<HTMLSpanElement>('#pdf-balance-pill');
  const balanceStrip = el<HTMLDivElement>('#pdf-balance-strip');
  const openingBalEl = el<HTMLSpanElement>('#pdf-opening-balance');
  const closingBalEl = el<HTMLSpanElement>('#pdf-closing-balance');
  const methodLabelEl = el<HTMLSpanElement>('#pdf-method-label');
  const aiCaution = el<HTMLParagraphElement>('#pdf-ai-caution');
  const accountSelect = el<HTMLSelectElement>('#pdf-bank-account');
  const fxWrap = el<HTMLLabelElement>('#pdf-fx-wrap');
  const fxInput = el<HTMLInputElement>('#pdf-exchange-rate');
  const noAccountsNotice = el<HTMLParagraphElement>('#pdf-no-accounts');
  const warningsList = el<HTMLUListElement>('#pdf-preview-warnings');
  const overlapWrap = el<HTMLLabelElement>('#pdf-overlap-wrap');
  const skipExistingInput = el<HTMLInputElement>('#pdf-skip-existing');
  const sampleWrap = el<HTMLDivElement>('#pdf-sample-wrap');
  const previewTbody = el<HTMLTableSectionElement>('#pdf-preview-tbody');
  const sampleNote = el<HTMLParagraphElement>('#pdf-sample-note');
  const submitBtn = el<HTMLButtonElement>('#pdf-import-submit');
  const statusEl = el<HTMLParagraphElement>('#pdf-import-status');
  const unknownAccountEl = el<HTMLParagraphElement>('#pdf-unknown-account');
  const unknownAccountText = el<HTMLSpanElement>('#pdf-unknown-account-text');

  let currentFile: File | null = null;
  let currentPreview: PdfStatementPreview | null = null;
  let excludedIndices = new Set<number>();
  let requestSeq = 0;
  let isImporting = false;

  function populateAccountSelect(selectedId: number | null): void {
    accountSelect.replaceChildren();
    const accounts = ctx.company?.bank_accounts ?? [];
    if (accounts.length === 0) {
      accountSelect.disabled = true;
      show(noAccountsNotice, true);
      return;
    }
    accountSelect.disabled = false;
    show(noAccountsNotice, false);
    for (const acc of accounts) {
      const opt = document.createElement('option');
      opt.value = String(acc.id);
      const formatted = formatAccountReference(acc.account, bankAccountKindOf(acc));
      const displayName = bankAccountDisplayName(acc);
      opt.textContent = displayName ? `${formatted} (${displayName})` : formatted;
      accountSelect.append(opt);
    }
    const targetId =
      selectedId && accounts.some((a) => a.id === selectedId)
        ? selectedId
        : (accounts.find((a) => a.is_primary)?.id ?? accounts[0].id);
    accountSelect.value = String(targetId);
  }

  function updateSubmitButton(): void {
    const hasAccounts = (ctx.company?.bank_accounts ?? []).length > 0;
    if (isImporting || !currentFile || !currentPreview || !hasAccounts) {
      submitBtn.disabled = true;
      submitBtn.textContent = isImporting
        ? t('Importerer …', 'Importing …')
        : t('Importer fra PDF', 'Import from PDF');
      return;
    }
    const selectedCount = currentPreview.transactions.length - excludedIndices.size;
    submitBtn.disabled = selectedCount <= 0;
    submitBtn.textContent = t('Importer fra PDF', 'Import from PDF');
  }

  function clearPreview(): void {
    requestSeq += 1;
    currentPreview = null;
    excludedIndices = new Set<number>();
    warningsList.replaceChildren();
    previewTbody.replaceChildren();
    fxInput.value = '';
    skipExistingInput.checked = true;
    show(previewPanel, false);
    show(balancePill, false);
    show(balanceStrip, false);
    show(aiCaution, false);
    show(warningsList, false);
    show(overlapWrap, false);
    show(sampleWrap, false);
    show(sampleNote, false);
    show(fxWrap, false);
    show(noAccountsNotice, false);
    show(unknownAccountEl, false);
    updateSubmitButton();
  }

  function renderPreview(preview: PdfStatementPreview): void {
    currentPreview = preview;
    previewTitle.textContent = t(
      `Forhåndsvisning av PDF (${preview.detected_bank})`,
      `PDF preview (${preview.detected_bank})`,
    );
    const periodText = `${isoDate(preview.from_date)} – ${isoDate(preview.to_date)}`;
    const pagesText =
      preview.page_count === 1
        ? t('1 side', '1 page')
        : t(`${preview.page_count} sider`, `${preview.page_count} pages`);
    const countText = t(
      `${preview.total_rows} bokførte bevegelser (${preview.new_rows} nye)`,
      `${preview.total_rows} booked transactions (${preview.new_rows} new)`,
    );
    previewSummary.textContent = `${periodText} · ${pagesText} · ${countText}`;

    balancePill.dataset.verified = preview.has_verified_balance ? 'true' : 'false';
    balancePill.textContent = preview.has_verified_balance
      ? t('Saldo bekreftet', 'Balance verified')
      : t('Saldo ikke bekreftet', 'Balance not verified');
    show(balancePill, true);

    openingBalEl.textContent =
      preview.opening_balance !== null ? kroner(preview.opening_balance) : '–';
    closingBalEl.textContent =
      preview.closing_balance !== null ? kroner(preview.closing_balance) : '–';
    methodLabelEl.textContent =
      preview.extraction_method === 'ai_assisted'
        ? t('KI-assistert', 'AI-assisted')
        : t('Deterministisk', 'Deterministic');
    show(balanceStrip, true);
    show(aiCaution, preview.extraction_method === 'ai_assisted');

    const currentVal = accountSelect.value ? Number(accountSelect.value) : null;
    populateAccountSelect(currentVal ?? preview.suggested_bank_account_id);
    show(fxWrap, preview.currency !== 'NOK');

    warningsList.replaceChildren();
    for (const warning of preview.warnings) {
      warningsList.append(node('li', warning));
    }
    show(warningsList, preview.warnings.length > 0);
    show(overlapWrap, preview.existing_in_period_rows > 0 && !preview.already_imported);

    previewTbody.replaceChildren();
    const maxVisible = 100;
    const rowsToShow = preview.transactions.slice(0, maxVisible);
    rowsToShow.forEach((line, idx) => {
      const tr = document.createElement('tr');
      const checkTd = document.createElement('td');
      checkTd.className = 'pdf-check-col';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = !excludedIndices.has(idx);
      cb.setAttribute(
        'aria-label',
        t(`Ta med bevegelse ${idx + 1}`, `Include transaction ${idx + 1}`),
      );
      cb.addEventListener('change', () => {
        if (cb.checked) {
          excludedIndices.delete(idx);
        } else {
          excludedIndices.add(idx);
        }
        updateSubmitButton();
      });
      checkTd.append(cb);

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
        checkTd,
        node('td', isoDate(line.booking_date), 'csv-date-cell'),
        node('td', descText),
        node('td', signedAmount, 'num'),
        statusCell,
      );
      previewTbody.append(tr);
    });

    show(sampleWrap, preview.transactions.length > 0);
    if (preview.transactions.length > maxVisible) {
      sampleNote.textContent = t(
        `Viser de første ${maxVisible} av ${preview.transactions.length} bevegelser. Alle valgte linjer importeres.`,
        `Showing the first ${maxVisible} of ${preview.transactions.length} transactions. All selected lines will be imported.`,
      );
      show(sampleNote, true);
    } else {
      show(sampleNote, false);
    }

    show(previewPanel, true);
    updateSubmitButton();
  }

  async function runPreview(): Promise<void> {
    if (!ctx.company || !mayWrite(ctx) || !currentFile || isImporting) return;
    const companyId = ctx.company.id;
    const seq = ++requestSeq;
    show(unknownAccountEl, false);
    setStatus(statusEl, t('Forhåndsviser PDF-kontoutskrift …', 'Previewing PDF bank statement …'));
    previewBtn.disabled = true;
    submitBtn.disabled = true;

    const chosenAccountId =
      accountSelect.value && !accountSelect.disabled ? Number(accountSelect.value) : null;
    const rawRate = fxInput.value.trim().replace(',', '.');
    try {
      const preview = await previewBankStatementPdf(companyId, currentFile, {
        bank_account_id: chosenAccountId,
        skip_existing_matches: skipExistingInput.checked,
        exchange_rate: rawRate || null,
      });
      if (seq !== requestSeq || ctx.company?.id !== companyId || isImporting) return;
      excludedIndices = new Set<number>();
      setStatus(statusEl, '');
      renderPreview(preview);
    } catch (error: unknown) {
      if (seq !== requestSeq || ctx.company?.id !== companyId) return;
      currentPreview = null;
      show(previewPanel, false);
      setStatus(
        statusEl,
        message(error, t('Vi fikk ikke lest PDF-kontoutskriften.', 'Could not read the PDF bank statement.')),
      );
      updateSubmitButton();
    } finally {
      if (seq === requestSeq) {
        previewBtn.disabled = currentFile === null || isImporting;
      }
    }
  }

  function setSelectedFile(file: File | null, autoPreview: boolean): void {
    if (isImporting) return;
    currentFile = file;
    setStatus(statusEl, '');
    show(unknownAccountEl, false);
    if (file === null) {
      fileInput.value = '';
      chosenName.textContent = t('Ingen PDF-fil valgt', 'No PDF file selected');
      show(clearBtn, false);
      previewBtn.disabled = true;
      clearPreview();
      return;
    }
    chosenName.textContent = `${file.name} (${fileSize(file.size)})`;
    show(clearBtn, true);
    previewBtn.disabled = false;
    accountSelect.value = '';
    clearPreview();
    if (autoPreview) {
      void runPreview();
    }
  }

  fileInput.addEventListener('change', () => {
    const file = fileInput.files?.[0] ?? null;
    setSelectedFile(file, file !== null);
  });

  clearBtn.addEventListener('click', () => {
    setSelectedFile(null, false);
  });

  previewBtn.addEventListener('click', () => {
    void runPreview();
  });

  accountSelect.addEventListener('change', () => {
    if (currentPreview !== null && !isImporting) void runPreview();
  });

  skipExistingInput.addEventListener('change', () => {
    if (currentPreview !== null && !isImporting) void runPreview();
  });

  fxInput.addEventListener('change', () => {
    if (currentPreview !== null && !isImporting) void runPreview();
  });

  submitBtn.addEventListener('click', () => {
    if (!ctx.company || !mayWrite(ctx) || !currentFile || !currentPreview || isImporting) return;
    const selectedAccountId = Number(accountSelect.value);
    if (!selectedAccountId || Number.isNaN(selectedAccountId)) {
      show(noAccountsNotice, true);
      return;
    }

    const importOptions = buildPdfImportRequestOptions(currentPreview, {
      bankAccountId: selectedAccountId,
      excludedIndices,
      skipExistingMatches: skipExistingInput.checked,
      rawExchangeRate: fxInput.value,
    });

    if (importOptions.transactions !== null && importOptions.transactions.length === 0) {
      setStatus(
        statusEl,
        t(
          'Velg minst en bevegelse før du importerer.',
          'Select at least one transaction before importing.',
        ),
      );
      return;
    }

    const companyId = ctx.company.id;
    isImporting = true;
    requestSeq += 1;
    previewBtn.disabled = true;
    clearBtn.disabled = true;
    updateSubmitButton();
    setStatus(statusEl, '');
    show(unknownAccountEl, false);

    void importBankStatementPdf(companyId, currentFile, importOptions)
      .then(async (result) => {
        if (ctx.company?.id !== companyId) return;
        const added = result.statements.reduce((sum, s) => sum + s.lines_new, 0);
        const known = result.statements.reduce((sum, s) => sum + s.lines_known, 0);
        let text = result.already_imported
          ? t(
              'Denne PDF-filen er importert fra før. Ingenting nytt ble lagret.',
              'This PDF file has already been imported. Nothing new was saved.',
            )
          : t(
              `Importert fra PDF: ${added} nye bevegelser${known > 0 ? `, ${known} fantes fra før` : ''}.`,
              `Imported from PDF: ${added} new transactions${known > 0 ? `, ${known} already existed` : ''}.`,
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
        setSelectedFile(null, false);
        setStatus(statusEl, text, 'ok');
        await Promise.all([ctx.actions.refreshLines(), ctx.actions.refreshStatements()]);
      })
      .catch((error: unknown) => {
        if (ctx.company?.id !== companyId) return;
        if (error instanceof ApiError && error.code === UNKNOWN_STATEMENT_ACCOUNT) {
          unknownAccountText.textContent = formatApiErrorSentence(error.message);
          show(unknownAccountEl, true);
          return;
        }
        setStatus(
          statusEl,
          message(
            error,
            t('Vi fikk ikke importert PDF-kontoutskriften.', 'Could not import the PDF bank statement.'),
          ),
        );
      })
      .finally(() => {
        isImporting = false;
        clearBtn.disabled = false;
        previewBtn.disabled = currentFile === null;
        updateSubmitButton();
      });
  });

  return {
    loadPdfFile(file: File): void {
      if (!ctx.company || !mayWrite(ctx) || isImporting) return;
      setSelectedFile(file, true);
      el('#pdf-import-section').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    },
    syncOnLangChange(): void {
      if (currentPreview !== null) {
        renderPreview(currentPreview);
      } else if (currentFile === null) {
        chosenName.textContent = t('Ingen PDF-fil valgt', 'No PDF file selected');
        updateSubmitButton();
      } else {
        updateSubmitButton();
      }
    },
  };
}
