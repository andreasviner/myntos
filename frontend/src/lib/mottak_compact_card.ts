/**
 * Compact "Bekreft og bokfør" card controller for incoming EHF and
 * email/uploaded documents on /innkommende/.
 */
import { parseDecimalToOreBigInt } from './amount';
import type {
  CompanyCatalogue,
  IncomingEhfDetail,
  IncomingMailDetail,
  NoteSeverity,
  SuggestionNote,
  TaxCode,
} from './api';
import {
  compactDate,
  compactPaymentMethodLabel,
  counterpartyInitials,
  formatCompactBookingVat,
  formatSignedKroner,
  splitAccountLabel,
} from './compact_card';
import { buildDocumentIconSvg, createCompactRow } from './compact_card_dom';
import {
  renderCompactCompositeLines,
  summarizeCompositeLines,
  type CompactCompositeLineView,
  type CompositeLineDraft,
} from './composite_lines';
import { el, setStatus, show } from './dom';
import { t, translateText } from './i18n';
import { safeInternalPath } from './links';
import type { MottakAccountPickerController } from './mottak_account_picker';
import { actionableSuggestionQuestions, normalizeSuggestionNotes } from './mottak_ai_panel';
import { describePrepaidInvoice } from './mottak_prepaid';

export interface CompactNoteItem {
  severity: NoteSeverity;
  title: string;
  body: string | null;
  linkHref: string | null;
  linkLabel: string | null;
}

export interface MottakCompactSnapshot {
  eligible: boolean;
  badgeText: string | null;
  supplierName: string;
  subtitle: string;
  amount: string;
  direction: 'inn' | 'ut';
  accountNumber: string;
  accountLabel: string;
  taxCode: string;
  taxCodes: readonly TaxCode[];
  compositeLines?: readonly CompactCompositeLineView[];
  attachmentLabel: string;
  bookingModeLabel: string;
  calloutText: string | null;
  warningText: string | null;
  kiNotes: readonly CompactNoteItem[];
  canPayNow: boolean;
  submitLabel?: string;
}

export interface MottakCompactController {
  openIfReady(snapshot: MottakCompactSnapshot): void;
  refresh(snapshot: MottakCompactSnapshot): void;
  openFullForm(): void;
  hide(): void;
  setStatusText(message: string, tone?: 'ok' | 'error'): void;
  isShowing(): boolean;
}

/** Decide whether an unhandled incoming document has enough data to present the compact card first. */
export function canShowMottakCompactCard(options: {
  status: string;
  mayWrite: boolean;
  amount: string;
  occurredOn: string;
  hasAccountOrType: boolean;
  taxCode?: string;
  currency?: string;
  supplierModeNeedsInfo?: boolean;
  hasUnresolvedQuestions?: boolean;
  composite?: {
    lineCount: number;
    allComplete: boolean;
    netDirection: 'inn' | 'ut' | null;
    netAmount: string;
  };
}): boolean {
  if (options.status !== 'ny' || !options.mayWrite) return false;
  if (options.currency && options.currency.toUpperCase() !== 'NOK') return false;
  if (options.occurredOn.trim() === '') return false;
  if (options.supplierModeNeedsInfo) return false;
  if (options.hasUnresolvedQuestions) return false;
  if (options.composite !== undefined) {
    if (options.composite.lineCount < 2 || !options.composite.allComplete) return false;
    if (options.composite.netDirection === null) return false;
    const netOre = parseDecimalToOreBigInt(options.composite.netAmount);
    return netOre !== null && netOre > 0n;
  }
  if (!options.hasAccountOrType) return false;
  if (options.taxCode !== undefined && options.taxCode.trim() === '') return false;
  const amountOre = parseDecimalToOreBigInt(options.amount);
  return amountOre !== null && amountOre > 0n;
}

