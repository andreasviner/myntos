/**
 * Live paper-styled `<dialog>` preview for unexecuted KI chat proposals
 * (`utkast_faktura`, `utkast_tilbud`, `produkt`, and `api_utfor` entities).
 *
 * Opens without mutating the database and switches smoothly to Quick Edit by
 * closing preview first so modal depth never exceeds 1 (Unslop #3).
 */

import type { Company } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { decimalSign } from '../faktura/labels';
import { formatDecimalDisplay, isoDate, orgnummer } from '../format';
import { t } from '../i18n';
import { extractPreviewCard } from './preview_card_types';
import {
  calculateDocumentTotals,
  formatProposalAmount,
  proposalCurrencyCode,
  readDueDays,
  readValidDays,
  strVal,
} from './proposal_math';

export interface ProposalPreviewOptions {
  mayWrite?: boolean;
  onEdit?: () => void;
}

let previewDialogEl: HTMLDialogElement | null = null;

export function showModalSafe(dialog: HTMLDialogElement): void {
  if (typeof dialog.showModal === 'function') {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.open = true;
  }
}

export function closeModalSafe(dialog: HTMLDialogElement): void {
  if (typeof dialog.close === 'function') {
    if (dialog.open) dialog.close();
  } else if (dialog.open) {
    dialog.open = false;
    if (typeof dialog.dispatchEvent === 'function' && typeof Event === 'function') {
      dialog.dispatchEvent(new Event('close'));
    }
  }
}

function ensurePreviewDialog(): HTMLDialogElement {
  if (previewDialogEl !== null && previewDialogEl.isConnected) return previewDialogEl;
  const dialog = document.createElement('dialog');
  dialog.className = 'compact-preview-dialog compact-doc-preview-dialog';
  dialog.setAttribute('aria-labelledby', 'proposal-preview-title');
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) closeModalSafe(dialog);
  });
  dialog.addEventListener('close', () => {
    dialog.replaceChildren();
  });
  if (document.body && typeof document.body.append === 'function') {
    document.body.append(dialog);
  }
  previewDialogEl = dialog;
  return dialog;
}

