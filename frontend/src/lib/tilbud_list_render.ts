/**
 * Table rendering and inline row actions for `/tilbud/`.
 *
 * Extracted from `tilbud_controller.ts` so both modules stay focused and well
 * below the frontend file-size soft cap.
 */

import { isZeroDecimal } from './amount';
import {
  quotePdfUrl,
  type QuoteKind,
  type QuoteResponse,
  type QuoteStatus,
  type QuoteStatusAction,
} from './api';
import { show } from './dom';
import { isoDate, kroner } from './format';
import { t } from './i18n';
import {
  QUOTE_KIND_LABELS,
  QUOTE_STATUS_LABELS,
  allowedStatusActions,
  canConvertQuote,
  canDeleteQuote,
  canEditQuote,
  filterQuotes,
} from './tilbud';

export function localizedKindLabel(kind: QuoteKind): string {
  return kind === 'ordrebekreftelse'
    ? t(QUOTE_KIND_LABELS.ordrebekreftelse, 'Order confirmation')
    : t(QUOTE_KIND_LABELS.tilbud, 'Quote');
}

export function localizedStatusLabel(status: QuoteStatus): string {
  switch (status) {
    case 'utkast':
      return t(QUOTE_STATUS_LABELS.utkast, 'Draft');
    case 'sendt':
      return t(QUOTE_STATUS_LABELS.sendt, 'Sent');
    case 'akseptert':
      return t(QUOTE_STATUS_LABELS.akseptert, 'Accepted');
    case 'avslatt':
      return t(QUOTE_STATUS_LABELS.avslatt, 'Declined');
    case 'utlopt':
      return t(QUOTE_STATUS_LABELS.utlopt, 'Expired');
    case 'fakturert':
      return t(QUOTE_STATUS_LABELS.fakturert, 'Invoiced');
  }
}

export function statusButtonLabel(action: QuoteStatusAction): string {
  if (action === 'utkast') return t('Gjenåpne som utkast', 'Reopen as draft');
  if (action === 'sendt') return t('Marker sendt', 'Mark sent');
  if (action === 'akseptert') return t('Akseptert', 'Accepted');
  if (action === 'avslatt') return t('Avslått', 'Declined');
  if (action === 'ordrebekreftelse') return t('Lag ordrebekreftelse', 'Create order confirmation');
  return t('Marker utløpt', 'Mark expired');
}

export interface RenderQuotesTableOptions {
  companyId: number;
  allQuotes: QuoteResponse[];
  filterKind: QuoteKind | '';
  filterStatus: QuoteStatus | '';
  filterQuery: string;
  canWrite: boolean;
  canConvert?: boolean;
  canReadBooks?: boolean;
  expandedQuoteId: number | null;
  focusedQuoteId: number | null;
  confirmDeleteId: number | null;
  quotesBody: HTMLTableSectionElement;
  quotesEmpty: HTMLElement;
  onToggleExpand: (quoteId: number) => void;
  onOpenPdfPreview: (quote: QuoteResponse) => void;
  onEdit: (quote: QuoteResponse) => void;
  onStatusAction: (quote: QuoteResponse, action: QuoteStatusAction, trigger: HTMLButtonElement) => void;
  onConvert: (quote: QuoteResponse, trigger: HTMLButtonElement) => void;
  onRequestDelete: (quoteId: number | null) => void;
  onConfirmDelete: (quote: QuoteResponse, trigger: HTMLButtonElement) => void;
}

