/**
 * Shared collapsed preview-card types, parser, `<details>` disclosure builder,
 * and native `<dialog>` PDF preview modal for inline quote & entity chat cards.
 */
import { ApiError, fetchQuotePdf, type Company } from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { setStatus, show } from '../dom';
import { downloadCompanyBlob } from '../faktura/downloads';
import { makeChevronSvg } from '../faktura/inline_invoice_views';
import { pdfInline } from '../faktura/labels';
import { t } from '../i18n';
import { canInCompany, safeNext } from '../session';

export interface CompactPreviewLine {
  description: string;
  meta: string;
  amount: string;
}

export interface CompactPreviewRow {
  label: string;
  value: string;
  numeric?: boolean;
  stacked?: boolean;
  noTranslate?: boolean;
}

export interface CompactPreviewCard {
  entity_kind: string;
  badge: string;
  title: string;
  subtitle: string;
  amount: string | null;
  amount_caption: string | null;
  initials: string;
  lines: CompactPreviewLine[];
  primary_rows: CompactPreviewRow[];
  detail_rows: CompactPreviewRow[];
  callout: string | null;
  confirm_label: string;
  open_label: string;
}

function strOrEmpty(val: unknown): string {
  return typeof val === 'string' ? val.trim() : '';
}

function strOrNull(val: unknown): string | null {
  const s = strOrEmpty(val);
  return s === '' ? null : s;
}

function parseRows(raw: unknown): CompactPreviewRow[] {
  if (!Array.isArray(raw)) return [];
  const rows: CompactPreviewRow[] = [];
  for (const item of raw) {
    if (typeof item !== 'object' || item === null) continue;
    const obj = item as Record<string, unknown>;
    const label = strOrEmpty(obj.label);
    const value = strOrEmpty(obj.value);
    if (label === '' || value === '') continue;
    rows.push({
      label,
      value,
      numeric: obj.numeric === true,
      stacked: obj.stacked === true,
    });
  }
  return rows;
}

function parseLines(raw: unknown): CompactPreviewLine[] {
  if (!Array.isArray(raw)) return [];
  const lines: CompactPreviewLine[] = [];
  for (const item of raw) {
    if (typeof item !== 'object' || item === null) continue;
    const obj = item as Record<string, unknown>;
    const description = strOrEmpty(obj.description);
    if (description === '') continue;
    lines.push({
      description,
      meta: strOrEmpty(obj.meta),
      amount: strOrEmpty(obj.amount),
    });
  }
  return lines;
}

/** Extract a validated collapsed `CompactPreviewCard` from a `ChatActionProposal`. */
export function extractPreviewCard(proposal: ChatActionProposal): CompactPreviewCard | null {
  const payload = proposal.payload;
  if (typeof payload !== 'object' || payload === null) return null;
  const raw = payload.preview_card;
  if (typeof raw !== 'object' || raw === null) return null;
  const obj = raw as Record<string, unknown>;
  const title = strOrEmpty(obj.title);
  const badge = strOrEmpty(obj.badge);
  if (title === '' || badge === '') return null;
  return {
    entity_kind: strOrEmpty(obj.entity_kind) || 'api_handling',
    badge,
    title,
    subtitle: strOrEmpty(obj.subtitle),
    amount: strOrNull(obj.amount),
    amount_caption: strOrNull(obj.amount_caption),
    initials: strOrEmpty(obj.initials) || title.slice(0, 2).toUpperCase(),
    lines: parseLines(obj.lines),
    primary_rows: parseRows(obj.primary_rows),
    detail_rows: parseRows(obj.detail_rows),
    callout: strOrNull(obj.callout),
    confirm_label: strOrEmpty(obj.confirm_label) || t('Godkjenn og utfør', 'Approve and execute'),
    open_label: strOrEmpty(obj.open_label) || t('Åpne', 'Open'),
  };
}

/** Map a compact preview card's `entity_kind` to the backend permission required to write it. */
export function requiredPermissionForEntityKind(entityKind: string): string {
  switch (entityKind) {
    case 'tilbud':
    case 'ordrebekreftelse':
      return 'quotes:write';
    case 'fast_faktura':
      return 'invoices:write';
    case 'produkt':
      return 'products:write';
    case 'kunde':
      return 'customers:write';
    case 'dimensjon':
    case 'konto':
      return 'ledger:chart';
    default:
      return 'ledger:write';
  }
}

