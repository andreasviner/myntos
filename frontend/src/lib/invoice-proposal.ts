/**
 * What a proposed invoice may write into the form on /faktura/, and what it
 * must leave alone.
 *
 * The box at the top of the form takes whatever the seller pastes, usually the
 * customer's own e-mail with their invoice details, and the backend answers
 * with the buyer, the terms, optional free text, and the lines it found there.
 * Writing that into the form is a rule, and the rule is the part that can
 * quietly go wrong: a proposal that overwrites a buyer the person already
 * typed, or mixes the proposed street with a typed name, puts a buyer on the
 * invoice that nobody wrote; and a proposal that appends its lines again on
 * every click multiplies the invoice total. So all of it lives here, where it
 * is asserted.
 *
 * Three rules:
 *
 * - **A field is the form's to fill only while it holds what the form put
 *   there.** Empty, the default the form starts with (today's date, the
 *   company's town), what an earlier proposal wrote, or what Enhetsregisteret
 *   filled in for an organisasjonsnummer. Anything else the person typed, and
 *   it stays.
 * - **The buyer is one thing.** Either the whole buyer is filled in, or none of
 *   it: if the person has chosen a customer or typed any part of a buyer, the
 *   proposal's buyer is left out entirely and the page says so.
 * - **Lines from an earlier KI fill are replaced, never stacked.** Blank rows
 *   and untouched KI-proposed rows are replaced by the new proposal's lines so
 *   clicking «Fyll ut fakturaen» again updates rather than duplicates. Rows the
 *   person typed, copied, or edited are kept, and exact duplicates of kept rows
 *   are not appended a second time.
 */

import type { DraftedLine, FakturaDraft, Party } from './api';
import { parseNorwegianAmount } from './number_parse';

/** The form's fields a proposal may fill, by their `name` in the form. */
export type FillableField =
  | 'buyer_name'
  | 'buyer_orgnr'
  | 'buyer_address_line'
  | 'buyer_postal_code'
  | 'buyer_city'
  | 'delivery_date'
  | 'delivery_place'
  | 'due_date'
  | 'buyer_reference'
  | 'order_reference'
  | 'note';

const BUYER_FIELDS = [
  'buyer_name',
  'buyer_orgnr',
  'buyer_address_line',
  'buyer_postal_code',
  'buyer_city',
] as const satisfies readonly FillableField[];

const TERM_FIELDS = [
  'delivery_date',
  'due_date',
  'delivery_place',
  'buyer_reference',
  'order_reference',
  'note',
] as const satisfies readonly FillableField[];

/** Every field a proposal may fill, buyer first and then the terms and free text. */
export const FILLABLE_FIELDS: readonly FillableField[] = [...BUYER_FIELDS, ...TERM_FIELDS];

export interface FormState {
  /** The «Kunde» select's value: '' while the buyer is typed in. */
  partyId: string;
  /**
   * The «Kunde» select's value when an earlier KI proposal chose it. A matching
   * `partyId` is treated as untouched so re-clicking «Fyll ut fakturaen» does
   * not report a conflict against its own earlier selection.
   */
  untouchedPartyId?: string;
  /** What each fillable field holds now. */
  values: Record<FillableField, string>;
  /**
   * What the form itself put in a field: its starting default, or an earlier
   * proposal's value. A field still holding that has not been touched.
   */
  untouched: Partial<Record<FillableField, string>>;
}

export interface FillPlan {
  /** A registered customer to choose in «Kunde», or null to leave it. */
  partyId: number | null;
  /** True when an earlier KI-selected customer should be cleared for manual buyer fields. */
  clearParty?: boolean;
  /** The fields to set, and to what. */
  fields: Partial<Record<FillableField, string>>;
  /** «Kjøperen er bokføringspliktig» to tick or untick, or null to leave it. */
  business: boolean | null;
  /** The text named a buyer, and the form already had one, so it was kept. */
  buyerKept: boolean;
}

export interface ExistingFormLine {
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  tax_code: string;
  source?: string;
}

