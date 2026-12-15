/**
 * Inline PDF preview pane, invoice review card, delivery preview, summary, and issued receipt step.
 */
import {
  ApiError,
  fakturaEhfUrl,
  fakturaPdfUrl,
  fetchFakturaPdf,
  getPeppolRecipient,
  type Faktura,
  type PeppolStanding,
  type Violation,
} from '../api';
import { countryDisplayName } from '../countries';
import { el, setStatus, show } from '../dom';
import { invoiceBilagHref } from '../faktura-detail';
import {
  isoDate,
  kontonummer,
  kroner,
  todayIso,
} from '../format';
import { t } from '../i18n';
import { logoLayoutLabel, normalizeLogoLayout } from '../logolayout';
import { normalizePdfStyle, pdfStyleLabel } from '../pdfstyle';
import {
  delivery,
  needsSetupGate,
  sendable,
  type Delivery,
} from '../peppol';
import {
  ISSUE_LABEL,
  formatDecimal,
  formatIbanDisplay,
  formatMoney,
  localizedDeliverySentence,
  localizedDocumentDiscount,
  localizedIssueAndSendLabel,
  localizedIssueOnlyLabel,
  localizedLanguageLabel,
  localizedSendAgainLabel,
  localizedSendLabel,
  localizedSendingSentence,
  pdfInline,
} from './labels';
import type { FakturaContext, PdfPreviewHandle } from './state';

export function setReviewDetailsOpen(ctx: FakturaContext, open: boolean): void {
  const standalone = !pdfInline;
  const effectiveOpen = standalone ? true : open;
  show(ctx.dom.reviewDetailsPanel, effectiveOpen);
  ctx.dom.reviewDetailsPanel.classList.toggle('is-standalone', standalone);
  show(ctx.dom.reviewDetailsToggle, !standalone);
  show(ctx.dom.reviewDetailsClose, !standalone);
  ctx.dom.reviewDetailsToggle.setAttribute('aria-expanded', String(effectiveOpen));
  ctx.dom.reviewDetailsToggleLabel.textContent = effectiveOpen
    ? t('Skjul detaljer', 'Hide details')
    : t('Vis detaljer', 'Show details');
}

