import type { DocumentRead, InvoiceSuggestion } from '../api';
import { isDuplicateVoucherWarningLine as isDuplicateWarningLine } from '../voucher-ref';
import {
  DEFAULT_MISSING_BILAG_MESSAGE,
  aiFillLabel,
  descriptionPlaceholder,
  directionMismatchMessage,
} from '../cashflow-form';
import { hasSuggestedCompositeLines, toCompositeLineValues } from '../composite_lines';
import { t } from '../i18n';
import { safeInternalPath } from '../links';
import { SOURCE_LABEL, currentDirection, selectedType, type KontantstromContext } from './state';

export interface SuggestionsController {
  markField(name: string, label: string | null, source?: string): void;
  clearMarks(): void;
  openMissingBilagDialog(message: string, mode: 'info' | 'submit'): void;
  applySuggestion(suggestion: InvoiceSuggestion, options?: { keepDescription?: boolean }): void;
  revealFields(): void;
  syncAiFillButton(busy?: boolean): void;
  applyDescriptionPlaceholder(next: string): void;
  describing(busy: boolean): void;
  markUnread(suggestion: InvoiceSuggestion): void;
  markRead(documents: DocumentRead[]): void;
  hideDirectionConfirm(): void;
  showDirectionConfirm(suggestion: InvoiceSuggestion): boolean;
}

