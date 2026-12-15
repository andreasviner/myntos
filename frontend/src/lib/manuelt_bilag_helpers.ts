import { show } from './dom';
import { kroner, todayIso } from './format';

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