export function showStep(ctx: FakturaContext, step: 'form' | 'review' | 'done'): void {
  if (step !== 'review') {
    ctx.widgets.previewReview.clear();
  }
  const wantForm = step === 'form' && ctx.state.mayWrite;
  const gate = wantForm && needsSetupGate(ctx.state.peppol) && !ctx.state.consumerOnly && ctx.state.editing === null;
  show(el('#efaktura-setup-card'), gate);
  show(el('#form-card'), wantForm && !gate);
  show(el('#cancel-edit-faktura'), wantForm && !gate && ctx.state.editing !== null);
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
export function renderReview(ctx: FakturaContext, saved: Faktura, violations: Violation[]): void {
  renderSummary(ctx, saved);
  el<HTMLAnchorElement>('#review-pdf').href = fakturaPdfUrl(ctx.state.company.id, saved.id);
  ctx.widgets.previewReview.load(saved.id, t('Utkastet som PDF', 'Draft as PDF'));

  const list = el<HTMLUListElement>('#violations');
  list.replaceChildren();
  // Blocking first: the ones that have to be acted on are the ones to read.
  const ordered = [
    ...violations.filter((v) => v.severity === 'blokkerende'),
    ...violations.filter((v) => v.severity !== 'blokkerende'),
  ];
  let hasVatThresholdWarning = false;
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
      hasVatThresholdWarning = true;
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
  show(el('#review-findings'), ordered.length > 0);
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

  if (blocking.length > 0) {
    ctx.dom.reviewDetailsBadge.textContent = String(blocking.length);
    ctx.dom.reviewDetailsBadge.dataset.tone = 'error';
    show(ctx.dom.reviewDetailsBadge, true);
  } else if (warnings > 0) {
    ctx.dom.reviewDetailsBadge.textContent = String(warnings);
    ctx.dom.reviewDetailsBadge.dataset.tone = 'warn';
    show(ctx.dom.reviewDetailsBadge, true);
  } else {
    ctx.dom.reviewDetailsBadge.textContent = '';
    delete ctx.dom.reviewDetailsBadge.dataset.tone;
    show(ctx.dom.reviewDetailsBadge, false);
  }

  // Hold sidefeltet skjult når utkastet er klart til utstedelse slik at
  // PDF-en fyller hele bredden av kortet; åpne det automatisk ved blokkerende funn
  // eller mva-grensevarsel slik at etterfaktureringssteget ikke blir oversett.
  setReviewDetailsOpen(ctx, blocking.length > 0 || hasVatThresholdWarning);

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
  ctx.dom.issueButton.textContent = sends ? localizedIssueAndSendLabel() : ISSUE_LABEL;
  ctx.dom.issueButton.disabled = blocked || waiting || setupBlocked;
  ctx.dom.issueOnlyButton.textContent = localizedIssueOnlyLabel();
  ctx.dom.issueOnlyButton.disabled = waiting;
  show(ctx.dom.issueOnlyButton, sends && !blocked && !setupBlocked);
  const confirmed = ctx.state.peppol?.company_confirmed === true;
  show(el('#review-efaktura'), setupBlocked && ctx.state.mayRegister);
  show(el('#review-efaktura-confirm'), setupBlocked && !confirmed && ctx.state.mayRegister);
  show(el('#review-efaktura-activate'), setupBlocked && confirmed && ctx.state.mayRegister);
  if (setupBlocked) setReviewDetailsOpen(ctx, true);
  if (!setupBlocked) setStatus(el('#review-efaktura-status'), '');
  const where = localizedDeliverySentence(how, saved, ctx.state.catalogue.e_invoice_mandatory_from);
  el('#review-note').textContent =
    blocked || setupBlocked
      ? t(
          'Rett det som står over før du utsteder. Ingenting er utstedt, og utkastet ligger trygt.',
          'Fix the items above before issuing. Nothing has been issued, and the draft is safely saved.',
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

/** Format every line on the draft concisely so any line edit shows up in details too. */
export function formatReviewLines(ctx: FakturaContext, saved: Faktura): string {
  if (saved.lines.length === 0) return t('0 linjer', '0 lines');
  const unitName = (code: string): string =>
    ctx.state.catalogue.units.find((entry) => entry.code === code)?.label ?? code;
  return saved.lines
    .map((line, index) => {
      const desc = line.description.trim() || t('(uten beskrivelse)', '(no description)');
      const qty = line.quantity.replace('.', ',');
      const price = formatMoney(line.unit_price, saved.currency_code);
      const discount =
        Number(line.discount_percent) > 0
          ? `, -${line.discount_percent.replace('.', ',')} %`
          : '';
      const vat = saved.reverse_charge
        ? t('OA', 'RC')
        : `${line.tax_rate_percent.replace('.', ',')} %`;
      const net = formatMoney(line.net_amount, saved.currency_code);
      const prefix = saved.lines.length > 1 ? `${index + 1}. ` : '';
      return `${prefix}${desc} (${qty} ${unitName(line.unit_code)} × ${price}${discount}, ${vat} → ${net})`;
    })
    .join('\n');
}

/** What the buyer is about to receive, as the fields it will carry. */
export function renderSummary(ctx: FakturaContext, saved: Faktura): void {
  const buyerAddress = [
    saved.buyer_address_line,
    [saved.buyer_postal_code, saved.buyer_city]
      .filter((part) => part !== null && part !== '')
      .join(' '),
    saved.buyer_country && saved.buyer_country.toUpperCase() !== 'NO'
      ? countryDisplayName(saved.buyer_country)
      : null,
  ]
    .filter((part) => part !== null && part !== '')
    .join(', ');

  const rows: [string, string, string?][] = [
    [t('Kjøper', 'Buyer'), saved.buyer_name || '-'],
    [
      t('Kjøpertype', 'Buyer type'),
      saved.buyer_is_business
        ? t('Næringsdrivende (bokføringspliktig)', 'Business (bookkeeping obligation)')
        : t('Privatperson (forbruker)', 'Private individual (consumer)'),
    ],
    [
      t('Identifisert med', 'Identified by'),
      saved.buyer_orgnr !== null
        ? t(
            `Organisasjonsnummer ${saved.buyer_orgnr}`,
            `Organisation number ${saved.buyer_orgnr}`,
          )
        : buyerAddress ||
          t(
            'ingenting, og § 5-1-2 krever adresse eller organisasjonsnummer',
            'nothing, and § 5-1-2 requires an address or organisation number',
          ),
      saved.buyer_orgnr === null &&
      saved.buyer_address_line === null &&
      saved.buyer_postal_code === null
        ? 'warn'
        : undefined,
    ],
  ];
  if (saved.buyer_orgnr !== null && buyerAddress !== '') {
    rows.push([t('Adresse', 'Address'), buyerAddress]);
  }
  if (saved.buyer_reference) {
    rows.push([t('Deres referanse', 'Your reference'), saved.buyer_reference]);
  }
  if (saved.order_reference) {
    rows.push([t('Bestillingsnummer (PO)', 'Purchase order (PO)'), saved.order_reference]);
  }
  if (saved.sales_order_reference) {
    rows.push([t('Vårt tilbud/ordre', 'Our quote/order'), saved.sales_order_reference]);
  }
  if (saved.project_reference) {
    rows.push([t('Prosjekt', 'Project'), saved.project_reference]);
  }
  rows.push(
    [
      t('Fakturadato', 'Invoice date'),
      saved.issue_date !== null
        ? isoDate(saved.issue_date)
        : t(
            `settes ved utstedelse (${isoDate(todayIso())})`,
            `set at issue (${isoDate(todayIso())})`,
          ),
    ],
    [t('Levert', 'Delivered'), saved.delivery_date === null ? '-' : isoDate(saved.delivery_date)],
    [t('Leveringssted', 'Delivery place'), saved.delivery_place ?? '-'],
    [t('Forfall', 'Due date'), saved.due_date === null ? '-' : isoDate(saved.due_date)],
    [t('Linjer', 'Lines'), formatReviewLines(ctx, saved), 'lines'],
    [t('Sum eks. mva', 'Subtotal excl. VAT'), formatMoney(saved.net_total, saved.currency_code)],
    [t('Merverdiavgift', 'VAT'), formatMoney(saved.vat_total, saved.currency_code)],
    [t('Å betale', 'Total due'), formatMoney(saved.gross_total, saved.currency_code), 'grand'],
    [t('Språk på PDF', 'PDF language'), localizedLanguageLabel(saved.language)],
    [t('Utseende på PDF', 'PDF style'), pdfStyleLabel(normalizePdfStyle(saved.pdf_style))],
  );
  if (ctx.state.currentLogoDataUrl !== null) {
    rows.push([
      t('Firmalogo på PDF', 'Company logo on PDF'),
      logoLayoutLabel(normalizeLogoLayout(ctx.state.company.logo_layout)),
    ]);
  }
  rows.push(
    [
      t('Betales til', 'Pay to'),
      saved.seller_bank_account === null
        ? t(
            'ingen konto lagt inn, legg den inn under Organisasjon → Selskapet',
            'no account added, add one under Organization → Company',
          )
        : kontonummer(saved.seller_bank_account),
      saved.seller_bank_account === null ? 'warn' : undefined,
    ],
    [
      'KID',
      saved.payment_reference !== null
        ? saved.payment_reference
        : saved.payment_reference_auto
          ? t(
              `settes ved utstedelse${ctx.state.nextKid === '' ? '' : `, trolig ${ctx.state.nextKid}`}`,
              `set at issue${ctx.state.nextKid === '' ? '' : `, likely ${ctx.state.nextKid}`}`,
            )
          : t('ingen', 'none'),
    ],
  );
  if (saved.currency_code !== 'NOK') {
    const rateInfo =
      saved.exchange_rate !== null && saved.exchange_rate !== undefined
        ? `1 ${saved.currency_code} = ${formatDecimal(saved.exchange_rate)} NOK` +
          (saved.exchange_rate_date ? ` (${isoDate(saved.exchange_rate_date)})` : '')
        : t(
            'hentes automatisk fra Norges Bank ved utstedelse',
            'fetched automatically from Norges Bank on issue',
          );
    rows.push([t('Valuta og kurs', 'Currency and rate'), `${saved.currency_code} (${rateInfo})`]);
    if (saved.vat_total_nok !== null && saved.vat_total_nok !== undefined) {
      rows.push([t('Mva i NOK (§ 5-1-1 nr. 6)', 'VAT in NOK (§ 5-1-1 no. 6)'), kroner(saved.vat_total_nok)]);
    }
    if (saved.gross_total_nok !== null && saved.gross_total_nok !== undefined) {
      rows.push([t('Totalt i NOK', 'Total in NOK'), kroner(saved.gross_total_nok)]);
    }
  }
  if (saved.seller_iban) {
    const bicPart = saved.seller_bic ? ` · BIC/SWIFT ${saved.seller_bic}` : '';
    rows.push(['IBAN / BIC', `${formatIbanDisplay(saved.seller_iban)}${bicPart}`]);
  }
  const docDiscountNote = localizedDocumentDiscount(
    saved.document_discount_percent,
    saved.document_discount_amount,
    saved.currency_code,
  );
  if (docDiscountNote !== null) {
    rows.push([
      t('Fakturarabatt', 'Invoice discount'),
      `${docDiscountNote} (-${formatMoney(saved.allowance_total ?? '0', saved.currency_code)})`,
    ]);
  }
  if (saved.markings.length > 0) rows.push([t('Merking', 'Markings'), saved.markings.join(' · ')]);
  const savedAtts = saved.attachments ?? [];
  if (savedAtts.length > 0) {
    const ehfAtts = savedAtts.filter((a) => a.ehf_compatible);
    const nonEhfAtts = savedAtts.filter((a) => !a.ehf_compatible);
    const parts: string[] = [];
    if (ehfAtts.length > 0) {
      parts.push(
        t(
          `${ehfAtts.length} vedlegg i EHF: `,
          ehfAtts.length === 1 ? '1 attachment in EHF: ' : `${ehfAtts.length} attachments in EHF: `,
        ) + ehfAtts.map((a) => a.filename).join(', '),
      );
    }
    if (nonEhfAtts.length > 0) {
      parts.push(
        t(
          `${nonEhfAtts.length} kun på portal/e-post: `,
          `${nonEhfAtts.length} portal/email only: `,
        ) + nonEhfAtts.map((a) => a.filename).join(', '),
      );
    }
    rows.push([t('Vedlegg', 'Attachments'), parts.join(' · ')]);
  }
  if (saved.note !== null && saved.note !== '') {
    rows.push([t('Fritekst', 'Note'), saved.note, 'note']);
  }

  const box = el<HTMLDListElement>('#review-summary');
  box.replaceChildren();
  for (const [label, value, tone] of rows) {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    if (tone === 'warn') dd.dataset.tone = 'warn';
    if (tone === 'grand') dd.className = 'grand';
    if (tone === 'note') dd.className = 'note-value';
    if (tone === 'lines') dd.className = 'lines-value';
    box.append(dt, dd);
  }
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
  setStatus(el('#done-status'), '');
  el<HTMLAnchorElement>('#done-pdf').href = fakturaPdfUrl(ctx.state.company.id, issued.id);
  const ehf = el<HTMLAnchorElement>('#done-ehf');
  ehf.href = fakturaEhfUrl(ctx.state.company.id, issued.id);
  show(ehf, issued.has_ehf);
  const doneAtts = issued.attachments ?? [];
  ctx.actions.renderReadOnlyAttachmentList(el<HTMLUListElement>('#done-attachments-list'), issued, doneAtts);
  show(el('#done-attachments'), doneAtts.length > 0);
  // /bilag/ has no address for one voucher, but its search reads the line
  // text, and every line of an invoice's voucher starts «Faktura <nummer>,».
  // A reversal keeps its lines' text, so a credit note in the same year turns
  // up in the same search, which is the other thing worth seeing there.
  const bilag = el<HTMLAnchorElement>('#done-bilag');
  const bilagHref = invoiceBilagHref(issued);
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
  ctx.dom.reviewDetailsToggle.addEventListener('click', () => {
    setReviewDetailsOpen(ctx, ctx.dom.reviewDetailsPanel.hidden);
  });

  ctx.dom.reviewDetailsClose.addEventListener('click', () => {
    setReviewDetailsOpen(ctx, false);
    ctx.dom.reviewDetailsToggle.focus();
  });

  document.addEventListener('keydown', (event: KeyboardEvent) => {
    if (
      event.key === 'Escape' &&
      !el('#review-card').hidden &&
      pdfInline &&
      !ctx.dom.reviewDetailsPanel.hidden
    ) {
      setReviewDetailsOpen(ctx, false);
      ctx.dom.reviewDetailsToggle.focus();
    }
  });
}
