import {
  ApiError,
  COMPOSITE_TYPE,
  INVOICE_PAYMENT_TYPE,
  checkDuplicateDocuments,
  fetchThumbnail,
  removeDocument,
  reverseCashFlow,
  uploadDocument,
  type AttachmentInfo,
  type CashFlowEntry,
  type CashFlowPart,
  type RemovedAttachmentInfo,
} from '../api';
import { refreshAfterWrite } from '../async_guards';
import { authorOf } from '../authors';
import {
  buildRemovedAttachmentsDetails,
  createRemoveAttachmentButton,
  downloadAttachmentErrorText,
  downloadVoucherDocument,
  removeAttachmentErrorText,
} from '../bilag-attachments';
import {
  groupDuplicateFiles,
  sha256Hex,
} from '../bilag-duplicates';
import { voucherDuplicateRowConfirmMessage as duplicateRowConfirmMessage } from '../voucher-ref';
import {
  foldNote,
  isBulkVatEditable,
  vouchersIn,
  type RegisterRow,
} from '../corrections';
import { createAttachmentPreview } from '../docpreview';
import { setStatus } from '../dom';
import { fileSize, isoDate, kroner } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';
import {
  ATTACHMENT_ACCEPT,
  cell,
  kindOf,
  paymentMethodLabel,
  type KontantstromContext,
} from './state';

/** Kolonner i tabellen, som en detaljlinje må spenne over. */
const COLUMNS = 6;

/** Én føring: selve linjen, detaljlinjen under, og en måte å lukke begge på. */
export interface RenderedEntry {
  /** Selve tabellraden til føringen. */
  row: HTMLTableRowElement;
  /** Linjen og detaljlinjen, i den rekkefølgen de skal settes inn. */
  rows: HTMLTableRowElement[];
  /** Datocellen, som en rettet føring bytter ut med en knapp. */
  when: HTMLTableCellElement;
  /** Beskrivelsescellen, som en rettet føring henger en merknad på. */
  what: HTMLTableCellElement;
  /** Vis eller skjul linjen som medlem av en sammenslått retting. */
  setVisible(visible: boolean): void;
  /** Åpne eller lukke detaljlinjen under føringen. */
  setDetail(open: boolean): void;
}

export interface RegisterRowRenderer {
  renderEntry(
    entry: CashFlowEntry,
    inGroup: boolean,
    bilag?: AttachmentInfo[],
    freshId?: number,
  ): RenderedEntry;
  renderFolded(row: RegisterRow, freshId?: number): HTMLTableRowElement[];
  resetObservers(): void;
}

