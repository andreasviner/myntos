/**
 * One-tap clarification option handler (`choose()`) for `/kontantstrom/`.
 *
 * Extracted from `ai_reading.ts` so every legal clarification action
 * (`action`, `account_number`, `collapse_composite`, `navigate_href`,
 * `restore_import_split`) can be unit-tested directly in Vitest without
 * booting the streaming reader.
 */

import type { SuggestionOption, SuggestionQuestion } from '../api';
import { t } from '../i18n';
import { safeInternalPath } from '../links';
import { remember } from '../questions';
import type { KontantstromActions, KontantstromContext } from './state';

/** Fields cleared when switching cleanly between composite split and single-line modes. */
const SPLIT_TRANSITION_FIELDS = [
  'type_code',
  'tax_code',
  'gross_amount',
  'account_number',
] as const;

export type QuestionChoiceContext = Pick<
  KontantstromContext,
  | 'answers'
  | 'splitting'
  | 'splitByAnswer'
  | 'typeSelect'
  | 'taxSelect'
  | 'accountSelect'
  | 'touched'
  | 'byAnswer'
  | 'unsent'
  | 'catalogue'
  | 'form'
> & {
  actions: Pick<
    KontantstromActions,
    | 'applyType'
    | 'markField'
    | 'syncPartialVatVisibility'
    | 'openSplit'
    | 'closeSplit'
    | 'fillTypes'
    | 'fillParties'
    | 'syncFormLabels'
  > & {
    syncRentVatPrompt?: KontantstromActions['syncRentVatPrompt'];
  };
};

export interface QuestionChoiceDeps {
  ctx: QuestionChoiceContext;
  advance: () => void;
  navigate?: (href: string) => void;
  /** Opens the file picker to attach missing page(s) and immediately re-read. */
  onAddPages?: () => void;
}

export interface DescriptionKeepState {
  chosenCount: number;
  descriptionValue: string;
  ownDescription: boolean;
  touchedDescription: boolean;
  writtenByAi: string;
  lastSuggestionDescription: string | null;
}

/**
 * Decide whether `#description-input` holds user-authored context (`forklaring`)
 * to preserve and send to KI, or AI-generated output that a fresh reading (such
 * as re-reading after adding page 2) must replace instead of echoing back.
 */
export function shouldKeepDescription(state: DescriptionKeepState): boolean {
  const trimmed = state.descriptionValue.trim();
  if (trimmed === '') return false;
  if (state.chosenCount === 0) return true;
  const aiWritten = state.writtenByAi.trim();
  if (aiWritten !== '' && trimmed === aiWritten) return false;
  if (
    !state.ownDescription &&
    !state.touchedDescription &&
    state.lastSuggestionDescription !== null &&
    trimmed === state.lastSuggestionDescription.trim()
  ) {
    return false;
  }
  return state.ownDescription;
}

