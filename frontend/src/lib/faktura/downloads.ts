/**
 * Safe company-scoped binary downloads for `/faktura/` and inline invoice cards.
 *
 * Every PDF, EHF XML, reminder PDF, and extra attachment download routes through
 * `requestBlob()` so the frontend consistency wall (`assertActiveCompany()`
 * before and after fetch), explicit `Accept-Language: nb|en`, MIME neutralization,
 * and `pagehide`-safe object URL revocation (`triggerBlobDownload()`) are always
 * enforced instead of raw `<a href="https://api.myntos.no/...">` links.
 */
import {
  ApiError,
  requestBlob,
  type Faktura,
  type InvoiceAttachmentSummary,
  type InvoiceReminder,
} from '../api';
import { setStatus, triggerBlobDownload } from '../dom';
import { t } from '../i18n';

const MAX_DOWNLOAD_FILENAME_LEN = 180;

/**
 * Sanitize a server- or user-supplied filename before handing it to `<a download>`.
 * Strips ASCII control characters, path separators, shell/OS-reserved characters,
 * and leading dots so traversal or header quirks cannot reach the download prompt.
 */
export function sanitizeDownloadFilename(
  raw: string | null | undefined,
  fallback: string,
): string {
  const safeFallback = fallback.trim() || 'nedlasting';
  if (typeof raw !== 'string') return safeFallback;
  const cleaned = raw
    .replace(/[\u0000-\u001f\u007f]/g, '')
    .replace(/[/\\]/g, '_')
    .replace(/["<>|:*?]/g, '')
    .replace(/^\.+/, '')
    .trim();
  return cleaned !== '' ? cleaned.slice(0, MAX_DOWNLOAD_FILENAME_LEN) : safeFallback;
}

function assertPositiveInt(value: number): void {
  if (!Number.isSafeInteger(value) || value < 1) {
    throw new ApiError(
      0,
      t('Ugyldig forespørselsadresse.', 'Invalid request path.'),
      'invalid_path',
    );
  }
}

export function documentDownloadStem(
  doc: Pick<Faktura, 'id'> & Partial<Pick<Faktura, 'document_number' | 'document_type'>>,
): string {
  const prefix = doc.document_type === 'kreditnota' ? 'kreditnota' : 'faktura';
  const numPart =
    doc.document_number !== null &&
    doc.document_number !== undefined &&
    doc.document_number.trim() !== ''
      ? doc.document_number.trim().replace(/[^A-Za-z0-9_-]+/g, '-')
      : `utkast-${doc.id}`;
  return `${prefix}-${numPart}`;
}

export interface SafeDownloadOptions {
  path: string;
  filename: string;
  fallbackFilename: string;
  fallbackError: string;
  trigger?: HTMLElement | null;
  statusEl?: HTMLElement | null;
  revokeDelayMs?: number;
}

function isButtonControl(node: HTMLElement | null | undefined): node is HTMLButtonElement {
  return node !== null && node !== undefined && node.tagName.toUpperCase() === 'BUTTON';
}

export async function downloadCompanyBlob(options: SafeDownloadOptions): Promise<void> {
  const trigger = options.trigger ?? null;
  if (isButtonControl(trigger) && trigger.disabled) return;
  if (trigger?.dataset.downloading === 'true') return;

  if (trigger !== null) {
    trigger.dataset.downloading = 'true';
    trigger.setAttribute('aria-busy', 'true');
    if (isButtonControl(trigger)) trigger.disabled = true;
  }
  if (options.statusEl) setStatus(options.statusEl, '');

  try {
    const blob = await requestBlob(options.path, { cache: 'no-store' });
    const safeName = sanitizeDownloadFilename(options.filename, options.fallbackFilename);
    triggerBlobDownload(blob, safeName, options.revokeDelayMs ?? 4000);
  } catch (error: unknown) {
    if (options.statusEl) {
      setStatus(
        options.statusEl,
        error instanceof ApiError ? error.message : options.fallbackError,
      );
    }
  } finally {
    if (trigger !== null) {
      delete trigger.dataset.downloading;
      trigger.removeAttribute('aria-busy');
      if (isButtonControl(trigger)) trigger.disabled = false;
    }
  }
}

export function downloadFakturaPdf(
  companyId: number,
  doc: Pick<Faktura, 'id'> & Partial<Pick<Faktura, 'document_number' | 'document_type'>>,
  trigger?: HTMLElement | null,
  statusEl?: HTMLElement | null,
): Promise<void> {
  try {
    assertPositiveInt(companyId);
    assertPositiveInt(doc.id);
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
  const filename = `${documentDownloadStem(doc)}.pdf`;
  return downloadCompanyBlob({
    path: `/api/v1/companies/${companyId}/faktura/${doc.id}/pdf`,
    filename,
    fallbackFilename: `faktura-${doc.id}.pdf`,
    fallbackError: t('Kunne ikke laste ned PDF.', 'Could not download PDF.'),
    trigger,
    statusEl,
  });
}

export function downloadFakturaEhf(
  companyId: number,
  doc: Pick<Faktura, 'id'> & Partial<Pick<Faktura, 'document_number' | 'document_type'>>,
  trigger?: HTMLElement | null,
  statusEl?: HTMLElement | null,
): Promise<void> {
  try {
    assertPositiveInt(companyId);
    assertPositiveInt(doc.id);
  } catch (error: unknown) {
    if (statusEl) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned EHF-filen.', 'Could not download the EHF file.'),
      );
    }
    return Promise.resolve();
  }
  const filename = `${documentDownloadStem(doc)}.xml`;
  return downloadCompanyBlob({
    path: `/api/v1/companies/${companyId}/faktura/${doc.id}/ehf`,
    filename,
    fallbackFilename: `faktura-${doc.id}.xml`,
    fallbackError: t('Kunne ikke laste ned EHF-filen.', 'Could not download the EHF file.'),
    trigger,
    statusEl,
  });
}

export function downloadReminderPdf(
  companyId: number,
  documentId: number,
  reminder: Pick<InvoiceReminder, 'id' | 'kind' | 'sequence_no'>,
  trigger?: HTMLElement | null,
  statusEl?: HTMLElement | null,
): Promise<void> {
  try {
    assertPositiveInt(companyId);
    assertPositiveInt(documentId);
    assertPositiveInt(reminder.id);
  } catch (error: unknown) {
    if (statusEl) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned purrings-PDF.', 'Could not download reminder PDF.'),
      );
    }
    return Promise.resolve();
  }
  const safeKind = reminder.kind.replace(/[^a-z0-9_-]+/gi, '') || 'purring';
  const filename = `${safeKind}-${reminder.sequence_no}.pdf`;
  return downloadCompanyBlob({
    path: `/api/v1/companies/${companyId}/faktura/${documentId}/purringer/${reminder.id}/pdf`,
    filename,
    fallbackFilename: `purring-${reminder.id}.pdf`,
    fallbackError: t('Kunne ikke laste ned purrings-PDF.', 'Could not download reminder PDF.'),
    trigger,
    statusEl,
  });
}