export interface LineFillPlan {
  /** 0-based indices in `existingLines` to remove before inserting `linesToAdd`. */
  removeIndices: number[];
  /** Proposed lines to insert as KI-sourced rows. */
  linesToAdd: DraftedLine[];
  /** True when untouched rows from an earlier KI fill are being replaced. */
  replacedKiLines: boolean;
}

function isUntouched(form: FormState, name: FillableField): boolean {
  const current = form.values[name];
  return current.trim() === '' || current === form.untouched[name];
}

/** Whether the proposal says anything about who the buyer is. */
function namesBuyer(proposal: FakturaDraft): boolean {
  return (
    proposal.party_id !== null ||
    proposal.buyer_register_suggestion != null ||
    BUYER_FIELDS.some((name) => proposal[name] !== null)
  );
}

/**
 * What to write into the form for `proposal`.
 *
 * `parties` is the customer list the page has loaded. A `party_id` that is not
 * in it is not chosen: the backend matched against this company's register, so
 * that only happens when the list is stale, and choosing an option the select
 * does not have would show the wrong customer without saying so.
 */
export function planFill(proposal: FakturaDraft, form: FormState, parties: Party[]): FillPlan {
  const plan: FillPlan = { partyId: null, fields: {}, business: null, buyerKept: false };

  const partyUntouched = form.partyId === '' || form.partyId === form.untouchedPartyId;
  const buyerFree = partyUntouched && BUYER_FIELDS.every((name) => isUntouched(form, name));
  if (buyerFree) {
    const party =
      proposal.party_id === null ? undefined : parties.find((p) => p.id === proposal.party_id);
    const hasProposedBuyerFields = BUYER_FIELDS.some((name) => proposal[name] !== null);
    if (party !== undefined) {
      if (String(party.id) !== form.partyId) {
        plan.partyId = party.id;
      }
    } else if (hasProposedBuyerFields) {
      if (form.partyId !== '') plan.clearParty = true;
      const proposedOrgnrDigits = digitsOnly(proposal.buyer_orgnr);
      const sameOrgnr =
        proposedOrgnrDigits.length === 9 &&
        proposedOrgnrDigits === digitsOnly(form.values.buyer_orgnr);
      for (const name of BUYER_FIELDS) {
        const value = proposal[name];
        if (value !== null) {
          if (value !== form.values[name]) plan.fields[name] = value;
        } else if (
          !sameOrgnr &&
          form.values[name].trim() !== '' &&
          form.values[name] === form.untouched[name]
        ) {
          // Clear untouched buyer fields left over from an earlier KI proposal
          // so re-running KI for a different buyer never mixes their details.
          plan.fields[name] = '';
        }
      }
    }
    if (party !== undefined || hasProposedBuyerFields) {
      plan.business = proposal.buyer_is_business;
    }
  } else {
    const sameSelectedParty =
      form.partyId !== '' && proposal.party_id !== null && String(proposal.party_id) === form.partyId;
    plan.buyerKept = !sameSelectedParty && namesBuyer(proposal);
  }

  for (const name of TERM_FIELDS) {
    // `?? null`: a backend from before a field existed leaves the key out.
    const value = proposal[name] ?? null;
    if (value !== null && value !== form.values[name] && isUntouched(form, name)) {
      plan.fields[name] = value;
    }
  }
  return plan;
}

const digitsOnly = (value: string | null | undefined): string => (value ?? '').replace(/\D+/g, '');

/**
 * Whether a register AS suggestion matches the organisation number already in
 * the form (for example after the user confirmed it on a previous click).
 *
 * Auto-accepting avoids asking the same "Did you mean '<name> AS'?" prompt a
 * second time and prevents the bare name from overwriting the confirmed name.
 */
export function shouldAutoAcceptRegisterBuyerSuggestion(
  proposal: FakturaDraft,
  form: FormState,
): boolean {
  const suggestion = proposal.buyer_register_suggestion;
  if (suggestion == null) return false;
  const suggestedDigits = digitsOnly(suggestion.orgnr);
  if (suggestedDigits.length !== 9) return false;
  return digitsOnly(form.values.buyer_orgnr) === suggestedDigits;
}

/**
 * Whether the form should pause and ask "Did you mean '<name> AS' (org.nr. …)?"
 * before applying `proposal`.
 *
 * Only asks when the backend found one unambiguous active AS unit AND the buyer
 * slot is actually going to be filled from this proposal (never nags over a
 * buyer the seller already typed or an already matched customer/orgnr).
 */
