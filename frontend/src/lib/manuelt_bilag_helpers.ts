import type { ManualLine, ManualVoucher } from './api';
import { show } from './dom';
import { kroner, todayIso } from './format';
import { t } from './i18n';

/** Build one plain table cell, right-aligned when ``numeric`` is true. */
export function tableCell(text: string, numeric = false): HTMLTableCellElement {
  const td = document.createElement('td');
  td.textContent = text;
  if (numeric) td.className = 'num';
  return td;
}

/** Format a non-zero decimal string as kroner, or empty string for zero. */
export function formatNonZeroAmount(value: string): string {
  return Number(value) === 0 ? '' : kroner(value);
}

/** Format an editable numeric field value with Norwegian decimal comma, blank for zero. */
export function formatTypedAmount(value: string | undefined): string {
  return value !== undefined && Number(value) !== 0 ? value.replace('.', ',') : '';
}

/** Populate an HTML list element with plain text items and toggle its visibility. */
export function renderMessageList(target: HTMLElement, messages: string[]): void {
  target.replaceChildren(
    ...messages.map((message) => {
      const item = document.createElement('li');
      item.textContent = message;
      return item;
    }),
  );
  show(target, messages.length > 0);
}

/** Create one text input for a manual voucher line row. */
export function createLineInput(
  className: string,
  value: string,
  label: string,
): HTMLInputElement {
  const node = document.createElement('input');
  node.type = 'text';
  node.className = className;
  node.value = value;
  node.setAttribute('aria-label', label);
  if (className === 'debit' || className === 'credit') node.inputMode = 'decimal';
  if (className === 'account') {
    node.setAttribute('list', 'accounts');
    node.maxLength = 32;
  }
  if (className === 'description') node.maxLength = 255;
  return node;
}

/** Default voucher date for ``year``: today in the current calendar year, else Dec 31. */
export function defaultManualVoucherDate(year: number): string {
  const today = todayIso();
  return today.startsWith(`${year}-`) ? today : `${year}-12-31`;
}

/** Clamp the initial selected year up to the company's first open financial year when needed. */
export function resolveInitialFinancialYear(
  currentYear: number,
  firstFinancialYear: number | null | undefined,
): number {
  if (firstFinancialYear != null && currentYear < firstFinancialYear) {
    return firstFinancialYear;
  }
  return currentYear;
}

/** Format an account number and description for a manual voucher line. */
export function formatManualAccountText(line: ManualLine): string {
  if (line.account_number === '') return t('(mangler konto)', '(missing account)');
  return `${line.account_number} ${line.account_description ?? t('(ukjent konto)', '(unknown account)')}`;
}

/** Describe reversal and correction links for one manual voucher in a year list. */
export function manualVoucherLinkText(
  entry: ManualVoucher,
  entries: readonly ManualVoucher[],
): string {
  const numberOf = (id: number | null): string => {
    if (id === null) return '';
    const found = entries.find((item) => item.id === id);
    return found === undefined
      ? t('et bilag i et annet år', 'a voucher in another year')
      : t(`bilag ${found.voucher_no}`, `voucher ${found.voucher_no}`);
  };
  if (entry.is_reversal) {
    const ref = numberOf(entry.reverses_id);
    return t(`Reverserer ${ref}.`, `Reverses ${ref}.`);
  }
  const parts: string[] = [];
  if (entry.corrects_id !== null) {
    const ref = numberOf(entry.corrects_id);
    parts.push(t(`Retter ${ref}.`, `Corrects ${ref}.`));
  }
  if (entry.corrected_by_id !== null) {
    const ref = numberOf(entry.corrected_by_id);
    parts.push(t(`Rettet med ${ref}.`, `Corrected by ${ref}.`));
  } else if (entry.reversed_by_id !== null) {
    const ref = numberOf(entry.reversed_by_id);
    parts.push(t(`Reversert med ${ref}.`, `Reversed by ${ref}.`));
  }
  return parts.join(' ');
}

/** Render the posted debit/credit table for one manual voucher. */
export function buildManualEntryTable(entry: ManualVoucher): HTMLTableElement {
  const table = document.createElement('table');
  const head = document.createElement('tr');
  for (const [text, numeric] of [
    [t('Konto', 'Account'), false],
    [t('Tekst', 'Text'), false],
    [t('Kunde/leverandør', 'Customer/supplier'), false],
    [t('Debet', 'Debit'), true],
    [t('Kredit', 'Credit'), true],
  ] as const) {
    const th = document.createElement('th');
    th.textContent = text;
    if (numeric) th.className = 'num';
    head.append(th);
  }
  const thead = document.createElement('thead');
  thead.append(head);
  const body = document.createElement('tbody');
  for (const line of entry.lines) {
    const tr = document.createElement('tr');
    tr.append(
      tableCell(formatManualAccountText(line)),
      tableCell(line.description),
      tableCell(line.party_name ?? ''),
      tableCell(formatNonZeroAmount(line.debit), true),
      tableCell(formatNonZeroAmount(line.credit), true),
    );
    body.append(tr);
  }
  table.append(thead, body);
  return table;
}
