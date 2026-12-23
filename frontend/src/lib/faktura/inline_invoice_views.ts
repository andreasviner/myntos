/**
 * Presentational sub-views and SVG icons for the inline KI invoice card
 * mounted on `/` (front page) and `/ki/` (AI chat).
 */
import {
  ApiError,
  fakturaEhfUrl,
  fakturaPdfUrl,
  sendFaktura,
  type ClarificationOption,
  type Company,
  type DraftClarification,
  type Faktura,
  type FakturaDraft,
} from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { extractActionPreviewRows } from '../autopost';
import { setStatus } from '../dom';
import { invoiceBilagHref } from '../faktura-detail';
import { isoDate, kroner } from '../format';
import { t } from '../i18n';
import { buildFakturaDraftPrefillHandoff, storeKiHandoff } from '../kirouter';
import { sendable, type Delivery } from '../peppol';
import { canInCompany, isTestCompany } from '../session';
import type { InlineInvoiceEnv } from './inline_invoice_payload';
import {
  formatMoney,
  localizedSendAgainLabel,
  localizedSendLabel,
  localizedSendingSentence,
} from './labels';
import { buildReviewSummarySections } from './review_summary';

export function makeSparkleSvg(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('width', '13');
  svg.setAttribute('height', '13');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(ns, 'path');
  p.setAttribute(
    'd',
    'M8 1.75L9.45 5.8L13.5 7.25L9.45 8.7L8 12.75L6.55 8.7L2.5 7.25L6.55 5.8L8 1.75Z',
  );
  p.setAttribute('stroke', 'currentColor');
  p.setAttribute('stroke-width', '1.45');
  p.setAttribute('stroke-linejoin', 'round');
  svg.append(p);
  return svg;
}

export function makePencilSvg(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('width', '15');
  svg.setAttribute('height', '15');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(ns, 'path');
  p.setAttribute('d', 'M13.9 3.6a1.85 1.85 0 0 1 2.6 2.6L7.3 15.4 3.5 16.5l1.1-3.8 9.3-9.1Z');
  p.setAttribute('stroke', 'currentColor');
  p.setAttribute('stroke-width', '1.6');
  p.setAttribute('stroke-linecap', 'round');
  p.setAttribute('stroke-linejoin', 'round');
  svg.append(p);
  return svg;
}

export function makeCheckCircleSvg(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'compact-callout__icon');
  svg.setAttribute('viewBox', '0 0 20 20');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const c = document.createElementNS(ns, 'circle');
  c.setAttribute('cx', '10');
  c.setAttribute('cy', '10');
  c.setAttribute('r', '7.5');
  c.setAttribute('stroke', 'currentColor');
  c.setAttribute('stroke-width', '1.65');
  const p = document.createElementNS(ns, 'path');
  p.setAttribute('d', 'M6.8 10.2 9 12.4l4.4-4.6');
  p.setAttribute('stroke', 'currentColor');
  p.setAttribute('stroke-width', '1.75');
  p.setAttribute('stroke-linecap', 'round');
  p.setAttribute('stroke-linejoin', 'round');
  svg.append(c, p);
  return svg;
}

export function makeChevronSvg(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'compact-more__chevron');
  svg.setAttribute('width', '15');
  svg.setAttribute('height', '15');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(ns, 'path');
  p.setAttribute('d', 'M4 6l4 4 4-4');
  p.setAttribute('stroke', 'currentColor');
  p.setAttribute('stroke-width', '1.6');
  p.setAttribute('stroke-linecap', 'round');
  p.setAttribute('stroke-linejoin', 'round');
  svg.append(p);
  return svg;
}

export function renderLoadingState(container: HTMLElement, message: string): void {
  const card = document.createElement('div');
  card.className = 'inline-inv-state-card';
  const p = document.createElement('p');
  p.className = 'inline-inv-state-card__sub';
  p.textContent = message;
  card.append(p);
  container.replaceChildren(card);
}

/**
 * Render an unexecuted `utkast_faktura` chat action proposal without mutating
 * the backend. Opening an old KI chat thread must never create unused invoice
 * drafts automatically; creation waits for the user to click confirm.
 */