/** Build the compact subtitle line for an incoming EHF or email/uploaded bill. */
export function mottakCompactSubtitle(options: {
  source: 'ehf' | 'epost' | 'opplasting';
  dateIso: string | null;
  dueDateIso?: string | null;
  bookingMode: 'supplier_invoice' | 'paid' | 'private_outlay';
  paymentMethod?: string;
  compositeLineCount?: number;
}): string {
  const parts: string[] = [];
  if (options.source === 'ehf') {
    parts.push('EHF');
  } else if (options.source === 'opplasting') {
    parts.push(t('Opplastet', 'Uploaded'));
  } else {
    parts.push(t('E-post', 'Email'));
  }
  if (options.compositeLineCount !== undefined && options.compositeLineCount >= 2) {
    parts.push(
      t(
        `Sammensatt bilag (${options.compositeLineCount} linjer)`,
        `Composite voucher (${options.compositeLineCount} lines)`,
      ),
    );
  }
  if (options.bookingMode === 'supplier_invoice' && options.dueDateIso) {
    const due = compactDate(options.dueDateIso, { omitYear: true });
    parts.push(t(`forfall ${due}`, `due ${due}`));
  } else if (options.dateIso) {
    parts.push(compactDate(options.dateIso));
  }
  if (options.bookingMode === 'private_outlay') {
    parts.push(t('Privat utlegg', 'Private outlay'));
  } else if (options.bookingMode === 'paid' && options.paymentMethod) {
    parts.push(compactPaymentMethodLabel(options.paymentMethod));
  }
  return parts.join(' · ');
}

const NOTE_SEVERITY_ORDER: Record<NoteSeverity, number> = {
  danger: 0,
  warn: 1,
  ok: 2,
  info: 3,
};

/**
 * Convert structured KI notes for the compact card:
 * - `danger` and `warn` keep their full body and help link so compliance or
 *   VAT warnings (such as VOEC) are never lost.
 * - `ok` (the green confirmation box, e.g. "Beløp hentet fra banken") collapses
 *   to just its crisp title in compact mode.
 * - `info` stays compact with its title and optional link.
 */
export function compactNoteViewModels(
  notes: readonly SuggestionNote[],
  options: { hasBankMatch?: boolean } = {},
): CompactNoteItem[] {
  const sorted = [...notes].sort(
    (a, b) => (NOTE_SEVERITY_ORDER[a.severity] ?? 9) - (NOTE_SEVERITY_ORDER[b.severity] ?? 9),
  );
  const items: CompactNoteItem[] = sorted.map((note) => {
    const title = translateText(note.title).trim();
    const keepBody = note.severity === 'danger' || note.severity === 'warn';
    const rawBody = keepBody && note.body ? translateText(note.body).trim() : '';
    const body = rawBody !== '' && rawBody !== title ? rawBody : null;
    const allowLink = note.severity !== 'ok';
    const linkHref = allowLink ? safeInternalPath(note.link_href) : null;
    const linkLabel =
      linkHref !== null
        ? `${translateText(note.link_label ?? t('Les mer', 'Read more'))} →`
        : null;
    return {
      severity: note.severity,
      title,
      body,
      linkHref,
      linkLabel,
    };
  });

  if (options.hasBankMatch && !items.some((item) => item.severity === 'ok')) {
    items.push({
      severity: 'ok',
      title: t('Beløp hentet fra banken', 'Amount matched from bank'),
      body: null,
      linkHref: null,
      linkLabel: null,
    });
  }

  return items;
}