function buildDocumentSheet(proposal: ChatActionProposal, company: Company): HTMLElement {
  const payload = proposal.payload ?? {};
  const isInvoice = proposal.action_type === 'utkast_faktura';
  const isOrder = proposal.action_type === 'utkast_tilbud' && payload.kind === 'ordrebekreftelse';
  const currency = proposalCurrencyCode(proposal);
  const rawLines = Array.isArray(payload.lines)
    ? payload.lines.filter(
        (item): item is Record<string, unknown> => typeof item === 'object' && item !== null,
      )
    : [];
  const totals = calculateDocumentTotals(rawLines, {
    defaultTaxCode: company.vat_registered === true ? '3' : '0',
  });

  const sheet = document.createElement('div');
  sheet.className = 'proposal-sheet';

  const top = document.createElement('div');
  top.className = 'proposal-sheet__top';
  const seller = document.createElement('div');
  seller.className = 'proposal-sheet__seller';
  const sellerName = document.createElement('strong');
  sellerName.textContent = company.name;
  sellerName.setAttribute('data-no-translate', '');
  seller.append(sellerName);
  if (company.orgnr) {
    const sellerOrg = document.createElement('span');
    sellerOrg.textContent = t(
      `Org.nr. ${orgnummer(company.orgnr)}`,
      `Org. no. ${orgnummer(company.orgnr)}`,
    );
    seller.append(sellerOrg);
  }

  const docMeta = document.createElement('div');
  docMeta.className = 'proposal-sheet__doc-meta';
  const docBadge = document.createElement('span');
  docBadge.className = 'compact-badge compact-badge--muted';
  docBadge.textContent = isInvoice
    ? t('Fakturautkast', 'Invoice draft')
    : isOrder
      ? t('Ordrebekreftelse', 'Order confirmation')
      : t('Tilbudsutkast', 'Quote draft');
  const draftState = document.createElement('span');
  draftState.className = 'proposal-sheet__state';
  draftState.textContent = t('Utkast · ikke lagret', 'Draft · not saved');
  docMeta.append(docBadge, draftState);
  top.append(seller, docMeta);

  const metaGrid = document.createElement('div');
  metaGrid.className = 'proposal-sheet__meta-grid';

  const buyerBox = document.createElement('div');
  buyerBox.className = 'proposal-sheet__block';
  const buyerLabel = document.createElement('span');
  buyerLabel.className = 'proposal-sheet__label';
  buyerLabel.textContent = t('Kunde', 'Customer');
  const buyerNameEl = document.createElement('p');
  buyerNameEl.className = 'proposal-sheet__buyer';
  buyerNameEl.textContent = strVal(payload.buyer_name) || proposal.title;
  buyerNameEl.setAttribute('data-no-translate', '');
  buyerBox.append(buyerLabel, buyerNameEl);

  const buyerOrgnr = strVal(payload.buyer_orgnr);
  if (buyerOrgnr !== '') {
    const orgP = document.createElement('p');
    orgP.className = 'proposal-sheet__sub';
    orgP.textContent = t(`Org.nr. ${orgnummer(buyerOrgnr)}`, `Org. no. ${orgnummer(buyerOrgnr)}`);
    buyerBox.append(orgP);
  }
  const addrParts = [
    strVal(payload.buyer_address_line),
    [strVal(payload.buyer_postal_code), strVal(payload.buyer_city)].filter(Boolean).join(' '),
  ].filter(Boolean);
  if (addrParts.length > 0) {
    const addrP = document.createElement('p');
    addrP.className = 'proposal-sheet__sub';
    addrP.textContent = addrParts.join(', ');
    addrP.setAttribute('data-no-translate', '');
    buyerBox.append(addrP);
  }
  const buyerRef = strVal(payload.buyer_reference);
  if (buyerRef !== '') {
    const refP = document.createElement('p');
    refP.className = 'proposal-sheet__sub';
    refP.textContent = t(`Deres referanse: ${buyerRef}`, `Your reference: ${buyerRef}`);
    refP.setAttribute('data-no-translate', '');
    buyerBox.append(refP);
  }

  const datesDl = document.createElement('dl');
  datesDl.className = 'proposal-sheet__dl';
  const addMetaRow = (label: string, value: string, noTranslate = false): void => {
    const row = document.createElement('div');
    row.className = 'proposal-sheet__dl-row';
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    if (noTranslate) dd.setAttribute('data-no-translate', '');
    row.append(dt, dd);
    datesDl.append(row);
  };
  const issueDate = strVal(payload.issue_date);
  addMetaRow(
    isInvoice ? t('Fakturadato', 'Invoice date') : t('Dato', 'Date'),
    issueDate !== '' ? isoDate(issueDate) : t('Dagens dato ved lagring', 'Today when saved'),
  );
  if (isInvoice) {
    const dueDate = strVal(payload.due_date);
    const dueDays = readDueDays(payload.due_days, 14);
    addMetaRow(
      t('Forfall', 'Due'),
      dueDate !== ''
        ? isoDate(dueDate)
        : dueDays === 0
          ? t('På fakturadato (0 dager)', 'On invoice date (0 days)')
          : t(`Om ${dueDays} dager`, `In ${dueDays} days`),
    );
  } else if (isOrder) {
    const delDate = strVal(payload.delivery_date);
    if (delDate !== '') addMetaRow(t('Leveringsdato', 'Delivery date'), isoDate(delDate));
  } else {
    const validUntil = strVal(payload.valid_until);
    const validDays = readValidDays(payload.valid_days, 30);
    addMetaRow(
      t('Gyldig til', 'Valid until'),
      validUntil !== '' ? isoDate(validUntil) : t(`Om ${validDays} dager`, `In ${validDays} days`),
    );
  }
  const delPlace = strVal(payload.delivery_place);
  if (delPlace !== '') addMetaRow(t('Leveringssted', 'Delivery place'), delPlace, true);
  addMetaRow(t('Valuta', 'Currency'), currency);
  metaGrid.append(buyerBox, datesDl);

  const tableWrap = document.createElement('div');
  tableWrap.className = 'table-scroll proposal-sheet__table-wrap';
  const table = document.createElement('table');
  table.className = 'proposal-sheet__table';
  const thead = document.createElement('thead');
  const headTr = document.createElement('tr');
  const cols: Array<{ text: string; num?: boolean }> = [
    { text: t('Beskrivelse', 'Description') },
    { text: t('Antall', 'Qty'), num: true },
    { text: t('Enhetspris', 'Unit price'), num: true },
    { text: t('Mva', 'VAT'), num: true },
    { text: t('Sum eks. mva', 'Excl. VAT'), num: true },
  ];
  for (const col of cols) {
    const th = document.createElement('th');
    th.scope = 'col';
    if (col.num) th.className = 'num';
    th.textContent = col.text;
    headTr.append(th);
  }
  thead.append(headTr);

  const tbody = document.createElement('tbody');
  for (const ln of totals.lines) {
    const tr = document.createElement('tr');
    const tdDesc = document.createElement('td');
    tdDesc.textContent = ln.description;
    tdDesc.setAttribute('data-no-translate', '');
    if (decimalSign(ln.discountPercent) > 0) {
      const disc = document.createElement('span');
      disc.className = 'proposal-sheet__line-sub';
      disc.textContent = t(
        `${formatDecimalDisplay(ln.discountPercent)} % rabatt`,
        `${formatDecimalDisplay(ln.discountPercent)}% discount`,
      );
      tdDesc.append(disc);
    }
    const tdQty = document.createElement('td');
    tdQty.className = 'num';
    tdQty.textContent = `${formatDecimalDisplay(ln.quantity)} ${ln.unitLabel}`;
    const tdPrice = document.createElement('td');
    tdPrice.className = 'num';
    tdPrice.textContent = formatProposalAmount(ln.unitPrice, currency);
    const tdVat = document.createElement('td');
    tdVat.className = 'num';
    tdVat.textContent = `${ln.ratePercent} %`;
    const tdNet = document.createElement('td');
    tdNet.className = 'num';
    tdNet.textContent = formatProposalAmount(ln.net, currency);
    tr.append(tdDesc, tdQty, tdPrice, tdVat, tdNet);
    tbody.append(tr);
  }
  table.append(thead, tbody);
  tableWrap.append(table);

  const totalsDl = document.createElement('dl');
  totalsDl.className = 'proposal-sheet__totals';
  const addTotalRow = (label: string, value: string, grand = false): void => {
    const row = document.createElement('div');
    row.className = grand
      ? 'proposal-sheet__total-row proposal-sheet__total-row--grand'
      : 'proposal-sheet__total-row';
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    row.append(dt, dd);
    totalsDl.append(row);
  };
  addTotalRow(t('Sum eks. mva', 'Excl. VAT'), formatProposalAmount(totals.totalEksMva, currency));
  addTotalRow(t('Mva', 'VAT'), formatProposalAmount(totals.totalMva, currency));
  addTotalRow(
    isInvoice ? t('Å betale inkl. mva', 'Total incl. VAT') : t('Totalt inkl. mva', 'Total incl. VAT'),
    formatProposalAmount(totals.totalInklMva, currency),
    true,
  );

  sheet.append(top, metaGrid, tableWrap, totalsDl);

  const notes: Array<{ label: string; text: string }> = [];
  const noteVal = strVal(payload.note);
  const introVal = strVal(payload.intro_text);
  const termsVal = strVal(payload.terms_text);
  if (introVal !== '') notes.push({ label: t('Innledning', 'Introduction'), text: introVal });
  if (termsVal !== '') notes.push({ label: t('Betingelser', 'Terms'), text: termsVal });
  if (noteVal !== '') notes.push({ label: t('Merknad', 'Note'), text: noteVal });
  if (notes.length > 0) {
    const notesBox = document.createElement('div');
    notesBox.className = 'proposal-sheet__notes';
    for (const item of notes) {
      const h = document.createElement('span');
      h.className = 'proposal-sheet__label';
      h.textContent = item.label;
      const p = document.createElement('p');
      p.textContent = item.text;
      p.setAttribute('data-no-translate', '');
      notesBox.append(h, p);
    }
    sheet.append(notesBox);
  }

  const footnote = document.createElement('p');
  footnote.className = 'proposal-sheet__footnote';
  footnote.textContent = t(
    'Forhåndsvisning av utkastet. Ingenting lagres eller sendes før du bekrefter.',
    'Draft preview. Nothing is saved or sent until you confirm.',
  );
  sheet.append(footnote);
  return sheet;
}