export function renderPendingChatInvoiceProposalCard(
  container: HTMLElement,
  proposal: ChatActionProposal,
  options: { onConfirm: () => void },
): void {
  const card = document.createElement('div');
  card.className = 'inline-inv-state-card';

  const head = document.createElement('div');
  head.className = 'inline-inv-state-card__head';

  const badge = document.createElement('span');
  badge.className = 'compact-badge';
  badge.append(makeSparkleSvg());
  const badgeText = document.createElement('span');
  badgeText.textContent = t('Fylt ut med KI', 'Filled with AI');
  badge.append(badgeText);
  head.append(badge);

  if (proposal.preview_total !== null) {
    const totalEl = document.createElement('strong');
    totalEl.className = 'chat-action-total';
    totalEl.textContent = kroner(proposal.preview_total);
    head.append(totalEl);
  }

  const title = document.createElement('h3');
  title.className = 'inline-inv-state-card__title';
  title.textContent =
    proposal.title.trim() || t('Forslag til fakturautkast', 'Proposed invoice draft');

  const sub = document.createElement('p');
  sub.className = 'inline-inv-state-card__sub';
  sub.textContent =
    proposal.summary.trim() ||
    t(
      'Utkastet opprettes først når du bekrefter under.',
      'The draft is created only when you confirm below.',
    );

  card.append(head, title, sub);

  const previewRows = extractActionPreviewRows(proposal);
  if (previewRows.length > 0) {
    const table = document.createElement('table');
    table.className = 'chat-action-table';
    const tbody = document.createElement('tbody');
    for (const row of previewRows) {
      const tr = document.createElement('tr');
      const tdLeft = document.createElement('td');
      const strong = document.createElement('strong');
      strong.textContent = row.label;
      tdLeft.append(strong);
      if (row.detail !== '') {
        const detailSpan = document.createElement('span');
        detailSpan.className = 'chat-action-row-sub';
        detailSpan.textContent = row.detail;
        tdLeft.append(detailSpan);
      }
      const tdRight = document.createElement('td');
      tdRight.className = 'num';
      tdRight.textContent = row.amount;
      tr.append(tdLeft, tdRight);
      tbody.append(tr);
    }
    table.append(tbody);
    card.append(table);
  }

  if (proposal.warnings.length > 0) {
    const warnList = document.createElement('ul');
    warnList.className = 'chat-action-warnings';
    for (const warning of proposal.warnings) {
      const li = document.createElement('li');
      li.textContent = warning;
      warnList.append(li);
    }
    card.append(warnList);
  }

  const actions = document.createElement('div');
  actions.className = 'inline-inv-state-card__actions';
  const confirmBtn = document.createElement('button');
  confirmBtn.type = 'button';
  confirmBtn.className = 'btn btn-primary btn-small';
  confirmBtn.dataset.role = 'create-inline-draft';
  confirmBtn.textContent = proposal.payload.draft_id
    ? t('Oppdater fakturautkast', 'Update invoice draft')
    : t('Opprett fakturautkast', 'Create invoice draft');
  confirmBtn.addEventListener('click', () => {
    confirmBtn.disabled = true;
    options.onConfirm();
  });
  actions.append(confirmBtn);
  card.append(actions);

  container.replaceChildren(card);
}

export interface RenderClarificationOptions {
  stepIndex?: number;
  stepTotal?: number;
  /** When true, omits outer card frame & badge (for embedding inside `/faktura/`'s KI box). */
  embedded?: boolean;
  onOption: (option: ClarificationOption) => void;
  onFreeText?: (reply: string) => void;
  onSkipToManual?: () => void;
  skipLabel?: string;
}

/**
 * Generic data-driven renderer for ANY `DraftClarification` (`confirm`,
 * multi-option `choice`, or `input` with inline reply box). Shared across
 * `/faktura/`, `/`, and `/ki/` so future clarification types automatically work
 * on every surface.
 */
