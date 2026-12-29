import {
  fetchIncomingEhfPdfBlob,
  fetchIncomingMailBlob,
  incomingEhfPdfUrl,
  incomingMailFileUrl,
  interpretDocumentStreaming,
  type BankLine,
} from '../api';
import { setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { fileSize, kroner } from '../format';
import { t } from '../i18n';
import { mountInlineThinking, type LiveThinkingController } from '../kithinking';
import {
  applyKiProposalToLineControls,
  describe,
  message,
  node,
  type BankPageContext,
} from './state';
import { isSubledgerSettlementType } from './subledger_settlement';

export interface LineAttachmentsArgs {
  ctx: BankPageContext;
  line: BankLine;
  vatActiveOnLineDate: boolean;
  typeSelect: HTMLSelectElement;
  taxSelect: HTMLSelectElement;
  text: HTMLInputElement;
  partySelect: HTMLSelectElement;
  status: HTMLElement;
  getEffectiveTypeCode: () => string;
  syncAccountPickerFromCategory: () => void;
  populateLineTaxSelect: (keepSelected: boolean) => void;
  syncLineReverseHint: () => void;
  updateNote: () => void;
  syncPartyField: (repopulateOptions: boolean) => void;
}

export interface LineAttachmentsController {
  dropzone: HTMLDivElement;
  mottakRow: HTMLDivElement;
  getSelectedFiles: () => File[];
  getMottakValue: () => string;
  setMottakValue: (value: string) => void;
}

export function createLineAttachmentsController(
  args: LineAttachmentsArgs,
): LineAttachmentsController {
  const {
    ctx,
    line,
    vatActiveOnLineDate,
    typeSelect,
    taxSelect,
    text,
    partySelect,
    status,
    getEffectiveTypeCode,
    syncAccountPickerFromCategory,
    populateLineTaxSelect,
    syncLineReverseHint,
    updateNote,
    syncPartyField,
  } = args;

  let selectedFiles: File[] = [];
  let kiRequestSeq = 0;
  let activeKiThinking: LiveThinkingController | null = null;

  // --- Compact receipt dropzone (1-10 files) ---
  const dropzone = node('div', undefined, 'line-dropzone');
  const dzRow = node('div', undefined, 'line-dropzone-row');
  const dzCopy = node(
    'span',
    t(
      'Slipp kvittering eller PDF her (valgfritt, maks 10 filer)',
      'Drop receipt or PDF here (optional, max 10 files)',
    ),
    'line-dropzone-copy',
  );
  const dzActions = node('div', undefined, 'line-dropzone-actions');
  const fileInput = node('input');
  fileInput.type = 'file';
  fileInput.accept = '.pdf,.png,.jpg,.jpeg,.webp,.gif,.heic,application/pdf,image/*';
  fileInput.multiple = true;
  fileInput.hidden = true;
  const pickFileBtn = node(
    'button',
    t('Velg kvittering', 'Choose receipt'),
    'btn btn-ghost btn-tiny',
  );
  pickFileBtn.type = 'button';
  const formKiBtn = node('button', t('Les med KI', 'Read with AI'), 'btn btn-ghost btn-tiny');
  formKiBtn.type = 'button';
  formKiBtn.hidden = true;
  dzActions.append(fileInput, pickFileBtn, formKiBtn);
  dzRow.append(dzCopy, dzActions);
  const fileChipList = node('ul', undefined, 'line-file-chips');
  fileChipList.hidden = true;
  const formKiThinkingSlot = node('div', undefined, 'bank-ki-thinking');
  formKiThinkingSlot.hidden = true;
  const formKiNote = node('p', '', 'ki-inline-note');
  formKiNote.hidden = true;
  dropzone.append(dzRow, fileChipList, formKiThinkingSlot, formKiNote);

  // --- Optional picker for any open (ny) EHF or Mottatt receipt ---
  const compatibleEhfs = ctx.openIncomingEhfs.filter(
    (ehf) =>
      (ehf.document_type === 'faktura' && line.direction === 'ut') ||
      (ehf.document_type === 'kreditnota' && line.direction === 'inn'),
  );
  const hasOpenMottak = compatibleEhfs.length > 0 || ctx.openIncomingMails.length > 0;
  const mottakRow = node('div', undefined, 'mottak-pick-row');
  const mottakField = node('label', undefined, 'field mottak-pick-field');
  const mottakSelect = node('select');
  const mottakNone = node(
    'option',
    t(
      'Ingen fra Innboks (nytt bilag eller egne filer)',
      'None from Inbox (new voucher or own files)',
    ),
  );
  mottakNone.value = '';
  mottakSelect.append(mottakNone);
  if (compatibleEhfs.length > 0) {
    const grp = node('optgroup');
    grp.label = t('Mottatt EHF', 'Received EHF');
    for (const ehf of compatibleEhfs) {
      const amt =
        ehf.currency === 'NOK' ? kroner(ehf.gross_amount) : `${ehf.gross_amount} ${ehf.currency}`;
      const opt = node('option', `${ehf.seller_name} · nr. ${ehf.invoice_number} (${amt})`);
      opt.value = `ehf:${ehf.id}`;
      grp.append(opt);
    }
    mottakSelect.append(grp);
  }
  if (ctx.openIncomingMails.length > 0) {
    const grp = node('optgroup');
    grp.label = t('Mottatt e-post og opplastet', 'Received email and uploads');
    for (const mail of ctx.openIncomingMails) {
      const base = mail.subject || mail.filename;
      const labelParts = [
        mail.hint_vendor && !base.toLowerCase().includes(mail.hint_vendor.toLowerCase())
          ? `${mail.hint_vendor} · ${base}`
          : base,
      ];
      if (mail.hint_gross_amount) labelParts.push(`(${kroner(mail.hint_gross_amount)})`);
      const opt = node('option', labelParts.join(' '));
      opt.value = `mail:${mail.id}`;
      grp.append(opt);
    }
    mottakSelect.append(grp);
  }
  mottakField.append(
    node('span', t('Eller koble til bilag i Innboks', 'Or link a document from Inbox')),
    mottakSelect,
  );
  const mottakPreviewBtn = node(
    'button',
    t('Åpne vedlegg', 'Open attachment'),
    'btn btn-ghost btn-tiny',
  );
  mottakPreviewBtn.type = 'button';
  mottakPreviewBtn.hidden = true;
  mottakRow.append(mottakField, mottakPreviewBtn);
  mottakRow.hidden = !hasOpenMottak;

  const syncKiButtonVisibility = (): void => {
    const hasAttachmentSource = selectedFiles.length > 0 || mottakSelect.value !== '';
    show(formKiBtn, isKiAvailable() && ctx.company.ki_enabled && hasAttachmentSource);
  };

  const runFormKiRead = async (): Promise<void> => {
    if (!isKiAvailable() || !ctx.company.ki_enabled) return;
    const hasFiles = selectedFiles.length > 0;
    const pickedMottak = mottakSelect.value;
    if (!hasFiles && !pickedMottak.startsWith('ehf:') && !pickedMottak.startsWith('mail:')) {
      return;
    }

    const companyId = ctx.company.id;
    const seq = ++kiRequestSeq;
    formKiBtn.disabled = true;
    formKiBtn.textContent = t('Leser …', 'Reading …');
    status.hidden = true;
    show(formKiNote, false);
    if (activeKiThinking !== null) {
      activeKiThinking.stop();
      activeKiThinking = null;
    }
    const thinking = mountInlineThinking(formKiThinkingSlot, {
      hasAttachments: true,
      initialLabel: t('Leser vedlegget med KI …', 'Reading the attachment with AI …'),
      signal: ctx.renderAbort.signal,
    });
    activeKiThinking = thinking;

    try {
      let filesToRead: File[] = [];
      let hintText = describe(line);

      if (hasFiles) {
        filesToRead = [...selectedFiles];
      } else if (pickedMottak.startsWith('ehf:')) {
        const ehfId = Number(pickedMottak.slice(4));
        const ehf = compatibleEhfs.find((item) => item.id === ehfId);
        const blob = await fetchIncomingEhfPdfBlob(companyId, ehfId);
        if (seq !== kiRequestSeq || !dropzone.isConnected || ctx.company?.id !== companyId) return;
        if (blob === null) {
          throw new Error(
            t(
              'Fikk ikke hentet PDF-en fra EHF-fakturaen.',
              'Could not fetch the PDF from the EHF invoice.',
            ),
          );
        }
        filesToRead = [
          new File([blob], `ehf-${ehf?.invoice_number || ehfId}.pdf`, { type: 'application/pdf' }),
        ];
        if (ehf) hintText = `${ehf.seller_name} ${ehf.invoice_number}`.trim();
      } else if (pickedMottak.startsWith('mail:')) {
        const mailId = Number(pickedMottak.slice(5));
        const mail = ctx.openIncomingMails.find((item) => item.id === mailId);
        const blob = await fetchIncomingMailBlob(companyId, mailId);
        if (seq !== kiRequestSeq || !dropzone.isConnected || ctx.company?.id !== companyId) return;
        if (blob === null) {
          throw new Error(t('Fikk ikke hentet vedlegget.', 'Could not fetch the attachment.'));
        }
        filesToRead = [
          new File([blob], mail?.filename ?? `bilag-${mailId}.pdf`, {
            type: mail?.content_type ?? 'application/pdf',
          }),
        ];
        if (mail?.subject) hintText = mail.subject;
      }

      const proposal = await interpretDocumentStreaming(
        companyId,
        filesToRead,
        hintText,
        {
          retning: line.direction,
          niva: 'free',
          bekreftetRetning: true,
          onStatus: (st) => {
            if (seq !== kiRequestSeq) return;
            thinking.pushStatus(st);
          },
          onThinking: (piece) => {
            if (seq !== kiRequestSeq) return;
            thinking.appendThinking(piece);
          },
        },
      );
      if (seq !== kiRequestSeq || !dropzone.isConnected || ctx.company?.id !== companyId) return;
      const done = thinking.finish();
      if (!done.hasThinking && done.steps.length === 0) {
        formKiThinkingSlot.replaceChildren();
        show(formKiThinkingSlot, false);
      }
      activeKiThinking = null;
      applyKiProposalToLineControls(
        ctx,
        proposal,
        line,
        typeSelect,
        taxSelect,
        text,
        partySelect,
        populateLineTaxSelect,
        syncLineReverseHint,
        () => {
          if (ctx.directAccountMode) syncAccountPickerFromCategory();
          updateNote();
        },
      );
      syncPartyField(true);
      formKiNote.textContent =
        proposal.warnings.length > 0
          ? proposal.warnings.join(' ')
          : t(
              'Forslaget er fylt ut med KI. Kontroller kategori og mva-kode før du bokfører.',
              'Filled with AI. Check the category and VAT code before booking.',
            );
      show(formKiNote, true);
    } catch (error: unknown) {
      if (seq !== kiRequestSeq || !dropzone.isConnected || ctx.company?.id !== companyId) return;
      thinking.stop();
      formKiThinkingSlot.replaceChildren();
      show(formKiThinkingSlot, false);
      activeKiThinking = null;
      show(formKiNote, false);
      setStatus(
        status,
        message(
          error,
          t('Fikk ikke lest vedlegget med KI.', 'Could not read the attachment with AI.'),
        ),
      );
    } finally {
      if (seq === kiRequestSeq) {
        if (activeKiThinking === thinking) {
          thinking.stop();
          activeKiThinking = null;
        }
        formKiBtn.disabled = false;
        formKiBtn.textContent = t('Les med KI', 'Read with AI');
      }
    }
  };

  const renderFileChips = (): void => {
    fileChipList.replaceChildren();
    show(fileChipList, selectedFiles.length > 0);
    selectedFiles.forEach((file, idx) => {
      const li = node('li', undefined, 'line-file-chip');
      li.append(node('span', `${file.name} (${fileSize(file.size)})`));
      const rm = node('button', '×', 'line-file-remove');
      rm.type = 'button';
      rm.setAttribute('aria-label', t(`Fjern ${file.name}`, `Remove ${file.name}`));
      rm.addEventListener('click', () => {
        kiRequestSeq += 1;
        if (activeKiThinking !== null) {
          activeKiThinking.stop();
          activeKiThinking = null;
        }
        formKiThinkingSlot.replaceChildren();
        show(formKiThinkingSlot, false);
        formKiBtn.disabled = false;
        formKiBtn.textContent = t('Les med KI', 'Read with AI');
        selectedFiles = selectedFiles.filter((_, i) => i !== idx);
        renderFileChips();
        syncKiButtonVisibility();
        show(formKiNote, false);
      });
      li.append(rm);
      fileChipList.append(li);
    });
  };

  const addReceiptFiles = (incoming: FileList | File[]): void => {
    const added = Array.from(incoming);
    if (added.length === 0) return;
    const merged = [...selectedFiles, ...added];
    if (merged.length > 10) {
      setStatus(
        status,
        t(
          'Du kan legge ved høyst 10 filer samtidig.',
          'You can attach at most 10 files at a time.',
        ),
      );
      return;
    }
    status.hidden = true;
    selectedFiles = merged;
    if (mottakSelect.value !== '') {
      mottakSelect.value = '';
      show(mottakPreviewBtn, false);
    }
    renderFileChips();
    syncKiButtonVisibility();
    if (isKiAvailable() && ctx.company.ki_enabled) {
      void runFormKiRead();
    }
  };

  pickFileBtn.addEventListener('click', () => {
    fileInput.click();
  });
  fileInput.addEventListener('change', () => {
    if (fileInput.files && fileInput.files.length > 0) {
      addReceiptFiles(fileInput.files);
      fileInput.value = '';
    }
  });
  let dzDragDepth = 0;
  dropzone.addEventListener('dragenter', (event) => {
    event.preventDefault();
    dzDragDepth += 1;
    dropzone.dataset.dragging = 'true';
  });
  dropzone.addEventListener('dragover', (event) => {
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
  });
  dropzone.addEventListener('dragleave', () => {
    dzDragDepth = Math.max(0, dzDragDepth - 1);
    if (dzDragDepth === 0) delete dropzone.dataset.dragging;
  });
  dropzone.addEventListener('drop', (event) => {
    event.preventDefault();
    dzDragDepth = 0;
    delete dropzone.dataset.dragging;
    const dropped = event.dataTransfer?.files;
    if (dropped && dropped.length > 0) {
      addReceiptFiles(dropped);
    }
  });

  formKiBtn.addEventListener('click', () => {
    if (formKiBtn.disabled) return;
    void runFormKiRead();
  });

  mottakSelect.addEventListener('change', () => {
    kiRequestSeq += 1;
    formKiBtn.disabled = false;
    formKiBtn.textContent = t('Les med KI', 'Read with AI');
    const picked = mottakSelect.value;
    show(mottakPreviewBtn, picked !== '');
    show(formKiNote, false);
    if (activeKiThinking !== null) {
      activeKiThinking.stop();
      activeKiThinking = null;
    }
    formKiThinkingSlot.replaceChildren();
    show(formKiThinkingSlot, false);
    if (picked !== '' && selectedFiles.length > 0) {
      selectedFiles = [];
      renderFileChips();
    }
    if (picked.startsWith('ehf:')) {
      const ehf = compatibleEhfs.find((item) => item.id === Number(picked.slice(4)));
      if (ehf) {
        const label =
          ehf.document_type === 'kreditnota'
            ? t(
                `${ehf.seller_name}, kreditnota ${ehf.invoice_number}`,
                `${ehf.seller_name}, credit note ${ehf.invoice_number}`,
              )
            : t(
                `${ehf.seller_name}, faktura ${ehf.invoice_number}`,
                `${ehf.seller_name}, invoice ${ehf.invoice_number}`,
              );
        text.value = label.slice(0, 255);
        if (
          vatActiveOnLineDate &&
          !isSubledgerSettlementType(getEffectiveTypeCode()) &&
          ehf.suggested_tax_code &&
          Array.from(taxSelect.options).some(
            (opt) => !opt.hidden && opt.value === ehf.suggested_tax_code,
          )
        ) {
          taxSelect.value = ehf.suggested_tax_code;
          taxSelect.dataset.userPicked = '1';
          syncLineReverseHint();
        }
        if (
          ehf.suggested_party_id !== null &&
          Array.from(partySelect.options).some((opt) => opt.value === String(ehf.suggested_party_id))
        ) {
          partySelect.value = String(ehf.suggested_party_id);
          syncPartyField(false);
        }
      }
    } else if (picked.startsWith('mail:')) {
      const mail = ctx.openIncomingMails.find((item) => item.id === Number(picked.slice(5)));
      if (mail) {
        const base = mail.subject || mail.filename;
        const label =
          mail.hint_vendor && !base.toLowerCase().includes(mail.hint_vendor.toLowerCase())
            ? `${mail.hint_vendor}, ${base}`
            : base;
        text.value = label.slice(0, 255);
      }
    }
    syncKiButtonVisibility();
  });

  mottakPreviewBtn.addEventListener('click', () => {
    const picked = mottakSelect.value;
    if (picked.startsWith('ehf:')) {
      const ehfId = Number(picked.slice(4));
      const ehf = compatibleEhfs.find((item) => item.id === ehfId);
      void ctx.actions.openBlobPreview(
        fetchIncomingEhfPdfBlob(ctx.company.id, ehfId),
        incomingEhfPdfUrl(ctx.company.id, ehfId),
        ehf
          ? t(
              `EHF nr. ${ehf.invoice_number} fra ${ehf.seller_name}`,
              `EHF no. ${ehf.invoice_number} from ${ehf.seller_name}`,
            )
          : t('Mottatt EHF', 'Received EHF'),
        `ehf-${ehf?.invoice_number || ehfId}.pdf`,
      );
    } else if (picked.startsWith('mail:')) {
      const mailId = Number(picked.slice(5));
      const mail = ctx.openIncomingMails.find((item) => item.id === mailId);
      void ctx.actions.openBlobPreview(
        fetchIncomingMailBlob(ctx.company.id, mailId),
        incomingMailFileUrl(ctx.company.id, mailId),
        mail?.subject || mail?.filename || t('Vedlegg fra Innboks', 'Attachment from Inbox'),
        mail?.filename || `bilag-${mailId}.pdf`,
      );
    }
  });

  return {
    dropzone,
    mottakRow,
    getSelectedFiles: () => selectedFiles,
    getMottakValue: () => mottakSelect.value,
    setMottakValue: (value: string) => {
      if (Array.from(mottakSelect.options).some((opt) => opt.value === value)) {
        mottakSelect.value = value;
        mottakSelect.dispatchEvent(new Event('change'));
      }
    },
  };
}
