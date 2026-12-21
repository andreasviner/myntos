/**
 * Extra detected files queue controller (`#extra-card`) for `/tidligere-program/`.
 *
 * Handles auto-detected companion files dropped alongside or instead of a full
 * ledger export: bilag ZIP archives, saldobalanse CSV/Excel, contact/product
 * lists, plain-language sales invoice/expense spreadsheets, and pointers for
 * files belonging on other pages (bank camt.053, EHF, MVA, A-melding).
 */

import {
  ApiError,
  readSaldobalanse,
  type Company,
  type DetectedImportFile,
} from '../api';
import {
  importBilagZip,
  importExpensesSpreadsheet,
  importPartiesCsv,
  importProductsCsv,
  importSalesInvoicesSpreadsheet,
  type ExpenseImportDefaultStatus,
  type SalesInvoiceImportMode,
} from '../api_skatt_ekstra';
import { el, show } from '../dom';
import { fileSize, kroner } from '../format';
import type { Program } from '../programs';
import { canInCompany } from '../session';
import { routeLabel } from '../uploadkind';
import type { SpreadsheetKind } from './spreadsheet_import';

export interface ExtraQueuedFile {
  file: File;
  detected: DetectedImportFile;
  partyDefault: 'kunde' | 'leverandor';
  invoiceMode: SalesInvoiceImportMode;
  expenseStatus: ExpenseImportDefaultStatus;
  statusText: string;
  statusTone: 'ok' | 'error' | '';
  doneLinks: { href: string; label: string }[];
  busy: boolean;
}

export interface ExtraFilesDeps {
  getCompany: () => Company;
  getProgram: () => Program | null;
  fileKey: (file: File) => string;
  onKeptChanged: () => void;
  onOpenInSpreadsheet: (
    kind: SpreadsheetKind,
    file: File,
    opts?: { invoiceMode?: SalesInvoiceImportMode; expenseStatus?: ExpenseImportDefaultStatus },
  ) => void;
}

export interface ExtraFilesController {
  enqueue: (entry: ExtraQueuedFile) => void;
  render: () => void;
}

function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className !== undefined) made.className = className;
  return made;
}

function link(href: string, text: string, className = 'btn btn-ghost'): HTMLAnchorElement {
  const made = node('a', text, className);
  made.href = href;
  return made;
}

function button(text: string, className: string, onClick: () => void): HTMLButtonElement {
  const made = node('button', text, className);
  made.type = 'button';
  made.addEventListener('click', onClick);
  return made;
}

