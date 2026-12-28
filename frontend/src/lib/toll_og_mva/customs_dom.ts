/** The small pieces the lines under a declaration on `/toll-og-mva/` are built from. */

import type { CustomsDeclaration } from '../api_skatt_ekstra';

/** The columns in the table of declarations, which a line under one of them spans. */
const COLUMNS = 8;

export function button(label: string, tone: 'soft' | 'ghost'): HTMLButtonElement {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = `btn btn-${tone} btn-small`;
  node.textContent = label;
  return node;
}

export function paragraph(className: string, text: string): HTMLParagraphElement {
  const node = document.createElement('p');
  node.className = className;
  node.textContent = text;
  return node;
}

/** The empty status line of a question, filled with `setStatus`. */
export function statusLine(): HTMLParagraphElement {
  const node = paragraph('status', '');
  node.hidden = true;
  return node;
}

function field(label: string, control: HTMLElement, hint: string): HTMLElement {
  const node = document.createElement('label');
  node.className = 'field';
  const caption = document.createElement('span');
  caption.textContent = label;
  node.append(caption, control);
  if (hint !== '') {
    const help = document.createElement('span');
    help.className = 'field-hint';
    help.textContent = hint;
    node.append(help);
  }
  return node;
}

export function amountField(
  label: string,
  value: string,
  hint: string,
): [HTMLElement, HTMLInputElement] {
  const [node, input] = textField(label, value, hint);
  input.inputMode = 'decimal';
  return [node, input];
}

export function textField(
  label: string,
  value: string,
  hint = '',
): [HTMLElement, HTMLInputElement] {
  const input = document.createElement('input');
  input.type = 'text';
  input.value = value;
  return [field(label, input, hint), input];
}

export function selectField(label: string): [HTMLElement, HTMLSelectElement] {
  const select = document.createElement('select');
  return [field(label, select, ''), select];
}

export function option(value: string, label: string): HTMLOptionElement {
  const node = document.createElement('option');
  node.value = value;
  node.textContent = label;
  return node;
}

export function buttonRow(...buttons: HTMLElement[]): HTMLElement {
  const row = document.createElement('div');
  row.className = 'toll-ask-buttons';
  row.append(...buttons);
  return row;
}

/** A field and its buttons on one line, sent with Enter as well as a press. */
export function inlineForm(...parts: HTMLElement[]): HTMLFormElement {
  const form = document.createElement('form');
  form.className = 'toll-ask-inline';
  form.noValidate = true;
  form.append(...parts);
  return form;
}

/**
 * A line under a declaration, as wide as what is visible of the table.
 *
 * `linje` is a question or a form that opens and closes, `merknad` stays for as long
 * as what it says is true.
 */
export function lineUnder(
  item: CustomsDeclaration,
  content: HTMLElement[],
  kind: 'linje' | 'merknad' = 'linje',
): HTMLTableRowElement {
  const row = document.createElement('tr');
  row.className = 'detail-row';
  row.id = `toll-${kind}-${item.id}`;
  const cell = document.createElement('td');
  cell.colSpan = COLUMNS;
  const box = document.createElement('div');
  box.className = 'toll-ask';
  box.append(...content);
  cell.append(box);
  row.append(cell);
  return row;
}

/** Swap what a line shows for the next question, without moving the line. */
export function fillLine(row: HTMLTableRowElement, content: HTMLElement[]): void {
  row.querySelector('.toll-ask')?.replaceChildren(...content);
}
