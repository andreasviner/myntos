import {
  bookIncomingEhfFromBankLine,
  bookIncomingMailFromBankLine,
  fetchIncomingEhfPdfBlob,
  fetchIncomingMailBlob,
  incomingEhfPdfUrl,
  incomingMailFileUrl,
  interpretDocumentStreaming,
  listIncomingEhf,
  listIncomingMail,
  type BankLine,
  type IncomingEhfSuggestion,
  type IncomingMailSuggestion,
} from '../api';
import { showIncomingCount } from '../company';
import { setStatus, show } from '../dom';
import { isoDate, kroner } from '../format';
import { t, translateText } from '../i18n';
import { mountInlineThinking } from '../kithinking';
import { isVatActiveOn } from '../oppgjor';
import {
  NON_DEDUCTIBLE_REVERSE_CHARGE_CODES,
  fillTaxSelect,
  narrowTaxSelect,
  reverseChargeHint,
} from '../taxcodes';
import { createMottakPreviewController } from './mottak_preview';
import {
  applyKiProposalToLineControls,
  describe,
  findEntryType,
  mayWrite,
  message,
  node,
  populateLineDirectionTypes,
  populatePartySelect,
  proposedDescription,
  type BankPageContext,
} from './state';

export interface MottakController {
  refreshOpenMottak(): Promise<void>;
  openBlobPreview(
    blobPromise: Promise<Blob | null>,
    fallbackUrl: string,
    title: string,
    filename: string,
  ): Promise<void>;
  incomingEhfSuggestionList(
    line: BankLine,
    items?: IncomingEhfSuggestion[],
    collapseOverflow?: boolean,
  ): HTMLElement | null;
  incomingMailSuggestionList(
    line: BankLine,
    items?: IncomingMailSuggestion[],
    collapseOverflow?: boolean,
  ): HTMLElement | null;
}