export function renderDraftClarificationCard(
  container: HTMLElement,
  clarification: DraftClarification,
  options: RenderClarificationOptions,
): void {
  const card = document.createElement('div');
  card.className = options.embedded
    ? 'inline-inv-buyer-confirm inline-inv-buyer-confirm--embedded'
    : 'inline-inv-buyer-confirm';
  card.setAttribute('role', 'region');
  card.setAttribute(
    'aria-label',
    t('Avklaring for fakturautkast', 'Clarification for invoice draft'),
  );

  const showStep = (options.stepTotal ?? 1) > 1;
  if (!options.embedded || showStep) {
    const headRow = document.createElement('div');
    headRow.className = 'inline-inv-buyer-confirm__head';
    if (!options.embedded) {
      const badge = document.createElement('span');
      badge.className = 'compact-badge';
      badge.append(makeSparkleSvg());
      const badgeText = document.createElement('span');
      badgeText.textContent = t('Fylt ut med KI', 'Filled with AI');
      badge.append(badgeText);
      headRow.append(badge);
    }
    if (showStep) {
      const step = document.createElement('span');
      step.className = 'inline-inv-clarify-step';
      const idx = (options.stepIndex ?? 0) + 1;
      const tot = options.stepTotal ?? 1;
      step.textContent = t(`Spørsmål ${idx} av ${tot}`, `Question ${idx} of ${tot}`);
      headRow.append(step);
    }
    card.append(headRow);
  }

  const question = document.createElement('p');
  question.className = 'inline-inv-buyer-confirm__question';
  question.textContent = clarification.question;
  card.append(question);

  if (clarification.meta && clarification.meta.trim() !== '') {
    const meta = document.createElement('p');
    meta.className = 'inline-inv-buyer-confirm__meta';
    meta.textContent = clarification.meta;
    card.append(meta);
  }

  const choiceList = clarification.options ?? [];
  const allButtons: HTMLButtonElement[] = [];
  const disableAll = (): void => {
    for (const btn of allButtons) btn.disabled = true;
  };

  if (choiceList.length > 0) {
    const useStackedCards =
      clarification.kind === 'choice' &&
      (choiceList.length > 2 || choiceList.some((opt) => Boolean(opt.detail?.trim())));

    if (useStackedCards) {
      const list = document.createElement('div');
      list.className = 'inline-inv-choice-list';
      for (const opt of choiceList) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'inline-inv-choice-btn';
        if (opt.style === 'primary') btn.dataset.primary = 'true';
        const lbl = document.createElement('span');
        lbl.className = 'inline-inv-choice-btn__label';
        lbl.textContent = opt.label;
        btn.append(lbl);
        if (opt.detail && opt.detail.trim() !== '') {
          const det = document.createElement('span');
          det.className = 'inline-inv-choice-btn__detail';
          det.textContent = opt.detail;
          btn.append(det);
        }
        btn.addEventListener('click', () => {
          disableAll();
          options.onOption(opt);
        });
        allButtons.push(btn);
        list.append(btn);
      }
      card.append(list);
    } else {
      const actions = document.createElement('div');
      actions.className = 'inline-inv-buyer-confirm__actions';
      for (const opt of choiceList) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className =
          opt.style === 'primary' ? 'btn btn-primary btn-small' : 'btn btn-ghost btn-small';
        btn.textContent = opt.label;
        btn.addEventListener('click', () => {
          disableAll();
          options.onOption(opt);
        });
        allButtons.push(btn);
        actions.append(btn);
      }
      card.append(actions);
    }
  }

  let focusInput: HTMLInputElement | null = null;
  if (clarification.allow_free_text && options.onFreeText !== undefined) {
    const replyForm = document.createElement('form');
    replyForm.className = 'inline-inv-reply-form';
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'inline-inv-reply-input';
    input.placeholder =
      clarification.input_placeholder ?? t('Skriv svaret ditt her …', 'Type your answer here …');
    input.setAttribute('aria-label', clarification.question);
    const submitBtn = document.createElement('button');
    submitBtn.type = 'submit';
    submitBtn.className = 'btn btn-primary btn-small';
    submitBtn.textContent = clarification.input_submit_label ?? t('Fortsett', 'Continue');
    allButtons.push(submitBtn);
    replyForm.addEventListener('submit', (event) => {
      event.preventDefault();
      const val = input.value.trim();
      if (!val) {
        input.focus();
        return;
      }
      input.disabled = true;
      disableAll();
      options.onFreeText?.(val);
    });
    replyForm.append(input, submitBtn);
    card.append(replyForm);
    focusInput = input;
  }

  if (options.onSkipToManual !== undefined) {
    const footerActions = document.createElement('div');
    footerActions.className = 'inline-inv-buyer-confirm__actions';
    const skipBtn = document.createElement('button');
    skipBtn.type = 'button';
    skipBtn.className = 'btn-link';
    skipBtn.textContent =
      options.skipLabel ?? t('Fyll inn detaljer manuelt', 'Enter details manually');
    skipBtn.addEventListener('click', () => {
      disableAll();
      options.onSkipToManual?.();
    });
    allButtons.push(skipBtn);
    footerActions.append(skipBtn);
    card.append(footerActions);
  }

  container.replaceChildren(card);
  if (focusInput !== null) {
    focusInput.focus();
  } else if (allButtons[0] !== undefined) {
    allButtons[0].focus();
  }
}

