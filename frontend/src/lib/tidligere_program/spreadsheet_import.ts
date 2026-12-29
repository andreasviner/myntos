/**
 * Spreadsheet import card controller for `/tidligere-program/`.
 *
 * Handles plain-language Excel/CSV import of sales invoices and expenses
 * (template download, preview table rendering, and final import).
 */

import { ApiError, type Company } from '../api';
import {
  downloadExpensesTemplate,
  downloadSalesInvoicesTemplate,
  importExpensesSpreadsheet,
  importSalesInvoicesSpreadsheet,
  type ExpenseImportDefaultStatus,
  type ExpenseSpreadsheetImportResponse,
  type SalesInvoiceImportMode,
  type SalesInvoiceSpreadsheetImportResponse,
} from '../api_skatt_ekstra';
import { createRequestSequence } from '../async_guards';
import { createLink as link, createNode as node, el, setStatus, show, triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';
import { fileSize, formatDecimalInput, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';

/** Matches backend `MAX_SPREADSHEET_BYTES` (5 MiB). */
const MAX_SPREADSHEET_BYTES = 5 * 1024 * 1024;

export type SpreadsheetKind = 'invoices' | 'expenses';

export interface SpreadsheetImportController {
  loadFile: (
    kind: SpreadsheetKind,
    file: File,
    opts?: { invoiceMode?: SalesInvoiceImportMode; expenseStatus?: ExpenseImportDefaultStatus },
  ) => void;
}

function formatMoney(amount: string, currency: string): string {
  if (currency === 'NOK') return kroner(amount);
  const formatted = formatDecimalInput(amount, { group: true, minFractionDigitsIfNonInteger: 2 });
  return `${formatted || amount} ${currency}`;
}

export function mountSpreadsheetImport(getCompany: () => Company): SpreadsheetImportController {
  const sheetFileInput = el<HTMLInputElement>('#spreadsheet-file');
  const sheetFileHint = el<HTMLSpanElement>('#spreadsheet-file-hint');
  const sheetPicked = el<HTMLParagraphElement>('#spreadsheet-picked');
  const sheetTemplateBtn = el<HTMLButtonElement>('#spreadsheet-template-btn');
  const sheetInvoiceOpts = el<HTMLDivElement>('#spreadsheet-invoice-opts');
  const sheetExpenseOpts = el<HTMLDivElement>('#spreadsheet-expense-opts');
  const sheetInvoiceMode = el<HTMLSelectElement>('#spreadsheet-invoice-mode');
  const sheetInvoiceCreateParties = el<HTMLInputElement>('#spreadsheet-invoice-create-parties');
  const sheetInvoicePayWrap = el<HTMLLabelElement>('#spreadsheet-invoice-pay-wrap');
  const sheetInvoiceRegisterPay = el<HTMLInputElement>('#spreadsheet-invoice-register-payments');
  const sheetExpenseStatus = el<HTMLSelectElement>('#spreadsheet-expense-status');
  const sheetExpenseCategory = el<HTMLSelectElement>('#spreadsheet-expense-category');
  const sheetExpenseCreateParties = el<HTMLInputElement>('#spreadsheet-expense-create-parties');
  const sheetPreviewBtn = el<HTMLButtonElement>('#spreadsheet-preview-btn');
  const sheetImportBtn = el<HTMLButtonElement>('#spreadsheet-import-btn');
  const sheetStatus = el<HTMLParagraphElement>('#spreadsheet-status');
  const sheetResult = el<HTMLDivElement>('#spreadsheet-result');

  let spreadsheetKind: SpreadsheetKind = 'invoices';
  let spreadsheetFile: File | null = null;
  let spreadsheetPreviewReady = false;
  let importBusy = false;
  const previewSeq = createRequestSequence();

  function invalidateSpreadsheetPreview(): void {
    previewSeq.invalidate();
    spreadsheetPreviewReady = false;
    show(sheetImportBtn, false);
    sheetResult.replaceChildren();
    setStatus(sheetStatus, '');
  }

  function syncSpreadsheetKindUI(): void {
    const isInvoices = spreadsheetKind === 'invoices';
    for (const tab of document.querySelectorAll<HTMLLabelElement>('#spreadsheet-card .sheet-tab')) {
      const radio = tab.querySelector<HTMLInputElement>('input[type="radio"]');
      const active = radio?.value === spreadsheetKind;
      tab.dataset.active = String(active);
      if (radio !== null) radio.checked = active;
    }
    show(sheetInvoiceOpts, isInvoices);
    show(sheetExpenseOpts, !isInvoices);
    show(sheetInvoicePayWrap, isInvoices && sheetInvoiceMode.value === 'utstedt');
    sheetTemplateBtn.textContent = isInvoices
      ? 'Last ned mal for salgsfakturaer (.csv)'
      : 'Last ned mal for utgifter (.csv)';
    sheetFileHint.textContent = isInvoices
      ? 'Støtter kolonner som Fakturanr, Kunde, Orgnr, Fakturadato, Forfallsdato, Beskrivelse, ' +
        'Antall, Enhetspris eller Beløp inkl. mva, MVA og Betalt_dato. Rader med samme fakturanr ' +
        'samles på samme faktura.'
      : 'Støtter kolonner som Dato, Forfallsdato, Fakturanr, Leverandør, Kategori (eller kontonr), ' +
        'Beskrivelse, Beløp, MVA og Status (betalt/ubetalt).';
    if (spreadsheetFile !== null) {
      sheetPicked.textContent = `Valgt fil: ${spreadsheetFile.name} (${fileSize(spreadsheetFile.size)})`;
      show(sheetPicked, true);
    } else {
      sheetPicked.textContent = '';
      show(sheetPicked, false);
    }
  }

  function renderInvoiceSpreadsheetResult(res: SalesInvoiceSpreadsheetImportResponse): void {
    sheetResult.replaceChildren();
    const summaryBar = node('div', undefined, 'sheet-summary');
    summaryBar.append(
      node('span', `Fakturaer: ${res.total_invoices} (${res.valid_count} klare, ${res.error_count} feil)`),
      node('span', `Netto: ${kroner(res.total_net)}`),
      node('span', `MVA: ${kroner(res.total_vat)}`),
      node('span', `Totalt: ${kroner(res.total_gross)}`),
    );
    sheetResult.append(summaryBar);

    const wrap = node('div', undefined, 'table-scroll');
    const table = node('table', undefined, 'sheet-table');
    const thead = node('thead');
    const headRow = node('tr');
    for (const [label, numeric] of [
      ['Ref', false],
      ['Kunde', false],
      ['Dato', false],
      ['Linjer', true],
      ['Netto', true],
      ['MVA', true],
      ['Totalt', true],
      ['Status', false],
    ] as const) {
      headRow.append(node('th', label, numeric ? 'num' : undefined));
    }
    thead.append(headRow);

    const tbody = node('tbody');
    for (const inv of res.invoices) {
      const tr = node('tr');
      if (inv.status === 'error') tr.dataset.error = 'true';
      const custCell = node('td', inv.customer_name || '–');
      if (inv.party_action === 'will_create' || inv.party_action === 'created') {
        custCell.append(node('span', 'Ny kunde', 'sheet-badge'));
      }
      const statusCell = node('td');
      const statusBadge = node(
        'span',
        inv.status === 'error'
          ? 'Feil'
          : inv.status === 'issued_and_paid'
            ? 'Utstedt og betalt'
            : inv.status === 'issued'
              ? 'Utstedt'
              : inv.status === 'draft_created'
                ? 'Utkast opprettet'
                : 'Klar',
        'sheet-badge sheet-badge-lead',
      );
      if (inv.status === 'error') statusBadge.dataset.tone = 'error';
      statusCell.append(statusBadge, document.createTextNode(inv.message));

      tr.append(
        node('td', inv.document_number ?? inv.invoice_ref),
        custCell,
        node('td', inv.invoice_date ? isoDate(inv.invoice_date) : '–'),
        node('td', String(inv.line_count), 'num'),
        node('td', formatMoney(inv.net_total, inv.currency), 'num'),
        node('td', formatMoney(inv.vat_total, inv.currency), 'num'),
        node('td', formatMoney(inv.gross_total, inv.currency), 'num'),
        statusCell,
      );
      tbody.append(tr);
    }

    const tfoot = node('tfoot');
    const footRow = node('tr');
    footRow.append(
      node('td', 'Sum'),
      node('td', ''),
      node('td', ''),
      node('td', ''),
      node('td', kroner(res.total_net), 'num'),
      node('td', kroner(res.total_vat), 'num'),
      node('td', kroner(res.total_gross), 'num'),
      node('td', ''),
    );
    tfoot.append(footRow);

    table.append(thead, tbody, tfoot);
    wrap.append(table);
    sheetResult.append(wrap);

    if (!res.dry_run && res.created_count > 0) {
      const links = node('div', undefined, 'links');
      links.append(link('/faktura/', 'Åpne Faktura', 'btn btn-primary'));
      if (res.payments_recorded_count > 0) {
        links.append(link('/kontantstrom/', 'Åpne Betalinger', 'btn btn-ghost'));
      }
      sheetResult.append(links);
    }
  }

  function renderExpenseSpreadsheetResult(res: ExpenseSpreadsheetImportResponse): void {
    sheetResult.replaceChildren();
    const summaryBar = node('div', undefined, 'sheet-summary');
    summaryBar.append(
      node('span', `Rader: ${res.total_rows} (${res.valid_count} klare, ${res.error_count} feil)`),
      node('span', `Netto: ${kroner(res.total_net)}`),
      node('span', `MVA: ${kroner(res.total_vat)}`),
      node('span', `Brutto: ${kroner(res.total_gross)}`),
    );
    sheetResult.append(summaryBar);

    const wrap = node('div', undefined, 'table-scroll');
    const table = node('table', undefined, 'sheet-table');
    const thead = node('thead');
    const headRow = node('tr');
    for (const [label, numeric] of [
      ['Rad', true],
      ['Dato', false],
      ['Leverandør', false],
      ['Beskrivelse', false],
      ['Kategori', false],
      ['MVA-kode', false],
      ['Netto', true],
      ['MVA', true],
      ['Brutto', true],
      ['Type', false],
      ['Status', false],
    ] as const) {
      headRow.append(node('th', label, numeric ? 'num' : undefined));
    }
    thead.append(headRow);

    const tbody = node('tbody');
    for (const row of res.rows) {
      const tr = node('tr');
      if (row.status === 'error') tr.dataset.error = 'true';
      const suppCell = node('td', row.supplier_name || '–');
      if (row.party_action === 'will_create' || row.party_action === 'created') {
        suppCell.append(node('span', 'Ny leverandør', 'sheet-badge'));
      }
      const modeCell = node('td');
      const modeBadge = node(
        'span',
        row.payment_mode === 'betalt' ? 'Betalt' : 'Ubetalt (2400)',
        'sheet-badge sheet-badge-lead',
      );
      if (row.payment_mode === 'ubetalt') modeBadge.dataset.tone = 'warn';
      modeCell.append(modeBadge);

      const statusCell = node('td');
      const statusBadge = node(
        'span',
        row.status === 'error'
          ? 'Feil'
          : row.status === 'booked_paid'
            ? 'Bokført'
            : row.status === 'registered_unpaid'
              ? 'Registrert (2400)'
              : 'Klar',
        'sheet-badge sheet-badge-lead',
      );
      if (row.status === 'error') statusBadge.dataset.tone = 'error';
      statusCell.append(statusBadge, document.createTextNode(row.message));

      tr.append(
        node('td', String(row.row_number), 'num'),
        node('td', row.expense_date ? isoDate(row.expense_date) : '–'),
        suppCell,
        node('td', row.description || '–'),
        node('td', `${row.category_label} (${row.account_number})`),
        node('td', row.tax_code),
        node('td', formatMoney(row.net_amount, row.currency), 'num'),
        node('td', formatMoney(row.vat_amount, row.currency), 'num'),
        node('td', formatMoney(row.gross_amount, row.currency), 'num'),
        modeCell,
        statusCell,
      );
      tbody.append(tr);
    }

    const tfoot = node('tfoot');
    const footRow = node('tr');
    footRow.append(
      node('td', 'Sum'),
      node('td', ''),
      node('td', ''),
      node('td', ''),
      node('td', ''),
      node('td', ''),
      node('td', kroner(res.total_net), 'num'),
      node('td', kroner(res.total_vat), 'num'),
      node('td', kroner(res.total_gross), 'num'),
      node('td', ''),
      node('td', ''),
    );
    tfoot.append(footRow);

    table.append(thead, tbody, tfoot);
    wrap.append(table);
    sheetResult.append(wrap);

    if (!res.dry_run && (res.booked_paid_count > 0 || res.registered_unpaid_count > 0)) {
      const links = node('div', undefined, 'links');
      if (res.booked_paid_count > 0) {
        links.append(link('/kontantstrom/', 'Åpne Betalinger', 'btn btn-primary'));
      }
      if (res.registered_unpaid_count > 0) {
        links.append(
          link(
            '/leverandorfaktura/',
            'Åpne Leverandørfakturaer',
            res.booked_paid_count > 0 ? 'btn btn-ghost' : 'btn btn-primary',
          ),
        );
      }
      sheetResult.append(links);
    }
  }

  async function runSpreadsheetImport(dryRun: boolean): Promise<void> {
    const company = getCompany();
    if (!canInCompany(company, 'ledger:write') || importBusy) return;
    if (spreadsheetFile === null) {
      setStatus(sheetStatus, 'Velg en Excel- eller CSV-fil først.');
      return;
    }
    if (spreadsheetFile.size > MAX_SPREADSHEET_BYTES) {
      setStatus(
        sheetStatus,
        t(
          'Filen er større enn 5 MB. Del den opp i mindre filer før du laster opp.',
          'The file exceeds 5 MB. Split it into smaller files before uploading.',
        ),
      );
      return;
    }
    const ticket = previewSeq.next();
    const chosenFile = spreadsheetFile;
    const chosenKind = spreadsheetKind;
    if (!dryRun) importBusy = true;
    sheetPreviewBtn.disabled = true;
    sheetImportBtn.disabled = true;
    setStatus(sheetStatus, dryRun ? 'Forhåndsviser …' : 'Importerer …');
    try {
      if (chosenKind === 'invoices') {
        const mode = sheetInvoiceMode.value === 'utstedt' ? 'utstedt' : 'utkast';
        const res = await importSalesInvoicesSpreadsheet(company.id, chosenFile, {
          mode,
          createMissingParties: sheetInvoiceCreateParties.checked,
          registerPayments: mode === 'utstedt' && sheetInvoiceRegisterPay.checked,
          dryRun,
        });
        if (!previewSeq.isCurrent(ticket)) return;
        renderInvoiceSpreadsheetResult(res);
        if (dryRun) {
          spreadsheetPreviewReady = res.valid_count > 0;
          show(sheetImportBtn, spreadsheetPreviewReady);
          sheetImportBtn.textContent =
            mode === 'utstedt'
              ? `Utsted og bokfør ${res.valid_count} ${res.valid_count === 1 ? 'faktura' : 'fakturaer'}`
              : `Importer ${res.valid_count} fakturautkast`;
          setStatus(
            sheetStatus,
            res.valid_count > 0
              ? `Forhåndsvisning klar: ${res.valid_count} av ${res.total_invoices} fakturaer kan importeres (${res.error_count} feil).`
              : `Ingen fakturaer kunne importeres (${res.error_count} feil). Rett feilene i filen og prøv igjen.`,
            res.error_count > 0 ? 'error' : 'ok',
          );
        } else {
          spreadsheetPreviewReady = false;
          show(sheetImportBtn, false);
          setStatus(
            sheetStatus,
            mode === 'utstedt'
              ? `Importert ${res.issued_count} utstedte fakturaer (${res.payments_recorded_count} innbetalinger registrert, ${res.error_count} feil).`
              : `Opprettet ${res.created_count} fakturautkast (${res.error_count} feil).`,
            res.error_count > 0 ? 'error' : 'ok',
          );
        }
      } else {
        const defaultStatus = sheetExpenseStatus.value === 'ubetalt' ? 'ubetalt' : 'betalt';
        const res = await importExpensesSpreadsheet(company.id, chosenFile, {
          defaultStatus,
          defaultCategory: sheetExpenseCategory.value || 'annen_kostnad',
          createMissingParties: sheetExpenseCreateParties.checked,
          dryRun,
        });
        if (!previewSeq.isCurrent(ticket)) return;
        renderExpenseSpreadsheetResult(res);
        if (dryRun) {
          spreadsheetPreviewReady = res.valid_count > 0;
          show(sheetImportBtn, spreadsheetPreviewReady);
          sheetImportBtn.textContent = `Importer ${res.valid_count} ${res.valid_count === 1 ? 'utgift' : 'utgifter'}`;
          setStatus(
            sheetStatus,
            res.valid_count > 0
              ? `Forhåndsvisning klar: ${res.valid_count} av ${res.total_rows} rader kan importeres (${res.error_count} feil).`
              : `Ingen utgifter kunne importeres (${res.error_count} feil). Rett feilene i filen og prøv igjen.`,
            res.error_count > 0 ? 'error' : 'ok',
          );
        } else {
          spreadsheetPreviewReady = false;
          show(sheetImportBtn, false);
          setStatus(
            sheetStatus,
            `Importert ${res.booked_paid_count} betalte utgifter og ${res.registered_unpaid_count} ubetalte leverandørfakturaer (${res.error_count} feil).`,
            res.error_count > 0 ? 'error' : 'ok',
          );
        }
      }
    } catch (error: unknown) {
      if (!previewSeq.isCurrent(ticket)) return;
      spreadsheetPreviewReady = false;
      show(sheetImportBtn, false);
      sheetResult.replaceChildren();
      setStatus(sheetStatus, error instanceof ApiError ? error.message : 'Kunne ikke lese regnearket.');
    } finally {
      if (!dryRun) importBusy = false;
      if (previewSeq.isCurrent(ticket)) {
        sheetPreviewBtn.disabled = false;
        sheetImportBtn.disabled = !spreadsheetPreviewReady;
      } else {
        sheetPreviewBtn.disabled = false;
        sheetImportBtn.disabled = true;
      }
    }
  }

  for (const radio of document.querySelectorAll<HTMLInputElement>(
    '#spreadsheet-card input[name="spreadsheet-kind"]',
  )) {
    radio.addEventListener('change', () => {
      if (!radio.checked) return;
      spreadsheetKind = radio.value === 'expenses' ? 'expenses' : 'invoices';
      spreadsheetFile = null;
      sheetFileInput.value = '';
      syncSpreadsheetKindUI();
      invalidateSpreadsheetPreview();
    });
  }

  sheetFileInput.addEventListener('change', () => {
    spreadsheetFile = sheetFileInput.files?.[0] ?? null;
    syncSpreadsheetKindUI();
    invalidateSpreadsheetPreview();
  });

  for (const control of [
    sheetInvoiceMode,
    sheetInvoiceCreateParties,
    sheetInvoiceRegisterPay,
    sheetExpenseStatus,
    sheetExpenseCategory,
    sheetExpenseCreateParties,
  ]) {
    control.addEventListener('change', () => {
      syncSpreadsheetKindUI();
      invalidateSpreadsheetPreview();
    });
  }

  sheetTemplateBtn.addEventListener('click', () => {
    const company = getCompany();
    if (!canInCompany(company, 'ledger:read')) return;
    sheetTemplateBtn.disabled = true;
    const isInvoices = spreadsheetKind === 'invoices';
    void (isInvoices
      ? downloadSalesInvoicesTemplate(company.id)
      : downloadExpensesTemplate(company.id)
    )
      .then((blob) => {
        const filename = isInvoices
          ? 'myntos-mal-salgsfakturaer.csv'
          : 'myntos-mal-utgifter.csv';
        triggerBlobDownload(blob, sanitizeDownloadFilename(filename, 'myntos-mal.csv'));
      })
      .catch((error: unknown) => {
        setStatus(
          sheetStatus,
          error instanceof ApiError ? error.message : 'Kunne ikke laste ned malen.',
        );
      })
      .finally(() => {
        sheetTemplateBtn.disabled = false;
      });
  });

  el<HTMLFormElement>('#spreadsheet-form').addEventListener('submit', (event) => {
    event.preventDefault();
    void runSpreadsheetImport(true);
  });

  sheetImportBtn.addEventListener('click', () => {
    if (!spreadsheetPreviewReady) return;
    void runSpreadsheetImport(false);
  });

  syncSpreadsheetKindUI();

  return {
    loadFile(kind, file, opts) {
      spreadsheetKind = kind;
      spreadsheetFile = file;
      sheetFileInput.value = '';
      if (opts?.invoiceMode) sheetInvoiceMode.value = opts.invoiceMode;
      if (opts?.expenseStatus) sheetExpenseStatus.value = opts.expenseStatus;
      syncSpreadsheetKindUI();
      invalidateSpreadsheetPreview();
      el('#spreadsheet-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
      void runSpreadsheetImport(true);
    },
  };
}