/** Whether the active company's permissions allow confirming/executing `proposal`. */
export function canExecuteChatAction(
  company: Company | null | undefined,
  proposal: ChatActionProposal,
): boolean {
  if (company === null || company === undefined) return false;
  if (proposal.action_type === 'utkast_tilbud') {
    return canInCompany(company, 'quotes:write');
  }
  if (
    proposal.action_type === 'utkast_faktura' ||
    proposal.action_type === 'forhandsfyll_fast_faktura'
  ) {
    return canInCompany(company, 'invoices:write') || canInCompany(company, 'ledger:write');
  }
  if (proposal.action_type === 'api_utfor') {
    const card = extractPreviewCard(proposal);
    if (card !== null) {
      return canInCompany(company, requiredPermissionForEntityKind(card.entity_kind));
    }
  }
  return canInCompany(company, 'ledger:write');
}

/** Build a compact `<dl class="compact-rows">` list of key-value rows. */
export function buildCompactRowsList(rows: readonly CompactPreviewRow[]): HTMLDListElement {
  const dl = document.createElement('dl');
  dl.className = 'compact-rows';
  for (const item of rows) {
    const row = document.createElement('div');
    row.className = item.stacked ? 'compact-row compact-row--stack' : 'compact-row';
    const dt = document.createElement('dt');
    dt.className = 'compact-row__label';
    dt.textContent = item.label;
    const dd = document.createElement('dd');
    dd.className = item.numeric
      ? 'compact-row__value compact-row__value--num'
      : 'compact-row__value';
    dd.textContent = item.value;
    if (item.noTranslate) dd.setAttribute('data-no-translate', '');
    row.append(dt, dd);
    dl.append(row);
  }
  return dl;
}

/** Build a compact `<ul class="compact-lines">` list of itemized lines. */
export function buildCompactLinesList(
  lines: readonly CompactPreviewLine[],
  ariaLabel: string,
): HTMLUListElement {
  const ul = document.createElement('ul');
  ul.className = 'compact-lines';
  ul.setAttribute('aria-label', ariaLabel);
  for (const ln of lines) {
    const li = document.createElement('li');
    li.className = 'compact-line';
    const main = document.createElement('div');
    main.className = 'compact-line__main';
    const desc = document.createElement('span');
    desc.className = 'compact-line__desc';
    desc.textContent = ln.description;
    desc.setAttribute('data-no-translate', '');
    main.append(desc);
    if (ln.meta !== '') {
      const meta = document.createElement('span');
      meta.className = 'compact-line__meta';
      meta.textContent = ln.meta;
      main.append(meta);
    }
    const amt = document.createElement('span');
    amt.className = 'compact-row__value compact-row__value--num';
    amt.textContent = ln.amount;
    li.append(main, amt);
    ul.append(li);
  }
  return ul;
}

/** Build the collapsed `<details class="compact-more">` ("Alle detaljer") section. */
export function buildCollapsedDetails(
  detailRows: readonly CompactPreviewRow[],
  summaryText?: string,
): HTMLDetailsElement | null {
  if (detailRows.length === 0) return null;
  const details = document.createElement('details');
  details.className = 'compact-more';
  const summary = document.createElement('summary');
  const label = document.createElement('span');
  label.textContent = summaryText ?? t('Alle detaljer', 'All details');
  summary.append(label, makeChevronSvg());
  const body = document.createElement('div');
  body.className = 'compact-more__body';
  body.append(buildCompactRowsList(detailRows));
  details.append(summary, body);
  return details;
}

// --- Safe Blob Download & Native `<dialog>` PDF Preview for Quotes ------------

function assertPositiveInt(value: number): void {
  if (!Number.isSafeInteger(value) || value < 1) {
    throw new ApiError(
      0,
      t('Ugyldig forespørselsadresse.', 'Invalid request path.'),
      'invalid_path',
    );
  }
}

/**
 * Download a quote or order-confirmation PDF via `requestBlob()` so the
 * frontend company wall (`assertActiveCompany`), explicit `Accept-Language`,
 * MIME neutralization, and `pagehide`-safe URL cleanup are always enforced.
 */
export function downloadQuotePdf(
  companyId: number,
  quote: { id: number; kind?: string | null; quote_number?: string | null },
  trigger?: HTMLElement | null,
  statusEl?: HTMLElement | null,
): Promise<void> {
  try {
    assertPositiveInt(companyId);
    assertPositiveInt(quote.id);
  } catch (error: unknown) {
    if (statusEl) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned PDF.', 'Could not download PDF.'),
      );
    }
    return Promise.resolve();
  }
  const prefix = quote.kind === 'ordrebekreftelse' ? 'ordrebekreftelse' : 'tilbud';
  const rawNum = typeof quote.quote_number === 'string' ? quote.quote_number.trim() : '';
  const numPart = rawNum !== '' ? rawNum.replace(/[^A-Za-z0-9_-]+/g, '-') : String(quote.id);
  const filename = `${prefix}-${numPart}.pdf`;
  return downloadCompanyBlob({
    path: `/api/v1/companies/${companyId}/tilbud/${quote.id}/pdf`,
    filename,
    fallbackFilename: `${prefix}-${quote.id}.pdf`,
    fallbackError: t('Kunne ikke laste ned PDF.', 'Could not download PDF.'),
    trigger,
    statusEl,
  });
}