export function createMottakController(ctx: BankPageContext): MottakController {
  async function refreshOpenMottak(): Promise<void> {
    if (!mayWrite(ctx)) {
      ctx.openIncomingEhfs = [];
      ctx.openIncomingMails = [];
      return;
    }
    const [ehfs, mails] = await Promise.all([
      listIncomingEhf(ctx.company.id, { status: 'ny', limit: 200 }).catch(() => []),
      listIncomingMail(ctx.company.id, { status: 'ny', limit: 200 }).catch(() => []),
    ]);
    ctx.openIncomingEhfs = ehfs;
    ctx.openIncomingMails = mails;
    showIncomingCount(ehfs.length + mails.length);
  }

  const { openBlobPreview } = createMottakPreviewController();

  function buildCollapsibleSuggestionList(items: HTMLLIElement[]): HTMLElement {
    const list = node('ul', undefined, 'mottak-suggestions');
    list.append(items[0]);
    if (items.length === 1) return list;

    const rest = items.slice(1);
    const more = node('details', undefined, 'mottak-more');
    const summary = node(
      'summary',
      rest.length === 1
        ? t('Vis 1 annet forslag fra Innboks', 'Show 1 more suggestion from Inbox')
        : t(
            `Vis ${rest.length} flere forslag fra Innboks`,
            `Show ${rest.length} more suggestions from Inbox`,
          ),
      'mottak-more-summary',
    );
    const subList = node('ul', undefined, 'mottak-suggestions');
    subList.append(...rest);
    more.append(summary, subList);
    const li = node('li');
    li.append(more);
    list.append(li);
    return list;
  }

  function incomingEhfSuggestionList(
    line: BankLine,
    items: IncomingEhfSuggestion[] = line.incoming_ehf_suggestions,
    collapseOverflow = true,
  ): HTMLElement | null {
    if (items.length === 0) return null;
    const cards = items.map((suggestion) => incomingEhfSuggestionCard(line, suggestion));
    if (!collapseOverflow) {
      const list = node('ul', undefined, 'mottak-suggestions');
      list.append(...cards);
      return list;
    }
    return buildCollapsibleSuggestionList(cards);
  }

  function incomingEhfSuggestionCard(line: BankLine, s: IncomingEhfSuggestion): HTMLLIElement {
    const item = node('li', undefined, 'mottak-card');
    item.dataset.confidence = s.confidence;

    const head = node('div', undefined, 'mottak-card-head');
    const info = node('div', undefined, 'mottak-card-info');
    const titleRow = node('div', undefined, 'mottak-card-title-row');
    const badge = node('span', 'EHF', 'mottak-badge');
    badge.dataset.source = 'ehf';
    const docWordNb = s.document_type === 'kreditnota' ? 'mottatt EHF-kreditnota' : 'mottatt EHF';
    const docWordEn =
      s.document_type === 'kreditnota' ? 'received EHF credit note' : 'received EHF invoice';
    const title = node(
      'span',
      t(
        `${s.confidence === 'sterk' ? 'Trolig' : 'Mulig'} ${docWordNb}: nr. ${s.invoice_number} fra ${s.seller_name}`,
        `${s.confidence === 'sterk' ? 'Likely' : 'Possible'} ${docWordEn}: no. ${s.invoice_number} from ${s.seller_name}`,
      ),
      'mottak-card-title',
    );
    titleRow.append(badge, title);

    const metaParts: string[] = [
      s.currency === 'NOK' ? kroner(s.gross_amount) : `${s.gross_amount} ${s.currency}`,
    ];
    if (s.issue_date) {
      metaParts.push(t(`Dato ${isoDate(s.issue_date)}`, `Date ${isoDate(s.issue_date)}`));
    }
    if (s.due_date) {
      metaParts.push(t(`Forfall ${isoDate(s.due_date)}`, `Due ${isoDate(s.due_date)}`));
    }
    for (const r of s.reasons) metaParts.push(translateText(r));
    info.append(titleRow, node('div', metaParts.join(' · '), 'muted mottak-card-meta'));

    const links = node('div', undefined, 'mottak-card-links');
    const openPdfBtn = node('button', t('Åpne PDF', 'Open PDF'), 'btn btn-ghost btn-tiny');
    openPdfBtn.type = 'button';
    openPdfBtn.addEventListener('click', () => {
      void openBlobPreview(
        fetchIncomingEhfPdfBlob(ctx.company.id, s.incoming_id),
        incomingEhfPdfUrl(ctx.company.id, s.incoming_id),
        t(
          `EHF nr. ${s.invoice_number} fra ${s.seller_name}`,
          `EHF no. ${s.invoice_number} from ${s.seller_name}`,
        ),
        `ehf-${s.invoice_number || s.incoming_id}.pdf`,
      );
    });
    const openInboxLink = node('a', t('Åpne i Innboks', 'Open in Inbox'), 'btn btn-ghost btn-tiny');
    openInboxLink.href = `/innkommende/?ehf=${s.incoming_id}`;
    links.append(openPdfBtn, openInboxLink);

    head.append(info, links);
    item.append(head);

    if (!mayWrite(ctx)) return item;

    const form = node('form', undefined, 'mottak-inline-form');
    form.noValidate = true;
    form.hidden = true;

    const openFormBtn = node(
      'button',
      t('Bokfør og avstem', 'Book and reconcile'),
      s.confidence === 'sterk' ? 'btn btn-primary btn-tiny' : 'btn btn-soft btn-tiny',
    );
    openFormBtn.type = 'button';
    openFormBtn.setAttribute('aria-expanded', 'false');
    links.append(openFormBtn);

    const grid = node('div', undefined, 'mottak-inline-grid');
    const typeField = node('label', undefined, 'field');
    const typeSelect = node('select');
    typeSelect.required = true;
    populateLineDirectionTypes(ctx, typeSelect, line.direction);
    typeField.append(node('span', t('Kategori', 'Category')), typeSelect);

    const vatActive = isVatActiveOn(ctx.company, line.booking_date);
    const taxField = node('label', undefined, 'field');
    const taxSelect = node('select');
    const taxReverseHint = node('span', '', 'field-hint tax-reverse-hint');
    taxReverseHint.hidden = true;
    const syncRevHint = (): void => {
      const hint = reverseChargeHint(taxSelect.value);
      taxReverseHint.textContent = hint ?? '';
      show(taxReverseHint, hint !== null);
    };
    const refreshTax = (keepSelected: boolean): void => {
      const rawCodes = ctx.catalogue?.tax_codes ?? [];
      const codes =
        !vatActive && (ctx.catalogue?.vat_registered ?? false)
          ? rawCodes.filter(
              (code) =>
                code.code === '0' ||
                (ctx.company.orgnr !== null && NON_DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code.code)),
            )
          : rawCodes;
      const prev = taxSelect.value;
      fillTaxSelect(taxSelect, codes.length > 0 ? codes : rawCodes);
      const entry = findEntryType(ctx, typeSelect.value);
      narrowTaxSelect(taxSelect, entry?.books_as ?? line.direction);
      const hasOpt = (val: string): boolean =>
        Array.from(taxSelect.options).some((opt) => !opt.hidden && opt.value === val);
      if (keepSelected && prev !== '' && hasOpt(prev)) {
        taxSelect.value = prev;
      } else {
        const suggested = s.suggested_tax_code ?? '';
        const preferred =
          suggested !== '' && hasOpt(suggested)
            ? suggested
            : vatActive
              ? (entry?.default_tax_code ?? '0')
              : '0';
        if (hasOpt(preferred)) taxSelect.value = preferred;
        else if (hasOpt(entry?.default_tax_code ?? '0')) {
          taxSelect.value = entry?.default_tax_code ?? '0';
        }
      }
      syncRevHint();
      const visibleOpts = Array.from(taxSelect.options).filter((opt) => !opt.hidden).length;
      show(taxField, vatActive || visibleOpts > 1);
    };
    refreshTax(false);
    typeSelect.addEventListener('change', () => {
      if (!taxSelect.dataset.userPicked) refreshTax(false);
      else refreshTax(true);
    });
    taxSelect.addEventListener('change', () => {
      taxSelect.dataset.userPicked = '1';
      syncRevHint();
    });
    taxField.append(node('span', t('Mva-kode', 'VAT code')), taxSelect, taxReverseHint);

    const descField = node('label', undefined, 'field');
    const descInput = node('input');
    descInput.type = 'text';
    descInput.maxLength = 255;
    const defaultLabel =
      s.document_type === 'kreditnota'
        ? t(
            `${s.seller_name}, kreditnota ${s.invoice_number}`,
            `${s.seller_name}, credit note ${s.invoice_number}`,
          )
        : t(
            `${s.seller_name}, faktura ${s.invoice_number}`,
            `${s.seller_name}, invoice ${s.invoice_number}`,
          );
    descInput.value = defaultLabel.slice(0, 255);
    descField.append(node('span', t('Beskrivelse', 'Description')), descInput);

    grid.append(typeField, taxField, descField);

    const actionRow = node('div', undefined, 'mottak-inline-actions');
    const submitBtn = node(
      'button',
      t('Bokfør og avstem', 'Book and reconcile'),
      'btn btn-primary btn-small',
    );
    submitBtn.type = 'submit';
    const cancelBtn = node('button', t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small');
    cancelBtn.type = 'button';
    cancelBtn.addEventListener('click', () => {
      form.hidden = true;
      openFormBtn.setAttribute('aria-expanded', 'false');
    });
    openFormBtn.addEventListener('click', () => {
      form.hidden = !form.hidden;
      openFormBtn.setAttribute('aria-expanded', String(!form.hidden));
      if (!form.hidden) typeSelect.focus();
    });
    actionRow.append(submitBtn, cancelBtn);

    const kiThinkSlot = node('div', undefined, 'bank-ki-thinking');
    kiThinkSlot.hidden = true;
    const kiNote = node('p', '', 'ki-inline-note');
    kiNote.hidden = true;
    const statusEl = node('p', undefined, 'status');
    statusEl.hidden = true;

    if (ctx.company.ki_enabled) {
      const kiBtn = node('button', t('Les med KI', 'Read with AI'), 'btn btn-ghost btn-small');
      kiBtn.type = 'button';
      kiBtn.addEventListener('click', () => {
        kiBtn.disabled = true;
        kiBtn.textContent = t('Leser …', 'Reading …');
        statusEl.hidden = true;
        show(kiNote, false);
        const thinking = mountInlineThinking(kiThinkSlot, {
          initialLabel: t('Leser EHF-fakturaen med KI …', 'Reading the EHF invoice with AI …'),
          hasAttachments: true,
          mode: 'pipeline',
        });
        void (async () => {
          const blob = await fetchIncomingEhfPdfBlob(ctx.company.id, s.incoming_id);
          if (blob === null) {
            throw new Error(
              t(
                'Fikk ikke hentet PDF-en fra EHF-fakturaen.',
                'Could not fetch the PDF from the EHF invoice.',
              ),
            );
          }
          const file = new File([blob], `ehf-${s.invoice_number || s.incoming_id}.pdf`, {
            type: 'application/pdf',
          });
          const proposal = await interpretDocumentStreaming(
            ctx.company.id,
            [file],
            `${s.seller_name} ${s.invoice_number}`.trim(),
            {
              retning: line.direction,
              niva: 'free',
              bekreftetRetning: true,
              onStatus: (st) => thinking.pushStatus(st),
              onThinking: (piece) => thinking.appendThinking(piece),
            },
          );
          const done = thinking.finish();
          if (!done.hasThinking && done.steps.length === 0) {
            kiThinkSlot.replaceChildren();
            show(kiThinkSlot, false);
          }
          applyKiProposalToLineControls(
            ctx,
            proposal,
            line,
            typeSelect,
            taxSelect,
            descInput,
            null,
            refreshTax,
            syncRevHint,
          );
          kiNote.textContent =
            proposal.warnings.length > 0
              ? proposal.warnings.join(' ')
              : t(
                  'Forslaget er fylt ut med KI. Kontroller kategori og mva-kode før du bokfører.',
                  'Filled with AI. Check the category and VAT code before booking.',
                );
          show(kiNote, true);
        })()
          .catch((error: unknown) => {
            thinking.stop();
            kiThinkSlot.replaceChildren();
            show(kiThinkSlot, false);
            show(kiNote, false);
            setStatus(
              statusEl,
              message(
                error,
                t(
                  'Fikk ikke lest EHF-fakturaen med KI.',
                  'Could not read the EHF invoice with AI.',
                ),
              ),
            );
          })
          .finally(() => {
            kiBtn.disabled = false;
            kiBtn.textContent = t('Les med KI', 'Read with AI');
          });
      });
      actionRow.append(kiBtn);
    }

    form.append(grid, actionRow, kiThinkSlot, kiNote, statusEl);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submitBtn.disabled = true;
      submitBtn.textContent = t('Bokfører …', 'Booking …');
      statusEl.hidden = true;
      void (async () => {
        try {
          await bookIncomingEhfFromBankLine(ctx.company.id, line.id, s.incoming_id, {
            type_code: typeSelect.value,
            description: descInput.value.trim() || null,
            ...(taxSelect.value ? { tax_code: taxSelect.value } : {}),
            ...(s.suggested_party_id !== null ? { party_id: s.suggested_party_id } : {}),
            create_supplier: true,
          });
        } catch (error: unknown) {
          submitBtn.disabled = false;
          submitBtn.textContent = t('Bokfør og avstem', 'Book and reconcile');
          setStatus(
            statusEl,
            message(
              error,
              t('Vi fikk ikke bokført EHF-fakturaen.', 'Could not book the EHF invoice.'),
            ),
          );
          return;
        }
        // Oppdater åpne Mottatt-bilag før linjene tegnes på nytt, så bilaget forsvinner
        // fra nedtrekkslisten på de øvrige banklinjene.
        await refreshOpenMottak().catch(() => undefined);
        await ctx.actions.refreshLines();
      })();
    });

    item.append(form);
    return item;
  }

  function incomingMailSuggestionList(
    line: BankLine,
    items: IncomingMailSuggestion[] = line.incoming_mail_suggestions,
    collapseOverflow = true,
  ): HTMLElement | null {
    if (items.length === 0) return null;
    const cards = items.map((suggestion) => incomingMailSuggestionCard(line, suggestion));
    if (!collapseOverflow) {
      const list = node('ul', undefined, 'mottak-suggestions');
      list.append(...cards);
      return list;
    }
    return buildCollapsibleSuggestionList(cards);
  }

  function incomingMailSuggestionCard(line: BankLine, s: IncomingMailSuggestion): HTMLLIElement {
    const item = node('li', undefined, 'mottak-card');
    item.dataset.confidence = s.confidence;

    const head = node('div', undefined, 'mottak-card-head');
    const info = node('div', undefined, 'mottak-card-info');
    const titleRow = node('div', undefined, 'mottak-card-title-row');

    const sourceBadge = node(
      'span',
      s.source_kind === 'opplasting' ? t('Opplastet', 'Uploaded') : t('E-post', 'Email'),
      'mottak-badge',
    );
    sourceBadge.dataset.source = s.source_kind;
    titleRow.append(sourceBadge);

    if (s.sender_trust === 'advarsel') {
      const warnBadge = node('span', t('Sikkerhetsvarsel', 'Security warning'), 'mottak-badge');
      warnBadge.dataset.tone = 'danger';
      titleRow.append(warnBadge);
    } else if (s.sender_trust === 'ukjent') {
      const warnBadge = node('span', t('Ukjent avsender', 'Unknown sender'), 'mottak-badge');
      warnBadge.dataset.tone = 'warn';
      titleRow.append(warnBadge);
    }

    const baseName = s.subject || s.filename;
    const displayLabel =
      s.hint_vendor && !baseName.toLowerCase().includes(s.hint_vendor.toLowerCase())
        ? `${s.hint_vendor} · ${baseName}`
        : baseName;
    const title = node(
      'span',
      t(
        `${s.confidence === 'sterk' ? 'Trolig' : 'Mulig'} bilag i Innboks: ${displayLabel}`,
        `${s.confidence === 'sterk' ? 'Likely' : 'Possible'} document in Inbox: ${displayLabel}`,
      ),
      'mottak-card-title',
    );
    titleRow.append(title);

    const metaParts: string[] = [];
    if (s.hint_gross_amount) metaParts.push(kroner(s.hint_gross_amount));
    metaParts.push(isoDate(s.hint_date ?? s.received_at.slice(0, 10)));
    if (s.filename && s.filename !== baseName) metaParts.push(s.filename);
    for (const r of s.reasons) metaParts.push(translateText(r));
    info.append(titleRow, node('div', metaParts.join(' · '), 'muted mottak-card-meta'));

    if (s.security_warnings.length > 0) {
      const warnList = node('ul', undefined, 'mottak-warnings');
      for (const warning of s.security_warnings) {
        warnList.append(node('li', translateText(warning)));
      }
      info.append(warnList);
    }

    const links = node('div', undefined, 'mottak-card-links');
    const openFileBtn = node(
      'button',
      t('Åpne vedlegg', 'Open attachment'),
      'btn btn-ghost btn-tiny',
    );
    openFileBtn.type = 'button';
    openFileBtn.addEventListener('click', () => {
      void openBlobPreview(
        fetchIncomingMailBlob(ctx.company.id, s.mail_id),
        incomingMailFileUrl(ctx.company.id, s.mail_id),
        displayLabel,
        s.filename,
      );
    });
    const openInboxLink = node('a', t('Åpne i Innboks', 'Open in Inbox'), 'btn btn-ghost btn-tiny');
    openInboxLink.href = `/innkommende/?epost=${s.mail_id}`;
    links.append(openFileBtn, openInboxLink);

    head.append(info, links);
    item.append(head);

    if (!mayWrite(ctx)) return item;

    const form = node('form', undefined, 'mottak-inline-form');
    form.noValidate = true;
    form.hidden = true;

    const openFormBtn = node(
      'button',
      t('Bokfør og avstem', 'Book and reconcile'),
      s.confidence === 'sterk' ? 'btn btn-primary btn-tiny' : 'btn btn-soft btn-tiny',
    );
    openFormBtn.type = 'button';
    openFormBtn.setAttribute('aria-expanded', 'false');
    links.append(openFormBtn);

    const grid = node('div', undefined, 'mottak-inline-grid');
    const typeField = node('label', undefined, 'field');
    const typeSelect = node('select');
    typeSelect.required = true;
    populateLineDirectionTypes(ctx, typeSelect, line.direction);
    typeField.append(node('span', t('Kategori', 'Category')), typeSelect);

    const vatActive = isVatActiveOn(ctx.company, line.booking_date);
    const taxField = node('label', undefined, 'field');
    const taxSelect = node('select');
    const taxReverseHint = node('span', '', 'field-hint tax-reverse-hint');
    taxReverseHint.hidden = true;
    const syncRevHint = (): void => {
      const hint = reverseChargeHint(taxSelect.value);
      taxReverseHint.textContent = hint ?? '';
      show(taxReverseHint, hint !== null);
    };
    const refreshTax = (keepSelected: boolean): void => {
      const rawCodes = ctx.catalogue?.tax_codes ?? [];
      const codes =
        !vatActive && (ctx.catalogue?.vat_registered ?? false)
          ? rawCodes.filter(
              (code) =>
                code.code === '0' ||
                (ctx.company.orgnr !== null && NON_DEDUCTIBLE_REVERSE_CHARGE_CODES.has(code.code)),
            )
          : rawCodes;
      const prev = taxSelect.value;
      fillTaxSelect(taxSelect, codes.length > 0 ? codes : rawCodes);
      const entry = findEntryType(ctx, typeSelect.value);
      narrowTaxSelect(taxSelect, entry?.books_as ?? line.direction);
      const hasOpt = (val: string): boolean =>
        Array.from(taxSelect.options).some((opt) => !opt.hidden && opt.value === val);
      if (keepSelected && prev !== '' && hasOpt(prev)) {
        taxSelect.value = prev;
      } else {
        const suggested = s.suggested_tax_code ?? '';
        const preferred =
          suggested !== '' && hasOpt(suggested)
            ? suggested
            : vatActive
              ? (entry?.default_tax_code ?? '0')
              : '0';
        if (hasOpt(preferred)) taxSelect.value = preferred;
        else if (hasOpt(entry?.default_tax_code ?? '0')) {
          taxSelect.value = entry?.default_tax_code ?? '0';
        }
      }
      syncRevHint();
      const visibleOpts = Array.from(taxSelect.options).filter((opt) => !opt.hidden).length;
      show(taxField, vatActive || visibleOpts > 1);
    };
    refreshTax(false);
    typeSelect.addEventListener('change', () => {
      delete taxSelect.dataset.userPicked;
      refreshTax(false);
    });
    taxSelect.addEventListener('change', () => {
      taxSelect.dataset.userPicked = '1';
      syncRevHint();
    });
    taxField.append(node('span', t('Mva-kode', 'VAT code')), taxSelect, taxReverseHint);

    const partyField = node('label', undefined, 'field');
    const partySelect = node('select');
    populatePartySelect(ctx, partySelect, t('Ingen motpart', 'No party'));
    partyField.append(node('span', t('Motpart (valgfritt)', 'Party (optional)')), partySelect);
    show(partyField, ctx.parties.length > 0);

    const descField = node('label', undefined, 'field');
    const descInput = node('input');
    descInput.type = 'text';
    descInput.maxLength = 255;
    descInput.value = (
      s.suggested_description?.trim() ||
      (s.hint_vendor && !baseName.toLowerCase().includes(s.hint_vendor.toLowerCase())
        ? `${s.hint_vendor}, ${baseName}`
        : baseName || proposedDescription(line))
    ).slice(0, 255);
    descField.append(node('span', t('Beskrivelse', 'Description')), descInput);

    grid.append(typeField, taxField, partyField, descField);

    const actionRow = node('div', undefined, 'mottak-inline-actions');
    const submitBtn = node(
      'button',
      t('Bokfør og avstem', 'Book and reconcile'),
      'btn btn-primary btn-small',
    );
    submitBtn.type = 'submit';
    const cancelBtn = node('button', t('Avbryt', 'Cancel'), 'btn btn-ghost btn-small');
    cancelBtn.type = 'button';
    cancelBtn.addEventListener('click', () => {
      form.hidden = true;
      openFormBtn.setAttribute('aria-expanded', 'false');
    });
    openFormBtn.addEventListener('click', () => {
      form.hidden = !form.hidden;
      openFormBtn.setAttribute('aria-expanded', String(!form.hidden));
      if (!form.hidden) typeSelect.focus();
    });
    actionRow.append(submitBtn, cancelBtn);

    const kiThinkSlot = node('div', undefined, 'bank-ki-thinking');
    kiThinkSlot.hidden = true;
    const kiNote = node('p', '', 'ki-inline-note');
    kiNote.hidden = true;
    const statusEl = node('p', undefined, 'status');
    statusEl.hidden = true;

    if (ctx.company.ki_enabled) {
      const kiBtn = node('button', t('Les med KI', 'Read with AI'), 'btn btn-ghost btn-small');
      kiBtn.type = 'button';
      kiBtn.addEventListener('click', () => {
        kiBtn.disabled = true;
        kiBtn.textContent = t('Leser …', 'Reading …');
        statusEl.hidden = true;
        show(kiNote, false);
        const thinking = mountInlineThinking(kiThinkSlot, {
          initialLabel: t('Leser vedlegget med KI …', 'Reading the attachment with AI …'),
          hasAttachments: true,
          mode: 'pipeline',
        });
        void (async () => {
          const blob = await fetchIncomingMailBlob(ctx.company.id, s.mail_id);
          if (blob === null) {
            throw new Error(t('Fikk ikke hentet vedlegget.', 'Could not fetch the attachment.'));
          }
          const file = new File([blob], s.filename, { type: s.content_type });
          const proposal = await interpretDocumentStreaming(
            ctx.company.id,
            [file],
            (s.subject || describe(line)).trim(),
            {
              retning: line.direction,
              niva: 'free',
              bekreftetRetning: true,
              onStatus: (st) => thinking.pushStatus(st),
              onThinking: (piece) => thinking.appendThinking(piece),
            },
          );
          const done = thinking.finish();
          if (!done.hasThinking && done.steps.length === 0) {
            kiThinkSlot.replaceChildren();
            show(kiThinkSlot, false);
          }
          applyKiProposalToLineControls(
            ctx,
            proposal,
            line,
            typeSelect,
            taxSelect,
            descInput,
            partySelect,
            refreshTax,
            syncRevHint,
          );
          kiNote.textContent =
            proposal.warnings.length > 0
              ? proposal.warnings.join(' ')
              : t(
                  'Forslaget er fylt ut med KI. Kontroller kategori og mva-kode før du bokfører.',
                  'Filled with AI. Check the category and VAT code before booking.',
                );
          show(kiNote, true);
        })()
          .catch((error: unknown) => {
            thinking.stop();
            kiThinkSlot.replaceChildren();
            show(kiThinkSlot, false);
            show(kiNote, false);
            setStatus(
              statusEl,
              message(
                error,
                t('Fikk ikke lest vedlegget med KI.', 'Could not read the attachment with AI.'),
              ),
            );
          })
          .finally(() => {
            kiBtn.disabled = false;
            kiBtn.textContent = t('Les med KI', 'Read with AI');
          });
      });
      actionRow.append(kiBtn);
    }

    form.append(grid, actionRow, kiThinkSlot, kiNote, statusEl);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      submitBtn.disabled = true;
      submitBtn.textContent = t('Bokfører …', 'Booking …');
      statusEl.hidden = true;
      void (async () => {
        try {
          await bookIncomingMailFromBankLine(ctx.company.id, line.id, s.mail_id, {
            type_code: typeSelect.value,
            description: descInput.value.trim() || null,
            ...(taxSelect.value ? { tax_code: taxSelect.value } : {}),
            ...(partySelect.value ? { party_id: Number(partySelect.value) } : {}),
          });
        } catch (error: unknown) {
          submitBtn.disabled = false;
          submitBtn.textContent = t('Bokfør og avstem', 'Book and reconcile');
          setStatus(
            statusEl,
            message(
              error,
              t(
                'Vi fikk ikke bokført bilaget fra Innboks.',
                'Could not book the document from Inbox.',
              ),
            ),
          );
          return;
        }
        await refreshOpenMottak().catch(() => undefined);
        await ctx.actions.refreshLines();
      })();
    });

    item.append(form);
    return item;
  }

  return {
    refreshOpenMottak,
    openBlobPreview,
    incomingEhfSuggestionList,
    incomingMailSuggestionList,
  };
}
