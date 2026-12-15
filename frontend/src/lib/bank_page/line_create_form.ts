import {
  bookIncomingEhfFromBankLine,
  bookIncomingMailFromBankLine,
  createFromBankLine,
  createFromBankLineWithAttachments,
  fetchIncomingEhfPdfBlob,
  fetchIncomingMailBlob,
  incomingEhfPdfUrl,
  incomingMailFileUrl,
  interpretDocument,
  type BankLine,
  type CompanyCatalogue,
} from '../api';
import { setStatus, show } from '../dom';
import { fileSize, isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import { isVatActiveOn } from '../oppgjor';
import { fillTaxSelect, narrowTaxSelect, reverseChargeHint } from '../taxcodes';
import {
  applyKiProposalToLineControls,
  describe,
  findEntryType,
  getCatalogueForDate,
  message,
  node,
  populatePartySelect,
  proposedDescription,
  readDimensionPickers,
  renderDimensionPickers,
  signed,
  type BankPageContext,
} from './state';

export function createActionControls(ctx: BankPageContext, line: BankLine): HTMLElement {
  const wrapper = node('div');
  const actions = node('div', undefined, 'line-actions');

  const open = node(
    'button',
    t('Før som nytt bilag', 'Post as new voucher'),
    'btn btn-ghost btn-small',
  );
  open.type = 'button';

  const multi = node(
    'button',
    t('Fordel på flere fakturaer', 'Allocate across multiple invoices'),
    'btn btn-ghost btn-small',
  );
  multi.type = 'button';
  multi.addEventListener('click', () => {
    void ctx.actions.openMultiMatchDialog(line);
  });

  const composite = node(
    'button',
    t('Del opp i sammensatt bilag', 'Split into compound voucher'),
    'btn btn-ghost btn-small',
  );
  composite.type = 'button';
  composite.addEventListener('click', () => {
    ctx.actions.openCompositeDialog(line);
  });

  const multiVoucher = node(
    'button',
    t('Koble til eksisterende bilag', 'Link to existing voucher'),
    'btn btn-ghost btn-small',
  );
  multiVoucher.type = 'button';
  multiVoucher.addEventListener('click', () => {
    void ctx.actions.openMultiVoucherDialog(line);
  });

  actions.append(open, multi, composite, multiVoucher);

  const form = node('form', undefined, 'create-form');
  form.noValidate = true;
  form.hidden = true;

  let selectedFiles: File[] = [];
  let kiRequestSeq = 0;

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
  const pickFileBtn = node('button', t('Velg kvittering', 'Choose receipt'), 'btn btn-ghost btn-tiny');
  pickFileBtn.type = 'button';
  const formKiBtn = node('button', t('Les med KI', 'Read with AI'), 'btn btn-ghost btn-tiny');
  formKiBtn.type = 'button';
  formKiBtn.hidden = true;
  dzActions.append(fileInput, pickFileBtn, formKiBtn);
  dzRow.append(dzCopy, dzActions);
  const fileChipList = node('ul', undefined, 'line-file-chips');
  fileChipList.hidden = true;
  const formKiNote = node('p', '', 'ki-inline-note');
  formKiNote.hidden = true;
  dropzone.append(dzRow, fileChipList, formKiNote);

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
      'Ingen fra Mottatt (nytt bilag eller egne filer)',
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
    node('span', t('Eller koble til bilag i Mottatt', 'Or link a document from Inbox')),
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

  const typeField = node('label', undefined, 'field');
  const typeSelect = node('select');
  typeSelect.required = true;
  // Bare typer som går samme vei som pengene: en inntektstype på en utbetaling
  // ville ført bilaget baklengs. Backend avviser det uansett.
  for (const entry of ctx.catalogue?.types ?? []) {
    if (entry.direction !== line.direction) continue;
    const option = node('option', translateText(entry.label));
    option.value = entry.code;
    typeSelect.append(option);
  }
  typeField.append(node('span', t('Hva var dette?', 'What was this?')), typeSelect);

  const note = node('span', '', 'field-hint');
  const vatActiveOnLineDate = isVatActiveOn(ctx.company, line.booking_date);
  let activeLineCatalogue: CompanyCatalogue | null = ctx.catalogue;
  let dateCatalogueLoaded = false;

  const taxField = node('label', undefined, 'field');
  const taxSelect = node('select');
  const taxReverseHint = node('span', '', 'field-hint tax-reverse-hint');
  taxReverseHint.hidden = true;
  const vatDateHint = node('span', '', 'field-hint');
  if (
    (ctx.company.vat_registered_from !== null || ctx.company.vat_registered_until !== null) &&
    !vatActiveOnLineDate &&
    (ctx.company.vat_registered || ctx.company.vat_registered_until !== null)
  ) {
    vatDateHint.textContent = t(
      'Selskapet var ikke mva-registrert på denne datoen, så bilaget føres uten mva (kode 0).',
      'The company was not VAT-registered on this date, so the voucher is posted without VAT (code 0).',
    );
    vatDateHint.hidden = false;
  } else {
    vatDateHint.hidden = true;
  }

  const syncLineReverseHint = (): void => {
    const hint = reverseChargeHint(taxSelect.value);
    taxReverseHint.textContent = hint ?? '';
    show(taxReverseHint, hint !== null);
  };

  const populateLineTaxSelect = (cat: CompanyCatalogue | null, keepSelected: boolean): void => {
    const rawCodes = cat?.tax_codes ?? [];
    const codes =
      !vatActiveOnLineDate && (cat?.vat_registered ?? false)
        ? rawCodes.filter((code) => code.code === '0')
        : rawCodes;
    const effectiveCodes = codes.length > 0 ? codes : rawCodes;
    const prevTax = taxSelect.value;
    fillTaxSelect(taxSelect, effectiveCodes);
    const entry =
      cat?.types.find((item) => item.code === typeSelect.value) ??
      findEntryType(ctx, typeSelect.value);
    narrowTaxSelect(taxSelect, entry?.books_as ?? line.direction);
    const hasOption = (val: string): boolean =>
      Array.from(taxSelect.options).some((opt) => opt.value === val);
    if (keepSelected && prevTax !== '' && hasOption(prevTax)) {
      taxSelect.value = prevTax;
    } else {
      const preferred = vatActiveOnLineDate ? (entry?.default_tax_code ?? '0') : '0';
      if (hasOption(preferred)) {
        taxSelect.value = preferred;
      }
    }
    syncLineReverseHint();
    const visibleOpts = Array.from(taxSelect.options).filter((opt) => !opt.hidden).length;
    show(taxField, vatActiveOnLineDate || !vatDateHint.hidden || visibleOpts > 1);
  };

  const updateNote = (): void => {
    const rawNote =
      activeLineCatalogue?.types.find((entry) => entry.code === typeSelect.value)?.note ??
      ctx.catalogue?.types.find((entry) => entry.code === typeSelect.value)?.note ??
      '';
    note.textContent = rawNote ? translateText(rawNote) : '';
  };

  populateLineTaxSelect(activeLineCatalogue, false);
  updateNote();

  typeSelect.addEventListener('change', () => {
    updateNote();
    delete taxSelect.dataset.userPicked;
    populateLineTaxSelect(activeLineCatalogue, false);
  });
  taxSelect.addEventListener('change', () => {
    taxSelect.dataset.userPicked = '1';
    syncLineReverseHint();
  });

  typeField.append(note);
  taxField.append(node('span', t('Mva-kode', 'VAT code')), taxSelect, vatDateHint, taxReverseHint);

  const partyField = node('label', undefined, 'field');
  const partySelect = node('select');
  populatePartySelect(ctx, partySelect, t('Ingen motpart', 'No party'));
  partyField.append(node('span', t('Motpart (valgfritt)', 'Party (optional)')), partySelect);
  show(partyField, ctx.parties.length > 0);

  const textField = node('label', undefined, 'field create-desc-field');
  const text = node('input');
  text.type = 'text';
  text.maxLength = 255;
  text.value = proposedDescription(line);
  textField.append(node('span', t('Beskrivelse', 'Description')), text);

  const fieldsGrid = node('div', undefined, 'create-grid');
  fieldsGrid.append(typeField, taxField, partyField, textField);

  const dimWrap = node('div', undefined, 'dim-pickers');
  renderDimensionPickers(ctx, dimWrap, []);

  const fixed = node(
    'p',
    t(
      `Beløp, dato og retning kommer fra banken: ${signed(line)}, ${isoDate(line.booking_date)}.`,
      `Amount, date, and direction come from the bank: ${signed(line)}, ${isoDate(line.booking_date)}.`,
    ),
    'field-hint',
  );
  const submitRow = node('div', undefined, 'create-submit-row');
  const submit = node(
    'button',
    t('Før og avstem', 'Post and reconcile'),
    'btn btn-primary btn-small',
  );
  submit.type = 'submit';
  submitRow.append(submit);

  const status = node('p', undefined, 'status');
  status.hidden = true;

  const syncKiButtonVisibility = (): void => {
    const hasAttachmentSource = selectedFiles.length > 0 || mottakSelect.value !== '';
    show(formKiBtn, ctx.company.ki_enabled && hasAttachmentSource);
  };

  const runFormKiRead = async (): Promise<void> => {
    if (!ctx.company.ki_enabled) return;
    const seq = ++kiRequestSeq;
    let filesToRead: File[] = [];
    let hintText = describe(line);

    if (selectedFiles.length > 0) {
      filesToRead = [...selectedFiles];
    } else if (mottakSelect.value.startsWith('ehf:')) {
      const ehfId = Number(mottakSelect.value.slice(4));
      const ehf = compatibleEhfs.find((item) => item.id === ehfId);
      const blob = await fetchIncomingEhfPdfBlob(ctx.company.id, ehfId);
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
    } else if (mottakSelect.value.startsWith('mail:')) {
      const mailId = Number(mottakSelect.value.slice(5));
      const mail = ctx.openIncomingMails.find((item) => item.id === mailId);
      const blob = await fetchIncomingMailBlob(ctx.company.id, mailId);
      if (blob === null) {
        throw new Error(t('Fikk ikke hentet vedlegget.', 'Could not fetch the attachment.'));
      }
      filesToRead = [
        new File([blob], mail?.filename ?? `bilag-${mailId}.pdf`, {
          type: mail?.content_type ?? 'application/pdf',
        }),
      ];
      if (mail?.subject) hintText = mail.subject;
    } else {
      return;
    }

    formKiBtn.disabled = true;
    formKiBtn.textContent = t('Leser …', 'Reading …');
    status.hidden = true;
    formKiNote.textContent = t(
      'Leser vedlegget med KI (Løynd) …',
      'Reading the attachment with AI (Løynd) …',
    );
    show(formKiNote, true);
    try {
      const proposal = await interpretDocument(
        ctx.company.id,
        filesToRead,
        hintText,
        line.direction,
        'free',
        true,
      );
      if (seq !== kiRequestSeq) return;
      applyKiProposalToLineControls(
        ctx,
        proposal,
        line,
        typeSelect,
        taxSelect,
        text,
        partySelect,
        (keepTax) => populateLineTaxSelect(activeLineCatalogue, keepTax),
        syncLineReverseHint,
        updateNote,
      );
      formKiNote.textContent =
        proposal.warnings.length > 0
          ? proposal.warnings.join(' ')
          : t(
              'Forslaget er fylt ut med KI. Kontroller kategori og mva-kode før du bokfører.',
              'Filled with AI. Check the category and VAT code before booking.',
            );
    } catch (error: unknown) {
      if (seq !== kiRequestSeq) return;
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
        selectedFiles = selectedFiles.filter((_, i) => i !== idx);
        renderFileChips();
        syncKiButtonVisibility();
        if (selectedFiles.length === 0) show(formKiNote, false);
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
    if (ctx.company.ki_enabled) {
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
    void runFormKiRead();
  });

  mottakSelect.addEventListener('change', () => {
    const picked = mottakSelect.value;
    show(mottakPreviewBtn, picked !== '');
    show(formKiNote, false);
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
          ehf.suggested_tax_code &&
          Array.from(taxSelect.options).some((opt) => opt.value === ehf.suggested_tax_code)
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
        mail?.subject || mail?.filename || t('Vedlegg fra Mottatt', 'Attachment from Inbox'),
        mail?.filename || `bilag-${mailId}.pdf`,
      );
    }
  });

  form.append(dropzone, mottakRow, fieldsGrid, dimWrap, fixed, submitRow, status);

  open.addEventListener('click', () => {
    form.hidden = !form.hidden;
    if (
      !form.hidden &&
      !dateCatalogueLoaded &&
      ctx.catalogue !== null &&
      vatActiveOnLineDate !== ctx.catalogue.vat_registered
    ) {
      dateCatalogueLoaded = true;
      void getCatalogueForDate(ctx, line.booking_date)
        .then((dateCat) => {
          activeLineCatalogue = dateCat;
          populateLineTaxSelect(dateCat, Boolean(taxSelect.dataset.userPicked));
        })
        .catch(() => {
          dateCatalogueLoaded = false;
        });
    }
  });
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.hidden = true;
    const desc = text.value.trim();
    const dimIds = readDimensionPickers(dimWrap);
    const chosenParty = partySelect.value ? Number(partySelect.value) : null;
    const basePayload = {
      type_code: typeSelect.value,
      description: desc,
      ...(taxSelect.value ? { tax_code: taxSelect.value } : {}),
      ...(chosenParty !== null ? { party_id: chosenParty } : {}),
      ...(dimIds.length > 0 ? { dimension_value_ids: dimIds } : {}),
    };

    const picked = mottakSelect.value;
    submit.textContent =
      selectedFiles.length > 0 && picked === ''
        ? t('Fører og laster opp …', 'Posting and uploading …')
        : t('Fører …', 'Posting …');

    void (async () => {
      let shouldRefreshMottak = false;
      try {
        if (picked.startsWith('ehf:')) {
          const ehfId = Number(picked.slice(4));
          await bookIncomingEhfFromBankLine(ctx.company.id, line.id, ehfId, {
            ...basePayload,
            description: desc || null,
            create_supplier: true,
          });
          shouldRefreshMottak = true;
        } else if (picked.startsWith('mail:')) {
          const mailId = Number(picked.slice(5));
          await bookIncomingMailFromBankLine(ctx.company.id, line.id, mailId, {
            ...basePayload,
            description: desc || null,
          });
          shouldRefreshMottak = true;
        } else if (selectedFiles.length > 0) {
          await createFromBankLineWithAttachments(
            ctx.company.id,
            line.id,
            basePayload,
            selectedFiles,
          );
        } else {
          await createFromBankLine(ctx.company.id, line.id, basePayload);
        }
      } catch (error: unknown) {
        submit.disabled = false;
        submit.textContent = t('Før og avstem', 'Post and reconcile');
        setStatus(
          status,
          message(error, t('Vi fikk ikke ført bilaget.', 'Could not post the voucher.')),
        );
        return;
      }
      if (shouldRefreshMottak) {
        await ctx.actions.refreshOpenMottak().catch(() => undefined);
      }
      await ctx.actions.refreshLines();
    })();
  });

  wrapper.append(actions, form);
  return wrapper;
}