function buildNoteIconSvg(severity: NoteSeverity): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 18 18');
  svg.setAttribute('width', '15');
  svg.setAttribute('height', '15');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('aria-hidden', 'true');

  if (severity === 'danger') {
    const circle = document.createElementNS(ns, 'circle');
    circle.setAttribute('cx', '9');
    circle.setAttribute('cy', '9');
    circle.setAttribute('r', '7.25');
    circle.setAttribute('stroke', 'currentColor');
    circle.setAttribute('stroke-width', '1.6');
    const mark = document.createElementNS(ns, 'path');
    mark.setAttribute('d', 'M9 5.2v4.3M9 12.2v.4');
    mark.setAttribute('stroke', 'currentColor');
    mark.setAttribute('stroke-width', '1.7');
    mark.setAttribute('stroke-linecap', 'round');
    svg.append(circle, mark);
    return svg;
  }

  if (severity === 'warn') {
    const tri = document.createElementNS(ns, 'path');
    tri.setAttribute(
      'd',
      'M8.1 3.1 2.1 13.7a1 1 0 0 0 .87 1.5h12.06a1 1 0 0 0 .87-1.5L9.9 3.1a1 1 0 0 0-1.8 0Z',
    );
    tri.setAttribute('stroke', 'currentColor');
    tri.setAttribute('stroke-width', '1.5');
    tri.setAttribute('stroke-linejoin', 'round');
    const mark = document.createElementNS(ns, 'path');
    mark.setAttribute('d', 'M9 7v3.2M9 12.4v.35');
    mark.setAttribute('stroke', 'currentColor');
    mark.setAttribute('stroke-width', '1.6');
    mark.setAttribute('stroke-linecap', 'round');
    svg.append(tri, mark);
    return svg;
  }

  if (severity === 'ok') {
    const circle = document.createElementNS(ns, 'circle');
    circle.setAttribute('cx', '9');
    circle.setAttribute('cy', '9');
    circle.setAttribute('r', '7.25');
    circle.setAttribute('stroke', 'currentColor');
    circle.setAttribute('stroke-width', '1.55');
    const check = document.createElementNS(ns, 'path');
    check.setAttribute('d', 'M5.8 9.2 8 11.4l4.4-4.6');
    check.setAttribute('stroke', 'currentColor');
    check.setAttribute('stroke-width', '1.65');
    check.setAttribute('stroke-linecap', 'round');
    check.setAttribute('stroke-linejoin', 'round');
    svg.append(circle, check);
    return svg;
  }

  const circle = document.createElementNS(ns, 'circle');
  circle.setAttribute('cx', '9');
  circle.setAttribute('cy', '9');
  circle.setAttribute('r', '7.25');
  circle.setAttribute('stroke', 'currentColor');
  circle.setAttribute('stroke-width', '1.55');
  const mark = document.createElementNS(ns, 'path');
  mark.setAttribute('d', 'M9 8.2v4.1M9 5.7v.35');
  mark.setAttribute('stroke', 'currentColor');
  mark.setAttribute('stroke-width', '1.6');
  mark.setAttribute('stroke-linecap', 'round');
  svg.append(circle, mark);
  return svg;
}

