/**
 * Pure builder for structured internal booking provenance on `/kontantstrom/`.
 *
 * Strictly separates:
 * - `human_note`: explicit internal memo typed in «Internt notat»
 * - `user_prompt`: user-authored description/prompt text before KI rewrote it
 * - `ki_note`: KI's own summary/warnings shown during booking
 * - `choices`: every answered/skipped clarifying question and bypass decision
 * - `was_manually_edited` / `edited_fields` / `ki_overrides`: field-level diffs
 *   against KI's proposal so Analyse and KI-revisor can distinguish deliberate
 *   overrides from untouched AI defaults.
 */

import type {
  BookingContextChoice,
  BookingContextPayload,
  BookingFieldOverride,
  Direction,
  InvoiceSuggestion,
  SuggestionAnswer,
  SuggestionQuestion,
} from '../api';

export interface CashFlowContextInput {
  internalNote: string;
  userPromptText: string;
  lastSuggestion: InvoiceSuggestion | null;
  answers: readonly SuggestionAnswer[];
  asked: readonly SuggestionQuestion[];
  skipped: ReadonlySet<string>;
  touched: ReadonlySet<string>;
  byAnswer: ReadonlySet<string>;
  bypassedMissingBilag: boolean;
  directionConfirmed: boolean;
  finalValues: {
    direction: Direction | null;
    type_code: string;
    tax_code: string;
    account_number: string | null;
    gross_amount: string;
    occurred_on: string;
    description: string;
    party_id: number | null;
    vat_amount: string | null;
    is_composite: boolean;
  };
}

function cleanStr(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
}

function normaliseNum(value: string | null | undefined): string | null {
  const cleaned = cleanStr(value);
  if (cleaned === null) return null;
  const parsed = Number(cleaned.replace(/\s+/g, '').replace(',', '.'));
  return Number.isFinite(parsed) ? parsed.toFixed(2) : cleaned;
}

function buildKiNote(
  suggestion: InvoiceSuggestion,
  finalDescription: string,
): string | null {
  const parts: string[] = [];
  const suggestedDesc = cleanStr(suggestion.description);
  if (suggestedDesc !== null && suggestedDesc !== cleanStr(finalDescription)) {
    parts.push(`KI-forslag til beskrivelse: ${suggestedDesc}`);
  }
  const seen = new Set<string>();
  for (const note of suggestion.notes ?? []) {
    const title = cleanStr(note.title);
    const body = cleanStr(note.body);
    const line = title && body ? `${title}: ${body}` : (title ?? body);
    if (line && !seen.has(line)) {
      seen.add(line);
      parts.push(`[${note.code}] ${line}`);
    }
  }
  if (parts.length <= 1) {
    for (const warning of suggestion.warnings ?? []) {
      const cleaned = cleanStr(warning);
      if (cleaned && !seen.has(cleaned)) {
        seen.add(cleaned);
        parts.push(cleaned);
      }
    }
  }
  const joined = parts.join('\n').trim();
  return joined === '' ? null : joined.slice(0, 2000);
}

