/**
 * Shared native `<dialog>` modals for inline KI invoice cards on `/` and `/ki/`:
 *
 * 1. `openInlineInvoicePdfDialog`: fetches the draft/issued PDF via
 *    `fetchFakturaPdf` (object URL, revoked on close) for safe inline preview.
 * 2. `openInlineInvoiceConfirmDialog`: two-state Confirm -> Sent modal so
 *    clicking «Utsted og send som EHF» / «Utsted fakturaen» inside `/` or
 *    `/ki/` always asks for explicit confirmation first, then transitions in
 *    place into a confirmation receipt saying that the invoice has been issued
 *    and sent.
 */
import {
  ApiError,
  fetchFakturaPdf,
  issueFaktura,
  sendFaktura,
  type Company,
  type EhfSending,
  type Faktura,
} from '../api';
import { bankAccountDisplayName, resolveInvoiceBankAccount } from '../bank_account_kinds';
import { show } from '../dom';
import { invoiceBilagHref } from '../faktura-detail';
import { isoDate, kontonummer, orgnummer } from '../format';
import { t } from '../i18n';
import type { Delivery } from '../peppol';
import { canInCompany, isTestCompany } from '../session';
import { createDownloadButton, downloadFakturaEhf, downloadFakturaPdf } from './downloads';
import {
  formatMoney,
  localizedSendingSentence,
  pdfInline,
} from './labels';

// --- 1. PDF Preview Modal -----------------------------------------------------

let pdfDialogEl: HTMLDialogElement | null = null;
let pdfObjectUrl: string | null = null;
let pdfLoadTicket = 0;

function revokePdfUrl(): void {
  if (pdfObjectUrl !== null) {
    URL.revokeObjectURL(pdfObjectUrl);
    pdfObjectUrl = null;
  }
}

function ensurePdfDialog(): HTMLDialogElement {
  if (pdfDialogEl !== null && pdfDialogEl.isConnected) return pdfDialogEl;
  const dialog = document.createElement('dialog');
  dialog.className = 'compact-preview-dialog';
  dialog.setAttribute('aria-labelledby', 'inline-inv-pdf-title');

  const head = document.createElement('header');
  head.className = 'compact-preview-dialog__head';
  const title = document.createElement('h2');
  title.className = 'compact-preview-dialog__title';
  title.id = 'inline-inv-pdf-title';
  title.textContent = t('Forhåndsvisning av utkast', 'Draft preview');

  const actions = document.createElement('div');
  actions.className = 'compact-preview-dialog__actions';

  const downloadBtn = document.createElement('button');
  downloadBtn.type = 'button';
  downloadBtn.className = 'btn btn-ghost btn-small';
  downloadBtn.dataset.role = 'download';
  downloadBtn.textContent = t('Last ned PDF', 'Download PDF');

  const editBtn = document.createElement('button');
  editBtn.type = 'button';
  editBtn.className = 'btn btn-ghost btn-small';
  editBtn.dataset.role = 'edit';
  editBtn.textContent = t('Rediger', 'Edit');

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'btn btn-primary btn-small';
  closeBtn.dataset.role = 'close';
  closeBtn.textContent = t('Lukk', 'Close');
  closeBtn.addEventListener('click', () => dialog.close());

  actions.append(downloadBtn, editBtn, closeBtn);
  head.append(title, actions);

  const body = document.createElement('div');
  body.className = 'compact-preview-dialog__body';

  const pane = document.createElement('div');
  pane.className = 'pdf-pane';
  pane.dataset.role = 'pane';

  const statusText = document.createElement('p');
  statusText.className = 'pdf-text';
  statusText.dataset.role = 'status';

  const frame = document.createElement('iframe');
  frame.className = 'pdf-frame';
  frame.dataset.role = 'frame';
  frame.title = t('Utkastet som PDF', 'Draft as PDF');
  frame.hidden = true;

  pane.append(statusText, frame);

  const fallback = document.createElement('p');
  fallback.className = 'pdf-text';
  fallback.dataset.role = 'fallback';
  fallback.hidden = true;
  fallback.textContent = t(
    'Nettleseren kan ikke vise PDF direkte inne i vinduet. Bruk «Last ned PDF» over for å åpne utkastet.',
    'The browser cannot display PDF inline. Use "Download PDF" above to open the draft.',
  );

  body.append(pane, fallback);
  dialog.append(head, body);

  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
  dialog.addEventListener('close', () => {
    pdfLoadTicket += 1;
    revokePdfUrl();
    frame.removeAttribute('src');
    show(frame, false);
  });

  document.body.append(dialog);
  pdfDialogEl = dialog;
  return dialog;
}

