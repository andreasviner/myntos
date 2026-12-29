/**
 * Pure builder for structured internal booking provenance on `/faktura/`.
 *
 * Keeps human-written internal notes (`human_note`) and prompt text
 * (`user_prompt`) strictly separate from KI warnings/notes (`ki_note`),
 * records every clarification choice/skip taken, and captures field-level
 * overrides where the final draft differs from KI's proposal.
 */

import type {
  BookingContextChoice,
  BookingContextPayload,
  BookingFieldOverride,
  FakturaDraft,
  FakturaPayload,
} from '../api';

export interface FakturaContextInput {
  internalNote: string;
  userPromptText: string;
  lastProposal: FakturaDraft | null;
  choices: readonly BookingContextChoice[];
  finalBody: FakturaPayload;
}

export function cleanStr(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  const trimmed = value.trim();
  return trimmed === '' ? null : trimmed;
}

function summarizeTaxCodes(
  lines: ReadonlyArray<{ tax_code: string }> | undefined,
): string | null {
  if (!lines || lines.length === 0) return null;
  return lines.map((line) => line.tax_code).join(',');
}

export function buildFakturaBookingContext(
  input: FakturaContextInput,
): BookingContextPayload | undefined {
  const humanNote = cleanStr(input.internalNote);
  const userPrompt = cleanStr(input.userPromptText);
  const proposal = input.lastProposal;
  const choices = [...input.choices];

  let kiNote: string | null = null;
  const editedFields: string[] = [];
  const kiOverrides: Record<string, BookingFieldOverride> = {};

  if (proposal !== null) {
    const warnings = (proposal.warnings ?? [])
      .map((w) => cleanStr(w))
      .filter((w): w is string => w !== null);
    if (warnings.length > 0) {
      kiNote = warnings.join('\n').slice(0, 2000);
    }

    const compare = (
      field: string,
      proposed: string | null | undefined,
      chosen: string | null | undefined,
    ): void => {
      const p = cleanStr(proposed);
      const c = cleanStr(chosen);
      if (p !== null && c !== null && p !== c) {
        kiOverrides[field] = { proposed: p, chosen: c };
        if (!editedFields.includes(field)) editedFields.push(field);
      }
    };

    if (proposal.party_id !== null && input.finalBody.party_id !== proposal.party_id) {
      kiOverrides.party_id = {
        proposed: String(proposal.party_id),
        chosen:
          input.finalBody.party_id === null || input.finalBody.party_id === undefined
            ? null
            : String(input.finalBody.party_id),
      };
      editedFields.push('party_id');
    }

    compare('buyer_name', proposal.buyer_name, input.finalBody.buyer_name);
    compare('buyer_orgnr', proposal.buyer_orgnr, input.finalBody.buyer_orgnr);
    if (
      proposal.buyer_is_business !== null &&
      input.finalBody.buyer_is_business !== undefined &&
      proposal.buyer_is_business !== input.finalBody.buyer_is_business
    ) {
      kiOverrides.buyer_is_business = {
        proposed: String(proposal.buyer_is_business),
        chosen: String(input.finalBody.buyer_is_business),
      };
      editedFields.push('buyer_is_business');
    }
    compare('delivery_date', proposal.delivery_date, input.finalBody.delivery_date);
    compare('delivery_place', proposal.delivery_place, input.finalBody.delivery_place);
    compare('due_date', proposal.due_date, input.finalBody.due_date);
    compare('buyer_reference', proposal.buyer_reference, input.finalBody.buyer_reference);
    compare('order_reference', proposal.order_reference, input.finalBody.order_reference);
    compare('note', proposal.note, input.finalBody.note);

    const proposedCodes = summarizeTaxCodes(proposal.lines);
    const chosenCodes = summarizeTaxCodes(input.finalBody.lines);
    if (proposedCodes !== null && chosenCodes !== null && proposedCodes !== chosenCodes) {
      kiOverrides.line_tax_codes = { proposed: proposedCodes, chosen: chosenCodes };
      editedFields.push('line_tax_codes');
    }
    if (
      proposal.lines.length > 0 &&
      input.finalBody.lines &&
      proposal.lines.length !== input.finalBody.lines.length
    ) {
      kiOverrides.line_count = {
        proposed: String(proposal.lines.length),
        chosen: String(input.finalBody.lines.length),
      };
      editedFields.push('line_count');
    }
  }

  const wasManuallyEdited = proposal !== null && editedFields.length > 0;
  const entrySource = proposal !== null ? 'faktura_ai' : 'manual';
  const kiLevel = proposal?.ki_level ?? null;
  const kiModel = cleanStr(proposal?.ki_model);
  const kiModelRevision = cleanStr(proposal?.ki_model_revision);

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
