import {
  ApiError,
  answerSuggestionStreaming,
  interpretDocumentStreaming,
  type Direction,
  type SuggestionOption,
  type SuggestionQuestion,
} from '../api';
import { normaliseAmount } from '../amount';
import { isDuplicateVoucherWarningLine as isDuplicateWarningLine } from '../voucher-ref';
import { activeFormDirection } from '../cashflow-form';
import { el, setStatus, show } from '../dom';
import { isKiAvailable } from '../features';
import { t } from '../i18n';
import { forwardFilesToInput, pastedFiles } from '../kiinput';
import { mountInlineThinking, type LiveThinkingController } from '../kithinking';
import { countLabel, howToAnswer, nextLabel, remember, stillOpen } from '../questions';
import {
  applyQuestionChoice,
  buildAskOptionButton,
  shouldKeepDescription,
} from './question_choice';
import {
  currentDirection,
  resetReadingIndicators,
  setReadingProgress,
  type KontantstromContext,
} from './state';

/**
 * Why a follow-up is sent, which decides where the page says it is waiting.
 *
 * The round's answers wait in the question box, where they were given.
 * Anything else waits in the reading line under the files: an edit to the
 * description used to put «Oppdaterer forslaget med svaret ditt» in the
 * question box and hide the question somebody was about to answer, and to
 * them it looked like the box had answered itself (2026-10-17).
 */
type FollowUp = 'answers' | 'description' | 'again';

const WAITING: Record<FollowUp, string> = {
  answers: 'Oppdaterer forslaget med svarene dine …',
  description: 'Oppdaterer forslaget med beskrivelsen din …',
  again: 'Sender svarene dine til den nye lesingen …',
};

export interface AiReadingController {
  offerQuestions(questions: SuggestionQuestion[]): void;
  dropQuestions(): void;
  cancelReading(): void;
  advance(): void;
  confirmDirection(picked: Direction): Promise<void>;
  readDocuments(options?: { keepDescription?: boolean; bekreftetRetning?: boolean }): Promise<void>;
}

