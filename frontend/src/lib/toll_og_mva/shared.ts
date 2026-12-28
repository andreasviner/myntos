/** What the customs modules on `/toll-og-mva/` share: the page's state and small helpers. */

import { ApiError, type Company } from '../api';
import type { CustomsImportRow } from '../api_skatt_ekstra';
import { kroner } from '../format';
import { importRowBreakdown, importRowNote } from './customs_basis';

/** Read afresh on every use, because the year and the company can change under a module. */
export interface CustomsContext {
  company: () => Company;
  year: () => number;
  mayWrite: () => boolean;
}

export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export function customsImportRowBadge(status: string): { label: string; className: string } {
  switch (status) {
    case 'imported':
      return { label: 'Importert', className: 'badge badge-ok' };
    case 'preview':
      return { label: 'Klar for import', className: 'badge badge-ok' };
    case 'skipped_duplicate':
      return { label: 'Duplikat', className: 'badge' };
    case 'skipped_export':
      return { label: 'Utførsel (hoppet over)', className: 'badge' };
    case 'skipped_correction':
      return { label: 'Omberegning (hoppet over)', className: 'badge badge-warn' };
    case 'skipped_other':
      return { label: 'Hoppet over', className: 'badge' };
    case 'error':
      return { label: 'Feilet', className: 'badge badge-danger' };
    default:
      return { label: status, className: 'badge' };
  }
}

export function importRowBadge(row: CustomsImportRow): HTMLElement {
  const info = customsImportRowBadge(row.status);
  const badge = document.createElement('span');
  badge.className = info.className;
  badge.textContent = info.label;
  return badge;
}

/** The row's own message as a muted line, or `null` when the badge says it all. */
export function importRowDetail(row: CustomsImportRow): HTMLElement | null {
  const note = importRowNote(row);
  if (note === '') return null;
  const detail = document.createElement('span');
  detail.className = 'row-detail';
  detail.textContent = note;
  return detail;
}

/** An amount with how it was made up under it. An unknown amount is a dash. */
export function basisCell(basis: string | null, breakdown: string): HTMLTableCellElement {
  const cell = document.createElement('td');
  cell.className = 'num';
  cell.textContent = basis === null ? '–' : kroner(basis);
  if (breakdown !== '') {
    const line = document.createElement('span');
    line.className = 'toll-breakdown';
    line.textContent = breakdown;
    cell.append(line);
  }
  return cell;
}

export function importRowBasisCell(row: CustomsImportRow): HTMLTableCellElement {
  return basisCell(row.vat_basis_nok, importRowBreakdown(row));
}