export function downloadInvoiceExtraAttachment(
  companyId: number,
  documentId: number,
  attachment: Pick<InvoiceAttachmentSummary, 'id' | 'filename'>,
  trigger?: HTMLElement | null,
  statusEl?: HTMLElement | null,
): Promise<void> {
  try {
    assertPositiveInt(companyId);
    assertPositiveInt(documentId);
    assertPositiveInt(attachment.id);
  } catch (error: unknown) {
    if (statusEl) {
      setStatus(
        statusEl,
        error instanceof ApiError
          ? error.message
          : t('Kunne ikke laste ned vedlegget.', 'Could not download the attachment.'),
      );
    }
    return Promise.resolve();
  }
  return downloadCompanyBlob({
    path: `/api/v1/companies/${companyId}/utsendelse/faktura/${documentId}/vedlegg/${attachment.id}`,
    filename: attachment.filename,
    fallbackFilename: `vedlegg-${attachment.id}`,
    fallbackError: t('Kunne ikke laste ned vedlegget.', 'Could not download the attachment.'),
    trigger,
    statusEl,
  });
}

/**
 * Bind an existing static `<a href="#">` element (owned by `.astro` markup) to a
 * safe `requestBlob()` download without exposing a direct API URL in `href`.
 */
export function bindDownloadAnchor(
  anchor: HTMLAnchorElement,
  onDownload: () => Promise<void>,
): void {
  anchor.href = '#';
  anchor.setAttribute('role', 'button');
  anchor.onclick = (event: MouseEvent) => {
    event.preventDefault();
    void onDownload();
  };
}

/** Create a `<button type="button">` styled like a link or button that runs a safe blob download. */
export function createDownloadButton(
  text: string,
  className: string,
  onDownload: (btn: HTMLButtonElement) => Promise<void>,
): HTMLButtonElement {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = className;
  btn.textContent = text;
  btn.addEventListener('click', () => {
    void onDownload(btn);
  });
  return btn;
}