export function createMottakCompactController(
  prefix: 'ehf' | 'mail',
  callbacks: {
    splitContainer: HTMLElement;
    actionCard: HTMLElement;
    form: HTMLFormElement;
    sourceStatusEl: HTMLElement;
    sourceSubmitBtn: HTMLButtonElement;
    sourcePayNowBtn?: HTMLButtonElement;
    sourceDismissBtn?: HTMLButtonElement;
    returnRow: HTMLElement;
    returnBtn: HTMLButtonElement;
    onViewAttachment: () => void;
    onDismiss: () => void;
    onSubmit: () => void;
    onPayNow: () => void;
  },
): MottakCompactController {
  const card = el<HTMLElement>(`#${prefix}-compact-card`);
  const statusEl = el<HTMLParagraphElement>(`#${prefix}-compact-status`);
  const badgeRow = el<HTMLDivElement>(`#${prefix}-compact-badge-row`);
  const badgeText = el<HTMLSpanElement>(`#${prefix}-compact-badge-text`);
  const avatarEl = el<HTMLSpanElement>(`#${prefix}-compact-avatar`);
  const titleEl = el<HTMLHeadingElement>(`#${prefix}-compact-title`);
  const subEl = el<HTMLParagraphElement>(`#${prefix}-compact-sub`);
  const amountEl = el<HTMLDivElement>(`#${prefix}-compact-amount`);
  const linesEl = el<HTMLUListElement>(`#${prefix}-compact-lines`);
  const rowsEl = el<HTMLDListElement>(`#${prefix}-compact-rows`);
  const warnEl = el<HTMLDivElement>(`#${prefix}-compact-warn`);
  const warnText = el<HTMLSpanElement>(`#${prefix}-compact-warn-text`);
  const notesEl = el<HTMLUListElement>(`#${prefix}-compact-notes`);
  const calloutEl = el<HTMLDivElement>(`#${prefix}-compact-callout`);
  const calloutText = el<HTMLSpanElement>(`#${prefix}-compact-callout-text`);
  const dismissBtn = el<HTMLButtonElement>(`#${prefix}-compact-dismiss`);
  const editBtn = el<HTMLButtonElement>(`#${prefix}-compact-edit`);
  const submitBtn = el<HTMLButtonElement>(`#${prefix}-compact-submit`);
  const psd2Row = el<HTMLDivElement>(`#${prefix}-compact-psd2-row`);
  const payNowBtn = el<HTMLButtonElement>(`#${prefix}-compact-pay-now`);

  let lastSnapshot: MottakCompactSnapshot | null = null;
  let userOpenedFullForm = false;

  function renderSnapshot(snapshot: MottakCompactSnapshot): void {
    lastSnapshot = snapshot;
    show(badgeRow, snapshot.badgeText !== null && snapshot.badgeText !== '');
    badgeText.textContent = snapshot.badgeText ?? '';

    avatarEl.textContent = counterpartyInitials(snapshot.supplierName, 'L');
    avatarEl.classList.toggle('compact-avatar--in', snapshot.direction === 'inn');
    titleEl.textContent = snapshot.supplierName || t('Ukjent leverandør', 'Unknown supplier');
    subEl.textContent = snapshot.subtitle;
    amountEl.textContent = formatSignedKroner(snapshot.amount, snapshot.direction);
    amountEl.classList.toggle('compact-card__amount--in', snapshot.direction === 'inn');

    rowsEl.replaceChildren();

    const isComposite =
      snapshot.compositeLines !== undefined && snapshot.compositeLines.length >= 2;
    if (isComposite) {
      renderCompactCompositeLines(linesEl, snapshot.compositeLines!);
      show(linesEl, true);
    } else {
      linesEl.replaceChildren();
      show(linesEl, false);

      const acct = splitAccountLabel(snapshot.accountNumber, snapshot.accountLabel);
      const acctWrap = document.createElement('span');
      acctWrap.className = 'compact-row__value';
      if (acct.code !== '') {
        const codeSpan = document.createElement('span');
        codeSpan.className = 'compact-row__code';
        codeSpan.textContent = acct.code;
        acctWrap.append(codeSpan);
      }
      acctWrap.append(document.createTextNode(acct.name));
      rowsEl.append(createCompactRow(t('Konto', 'Account'), acctWrap));

      const vatText = formatCompactBookingVat({
        grossAmount: snapshot.amount,
        taxCode: snapshot.taxCode,
        taxCodes: snapshot.taxCodes,
      });
      rowsEl.append(createCompactRow(t('MVA', 'VAT'), vatText));
    }

    const fileBtn = document.createElement('button');
    fileBtn.type = 'button';
    fileBtn.className = 'compact-row__file';
    const iconWrap = document.createElement('span');
    iconWrap.className = 'compact-file-pill';
    iconWrap.append(buildDocumentIconSvg());
    const fileLabel = document.createElement('span');
    fileLabel.className = 'compact-file-name';
    fileLabel.textContent = snapshot.attachmentLabel;
    fileBtn.append(iconWrap, fileLabel);
    fileBtn.addEventListener('click', callbacks.onViewAttachment);
    rowsEl.append(createCompactRow(t('Bilag', 'Document'), fileBtn));

    rowsEl.append(createCompactRow(t('Bokføring', 'Posting'), snapshot.bookingModeLabel));

    const hasWarning = Boolean(snapshot.warningText && snapshot.warningText.trim() !== '');
    warnText.textContent = snapshot.warningText ?? '';
    show(warnEl, hasWarning);

    notesEl.replaceChildren();
    for (const note of snapshot.kiNotes) {
      const li = document.createElement('li');
      li.className = 'compact-note';
      li.dataset.severity = note.severity;

      const iconWrap = document.createElement('span');
      iconWrap.className = 'compact-note__icon';
      iconWrap.append(buildNoteIconSvg(note.severity));

      const content = document.createElement('div');
      content.className = 'compact-note__content';

      const titleNode = document.createElement('p');
      titleNode.className = 'compact-note__title';
      titleNode.textContent = note.title;
      content.append(titleNode);

      if (note.body !== null) {
        const bodyNode = document.createElement('p');
        bodyNode.className = 'compact-note__body';
        bodyNode.textContent = note.body;
        content.append(bodyNode);
      }

      if (note.linkHref !== null && note.linkLabel !== null) {
        const link = document.createElement('a');
        link.className = 'compact-note__link';
        link.href = note.linkHref;
        link.textContent = note.linkLabel;
        content.append(link);
      }

      li.append(iconWrap, content);
      notesEl.append(li);
    }
    show(notesEl, snapshot.kiNotes.length > 0);

    const hasCallout = Boolean(snapshot.calloutText && snapshot.calloutText.trim() !== '');
    calloutText.textContent = snapshot.calloutText ?? '';
    show(calloutEl, hasCallout);

    submitBtn.textContent = snapshot.submitLabel ?? t('Bekreft og bokfør', 'Confirm and post');
    show(psd2Row, snapshot.canPayNow);
  }

  function syncMirrorState(): void {
    const busy =
      callbacks.sourceSubmitBtn.disabled ||
      callbacks.sourcePayNowBtn?.disabled === true ||
      callbacks.sourceDismissBtn?.disabled === true;
    submitBtn.disabled = busy;
    payNowBtn.disabled = busy;
    dismissBtn.disabled = busy;
    const msg = callbacks.sourceStatusEl.textContent?.trim() ?? '';
    const tone = callbacks.sourceStatusEl.dataset.tone === 'ok' ? 'ok' : 'error';
    if (!callbacks.sourceStatusEl.hidden && msg !== '') {
      setStatus(statusEl, msg, tone);
    } else {
      setStatus(statusEl, '');
    }
  }

  const mirrorObserver = new MutationObserver(() => {
    if (!card.hidden) syncMirrorState();
  });
  mirrorObserver.observe(callbacks.sourceStatusEl, {
    childList: true,
    characterData: true,
    subtree: true,
    attributes: true,
    attributeFilter: ['hidden', 'data-tone'],
  });
  mirrorObserver.observe(callbacks.sourceSubmitBtn, {
    attributes: true,
    attributeFilter: ['disabled'],
  });
  if (callbacks.sourcePayNowBtn !== undefined) {
    mirrorObserver.observe(callbacks.sourcePayNowBtn, {
      attributes: true,
      attributeFilter: ['disabled'],
    });
  }
  if (callbacks.sourceDismissBtn !== undefined) {
    mirrorObserver.observe(callbacks.sourceDismissBtn, {
      attributes: true,
      attributeFilter: ['disabled'],
    });
  }

  function showCompact(): void {
    userOpenedFullForm = false;
    setStatus(statusEl, '');
    card.hidden = false;
    callbacks.actionCard.hidden = true;
    show(callbacks.returnRow, false);
    callbacks.splitContainer.dataset.compactFirst = 'true';
    syncMirrorState();
  }

  function openFullForm(): void {
    userOpenedFullForm = true;
    card.hidden = true;
    callbacks.actionCard.hidden = false;
    callbacks.form.hidden = false;
    show(callbacks.returnRow, Boolean(lastSnapshot?.eligible));
    delete callbacks.splitContainer.dataset.compactFirst;
  }

  function openIfReady(snapshot: MottakCompactSnapshot): void {
    lastSnapshot = snapshot;
    userOpenedFullForm = false;
    setStatus(statusEl, '');
    if (snapshot.eligible) {
      renderSnapshot(snapshot);
      showCompact();
    } else {
      card.hidden = true;
      callbacks.actionCard.hidden = false;
      show(callbacks.returnRow, false);
      delete callbacks.splitContainer.dataset.compactFirst;
    }
  }

  function refresh(snapshot: MottakCompactSnapshot): void {
    lastSnapshot = snapshot;
    if (!snapshot.eligible) {
      if (!card.hidden) openFullForm();
      show(callbacks.returnRow, false);
      return;
    }
    renderSnapshot(snapshot);
    if (!userOpenedFullForm && !card.hidden) {
      show(callbacks.returnRow, false);
    } else {
      show(callbacks.returnRow, !callbacks.form.hidden);
    }
  }

  function hide(): void {
    lastSnapshot = null;
    userOpenedFullForm = false;
    setStatus(statusEl, '');
    card.hidden = true;
    callbacks.actionCard.hidden = false;
    show(callbacks.returnRow, false);
    delete callbacks.splitContainer.dataset.compactFirst;
  }

  function setStatusText(message: string, tone?: 'ok' | 'error'): void {
    setStatus(statusEl, message, tone);
  }

  function isShowing(): boolean {
    return !card.hidden;
  }

  editBtn.addEventListener('click', openFullForm);
  callbacks.returnBtn.addEventListener('click', () => {
    if (lastSnapshot?.eligible) {
      renderSnapshot(lastSnapshot);
      showCompact();
    }
  });
  dismissBtn.addEventListener('click', callbacks.onDismiss);
  submitBtn.addEventListener('click', callbacks.onSubmit);
  payNowBtn.addEventListener('click', callbacks.onPayNow);

  return {
    openIfReady,
    refresh,
    openFullForm,
    hide,
    setStatusText,
    isShowing,
  };
}

