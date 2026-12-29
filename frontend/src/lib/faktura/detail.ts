/**
 * Invoice detail card, line breakdown, related documents, inline PDF preview, and action shortcuts.
 */
import {
  ApiError,
  changeFakturaDueDate,
  type Faktura,
} from '../api';
import { bankAccountDisplayName, resolveInvoiceBankAccount } from '../bank_account_kinds';
import { countryDisplayName } from '../countries';
import { el, setStatus, show } from '../dom';
import {
  canMarkInvoiceUnpaid,
  detailStatusTone,
  findRelatedDocuments,
  formatBuyerAddress,
  formatPercent,
  formatQuantity,
  hasLineDiscount,
  hasNonZeroDecimal,
  hasPositiveDecimal,
  invoiceBilagHref,
  isReversiblePayment,
  unitLabel,
} from '../faktura-detail';
import {
  isoDate,
  kontonummer,
  kroner,
  orgnummer,
} from '../format';
import { t } from '../i18n';
import { sendable } from '../peppol';
import { createDownloadButton, downloadFakturaEhf, downloadFakturaPdf } from './downloads';
import { triggerMergedFakturaPdfDownload } from './merged_pdf';
import { canOfferWriteOff } from '../purring';
import { appendDetailRow, appendTotalRow, button, cell } from './dom';
import {
  absDecimalString,
  decimalSign,
  documentLabel,
  formatDecimal,
  formatIbanDisplay,
  formatMoney,
  localizedDetailHeading,
  localizedDocumentDiscount,
  localizedLanguageLabel,
  localizedReminderRowActionLabel,
  localizedSendAgainLabel,
  localizedSendLabel,
  localizedSendingLabel,
  localizedSendingSentence,
  owing,
  paymentEntrySummary,
  pdfInline,
} from './labels';
import type { FakturaContext } from './state';

// --- Detaljvisning for faktura og kreditnota --------------------------------------

export function closeDetail(ctx: FakturaContext): void {
  ctx.state.viewing = null;
  ctx.state.detailPdfOpen = false;
  ctx.state.editingDueDate = false;
  ctx.widgets.previewDetail.clear();
  setStatus(ctx.dom.detailStatus, '');
  show(ctx.dom.detailCard, false);
  ctx.actions.syncOpenRowState();
}

export function toggleDetailPdf(ctx: FakturaContext): void {
  if (ctx.state.viewing === null || !pdfInline) return;
  if (ctx.state.detailPdfOpen) {
    ctx.state.detailPdfOpen = false;
    ctx.widgets.previewDetail.clear();
  } else {
    ctx.state.detailPdfOpen = true;
    ctx.widgets.previewDetail.load(
      ctx.state.viewing.id,
      t(`${localizedDetailHeading(ctx.state.viewing)} som PDF`, `${localizedDetailHeading(ctx.state.viewing)} as PDF`),
    );
  }
  const toggleBtn = ctx.dom.detailCard.querySelector<HTMLButtonElement>('#detail-pdf-toggle');
  if (toggleBtn !== null) {
    toggleBtn.textContent = ctx.state.detailPdfOpen ? t('Skjul PDF', 'Hide PDF') : t('Vis PDF', 'Show PDF');
    toggleBtn.setAttribute('aria-expanded', String(ctx.state.detailPdfOpen));
  }
}

export async function sendFromDetail(ctx: FakturaContext, item: Faktura, trigger: HTMLButtonElement): Promise<void> {
  if (trigger.disabled) return;
  trigger.disabled = true;
  await ctx.actions.sendEhf(item, ctx.dom.detailStatus);
  if (ctx.state.viewing?.id === item.id) {
    const updated = ctx.state.documents.find((doc) => doc.id === item.id);
    if (updated !== undefined) {
      ctx.state.viewing = updated;
      renderDetail(ctx, updated);
    } else {
      trigger.disabled = false;
    }
  }
}

