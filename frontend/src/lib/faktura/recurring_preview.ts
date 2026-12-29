/**
 * Live preview card (A4 PDF + realistic email/EHF delivery preview + compliance + upcoming schedule)
 * and execution history panel for recurring invoices.
 */
import {
  ApiError,
  fetchRecurringPayloadPreviewPdf,
  fetchSavedRecurringPreviewPdf,
  previewRecurringPayload,
  previewSavedRecurring,
  type PdfStyle,
  type RecurringInvoice,
  type RecurringPreviewPayload,
  type RecurringPreviewResponse,
} from '../api';
import { el, setStatus, show, triggerBlobDownload } from '../dom';
import { isoDate, kontonummer } from '../format';
import { t } from '../i18n';
import { normalizePdfStyle, pdfStyleLabel } from '../pdfstyle';
import { sanitizeDownloadFilename } from './downloads';
import { formatMoney, localizedLanguageLabel, pdfInline } from './labels';
import { closeRecurringHistory, openRecurringHistory } from './recurring_history';
import { openRecurringSettingsSection } from './recurring_settings';
import type { FakturaContext } from './state';

export { closeRecurringHistory, openRecurringHistory };

export interface RecurringPreviewTarget {
  label: string;
  payload: RecurringPreviewPayload;
}

interface RecurringPreviewSession {
  ticket: number;
  mode: 'form' | 'saved';
  view: 'pdf' | 'delivery';
  template: RecurringInvoice | null;
  targets: RecurringPreviewTarget[];
  targetIndex: number;
  payload: RecurringPreviewPayload | null;
  response: RecurringPreviewResponse | null;
  pdfBlob: Blob | null;
  pdfUrl: string | null;
  onSaveForm: (() => Promise<void>) | null;
  onChangeStyle: ((style: PdfStyle) => void) | null;
  onEditSaved: ((tpl: RecurringInvoice) => void) | null;
  onRunSaved: ((tpl: RecurringInvoice) => Promise<void>) | null;
}

const session: RecurringPreviewSession = {
  ticket: 0,
  mode: 'form',
  view: 'pdf',
  template: null,
  targets: [],
  targetIndex: 0,
  payload: null,
  response: null,
  pdfBlob: null,
  pdfUrl: null,
  onSaveForm: null,
  onChangeStyle: null,
  onEditSaved: null,
  onRunSaved: null,
};

function revokePdfUrl(): void {
  if (session.pdfUrl !== null) {
    URL.revokeObjectURL(session.pdfUrl);
    session.pdfUrl = null;
  }
  session.pdfBlob = null;
}

function setDetailsOpen(open: boolean): void {
  const panel = el<HTMLElement>('#recurring-preview-details-panel');
  const toggle = el<HTMLButtonElement>('#recurring-preview-details-toggle');
  const close = el<HTMLButtonElement>('#recurring-preview-details-close');
  const label = el<HTMLSpanElement>('#recurring-preview-details-label');
  const standalone = !pdfInline && session.view === 'pdf';
  const effectiveOpen = standalone ? true : open;
  show(panel, effectiveOpen);
  panel.classList.toggle('is-standalone', standalone);
  show(toggle, !standalone);
  show(close, !standalone);
  toggle.setAttribute('aria-expanded', String(effectiveOpen));
  label.textContent = effectiveOpen
    ? t('Skjul detaljer', 'Hide details')
    : t('Vis detaljer', 'Show details');
}

function setPreviewView(view: 'pdf' | 'delivery'): void {
  session.view = view;
  const pdfTab = el<HTMLButtonElement>('#recurring-view-pdf');
  const delTab = el<HTMLButtonElement>('#recurring-view-delivery');
  const pdfPane = el<HTMLDivElement>('#recurring-preview-pdf-pane');
  const delPane = el<HTMLDivElement>('#recurring-preview-delivery-pane');
  pdfTab.setAttribute('aria-selected', String(view === 'pdf'));
  delTab.setAttribute('aria-selected', String(view === 'delivery'));
  show(pdfPane, view === 'pdf');
  show(delPane, view === 'delivery');
}