function buildEntitySheet(proposal: ChatActionProposal): HTMLElement {
  const card = extractPreviewCard(proposal);
  const sheet = document.createElement('div');
  sheet.className = 'proposal-sheet proposal-sheet--entity';

  const top = document.createElement('div');
  top.className = 'proposal-sheet__top';
  const left = document.createElement('div');
  left.className = 'proposal-sheet__seller';
  const badge = document.createElement('span');
  badge.className = 'compact-badge compact-badge--muted';
  badge.textContent = card?.badge ?? t('Forslag', 'Proposal');
  const titleEl = document.createElement('h3');
  titleEl.className = 'proposal-sheet__entity-title';
  titleEl.textContent = card?.title ?? proposal.title;
  titleEl.setAttribute('data-no-translate', '');
  left.append(badge, titleEl);
  if (card?.subtitle) {
    const sub = document.createElement('span');
    sub.textContent = card.subtitle;
    left.append(sub);
  }
  top.append(left);

  if (card?.amount) {
    const priceBox = document.createElement('div');
    priceBox.className = 'proposal-sheet__doc-meta';
    const amt = document.createElement('strong');
    amt.className = 'proposal-sheet__entity-amount';
    amt.textContent = card.amount;
    priceBox.append(amt);
    if (card.amount_caption) {
      const cap = document.createElement('span');
      cap.className = 'proposal-sheet__state';
      cap.textContent = card.amount_caption;
      priceBox.append(cap);
    }
    top.append(priceBox);
  }

  const dl = document.createElement('dl');
  dl.className = 'proposal-sheet__dl proposal-sheet__dl--entity';
  const allRows = [...(card?.primary_rows ?? []), ...(card?.detail_rows ?? [])];
  for (const row of allRows) {
    const wrap = document.createElement('div');
    wrap.className = row.stacked
      ? 'proposal-sheet__dl-row proposal-sheet__dl-row--stack'
      : 'proposal-sheet__dl-row';
    const dt = document.createElement('dt');
    dt.textContent = row.label;
    const dd = document.createElement('dd');
    if (row.numeric) dd.className = 'num';
    if (row.noTranslate) dd.setAttribute('data-no-translate', '');
    dd.textContent = row.value;
    wrap.append(dt, dd);
    dl.append(wrap);
  }

  sheet.append(top);
  if (allRows.length > 0) sheet.append(dl);

  const note = document.createElement('p');
  note.className = 'proposal-sheet__footnote';
  note.textContent =
    card?.callout ??
    t(
      'Forhåndsvisning av forslaget. Ingenting opprettes før du bekrefter.',
      'Proposal preview. Nothing is created until you confirm.',
    );
  sheet.append(note);
  return sheet;
}