export function shouldAskRegisterBuyerSuggestion(proposal: FakturaDraft, plan: FillPlan): boolean {
  if (proposal.buyer_register_suggestion == null) return false;
  if (proposal.party_id !== null) return false;
  if (proposal.buyer_orgnr !== null && proposal.buyer_orgnr.trim() !== '') return false;
  if (plan.buyerKept) return false;
  if (plan.partyId !== null) return false;
  if (plan.fields.buyer_orgnr !== undefined && plan.fields.buyer_orgnr !== '') return false;
  return true;
}

/**
 * Apply the user's "Yes" confirmation for `proposal.buyer_register_suggestion`.
 *
 * Reuses an existing saved customer if one already carries the confirmed orgnr
 * (avoiding duplicate customers). Otherwise fills the confirmed company's name
 * and orgnr, keeping any billing address the customer's text already gave and
 * using Enhetsregisteret's address when the text had none.
 */
export function acceptRegisterBuyerSuggestion(
  proposal: FakturaDraft,
  parties: readonly Party[],
): FakturaDraft {
  const suggestion = proposal.buyer_register_suggestion;
  if (suggestion == null) return proposal;

  const targetDigits = digitsOnly(suggestion.orgnr);
  const existing =
    targetDigits.length === 9
      ? parties.find((party) => digitsOnly(party.orgnr) === targetDigits)
      : undefined;

  if (existing !== undefined) {
    return {
      ...proposal,
      party_id: existing.id,
      party_match: 'orgnr',
      buyer_name: existing.name,
      buyer_orgnr: existing.orgnr,
      buyer_orgnr_source: 'enhetsregisteret',
      buyer_is_business: true,
      buyer_register_suggestion: null,
    };
  }

  const hasTextAddress = Boolean(
    proposal.buyer_address_line?.trim() ||
      proposal.buyer_postal_code?.trim() ||
      proposal.buyer_city?.trim(),
  );

  return {
    ...proposal,
    buyer_name: suggestion.name,
    buyer_orgnr: suggestion.orgnr,
    buyer_orgnr_source: 'enhetsregisteret',
    buyer_is_business: true,
    buyer_address_line: hasTextAddress ? proposal.buyer_address_line : suggestion.address_line,
    buyer_postal_code: hasTextAddress ? proposal.buyer_postal_code : suggestion.postal_code,
    buyer_city: hasTextAddress ? proposal.buyer_city : suggestion.city,
    buyer_register_suggestion: null,
  };
}

/** Continue with the original bare buyer name after the user declined the AS suggestion. */
export function dismissRegisterBuyerSuggestion(proposal: FakturaDraft): FakturaDraft {
  if (proposal.buyer_register_suggestion == null) return proposal;
  return { ...proposal, buyer_register_suggestion: null };
}

function canonicalDecimalString(parsed: string): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(parsed);
  if (match === null) return parsed;
  const intPart = match[2]!.replace(/^0+(?=\d)/, '');
  const fracPart = (match[3] ?? '').replace(/0+$/, '');
  if (intPart === '0' && fracPart === '') return '0';
  const sign = match[1] === '-' ? '-' : '';
  return fracPart === '' ? `${sign}${intPart}` : `${sign}${intPart}.${fracPart}`;
}

function normaliseNumericKey(raw: string, allowThousandsDot: boolean): string {
  const parsed = parseNorwegianAmount(raw, { decimals: 8, allowThousandsDot });
  if (parsed !== null) return canonicalDecimalString(parsed);
  const cleaned = raw.trim().replace(/\s+/g, '').replace(',', '.');
  if (cleaned === '') return '0';
  return cleaned;
}

function isBlankLine(line: ExistingFormLine): boolean {
  if (line.description.trim() !== '') return false;
  const trimmedPrice = line.unit_price.trim();
  if (trimmedPrice === '') return true;
  const parsed = parseNorwegianAmount(trimmedPrice, { decimals: 8, allowThousandsDot: false });
  return parsed !== null && canonicalDecimalString(parsed) === '0';
}