export function clearRecurringPreview(): void {
  session.ticket += 1;
  revokePdfUrl();
  session.template = null;
  session.targets = [];
  session.targetIndex = 0;
  session.payload = null;
  session.response = null;
  show(el('#recurring-preview-customer-wrap'), false);
  const frame = el<HTMLIFrameElement>('#recurring-preview-frame');
  frame.classList.remove('is-reloading');
  frame.removeAttribute('src');
  show(frame, false);
  const emailFrame = el<HTMLIFrameElement>('#recurring-email-prev-frame');
  emailFrame.classList.remove('is-reloading');
  emailFrame.removeAttribute('srcdoc');
  show(emailFrame, false);
  show(el('#recurring-email-style-bar'), false);
  const text = el<HTMLParagraphElement>('#recurring-preview-text');
  text.textContent = '';
  show(text, false);
  setStatus(el('#recurring-preview-status'), '');
  show(el('#recurring-preview-card'), false);
}

export function closeRecurringPreview(ctx: FakturaContext): void {
  const returnToForm = session.mode === 'form' && ctx.state.mayWrite;
  clearRecurringPreview();
  show(el('#recurring-form-card'), returnToForm);
  if (returnToForm) {
    el('#recurring-form-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } else {
    el('#recurring-list-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}

function renderSummary(preview: RecurringPreviewResponse): void {
  const dl = el<HTMLDListElement>('#recurring-preview-summary');
  dl.replaceChildren();
  const rows: [string, string, string?][] = [
    [
      t('Kjøper', 'Buyer'),
      preview.buyer_orgnr ? `${preview.buyer_name} (${preview.buyer_orgnr})` : preview.buyer_name,
    ],
    [
      t('Eksempelnummer', 'Sample number'),
      preview.preview_document_number,
    ],
    [
      t('Fakturadato', 'Invoice date'),
      `${isoDate(preview.issue_date)} · ${t('Forfall', 'Due')} ${isoDate(preview.due_date)}`,
    ],
    [
      t('Betales til', 'Paid to'),
      preview.seller_bank_account
        ? kontonummer(preview.seller_bank_account)
        : t('Mangler bankkonto', 'Missing bank account'),
    ],
    [
      t('Forventet KID', 'Expected KID'),
      preview.preview_payment_reference ?? t('Ingen KID', 'No KID'),
    ],
    [
      t('Utseende og språk', 'Style and language'),
      `${pdfStyleLabel(preview.pdf_style)} · ${localizedLanguageLabel(preview.language)}`,
    ],
    [
      t('Sum eks. mva', 'Subtotal excl. VAT'),
      formatMoney(preview.net_total, preview.currency_code),
    ],
    [
      t('Merverdiavgift', 'VAT'),
      formatMoney(preview.vat_total, preview.currency_code),
    ],
    [
      t('Å betale', 'Amount due'),
      formatMoney(preview.gross_total, preview.currency_code),
      'grand',
    ],
  ];

  for (const [term, val, cls] of rows) {
    const dt = document.createElement('dt');
    dt.textContent = term;
    const dd = document.createElement('dd');
    dd.textContent = val;
    if (cls) dd.className = cls;
    dl.append(dt, dd);
  }
}

function renderFindingsAndSchedule(preview: RecurringPreviewResponse): {
  blockingCount: number;
  warningCount: number;
} {
  const callout = el<HTMLParagraphElement>('#recurring-preview-delivery-callout');
  callout.textContent = preview.delivery.summary;
  const hasBlockers =
    preview.delivery.blockers.length > 0 ||
    preview.violations.some((v) => v.severity === 'blokkerende');
  if (hasBlockers) {
    callout.dataset.tone = 'error';
  } else if (preview.delivery.automation_mode === 'auto_send') {
    callout.dataset.tone = 'ok';
  } else {
    delete callout.dataset.tone;
  }

  const list = el<HTMLUListElement>('#recurring-preview-findings-list');
  list.replaceChildren();

  let blockingCount = 0;
  let warningCount = 0;

  for (const blocker of preview.delivery.blockers) {
    blockingCount += 1;
    const li = document.createElement('li');
    li.dataset.severity = 'blokkerende';
    const msg = document.createElement('span');
    msg.textContent = blocker;
    const rule = document.createElement('span');
    rule.className = 'rule';
    rule.textContent = t('Utsending', 'Delivery');
    li.append(msg, rule);
    list.append(li);
  }

  const orderedViolations = [
    ...preview.violations.filter((v) => v.severity === 'blokkerende'),
    ...preview.violations.filter((v) => v.severity !== 'blokkerende'),
  ];
  for (const violation of orderedViolations) {
    if (violation.severity === 'blokkerende') blockingCount += 1;
    else warningCount += 1;
    const li = document.createElement('li');
    li.dataset.severity = violation.severity;
    const msg = document.createElement('span');
    msg.textContent = violation.message;
    const rule = document.createElement('span');
    rule.className = 'rule';
    rule.textContent = violation.rule;
    li.append(msg, rule);
    list.append(li);
  }

  for (const warning of preview.delivery.warnings) {
    warningCount += 1;
    const li = document.createElement('li');
    li.dataset.severity = 'advarsel';
    const msg = document.createElement('span');
    msg.textContent = warning;
    const rule = document.createElement('span');
    rule.className = 'rule';
    rule.textContent = t('Merknad', 'Note');
    li.append(msg, rule);
    list.append(li);
  }

  const totalFindings = blockingCount + warningCount;
  show(el('#recurring-preview-findings'), totalFindings > 0);
  el('#recurring-preview-findings-title').textContent =
    blockingCount > 0
      ? t(
          `${blockingCount} ting må rettes før automatisk sending`,
          blockingCount === 1
            ? '1 item must be fixed before automatic sending'
            : `${blockingCount} items must be fixed before automatic sending`,
        )
      : t(
          `${warningCount} ting er verdt å vite`,
          warningCount === 1 ? '1 thing worth knowing' : `${warningCount} things worth knowing`,
        );

  const badge = el<HTMLSpanElement>('#recurring-preview-details-badge');
  if (blockingCount > 0) {
    badge.textContent = String(blockingCount);
    badge.dataset.tone = 'error';
    show(badge, true);
  } else if (warningCount > 0) {
    badge.textContent = String(warningCount);
    badge.dataset.tone = 'warn';
    show(badge, true);
  } else {
    badge.textContent = '';
    delete badge.dataset.tone;
    show(badge, false);
  }

  // Kommende 4 utsendelser
  const schedList = el<HTMLOListElement>('#recurring-preview-schedule');
  schedList.replaceChildren();
  for (const run of preview.upcoming) {
    const li = document.createElement('li');
    const left = document.createElement('div');
    const dateStrong = document.createElement('strong');
    dateStrong.textContent = isoDate(run.issue_date);
    const periodSpan = document.createElement('span');
    periodSpan.className = 'rec-sched-period';
    periodSpan.textContent = ` · ${run.period_label}`;
    left.append(dateStrong, periodSpan);

    const right = document.createElement('span');
    right.className = 'rec-sched-period';
    right.textContent = `${t('Forfall', 'Due')} ${isoDate(run.due_date)}${
      run.is_final ? ` (${t('siste', 'final')})` : ''
    }`;
    li.append(left, right);
    schedList.append(li);
  }
  show(el('#recurring-preview-schedule-wrap'), preview.upcoming.length > 0);

  return { blockingCount, warningCount };
}

function syncEmailStyleBar(activeStyle: PdfStyle, visible: boolean): void {
  const bar = document.querySelector<HTMLElement>('#recurring-email-style-bar');
  if (bar === null) return;
  show(bar, visible && session.mode === 'form');
  const normalized = normalizePdfStyle(activeStyle);
  for (const pill of bar.querySelectorAll<HTMLButtonElement>('[data-rec-email-style]')) {
    pill.setAttribute('aria-pressed', String(pill.dataset.recEmailStyle === normalized));
  }
}

function renderDeliveryTab(ctx: FakturaContext, preview: RecurringPreviewResponse): void {
  const d = preview.delivery;

  // 1. EHF / Peppol card
  const ehfBadge = el<HTMLSpanElement>('#recurring-preview-ehf-badge');
  const ehfText = el<HTMLParagraphElement>('#recurring-preview-ehf-text');
  if (d.will_send_ehf) {
    ehfBadge.textContent = t('Sendes som EHF', 'Sent via EHF');
    ehfText.textContent = t(
      'Kunden er registrert for EHF i Peppol-nettverket, og fakturaen sendes direkte inn i kundens regnskapssystem.',
      'The customer is registered for EHF on the Peppol network, and the invoice is delivered directly into their accounting system.',
    );
  } else if (d.automation_mode !== 'auto_send') {
    ehfBadge.textContent = t('Ikke automatisk', 'Not automatic');
    ehfText.textContent = t(
      'Malen lager kun utkast. Du velger selv om fakturaen skal sendes via EHF når du utsteder den.',
      'This template creates drafts only. You choose whether to send via EHF when you issue it.',
    );
  } else if (d.delivery_channel === 'epost' || d.delivery_channel === 'ingen') {
    ehfBadge.textContent = t('Ikke valgt', 'Not selected');
    ehfText.textContent = t(
      'EHF over Peppol er ikke valgt som leveringsmåte for denne malen.',
      'EHF over Peppol is not selected as a delivery channel for this template.',
    );
  } else if (!d.company_peppol_verified) {
    ehfBadge.textContent = t('Ikke aktivert', 'Not activated');
    ehfText.textContent = t(
      'Selskapet har ikke aktivert e-faktura (EHF) ennå. Aktiver e-faktura på Faktura-siden hvis du vil sende EHF automatisk.',
      'The company has not activated e-invoicing (EHF) yet. Activate e-invoicing on the Invoices page to send EHF automatically.',
    );
  } else if (d.buyer_can_receive_ehf === false) {
    ehfBadge.textContent = t('Ikke registrert', 'Not registered');
    ehfText.textContent = t(
      'Kunden kan ikke ta imot EHF i Peppol-nettverket. Med leveringsmåten «Automatisk» faller utsendingen over til e-post.',
      'The customer cannot receive EHF on the Peppol network. With Automatic delivery, delivery falls back to email.',
    );
  } else {
    ehfBadge.textContent = t('Avhenger av kunde', 'Depends on customer');
    ehfText.textContent = t(
      'Kunden mangler organisasjonsnummer eller mottaksstatus kunne ikke slås opp akkurat nå.',
      'The customer has no organisation number, or recipient status could not be checked right now.',
    );
  }

  // 2. Email card
  const emailBadge = el<HTMLSpanElement>('#recurring-preview-email-badge');
  const emailInactive = el<HTMLParagraphElement>('#recurring-preview-email-inactive');
  const emailMockup = el<HTMLDivElement>('#recurring-preview-email-mockup');

  if (d.will_send_email || (d.email_subject !== null && d.email_text_body !== null)) {
    emailBadge.textContent = d.will_send_email
      ? t('Sendes på e-post', 'Sent by email')
      : t('Reservekanal', 'Fallback channel');
    show(emailInactive, false);
    show(emailMockup, true);
    syncEmailStyleBar(preview.pdf_style, true);
    el('#recurring-email-prev-from').textContent =
      d.from_email ?? t('(EØS-posttjener ikke konfigurert ennå)', '(EEA mail server not configured yet)');
    const replyNode = el<HTMLElement>('#recurring-email-prev-reply');
    const missingReply = (d.reply_to ?? '').trim() === '';
    if (missingReply) {
      replyNode.textContent = t('Ikke satt', 'Not set');
      replyNode.dataset.tone = 'warn';
    } else {
      replyNode.textContent = d.reply_to ?? '';
      delete replyNode.dataset.tone;
    }
    const replyNotice = document.querySelector<HTMLElement>('#recurring-preview-reply-notice');
    if (replyNotice !== null) show(replyNotice, missingReply);
    const openSettingsBtn = document.querySelector<HTMLButtonElement>(
      '#recurring-preview-open-settings',
    );
    if (openSettingsBtn !== null) show(openSettingsBtn, missingReply && ctx.state.mayRegister);
    el('#recurring-email-prev-to').textContent =
      d.recipient_email ?? t('Mangler mottakeradresse', 'Missing recipient address');
    const bccAddr = (d.bcc_email ?? '').trim();
    show(el('#recurring-email-prev-bcc-label'), bccAddr !== '');
    show(el('#recurring-email-prev-bcc'), bccAddr !== '');
    el('#recurring-email-prev-bcc').textContent = bccAddr;
    el('#recurring-email-prev-subject').textContent = d.email_subject ?? '';
    const emailFrame = el<HTMLIFrameElement>('#recurring-email-prev-frame');
    const emailBody = el<HTMLDivElement>('#recurring-email-prev-body');
    if (d.email_html_body) {
      emailFrame.setAttribute('sandbox', '');
      emailFrame.srcdoc = d.email_html_body;
      emailFrame.classList.remove('is-reloading');
      show(emailFrame, true);
      show(emailBody, false);
    } else {
      emailFrame.removeAttribute('srcdoc');
      show(emailFrame, false);
      emailBody.textContent = d.email_text_body ?? '';
      show(emailBody, true);
    }
    el('#recurring-email-prev-pdf').textContent = `${t('Vedlegg', 'Attachment')}: ${d.pdf_filename}`;
    show(el('#recurring-email-prev-link'), d.include_share_link);
  } else {
    emailBadge.textContent = t('Sendes ikke på e-post', 'Not emailed');
    syncEmailStyleBar(preview.pdf_style, false);
    show(emailMockup, false);
    show(emailInactive, true);
    emailInactive.textContent =
      d.automation_mode !== 'auto_send'
        ? t(
            'Malen står på utkastmodus. Velg «Utsted og send automatisk» i skjemaet hvis du vil sende fakturaen automatisk på e-post.',
            'The template is in draft mode. Choose "Issue and send automatically" in the form to send invoices automatically by email.',
          )
        : t(
            'Ingen e-post blir sendt med valgt leveringsmåte.',
            'No email will be sent with the selected delivery method.',
          );
  }
}

function updateTopbarButtons(
  ctx: FakturaContext,
  preview: RecurringPreviewResponse | null,
): void {
  const backLabel = el<HTMLSpanElement>('#recurring-preview-back-label');
  const editBtn = el<HTMLButtonElement>('#recurring-preview-edit');
  const confirmBtn = el<HTMLButtonElement>('#recurring-preview-confirm');

  if (session.mode === 'form') {
    backLabel.textContent = t('Tilbake og endre', 'Back and edit');
    show(editBtn, false);
    show(confirmBtn, ctx.state.mayWrite);
    confirmBtn.disabled = false;
    const isAutoSend = session.payload?.automation_mode === 'auto_send';
    const n = session.targets.length;
    if (n > 1) {
      confirmBtn.textContent = isAutoSend
        ? t(`Lagre og aktiver for ${n} kunder`, `Save and enable for ${n} customers`)
        : t(`Lagre for ${n} kunder`, `Save for ${n} customers`);
    } else if (ctx.state.editingRecurringId !== null) {
      confirmBtn.textContent = isAutoSend
        ? t('Lagre og aktiver automatisk utsending', 'Save and enable automatic sending')
        : t('Lagre endringer', 'Save changes');
    } else {
      confirmBtn.textContent = isAutoSend
        ? t('Lagre og aktiver automatisk utsending', 'Save and enable automatic sending')
        : t('Lagre fast faktura', 'Save recurring invoice');
    }
    return;
  }

  backLabel.textContent = t('Tilbake til listen', 'Back to list');
  const tpl = session.template;
  show(editBtn, ctx.state.mayWrite && tpl !== null);
  show(confirmBtn, ctx.state.mayWrite && tpl !== null && tpl.active);
  if (tpl !== null) {
    if (tpl.automation_mode === 'auto_send') {
      confirmBtn.textContent = t('Kjør og send nå', 'Run and send now');
      confirmBtn.disabled = preview === null || !preview.can_auto_send;
    } else {
      confirmBtn.textContent = t('Opprett utkast nå', 'Create draft now');
      confirmBtn.disabled = false;
    }
  }
}

async function runPreviewFetch(
  ctx: FakturaContext,
  fetchJson: () => Promise<RecurringPreviewResponse>,
  fetchPdf: () => Promise<Blob | null>,
  options?: { keepView?: boolean; skipScroll?: boolean },
): Promise<void> {
  const mine = ++session.ticket;
  revokePdfUrl();
  session.response = null;

  const card = el('#recurring-preview-card');
  const frame = el<HTMLIFrameElement>('#recurring-preview-frame');
  const emailFrame = el<HTMLIFrameElement>('#recurring-email-prev-frame');
  const text = el<HTMLParagraphElement>('#recurring-preview-text');
  const statusEl = el('#recurring-preview-status');

  setStatus(statusEl, '');
  show(el('#recurring-form-card'), false);
  show(card, true);
  if (!options?.keepView) setPreviewView('pdf');
  else if (session.view === 'delivery' && !emailFrame.hidden) emailFrame.classList.add('is-reloading');
  updateTopbarButtons(ctx, null);

  show(frame, false);
  text.textContent = pdfInline
    ? t('Lager forhåndsvisning av faktura-PDF og e-post …', 'Generating invoice PDF and email preview …')
    : t('Nettleseren støtter ikke innebygd PDF-visning. Bruk knappen «Last ned eksempel-PDF» over.', 'This browser does not support inline PDF display. Use "Download sample PDF" above.');
  show(text, true);
  if (!options?.skipScroll) card.scrollIntoView({ behavior: 'smooth', block: 'start' });

  const [jsonResult, pdfResult] = await Promise.allSettled([fetchJson(), fetchPdf()]);
  if (mine !== session.ticket) return;

  if (jsonResult.status === 'fulfilled') {
    const preview = jsonResult.value;
    session.response = preview;
    renderSummary(preview);
    const { blockingCount } = renderFindingsAndSchedule(preview);
    renderDeliveryTab(ctx, preview);
    updateTopbarButtons(ctx, preview);
    if (!options?.keepView) {
      setDetailsOpen(blockingCount > 0 || preview.delivery.automation_mode === 'auto_send');
    }
  } else {
    emailFrame.classList.remove('is-reloading');
    const err = jsonResult.reason;
    setStatus(
      statusEl,
      err instanceof ApiError
        ? err.message
        : t('Kunne ikke lage forhåndsvisning av malen.', 'Could not generate preview for this template.'),
    );
  }

  if (pdfResult.status === 'fulfilled' && pdfResult.value !== null) {
    session.pdfBlob = pdfResult.value;
    if (pdfInline) {
      session.pdfUrl = URL.createObjectURL(pdfResult.value);
      frame.src = `${session.pdfUrl}#navpanes=0&view=Fit`;
      show(text, false);
      show(frame, true);
    }
  } else if (pdfInline) {
    text.textContent = t(
      'Vi fikk ikke vist PDF-en direkte her. Bruk knappen «Last ned eksempel-PDF» over.',
      'Could not display the PDF inline here. Use "Download sample PDF" above.',
    );
    show(text, true);
  }
}

async function refreshCurrentPreview(
  ctx: FakturaContext,
  options?: { keepView?: boolean; skipScroll?: boolean },
): Promise<void> {
  if (session.mode === 'form' && session.payload !== null) {
    const payload = session.payload;
    await runPreviewFetch(
      ctx,
      () => previewRecurringPayload(ctx.state.company.id, payload),
      () => fetchRecurringPayloadPreviewPdf(ctx.state.company.id, payload),
      options,
    );
  } else if (session.mode === 'saved' && session.template !== null) {
    const tpl = session.template;
    await runPreviewFetch(
      ctx,
      () => previewSavedRecurring(ctx.state.company.id, tpl.id),
      () => fetchSavedRecurringPreviewPdf(ctx.state.company.id, tpl.id),
      options,
    );
  }
}

export async function openRecurringPayloadPreview(
  ctx: FakturaContext,
  targets: RecurringPreviewTarget[],
  onSaveForm: () => Promise<void>,
  onChangeStyle?: (style: PdfStyle) => void,
): Promise<void> {
  if (targets.length === 0) return;
  session.mode = 'form';
  session.template = null;
  session.targets = targets;
  session.targetIndex = 0;
  session.payload = targets[0].payload;
  session.onSaveForm = onSaveForm;
  session.onChangeStyle = onChangeStyle ?? null;
  session.onEditSaved = null;
  session.onRunSaved = null;

  const custWrap = el('#recurring-preview-customer-wrap');
  const custSelect = el<HTMLSelectElement>('#recurring-preview-customer-select');
  custSelect.replaceChildren();
  for (let idx = 0; idx < targets.length; idx += 1) {
    const opt = document.createElement('option');
    opt.value = String(idx);
    opt.textContent = targets[idx].label;
    custSelect.append(opt);
  }
  custSelect.value = '0';
  show(custWrap, targets.length > 1);

  const first = targets[0].payload;
  el('#recurring-preview-title').textContent = first.title?.trim()
    ? first.title.trim()
    : t('Forhåndsvisning av fast faktura', 'Recurring invoice preview');
  await runPreviewFetch(
    ctx,
    () => previewRecurringPayload(ctx.state.company.id, first),
    () => fetchRecurringPayloadPreviewPdf(ctx.state.company.id, first),
  );
}

export async function openSavedRecurringPreview(
  ctx: FakturaContext,
  tpl: RecurringInvoice,
  callbacks: {
    onEditSaved: (item: RecurringInvoice) => void;
    onRunSaved: (item: RecurringInvoice) => Promise<void>;
  },
): Promise<void> {
  session.mode = 'saved';
  session.template = tpl;
  session.targets = [];
  session.targetIndex = 0;
  session.payload = null;
  session.onSaveForm = null;
  session.onChangeStyle = null;
  session.onEditSaved = callbacks.onEditSaved;
  session.onRunSaved = callbacks.onRunSaved;
  show(el('#recurring-preview-customer-wrap'), false);
  el('#recurring-preview-title').textContent = tpl.title;
  await runPreviewFetch(
    ctx,
    () => previewSavedRecurring(ctx.state.company.id, tpl.id),
    () => fetchSavedRecurringPreviewPdf(ctx.state.company.id, tpl.id),
  );
}

export function bindRecurringPreviewEvents(ctx: FakturaContext): void {
  el('#recurring-preview-back').addEventListener('click', () => closeRecurringPreview(ctx));
  el('#recurring-view-pdf').addEventListener('click', () => setPreviewView('pdf'));
  el('#recurring-view-delivery').addEventListener('click', () => setPreviewView('delivery'));
  el<HTMLSelectElement>('#recurring-preview-customer-select').addEventListener('change', (ev) => {
    const select = ev.currentTarget as HTMLSelectElement;
    const idx = Number(select.value);
    const chosen = session.targets[idx];
    if (!chosen) return;
    session.targetIndex = idx;
    session.payload = chosen.payload;
    void refreshCurrentPreview(ctx, { keepView: true, skipScroll: true });
  });
  for (const pill of document.querySelectorAll<HTMLButtonElement>('[data-rec-email-style]')) {
    pill.addEventListener('click', () => {
      if (session.mode !== 'form' || session.payload === null) return;
      const chosen = normalizePdfStyle(pill.dataset.recEmailStyle);
      if (normalizePdfStyle(session.payload.pdf_style) === chosen) return;
      for (const target of session.targets) target.payload.pdf_style = chosen;
      session.payload.pdf_style = chosen;
      syncEmailStyleBar(chosen, true);
      session.onChangeStyle?.(chosen);
      void refreshCurrentPreview(ctx, { keepView: true, skipScroll: true });
    });
  }
  document.querySelector<HTMLButtonElement>('#recurring-preview-open-settings')?.addEventListener(
    'click',
    () => {
      clearRecurringPreview();
      openRecurringSettingsSection(ctx, { focusEmail: true });
    },
  );
  el('#recurring-preview-details-toggle').addEventListener('click', () => {
    const currentlyOpen = !el('#recurring-preview-details-panel').hidden;
    setDetailsOpen(!currentlyOpen);
  });
  el('#recurring-preview-details-close').addEventListener('click', () => setDetailsOpen(false));
  el('#recurring-history-close').addEventListener('click', () => closeRecurringHistory());

  el('#recurring-preview-download').addEventListener('click', () => {
    const dlBtn = el<HTMLButtonElement>('#recurring-preview-download');
    if (dlBtn.disabled) return;
    const filename = sanitizeDownloadFilename(
      session.response?.delivery.pdf_filename,
      'fast-faktura-forhandsvisning.pdf',
    );
    if (session.pdfBlob !== null) {
      triggerBlobDownload(session.pdfBlob, filename);
      return;
    }
    const fetchFresh =
      session.mode === 'form' && session.payload !== null
        ? fetchRecurringPayloadPreviewPdf(ctx.state.company.id, session.payload)
        : session.template !== null
          ? fetchSavedRecurringPreviewPdf(ctx.state.company.id, session.template.id)
          : null;
    if (fetchFresh === null) return;
    dlBtn.disabled = true;
    void fetchFresh
      .then((blob) => {
        if (blob !== null) triggerBlobDownload(blob, filename);
      })
      .catch((error: unknown) => {
        setStatus(
          el('#recurring-preview-status'),
          error instanceof ApiError
            ? error.message
            : t('Kunne ikke laste ned eksempel-PDF.', 'Could not download sample PDF.'),
        );
      })
      .finally(() => {
        dlBtn.disabled = false;
      });
  });

  el('#recurring-preview-edit').addEventListener('click', () => {
    const tpl = session.template;
    const onEdit = session.onEditSaved;
    if (tpl === null || onEdit === null) return;
    clearRecurringPreview();
    show(el('#recurring-form-card'), ctx.state.mayWrite);
    onEdit(tpl);
  });

  el('#recurring-preview-confirm').addEventListener('click', () => {
    const btn = el<HTMLButtonElement>('#recurring-preview-confirm');
    if (btn.disabled) return;
    if (session.mode === 'form' && session.onSaveForm !== null) {
      const save = session.onSaveForm;
      btn.disabled = true;
      void save().finally(() => {
        btn.disabled = false;
      });
      return;
    }
    if (session.mode === 'saved' && session.template !== null && session.onRunSaved !== null) {
      const tpl = session.template;
      const run = session.onRunSaved;
      btn.disabled = true;
      void run(tpl).finally(() => {
        btn.disabled = false;
      });
    }
  });
}
