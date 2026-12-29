/**
 * PII scrubbing (bfcache / form-close hygiene) and safe blob download helpers
 * for `/aksjonaer/`.
 *
 * Shareholder forms handle unmasked 11-digit Norwegian national IDs
 * (fødselsnummer / D-nummer) and RF-1086-U XML exports containing them. Every
 * form close, reset, kind switch, year switch, and `pagehide` scrubs sensitive
 * inputs from the DOM, and every PDF/XML download flows through `requestBlob`
 * so `assertActiveCompany()`, MIME neutralization, and `URL.revokeObjectURL()`
 * are guaranteed.
 */

import { ApiError } from '../api';
import { setStatus, triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';

/** Mark a DOM node carrying untrusted shareholder/filename strings so runtime i18n leaves it verbatim. */
export function markNoTranslate<T extends HTMLElement>(node: T): T {
  node.setAttribute('data-no-translate', '');
  return node;
}

/** Scrub all sensitive shareholder inputs (especially 11-digit fødselsnummer) from `#holder-form`. */
export function scrubHolderFormPii(holderForm: HTMLFormElement): void {
  const sensitiveSelectors = [
    '#holder-fnr',
    '#holder-orgnr',
    '#holder-foreign-id',
    '#holder-name',
    '#holder-address',
    '#holder-postal',
    '#holder-city',
    '#holder-email',
    '#holder-edit-id',
  ];
  for (const selector of sensitiveSelectors) {
    const inp = holderForm.querySelector<HTMLInputElement>(selector);
    if (inp) inp.value = '';
  }
  const ownCb = holderForm.querySelector<HTMLInputElement>('#holder-own');
  if (ownCb) ownCb.checked = false;
  const openings = holderForm.querySelector<HTMLElement>('#holder-openings');
  if (openings) openings.replaceChildren();
}

/** Scrub counterparty national IDs / orgnrs inside a container before detaching or hiding rows. */
export function scrubEventLinesPii(container: ParentNode): void {
  for (const inp of container.querySelectorAll<HTMLInputElement>(
    'input[data-field="counterparty_national_id"], input[data-field="counterparty_orgnr"]',
  )) {
    inp.value = '';
  }
}

/** Scrub counterparty national IDs / orgnrs and clear dynamic line rows from `#event-form`. */
export function scrubEventFormPii(eventForm: HTMLFormElement): void {
  scrubEventLinesPii(eventForm);
  const lines = eventForm.querySelector<HTMLElement>('#ev-lines');
  if (lines) lines.replaceChildren();
  eventForm.reset();
}

/** Scrub both shareholder and event forms (used on `pagehide` bfcache hygiene and year switches). */
export function scrubAllAksjonaerPii(
  holderForm: HTMLFormElement,
  eventForm: HTMLFormElement,
): void {
  scrubHolderFormPii(holderForm);
  scrubEventFormPii(eventForm);
}

export interface BlobDownloadManager {
  download(opts: {
    fetchBlob: () => Promise<Blob>;
    filename: string;
    fallbackFilename?: string;
    trigger?: HTMLElement | null;
    statusEl: HTMLElement;
    fallbackError: string;
  }): Promise<void>;
  revokeAll(): void;
}

function isButtonElement(node: HTMLElement | null | undefined): node is HTMLButtonElement {
  return node !== null && node !== undefined && node.tagName.toUpperCase() === 'BUTTON';
}

/**
 * Create a scoped blob-download helper that fetches binary files through
 * `requestBlob()`, sanitizes the download filename via
 * `sanitizeDownloadFilename()`, prevents concurrent double-clicks per trigger,
 * and delegates to `triggerBlobDownload()` for immediate click-error and
 * `pagehide`-safe `URL.revokeObjectURL()` cleanup.
 */
export function createBlobDownloadManager(revokeDelayMs = 4_000): BlobDownloadManager {
  return {
    async download({
      fetchBlob,
      filename,
      fallbackFilename,
      trigger = null,
      statusEl,
      fallbackError,
    }) {
      if (isButtonElement(trigger) && trigger.disabled) return;
      if (trigger?.dataset.downloading === 'true') return;
      if (trigger !== null) {
        trigger.dataset.downloading = 'true';
        trigger.setAttribute('aria-busy', 'true');
        if (isButtonElement(trigger)) trigger.disabled = true;
      }
      setStatus(statusEl, '');
      try {
        const blob = await fetchBlob();
        const safeName = sanitizeDownloadFilename(filename, fallbackFilename ?? 'dokument');
        triggerBlobDownload(blob, safeName, revokeDelayMs);
      } catch (error: unknown) {
        setStatus(statusEl, error instanceof ApiError ? error.message : fallbackError);
      } finally {
        if (trigger !== null) {
          delete trigger.dataset.downloading;
          trigger.removeAttribute('aria-busy');
          if (isButtonElement(trigger)) trigger.disabled = false;
        }
      }
    },

    revokeAll() {
      // `triggerBlobDownload()` attaches a `{ once: true }` `pagehide` handler
      // for every object URL it creates, so explicit teardown is automatic.
    },
  };
}
