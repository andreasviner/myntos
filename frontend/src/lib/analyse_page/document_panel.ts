/** What KI read on a document, beside the document itself, to put right by hand. */

import {
  confirmAnalysisDocument,
  getAnalysisDocument,
  requestBlob,
  type AnalysisDocument,
  type AnalysisDocumentLine,
} from '../api';
import { decimalFrom, sumOf } from '../analyse_figures';
import { createPdfUrlRegistry } from '../chatpdf';
import { createAttachmentPreview } from '../docpreview';
import { clearStatus, setStatus, show, triggerBlobDownload } from '../dom';
import { kroner } from '../format';
import { t } from '../i18n';
import { createLoaderElement } from '../mascot';
import { errorText, h, pressable, whileBusy, type PageContext } from './build';
import { boxesOf, lineFrom, NEW_LINE, type Box } from './document_lines';

const MAX_DOWNLOAD_FILENAME_LEN = 180;

function sanitizeDownloadFilename(raw: string, fallback: string): string {
  const cleaned = raw
    .replace(/[\u0000-\u001f\u007f]/g, '')
    .replace(/[/\\]/g, '_')
    .replace(/["<>|:*?]/g, '')
    .replace(/^\.+/, '')
    .trim();
  return cleaned !== '' ? cleaned.slice(0, MAX_DOWNLOAD_FILENAME_LEN) : fallback;
}

function isAbortError(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (typeof DOMException !== 'undefined' && error instanceof DOMException && error.name === 'AbortError') {
    return true;
  }
  return error instanceof Error && error.name === 'AbortError';
}

const TYPES: Readonly<Record<string, string>> = {
  pdf: 'application/pdf',
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  webp: 'image/webp',
  gif: 'image/gif',
  heic: 'image/heic',
  heif: 'image/heif',
};

export interface PanelHandlers {
  onSaved(): void;
  onClose(): void;
}

export interface DocumentPanelHandle {
  element: HTMLElement;
  destroy(): void;
}

/** The panel, filled in when the reading has been fetched. Call `destroy()` when removing it. */
export function documentPanel(ctx: PageContext, documentId: number, handlers: PanelHandlers): DocumentPanelHandle {
  const panelUrls = createPdfUrlRegistry();
  let disposed = false;

  const destroy = (): void => {
    disposed = true;
    panelUrls.revokeAll();
  };

  const wrappedHandlers: PanelHandlers = {
    onSaved: () => {
      destroy();
      handlers.onSaved();
    },
    onClose: () => {
      destroy();
      handlers.onClose();
    },
  };

  const panel = h(
    'div',
    { class: 'an-document', attrs: { 'aria-busy': 'true' } },
    createLoaderElement({ variant: 'inline', size: 32, shadow: false, label: t('Henter dokumentet …', 'Getting the document …') }),
  );
  void getAnalysisDocument(ctx.companyId, documentId)
    .then((read) => {
      if (disposed || !panel.isConnected) return;
      panel.replaceChildren(preview(ctx.companyId, read, panelUrls), form(ctx, read, wrappedHandlers));
      const first = panel.querySelector<HTMLInputElement>('form input');
      first?.focus();
      // A long text is read from its beginning, not from where typing would go on.
      first?.setSelectionRange(0, 0);
    })
    .catch((error: unknown) => {
      if (disposed || !panel.isConnected) return;
      panel.replaceChildren(
        h('p', { class: 'card-hint' }, errorText(error, t('Vi fikk ikke hentet dokumentet. Prøv igjen.', 'We could not get the document. Try again.'))),
        pressable(t('Lukk', 'Close'), 'btn btn-ghost btn-small', wrappedHandlers.onClose),
      );
    })
    .finally(() => panel.removeAttribute('aria-busy'));
  return { element: panel, destroy };
}

function preview(
  companyId: number,
  read: AnalysisDocument,
  panelUrls: ReturnType<typeof createPdfUrlRegistry>,
): HTMLElement {
  const extension = /\.([a-z0-9]+)$/i.exec(read.filnavn)?.[1]?.toLowerCase() ?? '';
  const shown = createAttachmentPreview({
    companyId,
    attachment: {
      id: read.vedlegg_id,
      filename: read.filnavn,
      content_type: TYPES[extension] ?? 'application/octet-stream',
      byte_size: 0,
      sha256: '',
    },
    autoOpen: true,
    compact: true,
    urlRegistry: panelUrls,
  });
  const downloadButton = pressable(t('Last ned', 'Download'), 'btn btn-ghost btn-small', (button) => {
    if (button.disabled || button.dataset.downloading === 'true') return;
    if (
      !Number.isSafeInteger(companyId) ||
      companyId < 1 ||
      !Number.isSafeInteger(read.vedlegg_id) ||
      read.vedlegg_id < 1
    ) {
      shown.errorNote.textContent = t('Ugyldig vedleggsadresse.', 'Invalid attachment address.');
      show(shown.errorNote, true);
      return;
    }
    const signal = panelUrls.signal?.();
    button.dataset.downloading = 'true';
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    shown.errorNote.textContent = '';
    show(shown.errorNote, false);
    void requestBlob(`/api/v1/companies/${companyId}/dokument/${read.vedlegg_id}`, {
      cache: 'no-store',
      ...(signal ? { signal } : {}),
    })
      .then((blob) => {
        if (signal?.aborted) return;
        const safeName = sanitizeDownloadFilename(read.filnavn, `vedlegg-${read.vedlegg_id}`);
        triggerBlobDownload(blob, safeName, 4000);
      })
      .catch((error: unknown) => {
        if (isAbortError(error, signal)) return;
        shown.errorNote.textContent = errorText(
          error,
          t('Vi fikk ikke lastet ned vedlegget.', 'Could not download the attachment.'),
        );
        show(shown.errorNote, true);
      })
      .finally(() => {
        delete button.dataset.downloading;
        button.disabled = false;
        button.removeAttribute('aria-busy');
      });
  });

  return h(
    'div',
    { class: 'an-document-file' },
    h('p', { class: 'an-document-name', own: true }, read.filnavn),
    shown.pane,
    h('div', { class: 'an-choices' }, shown.openTabButton, downloadButton),
    shown.errorNote,
  );
}

interface Row {
  node: HTMLElement;
  stored: AnalysisDocumentLine;
  boxes: Record<Box, HTMLInputElement>;
}

function form(ctx: PageContext, read: AnalysisDocument, handlers: PanelHandlers): HTMLElement {
  const rows: Row[] = [];
  const list = h('div', { class: 'an-document-lines' });
  const sum = h('p', { class: 'an-document-sum', attrs: { 'aria-live': 'polite' } });
  const status = h('p', { class: 'status', attrs: { hidden: '' } });

  const drawSum = (): void => {
    const amounts = rows.map((row) => decimalFrom(row.boxes.belop.value, 2)).filter((amount): amount is string => amount !== null);
    sum.replaceChildren(t('Sum av linjene: ', 'Sum of the lines: '), h('strong', { own: true }, kroner(sumOf(amounts))));
  };

  const input = (label: string, value: string, numeric = false): [HTMLLabelElement, HTMLInputElement] => {
    const node = h('input', { attrs: { type: 'text', autocomplete: 'off', ...(numeric ? { inputmode: 'decimal' } : {}) } });
    node.value = value;
    return [h('label', {}, h('span', {}, label), node), node];
  };

  const add = (stored: AnalysisDocumentLine): Row => {
    const shown = boxesOf(stored);
    const [textField, tekst] = input(t('Hva', 'What'), shown.tekst);
    const [quantityField, antall] = input(t('Antall', 'Quantity'), shown.antall, true);
    const [unitField, enhet] = input(t('Enhet', 'Unit'), shown.enhet);
    const [amountField, belop] = input(t('Beløp', 'Amount'), shown.belop, true);
    const remove = pressable(t('Fjern', 'Remove'), 'btn-danger-link', () => {
      rows.splice(rows.indexOf(row), 1);
      row.node.remove();
      drawSum();
    });
    const row: Row = {
      node: h('div', { class: 'an-document-line' }, textField, quantityField, unitField, amountField, remove),
      stored,
      boxes: { tekst, antall, enhet, belop },
    };
    belop.addEventListener('input', drawSum);
    rows.push(row);
    list.append(row.node);
    return row;
  };

  /** The lines as typed, or the first box that has to be filled in. */
  const typed = (): AnalysisDocumentLine[] | HTMLInputElement => {
    const lines: AnalysisDocumentLine[] = [];
    for (const { stored, boxes } of rows) {
      const line = lineFrom(stored, {
        tekst: boxes.tekst.value,
        antall: boxes.antall.value,
        enhet: boxes.enhet.value,
        belop: boxes.belop.value,
      });
      if (typeof line === 'string') return boxes[line];
      lines.push(line);
    }
    return lines;
  };

  for (const line of read.linjer) add(line);
  if (read.linjer.length === 0) add(NEW_LINE);
  drawSum();

  const node = h(
    'form',
    { class: 'an-document-form' },
    h('h4', {}, t('Dette leste KI. Rett det som er feil.', 'This is what AI read. Correct what is wrong.')),
    read.grunner.length === 0 ? null : h('ul', { class: 'card-hint an-reasons', own: true }, ...read.grunner.map((reason) => h('li', {}, reason))),
    read.merknader === null || read.merknader === ''
      ? null
      : h('p', { class: 'card-hint' }, t('Skrevet for hånd eller stemplet: ', 'Written by hand or stamped: '), h('span', { own: true }, read.merknader)),
    list,
    pressable(t('Legg til linje', 'Add line'), 'btn-link an-quiet', () => {
      add(NEW_LINE).boxes.tekst.focus();
    }),
    sum,
    status,
    h(
      'div',
      { class: 'an-choices' },
      h('button', { class: 'btn btn-primary btn-small', attrs: { type: 'submit' } }, t('Lagre', 'Save')),
      pressable(t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small', handlers.onClose),
    ),
    h('p', { class: 'card-hint' }, t('Bilaget og regnskapet endres ikke. Dette er bare det analysen leter i.', 'The voucher and the books are not changed. This is only what the analysis searches.')),
  );
  node.addEventListener('submit', (event) => {
    event.preventDefault();
    clearStatus(status);
    const lines = typed();
    if (!Array.isArray(lines)) {
      setStatus(status, t('Hver linje trenger en tekst og et beløp.', 'Every line needs a text and an amount.'));
      lines.focus();
      return;
    }
    void whileBusy(
      node,
      async () => {
        await confirmAnalysisDocument(ctx.companyId, read.id, lines);
        handlers.onSaved();
      },
      (error) => setStatus(status, errorText(error, t('Vi fikk ikke lagret rettelsen. Prøv igjen.', 'We could not save the correction. Try again.'))),
    );
  });
  return node;
}