export interface MottakSnapshotInputs {
  target: 'ehf' | 'mail';
  selectedEhf: IncomingEhfDetail | null;
  selectedMail: IncomingMailDetail | null;
  catalogue: CompanyCatalogue | null;
  mayWrite: boolean;
  directAccountMode: boolean;
  accountPicker: MottakAccountPickerController | null;
  typeSelect: HTMLSelectElement;
  taxSelect: HTMLSelectElement;
  mailPartySelect: HTMLSelectElement;
  postingPreviewEl: HTMLElement;
  compositeDraftLines?: readonly CompositeLineDraft[];
  answeredQuestionKeys?: ReadonlySet<string>;
}

const EMPTY_SNAPSHOT: MottakCompactSnapshot = {
  eligible: false,
  badgeText: null,
  supplierName: '',
  subtitle: '',
  amount: '',
  direction: 'ut',
  accountNumber: '',
  accountLabel: '',
  taxCode: '',
  taxCodes: [],
  attachmentLabel: '',
  bookingModeLabel: '',
  calloutText: null,
  warningText: null,
  kiNotes: [],
  canPayNow: false,
};

/** Read live DOM + document state on /innkommende/ into a compact card snapshot. */
export function buildMottakCompactSnapshot(inputs: MottakSnapshotInputs): MottakCompactSnapshot {
  const isEhf = inputs.target === 'ehf';
  const doc = isEhf ? inputs.selectedEhf : inputs.selectedMail;
  if (doc === null || inputs.catalogue === null) return EMPTY_SNAPSHOT;

  const mode = el<HTMLSelectElement>(isEhf ? '#book-mode' : '#mail-book-mode').value as
    | 'supplier_invoice'
    | 'paid'
    | 'private_outlay';
  const amount = el<HTMLInputElement>(isEhf ? '#book-amount' : '#mail-book-amount').value.trim();
  const occurredOn = el<HTMLInputElement>(isEhf ? '#book-date' : '#mail-book-date').value.trim();
  const dueDate = el<HTMLInputElement>(isEhf ? '#book-due-date' : '#mail-book-due-date').value.trim();
  const paymentMethod = el<HTMLSelectElement>(isEhf ? '#book-method' : '#mail-book-method').value;
  const taxCode = inputs.taxSelect.value;

  let accountNumber = '';
  let accountLabel = '';
  let isIncome = false;
  if (inputs.directAccountMode) {
    const picked = inputs.accountPicker?.getSelectedAccount() ?? null;
    if (picked !== null) {
      accountNumber = picked.number;
      accountLabel = translateText(picked.description);
      isIncome = picked.account_type === 'inntekt';
    }
  } else {
    const entry = inputs.catalogue.types.find((item) => item.code === inputs.typeSelect.value) ?? null;
    if (entry !== null) {
      accountNumber = entry.account_number;
      accountLabel = translateText(entry.label);
      isIncome = entry.books_as === 'inn';
    }
  }

  const supplierModeNeedsInfo =
    !isEhf &&
    mode === 'supplier_invoice' &&
    (!inputs.mailPartySelect.value || !el<HTMLInputElement>('#mail-book-invoice-number').value.trim());

  const ehfDoc = isEhf ? inputs.selectedEhf : null;
  const mailDoc = !isEhf ? inputs.selectedMail : null;
  const mailDesc = !isEhf ? el<HTMLInputElement>('#mail-book-desc').value.trim() : '';
  const compSummary =
    !isEhf && inputs.compositeDraftLines && inputs.compositeDraftLines.length >= 2
      ? summarizeCompositeLines(inputs.compositeDraftLines, inputs.catalogue, mailDesc)
      : null;

  const hasUnresolvedQuestions =
    mailDoc !== null &&
    actionableSuggestionQuestions(mailDoc.ai_suggestion, inputs.answeredQuestionKeys).length > 0;

  const eligible = canShowMottakCompactCard({
    status: doc.status,
    mayWrite: inputs.mayWrite,
    amount: compSummary ? compSummary.netAmount : amount,
    occurredOn,
    hasAccountOrType: accountNumber !== '' || accountLabel !== '',
    taxCode: compSummary ? undefined : taxCode,
    currency: ehfDoc?.currency ?? 'NOK',
    supplierModeNeedsInfo,
    hasUnresolvedQuestions,
    composite:
      compSummary === null
        ? undefined
        : {
            lineCount: compSummary.lines.length,
            allComplete: compSummary.allComplete,
            netDirection: compSummary.netDirection,
            netAmount: compSummary.netAmount,
          },
  });

  const mailPartyOption = inputs.mailPartySelect.selectedOptions[0]?.textContent?.trim() ?? '';
  const supplierName = ehfDoc
    ? ehfDoc.seller_name
    : (inputs.mailPartySelect.value && mailPartyOption !== '' ? mailPartyOption : '') ||
      mailDoc?.ai_suggestion?.counterparty_name ||
      mailDoc?.hint_vendor ||
      mailDoc?.subject ||
      mailDoc?.filename ||
      '';

  const source = ehfDoc ? 'ehf' : mailDoc?.source_kind === 'opplasting' ? 'opplasting' : 'epost';
  const bookingModeLabel =
    mode === 'supplier_invoice'
      ? t('Ubetalt leverandørfaktura (2400)', 'Unpaid supplier invoice (2400)')
      : mode === 'private_outlay'
        ? t('Betalt privat (utlegg)', 'Paid privately (outlay)')
        : paymentMethod === 'kontant'
          ? t('Allerede betalt (Kontant)', 'Already paid (Cash)')
          : paymentMethod === 'kredittkort'
            ? t('Allerede betalt (Kredittkort)', 'Already paid (Credit card)')
            : t('Allerede betalt (Bank)', 'Already paid (Bank)');

  const warningParts: string[] = [];
  if (ehfDoc) {
    const prepaid = describePrepaidInvoice({
      gross_amount: ehfDoc.gross_amount,
      prepaid_amount: ehfDoc.prepaid_amount,
      payable_amount: ehfDoc.payable_amount,
      currency: ehfDoc.currency,
      isCreditNote: ehfDoc.document_type === 'kreditnota',
    });
    if (prepaid.hasPrepaid && prepaid.noticeText) {
      warningParts.push(prepaid.noticeText);
    }
    if (ehfDoc.has_mixed_vat) {
      warningParts.push(
        t(
          'E-fakturaen har flere mva-satser. Kontroller mva-beløpet før du bokfører.',
          'This e-invoice has multiple VAT rates. Check the VAT amount before posting.',
        ),
      );
    }
  }
  if (mailDoc) {
    if (!el('#mail-duplicate-banner').hidden) {
      warningParts.push(
        t(
          'Mulig duplikat funnet. Kontroller bilaget før bokføring.',
          'Possible duplicate found. Check the document before posting.',
        ),
      );
    }
    if (!el('#mail-warnings').hidden) {
      warningParts.push(
        t(
          'Avsendervarsel på e-posten. Kontroller avsender før bokføring.',
          'Sender warning on this email. Verify the sender before posting.',
        ),
      );
    }
  }

  const previewText = inputs.postingPreviewEl.textContent?.trim() || null;
  const payNowBtn = el<HTMLButtonElement>(isEhf ? '#book-pay-now-btn' : '#mail-book-pay-now-btn');
  const kiNotes = mailDoc?.ai_suggestion
    ? compactNoteViewModels(normalizeSuggestionNotes(mailDoc.ai_suggestion), {
        hasBankMatch: Boolean(mailDoc.ai_suggestion.bank_match),
      })
    : [];

  return {
    eligible,
    badgeText: ehfDoc
      ? t('Mottatt som EHF', 'Received as EHF')
      : mailDoc?.ai_suggestion
        ? t('Myntos KI leste vedlegget', 'Myntos AI read the attachment')
        : null,
    supplierName,
    subtitle: mottakCompactSubtitle({
      source,
      dateIso: occurredOn || null,
      dueDateIso: dueDate || null,
      bookingMode: mode,
      paymentMethod,
      compositeLineCount: compSummary?.lines.length,
    }),
    amount: compSummary ? compSummary.netAmount : amount,
    direction: compSummary
      ? (compSummary.netDirection ?? 'ut')
      : ehfDoc?.document_type === 'kreditnota' || (!isEhf && mode === 'paid' && isIncome)
        ? 'inn'
        : 'ut',
    accountNumber: compSummary ? '' : accountNumber,
    accountLabel: compSummary ? '' : accountLabel,
    taxCode: compSummary ? '' : taxCode,
    taxCodes: inputs.catalogue.tax_codes,
    compositeLines: compSummary?.lines,
    attachmentLabel: ehfDoc
      ? `EHF ${ehfDoc.invoice_number}`
      : mailDoc?.filename ?? t('Vedlegg', 'Attachment'),
    bookingModeLabel,
    calloutText: previewText,
    warningText: warningParts.length > 0 ? warningParts.join(' ') : null,
    kiNotes,
    canPayNow: !payNowBtn.hidden,
    submitLabel: t('Bekreft og bokfør', 'Confirm and post'),
  };
}