let quotePdfDialogEl: HTMLDialogElement | null = null;
let quotePdfObjectUrl: string | null = null;
let quotePdfTicket = 0;
let quotePdfPagehideBound = false;
let activeQuotePdfTarget: {
  companyId: number;
  quoteId: number;
  quoteNumber?: string | null;
  kind?: string | null;
} | null = null;

function revokeQuotePdfUrl(): void {
  if (quotePdfObjectUrl !== null) {
    URL.revokeObjectURL(quotePdfObjectUrl);
    quotePdfObjectUrl = null;
  }
}

function showDialogSafe(dialog: HTMLDialogElement): void {
  if (typeof dialog.showModal === 'function') {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.open = true;
  }
}

function closeDialogSafe(dialog: HTMLDialogElement): void {
  if (typeof dialog.close === 'function') {
    if (dialog.open) dialog.close();
  } else if (dialog.open) {
    dialog.open = false;
    if (typeof dialog.dispatchEvent === 'function' && typeof Event === 'function') {
      dialog.dispatchEvent(new Event('close'));
    }
  }
}

function ensureQuotePdfDialog(): HTMLDialogElement {
  if (quotePdfDialogEl !== null && quotePdfDialogEl.isConnected) return quotePdfDialogEl;
  const dialog = document.createElement('dialog');
  dialog.className = 'compact-preview-dialog';
  dialog.setAttribute('aria-labelledby', 'inline-quote-pdf-title');

  const head = document.createElement('header');
  head.className = 'compact-preview-dialog__head';
  const title = document.createElement('h2');
  title.className = 'compact-preview-dialog__title';
  title.id = 'inline-quote-pdf-title';
  title.textContent = t('Forhåndsvisning', 'Preview');

  const actions = document.createElement('div');
  actions.className = 'compact-preview-dialog__actions';

  const downloadBtn = document.createElement('button');
  downloadBtn.type = 'button';
  downloadBtn.className = 'btn btn-ghost btn-small';
  downloadBtn.dataset.role = 'download';
  downloadBtn.textContent = t('Last ned PDF', 'Download PDF');

  const editLink = document.createElement('a');
  editLink.className = 'btn btn-ghost btn-small';
  editLink.dataset.role = 'edit';
  editLink.textContent = t('Rediger', 'Edit');

  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'btn btn-primary btn-small';
  closeBtn.dataset.role = 'close';
  closeBtn.textContent = t('Lukk', 'Close');
  closeBtn.addEventListener('click', () => closeDialogSafe(dialog));

  actions.append(downloadBtn, editLink, closeBtn);
  head.append(title, actions);

  const body = document.createElement('div');
  body.className = 'compact-preview-dialog__body';

  const downloadError = document.createElement('p');
  downloadError.className = 'status compact-card__status';
  downloadError.dataset.role = 'download-error';
  downloadError.hidden = true;

  downloadBtn.addEventListener('click', () => {
    const target = activeQuotePdfTarget;
    if (target === null) return;
    void downloadQuotePdf(
      target.companyId,
      { id: target.quoteId, quote_number: target.quoteNumber, kind: target.kind },
      downloadBtn,
      downloadError,
    );
  });

  const pane = document.createElement('div');
  pane.className = 'pdf-pane';
  pane.dataset.role = 'pane';

  const statusText = document.createElement('p');
  statusText.className = 'pdf-text';
  statusText.dataset.role = 'status';
  statusText.setAttribute('role', 'status');
  statusText.setAttribute('aria-live', 'polite');

  const frame = document.createElement('iframe');
  frame.className = 'pdf-frame';
  frame.dataset.role = 'frame';
  frame.title = t('Tilbud eller ordrebekreftelse som PDF', 'Quote or order confirmation as PDF');
  frame.hidden = true;
  pane.append(statusText, frame);

  const fallback = document.createElement('p');
  fallback.className = 'pdf-text';
  fallback.dataset.role = 'fallback';
  fallback.hidden = true;
  fallback.textContent = t(
    'Nettleseren kan ikke vise PDF direkte inne i vinduet. Bruk «Last ned PDF» over for å åpne dokumentet.',
    'The browser cannot display PDF inline. Use "Download PDF" above to open the document.',
  );

  body.append(downloadError, pane, fallback);
  dialog.append(head, body);

  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) closeDialogSafe(dialog);
  });
  dialog.addEventListener('close', () => {
    quotePdfTicket += 1;
    activeQuotePdfTarget = null;
    revokeQuotePdfUrl();
    setStatus(downloadError, '');
    if (typeof frame.removeAttribute === 'function') frame.removeAttribute('src');
    show(frame, false);
  });

  if (
    !quotePdfPagehideBound &&
    typeof window !== 'undefined' &&
    typeof window.addEventListener === 'function'
  ) {
    quotePdfPagehideBound = true;
    window.addEventListener('pagehide', revokeQuotePdfUrl);
  }

  if (document.body && typeof document.body.append === 'function') {
    document.body.append(dialog);
  }
  quotePdfDialogEl = dialog;
  return dialog;
}