export function openInlineInvoicePdfDialog(options: {
  companyId: number;
  documentId: number;
  title?: string;
  onEdit?: () => void;
}): void {
  const dialog = ensurePdfDialog();
  const titleEl = dialog.querySelector<HTMLElement>('#inline-inv-pdf-title');
  const downloadEl = dialog.querySelector<HTMLButtonElement>('[data-role="download"]');
  const editEl = dialog.querySelector<HTMLButtonElement>('[data-role="edit"]');
  const paneEl = dialog.querySelector<HTMLElement>('[data-role="pane"]');
  const statusEl = dialog.querySelector<HTMLElement>('[data-role="status"]');
  const frameEl = dialog.querySelector<HTMLIFrameElement>('[data-role="frame"]');
  const fallbackEl = dialog.querySelector<HTMLElement>('[data-role="fallback"]');

  if (titleEl) titleEl.textContent = options.title ?? t('Forhåndsvisning av utkast', 'Draft preview');
  if (downloadEl) {
    downloadEl.onclick = () => {
      void downloadFakturaPdf(
        options.companyId,
        { id: options.documentId },
        downloadEl,
        statusEl,
      );
    };
  }
  if (editEl) {
    show(editEl, options.onEdit !== undefined);
    editEl.onclick = () => {
      dialog.close();
      options.onEdit?.();
    };
  }
  if (!dialog.open) dialog.showModal();
  if (!paneEl || !statusEl || !frameEl || !fallbackEl) return;

  show(paneEl, pdfInline);
  show(fallbackEl, !pdfInline);
  if (!pdfInline) return;

  const ticket = ++pdfLoadTicket;
  revokePdfUrl();
  show(frameEl, false);
  statusEl.textContent = t('Lager forhåndsvisningen …', 'Generating preview …');
  show(statusEl, true);

  void fetchFakturaPdf(options.companyId, options.documentId)
    .then((blob) => {
      if (ticket !== pdfLoadTicket || !dialog.open) return;
      if (blob === null) {
        statusEl.textContent = t(
          'Vi fikk ikke vist PDF-en her. Last den ned i stedet.',
          'Could not display the PDF here. Download it instead.',
        );
        show(statusEl, true);
        return;
      }
      pdfObjectUrl = URL.createObjectURL(blob);
      frameEl.src = `${pdfObjectUrl}#navpanes=0&view=Fit`;
      show(statusEl, false);
      show(frameEl, true);
    })
    .catch((error: unknown) => {
      if (ticket !== pdfLoadTicket || !dialog.open) return;
      statusEl.textContent =
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke vist PDF-en her.', 'Could not display the PDF here.');
      show(statusEl, true);
    });
}

// --- 2. Confirm -> Sent Two-State Modal --------------------------------------

export interface InlineInvoiceConfirmOptions {
  company: Company;
  draft: Faktura;
  delivery: Delivery;
  sendEhf: boolean;
  onIssued: (issued: Faktura, delivery: Delivery, sending: EhfSending | null) => void;
}

function makeSummaryRow(label: string, value: string, isTotal = false): HTMLDivElement {
  const row = document.createElement('div');
  row.className = isTotal
    ? 'inline-inv-dialog__row inline-inv-dialog__row--total'
    : 'inline-inv-dialog__row';
  const dt = document.createElement('dt');
  dt.textContent = label;
  const dd = document.createElement('dd');
  dd.textContent = value;
  row.append(dt, dd);
  return row;
}

