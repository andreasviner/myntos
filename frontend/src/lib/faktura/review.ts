/**
 * Inline PDF preview pane, invoice review card, delivery preview, summary, and issued receipt step.
 */
import {
  ApiError,
  fetchFakturaPdf,
  getPeppolRecipient,
  type Faktura,
  type PeppolStanding,
  type Violation,
} from '../api';
import { bankAccountDisplayName, resolveInvoiceBankAccount } from '../bank_account_kinds';
import { counterpartyInitials } from '../compact_card';
import { el, setStatus, show } from '../dom';
import { invoiceBilagHref } from '../faktura-detail';
import { isoDate } from '../format';
import { t } from '../i18n';
import {
  delivery,
  sendable,
  type Delivery,
} from '../peppol';
import { isTestCompany } from '../session';
import { bindDownloadAnchor, downloadFakturaEhf, downloadFakturaPdf } from './downloads';
import { revealFormFields } from './draft_ai';
import { triggerMergedFakturaPdfDownload } from './merged_pdf';
import {
  formatMoney,
  localizedDeliverySentence,
  localizedIssueAndSendLabel,
  localizedIssueLabel,
  localizedIssueOnlyLabel,
  localizedSendAgainLabel,
  localizedSendLabel,
  localizedSendingSentence,
  pdfInline,
} from './labels';
import {
  compactDeliveryLabel,
  compactInvoiceLines,
  compactInvoiceSubtitle,
  compactInvoiceSummaryRows,
  compactPaymentMeta,
  type CompactInvoiceRow,
} from './compact_review';
import { renderSummary } from './review_summary';
import type { FakturaContext, PdfPreviewHandle } from './state';

function createCompactRow(item: CompactInvoiceRow): HTMLDivElement {
  const row = document.createElement('div');
  row.className = item.stacked ? 'compact-row compact-row--stack' : 'compact-row';
  const dt = document.createElement('dt');
  dt.className = 'compact-row__label';
  dt.textContent = item.label;
  const dd = document.createElement('dd');
  dd.className = item.numeric
    ? 'compact-row__value compact-row__value--num'
    : 'compact-row__value';
  if (item.valueId !== undefined) dd.id = item.valueId;
  dd.textContent = item.value;
  row.append(dt, dd);
  return row;
}

function renderCompactInvoiceCard(
  ctx: FakturaContext,
  saved: Faktura,
  options: { fromKi?: boolean } = {},
): void {
  const isTest = isTestCompany(ctx.state.company);
  const buyerName = saved.buyer_name.trim() || t('Uten kjøper', 'No buyer');
  show(ctx.dom.reviewKiRow, Boolean(options.fromKi));
  ctx.dom.reviewCompactAvatar.textContent = counterpartyInitials(buyerName, 'F');
  ctx.dom.reviewCompactBuyer.textContent = buyerName;
  if (saved.buyer_name.trim() !== '') {
    ctx.dom.reviewCompactBuyer.setAttribute('data-no-translate', '');
  } else {
    ctx.dom.reviewCompactBuyer.removeAttribute('data-no-translate');
  }
  ctx.dom.reviewCompactSub.textContent = compactInvoiceSubtitle(saved, {
    nextDocNumber: ctx.state.nextDocNumber,
    isTest,
  });
  ctx.dom.reviewCompactTotal.textContent = formatMoney(saved.gross_total, saved.currency_code);

  const linesEl = ctx.dom.reviewCompactLines;
  linesEl.replaceChildren();

  const unitLabelOf = (code: string): string =>
    ctx.state.catalogue.units.find((entry) => entry.code === code)?.label ?? code;
  const lineItems = compactInvoiceLines(saved.lines, saved.currency_code, unitLabelOf);
  for (const item of lineItems) {
    const li = document.createElement('li');
    li.className = 'compact-line';
    const main = document.createElement('div');
    main.className = 'compact-line__main';
    const desc = document.createElement('span');
    desc.className = 'compact-line__desc';
    desc.textContent = item.description;
    desc.setAttribute('data-no-translate', '');
    const meta = document.createElement('span');
    meta.className = 'compact-line__meta';
    meta.textContent = item.meta;
    main.append(desc, meta);
    const amount = document.createElement('span');
    amount.className = 'compact-row__value compact-row__value--num';
    amount.textContent = item.amount;
    li.append(main, amount);
    linesEl.append(li);
  }
  show(linesEl, lineItems.length > 0);

  const rowsEl = ctx.dom.reviewCompactRows;
  rowsEl.replaceChildren();

  const summaryRows = compactInvoiceSummaryRows(saved, {
    delivery: ctx.state.reviewDelivery,
    waiting: true,
    isTest,
    companyCity: ctx.state.company.city,
  });
  for (const row of summaryRows) {
    rowsEl.append(createCompactRow(row));
  }

  const accountName = bankAccountDisplayName(
    resolveInvoiceBankAccount(saved, ctx.state.company.bank_accounts),
  );
  const paymentMeta = compactPaymentMeta(saved, {
    nextKid: ctx.state.nextKid,
    isTest,
    accountName,
  });
  ctx.dom.reviewCompactCalloutText.textContent = paymentMeta ?? '';
  show(ctx.dom.reviewCompactCallout, paymentMeta !== null);
  ctx.dom.reviewCompactCallout.classList.toggle('compact-callout--ok', !isTest);
  ctx.dom.reviewCompactCallout.classList.toggle('compact-callout--warn', isTest);
}