export function renderIncompleteDraftCard(
  container: HTMLElement,
  company: Company,
  proposal: FakturaDraft,
  promptText?: string,
): void {
  const card = document.createElement('div');
  card.className = 'inline-inv-state-card';

  const title = document.createElement('h3');
  title.className = 'inline-inv-state-card__title';
  title.textContent = t('Fakturautkastet mangler noen detaljer', 'Invoice draft needs a few details');

  const sub = document.createElement('p');
  sub.className = 'inline-inv-state-card__sub';
  sub.textContent =
    proposal.warnings.join(' ') ||
    t(
      'Åpne Faktura for å fylle inn det som mangler. Alt vi fant er forhåndsutfylt.',
      'Open Invoices to fill in what is missing. Everything we found is already prefilled.',
    );

  const actions = document.createElement('div');
  actions.className = 'inline-inv-state-card__actions';

  const editBtn = document.createElement('button');
  editBtn.type = 'button';
  editBtn.className = 'btn btn-primary btn-small';
  editBtn.textContent = t('Rediger og fullfør i Faktura →', 'Edit and complete in Invoices →');
  editBtn.addEventListener('click', () => {
    const handoff = buildFakturaDraftPrefillHandoff(company.id, proposal, promptText);
    storeKiHandoff(handoff);
    window.location.href = '/faktura/';
  });
  actions.append(editBtn);

  card.append(title, sub, actions);
  container.replaceChildren(card);
}

export function renderIssuedReceiptCard(
  container: HTMLElement,
  company: Company,
  issued: Faktura,
  how: Delivery,
  env: InlineInvoiceEnv | null,
): void {
  const isTest = isTestCompany(company);
  const card = document.createElement('article');
  card.className = 'inline-inv-state-card inline-inv-receipt';

  const sending = issued.ehf_sending;
  const sendFailed = sending?.status === 'failed';
  const badge = document.createElement('span');
  badge.className = 'inline-inv-receipt__badge';
  if (sendFailed) badge.dataset.tone = 'warn';
  badge.textContent =
    sending !== null && !sendFailed
      ? t('Utstedt og sendt som EHF', 'Issued and sent as EHF')
      : sendFailed
        ? t('Utstedt · EHF feilet', 'Issued · EHF failed')
        : isTest
          ? t('Testfaktura utstedt', 'Test invoice issued')
          : t('Faktura utstedt', 'Invoice issued');

  const title = document.createElement('h3');
  title.className = 'inline-inv-state-card__title';
  const docNo = issued.document_number ?? '';
  title.textContent = t(
    `Faktura ${docNo} til ${issued.buyer_name}`,
    `Invoice ${docNo} to ${issued.buyer_name}`,
  );

  const sub = document.createElement('p');
  sub.className = 'inline-inv-state-card__sub';
  if (sending !== null) {
    sub.textContent = localizedSendingSentence(sending);
  } else if (isTest) {
    sub.textContent = t(
      'Lagret i testregnskapet (sendes ikke).',
      'Saved in the test ledger (not sent).',
    );
  } else {
    sub.textContent =
      issued.voucher_id !== null
        ? t('Bokført i regnskapet.', 'Posted to the ledger.')
        : t('Utstedt og klar for nedlasting.', 'Issued and ready to download.');
  }

  const dl = document.createElement('dl');
  dl.className = 'inline-inv-receipt__meta';
  const addRow = (label: string, val: string): void => {
    const row = document.createElement('div');
    row.className = 'inline-inv-receipt__row';
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = val;
    row.append(dt, dd);
    dl.append(row);
  };
  addRow(t('Beløp', 'Amount'), formatMoney(issued.gross_total, issued.currency_code));
  if (issued.due_date) addRow(t('Forfall', 'Due date'), isoDate(issued.due_date));
  if (issued.payment_reference) addRow('KID', issued.payment_reference);

  const statusLine = document.createElement('p');
  statusLine.className = 'status';
  statusLine.hidden = true;

  const actions = document.createElement('div');
  actions.className = 'inline-inv-state-card__actions';

  const canSendNow =
    canInCompany(company, 'ledger:write') &&
    sendable(issued, env?.peppol ?? null) &&
    how !== 'not-on-peppol';
  if (canSendNow) {
    const sendBtn = document.createElement('button');
    sendBtn.type = 'button';
    sendBtn.className = 'btn btn-primary btn-small';
    sendBtn.textContent =
      sending === null ? localizedSendLabel() : localizedSendAgainLabel();
    sendBtn.addEventListener('click', async () => {
      sendBtn.disabled = true;
      setStatus(statusLine, t('Sender e-faktura (EHF) …', 'Sending e-invoice (EHF) …'), 'ok');
      try {
        const res = await sendFaktura(company.id, issued.id);
        renderIssuedReceiptCard(container, company, { ...issued, ehf_sending: res }, how, env);
      } catch (err: unknown) {
        sendBtn.disabled = false;
        setStatus(
          statusLine,
          err instanceof ApiError ? err.message : t('Sendingen feilet.', 'Sending failed.'),
        );
      }
    });
    actions.append(sendBtn);
  }

  const pdfLink = document.createElement('a');
  pdfLink.className = canSendNow ? 'btn btn-ghost btn-small' : 'btn btn-primary btn-small';
  pdfLink.href = fakturaPdfUrl(company.id, issued.id);
  pdfLink.textContent = t('Last ned PDF', 'Download PDF');
  actions.append(pdfLink);

  if (issued.has_ehf) {
    const ehfLink = document.createElement('a');
    ehfLink.className = 'btn btn-ghost btn-small';
    ehfLink.href = fakturaEhfUrl(company.id, issued.id);
    ehfLink.textContent = t('Last ned EHF', 'Download EHF');
    actions.append(ehfLink);
  }

  const bilagHref = invoiceBilagHref(issued);
  if (bilagHref !== null) {
    const bilagLink = document.createElement('a');
    bilagLink.className = 'btn btn-ghost btn-small';
    bilagLink.href = bilagHref;
    bilagLink.textContent = t('Se bilaget', 'View voucher');
    actions.append(bilagLink);
  }

  const openLink = document.createElement('a');
  openLink.className = 'btn btn-ghost btn-small';
  openLink.href = `/faktura/#faktura-${issued.id}`;
  openLink.textContent = t('Åpne i Faktura →', 'Open in Invoices →');
  actions.append(openLink);

  card.append(badge, title, sub, dl, statusLine, actions);
  container.replaceChildren(card);
}