export function createAiReading(ctx: KontantstromContext): AiReadingController {
  let activeThinking: LiveThinkingController | null = null;
  let thinkingHost: HTMLDivElement | null = null;

  function ensureThinkingHost(): HTMLDivElement {
    if (thinkingHost === null) {
      thinkingHost = document.createElement('div');
      thinkingHost.className = 'kontantstrom-ki-thinking';
      thinkingHost.hidden = true;
      ctx.reading.insertAdjacentElement('afterend', thinkingHost);
    }
    return thinkingHost;
  }

  function startThinking(initialLabel: string, hasAttachments: boolean): LiveThinkingController {
    activeThinking?.stop();
    const host = ensureThinkingHost();
    const ctrl = mountInlineThinking(host, {
      initialLabel,
      hasAttachments,
      mode: 'pipeline',
    });
    activeThinking = ctrl;
    // Keep the legacy spinner bar hidden while the unified thinking block is active.
    ctx.reading.hidden = true;
    return ctrl;
  }

  function clearThinking(): void {
    activeThinking?.stop();
    activeThinking = null;
    if (thinkingHost !== null) {
      thinkingHost.replaceChildren();
      show(thinkingHost, false);
    }
  }

  /**
   * Take the questions a proposal asks.
   *
   * A round under way keeps its own (see `round`). Otherwise what is still
   * open starts the next round, and nothing open closes the box.
   */
  function offerQuestions(questions: SuggestionQuestion[]): void {
    ctx.asked = questions;
    if (ctx.at >= ctx.round.length) {
      ctx.before += ctx.round.length;
      ctx.round = stillOpen(questions, ctx.answers, ctx.skipped);
      ctx.at = 0;
    }
    showQuestion();
  }

  function keepCurrentDescription(): boolean {
    return shouldKeepDescription({
      chosenCount: ctx.chosen.length,
      descriptionValue: ctx.descriptionBox.value,
      ownDescription: ctx.ownDescription,
      touchedDescription: ctx.touched.has('description'),
      writtenByAi: ctx.written,
      lastSuggestionDescription: ctx.lastSuggestion?.description ?? null,
    });
  }

  /** Forget the questions: the bilag is being read anew, or is gone. */
  function dropQuestions(): void {
    ctx.asked = [];
    ctx.round = [];
    ctx.at = 0;
    ctx.before = 0;
    ctx.unsent = false;
    ctx.sending = false;
    ctx.pendingAddPagesReread = false;
    ctx.askStatus.hidden = true;
    showQuestion();
  }

  /**
   * Abort any in-flight AI reading or follow-up so removing/clearing files
   * stops the live thinking block and discards late responses.
   */
  function cancelReading(): void {
    ctx.reads += 1;
    clearThinking();
    ctx.sending = false;
    ctx.askStatus.hidden = true;
    ctx.reading.hidden = true;
    resetReadingIndicators(ctx);
    ctx.submit.disabled = false;
    ctx.actions.syncAiFillButton(false);
    ctx.actions.describing(false);
    ctx.actions.refreshCompactCard();
  }

  /** Focus where the question on screen is answered: its first button, or the line. */
  function focusAnswer(): void {
    const first = ctx.askOptions.hidden ? ctx.askInput : ctx.askOptions.querySelector('button');
    first?.focus();
  }

  /**
   * Show the question on screen, with its answer right under it: buttons when
   * it names its answers, a line to write in when it does not.
   */
  function showQuestion(): void {
    const question = ctx.sending ? null : (ctx.round[ctx.at] ?? null);
    // Whoever was answering goes on answering: focus follows to the next
    // question, but only from inside the box, so a proposal arriving while
    // the person is in the date field does not pull them away from it.
    const answering = ctx.askBox.contains(document.activeElement);
    ctx.askTurn.hidden = question === null;
    ctx.askBox.hidden = question === null && ctx.askStatus.hidden;
    // The control that was answered with is hidden now, and a hidden element
    // takes focus with it to nowhere. The box holds it until the next question.
    if (answering && ctx.askTurn.hidden && !ctx.askBox.hidden) {
      ctx.askBox.focus({ preventScroll: true });
    }
    if (question === null) {
      ctx.shown = null;
      if (!ctx.sending && !ctx.aiFillBusy && ctx.lastSuggestion !== null) {
        ctx.actions.syncCompactCard();
      } else {
        ctx.actions.refreshCompactCard();
      }
      return;
    }
    const way = howToAnswer(question);
    ctx.askCount.textContent = countLabel(ctx.before, ctx.at, ctx.round.length);
    ctx.askSend.textContent = nextLabel(ctx.at, ctx.round.length, ctx.unsent || way !== 'amount');
    const fresh = question !== ctx.shown;
    if (fresh) {
      ctx.shown = question;
      ctx.askSource.hidden = !question.asked_by_model;
      ctx.askText.textContent = question.text;
      ctx.askOptions.replaceChildren(
        ...question.options.map((choice) =>
          buildAskOptionButton(choice, () => choose(question, choice)),
        ),
      );
      ctx.askOptions.hidden = way !== 'options';
      // A question with buttons has a line too, behind «Skriv et annet svar»:
      // the buttons are the likely answers, not the only ones.
      ctx.askReply.hidden = way === 'options';
      ctx.askOther.hidden = way !== 'options';
      ctx.askInput.value = '';
      ctx.askInput.setCustomValidity('');
      ctx.askInput.inputMode = way === 'amount' ? 'decimal' : 'text';
      ctx.askInput.placeholder =
        way === 'amount' ? 'Beløpet i kroner, for eksempel 1 250,00' : 'Skriv svaret ditt';
    }
    if (answering && (fresh || document.activeElement === ctx.askBox)) focusAnswer();
    ctx.actions.refreshCompactCard();
  }

  /**
   * On to the next question, and after the last, the round's answers go to
   * the model together.
   *
   * One by one was tried first: the model's reply to the first answer could
   * settle the second question, and «Spørsmål 2 av 2» then never came.
   */
  function advance(): void {
    ctx.pendingAddPagesReread = false;
    ctx.at += 1;
    // Past a question answered some other way meanwhile: the amount, typed
    // into its own field.
    const answered = new Set(ctx.answers.map((answer) => answer.key));
    while (ctx.at < ctx.round.length && answered.has(ctx.round[ctx.at]?.key ?? null)) ctx.at += 1;
    if (ctx.at >= ctx.round.length && ctx.unsent) {
      void continueReading('answers');
      return;
    }
    showQuestion();
  }

  /**
   * One press on an answer.
   *
   * An answer that means a value sets the field at once, as the person's own
   * choice: the follow-up then has nothing to overrule it with (`touched`).
   * Either way the answer goes to the model with the round's others, and the
   * model writes the description again with them and may settle what the
   * press could not.
   */
  function choose(question: SuggestionQuestion, choice: SuggestionOption): void {
    if (choice.action !== 'add_pages') {
      ctx.pendingAddPagesReread = false;
    }
    applyQuestionChoice(
      {
        ctx,
        advance,
        onAddPages: () => {
          ctx.pendingAddPagesReread = true;
          ctx.fileInput.value = '';
          ctx.fileInput.click();
        },
      },
      question,
      choice,
    );
  }

  /**
   * An answer written under the question, given with «Neste», «Send svar» or Enter.
   *
   * Words go to the model. A number for the amount question goes in the
   * amount field and no further: what the account was charged is a figure the
   * model has no use for, but it must not be asked for again.
   */
  function answerTyped(): void {
    const question = ctx.shown;
    if (question === null) return;
    const typed = ctx.askInput.value.trim();
    if (typed === '') {
      ctx.askInput.focus();
      return;
    }
    if (howToAnswer(question) === 'amount') {
      const amount = normaliseAmount(typed);
      if (amount === null || Number(amount) <= 0) {
        ctx.askInput.setCustomValidity(
          t(
            'Skriv beløpet i kroner, for eksempel 1 250,00.',
            'Enter the amount in NOK, for example 1,250.00.',
          ),
        );
        ctx.askInput.reportValidity();
        return;
      }
      const field = ctx.form.querySelector<HTMLInputElement>('input[name="gross_amount"]');
      if (!ctx.splitting && field !== null) {
        field.value = amount;
        ctx.touched.add('gross_amount');
        ctx.byAnswer.add('gross_amount');
        ctx.actions.markField('gross_amount', t('Ditt svar', 'Your answer'));
      }
      ctx.answers = remember(ctx.answers, {
        key: question.key,
        question: question.text,
        answer: amount,
      });
      advance();
      return;
    }
    ctx.answers = remember(ctx.answers, {
      key: question.key,
      question: question.text,
      answer: typed,
    });
    ctx.unsent = true;
    advance();
  }

  ctx.askSend.addEventListener('click', answerTyped);
  ctx.askInput.addEventListener('keydown', (event) => {
    // Enter is «Neste», not «Registrer betaling»: the line sits inside the
    // payment form, and the browser would otherwise submit that.
    if (event.key !== 'Enter' || event.isComposing) return;
    event.preventDefault();
    answerTyped();
  });
  ctx.askInput.addEventListener('input', () => ctx.askInput.setCustomValidity(''));
  ctx.askInput.addEventListener('paste', (event) => {
    const images = pastedFiles(event.clipboardData);
    if (images.length === 0) return;
    event.preventDefault();
    forwardFilesToInput(ctx.fileInput, images);
  });
  ctx.askOther.addEventListener('click', () => {
    ctx.askOther.hidden = true;
    ctx.askReply.hidden = false;
    ctx.askInput.focus();
  });
  el<HTMLButtonElement>('#ask-skip').addEventListener('click', () => {
    if (ctx.shown === null) return;
    ctx.skipped.add(ctx.shown.key);
    advance();
  });

  /**
   * Send the answers, and put the proposal that comes back into the form.
   *
   * A follow-up to the reading, not a new one: nothing is uploaded and the
   * model is asked about what it already read, so this is seconds where a read
   * of screenshots is a minute. Every answer given so far goes, whatever the
   * reason. With no reading to continue (KI is off, or the reading is gone)
   * the bilag is read again instead, and `readDocuments` sends the answers on
   * to the new reading when it has them.
   */
  async function continueReading(why: FollowUp): Promise<void> {
    if (ctx.readingId === null) {
      if (ctx.chosen.length > 0 || ctx.descriptionBox.value.trim() !== '') await readDocuments();
      return;
    }
    ctx.reads += 1;
    const read = ctx.reads;
    const keepDescription = keepCurrentDescription();
    // What the model is getting, so leaving the box unchanged sends nothing.
    if (keepDescription) ctx.readWith = ctx.descriptionBox.value;
    else ctx.actions.describing(true);
    ctx.unsent = false;
    if (why === 'answers') {
      ctx.sending = true;
      ctx.askStatus.textContent = WAITING.answers;
      ctx.askStatus.hidden = false;
    } else {
      resetReadingIndicators(ctx);
      ctx.readingText.textContent = WAITING[why];
    }
    const thinking = startThinking(WAITING[why], ctx.chosen.length > 0);
    showQuestion();
    ctx.submit.disabled = true;
    ctx.actions.syncAiFillButton(true);
    try {
      const level = ctx.ki.level('bilag');
      const suggestion = await answerSuggestionStreaming(
        ctx.company.id,
        ctx.readingId,
        {
          answers: ctx.answers,
          forklaring: keepDescription ? ctx.descriptionBox.value : undefined,
          niva: level,
        },
        {
          onStatus: (status) => {
            if (read !== ctx.reads) return;
            thinking.pushStatus(status);
          },
          onThinking: (piece) => {
            if (read !== ctx.reads) return;
            thinking.appendThinking(piece);
          },
        },
      );
      ctx.ki.answered(level, suggestion.ki_level);
      if (read !== ctx.reads) return;
      const done = thinking.finish();
      if (!done.hasThinking && done.steps.length === 0) clearThinking();
      ctx.actions.applySuggestion(suggestion, { keepDescription });
      ctx.sending = false;
      ctx.askStatus.hidden = true;
      offerQuestions(suggestion.questions);
      ctx.actions.syncCompactCard();
    } catch (error: unknown) {
      if (read !== ctx.reads) return;
      clearThinking();
      if (error instanceof ApiError && error.code === 'reading_not_found') {
        // Borte etter ti minutter, eller fordi KI ble slått av. Bilaget leses
        // på nytt, og svarene følger med til den nye lesingen.
        ctx.readingId = null;
        if (ctx.chosen.length > 0 || ctx.descriptionBox.value.trim() !== '') {
          void readDocuments({ keepDescription });
        }
        return;
      }
      // The model never had them, so the end of the next round sends them.
      ctx.unsent = true;
      setStatus(
        ctx.formStatus,
        error instanceof ApiError
          ? `Vi fikk ikke oppdatert forslaget: ${error.message}`
          : 'Vi fikk ikke oppdatert forslaget. Sjekk feltene selv.',
      );
    } finally {
      // Only the newest follow-up owns the statuses. A newer one carries
      // every answer this one did, so this one's waiting is over either way.
      if (read === ctx.reads) {
        ctx.sending = false;
        ctx.askStatus.hidden = true;
        ctx.reading.hidden = true;
        ctx.submit.disabled = false;
        ctx.actions.syncAiFillButton(false);
        ctx.actions.describing(false);
        showQuestion();
      }
    }
  }

  async function confirmDirection(picked: Direction): Promise<void> {
    const pendingId = ctx.pendingDirectionReadingId;
    ctx.actions.hideDirectionConfirm();
    const radio = ctx.form.querySelector<HTMLInputElement>(
      `input[name="direction"][value="${picked}"]`,
    );
    if (radio !== null) radio.checked = true;
    ctx.touched.add('direction');
    ctx.directionConfirmed = true;
    ctx.actions.fillTypes();
    ctx.actions.fillParties();
    ctx.actions.syncFormLabels();

    const isTextOnly = ctx.chosen.length === 0;
    const keepDescription = keepCurrentDescription();

    if (pendingId === null) {
      await readDocuments({ keepDescription, bekreftetRetning: true });
      return;
    }

    ctx.reads += 1;
    const read = ctx.reads;
    const previousAiDescription = !keepDescription ? ctx.descriptionBox.value : '';
    if (!keepDescription) {
      ctx.written = '';
      ctx.descriptionBox.value = '';
      ctx.actions.describing(true);
    } else {
      ctx.readWith = ctx.descriptionBox.value;
    }
    resetReadingIndicators(ctx);
    const confirmOpening = isTextOnly
      ? t(
          'Tolker beskrivelsen og velger kategori …',
          'Interpreting description and choosing category …',
        )
      : t('Velger kategori og fyller ut feltene …', 'Choosing category and filling in fields …');
    ctx.readingText.textContent = confirmOpening;
    const thinking = startThinking(confirmOpening, !isTextOnly);
    ctx.submit.disabled = true;
    ctx.actions.syncAiFillButton(true);
    setStatus(ctx.formStatus, '');
    dropQuestions();
    const level = ctx.ki.level('bilag');
    try {
      const suggestion = await answerSuggestionStreaming(
        ctx.company.id,
        pendingId,
        {
          answers: [],
          forklaring: keepDescription ? ctx.descriptionBox.value : undefined,
          niva: level,
          retning: picked,
        },
        {
          onStatus: (status) => {
            if (read !== ctx.reads) return;
            thinking.pushStatus(status);
          },
          onThinking: (piece) => {
            if (read !== ctx.reads) return;
            thinking.appendThinking(piece);
          },
        },
      );
      ctx.ki.answered(level, suggestion.ki_level);
      if (read !== ctx.reads) return;
      const done = thinking.finish();
      if (!done.hasThinking && done.steps.length === 0) clearThinking();
      ctx.actions.applySuggestion(suggestion, { keepDescription });
      ctx.actions.markUnread(suggestion);
      ctx.readingId = suggestion.reading_id;
      offerQuestions(suggestion.questions);
      ctx.actions.syncCompactCard();
    } catch (error: unknown) {
      if (read !== ctx.reads) return;
      clearThinking();
      if (!keepDescription && ctx.descriptionBox.value === '' && previousAiDescription !== '') {
        ctx.descriptionBox.value = previousAiDescription;
        ctx.written = previousAiDescription;
      }
      if (error instanceof ApiError && error.code === 'reading_not_found') {
        void readDocuments({ keepDescription, bekreftetRetning: true });
        return;
      }
      ctx.actions.revealFields();
      setStatus(
        ctx.formStatus,
        error instanceof ApiError
          ? `Vi fikk ikke lest bilaget: ${error.message} Fyll ut skjemaet selv.`
          : 'Vi fikk ikke lest bilaget. Fyll ut skjemaet selv.',
      );
    } finally {
      if (read === ctx.reads) {
        ctx.reading.hidden = true;
        resetReadingIndicators(ctx);
        ctx.submit.disabled = false;
        ctx.actions.syncAiFillButton(false);
        ctx.actions.describing(false);
        ctx.actions.refreshCompactCard();
      }
    }
  }

  ctx.directionConfirmInn.addEventListener('click', () => {
    void confirmDirection('inn');
  });
  ctx.directionConfirmUt.addEventListener('click', () => {
    void confirmDirection('ut');
  });

  /**
   * Hand the whole bilag to the backend and let it fill the form in.
   *
   * `keepDescription` says the sentence in the box is an input rather than an
   * output: it is sent to the model as context and left alone afterwards. That
   * is obviously right when the read was caused by the user editing it, and it
   * defaults to the same thing whenever the box holds anything the model did
   * not write itself: text typed before a file was even chosen, or an answer
   * to a question, both of which would otherwise be overwritten by the reply
   * they were meant to inform. `ownDescription` says which it is.
   *
   * A read starts a new reading on the server, which the proposal names. Any
   * answers already given on this bilag are sent on to it straight away, so a
   * reading read again (a file added, the direction turned, the old reading
   * gone) is answered as the one before it was.
   */
  async function readDocuments({
    keepDescription = keepCurrentDescription(),
    bekreftetRetning = ctx.directionConfirmed,
  } = {}): Promise<void> {
    if (!isKiAvailable()) {
      // Selvhostet uten myntos-ki: legg ved filene stille og åpne feltene for
      // manuell utfylling uten å kalle /cashflow/forslag/strom (som gir 404).
      ctx.actions.showFiles();
      ctx.actions.revealFields();
      return;
    }
    const typedText = ctx.descriptionBox.value.trim();
    const isTextOnly = ctx.chosen.length === 0;
    if (isTextOnly && typedText === '') return;
    if ((isTextOnly || keepDescription) && typedText !== '') {
      ctx.userPromptText = typedText;
    }
    ctx.reads += 1;
    const read = ctx.reads;
    ctx.readingId = null;
    ctx.lastWarnedReadingKey = null;
    ctx.actions.hideDirectionConfirm();
    const effectiveKeep = isTextOnly ? true : keepDescription;
    const previousAiDescription = !effectiveKeep ? ctx.descriptionBox.value : '';
    if (!effectiveKeep) {
      ctx.written = '';
      ctx.descriptionBox.value = '';
      ctx.actions.describing(true);
    } else {
      ctx.readWith = ctx.descriptionBox.value;
    }
    ctx.actions.showFiles();
    resetReadingIndicators(ctx);
    const imageCount = ctx.chosen.filter((file) => file.type.startsWith('image/')).length;
    const openingLabel = isTextOnly
      ? t('Tolker beskrivelsen …', 'Interpreting description …')
      : ctx.chosen.length === 1
        ? imageCount === 1
          ? t('Leser tekst fra bildet …', 'Reading text from image …')
          : t('Leser tekst fra PDF …', 'Reading PDF text …')
        : imageCount === ctx.chosen.length
          ? t(
              `Leser tekst fra ${ctx.chosen.length} bilder …`,
              `Reading text from ${ctx.chosen.length} images …`,
            )
          : t(
              `Leser tekst fra ${ctx.chosen.length} dokumenter …`,
              `Reading text from ${ctx.chosen.length} documents …`,
            );
    ctx.readingText.textContent = openingLabel;
    const thinking = startThinking(openingLabel, !isTextOnly);
    ctx.submit.disabled = true;
    ctx.actions.syncAiFillButton(true);
    setStatus(ctx.formStatus, '');
    dropQuestions();
    // Feltene forblir sammenslått mens modellen tenker, og åpnes først når
    // forslaget er klart (eller hvis lesingen feiler). Send alltid aktiv
    // retning for siden (inntekt eller utgift), slik at modellen aldri kan
    // bytte retning stille uten å vise bekreftelsesboksen til brukeren først.
    const retning = activeFormDirection(currentDirection(ctx));
    const niva = ctx.ki.level('bilag');
    try {
      const suggestion = await interpretDocumentStreaming(
        ctx.company.id,
        ctx.chosen,
        effectiveKeep ? ctx.descriptionBox.value : undefined,
        {
          retning,
          bekreftetRetning,
          niva,
          onDocuments: (documents) => {
            if (read !== ctx.reads) return;
            ctx.actions.markRead(documents);
          },
          onStatus: (status) => {
            if (read !== ctx.reads) return;
            thinking.pushStatus(status);
            if (status.melding) ctx.readingText.textContent = status.melding;
            setReadingProgress(ctx, status.steg, status.totalt);
          },
          onThinking: (piece) => {
            if (read !== ctx.reads) return;
            thinking.appendThinking(piece);
          },
          onNotice: (message) => {
            if (read !== ctx.reads) return;
            ctx.readingHint.textContent = message;
            ctx.readingHint.hidden = false;
          },
          onDescription: (piece) => {
            if (read !== ctx.reads || effectiveKeep) return;
            if (ctx.written === '') {
              const descLabel = t(
                'Skriver beskrivelse og fullfører forslaget …',
                'Writing description and finishing proposal …',
              );
              thinking.setPhase('tenker', descLabel);
              thinking.setProgress();
              ctx.readingText.textContent = descLabel;
              setReadingProgress(ctx);
            }
            ctx.actions.describing(false);
            ctx.written += piece;
            ctx.descriptionBox.value = ctx.written;
            ctx.ownDescription = false;
            ctx.actions.markField('description', 'Skriver …', 'ki');
          },
        },
      );
      ctx.ki.answered(niva, suggestion.ki_level);
      if (read !== ctx.reads) return;
      const done = thinking.finish();
      if (!done.hasThinking && done.steps.length === 0) clearThinking();
      if (suggestion.needs_direction_confirmation && ctx.actions.showDirectionConfirm(suggestion)) {
        ctx.actions.markUnread(suggestion);
        if (suggestion.duplicate_attachments && suggestion.duplicate_attachments.length > 0) {
          ctx.actions.mergeDuplicateMatches(suggestion.duplicate_attachments);
        }
        const pendingNotes = suggestion.warnings.filter(
          (warning) =>
            ctx.duplicateGroups.length === 0 ||
            !isDuplicateWarningLine(warning, ctx.duplicateMatches),
        );
        ctx.warningList.replaceChildren();
        for (const warning of pendingNotes) {
          const item = document.createElement('li');
          item.textContent = warning;
          ctx.warningList.append(item);
        }
        ctx.warningList.hidden = pendingNotes.length === 0;
        return;
      }
      ctx.actions.applySuggestion(suggestion, { keepDescription: effectiveKeep });
      ctx.actions.markUnread(suggestion);
      ctx.readingId = suggestion.reading_id;
      offerQuestions(suggestion.questions);
      ctx.actions.syncCompactCard();
      if (ctx.answers.length > 0 && ctx.readingId !== null) {
        queueMicrotask(() => void continueReading('again'));
      }
    } catch (error: unknown) {
      if (read !== ctx.reads) return;
      clearThinking();
      if (!effectiveKeep && ctx.descriptionBox.value === '' && previousAiDescription !== '') {
        ctx.descriptionBox.value = previousAiDescription;
        ctx.written = previousAiDescription;
      }
      ctx.actions.revealFields();
      setStatus(
        ctx.formStatus,
        error instanceof ApiError
          ? `Vi fikk ikke lest bilaget: ${error.message} Fyll ut skjemaet selv.`
          : 'Vi fikk ikke lest bilaget. Fyll ut skjemaet selv.',
      );
      if (error instanceof ApiError && (error.status === 415 || error.status === 413)) {
        ctx.actions.clearFile();
      }
    } finally {
      if (read === ctx.reads) {
        ctx.reading.hidden = true;
        resetReadingIndicators(ctx);
        ctx.submit.disabled = false;
        ctx.actions.syncAiFillButton(false);
        ctx.actions.describing(false);
        ctx.actions.refreshCompactCard();
      }
    }
  }

  /**
   * Whether the box holds a sentence of the person's own that the model has
   * not had yet. Used when pressing «Oppdater» on an existing server reading
   * so we send a fast follow-up (`continueReading`) instead of re-uploading
   * and re-OCR'ing screenshots.
   */
  function newSentence(): boolean {
    const typed = ctx.descriptionBox.value.trim();
    return (
      ctx.ownDescription &&
      ctx.chosen.length > 0 &&
      typed !== '' &&
      typed !== ctx.readWith.trim()
    );
  }

  /** Kjører KI-utfylling eller oppdatering på de valgte filene og/eller beskrivelsen. */
  function runAiFill(): void {
    if (ctx.aiFillBtn.disabled) return;
    ctx.actions.hidePostedReceipt();
    if (ctx.chosen.length === 0 && ctx.descriptionBox.value.trim() !== '') {
      ctx.ownDescription = true;
      void readDocuments({ keepDescription: true });
      return;
    }
    if (ctx.chosen.length > 0) {
      if (ctx.readingId !== null && newSentence()) {
        ctx.readWith = ctx.descriptionBox.value;
        ctx.userPromptText = ctx.descriptionBox.value.trim();
        void continueReading('description');
        return;
      }
      void readDocuments();
    }
  }

  ctx.descriptionBox.addEventListener('input', () => {
    const trimmed = ctx.descriptionBox.value.trim();
    const aiWritten = ctx.written.trim();
    ctx.ownDescription = trimmed !== '' && (aiWritten === '' || trimmed !== aiWritten);
    if (!ctx.ownDescription) ctx.touched.delete('description');
    if (ctx.lastSuggestion === null) {
      ctx.directionConfirmed = false;
      ctx.actions.hideDirectionConfirm();
    }
    ctx.actions.syncAiFillButton();
  });
  ctx.descriptionBox.addEventListener('keydown', (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && !event.isComposing) {
      event.preventDefault();
      runAiFill();
    }
  });
  ctx.aiFillBtn.addEventListener('click', runAiFill);

  return {
    offerQuestions,
    dropQuestions,
    cancelReading,
    advance,
    confirmDirection,
    readDocuments,
  };
}