export function createSuggestions(ctx: KontantstromContext): SuggestionsController {
  /**
   * Mark a field as filled in from the document rather than typed.
   *
   * The label matters: a date lifted out of the text and a category a model
   * chose are not the same kind of claim, and the person about to post the
   * entry is the one who should decide how much to trust each of them.
   */
  function markField(name: string, label: string | null, source?: string): void {
    const field = ctx.form.querySelector<HTMLElement>(`.field[data-field="${name}"]`);
    if (field === null) return;
    const tag = field.querySelector<HTMLElement>('[data-tag]');
    if (label === null) {
      delete field.dataset.suggested;
      if (tag !== null) tag.hidden = true;
      return;
    }
    field.dataset.suggested = 'true';
    if (tag === null) return;
    tag.textContent = label;
    tag.hidden = false;
    if (source === undefined) delete tag.dataset.source;
    else tag.dataset.source = source;
  }

  function clearMarks(): void {
    for (const field of ctx.form.querySelectorAll<HTMLElement>('.field[data-field]')) {
      markField(field.dataset.field ?? '', null);
    }
    const partyNote = ctx.form.querySelector<HTMLSpanElement>('#party-note');
    if (partyNote !== null) {
      partyNote.textContent = '';
      partyNote.hidden = true;
    }
    ctx.warningList.replaceChildren();
    ctx.warningList.hidden = true;
    delete ctx.warningList.dataset.severity;
  }

  function openMissingBilagDialog(message: string, mode: 'info' | 'submit'): void {
    ctx.missingBilagMessage.textContent = message;
    ctx.pendingMissingBilagSubmit = mode === 'submit';
    ctx.missingBilagConfirm.hidden = mode !== 'submit';
    ctx.missingBilagClose.textContent = mode === 'submit' ? 'Avbryt' : 'Lukk';
    if (!ctx.missingBilagDialog.open) {
      ctx.missingBilagDialog.showModal();
    }
    ctx.missingBilagAttach.focus();
  }

  ctx.missingBilagDialog.addEventListener('close', () => {
    ctx.pendingMissingBilagSubmit = false;
  });
  ctx.missingBilagClose.addEventListener('click', () => {
    ctx.pendingMissingBilagSubmit = false;
    ctx.missingBilagDialog.close();
  });
  ctx.missingBilagAttach.addEventListener('click', () => {
    ctx.pendingMissingBilagSubmit = false;
    ctx.missingBilagDialog.close();
    ctx.dropzone.scrollIntoView({ behavior: 'smooth', block: 'center' });
    ctx.fileInput.click();
  });
  ctx.missingBilagConfirm.addEventListener('click', () => {
    const shouldSubmit = ctx.pendingMissingBilagSubmit;
    ctx.pendingMissingBilagSubmit = false;
    ctx.missingBilagDialog.close();
    if (shouldSubmit) {
      ctx.bypassMissingBilagOnce = true;
      ctx.actions.submitForm();
    }
  });

  /** Put a proposal into the form, and say which parts of it came from where. */
  function applySuggestion(suggestion: InvoiceSuggestion, { keepDescription = false } = {}): void {
    clearMarks();
    ctx.lastSuggestion = suggestion;

    /**
     * Mark one field with where its value came from.
     *
     * "Fra bilaget" means the words are printed on the page and we read them.
     * "Foreslått av KI" means Løynd answered, and the user is the one who
     * decides whether it answered well. Nothing is marked when nothing was
     * proposed, so a field the user must fill in looks like an empty field.
     */
    const mark = (name: string): void => {
      const source = suggestion.sources[name];
      if (source === undefined) return;
      markField(name, SOURCE_LABEL[source], source);
    };

    // A field the user has changed is theirs. The read still fills every other
    // field, but on a touched one it is a proposal that arrived too late, not
    // an answer that overrules them.
    const proposes = (name: string): boolean => !ctx.touched.has(name);

    // Clear stale manual VAT override unless the user explicitly edited it on
    // this draft, so a prior reading's override never leaks onto another code.
    if (proposes('vat_amount')) {
      ctx.vatAmountInput.value = '';
      ctx.partialVatDetails.open = false;
    }

    const wantsComposite = hasSuggestedCompositeLines(suggestion);
    const userOverrodeSingle =
      !proposes('type_code') || !proposes('gross_amount') || !proposes('tax_code');

    if (wantsComposite && !userOverrodeSingle) {
      if (proposes('occurred_on') && suggestion.occurred_on !== null) {
        const dateField = ctx.form.querySelector<HTMLInputElement>('#date-input');
        if (dateField !== null) {
          dateField.value = suggestion.occurred_on;
          dateField.dispatchEvent(new Event('change'));
          mark('occurred_on');
        }
      }
      ctx.splitBySuggestion = true;
      ctx.actions.openSplit(toCompositeLineValues(suggestion.suggested_lines!, ctx.catalogue));
      ctx.actions.fillParties();
      ctx.actions.syncFormLabels();
    } else {
      if (
        !wantsComposite &&
        ctx.splitting &&
        (ctx.splitBySuggestion || (!ctx.splitByAnswer && ctx.answers.length > 0))
      ) {
        ctx.actions.closeSplit();
      }
      if (proposes('direction')) {
        const direction = ctx.form.querySelector<HTMLInputElement>(
          `input[name="direction"][value="${suggestion.direction}"]`,
        );
        if (direction !== null) direction.checked = true;
      }
      // The lists depend on the direction, so they are rebuilt before anything is
      // selected in them. Rebuilding the type list forgets its selection, so a
      // category the user picked is put back rather than lost to the rebuild.
      const keptType = ctx.typeSelect.value;
      const keptTax = ctx.taxSelect.value;
      const keptAccount = ctx.accountSelect.value;
      ctx.actions.fillTypes();
      ctx.actions.fillParties();
      ctx.actions.syncFormLabels();
      if (!proposes('type_code')) {
        ctx.typeSelect.value = keptType;
        ctx.actions.applyType();
      }

      if (proposes('type_code') && suggestion.type_code !== null) {
        ctx.typeSelect.value = suggestion.type_code;
        ctx.actions.applyType();
        mark('type_code');
      }
      // After the category, not before it: applyType sets the category's own VAT
      // code, and put back first, the user's code was overwritten by the
      // category the same read proposed. Pressing «Alt på 15 %» and watching it
      // turn back into 25 % when the answer came back is how that was found.
      if (!proposes('tax_code')) ctx.taxSelect.value = keptTax;

      // Same ordering for NS 4102 account overrides: applyType() resets the
      // dropdown to the category's default account, so an answer-chosen,
      // user-chosen, or server-settled account must be selected afterwards.
      const hasAccountOption = (acc: string | null | undefined): acc is string =>
        Boolean(acc) && [...ctx.accountSelect.options].some((opt) => opt.value === acc);
      const accountMatchesType =
        proposes('type_code') ||
        ctx.byAnswer.has('type_code') ||
        suggestion.type_code === ctx.typeSelect.value;
      if (!proposes('account_number')) {
        if (
          ctx.byAnswer.has('account_number') &&
          accountMatchesType &&
          hasAccountOption(suggestion.account_number)
        ) {
          ctx.accountSelect.value = suggestion.account_number;
        } else if (hasAccountOption(keptAccount)) {
          ctx.accountSelect.value = keptAccount;
        }
      } else if (accountMatchesType && hasAccountOption(suggestion.account_number)) {
        ctx.accountSelect.value = suggestion.account_number;
        mark('account_number');
      }

      // Felt et svar fylte ut, sier fortsatt at det var svaret ditt.
      for (const name of ctx.byAnswer) {
        if (ctx.touched.has(name)) markField(name, t('Ditt svar', 'Your answer'));
      }
      // After applyType, which sets the type's own default. When the suggestion
      // leaves `tax_code` null (or names a code unavailable on this date),
      // keep the category's default visibly selected instead of leaving the
      // select empty while the backend silently defaults.
      const hasTaxOption = (code: string | null | undefined): code is string =>
        Boolean(code) && [...ctx.taxSelect.options].some((opt) => opt.value === code);
      if ((proposes('type_code') || ctx.byAnswer.has('type_code')) && proposes('tax_code')) {
        if (hasTaxOption(suggestion.tax_code)) {
          ctx.taxSelect.value = suggestion.tax_code;
          mark('tax_code');
        } else if (suggestion.type_code !== null) {
          const entry = selectedType(ctx);
          if (entry !== undefined && hasTaxOption(entry.default_tax_code)) {
            ctx.taxSelect.value = entry.default_tax_code;
          }
        }
      }
      ctx.actions.syncPartialVatVisibility();
      ctx.actions.syncRentVatPrompt?.();
      if (proposes('occurred_on') && suggestion.occurred_on !== null) {
        const dateField = ctx.form.querySelector<HTMLInputElement>('#date-input');
        if (dateField !== null) {
          dateField.value = suggestion.occurred_on;
          dateField.dispatchEvent(new Event('change'));
          mark('occurred_on');
        }
      }
      // Null when the bilag is in a foreign currency: the ledger is in kroner, and
      // the total on the document is not that number. It is in the warnings below
      // instead, where it belongs, next to the sentence saying why the field is
      // the one thing the user has to look up.
      if (proposes('gross_amount') && suggestion.gross_amount !== null) {
        const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
        if (amount !== null) amount.value = suggestion.gross_amount;
        mark('gross_amount');
      }
    }
    // The finished value replaces whatever was streamed, because it is the
    // authoritative one: the reference goes in front of the sentence, and a
    // printed item line beats a composed one. Usually that means a prefix
    // appearing. Skipped entirely when the read was caused by the user editing
    // this field: then their sentence is the input, not the output.
    if (!keepDescription && suggestion.description !== null) {
      ctx.descriptionBox.value = suggestion.description;
      ctx.written = suggestion.description;
      ctx.readWith = suggestion.description;
      ctx.ownDescription = false;
      mark('description');
    } else if (keepDescription) {
      markField('description', 'Din tekst');
    }
    if (!proposes('party_id')) {
      // Left as the user set it. This is the case that used to be stuck: the
      // bilag named the buyer, the user picked something else, answered the
      // model's question in the description box, and the re-read that answer
      // triggered put the buyer back.
    } else if (suggestion.party_id !== null) {
      const party = ctx.parties.find((candidate) => candidate.id === suggestion.party_id) ?? null;
      ctx.actions.setPartyText(party?.name ?? suggestion.counterparty_name ?? '', party);
      mark('party_id');
    } else if (suggestion.counterparty_name !== null && suggestion.sources.party_id !== undefined) {
      // Named on the bilag, not in the register, and that is a perfectly
      // ordinary thing for a bilag to be. It used to leave the field reading
      // "ingen valgt" under a sentence explaining that the sender was not a
      // registered party, which is a wordy way of showing the one thing the
      // field is for and then not showing it.
      //
      // Now the name is in the box, which the user can write over: the
      // proposal can be the wrong party, and the right one is usually printed
      // a few lines further down the same page.
      //
      // Only when the proposal is marked, which is the backend saying the name
      // is one it would stand behind as a party. A name it read but will not
      // vouch for is still in `counterparty_name`, and stays out of a list
      // whose entries turn into rows in the register.
      ctx.actions.setPartyText(suggestion.counterparty_name, null);
      mark('party_id');
    } else {
      // What the previous read named is not evidence about this one.
      ctx.actions.setPartyText('', null);
    }

    // Merge server-detected duplicate matches from the proposal so duplicate
    // warnings still work even when browser-side Web Crypto is unavailable.
    if (suggestion.duplicate_attachments && suggestion.duplicate_attachments.length > 0) {
      ctx.actions.mergeDuplicateMatches(suggestion.duplicate_attachments);
    }

    // Said out loud, because the alternative is a form that came back half
    // empty and no way to tell whether that was the model's considered opinion
    // or the model never having been asked. Only mentioned where it could have
    // made a difference: a document the parser read in full needs no excuse.
    const missingBilagFlagged =
      ctx.chosen.length === 0 && Boolean(suggestion.bilag_required || suggestion.bilag_warning);
    const invalidAttachedBilag =
      ctx.chosen.length > 0 && Boolean(suggestion.bilag_required || suggestion.bilag_warning);
    const bilagWarningText = suggestion.bilag_warning?.trim() || DEFAULT_MISSING_BILAG_MESSAGE;
    const structuredNotes = (suggestion.notes ?? []).filter(
      (note) =>
        ctx.duplicateGroups.length === 0 ||
        !isDuplicateWarningLine(note.body, ctx.duplicateMatches),
    );
    const hasStructured = structuredNotes.length > 0;
    const notes = hasStructured
      ? []
      : suggestion.warnings.filter(
          (warning) =>
            ctx.duplicateGroups.length === 0 ||
            !isDuplicateWarningLine(warning, ctx.duplicateMatches),
        );
    if (!hasStructured && missingBilagFlagged && !notes.includes(bilagWarningText)) {
      notes.unshift(bilagWarningText);
    }
    if (!suggestion.ki_used && suggestion.type_code === null) {
      const noKiText =
        ctx.chosen.length > 0
          ? 'KI er ikke brukt på dette bilaget, så feltene er fylt ut av vår egen lesing av ' +
            'PDF-en. Er KI slått av for selskapet, kan du slå det på igjen under KI.'
          : 'KI er ikke brukt på denne føringen. Er KI slått av for selskapet, kan du slå det ' +
            'på igjen under KI, eller fylle ut feltene selv.';
      if (hasStructured) {
        structuredNotes.push({
          code: 'ki_disabled',
          severity: 'info',
          title: 'KI er ikke brukt',
          body: noKiText,
        });
      } else {
        notes.push(noKiText);
      }
    }
    if (hasStructured) {
      for (const note of structuredNotes) {
        const item = document.createElement('li');
        const strong = document.createElement('strong');
        strong.textContent = `${note.title}: `;
        item.append(strong, document.createTextNode(note.body));
        const safeHref = safeInternalPath(note.link_href);
        if (safeHref !== null) {
          const link = document.createElement('a');
          link.href = safeHref;
          link.textContent = ` ${note.link_label ?? 'Les mer'} →`;
          item.append(link);
        }
        ctx.warningList.append(item);
      }
    } else {
      for (const warning of notes) {
        const item = document.createElement('li');
        item.textContent = warning;
        ctx.warningList.append(item);
      }
    }
    const anyDanger =
      missingBilagFlagged ||
      invalidAttachedBilag ||
      structuredNotes.some((note) => note.severity === 'danger');
    if (anyDanger) {
      ctx.warningList.dataset.severity = 'danger';
    } else {
      delete ctx.warningList.dataset.severity;
    }
    if (missingBilagFlagged) {
      const warningKey = `${suggestion.reading_id ?? ''}:${bilagWarningText}`;
      if (warningKey !== ctx.lastWarnedReadingKey) {
        ctx.lastWarnedReadingKey = warningKey;
        openMissingBilagDialog(bilagWarningText, 'info');
      }
    }
    ctx.warningList.hidden = hasStructured ? structuredNotes.length === 0 : notes.length === 0;
  }

  /**
   * Show the entry fields, once and for good.
   *
   * One-way on purpose. Removing an uploaded file after the form has been
   * filled in should not sweep away what the user has since typed into it, and
   * a card that folds itself back up while someone is working in it is worse
   * than one field too many.
   */
  function revealFields(): void {
    ctx.formFields.hidden = false;
    ctx.manualRow.hidden = true;
  }

  /** Om skjemaet allerede har utfylte verdier som KI vil oppdatere i stedet for å fylle på nytt. */
  function isFormAlreadyFilled(): boolean {
    if (ctx.lastSuggestion !== null || ctx.editing !== null) return true;
    if (ctx.formFields.hidden) return false;
    if (ctx.splitting) return true;
    if (ctx.typeSelect.value !== '') return true;
    const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
    if (amount !== null && amount.value.trim() !== '') return true;
    return false;
  }

  function syncAiFillButton(busy?: boolean): void {
    if (busy !== undefined) ctx.aiFillBusy = busy;
    const hasInput = ctx.chosen.length > 0 || ctx.descriptionBox.value.trim() !== '';
    ctx.aiFillBtn.disabled = ctx.aiFillBusy || !hasInput;
    const nextLabel = aiFillLabel(isFormAlreadyFilled());
    if (nextLabel !== ctx.lastAiFillLabel) {
      ctx.lastAiFillLabel = nextLabel;
      ctx.aiFillBtn.textContent = nextLabel;
    }
  }

  function applyDescriptionPlaceholder(next: string): void {
    if (next === ctx.lastDescriptionPlaceholder) return;
    ctx.lastDescriptionPlaceholder = next;
    ctx.descriptionBox.placeholder = next;
  }

  /**
   * Lock the description while the model is on its way to writing in it.
   *
   * Only while it is *about* to be written: a field the user filled in
   * themselves is never locked, because nothing is going to overwrite it and
   * taking it away mid-sentence would be the rudest possible moment.
   */
  function describing(busy: boolean): void {
    ctx.descriptionBusy.hidden = !busy;
    ctx.descriptionBox.disabled = busy;
    // The placeholder would otherwise show through under the dots and read as
    // a question nobody is being asked yet.
    applyDescriptionPlaceholder(busy ? '' : descriptionPlaceholder(ctx.actions.movement()));
  }

  function markUnread(suggestion: InvoiceSuggestion): void {
    markRead(suggestion.documents_read);
  }

  /** Mark the files that produced no text, so the user can see which. */
  function markRead(documents: DocumentRead[]): void {
    const rows = [...ctx.dropFiles.children];
    for (const [index, read] of documents.entries()) {
      const row = rows[index];
      if (row === undefined) continue;
      if (read.chars > 0) {
        delete (row as HTMLElement).dataset.unread;
        continue;
      }
      // Kalt to ganger per lesing, når filene er lest og når forslaget er
      // ferdig, og det sto «ikke lest» to ganger etter hver fil.
      if ((row as HTMLElement).dataset.unread === 'true') continue;
      (row as HTMLElement).dataset.unread = 'true';
      const note = document.createElement('span');
      note.className = 'file-note';
      note.textContent = 'ikke lest';
      row.append(note);
    }
  }

  function hideDirectionConfirm(): void {
    ctx.pendingDirectionReadingId = null;
    ctx.directionConfirm.hidden = true;
  }

  function showDirectionConfirm(suggestion: InvoiceSuggestion): boolean {
    const detected = suggestion.detected_direction ?? null;
    const requested = suggestion.requested_direction ?? currentDirection(ctx);
    ctx.pendingDirectionReadingId = suggestion.reading_id;
    ctx.directionConfirmText.textContent = directionMismatchMessage(detected, requested);
    // Når modellen er usikker (`detected === null`), får begge knappene lik
    // vekt slik at brukeren velger fritt uten at én retning fremheves.
    ctx.directionConfirmInn.className =
      detected === 'inn'
        ? 'btn btn-primary btn-small'
        : 'btn btn-small direction-confirm-alt';
    ctx.directionConfirmUt.className =
      detected === 'ut'
        ? 'btn btn-primary btn-small'
        : 'btn btn-small direction-confirm-alt';
    ctx.directionConfirm.hidden = false;
    ctx.directionConfirm.focus({ preventScroll: true });
    return true;
  }

  return {
    markField,
    clearMarks,
    openMissingBilagDialog,
    applySuggestion,
    revealFields,
    syncAiFillButton,
    applyDescriptionPlaceholder,
    describing,
    markUnread,
    markRead,
    hideDirectionConfirm,
    showDirectionConfirm,
  };
}