export function buildAllDetailsDisclosure(
  company: Company,
  saved: Faktura,
  env: InlineInvoiceEnv,
): HTMLDetailsElement {
  const moreDetails = document.createElement('details');
  moreDetails.className = 'compact-more';
  const moreSummary = document.createElement('summary');
  const moreLabel = document.createElement('span');
  moreLabel.textContent = t('Alle detaljer', 'All details');
  moreSummary.append(moreLabel, makeChevronSvg());
  const moreBody = document.createElement('div');
  moreBody.className = 'compact-more__body';
  const sectionsBox = document.createElement('div');
  sectionsBox.className = 'compact-detail-sections';
  const detailSections = buildReviewSummarySections(saved, {
    units: env.catalogue.units,
    hasLogo: false,
    logoLayout: company.logo_layout,
    nextKid: env.nextNumber?.payment_reference ?? '',
    bankAccounts: company.bank_accounts,
  });
  for (const section of detailSections) {
    const group = document.createElement('section');
    group.className = 'compact-detail-group';
    const st = document.createElement('h4');
    st.className = 'compact-detail-group__title';
    st.textContent = section.title;
    group.append(st);
    if (section.lines && section.lines.length > 0) {
      const ul = document.createElement('ul');
      ul.className = 'compact-detail-lines';
      for (const ln of section.lines) {
        const li = document.createElement('li');
        li.className = 'compact-detail-line';
        const main = document.createElement('div');
        main.className = 'compact-detail-line__main';
        const d = document.createElement('span');
        d.className = 'compact-detail-line__desc';
        d.textContent = ln.description;
        const m = document.createElement('span');
        m.className = 'compact-detail-line__meta';
        m.textContent = ln.meta;
        main.append(d, m);
        const a = document.createElement('span');
        a.className = 'compact-detail-line__amount';
        a.textContent = ln.amount;
        li.append(main, a);
        ul.append(li);
      }
      group.append(ul);
    }
    const dl = document.createElement('dl');
    dl.className = 'compact-detail-list';
    for (const r of section.rows) {
      const wrap = document.createElement('div');
      wrap.className = 'compact-detail-row';
      if (r.kind === 'num') wrap.classList.add('compact-detail-row--num');
      if (r.kind === 'grand') wrap.classList.add('compact-detail-row--grand');
      if (r.kind === 'stack') wrap.classList.add('compact-detail-row--stack');
      const dt = document.createElement('dt');
      dt.textContent = r.label;
      const dd = document.createElement('dd');
      dd.textContent = r.value;
      if (r.kind === 'warn') dd.dataset.tone = 'warn';
      wrap.append(dt, dd);
      dl.append(wrap);
    }
    group.append(dl);
    sectionsBox.append(group);
  }
  moreBody.append(sectionsBox);
  moreDetails.append(moreSummary, moreBody);
  return moreDetails;
}