export function showStep(ctx: FakturaContext, step: 'form' | 'review' | 'done'): void {
  if (step !== 'review') {
    ctx.state.deliveryAsk += 1;
    if (ctx.dom.reviewPdfDialog.open) ctx.dom.reviewPdfDialog.close();
    ctx.widgets.previewReview.clear();
  }
  const wantForm = step === 'form' && ctx.state.mayWrite;
  show(el('#form-card'), wantForm);
  show(el('#cancel-edit-faktura'), wantForm && ctx.state.editing !== null);
  show(el('#review-card'), step === 'review');
  show(el('#done-card'), step === 'done');
}

// --- Se over ----------------------------------------------------------------------
//
// What used to be a window.confirm() with one sentence in it. An alert cannot
// show what § 5-1 found, cannot show what the buyer is about to receive, and
// cannot be read twice, and the thing it guards is irreversible.

/**
 * Draw the review for a saved draft, and say whether it may be issued.
 *
 * `violations` comes from the backend rather than from anything computed here:
 * the checks that run at issue are the ones that decide, and a second opinion
 * in the browser could only ever disagree with the one that matters.
 */
export function renderReview(
  ctx: FakturaContext,
  saved: Faktura,
  violations: Violation[],
  options: { fromKi?: boolean } = {},
): void {
  renderSummary(ctx, saved);
  renderCompactInvoiceCard(ctx, saved, options);
  const reviewPdfAnchor = el<HTMLAnchorElement>('#review-pdf');
  bindDownloadAnchor(reviewPdfAnchor, () =>
    downloadFakturaPdf(ctx.state.company.id, saved, reviewPdfAnchor, el('#review-status')),
  );
  const reviewMergedBtn = el<HTMLButtonElement>('#review-pdf-merged');
  const hasReviewAttachments = (saved.attachments?.length ?? 0) > 0;
  show(reviewMergedBtn, hasReviewAttachments);
  reviewMergedBtn.onclick = hasReviewAttachments
    ? () => void triggerMergedFakturaPdfDownload(ctx.state.company.id, saved, reviewMergedBtn, el('#review-status'))
    : null;
  bindDownloadAnchor(ctx.dom.reviewDialogPdf, () =>
    downloadFakturaPdf(ctx.state.company.id, saved, ctx.dom.reviewDialogPdf, el('#review-status')),
  );
  if (ctx.dom.reviewPdfDialog.open) {
    ctx.dom.reviewPdfDialog.close();
  }
  ctx.widgets.previewReview.clear();
  ctx.dom.reviewMoreDetails.open = false;

  const list = el<HTMLUListElement>('#violations');
  list.replaceChildren();
  // Blocking first: the ones that have to be acted on are the ones to read.
  const ordered = [
    ...violations.filter((v) => v.severity === 'blokkerende'),
    ...violations.filter((v) => v.severity !== 'blokkerende'),
  ];
  for (const violation of ordered) {
    const item = document.createElement('li');
    item.dataset.severity = violation.severity;
    const message = document.createElement('span');
    message.textContent = violation.message;
    const rule = document.createElement('span');
    rule.className = 'rule';
    rule.textContent = violation.rule;
    item.append(message, rule);
    if (violation.field === 'vat_threshold') {
      const actions = document.createElement('div');
      actions.className = 'vat-threshold-actions';
      actions.style.cssText = 'display:flex;flex-wrap:wrap;gap:0.5rem;margin-top:0.45rem;align-items:center;';
      const alreadyHasNote = (saved.note ?? '').toLowerCase().includes('etterfaktur') ||
        (saved.note ?? '').toLowerCase().includes('invoiced once');
      if (!alreadyHasNote) {
        const addNoteBtn = document.createElement('button');
        addNoteBtn.type = 'button';
        addNoteBtn.className = 'btn btn-ghost btn-small';
        addNoteBtn.textContent = t(
          'Legg til etterfaktureringsmerknad',
          'Add supplemental VAT note',
        );
        addNoteBtn.addEventListener('click', () => {
          const noteField = ctx.dom.form.elements.namedItem('note');
          if (noteField instanceof HTMLTextAreaElement) {
            const standardNote =
              saved.language === 'en'
                ? 'The business is registering for Norwegian VAT (Merverdiavgiftsregisteret). VAT will be invoiced once registration is approved.'
                : 'Virksomheten er under registrering i Merverdiavgiftsregisteret. Merverdiavgift vil bli etterfakturert så snart registreringen er godkjent.';
            noteField.value = noteField.value.trim()
              ? `${noteField.value.trim()}\n${standardNote}`
              : standardNote;
          }
          ctx.dom.noteDetails.open = true;
          ctx.actions.updateNoteSummary();
          revealFormFields(ctx);
          showStep(ctx, 'form');
          ctx.dom.noteDetails.scrollIntoView({ behavior: 'smooth', block: 'center' });
        });
        actions.append(addNoteBtn);
      }
      const wizardLink = document.createElement('a');
      wizardLink.className = 'btn btn-ghost btn-small';
      wizardLink.href = '/mva-registrering/';
      wizardLink.textContent = t('Åpne mva-registrering →', 'Open VAT registration →');
      actions.append(wizardLink);
      item.append(actions);
    }
    list.append(item);
  }

  const blocking = ordered.filter((v) => v.severity === 'blokkerende');
  const warnings = ordered.length - blocking.length;
  const findingsBox = el('#review-findings');
  show(findingsBox, ordered.length > 0);
  if (blocking.length > 0) {
    findingsBox.dataset.tone = 'error';
  } else if (warnings > 0) {
    findingsBox.dataset.tone = 'warn';
  } else {
    delete findingsBox.dataset.tone;
  }
  el('#findings-title').textContent =
    blocking.length > 0
      ? t(
          `${blocking.length} ting må rettes først`,
          blocking.length === 1
            ? '1 item must be fixed first'
            : `${blocking.length} items must be fixed first`,
        )
      : t(
          `${warnings} ting er verdt å vite`,
          warnings === 1 ? '1 thing worth knowing' : `${warnings} things worth knowing`,
        );

  el('#review-lead').textContent =
    blocking.length > 0
      ? t(
          'Utkastet er lagret. Fakturaen kan ikke utstedes slik den står nå.',
          'The draft is saved. The invoice cannot be issued as it currently stands.',
        )
      : t(
          'Utkastet er lagret. Les gjennom, så utsteder du den herfra.',
          'The draft is saved. Review it, then issue it from here.',
        );
  void renderDelivery(ctx, saved, blocking.length > 0);
  showStep(ctx, 'review');
  el('#review-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

/**
 * Ask whether the customer can receive this invoice over Peppol, and set the
 * review's buttons and note by the answer.
 *
 * Asked here rather than at the press: the review is the only confirmation
 * an EHF send gets, so it has to say where the invoice goes before the
 * button that sends it can be pressed. Until the answer is in, the buttons
 * say what the answer usually is, and wait.
 */
export async function renderDelivery(ctx: FakturaContext, saved: Faktura, blocked: boolean): Promise<void> {
  const ask = ++ctx.state.deliveryAsk;
  const orgnr = saved.buyer_orgnr;
  const asking = !blocked && ctx.state.peppol?.can_send === true && Boolean(orgnr);
  drawDelivery(ctx, saved, blocked, delivery(saved, ctx.state.peppol, null), asking);
  if (!asking || !orgnr) return;
  let receives: boolean | null = null;
  try {
    receives = (await getPeppolRecipient(ctx.state.company.id, orgnr)).can_receive;
  } catch {
    // Not asked is not a no; delivery() explains why the send then goes.
  }
  if (ask !== ctx.state.deliveryAsk) return;
  drawDelivery(ctx, saved, blocked, delivery(saved, ctx.state.peppol, receives), false);
}

export function drawDelivery(ctx: FakturaContext, saved: Faktura, blocked: boolean, how: Delivery, waiting: boolean): void {
  ctx.state.reviewDelivery = how;
  const sends = how === 'ehf';
  const setupBlocked = how === 'not-registered';
  ctx.dom.issueButton.textContent = sends ? localizedIssueAndSendLabel() : localizedIssueLabel();
  ctx.dom.issueButton.disabled = blocked || waiting || setupBlocked;
  ctx.dom.issueOnlyButton.textContent = localizedIssueOnlyLabel();
  ctx.dom.issueOnlyButton.disabled = waiting;
  show(ctx.dom.issueOnlyButton, sends && !blocked && !setupBlocked);
  const confirmed = ctx.state.peppol?.company_confirmed === true;
  show(el('#review-efaktura'), setupBlocked);
  show(el('#review-efaktura-confirm'), setupBlocked && !confirmed && ctx.state.mayRegister);
  show(el('#review-efaktura-activate'), setupBlocked && confirmed && ctx.state.mayRegister);
  if (!setupBlocked) {
    setStatus(el('#review-efaktura-status'), '');
    show(el('#review-efaktura-settings'), false);
  }
  const deliveryCell = document.getElementById('review-compact-delivery');
  if (deliveryCell !== null) {
    deliveryCell.textContent = compactDeliveryLabel(how, {
      waiting,
      isTest: isTestCompany(ctx.state.company),
    });
  }
  const where = localizedDeliverySentence(how, saved, ctx.state.catalogue.e_invoice_mandatory_from);
  const isTest = isTestCompany(ctx.state.company);
  el('#review-note').textContent =
    blocked || setupBlocked
      ? t(
          'Rett det som står over før du utsteder. Ingenting er utstedt, og utkastet ligger trygt.',
          'Fix the items above before issuing. Nothing has been issued, and the draft is safely saved.',
        )
      : isTest
        ? t(
            'Testfaktura: fakturaen bokføres i testregnskapet, men får ikke lovpålagt fakturanummer og merkes som TESTFAKTURA på PDF-en. Ingenting sendes via EHF eller e-post.',
            'Test invoice: the invoice is posted to the test ledger, gets no statutory invoice number, and is marked TEST INVOICE on the PDF. Nothing is sent via EHF or email.',
          )
        : t(
            'Utstedelse er endelig: fakturaen får nummer i en ubrutt serie, bokføres, og kan etterpå bare rettes med kreditnota.',
            'Issuing is final: the invoice receives a number in an unbroken sequence, is posted to the ledger, and can afterwards only be corrected with a credit note.',
          ) + (where === null ? '' : ` ${where}`);
}

/**
 * Show a document's PDF in one of the preview panes (review, issued receipt, or detail view).
 *
 * Each pane keeps a ticket, because pressing «Se over fakturaen» twice leaves
 * two renders in flight and the slower one must not paint over the newer. The
 * old object URL is released when a new one replaces it or when cleared, or
 * the tab would hold every rendered PDF on this visit.
 */
export function pdfPreview(ctx: FakturaContext, name: 'review' | 'done' | 'detail'): PdfPreviewHandle {
  const pane = el<HTMLDivElement>(`#${name}-preview`);
  const frame = el<HTMLIFrameElement>(`#${name}-preview-frame`);
  const text = el<HTMLParagraphElement>(`#${name}-preview-text`);
  let ticket = 0;
  let url: string | null = null;

  const clear = (): void => {
    ticket += 1;
    if (url !== null) {
      URL.revokeObjectURL(url);
      url = null;
    }
    frame.classList.remove('is-reloading');
    frame.removeAttribute('src');
    show(frame, false);
    text.textContent = '';
    show(text, false);
    show(pane, false);
  };

  const load = (documentId: number, title: string): void => {
    show(pane, pdfInline);
    if (!pdfInline) return;
    const mine = ++ticket;
    const reloading = url !== null && !frame.hidden;
    if (reloading) {
      frame.classList.add('is-reloading');
    } else {
      show(frame, false);
      text.textContent = t('Lager forhåndsvisningen …', 'Generating preview …');
      show(text, true);
    }
    const fail = (message: string): void => {
      if (mine !== ticket) return;
      frame.classList.remove('is-reloading');
      show(frame, false);
      text.textContent = message;
      show(text, true);
    };
    void fetchFakturaPdf(ctx.state.company.id, documentId)
      .then((blob) => {
        if (mine !== ticket) return;
        if (blob === null) {
          fail(
            t(
              'Vi fikk ikke vist PDF-en her. Last den ned i stedet.',
              'Could not display the PDF here. Download it instead.',
            ),
          );
          return;
        }
        const previousUrl = url;
        url = URL.createObjectURL(blob);
        frame.title = title;
        // Chrome opens a PDF with its page sidebar showing and the page at
        // well under half size, which in a frame this wide leaves the invoice
        // too small to read. Fullscreen review uses view=Fit so the whole A4
        // page fits on screen at once; embedded panes use view=FitH.
        const viewParam = name === 'review' ? 'Fit' : 'FitH';
        frame.src = `${url}#navpanes=0&view=${viewParam}`;
        frame.classList.remove('is-reloading');
        show(text, false);
        show(frame, true);
        if (previousUrl !== null) URL.revokeObjectURL(previousUrl);
      })
      .catch((error: unknown) => {
        fail(
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke vist PDF-en her.', 'Could not display the PDF here.'),
        );
      });
  };

  return { load, clear };
}

/**
 * The issued document, with its two files, where the person who issued it is looking.
 *
 * `how` is how the review said it would reach the customer, and `sending`
 * whether it is on its way now; what came of the send is the line and the
 * status under the hint, which change after it is drawn.
 */
export function renderDone(ctx: FakturaContext, issued: Faktura, how: Delivery, sending: boolean): void {
  ctx.actions.closeDetail();
  el('#done-title').textContent = t(
    `Faktura ${issued.document_number ?? ''} er utstedt`,
    `Invoice ${issued.document_number ?? ''} has been issued`,
  );
  const dueStr = issued.due_date === null ? '-' : isoDate(issued.due_date);
  const kidStr = issued.payment_reference === null ? '' : `, KID ${issued.payment_reference}`;
  el('#done-hint').textContent =
    t(
      `${formatMoney(issued.gross_total, issued.currency_code)} til ${issued.buyer_name}, forfall ${dueStr}${kidStr}. `,
      `${formatMoney(issued.gross_total, issued.currency_code)} to ${issued.buyer_name}, due ${dueStr}${kidStr}. `,
    ) +
    // Said only when the answer carries the voucher, so the page never claims
    // a posting it was not told about.
    (issued.voucher_id === null
      ? ''
      : t('Den er bokført i regnskapet. ', 'It has been posted to the ledger. ')) +
    doneFiles(ctx, issued, how, sending);
  ctx.state.shown = issued;
  ctx.state.shownDelivery = how;
  renderDoneSending(ctx, issued);
  const doneStatus = el('#done-status');
  setStatus(doneStatus, '');
  const donePdfLink = el<HTMLAnchorElement>('#done-pdf');
  bindDownloadAnchor(donePdfLink, () =>
    downloadFakturaPdf(ctx.state.company.id, issued, donePdfLink, doneStatus),
  );
  const doneAtts = issued.attachments ?? [];
  let doneMergedBtn = document.getElementById('done-pdf-merged') as HTMLButtonElement | null;
  if (doneMergedBtn === null) {
    doneMergedBtn = document.createElement('button');
    doneMergedBtn.type = 'button';
    doneMergedBtn.id = 'done-pdf-merged';
    doneMergedBtn.className = 'btn btn-soft';
    doneMergedBtn.textContent = t('Last ned PDF med vedlegg', 'Download PDF with attachments');
    donePdfLink.insertAdjacentElement('afterend', doneMergedBtn);
  }
  show(doneMergedBtn, doneAtts.length > 0);
  doneMergedBtn.onclick =
    doneAtts.length > 0
      ? () =>
          void triggerMergedFakturaPdfDownload(
            ctx.state.company.id,
            issued,
            doneMergedBtn!,
            doneStatus,
          )
      : null;
  const ehf = el<HTMLAnchorElement>('#done-ehf');
  bindDownloadAnchor(ehf, () =>
    downloadFakturaEhf(ctx.state.company.id, issued, ehf, doneStatus),
  );
  show(ehf, issued.has_ehf);
  ctx.actions.renderReadOnlyAttachmentList(
    el<HTMLUListElement>('#done-attachments-list'),
    issued,
    doneAtts,
    undefined,
    doneStatus,
  );
  show(el('#done-attachments'), doneAtts.length > 0);
  // /bilag/ has no address for one voucher, but its search reads the line
  // text, and every line of an invoice's voucher starts «Faktura <nummer>,».
  // A reversal keeps its lines' text, so a credit note in the same year turns
  // up in the same search, which is the other thing worth seeing there.
  const bilag = el<HTMLAnchorElement>('#done-bilag');
  const bilagHref = ctx.state.mayReadBooks ? invoiceBilagHref(issued) : null;
  if (bilagHref !== null) bilag.href = bilagHref;
  show(bilag, bilagHref !== null);
  ctx.widgets.previewDone.load(
    issued.id,
    t(
      `Faktura ${issued.document_number ?? ''} som PDF`,
      `Invoice ${issued.document_number ?? ''} as PDF`,
    ),
  );
  showStep(ctx, 'done');
  el('#done-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

/** The second half of the note at the bottom, by how far the company has come. */
export function efakturaNote(_ctx: FakturaContext, state: PeppolStanding | null): string {
  if (state === null || !state.available) {
    return t(
      'Sending av e-faktura er ikke satt opp i denne installasjonen av Myntos, så filen sendes for hånd.',
      'E-invoice sending is not configured in this Myntos installation, so the file must be sent manually.',
    );
  }
  if (state.can_send) {
    return t(
      'Fakturaer til bedrifter som kan ta imot e-faktura, sendes som EHF når de utstedes, rett inn i kundens regnskapssystem, adressert til kundens organisasjonsnummer. Kunder som ikke kan ta imot EHF, får PDF-en fra deg.',
      "Invoices to businesses that can receive e-invoices are sent as EHF when issued, straight into the customer's accounting system using their organisation number. Customers that cannot receive EHF receive the PDF from you.",
    );
  }
  return t(
    'Selskapet må være satt opp for e-faktura (EHF) før det kan utstede fakturaer til andre bedrifter. Oppsettet gjelder bare sending.',
    'The company must be set up for e-invoicing (EHF) before issuing invoices to other businesses. This setup applies to sending only.',
  );
}

/** What the hint says about the files, by how the invoice was to reach the customer. */
export function doneFiles(ctx: FakturaContext, issued: Faktura, how: Delivery, sending: boolean): string {
  if (!issued.has_ehf) {
    return t(
      'PDF-en er lagret sammen med bilaget.',
      'The PDF is archived alongside the ledger voucher.',
    );
  }
  // Only what is stored: whether the send went is the line below, and a
  // hint that said «sendt» would be wrong the moment the send failed.
  if (sending) {
    return t(
      'PDF-en og EHF-filen er lagret sammen med bilaget.',
      'The PDF and EHF file are archived alongside the ledger voucher.',
    );
  }
  if (how === 'ehf') {
    return t(
      'EHF-filen er laget, men ikke sendt. Send den med «Send som EHF» når du er klar.',
      'The EHF file has been created, but not sent. Send it with "Send as EHF" when you are ready.',
    );
  }
  if (how === 'not-on-peppol') {
    return t(
      'Kunden kan ikke ta imot e-faktura (EHF), så last ned PDF-en og send den selv.',
      'The customer cannot receive e-invoices (EHF), so download the PDF and send it yourself.',
    );
  }
  if (ctx.state.peppol?.can_send) {
    return t(
      'EHF-filen er laget, men kunden har ikke organisasjonsnummer, så send PDF-en selv.',
      'The EHF file has been created, but the customer has no organisation number, so send the PDF yourself.',
    );
  }
  // Uten tilgangspunkt, eller før selskapet er registrert: filene finnes, og
  // det eneste som mangler er forsendelsen. Notisen øverst sier hva som gjenstår.
  return t(
    'EHF-filen er laget og lagret sammen med PDF-en. Filene sendes for hånd.',
    'The EHF file has been created and archived alongside the PDF. The files must be sent manually.',
  );
}

/**
 * The send button and the sending line on the done card.
 *
 * The button takes over as the primary action when it is there, and hands it
 * back to the PDF when it is not, so the card never has two primary buttons.
 */
export function renderDoneSending(ctx: FakturaContext, issued: Faktura): void {
  // Not for a customer the access point just said has no Peppol address: the
  // send would only be refused, and the PDF is the way this one goes. The list
  // still offers it, for the day the customer gets one.
  const offered = ctx.state.mayWrite && sendable(issued, ctx.state.peppol) && ctx.state.shownDelivery !== 'not-on-peppol';
  const sendButton = el<HTMLButtonElement>('#done-send');
  sendButton.textContent =
    issued.ehf_sending === null ? localizedSendLabel() : localizedSendAgainLabel();
  sendButton.disabled = false;
  show(sendButton, offered);
  const pdf = el('#done-pdf');
  pdf.classList.toggle('btn-primary', !offered);
  pdf.classList.toggle('btn-ghost', offered);
  const line = el('#done-sending');
  line.textContent =
    issued.ehf_sending === null ? '' : localizedSendingSentence(issued.ehf_sending);
  show(line, issued.ehf_sending !== null);
}

export function bindReviewEvents(ctx: FakturaContext): void {
  ctx.dom.reviewPreviewOpen.addEventListener('click', () => {
    const draft = ctx.state.editing;
    if (draft === null) return;
    if (!ctx.dom.reviewPdfDialog.open) {
      ctx.dom.reviewPdfDialog.showModal();
    }
    show(ctx.dom.reviewPreviewFallback, !pdfInline);
    if (pdfInline) {
      ctx.widgets.previewReview.load(draft.id, t('Utkastet som PDF', 'Draft as PDF'));
    }
  });

  ctx.dom.reviewDialogClose.addEventListener('click', () => {
    ctx.dom.reviewPdfDialog.close();
  });

  ctx.dom.reviewDialogEdit.addEventListener('click', () => {
    ctx.dom.reviewPdfDialog.close();
    el<HTMLButtonElement>('#back-to-form').click();
  });

  ctx.dom.reviewPdfDialog.addEventListener('click', (event) => {
    if (event.target === ctx.dom.reviewPdfDialog) {
      ctx.dom.reviewPdfDialog.close();
    }
  });

  ctx.dom.reviewPdfDialog.addEventListener('close', () => {
    ctx.widgets.previewReview.clear();
  });
}