function makeIconSvg(kind: 'send' | 'check' | 'warn'): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('width', '20');
  svg.setAttribute('height', '20');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  if (kind === 'check') {
    path.setAttribute('d', 'M4.5 10.5 8.2 14.2 15.5 6.5');
  } else if (kind === 'warn') {
    path.setAttribute('d', 'M10 6v4.5M10 13.8h.01');
  } else {
    path.setAttribute('d', 'M17.5 2.5 9.2 10.8M17.5 2.5 12.2 17.5 9.2 10.8 2.5 7.8 17.5 2.5Z');
  }
  svg.append(path);
  return svg;
}

let confirmDialogEl: HTMLDialogElement | null = null;
let confirmInFlight = false;

export function openInlineInvoiceConfirmDialog(options: InlineInvoiceConfirmOptions): void {
  if (confirmInFlight) return;
  if (confirmDialogEl !== null && confirmDialogEl.isConnected) {
    if (confirmDialogEl.open) confirmDialogEl.close();
    confirmDialogEl.remove();
  }

  const { company, draft, delivery: how, sendEhf } = options;
  const isTest = isTestCompany(company);
  const sendsOverEhf = sendEhf && how === 'ehf' && !isTest;
  confirmInFlight = false;

  const dialog = document.createElement('dialog');
  dialog.className = 'inline-inv-dialog';
  dialog.setAttribute('aria-labelledby', 'inline-inv-confirm-title');

  // --- Panel 1: Confirm ---
  const confirmPanel = document.createElement('div');
  confirmPanel.className = 'inline-inv-dialog__panel';

  const confirmHead = document.createElement('div');
  confirmHead.className = 'inline-inv-dialog__head';
  const confirmTitleGroup = document.createElement('div');
  confirmTitleGroup.className = 'inline-inv-dialog__title-group';
  const confirmIcon = document.createElement('span');
  confirmIcon.className = 'inline-inv-dialog__icon';
  confirmIcon.append(makeIconSvg(sendsOverEhf ? 'send' : 'check'));

  const confirmTextWrap = document.createElement('div');
  const confirmTitle = document.createElement('h2');
  confirmTitle.className = 'inline-inv-dialog__title';
  confirmTitle.id = 'inline-inv-confirm-title';
  confirmTitle.textContent = sendsOverEhf
    ? t('Utsted og send som EHF?', 'Issue and send as EHF?')
    : isTest
      ? t('Utsted testfaktura?', 'Issue test invoice?')
      : how === 'ehf' && !sendEhf
        ? t('Utsted uten å sende?', 'Issue without sending?')
        : t('Utsted fakturaen?', 'Issue the invoice?');

  const confirmLead = document.createElement('p');
  confirmLead.className = 'inline-inv-dialog__lead';
  confirmLead.textContent = sendsOverEhf
    ? t(
        'Fakturaen bokføres og sendes rett inn i kundens regnskapssystem over Peppol.',
        "The invoice is posted and sent straight into the customer's accounting system over Peppol.",
      )
    : isTest
      ? t(
          'Bokføres bare i testregnskapet. Ingenting sendes til kunden.',
          'Posted to the test ledger only. Nothing is sent to the customer.',
        )
      : t(
          'Fakturaen får nummer i serien og bokføres i regnskapet.',
          'The invoice receives a sequence number and is posted to the ledger.',
        );
  confirmTextWrap.append(confirmTitle, confirmLead);
  confirmTitleGroup.append(confirmIcon, confirmTextWrap);
  confirmHead.append(confirmTitleGroup);

  const summaryDl = document.createElement('dl');
  summaryDl.className = 'inline-inv-dialog__summary';
  const buyerDisplay = draft.buyer_orgnr
    ? `${draft.buyer_name} (${orgnummer(draft.buyer_orgnr)})`
    : draft.buyer_name;
  summaryDl.append(makeSummaryRow(t('Mottaker', 'Recipient'), buyerDisplay));
  if (draft.due_date) {
    summaryDl.append(makeSummaryRow(t('Forfall', 'Due date'), isoDate(draft.due_date)));
  }
  const deliveryDesc = isTest
    ? t('Test-PDF (sendes ikke)', 'Test PDF (not sent)')
    : sendsOverEhf
      ? t('EHF over Peppol (sendes nå)', 'EHF over Peppol (sent now)')
      : how === 'ehf' && !sendEhf
        ? t('Utstedes uten å sende (kan sendes senere)', 'Issued without sending (can be sent later)')
        : t('PDF (last ned og send selv)', 'PDF (download and send yourself)');
  summaryDl.append(makeSummaryRow(t('Levering', 'Delivery'), deliveryDesc));
  if (draft.seller_bank_account) {
    const acctName = bankAccountDisplayName(
      resolveInvoiceBankAccount(draft, company.bank_accounts),
    );
    const acctText = acctName
      ? `${kontonummer(draft.seller_bank_account)} (${acctName})`
      : kontonummer(draft.seller_bank_account);
    summaryDl.append(makeSummaryRow(t('Betales til', 'Pay to'), acctText));
  }
  summaryDl.append(
    makeSummaryRow(
      t('Å betale', 'Total due'),
      formatMoney(draft.gross_total, draft.currency_code),
      true,
    ),
  );

  const legalNote = document.createElement('p');
  legalNote.className = 'inline-inv-dialog__legal';
  legalNote.textContent = isTest
    ? t(
        'Testfakturaer merkes som TESTFAKTURA uten lovpålagt fakturanummer.',
        'Test invoices are marked TEST INVOICE without a statutory invoice number.',
      )
    : t(
        'Utstedelse er endelig: fakturaen kan etterpå bare rettes med kreditnota.',
        'Issuing is final: afterwards the invoice can only be corrected with a credit note.',
      );

  const confirmError = document.createElement('p');
  confirmError.className = 'inline-inv-dialog__error';
  confirmError.setAttribute('role', 'alert');
  confirmError.hidden = true;

  const confirmActions = document.createElement('div');
  confirmActions.className = 'inline-inv-dialog__actions';
  const cancelBtn = document.createElement('button');
  cancelBtn.type = 'button';
  cancelBtn.className = 'btn btn-ghost';
  cancelBtn.textContent = t('Avbryt', 'Cancel');
  cancelBtn.addEventListener('click', () => {
    if (!confirmInFlight) dialog.close();
  });

  const proceedBtn = document.createElement('button');
  proceedBtn.type = 'button';
  proceedBtn.className = 'btn btn-primary';
  const proceedDefaultLabel = sendsOverEhf
    ? t('Bekreft og send som EHF', 'Confirm and send as EHF')
    : t('Bekreft og utsted', 'Confirm and issue');
  proceedBtn.textContent = proceedDefaultLabel;

  confirmActions.append(cancelBtn, proceedBtn);
  confirmPanel.append(confirmHead, summaryDl, legalNote, confirmError, confirmActions);

  // --- Panel 2: Sent / Issued Confirmation ---
  const donePanel = document.createElement('div');
  donePanel.className = 'inline-inv-dialog__panel';
  donePanel.hidden = true;

  function renderDonePanel(issued: Faktura, sending: EhfSending | null, sendError: string | null): void {
    donePanel.replaceChildren();
    const sendFailed = sendError !== null || sending?.status === 'failed';
    const wasSentEhf = sendsOverEhf && !sendFailed && sending !== null;

    const doneHead = document.createElement('div');
    doneHead.className = 'inline-inv-dialog__head';
    const doneTitleGroup = document.createElement('div');
    doneTitleGroup.className = 'inline-inv-dialog__title-group';
    const doneIcon = document.createElement('span');
    doneIcon.className = 'inline-inv-dialog__icon';
    if (sendFailed) doneIcon.dataset.tone = 'warn';
    doneIcon.append(makeIconSvg(sendFailed ? 'warn' : 'check'));

    const docNo = issued.document_number ?? '';
    const doneTextWrap = document.createElement('div');
    const doneTitle = document.createElement('h2');
    doneTitle.className = 'inline-inv-dialog__title';
    doneTitle.id = 'inline-inv-done-title';
    doneTitle.textContent = wasSentEhf
      ? t(`Faktura ${docNo} er utstedt og sendt som EHF`, `Invoice ${docNo} issued and sent as EHF`)
      : sendFailed
        ? t(
            `Faktura ${docNo} er utstedt, men EHF-sendingen feilet`,
            `Invoice ${docNo} issued, but EHF sending failed`,
          )
        : t(`Faktura ${docNo} er utstedt`, `Invoice ${docNo} has been issued`);

    const doneLead = document.createElement('p');
    doneLead.className = 'inline-inv-dialog__lead';
    const postedPart =
      issued.voucher_id !== null
        ? t('Den er bokført i regnskapet. ', 'It has been posted to the ledger. ')
        : '';
    if (sending !== null) {
      doneLead.textContent = `${postedPart}${localizedSendingSentence(sending)}`;
    } else if (sendError !== null) {
      doneLead.textContent = `${postedPart}${sendError}`;
    } else if (isTest) {
      doneLead.textContent = t(
        'Testfakturaen er lagret i testregnskapet og sendes ikke.',
        'The test invoice is saved in the test ledger and is not sent.',
      );
    } else if (how === 'ehf' && !sendEhf) {
      doneLead.textContent = `${postedPart}${t(
        'EHF-filen er klar, men ikke sendt ennå.',
        'The EHF file is ready, but not sent yet.',
      )}`;
    } else {
      doneLead.textContent = `${postedPart}${t(
        'Last ned PDF-en og send den til kunden.',
        'Download the PDF and send it to the customer.',
      )}`;
    }
    doneTextWrap.append(doneTitle, doneLead);
    doneTitleGroup.append(doneIcon, doneTextWrap);
    doneHead.append(doneTitleGroup);

    const doneDl = document.createElement('dl');
    doneDl.className = 'inline-inv-dialog__summary';
    doneDl.append(makeSummaryRow(t('Mottaker', 'Recipient'), issued.buyer_name));
    if (issued.due_date) {
      doneDl.append(makeSummaryRow(t('Forfall', 'Due date'), isoDate(issued.due_date)));
    }
    if (issued.payment_reference) {
      doneDl.append(makeSummaryRow('KID', issued.payment_reference));
    }
    doneDl.append(
      makeSummaryRow(
        t('Beløp', 'Amount'),
        formatMoney(issued.gross_total, issued.currency_code),
        true,
      ),
    );

    const retryError = document.createElement('p');
    retryError.className = 'inline-inv-dialog__error';
    retryError.setAttribute('role', 'alert');
    retryError.hidden = true;

    const linksRow = document.createElement('div');
    linksRow.className = 'inline-inv-dialog__links';
    const pdfBtn = createDownloadButton(
      t('Last ned PDF', 'Download PDF'),
      'btn-link',
      (btn) => downloadFakturaPdf(company.id, issued, btn, retryError),
    );
    linksRow.append(pdfBtn);

    if (issued.has_ehf) {
      const ehfBtn = createDownloadButton(
        t('Last ned EHF', 'Download EHF'),
        'btn-link',
        (btn) => downloadFakturaEhf(company.id, issued, btn, retryError),
      );
      linksRow.append(ehfBtn);
    }
    const bilagHref = canInCompany(company, 'ledger:read') ? invoiceBilagHref(issued) : null;
    if (bilagHref !== null) {
      const bilagLink = document.createElement('a');
      bilagLink.className = 'btn-link';
      bilagLink.href = bilagHref;
      bilagLink.textContent = t('Se bilaget i regnskapet', 'View ledger voucher');
      linksRow.append(bilagLink);
    }
    const openFakturaLink = document.createElement('a');
    openFakturaLink.className = 'btn-link';
    openFakturaLink.href = `/faktura/#faktura-${issued.id}`;
    openFakturaLink.textContent = t('Åpne i Faktura', 'Open in Invoices');
    linksRow.append(openFakturaLink);

    const doneActions = document.createElement('div');
    doneActions.className = 'inline-inv-dialog__actions';
    if (sendFailed && issued.has_ehf) {
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'btn btn-ghost';
      retryBtn.textContent = t('Prøv EHF-sending på nytt', 'Retry EHF sending');
      retryBtn.addEventListener('click', async () => {
        if (confirmInFlight || retryBtn.disabled) return;
        confirmInFlight = true;
        retryBtn.disabled = true;
        retryBtn.textContent = t('Sender EHF …', 'Sending EHF …');
        show(retryError, false);
        try {
          const resent = await sendFaktura(company.id, issued.id);
          const updatedIssued = { ...issued, ehf_sending: resent };
          options.onIssued(updatedIssued, how, resent);
          if (dialog.isConnected) renderDonePanel(updatedIssued, resent, null);
        } catch (err: unknown) {
          retryBtn.disabled = false;
          retryBtn.textContent = t('Prøv EHF-sending på nytt', 'Retry EHF sending');
          retryError.textContent =
            err instanceof ApiError
              ? err.message
              : t('Sendingen feilet.', 'Sending failed.');
          show(retryError, true);
        } finally {
          confirmInFlight = false;
        }
      });
      doneActions.append(retryBtn);
    }

    const closeDoneBtn = document.createElement('button');
    closeDoneBtn.type = 'button';
    closeDoneBtn.className = 'btn btn-primary';
    closeDoneBtn.textContent = t('Ferdig', 'Done');
    closeDoneBtn.addEventListener('click', () => dialog.close());
    doneActions.append(closeDoneBtn);

    donePanel.append(doneHead, doneDl, retryError, linksRow, doneActions);
    dialog.setAttribute('aria-labelledby', 'inline-inv-done-title');
    show(confirmPanel, false);
    show(donePanel, true);
    closeDoneBtn.focus();
  }

  proceedBtn.addEventListener('click', async () => {
    if (confirmInFlight) return;
    confirmInFlight = true;
    proceedBtn.disabled = true;
    cancelBtn.disabled = true;
    show(confirmError, false);
    proceedBtn.textContent = t('Utsteder …', 'Issuing …');
    try {
      const issued = await issueFaktura(company.id, draft.id);
      let sending: EhfSending | null = issued.ehf_sending;
      let sendError: string | null = null;
      if (sendsOverEhf) {
        proceedBtn.textContent = t('Sender som EHF …', 'Sending as EHF …');
        try {
          sending = await sendFaktura(company.id, issued.id);
        } catch (err: unknown) {
          sendError =
            err instanceof ApiError
              ? err.message
              : t('Fakturaen ble ikke sendt som EHF.', 'The invoice was not sent as EHF.');
        }
      }
      const finalIssued: Faktura = sending !== null ? { ...issued, ehf_sending: sending } : issued;
      confirmInFlight = false;
      options.onIssued(finalIssued, how, sending);
      renderDonePanel(finalIssued, sending, sendError);
    } catch (err: unknown) {
      confirmInFlight = false;
      proceedBtn.disabled = false;
      cancelBtn.disabled = false;
      proceedBtn.textContent = proceedDefaultLabel;
      confirmError.textContent =
        err instanceof ApiError
          ? err.message
          : t('Utstedelsen feilet. Prøv igjen.', 'Issuing failed. Please try again.');
      show(confirmError, true);
    }
  });

  dialog.addEventListener('cancel', (event) => {
    if (confirmInFlight) event.preventDefault();
  });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog && !confirmInFlight) dialog.close();
  });
  dialog.addEventListener('close', () => {
    dialog.remove();
    if (confirmDialogEl === dialog) confirmDialogEl = null;
  });

  dialog.append(confirmPanel, donePanel);
  document.body.append(dialog);
  confirmDialogEl = dialog;
  dialog.showModal();
  proceedBtn.focus();
}