export function buildCashFlowBookingContext(
  input: CashFlowContextInput,
): BookingContextPayload | undefined {
  const humanNote = cleanStr(input.internalNote);
  const promptText = cleanStr(input.userPromptText);
  const finalDesc = cleanStr(input.finalValues.description);
  const userPrompt = promptText !== null && promptText !== finalDesc ? promptText : null;

  const suggestion = input.lastSuggestion;
  const choices: BookingContextChoice[] = [];
  const askedByKey = new Map<string, SuggestionQuestion>();
  for (const q of input.asked) {
    askedByKey.set(q.key, q);
  }

  for (const ans of input.answers) {
    const questionObj = ans.key ? askedByKey.get(ans.key) : undefined;
    const matchedOption =
      questionObj?.options.some(
        (opt) =>
          (ans.action !== undefined && opt.action === ans.action) || opt.label === ans.answer,
      ) ?? false;
    choices.push({
      key: ans.key || 'ki',
      question: ans.question,
      answer: ans.answer,
      action: ans.action ?? null,
      kind: ans.action || matchedOption ? 'option' : 'free_text',
    });
  }

  for (const skippedKey of input.skipped) {
    const q = askedByKey.get(skippedKey);
    choices.push({
      key: skippedKey,
      question: q?.text ?? skippedKey,
      answer: null,
      action: 'skip',
      kind: 'skipped',
    });
  }

  if (input.directionConfirmed && input.finalValues.direction !== null) {
    choices.push({
      key: 'direction_confirm',
      question: 'Bekreft retning',
      answer: input.finalValues.direction === 'inn' ? 'Inntekt (penger inn)' : 'Utgift (penger ut)',
      action: input.finalValues.direction,
      kind: 'option',
    });
  }

  if (input.bypassedMissingBilag) {
    choices.push({
      key: 'missing_bilag_bypass',
      question: 'Manglende bilag ved bokføring',
      answer: 'Ført uten bilag',
      action: 'bypass_missing_bilag',
      kind: 'bypass',
    });
  }

  const editedFields: string[] = [];
  const kiOverrides: Record<string, BookingFieldOverride> = {};

  if (suggestion !== null) {
    for (const field of input.touched) {
      // Fields set purely via a 1-tap clarification answer are already recorded in `choices`.
      if (!input.byAnswer.has(field) && !editedFields.includes(field)) {
        editedFields.push(field);
      }
    }

    const compareField = (
      field: string,
      proposed: string | null | undefined,
      chosen: string | null | undefined,
      isAmount = false,
    ): void => {
      const p = isAmount ? normaliseNum(proposed) : cleanStr(proposed);
      const c = isAmount ? normaliseNum(chosen) : cleanStr(chosen);
      if (p !== null && c !== null && p !== c) {
        kiOverrides[field] = { proposed: p, chosen: c };
        if (!editedFields.includes(field) && !input.byAnswer.has(field)) {
          editedFields.push(field);
        }
      }
    };

    compareField('direction', suggestion.direction, input.finalValues.direction);
    if (!input.finalValues.is_composite) {
      compareField('type_code', suggestion.type_code, input.finalValues.type_code);
      compareField('tax_code', suggestion.tax_code, input.finalValues.tax_code);
      compareField('account_number', suggestion.account_number, input.finalValues.account_number);
      compareField('gross_amount', suggestion.gross_amount, input.finalValues.gross_amount, true);
    }
    compareField('occurred_on', suggestion.occurred_on, input.finalValues.occurred_on);
    compareField('description', suggestion.description, input.finalValues.description);
    if (
      suggestion.party_id !== null &&
      suggestion.party_id !== input.finalValues.party_id
    ) {
      kiOverrides.party_id = {
        proposed: String(suggestion.party_id),
        chosen: input.finalValues.party_id === null ? null : String(input.finalValues.party_id),
      };
      if (!editedFields.includes('party_id')) editedFields.push('party_id');
    }
    if (cleanStr(input.finalValues.vat_amount) !== null) {
      kiOverrides.vat_amount = {
        proposed: null,
        chosen: normaliseNum(input.finalValues.vat_amount),
      };
      if (!editedFields.includes('vat_amount')) editedFields.push('vat_amount');
    }
  }

  const kiNote = suggestion !== null ? buildKiNote(suggestion, input.finalValues.description) : null;
  const wasManuallyEdited = suggestion !== null && (editedFields.length > 0 || Object.keys(kiOverrides).length > 0);
  const entrySource = suggestion !== null ? 'ki_prefill' : 'manual';
  const kiLevel = suggestion?.ki_level ?? null;
  const kiModel = cleanStr(suggestion?.ki_model);
  const kiModelRevision = cleanStr(suggestion?.ki_model_revision);

  const hasSignal =
    humanNote !== null ||
    userPrompt !== null ||
    kiNote !== null ||
    choices.length > 0 ||
    wasManuallyEdited ||
    kiLevel !== null ||
    kiModel !== null ||
    entrySource !== 'manual';

  if (!hasSignal) return undefined;

  return {
    entry_source: entrySource,
    ki_level: kiLevel,
    ki_model: kiModel,
    ki_model_revision: kiModelRevision,
    human_note: humanNote,
    user_prompt: userPrompt,
    ki_note: kiNote,
    choices,
    was_manually_edited: wasManuallyEdited,
    edited_fields: editedFields,
    ki_overrides: kiOverrides,
  };
}