export function mountExtraFiles(deps: ExtraFilesDeps): ExtraFilesController {
  const card = el('#extra-card');
  const body = el<HTMLDivElement>('#extra-body');
  let queue: ExtraQueuedFile[] = [];

  function render(): void {
    show(card, queue.length > 0);
    if (queue.length === 0) {
      body.replaceChildren();
      return;
    }
    const company = deps.getCompany();
    const mayWrite = canInCompany(company, 'ledger:write');
    body.replaceChildren(
      ...queue.map((entry, index) => {
        const route = entry.detected.target_route;
        const wrap = node('div', undefined, 'extra-item');
        const head = node('div', undefined, 'extra-head');
        const title = node('div');
        const badge = node('span', routeLabel(route), 'detect-badge');
        title.append(badge, document.createTextNode(' '), node('strong', entry.file.name));
        title.append(node('span', fileSize(entry.file.size), 'size'));
        head.append(
          title,
          button('Fjern', 'btn btn-ghost btn-small', () => {
            queue = queue.filter((_, i) => i !== index);
            render();
          }),
        );
        wrap.append(head, node('p', entry.detected.summary, 'card-hint'));

        const controls = node('div', undefined, 'extra-controls');
        if (route === 'parties') {
          const select = node('select');
          select.setAttribute('aria-label', 'Standard partstype');
          const optK = node('option', 'Standard: Kunder');
          optK.value = 'kunde';
          const optL = node('option', 'Standard: Leverandører');
          optL.value = 'leverandor';
          select.append(optK, optL);
          select.value = entry.partyDefault;
          select.addEventListener('change', () => {
            entry.partyDefault = select.value === 'leverandor' ? 'leverandor' : 'kunde';
          });
          controls.append(select);
        } else if (route === 'invoices_csv') {
          const select = node('select');
          select.setAttribute('aria-label', 'Hvordan skal fakturaene importeres?');
          const optDraft = node('option', 'Opprett som utkast (anbefalt)');
          optDraft.value = 'utkast';
          const optIssue = node('option', 'Utsted og bokfør direkte');
          optIssue.value = 'utstedt';
          select.append(optDraft, optIssue);
          select.value = entry.invoiceMode;
          select.addEventListener('change', () => {
            entry.invoiceMode = select.value === 'utstedt' ? 'utstedt' : 'utkast';
          });
          controls.append(select);
        } else if (route === 'expenses_csv') {
          const select = node('select');
          select.setAttribute('aria-label', 'Standard status når Status-kolonnen er tom');
          const optPaid = node('option', 'Allerede betalt (bank)');
          optPaid.value = 'betalt';
          const optUnpaid = node('option', 'Ubetalt leverandørfaktura (2400)');
          optUnpaid.value = 'ubetalt';
          select.append(optPaid, optUnpaid);
          select.value = entry.expenseStatus;
          select.addEventListener('change', () => {
            entry.expenseStatus = select.value === 'ubetalt' ? 'ubetalt' : 'betalt';
          });
          controls.append(select);
        }

        if (route === 'saldobalanse') {
          const previewBtn = button('Forhåndsvis linjer', 'btn btn-ghost btn-small', () => {
            void runExtra(entry, true);
          });
          previewBtn.disabled = entry.busy || !mayWrite;
          controls.append(
            previewBtn,
            link('/inngaende-balanse/', 'Åpne Inngående balanse', 'btn btn-primary btn-small'),
          );
        } else if (
          route === 'bilag_zip' ||
          route === 'parties' ||
          route === 'products' ||
          route === 'invoices_csv' ||
          route === 'expenses_csv'
        ) {
          const previewBtn = button('Forhåndsvis', 'btn btn-ghost btn-small', () => {
            void runExtra(entry, true);
          });
          previewBtn.disabled = entry.busy || !mayWrite;
          const importLabel =
            route === 'bilag_zip'
              ? 'Importer og koble vedlegg'
              : route === 'parties'
                ? 'Importer kontakter'
                : route === 'products'
                  ? 'Importer produkter'
                  : route === 'invoices_csv'
                    ? 'Importer salgsfakturaer'
                    : 'Importer utgifter';
          const importBtn = button(importLabel, 'btn btn-primary btn-small', () => {
            void runExtra(entry, false);
          });
          importBtn.disabled = entry.busy || !mayWrite;
          controls.append(previewBtn, importBtn);
          if (route === 'invoices_csv' || route === 'expenses_csv') {
            const openBtn = button('Åpne i tabellvisning', 'btn btn-ghost btn-small', () => {
              deps.onOpenInSpreadsheet(route === 'invoices_csv' ? 'invoices' : 'expenses', entry.file, {
                invoiceMode: entry.invoiceMode,
                expenseStatus: entry.expenseStatus,
              });
            });
            openBtn.disabled = entry.busy || !mayWrite;
            controls.append(openBtn);
          }
        }
        wrap.append(controls);

        if (entry.statusText) {
          const st = node('p', entry.statusText, 'status extra-result');
          if (entry.statusTone) st.dataset.tone = entry.statusTone;
          wrap.append(st);
        }
        if (entry.doneLinks.length > 0) {
          const linkRow = node('div', undefined, 'extra-links');
          for (const item of entry.doneLinks) {
            linkRow.append(link(item.href, item.label, 'btn btn-ghost btn-small'));
          }
          wrap.append(linkRow);
        }
        return wrap;
      }),
    );
  }

  async function runExtra(entry: ExtraQueuedFile, dryRun: boolean): Promise<void> {
    const company = deps.getCompany();
    if (!canInCompany(company, 'ledger:write')) return;
    entry.busy = true;
    entry.statusText = dryRun ? 'Forhåndsviser …' : 'Importerer …';
    entry.statusTone = '';
    entry.doneLinks = [];
    render();
    try {
      const route = entry.detected.target_route;
      if (route === 'bilag_zip') {
        const res = await importBilagZip(company.id, entry.file, {
          software: entry.detected.program_name ?? deps.getProgram()?.name ?? undefined,
          dryRun,
        });
        entry.statusText = dryRun
          ? `Forhåndsvisning (${res.total_files} filer): ${res.matched_count} matcher eksisterende bilag, ` +
            `${res.archived_unmatched_count} lagres i dokumentarkivet, ${res.skipped_count} hoppes over.`
          : `Ferdig (${res.total_files} filer): ${res.matched_count} lagt på bilag, ` +
            `${res.archived_unmatched_count} arkivert i dokumentarkivet, ${res.skipped_count} hoppet over.`;
        entry.statusTone = 'ok';
        if (!dryRun && res.archived_unmatched_count > 0) deps.onKeptChanged();
      } else if (route === 'parties') {
        const res = await importPartiesCsv(company.id, entry.file, {
          defaultType: entry.partyDefault,
          dryRun,
        });
        entry.statusText = dryRun
          ? `Forhåndsvisning (${res.total_rows} rader): ${res.valid_rows} klare, ${res.skipped_count} duplikater, ${res.error_count} feil.`
          : `Ferdig (${res.total_rows} rader): ${res.created_count} opprettet, ${res.skipped_count} duplikater, ${res.error_count} feil.`;
        entry.statusTone = res.error_count > 0 ? 'error' : 'ok';
      } else if (route === 'products') {
        const res = await importProductsCsv(company.id, entry.file, dryRun);
        entry.statusText = dryRun
          ? `Forhåndsvisning (${res.total_rows} rader): ${res.valid_rows} klare, ${res.skipped_count} duplikater, ${res.error_count} feil.`
          : `Ferdig (${res.total_rows} rader): ${res.created_count} opprettet, ${res.skipped_count} duplikater, ${res.error_count} feil.`;
        entry.statusTone = res.error_count > 0 ? 'error' : 'ok';
      } else if (route === 'invoices_csv') {
        const res = await importSalesInvoicesSpreadsheet(company.id, entry.file, {
          mode: entry.invoiceMode,
          createMissingParties: true,
          registerPayments: false,
          dryRun,
        });
        entry.statusText = dryRun
          ? `Forhåndsvisning (${res.total_invoices} fakturaer): ${res.valid_count} klare, ${res.error_count} feil. Samlet beløp ${kroner(res.total_gross)}.`
          : `Ferdig (${res.total_invoices} fakturaer): ${res.created_count} importert (${res.issued_count} utstedt), ${res.error_count} feil.`;
        entry.statusTone = res.error_count > 0 ? 'error' : 'ok';
        if (!dryRun && res.created_count > 0) {
          entry.doneLinks = [{ href: '/faktura/', label: 'Åpne Faktura' }];
        }
      } else if (route === 'expenses_csv') {
        const res = await importExpensesSpreadsheet(company.id, entry.file, {
          defaultStatus: entry.expenseStatus,
          createMissingParties: true,
          dryRun,
        });
        entry.statusText = dryRun
          ? `Forhåndsvisning (${res.total_rows} rader): ${res.valid_count} klare, ${res.error_count} feil. Samlet beløp ${kroner(res.total_gross)}.`
          : `Ferdig (${res.total_rows} rader): ${res.booked_paid_count} bokført betalt, ${res.registered_unpaid_count} ubetalt på 2400, ${res.error_count} feil.`;
        entry.statusTone = res.error_count > 0 ? 'error' : 'ok';
        if (!dryRun) {
          const links: { href: string; label: string }[] = [];
          if (res.booked_paid_count > 0) links.push({ href: '/kontantstrom/', label: 'Åpne Betalinger' });
          if (res.registered_unpaid_count > 0) {
            links.push({ href: '/leverandorfaktura/', label: 'Åpne Leverandørfakturaer' });
          }
          entry.doneLinks = links;
        }
      } else if (route === 'saldobalanse') {
        const review = await readSaldobalanse(company.id, entry.file);
        const errors = review.findings.filter((f) => f.severity === 'feil');
        entry.statusText =
          `Leste ${review.lines.length} kontoer (debet ${kroner(review.total_debit)}, kredit ${kroner(review.total_credit)}). ` +
          (errors.length > 0
            ? `${errors.length} funn å rette før føring: ${errors[0].message}`
            : 'Balanserer. Åpne Inngående balanse for å kontrollere og føre.');
        entry.statusTone = errors.length > 0 ? 'error' : 'ok';
      }
    } catch (error: unknown) {
      entry.statusText = error instanceof ApiError ? error.message : 'Handlingen feilet.';
      entry.statusTone = 'error';
    } finally {
      entry.busy = false;
      render();
    }
  }

  return {
    enqueue(entry: ExtraQueuedFile): void {
      if (!queue.some((existing) => deps.fileKey(existing.file) === deps.fileKey(entry.file))) {
        queue.push(entry);
      }
    },
    render,
  };
}
