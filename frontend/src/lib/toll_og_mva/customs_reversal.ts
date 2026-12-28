/** Reversing a booked declaration: the note that says why it is needed, and the form. */

import type { CustomsDeclaration } from '../api_skatt_ekstra';
import { clearStatus, setStatus } from '../dom';
import { t } from '../i18n';
import {
  button,
  buttonRow,
  inlineForm,
  lineUnder,
  paragraph,
  statusLine,
  textField,
} from './customs_dom';
import { reasonError, reversalInfo, suggestedReason, type FollowUpNote } from './customs_followup';

function pageLink(link: NonNullable<FollowUpNote['link']>): HTMLAnchorElement {
  const node = document.createElement('a');
  node.className = 'btn btn-soft btn-small';
  node.href = link.href;
  node.textContent = link.label;
  return node;
}

/** The note under `item`, holding `reverse` when that puts it right. */
export function noteLine(
  item: CustomsDeclaration,
  note: FollowUpNote,
  reverse: HTMLButtonElement | null,
): HTMLTableRowElement {
  const actions = [
    ...(note.link === null ? [] : [pageLink(note.link)]),
    ...(note.reversible && reverse !== null ? [reverse] : []),
  ];
  return lineUnder(
    item,
    [
      paragraph('toll-ask-title', note.title),
      ...note.text.map((text) => paragraph('field-hint', text)),
      ...(actions.length === 0 ? [] : [buttonRow(...actions)]),
    ],
    'merknad',
  );
}

/** «Reverser?» with the reason, or why it cannot be done as things stand. */
export function reversalLine(
  item: CustomsDeclaration,
  cancel: HTMLButtonElement,
  reverse: (reason: string, pressed: HTMLButtonElement, status: HTMLElement) => Promise<void>,
): HTMLTableRowElement {
  const info = reversalInfo(item);
  const title = paragraph(
    'toll-ask-title',
    t(
      `Reversere bokføringen av ${item.declaration_number}?`,
      `Reverse the posting of ${item.declaration_number}?`,
    ),
  );
  const text = info.text.map((line) => paragraph('field-hint', line));
  if (!info.reversible) {
    const links = info.link === null ? [] : [pageLink(info.link)];
    return lineUnder(item, [title, ...text, buttonRow(...links, cancel)]);
  }
  const [field, reason] = textField('Hvorfor reverseres det?', suggestedReason(item));
  reason.maxLength = 500;
  const confirm = button('Reverser bilaget', 'soft');
  confirm.type = 'submit';
  const status = statusLine();
  const form = inlineForm(field, buttonRow(confirm, cancel));
  form.classList.add('toll-ask-wide');
  reason.addEventListener('input', () => clearStatus(status));
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const error = reasonError(reason.value);
    if (error !== '') {
      setStatus(status, error);
      reason.focus();
      return;
    }
    void reverse(reason.value.trim(), confirm, status);
  });
  return lineUnder(item, [title, ...text, form, status]);
}