function buildUploadIconSvg(): SVGSVGElement {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const path = document.createElementNS(ns, 'path');
  path.setAttribute(
    'd',
    'M12 16V4m0 0L7.5 8.5M12 4l4.5 4.5M4 15v3.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V15',
  );
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.9');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

/**
 * Build one 1-tap option button inside `#ask-options`, stamping `data-action`
 * and pairing `add_pages` with a crisp upload icon matching the dropzone.
 */
export function buildAskOptionButton(
  choice: SuggestionOption,
  onClick: () => void,
): HTMLButtonElement {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'ask-option';
  if (choice.action) button.dataset.action = choice.action;
  if (choice.action === 'add_pages') {
    button.append(buildUploadIconSvg(), document.createTextNode(choice.label));
  } else {
    button.textContent = choice.label;
  }
  button.addEventListener('click', onClick);
  return button;
}

function hasSelectOption(select: HTMLSelectElement, value: string): boolean {
  return [...select.options].some((opt) => opt.value === value);
}

function clearTransitionFields(ctx: QuestionChoiceContext): void {
  for (const field of SPLIT_TRANSITION_FIELDS) {
    ctx.touched.delete(field);
    ctx.byAnswer.delete(field);
    ctx.actions.markField(field, null);
  }
}

/**
 * Apply one 1-tap `SuggestionOption` press to the entry form and record the
 * answer (including `action`) for the follow-up round.
 */
export function applyQuestionChoice(
  deps: QuestionChoiceDeps,
  question: SuggestionQuestion,
  choice: SuggestionOption,
): void {
  const { ctx, advance } = deps;
  const navigate = deps.navigate ?? ((href: string) => window.location.assign(href));

  // Missing-page prompts (e.g. "Side 1 av 2") open the file picker without
  // recording an answer, marking unsent, or advancing the round. Cancelling
  // the OS dialog keeps the question calmly visible; picking page 2+ appends
  // it and triggers a fresh combined KI reading (which can ask again if a
  // 3-page document is still missing page 3).
  if (choice.action === 'add_pages') {
    deps.onAddPages?.();
    return;
  }

  // Always carry `action` on the remembered answer so deterministic backend
  // handlers can settle legal prompts without calling the LLM.
  ctx.answers = remember(ctx.answers, {
    key: question.key,
    question: question.text,
    answer: choice.label,
    action: choice.action ?? undefined,
  });

  // Safe site-relative redirect (e.g. '/leverandorfaktura/' or '/reise/').
  // Reject protocol-relative ('//...') and external URLs before assigning location.
  if (choice.navigate_href) {
    const safeHref = safeInternalPath(choice.navigate_href);
    if (safeHref !== null) navigate(safeHref);
    return;
  }

  // Restoring a 2-line import split lets the server supply the exact lines.
  // Clear single-line overrides beforehand so applySuggestion() opens the
  // returned 2-line composite voucher cleanly instead of opening empty rows.
  if (choice.action === 'restore_import_split') {
    clearTransitionFields(ctx);
    ctx.unsent = true;
    advance();
    return;
  }

  // Collapsing an AI-proposed composite split back to a single line closes
  // split mode and drops stale overrides before applying the option's values.
  if (choice.collapse_composite) {
    if (ctx.splitting) {
      ctx.actions.closeSplit();
    }
    clearTransitionFields(ctx);
  }

  const answerTag = t('Ditt svar', 'Your answer');

  if (!ctx.splitting && choice.type_code !== null) {
    let offered = hasSelectOption(ctx.typeSelect, choice.type_code);
    // An AI-proposed composite split skips populating the single-line category
    // dropdown; rebuild it from the option's direction when collapsing back.
    if (!offered && ctx.catalogue) {
      const catalogEntry = ctx.catalogue.types.find((entry) => entry.code === choice.type_code);
      if (catalogEntry !== undefined) {
        const radio = ctx.form.querySelector<HTMLInputElement>(
          `input[name="direction"][value="${catalogEntry.direction}"]`,
        );
        if (radio !== null) radio.checked = true;
        ctx.actions.fillTypes();
        ctx.actions.fillParties();
        ctx.actions.syncFormLabels();
        offered = hasSelectOption(ctx.typeSelect, choice.type_code);
      }
    }
    if (offered) {
      ctx.typeSelect.value = choice.type_code;
      ctx.actions.applyType();
      ctx.touched.add('type_code');
      ctx.byAnswer.add('type_code');
      ctx.actions.markField('type_code', answerTag);
      ctx.actions.markField('tax_code', null);
      ctx.actions.markField('account_number', null);
    }
  }

  if (!ctx.splitting && choice.tax_code !== null && hasSelectOption(ctx.taxSelect, choice.tax_code)) {
    ctx.taxSelect.value = choice.tax_code;
    ctx.touched.add('tax_code');
    ctx.byAnswer.add('tax_code');
    ctx.actions.markField('tax_code', answerTag);
    ctx.actions.syncPartialVatVisibility();
    ctx.actions.syncRentVatPrompt?.();
  }

  if (!ctx.splitting && choice.account_number) {
    if (hasSelectOption(ctx.accountSelect, choice.account_number)) {
      ctx.accountSelect.value = choice.account_number;
      ctx.touched.add('account_number');
      ctx.byAnswer.add('account_number');
      ctx.actions.markField('account_number', answerTag);
    }
  }

  if (!ctx.splitting && choice.split && !choice.collapse_composite) {
    ctx.splitByAnswer = true;
    ctx.actions.openSplit();
  }

  ctx.unsent = true;
  advance();
}
