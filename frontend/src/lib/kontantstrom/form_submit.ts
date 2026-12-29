import {
  ApiError,
  COMPOSITE_TYPE,
  editCashFlow,
  editComposite,
  getSummary,
  recordCashFlow,
  recordComposite,
  uploadDocument,
  type CashFlowEntry,
  type CompositeEntry,
  type Direction,
} from '../api';
import { normaliseAmount } from '../amount';
import {
  DEFAULT_MISSING_BILAG_MESSAGE,
  activeFormDirection,
  descriptionPlaceholder,
  formTitleLabel,
  missingBilagWarning,
  postedReceipt,
  submitLabel,
  submittingLabel,
} from '../cashflow-form';
import { paymentMethodOf } from '../corrections';
import { el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { todayIso } from '../format';
import { t } from '../i18n';
import { settleLimited } from '../parallel';
import { AMOUNT_KEY, afterDirectionChange, remember } from '../questions';
import { canInCompany } from '../session';
import { buildCashFlowBookingContext } from './booking_context';
import {
  currentDirection,
  describedByType,
  parsePaymentMethod,
  type KontantstromContext,
} from './state';

/**
 * Hvor mange av bilagets filer som lastes opp samtidig.
 *
 * De gikk én og én, og ti filer tok åtte sekunder bak en knapp som ikke sa
 * noe. Ventetiden var ikke båndbredde, men rundturer: hver opplasting slår
 * opp økten, medlemskapet og bilaget, skriver til R2 og lagrer raden, og ti
 * slike i kø er ti ganger den samme ventingen. Fire, ikke ti, fordi
 * databasen har fem faste tilkoblinger, og registeret som hentes etterpå og
 * kollegers forespørsler skal ikke stå i kø bak én persons skjermbilder.
 *
 * Prisen er rekkefølgen: filene kan havne i arkivet i en annen rekkefølge
 * enn de ble valgt i. Den sier ingenting om bilaget, og registeret viser et
 * antall, ikke en rekke.
 */
const UPLOADS_AT_ONCE = 4;

export interface FormSubmitController {
  showPostedReceipt(
    entry: CashFlowEntry,
    options?: { editedVoucherNo?: string | null; uploadedCount?: number },
  ): void;
  hidePostedReceipt(): void;
  beginEdit(entry: CashFlowEntry): void;
  endEdit(): void;
  syncFormLabels(): void;
  refresh(freshId?: number): Promise<void>;
  submitForm(): void;
}

export function createFormSubmit(ctx: KontantstromContext): FormSubmitController {
  // Re-entrancy guard against rapid Enter submits, double-clicks, or compact
  // card clicks firing a second booking request while one is already in flight.
  let submitting = false;

  /** Vis bekreftelseskortet øverst i skjemaet rett etter en vellykket føring. */
  function showPostedReceipt(
    entry: CashFlowEntry,
    options: { editedVoucherNo?: string | null; uploadedCount?: number } = {},
  ): void {
    ctx.lastPosted = entry;
    const summary = postedReceipt(entry, options);
    ctx.receiptTitle.textContent = summary.title;
    ctx.receiptMeta.textContent = summary.meta;
    show(ctx.receiptBox, true);
  }

  function hidePostedReceipt(): void {
    ctx.lastPosted = null;
    show(ctx.receiptBox, false);
  }

  ctx.receiptClose.addEventListener('click', hidePostedReceipt);
  ctx.receiptEdit.addEventListener('click', () => {
    const target = ctx.lastPosted;
    if (target === null) return;
    hidePostedReceipt();
    beginEdit(target);
  });
  ctx.receiptShow.addEventListener('click', () => {
    if (ctx.lastPosted === null) return;
    ctx.actions.focusRegisterEntry(ctx.lastPosted.id);
  });

  /** Put a posted entry back into the form, ready to be corrected and re-posted. */
  function fillFromEntry(entry: CashFlowEntry): void {
    ctx.actions.clearMarks();
    ctx.actions.revealFields();
    ctx.warningList.replaceChildren();
    ctx.warningList.hidden = true;
    // A new posting needs its own bilag. The old one keeps the PDF it had, and
    // the archive has no delete path, so re-attaching is the user's choice
    // rather than something done silently on their behalf.
    ctx.actions.clearFile();

    ctx.actions.closeSplit();
    const direction = ctx.form.querySelector<HTMLInputElement>(
      `input[name="direction"][value="${entry.direction}"]`,
    );
    if (direction !== null) direction.checked = true;
    // Both lists depend on the direction, so they are rebuilt before anything
    // is selected in them.
    ctx.actions.fillTypes();
    ctx.actions.fillParties();

    if (entry.type_code !== null) {
      ctx.typeSelect.value = entry.type_code;
      // Sets the type's own default mva-kode, which the line below overrides
      // with what was actually posted.
      ctx.actions.applyType();
    }
    if (entry.tax_code !== null) ctx.taxSelect.value = entry.tax_code;
    // Ført på en konto personen valgte, ikke typens egen.
    if ([...ctx.accountSelect.options].some((item) => item.value === entry.account_number)) {
      ctx.accountSelect.value = entry.account_number;
    }
    el<HTMLInputElement>('#date-input').value = entry.occurred_on;
    el<HTMLInputElement>('#date-input').dispatchEvent(new Event('change'));

    const amount = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
    if (amount !== null) amount.value = entry.gross_amount;
    // The description is the textarea above the form fields now, not an input
    // further down. Editing an entry has to fill in the one that exists.
    ctx.descriptionBox.value = entry.description;
    ctx.readWith = entry.description;
    const party = ctx.parties.find((candidate) => candidate.id === entry.party_id) ?? null;
    ctx.actions.setPartyText(party?.name ?? '', party);

    const method = ctx.form.querySelector<HTMLSelectElement>('select[name="payment_method"]');
    // 1900 er kontantkassen, 2385 kredittkortgjelden og 1920 bankkontoen.
    if (method !== null) method.value = paymentMethodOf(entry.payment_account);
    ctx.vatAmountInput.value = '';
    ctx.partialVatDetails.open = false;
    ctx.internalNoteInput.value = entry.internal_note ?? '';
    ctx.internalNoteDetails.open = (entry.internal_note ?? '').trim() !== '';
    ctx.actions.syncPaymentMethodGuard();
    ctx.actions.syncPartialVatVisibility();
    ctx.actions.syncRentVatPrompt?.();
    ctx.actions.dimensionSelects(ctx.dimensionFields, entry.dimension_value_ids);

    // A composite entry comes back as its lines. The account and the text of a
    // line travel with it only when they are not what the category would have
    // given, so correcting one line does not quietly move another.
    if (entry.type_code === COMPOSITE_TYPE) {
      ctx.actions.openSplit(
        entry.parts.map((part) => {
          const type = ctx.catalogue.types.find((candidate) => candidate.code === part.type_code);
          return {
            type_code: part.type_code ?? '',
            gross_amount: part.gross_amount,
            tax_code: part.tax_code,
            account_number:
              type !== undefined && type.account_number !== part.account_number
                ? part.account_number
                : null,
            description: part.description !== entry.description ? part.description : null,
            dimension_value_ids: part.dimension_value_ids,
          };
        }),
      );
    }
  }

  /**
   * Open a posted entry for editing.
   *
   * Nothing happens to the books here. The old flow reversed on click, which
   * meant opening the editor and changing your mind left a reversed entry
   * behind: a destructive read. Now the reversal and the corrected posting
   * happen together, on save, in one request (`editCashFlow`), so backing out
   * costs nothing and a dropped connection cannot leave a reversal with no
   * replacement.
   */
  function beginEdit(entry: CashFlowEntry): void {
    if (submitting || !canInCompany(ctx.company, 'ledger:write')) return;
    hidePostedReceipt();
    ctx.actions.hideCompactCard();
    ctx.editing = entry;
    fillFromEntry(entry);
    ctx.editingNote.textContent =
      `Du redigerer bilag ${entry.voucher_no}. Når du lagrer, blir den opprinnelige ` +
      'føringen motpostert og den rettede lagt inn, slik bokføringsloven krever. ' +
      'Regnskapet viser da alle tre.';
    ctx.editingNote.hidden = false;
    ctx.cancelEdit.hidden = false;
    syncFormLabels();
    setStatus(ctx.formStatus, '');
    ctx.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /** Back to registering a new payment, leaving the edited entry as it was. */
  function endEdit(): void {
    ctx.editing = null;
    ctx.editingNote.hidden = true;
    ctx.cancelEdit.hidden = true;
    syncFormLabels();
  }

  /** Hva knappen heter når ingenting er underveis, i den retningen og modusen skjemaet er i. */
  function idleLabel(): string {
    return submitLabel(ctx.actions.movement(), ctx.editing !== null);
  }

  /** Oppdaterer overskrift, bryter, plassholder og knappetekst ut fra retning og redigeringsmodus. */
  function syncFormLabels(): void {
    const direction = ctx.actions.movement();
    const active = activeFormDirection(direction);
    const nextTitle = formTitleLabel(direction, ctx.editing?.voucher_no ?? null);
    if (nextTitle !== ctx.lastFormTitle) {
      ctx.lastFormTitle = nextTitle;
      ctx.formTitle.textContent = nextTitle;
    }
    ctx.modeSwitch.hidden = ctx.editing !== null || ctx.splitting;
    ctx.modeSwitchUt.setAttribute('aria-pressed', active === 'ut' ? 'true' : 'false');
    ctx.modeSwitchInn.setAttribute('aria-pressed', active === 'inn' ? 'true' : 'false');
    if (!ctx.descriptionBox.disabled) {
      ctx.actions.applyDescriptionPlaceholder(descriptionPlaceholder(direction));
    }
    if (ctx.submit.getAttribute('aria-busy') !== 'true') {
      ctx.submit.textContent = idleLabel();
    }
    ctx.actions.syncAiFillButton();
  }

  /** Bytter mellom utgift og inntekt fra bryteren øverst i kortet. */
  function switchFormMode(picked: Direction): void {
    if (ctx.editing !== null || ctx.splitting) return;
    if (ctx.pendingDirectionReadingId !== null) {
      void ctx.actions.confirmDirection(picked);
      return;
    }
    const dir = currentDirection(ctx);
    if (activeFormDirection(dir) === picked && dir === picked) return;
    const radio = ctx.form.querySelector<HTMLInputElement>(
      `input[name="direction"][value="${picked}"]`,
    );
    if (radio === null) return;
    radio.checked = true;
    radio.dispatchEvent(new Event('change', { bubbles: true }));
  }

  ctx.modeSwitchUt.addEventListener('click', () => switchFormMode('ut'));
  ctx.modeSwitchInn.addEventListener('click', () => switchFormMode('inn'));

  el<HTMLButtonElement>('#cancel-edit-button').addEventListener('click', () => {
    if (submitting) return;
    endEdit();
    ctx.compactEditorOpened = false;
    ctx.actions.hideCompactCard();
    ctx.actions.closeSplit();
    ctx.form.reset();
    ctx.internalNoteInput.value = '';
    ctx.internalNoteDetails.open = false;
    ctx.actions.clearFile();
    ctx.actions.clearMarks();
    el<HTMLInputElement>('#date-input').value = todayIso();
    ctx.actions.fillTypes();
    ctx.actions.fillParties();
    syncFormLabels();
    setStatus(ctx.formStatus, '');
  });

  el<HTMLButtonElement>('#manual-entry').addEventListener('click', () => {
    hidePostedReceipt();
    ctx.actions.hideDirectionConfirm();
    ctx.actions.openCompactEditor(true);
  });

  async function refresh(freshId?: number): Promise<void> {
    const [rows, summary] = await Promise.all([
      ctx.actions.loadRegisterPage(false, freshId),
      getSummary(ctx.company.id),
    ]);
    if (summary.entry_count > 0) ctx.companyHasAnyEntries = true;
    ctx.actions.renderSummary(summary, rows);
  }

  ctx.form.addEventListener('change', (event) => {
    const target = event.target;
    if (target instanceof HTMLInputElement && target.name === 'direction') {
      ctx.touched.add('direction');
      ctx.directionConfirmed = ctx.lastSuggestion !== null;
      ctx.actions.hideDirectionConfirm();
      ctx.actions.fillTypes();
      ctx.actions.fillParties();
      syncFormLabels();
      // Both lists just changed under the proposal, so neither may keep
      // claiming to hold what the document said.
      ctx.actions.markField('type_code', null);
      ctx.actions.markField('tax_code', null);
      ctx.actions.markField('account_number', null);
      // And the bilag is read again with the user's answer, so the category,
      // the VAT code and the description come from the right side of the
      // ledger instead of being left for them to redo. A read already under
      // way is abandoned: `reads` drops its answer when it arrives. The
      // category list was just rebuilt for the new direction, so the category
      // is the read's to fill again rather than the user's.
      ctx.touched.delete('type_code');
      ctx.touched.delete('tax_code');
      ctx.touched.delete('account_number');
      ctx.byAnswer.clear();
      // The direction decides which categories exist, so an answer that chose
      // one was about the other side. A new read, because the category menu
      // the model was shown is the other side's too.
      ctx.answers = afterDirectionChange(ctx.answers);
      // And what was passed over was a question about the other side too.
      ctx.skipped.clear();
      if (ctx.chosen.length > 0 && ctx.lastSuggestion !== null) {
        // The user's own sentence is context; one the model is writing or
        // wrote is output, and is written again.
        void ctx.actions.readDocuments();
      }
    }
    // The amount question can also be answered in the amount field itself,
    // which is where somebody who knows the figure goes first. Taken as an
    // answer and not sent on, as under the question (`answerTyped`).
    if (
      target instanceof HTMLInputElement &&
      target.name === 'gross_amount' &&
      target.value.trim() !== ''
    ) {
      const question = ctx.asked.find((open) => open.key === AMOUNT_KEY);
      if (question !== undefined) {
        ctx.answers = remember(ctx.answers, {
          key: question.key,
          question: question.text,
          answer: target.value.trim(),
        });
        // The round moves on when this was the question on screen; when it is
        // a later one, `advance` steps over it on the way.
        if (!ctx.sending && ctx.round[ctx.at]?.key === AMOUNT_KEY) ctx.actions.advance();
      }
    }
    if (target === ctx.typeSelect) {
      // applyType resets the VAT code to the new type's default.
      ctx.actions.applyType();
      ctx.actions.markField('tax_code', null);
    }
    // A field the user has touched is no longer a proposal, and must stop
    // claiming to be one.
    if (target instanceof HTMLElement) {
      const field = target.closest<HTMLElement>('.field[data-field]');
      if (field !== null) {
        ctx.actions.markField(field.dataset.field ?? '', null);
        // And a later read of the same bilag leaves it alone. See `touched`.
        ctx.touched.add(field.dataset.field ?? '');
        ctx.byAnswer.delete(field.dataset.field ?? '');
      }
    }
    ctx.actions.syncAiFillButton();
    ctx.actions.refreshCompactCard();
  });

  /** Knappen sier hva den venter på, så et trykk aldri ser ut som et heng. */
  function busy(text: string): void {
    ctx.submit.disabled = true;
    ctx.submit.setAttribute('aria-busy', 'true');
    ctx.submit.textContent = text;
    ctx.actions.setCompactBusy(text);
  }

  function idle(): void {
    ctx.submit.disabled = false;
    ctx.submit.removeAttribute('aria-busy');
    syncFormLabels();
    ctx.actions.setCompactBusy(null);
  }

  function submitForm(): void {
    if (submitting || !canInCompany(ctx.company, 'ledger:write')) return;
    const bypassMissingBilag = ctx.bypassMissingBilagOnce;
    ctx.bypassMissingBilagOnce = false;

    const data = new FormData(ctx.form);
    // Captured before the form is reset, and every one of them: the bilag is
    // all of the documents, and archiving only the first would leave four of
    // five screenshots of a FINN purchase nowhere at all.
    const attaching = [...ctx.chosen];

    // Captured before the request, because the handler below ends edit mode.
    const edited = ctx.editing;
    const internalNote = ctx.internalNoteInput.value.trim() || null;
    const rawDescription = String(data.get('description') ?? '').trim() || describedByType(ctx);
    const values = {
      type_code: String(data.get('type_code') ?? ''),
      occurred_on: String(data.get('occurred_on') ?? ''),
      gross_amount: String(data.get('gross_amount') ?? ''),
      // Optional to the user, not to the ledger. A voucher has to say what it
      // concerns, so an empty box falls back to the category the user did
      // choose: "Varekjøp" beside a date and an amount is a real bilagstekst,
      // and it is what the register would have shown anyway. Refusing to post
      // instead would make "(valgfritt)" a label over a field that blocks you.
      description: rawDescription,
      tax_code: String(data.get('tax_code') ?? ''),
      vat_amount:
        !ctx.splitting && ctx.vatAmountInput.value.trim() !== ''
          ? (normaliseAmount(ctx.vatAmountInput.value) ?? ctx.vatAmountInput.value.trim())
          : null,
      payment_method: parsePaymentMethod(data.get('payment_method')),
      // Filled in below: the one choice that is not a row in the register has
      // to become one before the voucher can point at it.
      party_id: null as number | null,
      // Tom når typen ikke har noe alternativ: da fører backend til typens konto.
      account_number: String(data.get('account_number') ?? '') || null,
      dimension_value_ids: ctx.actions.chosenDimensions(ctx.dimensionFields),
      internal_note: internalNote,
      booking_context: null as ReturnType<typeof buildCashFlowBookingContext> | null,
    };
    // Et oppdelt bilag sendes som linjer. Det som ikke kan leses, sies før
    // noe sendes, i skjemaets egne ord: «linje 3» er lettere å finne enn et
    // felt i en liste fra serveren.
    const lines = ctx.splitting ? ctx.actions.compositeLines() : null;
    if (typeof lines === 'string') {
      setStatus(ctx.formStatus, lines);
      idle();
      return;
    }

    if (!bypassMissingBilag) {
      const check = missingBilagWarning({
        fileCount: attaching.length + (edited?.attachments.length ?? 0),
        typeCodes: lines !== null ? lines.map((line) => line.type_code) : [values.type_code],
        catalogueTypes: ctx.catalogue?.types ?? [],
        suggestion: ctx.lastSuggestion,
      });
      if (check.required) {
        ctx.actions.openMissingBilagDialog(
          check.message ?? DEFAULT_MISSING_BILAG_MESSAGE,
          'submit',
        );
        return;
      }
    }

    submitting = true;
    busy(submittingLabel(ctx.actions.movement(), ctx.editing !== null));
    hidePostedReceipt();
    setStatus(ctx.formStatus, '');
    const saving = ctx.actions.chosenParty().then((partyPk) => {
      values.party_id = partyPk;
      const bookingContext = buildCashFlowBookingContext({
        internalNote: ctx.internalNoteInput.value,
        userPromptText: ctx.userPromptText,
        lastSuggestion: ctx.lastSuggestion,
        answers: ctx.answers,
        asked: ctx.asked,
        skipped: ctx.skipped,
        touched: ctx.touched,
        byAnswer: ctx.byAnswer,
        bypassedMissingBilag: bypassMissingBilag,
        directionConfirmed: ctx.directionConfirmed,
        finalValues: {
          direction: currentDirection(ctx),
          type_code: values.type_code,
          tax_code: values.tax_code,
          account_number: values.account_number,
          gross_amount: values.gross_amount,
          occurred_on: values.occurred_on,
          description: values.description,
          party_id: partyPk,
          vat_amount: values.vat_amount,
          is_composite: lines !== null,
        },
      });
      values.booking_context = bookingContext ?? null;
      if (lines !== null) {
        const composite: CompositeEntry = {
          occurred_on: values.occurred_on,
          description: values.description,
          payment_method: values.payment_method,
          party_id: partyPk,
          internal_note: internalNote,
          booking_context: bookingContext ?? null,
          lines,
        };
        return edited === null
          ? recordComposite(ctx.company.id, composite)
          : editComposite(ctx.company.id, edited.id, composite);
      }
      return edited === null
        ? recordCashFlow(ctx.company.id, values)
        : editCashFlow(ctx.company.id, edited.id, values);
    });
    void saving
      .then(async (entry) => {
        // The entry is posted whether or not the documents stick; a failed
        // upload must therefore not read as a failed registration. Each is
        // attached on its own and a failure names the file, because "the
        // document was rejected" about six of them says nothing actionable.
        const count = attaching.length;
        const progress = (done: number): void => {
          busy(
            count === 1
              ? t('Laster opp dokumentet …', 'Uploading document …')
              : t(
                  `Laster opp dokumentene … ${done} av ${count}`,
                  `Uploading documents … ${done} of ${count}`,
                ),
          );
        };
        if (count > 0) progress(0);
        const results = await settleLimited(
          attaching,
          UPLOADS_AT_ONCE,
          (file) => uploadDocument(ctx.company.id, entry.id, file),
          progress,
        );
        const rejected = attaching
          .filter((_, index) => results[index]?.status === 'rejected')
          .map((file) => file.name);
        if (rejected.length > 0) {
          setStatus(
            ctx.formStatus,
            `Føringen er lagret, men disse dokumentene ble ikke lastet opp: ${rejected.join(', ')}. ` +
              'Legg dem ved på nytt fra registeret under.',
          );
        }
        const uploadedCount = count - rejected.length;
        showPostedReceipt(entry, {
          editedVoucherNo: edited?.voucher_no ?? null,
          uploadedCount,
        });
        endEdit();
        ctx.actions.closeSplit();
        ctx.form.reset();
        ctx.vatAmountInput.value = '';
        ctx.partialVatDetails.open = false;
        ctx.internalNoteInput.value = '';
        ctx.internalNoteDetails.open = false;
        ctx.actions.clearFile();
        ctx.descriptionBox.value = '';
        el<HTMLInputElement>('#date-input').value = todayIso();
        ctx.actions.fillTypes();
        ctx.actions.fillParties();
        ctx.actions.syncPaymentMethodGuard();
        ctx.actions.syncPartialVatVisibility();
        // Skjemaet lukker seg igjen etter en vellykket føring når KI-lesing er
        // tilgjengelig; på selvhostede installasjoner uten KI holdes feltene åpne.
        const keepManualOpen = !isKiAvailable();
        ctx.formFields.hidden = !keepManualOpen;
        ctx.manualRow.hidden = keepManualOpen;
        ctx.compactEditorOpened = false;
        ctx.actions.hideCompactCard();
        syncFormLabels();
        // Ledig før registeret er hentet: betalingen er ført, og neste bilag
        // skal ikke vente på at listen tegnes. Ikke i en `finally` heller, som
        // ville sluppet knappen løs midt i lesingen av et bilag som ble lagt
        // til i mellomtiden.
        submitting = false;
        idle();
        ctx.formCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
        // Egen feilmelding, fordi feilen under gjelder føringen. Et register
        // som ikke ble hentet, sa «Vi fikk ikke ført betalingen» om en betaling
        // som var ført, og det neste brukeren gjør da, er å føre den på nytt.
        await refresh(entry.id).catch(() => {
          setStatus(
            ctx.pageStatus,
            'Føringen er lagret, men registeret under ble ikke oppdatert. Last siden på nytt.',
          );
        });
      })
      .catch((error: unknown) => {
        setStatus(
          ctx.formStatus,
          error instanceof ApiError
            ? error.message
            : edited === null
              ? 'Vi fikk ikke ført betalingen.'
              : 'Vi fikk ikke lagret endringen. Den opprinnelige føringen står som før.',
        );
        submitting = false;
        idle();
      });
  }

  ctx.form.addEventListener('submit', (event) => {
    event.preventDefault();
    submitForm();
  });

  return {
    showPostedReceipt,
    hidePostedReceipt,
    beginEdit,
    endEdit,
    syncFormLabels,
    refresh,
    submitForm,
  };
}