export function openInlineQuotePdfDialog(options: {
  companyId: number;
  quoteId: number;
  title: string;
  editHref: string;
  quoteNumber?: string | null;
  kind?: string | null;
}): void {
  const dialog = ensureQuotePdfDialog();
  const titleEl = dialog.querySelector<HTMLElement>('#inline-quote-pdf-title');
  const downloadEl = dialog.querySelector<HTMLButtonElement>('[data-role="download"]');
  const editEl = dialog.querySelector<HTMLAnchorElement>('[data-role="edit"]');
  const closeEl = dialog.querySelector<HTMLButtonElement>('[data-role="close"]');
  const downloadErrEl = dialog.querySelector<HTMLElement>('[data-role="download-error"]');
  const paneEl = dialog.querySelector<HTMLElement>('[data-role="pane"]');
  const statusEl = dialog.querySelector<HTMLElement>('[data-role="status"]');
  const frameEl = dialog.querySelector<HTMLIFrameElement>('[data-role="frame"]');
  const fallbackEl = dialog.querySelector<HTMLElement>('[data-role="fallback"]');

  activeQuotePdfTarget = {
    companyId: options.companyId,
    quoteId: options.quoteId,
    quoteNumber: options.quoteNumber ?? null,
    kind: options.kind ?? null,
  };

  if (titleEl) {
    titleEl.textContent = options.title;
    titleEl.setAttribute('data-no-translate', '');
  }
  if (downloadEl) downloadEl.textContent = t('Last ned PDF', 'Download PDF');
  if (closeEl) closeEl.textContent = t('Lukk', 'Close');
  if (downloadErrEl) setStatus(downloadErrEl, '');
  if (editEl) {
    editEl.textContent = t('Rediger', 'Edit');
    const safeHref = safeNext(options.editHref);
    if (safeHref !== '/' || options.editHref === '/') {
      editEl.href = safeHref;
      show(editEl, true);
    } else {
      editEl.removeAttribute('href');
      show(editEl, false);
    }
  }
  if (frameEl) {
    frameEl.title = t('Tilbud eller ordrebekreftelse som PDF', 'Quote or order confirmation as PDF');
  }
  if (fallbackEl) {
    fallbackEl.textContent = t(
      'Nettleseren kan ikke vise PDF direkte inne i vinduet. Bruk «Last ned PDF» over for å åpne dokumentet.',
      'The browser cannot display PDF inline. Use "Download PDF" above to open the document.',
    );
  }

  showDialogSafe(dialog);
  if (!paneEl || !statusEl || !frameEl || !fallbackEl) return;

  const ticket = ++quotePdfTicket;
  revokeQuotePdfUrl();
  if (typeof frameEl.removeAttribute === 'function') frameEl.removeAttribute('src');
  show(frameEl, false);
  show(paneEl, pdfInline);
  show(fallbackEl, !pdfInline);
  if (!pdfInline) return;

  statusEl.textContent = t('Lager forhåndsvisningen …', 'Generating preview …');
  show(statusEl, true);

  void fetchQuotePdf(options.companyId, options.quoteId)
    .then((blob) => {
      if (ticket !== quotePdfTicket || !dialog.open) return;
      if (blob === null) {
        statusEl.textContent = t(
          'Vi fikk ikke vist PDF-en her. Last den ned i stedet.',
          'Could not display the PDF here. Download it instead.',
        );
        show(statusEl, true);
        return;
      }
      quotePdfObjectUrl = URL.createObjectURL(blob);
      frameEl.src = quotePdfObjectUrl;
      show(statusEl, false);
      show(frameEl, true);
    })
    .catch(() => {
      if (ticket !== quotePdfTicket || !dialog.open) return;
      statusEl.textContent = t(
        'Vi fikk ikke vist PDF-en her. Last den ned i stedet.',
        'Could not display the PDF here. Download it instead.',
      );
      show(statusEl, true);
    });
}