export function renderQuotesTableView(options: RenderQuotesTableOptions): void {
  const {
    companyId,
    allQuotes,
    filterKind,
    filterStatus,
    filterQuery,
    canWrite,
    canConvert = canWrite,
    canReadBooks = true,
    expandedQuoteId,
    focusedQuoteId,
    confirmDeleteId,
    quotesBody,
    quotesEmpty,
    onToggleExpand,
    onOpenPdfPreview,
    onEdit,
    onStatusAction,
    onConvert,
    onRequestDelete,
    onConfirmDelete,
  } = options;

  const visible = filterQuotes(allQuotes, {
    kind: filterKind,
    status: filterStatus,
    query: filterQuery,
  });
  quotesBody.replaceChildren();

  for (const quote of visible) {
    const tr = document.createElement('tr');
    tr.id = `tilbud-${quote.id}`;
    if (focusedQuoteId === quote.id) tr.dataset.focused = 'true';

    const numTd = document.createElement('td');
    numTd.className = 'quote-num';
    numTd.setAttribute('data-no-translate', '');
    numTd.textContent = quote.quote_number;

    const kindTd = document.createElement('td');
    const kindBadge = document.createElement('span');
    kindBadge.className = 'badge badge-kind';
    kindBadge.textContent = localizedKindLabel(quote.kind);
    kindTd.append(kindBadge);

    const buyerTd = document.createElement('td');
    const buyerStrong = document.createElement('strong');
    buyerStrong.setAttribute('data-no-translate', '');
    buyerStrong.textContent = quote.buyer_name;
    buyerTd.append(buyerStrong);
    if (quote.buyer_reference) {
      const refSpan = document.createElement('span');
      refSpan.className = 'quote-sub';
      const refVal = document.createElement('span');
      refVal.setAttribute('data-no-translate', '');
      refVal.textContent = quote.buyer_reference;
      refSpan.append(`${t('Ref.:', 'Ref.:')} `, refVal);
      buyerTd.append(refSpan);
    }

    const dateTd = document.createElement('td');
    dateTd.textContent = isoDate(quote.issue_date);
    if (quote.kind === 'tilbud' && quote.valid_until) {
      const deadlineSpan = document.createElement('span');
      deadlineSpan.className = quote.is_expired ? 'quote-expired-note' : 'quote-sub';
      deadlineSpan.textContent = quote.is_expired
        ? `${t('Utløpt', 'Expired')} ${isoDate(quote.valid_until)}`
        : `${t('Frist', 'Valid until')} ${isoDate(quote.valid_until)}`;
      dateTd.append(deadlineSpan);
    } else if (quote.delivery_date) {
      const delivSpan = document.createElement('span');
      delivSpan.className = 'quote-sub';
      delivSpan.textContent = `${t('Levering', 'Delivery')} ${isoDate(quote.delivery_date)}`;
      dateTd.append(delivSpan);
    }

    const totalTd = document.createElement('td');
    totalTd.className = 'num';
    totalTd.textContent = kroner(quote.gross_total);
    const netSub = document.createElement('span');
    netSub.className = 'quote-sub';
    netSub.textContent = `${kroner(quote.net_total)} ${t('eks. mva', 'excl. VAT')}`;
    totalTd.append(netSub);

    const statusTd = document.createElement('td');
    const statusBadge = document.createElement('span');
    statusBadge.className = `badge badge-status-${quote.status}`;
    statusBadge.textContent = localizedStatusLabel(quote.status);
    statusTd.append(statusBadge);

    const actionTd = document.createElement('td');
    const actionWrap = document.createElement('div');
    actionWrap.className = 'quote-actions';

    const pdfLink = document.createElement('a');
    pdfLink.className = 'btn-link';
    pdfLink.href = quotePdfUrl(companyId, quote.id);
    pdfLink.textContent = t('Last ned PDF', 'Download PDF');
    actionWrap.append(pdfLink);

    const toggleBtn = document.createElement('button');
    toggleBtn.type = 'button';
    toggleBtn.className = 'btn-link';
    toggleBtn.setAttribute('aria-expanded', String(expandedQuoteId === quote.id));
    toggleBtn.textContent =
      expandedQuoteId === quote.id ? t('Skjul', 'Hide') : t('Handlinger', 'Actions');
    toggleBtn.addEventListener('click', () => onToggleExpand(quote.id));
    actionWrap.append(toggleBtn);

    if (canConvert && canConvertQuote(quote)) {
      const convertBtn = document.createElement('button');
      convertBtn.type = 'button';
      convertBtn.className = 'btn btn-primary btn-small';
      convertBtn.textContent = t('Opprett fakturautkast →', 'Create invoice draft →');
      convertBtn.addEventListener('click', () => onConvert(quote, convertBtn));
      actionWrap.append(convertBtn);
    } else if (canReadBooks && quote.status === 'fakturert') {
      const invLink = document.createElement('a');
      invLink.className = 'btn btn-ghost btn-small';
      invLink.href = '/faktura/#fakturaer';
      invLink.textContent = t('Åpne i Faktura →', 'Open in Invoices →');
      actionWrap.append(invLink);
    }

    actionTd.append(actionWrap);
    tr.append(numTd, kindTd, buyerTd, dateTd, totalTd, statusTd, actionTd);
    quotesBody.append(tr);

    if (expandedQuoteId === quote.id) {
      const detailTr = document.createElement('tr');
      detailTr.className = 'detail-row';
      const detailTd = document.createElement('td');
      detailTd.colSpan = 7;

      const metaDiv = document.createElement('div');
      metaDiv.className = 'detail-meta';
      const langSpan = document.createElement('span');
      langSpan.textContent = `${t('Språk:', 'Language:')} ${quote.language === 'en' ? t('Engelsk', 'English') : t('Norsk', 'Norwegian')}`;
      const linesSpan = document.createElement('span');
      linesSpan.textContent =
        quote.lines.length === 1
          ? t('1 linje', '1 line')
          : t(`${quote.lines.length} linjer`, `${quote.lines.length} lines`);
      metaDiv.append(langSpan, linesSpan);
      if (!isZeroDecimal(quote.allowance_total)) {
        const discSpan = document.createElement('span');
        discSpan.textContent = `${t('Dokumentrabatt:', 'Document discount:')} -${kroner(quote.allowance_total)}`;
        metaDiv.append(discSpan);
      }
      detailTd.append(metaDiv);

      if (quote.intro_text) {
        const introP = document.createElement('p');
        introP.setAttribute('data-no-translate', '');
        introP.textContent = quote.intro_text;
        detailTd.append(introP);
      }

      const btnRow = document.createElement('div');
      btnRow.className = 'detail-actions';

      const previewBtn = document.createElement('button');
      previewBtn.type = 'button';
      previewBtn.className = 'btn btn-ghost btn-small';
      previewBtn.textContent = t('Forhåndsvis PDF', 'Preview PDF');
      previewBtn.addEventListener('click', () => onOpenPdfPreview(quote));
      btnRow.append(previewBtn);

      if (canWrite && canEditQuote(quote)) {
        const editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'btn btn-ghost btn-small';
        editBtn.textContent = t('Rediger', 'Edit');
        editBtn.addEventListener('click', () => onEdit(quote));
        btnRow.append(editBtn);
      }

      if (canWrite) {
        for (const action of allowedStatusActions(quote)) {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'btn btn-ghost btn-small';
          btn.textContent = statusButtonLabel(action);
          btn.addEventListener('click', () => onStatusAction(quote, action, btn));
          btnRow.append(btn);
        }

        if (canDeleteQuote(quote)) {
          if (confirmDeleteId === quote.id) {
            const confirmBtn = document.createElement('button');
            confirmBtn.type = 'button';
            confirmBtn.className = 'btn btn-primary btn-small';
            confirmBtn.textContent = t('Bekreft sletting', 'Confirm delete');
            confirmBtn.addEventListener('click', () => onConfirmDelete(quote, confirmBtn));
            const cancelBtn = document.createElement('button');
            cancelBtn.type = 'button';
            cancelBtn.className = 'btn btn-ghost btn-small';
            cancelBtn.textContent = t('Avbryt', 'Cancel');
            cancelBtn.addEventListener('click', () => onRequestDelete(null));
            btnRow.append(confirmBtn, cancelBtn);
          } else {
            const delBtn = document.createElement('button');
            delBtn.type = 'button';
            delBtn.className = 'btn btn-ghost btn-small';
            delBtn.textContent = t('Slett', 'Delete');
            delBtn.addEventListener('click', () => onRequestDelete(quote.id));
            btnRow.append(delBtn);
          }
        }
      }

      detailTd.append(btnRow);
      detailTr.append(detailTd);
      quotesBody.append(detailTr);
    }
  }

  show(quotesEmpty, visible.length === 0);
}