export function renderDetail(ctx: FakturaContext, item: Faktura): void {
  const isCredit = item.document_type === 'kreditnota';
  const isForeign = item.currency_code !== 'NOK';

  el('#detail-title').textContent = localizedDetailHeading(item);
  const badge = el('#detail-status-badge');
  badge.textContent = documentLabel(item);
  badge.dataset.tone = detailStatusTone(item);
  const ehfNote = el('#detail-ehf-note');
  const sending = localizedSendingLabel(item.ehf_sending);
  if (sending !== null) {
    ehfNote.textContent = sending;
    if (item.ehf_sending !== null) ehfNote.dataset.ehfState = item.ehf_sending.status;
    else delete ehfNote.dataset.ehfState;
    show(ehfNote, true);
  } else {
    ehfNote.textContent = '';
    delete ehfNote.dataset.ehfState;
    show(ehfNote, false);
  }

  // Handlinger øverst: PDF-nedlasting og visning, EHF, bilag og videre oppfølging.
  const actionsBar = el<HTMLDivElement>('#detail-actions');
  actionsBar.replaceChildren();

  const pdfDownload = createDownloadButton(
    t('Last ned PDF', 'Download PDF'),
    'btn btn-primary btn-small',
    (btn) => downloadFakturaPdf(ctx.state.company.id, item, btn, ctx.dom.detailStatus),
  );
  actionsBar.append(pdfDownload);

  if ((item.attachments?.length ?? 0) > 0) {
    const mergedBtn = document.createElement('button');
    mergedBtn.type = 'button';
    mergedBtn.className = 'btn btn-soft btn-small';
    mergedBtn.textContent = t('Last ned PDF med vedlegg', 'Download PDF with attachments');
    mergedBtn.addEventListener('click', () => {
      void triggerMergedFakturaPdfDownload(ctx.state.company.id, item, mergedBtn, ctx.dom.detailStatus);
    });
    actionsBar.append(mergedBtn);
  }

  if (pdfInline) {
    const pdfToggle = document.createElement('button');
    pdfToggle.type = 'button';
    pdfToggle.id = 'detail-pdf-toggle';
    pdfToggle.className = 'btn btn-soft btn-small';
    pdfToggle.textContent = ctx.state.detailPdfOpen ? t('Skjul PDF', 'Hide PDF') : t('Vis PDF', 'Show PDF');
    pdfToggle.setAttribute('aria-expanded', String(ctx.state.detailPdfOpen));
    pdfToggle.setAttribute('aria-controls', 'detail-preview');
    pdfToggle.addEventListener('click', () => toggleDetailPdf(ctx));
    actionsBar.append(pdfToggle);
  }

  if (item.has_ehf) {
    const ehfBtn = createDownloadButton(
      t('Last ned EHF', 'Download EHF'),
      'btn btn-ghost btn-small',
      (btn) => downloadFakturaEhf(ctx.state.company.id, item, btn, ctx.dom.detailStatus),
    );
    actionsBar.append(ehfBtn);
  }

  const bilagHref = ctx.state.mayReadBooks ? invoiceBilagHref(item) : null;
  if (bilagHref !== null) {
    const bilagLink = document.createElement('a');
    bilagLink.className = 'btn btn-ghost btn-small';
    bilagLink.href = bilagHref;
    bilagLink.textContent = t('Se bilaget i regnskapet', 'View voucher in ledger');
    actionsBar.append(bilagLink);
  }

  const addActionBtn = (label: string, onClick: (btn: HTMLButtonElement) => void): void => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn btn-ghost btn-small';
    btn.textContent = label;
    btn.addEventListener('click', () => onClick(btn));
    actionsBar.append(btn);
  };

  if (ctx.state.mayWrite && item.status === 'utkast') {
    addActionBtn(t('Endre', 'Edit'), () => ctx.actions.loadIntoForm(item));
  }
  if (ctx.state.mayWrite) {
    addActionBtn(
      t('Kopier som ny faktura', 'Copy as new invoice'),
      (btn) => void ctx.actions.copyFromDocument(item, btn, ctx.dom.detailStatus),
    );
  }
  if (ctx.state.mayWrite && sendable(item, ctx.state.peppol)) {
    const label = item.ehf_sending === null ? localizedSendLabel() : localizedSendAgainLabel();
    addActionBtn(label, (btn) => void sendFromDetail(ctx, item, btn));
  }
  if (ctx.state.mayWriteBooks && owing(item)) {
    addActionBtn(t('Registrer innbetaling', 'Record payment'), () => ctx.actions.openPayment(item));
  } else if (canMarkInvoiceUnpaid(item, ctx.state.mayWriteBooks)) {
    addActionBtn(
      t('Marker som ubetalt', 'Mark as unpaid'),
      (btn) => void ctx.actions.unpayInvoice(item, ctx.dom.detailStatus, btn),
    );
  }
  const reminderLabel = localizedReminderRowActionLabel(item);
  if (reminderLabel !== null) {
    addActionBtn(reminderLabel, () => void ctx.actions.openReminder(item));
  }
  const canRedate =
    ctx.state.mayWrite &&
    item.status === 'utstedt' &&
    !isCredit &&
    item.credited_by_document_id === null &&
    (item.credited_by_document_ids?.length ?? 0) === 0 &&
    item.payment_state !== 'kreditert' &&
    item.payment_state !== 'tapsfort';
  if (canRedate) {
    addActionBtn(t('Endre fakturadato', 'Change invoice date'), () => ctx.actions.openRedate(item));
  }
  const hasRemainingCreditable =
    decimalSign(
      item.remaining_creditable ?? (item.credited_by_document_id === null ? item.gross_total : '0'),
    ) > 0;
  if (
    ctx.state.mayWrite &&
    item.status === 'utstedt' &&
    !isCredit &&
    hasRemainingCreditable &&
    item.payment_state !== 'kreditert' &&
    item.payment_state !== 'tapsfort'
  ) {
    addActionBtn(t('Krediter', 'Credit'), () => ctx.actions.openCredit(item));
  }
  if (ctx.state.mayWriteBooks && canOfferWriteOff(item)) {
    addActionBtn(t('Tapsfør fordring', 'Write off receivable'), () => ctx.actions.openWriteOff(item));
  }
  if (item.status === 'utstedt' && isCredit) {
    const hasRemainingRefund = decimalSign(item.remaining_refundable ?? item.gross_total) > 0;
    if (ctx.state.mayWriteBooks && hasRemainingRefund) {
      addActionBtn(t('Registrer utbetaling / refusjon', 'Record payout / refund'), () =>
        ctx.actions.openRefund(item),
      );
    } else if ((item.refunds?.length ?? 0) > 0) {
      addActionBtn(t('Utbetalinger', 'Payouts'), () => ctx.actions.openRefund(item));
    }
  }
  const attCount = item.attachments?.length ?? 0;
  if (ctx.state.mayWrite || attCount > 0) {
    addActionBtn(
      attCount > 0
        ? t(`Vedlegg (${attCount})`, `Attachments (${attCount})`)
        : t('Vedlegg', 'Attachments'),
      () => ctx.actions.openAttachments(item),
    );
  }

  // Kjøper
  const buyerBox = el<HTMLDListElement>('#detail-buyer');
  buyerBox.replaceChildren();
  appendDetailRow(buyerBox, t('Navn', 'Name'), item.buyer_name || '-', {
    noTranslate: Boolean(item.buyer_name),
  });
  if (item.buyer_orgnr !== null && item.buyer_orgnr !== '') {
    appendDetailRow(buyerBox, t('Org.nr.', 'Org. no.'), orgnummer(item.buyer_orgnr), {
      mono: true,
    });
  }
  const address = formatBuyerAddress(item, countryDisplayName);
  if (address !== '') {
    appendDetailRow(buyerBox, t('Adresse', 'Address'), address, { noTranslate: true });
  }
  appendDetailRow(
    buyerBox,
    t('Type', 'Type'),
    item.buyer_is_business
      ? t('Næringsdrivende', 'Business')
      : t('Privatperson', 'Private individual'),
  );
  if (item.buyer_reference !== null && item.buyer_reference !== '') {
    appendDetailRow(buyerBox, t('Deres referanse', 'Your reference'), item.buyer_reference, {
      noTranslate: true,
    });
  }
  if (item.order_reference !== null && item.order_reference !== '') {
    appendDetailRow(
      buyerBox,
      t('Bestillingsnummer (PO)', 'Purchase order (PO)'),
      item.order_reference,
      {
        noTranslate: true,
      },
    );
  }
  if (item.sales_order_reference) {
    appendDetailRow(buyerBox, t('Vårt tilbud/ordre', 'Our quote/order'), item.sales_order_reference, {
      noTranslate: true,
    });
  }
  const projectDisplay =
    item.project_code && item.project_name
      ? `${item.project_code} – ${item.project_name}`
      : (item.project_reference ?? null);
  if (projectDisplay) {
    appendDetailRow(buyerBox, t('Prosjekt', 'Project'), projectDisplay, {
      noTranslate: true,
    });
  }

  // Dokument og betaling
  const metaBox = el<HTMLDListElement>('#detail-meta');
  metaBox.replaceChildren();
  const issueDateText = item.issue_date === null ? '-' : isoDate(item.issue_date);
  if (canRedate) {
    const dateWrap = document.createElement('span');
    dateWrap.className = 'detail-date-inline';
    const dateSpan = document.createElement('span');
    dateSpan.textContent = issueDateText;
    const changeDateBtn = document.createElement('button');
    changeDateBtn.type = 'button';
    changeDateBtn.className = 'btn-link detail-inline-action';
    changeDateBtn.textContent = t('Endre dato', 'Change date');
    changeDateBtn.addEventListener('click', () => ctx.actions.openRedate(item));
    dateWrap.append(dateSpan, changeDateBtn);
    appendDetailRow(metaBox, t('Fakturadato', 'Invoice date'), dateWrap);
  } else {
    appendDetailRow(
      metaBox,
      isCredit ? t('Kreditnotadato', 'Credit note date') : t('Fakturadato', 'Invoice date'),
      issueDateText,
    );
  }
  if (item.delivery_date !== null) {
    appendDetailRow(metaBox, t('Leveringsdato', 'Delivery date'), isoDate(item.delivery_date));
  }
  if (item.delivery_place !== null && item.delivery_place !== '') {
    appendDetailRow(metaBox, t('Leveringssted', 'Delivery place'), item.delivery_place, {
      noTranslate: true,
    });
  }
  if (!isCredit && item.due_date !== null) {
    const canChangeDueDate = ctx.state.mayWrite && item.status === 'utstedt' && owing(item);
    if (canChangeDueDate && ctx.state.editingDueDate) {
      const dueForm = document.createElement('form');
      dueForm.className = 'detail-due-form';
      dueForm.noValidate = true;

      const input = document.createElement('input');
      input.type = 'date';
      input.className = 'detail-due-input';
      input.value = item.due_date;
      if (item.issue_date !== null) input.min = item.issue_date;
      input.setAttribute('aria-label', t('Ny forfallsdato', 'New due date'));

      const saveBtn = document.createElement('button');
      saveBtn.type = 'submit';
      saveBtn.className = 'btn btn-primary btn-small';
      saveBtn.textContent = t('Lagre', 'Save');

      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'btn btn-ghost btn-small';
      cancelBtn.textContent = t('Avbryt', 'Cancel');
      cancelBtn.addEventListener('click', () => {
        ctx.state.editingDueDate = false;
        setStatus(ctx.dom.detailStatus, '');
        renderDetail(ctx, item);
      });

      const hint = document.createElement('p');
      hint.className = 'detail-due-hint';
      hint.textContent = t(
        'Endrer bare forfallsdatoen. Bokført bilag og sendt EHF berøres ikke.',
        'Changes only the due date. The posted voucher and any sent EHF are not affected.',
      );

      dueForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (saveBtn.disabled) return;
        const chosen = input.value.trim();
        if (chosen === '') {
          setStatus(ctx.dom.detailStatus, t('Velg en ny forfallsdato.', 'Select a new due date.'));
          return;
        }
        saveBtn.disabled = true;
        saveBtn.textContent = t('Lagrer …', 'Saving …');
        setStatus(ctx.dom.detailStatus, '');
        void changeFakturaDueDate(ctx.state.company.id, item.id, chosen)
          .then(async (updated) => {
            const stillOpen = ctx.state.viewing?.id === item.id;
            if (stillOpen) {
              ctx.state.editingDueDate = false;
              ctx.state.viewing = updated;
            }
            try {
              await ctx.actions.refresh();
            } catch {
              // Oppdatering av forfallsdato lyktes; vis det oppdaterte dokumentet.
              if (ctx.state.viewing?.id === item.id) renderDetail(ctx, updated);
            }
            if (ctx.state.viewing?.id === item.id) {
              setStatus(
                ctx.dom.detailStatus,
                t(
                  `Forfallsdato er oppdatert til ${isoDate(updated.due_date ?? chosen)}.`,
                  `Due date updated to ${isoDate(updated.due_date ?? chosen)}.`,
                ),
                'ok',
              );
            }
          })
          .catch((error: unknown) => {
            if (ctx.state.viewing?.id === item.id) {
              setStatus(
                ctx.dom.detailStatus,
                error instanceof ApiError
                  ? error.message
                  : t('Vi fikk ikke oppdatert forfallsdatoen.', 'Could not update the due date.'),
              );
            }
            saveBtn.disabled = false;
            saveBtn.textContent = t('Lagre', 'Save');
          });
      });

      dueForm.append(input, saveBtn, cancelBtn, hint);
      appendDetailRow(metaBox, t('Forfallsdato', 'Due date'), dueForm);
    } else if (canChangeDueDate) {
      const dueWrap = document.createElement('span');
      dueWrap.className = 'detail-date-inline';
      const dueSpan = document.createElement('span');
      dueSpan.textContent = isoDate(item.due_date);
      const changeDueBtn = document.createElement('button');
      changeDueBtn.type = 'button';
      changeDueBtn.className = 'btn-link detail-inline-action';
      changeDueBtn.textContent = t('Endre forfallsdato', 'Change due date');
      changeDueBtn.addEventListener('click', () => {
        ctx.state.editingDueDate = true;
        setStatus(ctx.dom.detailStatus, '');
        renderDetail(ctx, item);
        ctx.dom.detailCard.querySelector<HTMLInputElement>('.detail-due-input')?.focus();
      });
      dueWrap.append(dueSpan, changeDueBtn);
      appendDetailRow(metaBox, t('Forfallsdato', 'Due date'), dueWrap, {
        tone: item.overdue ? 'warn' : undefined,
      });
    } else {
      appendDetailRow(metaBox, t('Forfallsdato', 'Due date'), isoDate(item.due_date), {
        tone: item.overdue ? 'warn' : undefined,
      });
    }
  }
  if (item.seller_bank_account !== null) {
    const accountName = bankAccountDisplayName(
      resolveInvoiceBankAccount(item, ctx.state.company.bank_accounts),
    );
    const payTo = accountName
      ? `${kontonummer(item.seller_bank_account)} · ${accountName}`
      : kontonummer(item.seller_bank_account);
    appendDetailRow(metaBox, t('Betales til', 'Pay to'), payTo, {
      mono: true,
    });
  }
  if (item.seller_iban) {
    const bicPart = item.seller_bic ? ` · BIC/SWIFT ${item.seller_bic}` : '';
    appendDetailRow(metaBox, 'IBAN / BIC', `${formatIbanDisplay(item.seller_iban)}${bicPart}`, {
      mono: true,
    });
  }
  if (item.payment_reference !== null && item.payment_reference !== '') {
    appendDetailRow(metaBox, 'KID', item.payment_reference, { mono: true });
  }
  if (isForeign) {
    const rateText =
      item.exchange_rate !== null && item.exchange_rate !== undefined
        ? `${item.currency_code} · 1 ${item.currency_code} = ${formatDecimal(item.exchange_rate)} NOK` +
          (item.exchange_rate_date ? ` (${isoDate(item.exchange_rate_date)})` : '')
        : item.currency_code;
    appendDetailRow(metaBox, t('Valuta og kurs', 'Currency and rate'), rateText);
  }
  appendDetailRow(
    metaBox,
    t('Språk på PDF', 'PDF language'),
    localizedLanguageLabel(item.language),
  );
  if (item.ehf_sending !== null) {
    appendDetailRow(metaBox, t('E-faktura (EHF)', 'E-invoice (EHF)'), localizedSendingSentence(item.ehf_sending));
  }

  const { creditsDoc, creditedByDocs } = findRelatedDocuments(item, ctx.state.documents);
  if (creditsDoc !== null) {
    const wrap = document.createElement('span');
    wrap.className = 'detail-ref-list';
    wrap.append(button(localizedDetailHeading(creditsDoc), () => openDetail(ctx, creditsDoc)));
    appendDetailRow(metaBox, t('Krediterer', 'Credits'), wrap);
  }
  if (creditedByDocs.length > 0) {
    const wrap = document.createElement('span');
    wrap.className = 'detail-ref-list';
    for (const cn of creditedByDocs) {
      wrap.append(button(localizedDetailHeading(cn), () => openDetail(ctx, cn)));
    }
    appendDetailRow(metaBox, t('Kreditert av', 'Credited by'), wrap);
  }

  // Varelinjer
  const showDiscount = hasLineDiscount(item.lines);
  show(el('#detail-col-discount'), showDiscount);
  const linesBody = el<HTMLTableSectionElement>('#detail-lines-body');
  linesBody.replaceChildren();
  for (const line of item.lines) {
    const tr = document.createElement('tr');
    const descTd = cell(line.description || '-', 'line-desc');
    if (line.description) descTd.setAttribute('data-no-translate', '');
    tr.append(
      descTd,
      cell(formatQuantity(line.quantity), 'num'),
      cell(unitLabel(line.unit_code, ctx.state.catalogue.units)),
      cell(formatMoney(line.unit_price, item.currency_code), 'num'),
    );
    if (showDiscount) {
      tr.append(
        cell(
          hasPositiveDecimal(line.discount_percent)
            ? formatPercent(line.discount_percent)
            : '–',
          'num',
        ),
      );
    }
    tr.append(
      cell(formatPercent(line.tax_rate_percent), 'num'),
      cell(formatMoney(line.net_amount, item.currency_code), 'num'),
    );
    linesBody.append(tr);
  }
  show(el('#detail-lines-wrap'), item.lines.length > 0);
  show(el('#detail-lines-empty'), item.lines.length === 0);

  // Summer og betalingsstatus
  const totalsBox = el<HTMLDListElement>('#detail-totals');
  totalsBox.replaceChildren();
  if (hasPositiveDecimal(item.allowance_total)) {
    appendTotalRow(
      totalsBox,
      t('Linjesum eks. mva', 'Line subtotal excl. VAT'),
      formatMoney(item.line_total ?? item.net_total, item.currency_code),
    );
    const docDiscountLabel = localizedDocumentDiscount(
      item.document_discount_percent,
      item.document_discount_amount,
      item.currency_code,
    );
    appendTotalRow(
      totalsBox,
      docDiscountLabel === null
        ? t('Fakturarabatt', 'Invoice discount')
        : t(`Fakturarabatt (${docDiscountLabel})`, `Invoice discount (${docDiscountLabel})`),
      `-${formatMoney(item.allowance_total ?? '0', item.currency_code)}`,
    );
  }
  appendTotalRow(
    totalsBox,
    t('Sum eks. mva', 'Subtotal excl. VAT'),
    formatMoney(item.net_total, item.currency_code),
  );
  if (item.subtotals.length > 1) {
    for (const sub of item.subtotals) {
      appendTotalRow(
        totalsBox,
        t(`Mva ${formatPercent(sub.rate_percent)}`, `VAT ${formatPercent(sub.rate_percent)}`),
        formatMoney(sub.tax_amount, item.currency_code),
      );
    }
  }
  appendTotalRow(
    totalsBox,
    t('Merverdiavgift', 'VAT'),
    formatMoney(item.vat_total, item.currency_code),
  );
  appendTotalRow(
    totalsBox,
    isCredit ? t('Kreditnota totalt', 'Credit note total') : t('Å betale', 'Total due'),
    formatMoney(item.gross_total, item.currency_code),
    { grand: true },
  );

  let followUpStarted = false;
  const nextSep = (): boolean => {
    if (followUpStarted) return false;
    followUpStarted = true;
    return true;
  };

  if (isForeign) {
    if (item.vat_total_nok !== null && item.vat_total_nok !== undefined) {
      appendTotalRow(
        totalsBox,
        t('Mva i NOK (§ 5-1-1 nr. 6)', 'VAT in NOK (§ 5-1-1 no. 6)'),
        kroner(item.vat_total_nok),
        {
          sep: nextSep(),
        },
      );
    }
    if (item.gross_total_nok !== null && item.gross_total_nok !== undefined) {
      appendTotalRow(totalsBox, t('Totalt i NOK', 'Total in NOK'), kroner(item.gross_total_nok), {
        sep: nextSep(),
      });
    }
  }
  if (item.status === 'utstedt' && !isCredit) {
    if (hasPositiveDecimal(item.credited_amount)) {
      appendTotalRow(
        totalsBox,
        t('Kreditert', 'Credited'),
        formatMoney(item.credited_amount ?? '0', item.currency_code),
        { sep: nextSep() },
      );
    }
    if (
      hasPositiveDecimal(item.paid_amount) ||
      item.payment_state === 'betalt' ||
      item.payment_state === 'delvis_betalt' ||
      (item.payment_state === 'kreditert' && hasNonZeroDecimal(item.outstanding))
    ) {
      appendTotalRow(
        totalsBox,
        t('Betalt', 'Paid'),
        formatMoney(item.paid_amount ?? '0', item.currency_code),
        { sep: nextSep() },
      );
      appendTotalRow(
        totalsBox,
        t('Står igjen', 'Remaining'),
        formatMoney(item.outstanding ?? '0', item.currency_code),
        { tone: item.overdue ? 'warn' : undefined },
      );
    }
  }
  if (item.status === 'utstedt' && isCredit && hasPositiveDecimal(item.refunded_amount)) {
    appendTotalRow(
      totalsBox,
      t('Utbetalt / refundert', 'Paid out / refunded'),
      formatMoney(item.refunded_amount ?? '0', item.currency_code),
      { sep: nextSep() },
    );
    appendTotalRow(
      totalsBox,
      t('Gjenstår å utbetale', 'Remaining to refund'),
      formatMoney(item.remaining_refundable ?? '0', item.currency_code),
    );
  }

  // Merknad og merking
  const hasNote = item.note !== null && item.note.trim() !== '';
  const hasMarkings = item.markings.length > 0;
  const noteEl = el('#detail-note-text');
  noteEl.textContent = hasNote ? (item.note ?? '') : '';
  show(noteEl, hasNote);
  const markingsEl = el('#detail-markings');
  markingsEl.textContent = hasMarkings
    ? t(`Merking: ${item.markings.join(' · ')}`, `Markings: ${item.markings.join(' · ')}`)
    : '';
  show(markingsEl, hasMarkings);
  show(el('#detail-notes-section'), hasNote || hasMarkings);

  // Innbetalinger eller utbetalinger
  const payList = el<HTMLUListElement>('#detail-payments-list');
  payList.replaceChildren();
  if (isCredit && (item.refunds?.length ?? 0) > 0) {
    el('#detail-payments-title').textContent = t(
      'Registrerte utbetalinger',
      'Recorded payouts',
    );
    for (const entry of item.refunds ?? []) {
      const li = document.createElement('li');
      const amt = document.createElement('span');
      amt.className = 'amount';
      amt.textContent = formatMoney(entry.amount, item.currency_code);
      const where =
        entry.payment_account === '1900'
          ? t('kontant', 'cash')
          : t('fra banken', 'from bank');
      const extras: string[] = [];
      if (isForeign) {
        extras.push(t(`utbetalt ${kroner(entry.paid_nok)}`, `paid out ${kroner(entry.paid_nok)}`));
      }
      const fxRaw = entry.fx_gain_loss;
      const fxSign = decimalSign(fxRaw);
      if (fxSign > 0 && fxRaw !== undefined && fxRaw !== null) {
        const formatted = kroner(fxRaw);
        extras.push(t(`agio 8060: ${formatted}`, `FX gain 8060: ${formatted}`));
      } else if (fxSign < 0 && fxRaw !== undefined && fxRaw !== null) {
        const formatted = kroner(absDecimalString(fxRaw));
        extras.push(t(`disagio 8160: ${formatted}`, `FX loss 8160: ${formatted}`));
      }
      const extraText = extras.length > 0 ? ` (${extras.join(', ')})` : '';
      const meta = document.createElement('span');
      meta.className = 'payment-entry-meta';
      meta.textContent = t(
        `${isoDate(entry.refunded_on)}, ${where}, bilag ${entry.voucher_no}${extraText}`,
        `${isoDate(entry.refunded_on)}, ${where}, voucher ${entry.voucher_no}${extraText}`,
      );
      li.append(amt, meta);
      if (ctx.state.mayWriteBooks) {
        const revBtn = document.createElement('button');
        revBtn.type = 'button';
        revBtn.className = 'btn btn-ghost btn-small payment-reverse-btn';
        revBtn.textContent = t('Reverser', 'Reverse');
        revBtn.addEventListener('click', () =>
          void ctx.actions.undoRefund(item, entry.voucher_id, ctx.dom.detailStatus, revBtn),
        );
        li.append(revBtn);
      }
      payList.append(li);
    }
    show(el('#detail-payments-section'), true);
  } else if (!isCredit && item.payments.length > 0) {
    el('#detail-payments-title').textContent = t('Innbetalinger', 'Payments');
    for (const payment of item.payments) {
      const li = document.createElement('li');
      const amt = document.createElement('span');
      amt.className = 'amount';
      amt.textContent = formatMoney(payment.amount, item.currency_code);
      const meta = document.createElement('span');
      meta.className = 'payment-entry-meta';
      meta.textContent = paymentEntrySummary(item, payment);
      li.append(amt, meta);
      if (ctx.state.mayWriteBooks && isReversiblePayment(payment)) {
        const revBtn = document.createElement('button');
        revBtn.type = 'button';
        revBtn.className = 'btn btn-ghost btn-small payment-reverse-btn';
        revBtn.textContent = t('Reverser', 'Reverse');
        revBtn.addEventListener('click', () =>
          void ctx.actions.undoPayment(item, payment.voucher_id, ctx.dom.detailStatus, revBtn),
        );
        li.append(revBtn);
      }
      payList.append(li);
    }
    show(el('#detail-payments-section'), true);
  } else {
    show(el('#detail-payments-section'), false);
  }

  // Vedlegg
  const detailAtts = item.attachments ?? [];
  ctx.actions.renderReadOnlyAttachmentList(
    el<HTMLUListElement>('#detail-attachments-list'),
    item,
    detailAtts,
    undefined,
    ctx.dom.detailStatus,
  );
  show(el('#detail-attachments-section'), detailAtts.length > 0);
}

export function openDetail(ctx: FakturaContext, item: Faktura): void {
  ctx.actions.activateTab('fakturaer');
  const wasCompact = ctx.dom.listTableWrap.dataset.compact === 'true';
  const switched = ctx.state.viewing?.id !== item.id;
  ctx.actions.closePayment();
  ctx.actions.closeReminder();
  ctx.actions.closeWriteOff();
  ctx.actions.closeCredit();
  ctx.actions.closeRedate();
  ctx.actions.closeRefund();
  ctx.actions.closeAttachments();
  if (switched) {
    ctx.state.detailPdfOpen = false;
    ctx.state.editingDueDate = false;
    ctx.widgets.previewDetail.clear();
    setStatus(ctx.dom.detailStatus, '');
  }
  ctx.state.viewing = item;
  renderDetail(ctx, item);
  show(ctx.dom.detailCard, true);
  ctx.actions.syncOpenRowState();
  ctx.actions.focusActivePanel(item.id, ctx.dom.detailCard, wasCompact);
}

export function bindDetailEvents(ctx: FakturaContext): void {
  el('#detail-close').addEventListener('click', () => closeDetail(ctx));
}