/**
 * Open a live paper-styled `<dialog>` preview of an unexecuted proposal without
 * mutating the backend.
 */
export function openProposalPreviewDialog(
  proposal: ChatActionProposal,
  company: Company,
  options: ProposalPreviewOptions = {},
): HTMLDialogElement {
  const dialog = ensurePreviewDialog();

  const head = document.createElement('header');
  head.className = 'compact-preview-dialog__head';
  const title = document.createElement('h2');
  title.className = 'compact-preview-dialog__title';
  title.id = 'proposal-preview-title';
  const card = extractPreviewCard(proposal);
  const subject =
    proposal.action_type === 'utkast_faktura'
      ? strVal(proposal.payload?.buyer_name) || proposal.title
      : card?.title || proposal.title;
  title.textContent = t(`Forhåndsvisning · ${subject}`, `Preview · ${subject}`);
  title.setAttribute('data-no-translate', '');

  const actions = document.createElement('div');
  actions.className = 'compact-preview-dialog__actions';
  if (options.mayWrite && options.onEdit !== undefined) {
    const editBtn = document.createElement('button');
    editBtn.type = 'button';
    editBtn.className = 'btn btn-ghost btn-small';
    editBtn.dataset.role = 'preview-to-edit';
    editBtn.textContent = t('Rediger', 'Edit');
    editBtn.addEventListener('click', () => {
      // Close preview BEFORE opening edit so modal depth never exceeds 1 (Unslop #3).
      closeModalSafe(dialog);
      options.onEdit?.();
    });
    actions.append(editBtn);
  }
  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'btn btn-primary btn-small';
  closeBtn.dataset.role = 'preview-close';
  closeBtn.textContent = t('Lukk', 'Close');
  closeBtn.addEventListener('click', () => closeModalSafe(dialog));
  actions.append(closeBtn);
  head.append(title, actions);

  const body = document.createElement('div');
  body.className = 'compact-preview-dialog__body compact-doc-preview-dialog__body';
  const sheet =
    proposal.action_type === 'utkast_faktura' || proposal.action_type === 'utkast_tilbud'
      ? buildDocumentSheet(proposal, company)
      : buildEntitySheet(proposal);
  body.append(sheet);

  dialog.replaceChildren(head, body);
  showModalSafe(dialog);
  return dialog;
}