function lineSignature(
  line: {
    description: string;
    quantity: string;
    unit_code: string;
    unit_price: string;
    tax_code: string;
  },
  allowThousandsDot: boolean,
): string {
  return [
    line.description.trim().replace(/\s+/g, ' ').toLocaleLowerCase('nb'),
    normaliseNumericKey(line.quantity, allowThousandsDot),
    line.unit_code.trim().toUpperCase(),
    normaliseNumericKey(line.unit_price, allowThousandsDot),
    line.tax_code.trim(),
  ].join('\u0000');
}

/**
 * Reconcile existing form lines with a new KI proposal's lines.
 *
 * Blank rows and unmodified rows from an earlier KI fill (`source === 'ki'`)
 * are replaced whenever the new proposal carries lines, so pressing
 * «Fyll ut fakturaen» repeatedly stays idempotent instead of stacking 5x copies.
 * Rows the user typed, copied, loaded from a saved draft, or edited are kept,
 * and proposed lines that already match a kept row identically are not
 * duplicated on top of it.
 */
export function planLineFill(
  existingLines: readonly ExistingFormLine[],
  proposedLines: readonly DraftedLine[],
): LineFillPlan {
  if (proposedLines.length === 0) {
    return { removeIndices: [], linesToAdd: [], replacedKiLines: false };
  }

  const removeIndices: number[] = [];
  let replacedKiLines = false;
  const keptCounts = new Map<string, number>();

  existingLines.forEach((row, index) => {
    if (row.source === 'ki') {
      removeIndices.push(index);
      replacedKiLines = true;
      return;
    }
    if (isBlankLine(row)) {
      removeIndices.push(index);
      return;
    }
    // User-entered form lines may use Norwegian thousands dots (e.g. "1.500").
    const sig = lineSignature(row, true);
    keptCounts.set(sig, (keptCounts.get(sig) ?? 0) + 1);
  });

  const linesToAdd: DraftedLine[] = [];
  for (const line of proposedLines) {
    // Proposed lines from the API are canonical dot-decimal strings (e.g. "1.000", "1.500"),
    // never Norwegian thousands grouping, so `allowThousandsDot` must stay false.
    const sig = lineSignature(line, false);
    const alreadyKept = keptCounts.get(sig) ?? 0;
    if (alreadyKept > 0) {
      keptCounts.set(sig, alreadyKept - 1);
      continue;
    }
    linesToAdd.push(line);
  }

  return { removeIndices, linesToAdd, replacedKiLines };
}

const FIELD_WORDS: Record<(typeof TERM_FIELDS)[number], string> = {
  delivery_date: 'leveringsdatoen',
  due_date: 'forfallsdatoen',
  delivery_place: 'leveringsstedet',
  buyer_reference: 'referansen',
  order_reference: 'bestillingsnummeret',
  note: 'friteksten',
};

/** «a», «a og b», «a, b og c». */
function listed(parts: string[]): string {
  if (parts.length <= 1) return parts.join('');
  return `${parts.slice(0, -1).join(', ')} og ${parts.at(-1) ?? ''}`;
}

/**
 * One sentence on what was filled in, for the status under the box.
 *
 * Said out loud as well as tinted, because a tint is not read by a screen
 * reader and a field filled in by a model must not pass for one the person
 * typed.
 */
export function describeFill(plan: FillPlan, lineCount: number): string {
  const parts: string[] = [];
  if (plan.partyId !== null) parts.push('kunden');
  else if (BUYER_FIELDS.some((name) => plan.fields[name] !== undefined)) parts.push('kjøperen');
  for (const name of TERM_FIELDS) {
    if (plan.fields[name] !== undefined) parts.push(FIELD_WORDS[name]);
  }
  if (lineCount > 0) parts.push(lineCount === 1 ? 'en linje' : `${lineCount} linjer`);

  const sentences = [
    parts.length > 0 ? `Fylte inn ${listed(parts)}.` : 'Det var ingenting i teksten å fylle inn.',
  ];
  if (plan.buyerKept) {
    sentences.push('Kjøperen sto allerede i skjemaet, så den er ikke endret.');
  }
  return sentences.join(' ');
}
