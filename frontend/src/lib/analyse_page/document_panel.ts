/** What KI read on a document, beside the document itself, to put right by hand. */

import { confirmAnalysisDocument, getAnalysisDocument, type AnalysisDocument, type AnalysisDocumentLine } from '../api';
import { decimalFrom, sumOf } from '../analyse_figures';
import { createPdfUrlRegistry } from '../chatpdf';
import { createAttachmentPreview } from '../docpreview';
import { clearStatus, setStatus } from '../dom';
import { kroner } from '../format';
import { t } from '../i18n';
import { createLoaderElement } from '../mascot';
import { errorText, h, pressable, whileBusy, type PageContext } from './build';
import { boxesOf, lineFrom, NEW_LINE, type Box } from './document_lines';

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

const urls = createPdfUrlRegistry();

export interface PanelHandlers {
  onSaved(): void;
  onClose(): void;
}

/** The panel, filled in when the reading has been fetched. */
export function documentPanel(ctx: PageContext, documentId: number, handlers: PanelHandlers): HTMLElement {
  const panel = h(
    'div',
    { class: 'an-document', attrs: { 'aria-busy': 'true' } },
    createLoaderElement({ variant: 'inline', size: 32, shadow: false, label: t('Henter dokumentet …', 'Getting the document …') }),
  );
  void getAnalysisDocument(ctx.companyId, documentId)
    .then((read) => {
      panel.replaceChildren(preview(ctx.companyId, read), form(ctx, read, handlers));
      const first = panel.querySelector<HTMLInputElement>('form input');
      first?.focus();
      // A long text is read from its beginning, not from where typing would go on.
      first?.setSelectionRange(0, 0);
    })
    .catch((error: unknown) => {
      panel.replaceChildren(
        h('p', { class: 'card-hint' }, errorText(error, t('Vi fikk ikke hentet dokumentet. Prøv igjen.', 'We could not get the document. Try again.'))),
        pressable(t('Lukk', 'Close'), 'btn btn-ghost btn-small', handlers.onClose),
      );
    })
    .finally(() => panel.removeAttribute('aria-busy'));
  return panel;
}

function preview(companyId: number, read: AnalysisDocument): HTMLElement {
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
    urlRegistry: urls,
  });
  return h(
    'div',
    { class: 'an-document-file' },
    h('p', { class: 'an-document-name', own: true }, read.filnavn),
    shown.pane,
    h('div', { class: 'an-choices' }, shown.openTabButton, shown.downloadLink),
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