export function createRegisterRowRenderer(
  ctx: KontantstromContext,
  syncBulkVatControls: () => void,
): RegisterRowRenderer {
  window.addEventListener('pagehide', () => {
    ctx.previewUrls.revokeAll();
  });

  /** En etikett og en verdi i detaljlinjen. */
  function pair(term: string, value: string): HTMLDivElement {
    const wrap = document.createElement('div');
    const dt = document.createElement('dt');
    dt.textContent = term;
    const dd = document.createElement('dd');
    dd.textContent = value;
    wrap.append(dt, dd);
    return wrap;
  }

  /**
   * Henter miniatyren når plassen til den faktisk kommer på skjermen.
   *
   * Ikke ved tegning: registeret lister hundre føringer, og en miniatyr som
   * ikke er laget ennå koster serveren et bilde å dekode. Miniatyrene står i
   * detaljlinjene, som er skjult til noen åpner dem, og ber derfor ikke om
   * noe før det.
   */
  const thumbnailWatcher =
    'IntersectionObserver' in window
      ? new IntersectionObserver((seen) => {
          for (const item of seen) {
            if (!item.isIntersecting) continue;
            thumbnailWatcher?.unobserve(item.target);
            const target = item.target as HTMLElement;
            void showThumbnail(target, Number(target.dataset.attachment));
          }
        })
      : null;

  function watchForThumbnail(slot: HTMLElement, attachmentId: number): void {
    slot.dataset.attachment = String(attachmentId);
    if (thumbnailWatcher === null) {
      void showThumbnail(slot, attachmentId);
      return;
    }
    thumbnailWatcher.observe(slot);
  }

  async function showThumbnail(slot: HTMLElement, attachmentId: number): Promise<void> {
    const picture = await fetchThumbnail(ctx.company.id, attachmentId).catch(() => null);
    // The register may have re-rendered while the thumbnail was in flight:
    // creating an object URL for a detached <img> leaks memory because detached
    // images may never fire `load`/`error`.
    if (picture === null || !slot.isConnected) return;
    const image = document.createElement('img');
    // Tom alt-tekst: lenken har allerede filnavnet som tittel og merket som
    // tekst, og en skjermleser trenger ikke høre det to ganger.
    image.alt = '';
    image.decoding = 'async';
    const url = ctx.previewUrls.track(URL.createObjectURL(picture));
    image.addEventListener('load', () => URL.revokeObjectURL(url), { once: true });
    image.addEventListener('error', () => URL.revokeObjectURL(url), { once: true });
    image.src = url;
    slot.append(image);
  }

  /**
   * Linjene i et sammensatt bilag, i den rekkefølgen de ble ført: hva, hvilken
   * konto og mva-kode, og beløpet med fortegn for hvilken vei det gikk. Et
   * melkeoppgjør leses her som det står på papiret, ikke som én sum.
   */
  function partList(parts: CashFlowPart[]): HTMLDivElement {
    const wrap = document.createElement('div');
    wrap.className = 'detail-lines';
    const dt = document.createElement('dt');
    dt.textContent = 'Linjer';
    const dd = document.createElement('dd');
    const lines = document.createElement('ul');
    lines.className = 'detail-line-list';
    for (const part of parts) {
      const item = document.createElement('li');
      const what = document.createElement('span');
      what.textContent = part.type_label ?? part.description;
      const where = document.createElement('span');
      where.className = 'muted';
      where.textContent =
        `${part.account_number} ${part.account_description}` +
        (part.tax_code !== null ? `, mva-kode ${part.tax_code}` : '');
      const amount = document.createElement('span');
      amount.className = part.direction === 'inn' ? 'amount-in' : 'amount-out';
      amount.textContent = `${part.direction === 'inn' ? '+' : '−'} ${kroner(part.gross_amount)}`;
      item.append(what, where, amount);
      lines.append(item);
    }
    dd.append(lines);
    wrap.append(dt, dd);
    return wrap;
  }

  /**
   * Filene bilaget består av, én lenke per fil, med miniatyr der det finnes en.
   *
   * Her og ikke på raden. Ti skjermbilder av en AliExpress-ordre sto som ti
   * miniatyrer i registeret, og den ene føringen ble høyere enn skjermen: en
   * fil er noe man slår opp om én føring, akkurat som mva-koden, ikke noe man
   * skummer nedover. Miniatyrene hentes først når detaljlinjen åpnes.
   */
  function fileList(bilag: AttachmentInfo[]): HTMLDivElement {
    const wrap = document.createElement('div');
    wrap.className = 'detail-files';
    const dt = document.createElement('dt');
    dt.textContent = bilag.length === 1 ? 'Bilagsfil' : `Bilagsfiler (${bilag.length})`;
    const dd = document.createElement('dd');
    const files = document.createElement('ul');
    files.className = 'bilag-files';
    const previewPanes: HTMLElement[] = [];
    const onDownloadError = (error: unknown): void => {
      setStatus(ctx.pageStatus, downloadAttachmentErrorText(error));
    };
    for (const attachment of bilag) {
      const fileBtn = document.createElement('button');
      fileBtn.type = 'button';
      fileBtn.className = 'bilag-file bilag-file-btn';
      fileBtn.title = t(`Last ned ${attachment.filename}`, `Download ${attachment.filename}`);
      fileBtn.addEventListener('click', () => {
        void downloadVoucherDocument({
          companyId: ctx.company.id,
          attachmentId: attachment.id,
          filename: attachment.filename,
          trigger: fileBtn,
          onError: onDownloadError,
        });
      });
      // Plassen står der også for en PDF, som ikke får miniatyr, så merkene
      // står under hverandre og ikke hopper etter hvilken fil som er et bilde.
      const thumb = document.createElement('span');
      thumb.className = 'bilag-thumb';
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = `${kindOf(attachment.content_type)} ${fileSize(attachment.byte_size)}`;
      const name = document.createElement('span');
      name.className = 'bilag-name';
      name.textContent = attachment.filename;
      name.dataset.noTranslate = '';
      fileBtn.append(thumb, badge, name);
      if (attachment.content_type.startsWith('image/')) watchForThumbnail(thumb, attachment.id);

      const preview = createAttachmentPreview({
        companyId: ctx.company.id,
        attachment,
        urlRegistry: ctx.previewUrls,
        compact: true,
      });
      const actions = document.createElement('div');
      actions.className = 'bilag-file-actions';
      if (preview.toggleButton !== null) actions.append(preview.toggleButton);
      if (preview.openTabButton !== null) actions.append(preview.openTabButton);
      actions.append(preview.downloadLink);
      if (ctx.mayWrite) {
        actions.append(
          createRemoveAttachmentButton({
            filename: attachment.filename,
            variant: 'ghost',
            onRemove: async () => {
              if (!canInCompany(ctx.company, 'ledger:write')) return;
              await removeDocument(ctx.company.id, attachment.id);
              await refreshAfterWrite(
                () => ctx.actions.refresh(),
                ctx.pageStatus,
                t(
                  'Vedlegget er fjernet fra bilaget og lagret i revisjonssporet.',
                  'Attachment removed from the voucher and kept in the audit trail.',
                ),
              );
            },
            onError: (error: unknown) => {
              setStatus(ctx.pageStatus, removeAttachmentErrorText(error));
            },
          }),
        );
      }

      const item = document.createElement('li');
      item.className = 'bilag-file-entry';
      item.append(fileBtn, actions, preview.errorNote);
      files.append(item);
      previewPanes.push(preview.pane);
    }
    dd.append(files, ...previewPanes);
    wrap.append(dt, dd);
    return wrap;
  }

  /**
   * Feltene som mistet kolonnen sin, som en linje under føringen de gjelder.
   *
   * Motpart, type, konto, netto, mva og mva-kode er ting man slår opp om én
   * føring. De var aldri noe man sammenlignet nedover en kolonne, og ni
   * kolonner gjorde registeret uleselig for det ene tilfellet der noen lurte
   * på hvilken mva-kode som ble brukt.
   */
  function detailRow(
    entry: CashFlowEntry,
    bilag: AttachmentInfo[],
    removedBilag: RemovedAttachmentInfo[],
  ): HTMLTableRowElement {
    const row = document.createElement('tr');
    row.className = 'detail-row';
    row.hidden = true;

    const holder = document.createElement('td');
    holder.colSpan = COLUMNS;

    const list = document.createElement('dl');
    list.className = 'detail';
    if (entry.type_code === COMPOSITE_TYPE) {
      list.append(
        pair('Motpart', entry.party_name ?? 'ingen'),
        pair('Type', `Sammensatt bilag, ${entry.parts.length} linjer`),
        pair('Netto', kroner(entry.net_amount)),
        pair('Mva', entry.vat_amount === '0.00' ? 'ingen' : kroner(entry.vat_amount)),
        pair('Betalt via', paymentMethodLabel(entry.payment_account)),
        pair('Ført av', authorOf(entry)),
        partList(entry.parts),
      );
      if (bilag.length > 0) list.append(fileList(bilag));
      holder.append(list);
      if (removedBilag.length > 0) {
        holder.append(
          buildRemovedAttachmentsDetails(ctx.company.id, removedBilag, {
            onDownloadError: (error: unknown) =>
              setStatus(ctx.pageStatus, downloadAttachmentErrorText(error)),
          }),
        );
      }
      row.append(holder);
      return row;
    }
    list.append(
      pair('Motpart', entry.party_name ?? 'ingen'),
      pair('Type', entry.type_label ?? '-'),
      pair('Konto', `${entry.account_number} ${entry.account_description}`),
      pair('Netto', kroner(entry.net_amount)),
      pair('Mva', entry.vat_amount === '0.00' ? 'ingen' : kroner(entry.vat_amount)),
      pair('Mva-kode', entry.tax_code ?? '-'),
      // 1900 er kontantkassen, 2385 kredittkortgjelden og 1920 bankkontoen.
      pair('Betalt via', paymentMethodLabel(entry.payment_account)),
      // Alltid her, også når bare én person fører: den som åpner detaljene har
      // spurt om denne føringen, og da er «hvem førte den» et av svarene.
      // Merket oppe på raden er det som kommer og går.
      pair('Ført av', authorOf(entry)),
    );
    if (bilag.length > 0) list.append(fileList(bilag));

    holder.append(list);
    if (removedBilag.length > 0) {
      holder.append(
        buildRemovedAttachmentsDetails(ctx.company.id, removedBilag, {
          onDownloadError: (error: unknown) =>
            setStatus(ctx.pageStatus, downloadAttachmentErrorText(error)),
        }),
      );
    }
    row.append(holder);
    return row;
  }

  /** A per-row "add the bilag" control, for one that arrives after the entry. */
  function uploadControl(entry: CashFlowEntry): HTMLLabelElement {
    const label = document.createElement('label');
    label.className = 'btn-link';
    const caption = document.createTextNode('Legg ved bilag');
    label.append(caption);
    const input = document.createElement('input');
    input.type = 'file';
    input.multiple = true;
    input.accept = ATTACHMENT_ACCEPT;
    input.className = 'visually-hidden';
    input.addEventListener('change', () => {
      if (input.disabled || !canInCompany(ctx.company, 'ledger:write')) return;
      const files = [...(input.files ?? [])];
      input.value = '';
      if (files.length === 0) return;
      input.disabled = true;
      caption.textContent = t('Laster opp …', 'Uploading …');
      void (async () => {
        const hashes = await Promise.all(files.map((file) => sha256Hex(file)));
        const digests = [...new Set(hashes.filter((hex): hex is string => hex !== null))];
        if (digests.length > 0) {
          const check = await checkDuplicateDocuments(ctx.company.id, digests.slice(0, 50)).catch(
            () => null,
          );
          if (check !== null && check.matches.length > 0) {
            const digestMap = new Map<File, string | null>(
              files.map((file, idx) => [file, hashes[idx] ?? null]),
            );
            const groups = groupDuplicateFiles(files, digestMap, check.matches);
            if (groups.length > 0 && !window.confirm(duplicateRowConfirmMessage(groups))) {
              return;
            }
          }
        }
        // Sequentially, so a rejected file is reported by name rather than as one
        // of several simultaneous failures.
        await files.reduce(
          (chain, file) => chain.then(() => uploadDocument(ctx.company.id, entry.id, file)),
          Promise.resolve() as Promise<unknown>,
        );
        await refreshAfterWrite(
          () => ctx.actions.refresh(),
          ctx.pageStatus,
          files.length === 1
            ? t('Vedlegget er lagt til bilaget.', 'Attachment added to the voucher.')
            : t(
                `${files.length} vedlegg er lagt til bilaget.`,
                `${files.length} attachments added to the voucher.`,
              ),
        );
      })()
        .catch((error: unknown) => {
          setStatus(
            ctx.pageStatus,
            error instanceof ApiError ? error.message : 'Vi fikk ikke lagret dokumentet.',
          );
        })
        .finally(() => {
          input.disabled = false;
          caption.textContent = t('Legg ved bilag', 'Attach document');
        });
    });
    label.append(input);
    return label;
  }

  async function undo(entry: CashFlowEntry, trigger?: HTMLButtonElement): Promise<void> {
    if (trigger?.disabled || !canInCompany(ctx.company, 'ledger:write')) return;
    const confirmed = window.confirm(
      t(
        `Betalingen på bilag ${entry.voucher_no} skjedde ikke, og skal ut av regnskapet?\n\n` +
          'Den opprinnelige føringen blir stående og en motsatt føring legges ved siden av, ' +
          'slik bokføringsloven krever. Skal betalingen bli stående, men med andre opplysninger, ' +
          'bruk «Rediger» i stedet.',
        `Did the payment on voucher ${entry.voucher_no} not happen and should be removed from the books?\n\n` +
          'The original entry remains in the ledger and an offsetting reversal is posted alongside it, ' +
          'as required by the Norwegian Bookkeeping Act. If the payment did take place with different details, ' +
          'use "Edit" instead.',
      ),
    );
    if (!confirmed) return;
    if (trigger) trigger.disabled = true;
    try {
      await reverseCashFlow(ctx.company.id, entry.id);
      await refreshAfterWrite(
        () => ctx.actions.refresh(),
        ctx.pageStatus,
        `Bilag ${entry.voucher_no} er motpostert.`,
      );
    } catch (error: unknown) {
      setStatus(
        ctx.pageStatus,
        error instanceof ApiError ? error.message : 'Motposteringen feilet.',
      );
    } finally {
      if (trigger) trigger.disabled = false;
    }
  }

  /**
   * @param inGroup  Skjult under en sammenslått rad framfor å stå for seg selv.
   * @param bilag    Bilagene raden skal vise. For en sammenslått rad er det
   *                 gruppens, ikke bare den synlige føringens: arkivet er
   *                 append-only, så en retting kan ikke flytte PDF-en over på
   *                 den nye føringen, og den dokumenterer kjøpet uansett.
   */
  function renderEntry(
    entry: CashFlowEntry,
    inGroup: boolean,
    bilag: AttachmentInfo[] = entry.attachments,
    freshId?: number,
    removedBilag: RemovedAttachmentInfo[] = entry.removed_attachments ?? [],
  ): RenderedEntry {
    const row = document.createElement('tr');
    const isReversed = entry.reversed_by_id !== null;
    row.id = `bilag-${entry.id}`;
    row.dataset.reversed = String(isReversed);
    row.dataset.entryId = String(entry.id);
    if (freshId !== undefined && entry.id === freshId) {
      row.dataset.fresh = 'true';
    }
    if (inGroup) {
      row.dataset.member = 'true';
      row.hidden = true;
    }

    const detail = detailRow(entry, bilag, removedBilag);

    const actions = document.createElement('td');
    actions.className = 'row-actions';

    const info = document.createElement('button');
    info.type = 'button';
    info.className = 'btn-link';
    info.textContent = 'Vis info';
    info.setAttribute('aria-expanded', 'false');
    // Knappene som åpner detaljlinjen: «Vis info», og merket for flere filer.
    const openers: HTMLButtonElement[] = [info];
    const setDetail = (open: boolean): void => {
      detail.hidden = !open;
      info.textContent = open ? 'Skjul info' : 'Vis info';
      for (const opener of openers) opener.setAttribute('aria-expanded', String(open));
    };
    info.addEventListener('click', () => {
      setDetail(detail.hidden);
    });
    actions.append(info);

    // Ett merke per føring, aldri ett per fil: hvor mange filer bilaget har,
    // sier ingenting om hvor viktig føringen er, og skal ikke bestemme hvor
    // mye plass den tar. Selve filene står i detaljlinjen.
    const documents = document.createElement('td');
    const [only] = bilag;
    if (bilag.length === 1 && only !== undefined) {
      // Én fil er filen: merket laster den ned gjennom selskapets tenant-sjekk.
      const downloadBtn = document.createElement('button');
      downloadBtn.type = 'button';
      downloadBtn.className = 'badge';
      // What the file is, not what most files are. Nine screenshots of an
      // AliExpress order were all labelled "PDF", which is the register
      // describing the bilag wrongly in the one column that describes it.
      downloadBtn.textContent = `${kindOf(only.content_type)} ${fileSize(only.byte_size)}`;
      downloadBtn.title = t(`Last ned ${only.filename}`, `Download ${only.filename}`);
      downloadBtn.addEventListener('click', () => {
        void downloadVoucherDocument({
          companyId: ctx.company.id,
          attachmentId: only.id,
          filename: only.filename,
          trigger: downloadBtn,
          onError: (error: unknown) =>
            setStatus(ctx.pageStatus, downloadAttachmentErrorText(error)),
        });
      });
      documents.append(downloadBtn);
    } else if (bilag.length > 1) {
      const files = document.createElement('button');
      files.type = 'button';
      files.className = 'badge';
      files.textContent = `${bilag.length} FILER`;
      files.title = `Vis de ${bilag.length} filene`;
      files.setAttribute('aria-expanded', 'false');
      files.addEventListener('click', () => {
        setDetail(detail.hidden);
      });
      openers.push(files);
      documents.append(files);
    } else if (ctx.mayWrite && !isReversed) {
      documents.append(uploadControl(entry));
    }

    if (ctx.mayWrite && !isReversed && !entry.is_reversal) {
      // "Rediger" first, because it is what someone who spotted a mistake is
      // looking for. "Reverser" alone answered a question nobody asks: a
      // wrong mva-kode is not a payment that should be undone, it is a
      // payment that should be recorded correctly.
      const fix = document.createElement('button');
      fix.type = 'button';
      fix.className = 'btn-link';
      fix.textContent = 'Rediger';
      fix.addEventListener('click', () => {
        ctx.actions.beginEdit(entry);
      });

      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn-link';
      button.textContent = 'Reverser';
      button.addEventListener('click', () => {
        void undo(entry, button);
      });
      // En innbetaling på en faktura rettes ikke her: skjemaet vet ikke hvilken
      // faktura den betaler, og serveren avviser rettingen. Reverser den, og
      // registrer den riktige på fakturaen eller fra banklinjen.
      if (entry.type_code === INVOICE_PAYMENT_TYPE) actions.append(button);
      else actions.append(fix, button);
    }

    const when = cell(isoDate(entry.occurred_on));
    if (ctx.bulkVatMode && !inGroup && ctx.mayWrite && isBulkVatEditable(entry)) {
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.className = 'bulk-vat-check';
      check.checked = ctx.bulkVatSelected.has(entry.id);
      check.setAttribute('aria-label', `Velg bilag ${entry.voucher_no} for mva-endring`);
      check.addEventListener('change', () => {
        if (check.checked) ctx.bulkVatSelected.add(entry.id);
        else ctx.bulkVatSelected.delete(entry.id);
        syncBulkVatControls();
      });
      when.prepend(check);
    }
    const what = cell(entry.description);
    if (ctx.marksAuthor) {
      // Under beskrivelsen, ikke i en egen kolonne: kolonnen ville stått tom på
      // en bok med én fører, og registeret har alt seks kolonner på en telefon.
      // Samme plass som merknaden om en retting, av samme grunn.
      const who = document.createElement('span');
      who.className = 'entry-author';
      who.textContent = `Ført av ${authorOf(entry)}`;
      what.append(who);
    }
    // Datoen og bilagsnummeret brytes ikke. «2026-» over «0004» er et
    // bilagsnummer som ikke kan leses i ett blikk, og det er beskrivelsen, ikke
    // datoen, som skal gi plass når raden blir trang.
    when.classList.add('nowrap');
    row.append(
      when,
      cell(entry.voucher_no, 'nowrap'),
      what,
      cell(
        kroner(entry.gross_amount),
        `num ${entry.direction === 'inn' ? 'amount-in' : 'amount-out'}`,
      ),
      documents,
      actions,
    );

    return {
      row,
      rows: [row, detail],
      when,
      what,
      setVisible: (visible: boolean): void => {
        row.hidden = !visible;
        // En detaljlinje som ble stående åpen da gruppen ble lukket, ville
        // dukke opp igjen alene neste gang gruppen åpnes.
        if (!visible) setDetail(false);
      },
      setDetail,
    };
  }

  /**
   * En sammenslått rad: hendelsen som står, med bilagene den brukte opp under.
   *
   * Den synlige linjen er en ekte føring og ikke et sammendrag: den rettede
   * ved en retting, den motposterte ved en ren reversering. Historikken er ett
   * klikk unna og forsvinner ikke fra regnskapet; den slutter bare å ta plass i
   * registeret på linje med betalinger som faktisk står ved lag.
   */
  function renderFolded(row: RegisterRow, freshId?: number): HTMLTableRowElement[] {
    const live = renderEntry(
      row.lead,
      false,
      vouchersIn(row).flatMap((e) => e.attachments),
      freshId,
      vouchersIn(row).flatMap((e) => e.removed_attachments ?? []),
    );
    const members = row.history.map((older) => renderEntry(older, true));

    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'row-toggle';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.textContent = isoDate(row.lead.occurred_on);
    const existingCheck = live.when.querySelector<HTMLInputElement>('.bulk-vat-check');
    if (existingCheck !== null) {
      live.when.replaceChildren(existingCheck, toggle);
    } else {
      live.when.replaceChildren(toggle);
    }

    const note = foldNote(row);
    if (note !== null) {
      const line = document.createElement('span');
      line.className = 'fold-note';
      line.textContent = note;
      live.what.append(line);
    }

    let open = false;
    const setGroupOpen = (next: boolean): void => {
      open = next;
      toggle.setAttribute('aria-expanded', String(open));
      for (const member of members) member.setVisible(open);
    };
    toggle.addEventListener('click', () => {
      setGroupOpen(!open);
    });
    ctx.entryFocusers.set(row.lead.id, () => {
      live.setDetail(true);
      return live.row;
    });
    row.history.forEach((older, index) => {
      const member = members[index];
      if (member === undefined) return;
      ctx.entryFocusers.set(older.id, () => {
        setGroupOpen(true);
        member.setDetail(true);
        return member.row;
      });
    });

    return [...live.rows, ...members.flatMap((member) => member.rows)];
  }

  return {
    renderEntry,
    renderFolded,
    resetObservers: () => thumbnailWatcher?.disconnect(),
  };
}
