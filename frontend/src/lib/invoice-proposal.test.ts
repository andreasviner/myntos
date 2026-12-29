/**
 * What a proposed invoice may write into the form, and what it must leave alone.
 *
 * Asserted because both ways of getting it wrong are silent: a proposal that
 * overwrites what the person typed puts a buyer nobody wrote on an invoice
 * that can only be undone by kreditnota, and one that mixes its street into a
 * typed buyer makes an address that belongs to no one.
 */

import { describe, expect, it } from 'vitest';

import type { DraftedLine, FakturaDraft, Party, RegisterBuyerSuggestion } from './api';
import {
  acceptRegisterBuyerSuggestion,
  describeFill,
  dismissRegisterBuyerSuggestion,
  planFill,
  planLineFill,
  shouldAskRegisterBuyerSuggestion,
  shouldAutoAcceptRegisterBuyerSuggestion,
  type ExistingFormLine,
  type FormState,
} from './invoice-proposal';

function proposal(overrides: Partial<FakturaDraft> = {}): FakturaDraft {
  return {
    party_id: null,
    party_match: null,
    buyer_name: null,
    buyer_orgnr: null,
    buyer_orgnr_source: null,
    buyer_address_line: null,
    buyer_postal_code: null,
    buyer_city: null,
    buyer_is_business: null,
    invoice_email: null,
    delivery_date: null,
    delivery_place: null,
    due_date: null,
    buyer_reference: null,
    lines: [],
    warnings: [],
    ...overrides,
  };
}

/** A new form: no buyer, and the three defaults the page starts with. */
function blankForm(overrides: Partial<FormState['values']> = {}): FormState {
  const defaults = { delivery_date: '2026-10-23', due_date: '2026-11-06', delivery_place: 'Oslo' };
  return {
    partyId: '',
    values: {
      buyer_name: '',
      buyer_orgnr: '',
      buyer_address_line: '',
      buyer_postal_code: '',
      buyer_city: '',
      buyer_reference: '',
      order_reference: '',
      note: '',
      ...defaults,
      ...overrides,
    },
    untouched: { ...defaults },
  };
}

function customer(id: number, name: string, orgnr: string | null = null): Party {
  return {
    id,
    party_type: 'kunde',
    party_id: String(10000 + id),
    name,
    orgnr,
    address_line: null,
    postal_code: null,
    city: null,
    country: 'NO',
    balance_account_id: 1,
  };
}

// The customer's e-mail from the real case, names replaced.
const FROM_EMAIL = proposal({
  buyer_name: 'Fjord Aluminium AS',
  buyer_orgnr: '910000039',
  buyer_address_line: 'Postboks 53',
  buyer_postal_code: '6601',
  buyer_city: 'Sunndalsøra',
  buyer_is_business: true,
  invoice_email: 'faktura@fjordaluminium.no',
  buyer_reference: 'GS-HR00003-02-05, Att: Kari Nordmann',
});

describe('planFill', () => {
  it('fills a new form with the whole buyer and the reference', () => {
    const plan = planFill(FROM_EMAIL, blankForm(), []);

    expect(plan.partyId).toBeNull();
    expect(plan.fields).toEqual({
      buyer_name: 'Fjord Aluminium AS',
      buyer_orgnr: '910000039',
      buyer_address_line: 'Postboks 53',
      buyer_postal_code: '6601',
      buyer_city: 'Sunndalsøra',
      buyer_reference: 'GS-HR00003-02-05, Att: Kari Nordmann',
    });
    expect(plan.business).toBe(true);
    expect(plan.buyerKept).toBe(false);
  });

  it('chooses a registered customer rather than typing their details', () => {
    const parties = [customer(7, 'Fjord Aluminium AS', '910000039')];
    const plan = planFill({ ...FROM_EMAIL, party_id: 7, party_match: 'orgnr' }, blankForm(), parties);

    expect(plan.partyId).toBe(7);
    expect(plan.fields.buyer_name).toBeUndefined();
    expect(plan.fields.buyer_address_line).toBeUndefined();
  });

  it('does not choose a customer the page does not list', () => {
    const plan = planFill({ ...FROM_EMAIL, party_id: 99 }, blankForm(), [customer(7, 'Annen AS')]);

    expect(plan.partyId).toBeNull();
    expect(plan.fields.buyer_name).toBe('Fjord Aluminium AS');
  });

  it('leaves the whole buyer alone once any part of one is typed', () => {
    const plan = planFill(FROM_EMAIL, blankForm({ buyer_city: 'Bergen' }), []);

    for (const name of ['buyer_name', 'buyer_orgnr', 'buyer_address_line', 'buyer_city'] as const) {
      expect(plan.fields[name]).toBeUndefined();
    }
    expect(plan.business).toBeNull();
    expect(plan.buyerKept).toBe(true);
  });

  it('leaves the buyer alone once a customer is chosen', () => {
    const form = { ...blankForm(), partyId: '3' };
    const plan = planFill(FROM_EMAIL, form, [customer(3, 'Kari Nordmann')]);

    expect(plan.partyId).toBeNull();
    expect(plan.fields.buyer_name).toBeUndefined();
    expect(plan.buyerKept).toBe(true);
    // The terms are a separate question, and the reference is still empty.
    expect(plan.fields.buyer_reference).toBe('GS-HR00003-02-05, Att: Kari Nordmann');
  });

  it('replaces the defaults the form started with, and nothing typed over them', () => {
    const said = proposal({ delivery_date: '2026-10-14', delivery_place: 'Bergen', due_date: '2026-11-22' });

    const fresh = planFill(said, blankForm(), []);
    expect(fresh.fields).toEqual({
      delivery_date: '2026-10-14',
      delivery_place: 'Bergen',
      due_date: '2026-11-22',
    });

    const typed = planFill(said, blankForm({ delivery_place: 'Stavanger', due_date: '2026-12-01' }), []);
    expect(typed.fields).toEqual({ delivery_date: '2026-10-14' });
  });

  it('may refill what an earlier proposal wrote', () => {
    const form = blankForm({ buyer_reference: 'PO-1' });
    form.untouched.buyer_reference = 'PO-1';

    expect(planFill(proposal({ buyer_reference: 'PO-2' }), form, []).fields).toEqual({
      buyer_reference: 'PO-2',
    });
  });

  it('says nothing about the business tick when there is no buyer to say it of', () => {
    expect(planFill(proposal({ buyer_reference: 'PO-1' }), blankForm(), []).business).toBeNull();
  });

  it('fills the PO number like any other term, and never over a typed one', () => {
    const said = proposal({ buyer_reference: 'Kari Nordmann', order_reference: '4500123' });
    expect(planFill(said, blankForm(), []).fields).toEqual({
      buyer_reference: 'Kari Nordmann',
      order_reference: '4500123',
    });
    expect(planFill(said, blankForm({ order_reference: '4500999' }), []).fields).toEqual({
      buyer_reference: 'Kari Nordmann',
    });
    expect(describeFill(planFill(said, blankForm(), []), 0)).toBe(
      'Fylte inn referansen og bestillingsnummeret.',
    );
  });

  it('treats a backend that does not send order_reference as saying nothing', () => {
    const older = proposal();
    delete older.order_reference;
    expect(planFill(older, blankForm(), []).fields).toEqual({});
  });

  it('clears stale untouched buyer fields when a later proposal names a different buyer', () => {
    const form = blankForm({
      buyer_name: 'Fjord Aluminium AS',
      buyer_orgnr: '910000039',
      buyer_address_line: 'Postboks 53',
      buyer_postal_code: '6601',
      buyer_city: 'Sunndalsøra',
    });
    form.untouched.buyer_name = 'Fjord Aluminium AS';
    form.untouched.buyer_orgnr = '910000039';
    form.untouched.buyer_address_line = 'Postboks 53';
    form.untouched.buyer_postal_code = '6601';
    form.untouched.buyer_city = 'Sunndalsøra';

    const next = proposal({
      buyer_name: 'Kari Nordmann',
      buyer_is_business: false,
    });
    const plan = planFill(next, form, []);
    expect(plan.fields).toEqual({
      buyer_name: 'Kari Nordmann',
      buyer_orgnr: '',
      buyer_address_line: '',
      buyer_postal_code: '',
      buyer_city: '',
    });
    expect(plan.business).toBe(false);
  });

  it('preserves untouched Enhetsregisteret address when the same orgnr is proposed again', () => {
    const form = blankForm({
      buyer_name: 'Fjord Aluminium AS',
      buyer_orgnr: '910000039',
      buyer_address_line: 'Postboks 53',
      buyer_postal_code: '6601',
      buyer_city: 'Sunndalsøra',
    });
    form.untouched.buyer_name = 'Fjord Aluminium AS';
    form.untouched.buyer_orgnr = '910000039';
    form.untouched.buyer_address_line = 'Postboks 53';
    form.untouched.buyer_postal_code = '6601';
    form.untouched.buyer_city = 'Sunndalsøra';

    const repeat = proposal({
      buyer_name: 'Fjord Aluminium AS',
      buyer_orgnr: '910 000 039',
      buyer_is_business: true,
    });
    const plan = planFill(repeat, form, []);
    expect(plan.fields.buyer_address_line).toBeUndefined();
    expect(plan.fields.buyer_city).toBeUndefined();
  });
});

describe('describeFill', () => {
  it('names what was filled in, in the order of the form', () => {
    const plan = planFill(
      { ...FROM_EMAIL, delivery_date: '2026-10-14', due_date: '2026-11-22' },
      blankForm(),
      [],
    );

    expect(describeFill(plan, 2)).toBe(
      'Fylte inn kjøperen, leveringsdatoen, forfallsdatoen, referansen og 2 linjer.',
    );
  });

  it('says «kunden» for a registered customer, and one line without an accent', () => {
    const plan = planFill({ ...FROM_EMAIL, party_id: 7 }, blankForm(), [customer(7, 'Fjord AS')]);

    expect(describeFill(plan, 1)).toBe('Fylte inn kunden, referansen og en linje.');
  });

  it('says so when the buyer was kept', () => {
    const plan = planFill(FROM_EMAIL, blankForm({ buyer_name: 'Noen Andre AS' }), []);

    expect(describeFill(plan, 0)).toBe(
      'Fylte inn referansen. Kjøperen sto allerede i skjemaet, så den er ikke endret.',
    );
  });

  it('says so when there was nothing to fill in', () => {
    expect(describeFill(planFill(proposal(), blankForm(), []), 0)).toBe(
      'Det var ingenting i teksten å fylle inn.',
    );
  });
});

const AS_SUGGESTION: RegisterBuyerSuggestion = {
  orgnr: '938193045',
  name: 'LINDEMAN TECHNOLOGIES AS',
  organisation_form: 'AS',
  organisation_form_description: 'Aksjeselskap',
  address_line: 'Kaigata 4',
  postal_code: '7010',
  city: 'TRONDHEIM',
  country: 'Norge',
  bankrupt: false,
  under_liquidation: false,
};

describe('register AS buyer suggestion', () => {
  it('asks before filling when a bare buyer name matches an active AS unit', () => {
    const bare = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const plan = planFill(bare, blankForm(), []);

    expect(shouldAskRegisterBuyerSuggestion(bare, plan)).toBe(true);
    expect(shouldAskRegisterBuyerSuggestion(proposal({ buyer_name: 'Lindeman' }), plan)).toBe(
      false,
    );
  });

  it('does not ask when the user already entered a buyer in the form', () => {
    const bare = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const plan = planFill(bare, blankForm({ buyer_name: 'Eksisterende AS' }), []);

    expect(plan.buyerKept).toBe(true);
    expect(shouldAskRegisterBuyerSuggestion(bare, plan)).toBe(false);
  });

  it('accepts the AS suggestion and fills name, orgnr, and register address', () => {
    const bare = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_register_suggestion: AS_SUGGESTION,
    });

    const accepted = acceptRegisterBuyerSuggestion(bare, []);
    expect(accepted.buyer_name).toBe('LINDEMAN TECHNOLOGIES AS');
    expect(accepted.buyer_orgnr).toBe('938193045');
    expect(accepted.buyer_orgnr_source).toBe('enhetsregisteret');
    expect(accepted.buyer_is_business).toBe(true);
    expect(accepted.buyer_address_line).toBe('Kaigata 4');
    expect(accepted.buyer_postal_code).toBe('7010');
    expect(accepted.buyer_city).toBe('TRONDHEIM');
    expect(accepted.buyer_register_suggestion).toBeNull();
  });

  it('keeps an address from the pasted text when accepting the AS suggestion', () => {
    const withAddr = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_address_line: 'Postboks 99',
      buyer_postal_code: '7400',
      buyer_city: 'Trondheim',
      buyer_register_suggestion: AS_SUGGESTION,
    });

    const accepted = acceptRegisterBuyerSuggestion(withAddr, []);
    expect(accepted.buyer_name).toBe('LINDEMAN TECHNOLOGIES AS');
    expect(accepted.buyer_orgnr).toBe('938193045');
    expect(accepted.buyer_address_line).toBe('Postboks 99');
    expect(accepted.buyer_postal_code).toBe('7400');
    expect(accepted.buyer_city).toBe('Trondheim');
  });

  it('reuses a saved customer if one already has the confirmed orgnr', () => {
    const bare = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const saved = [customer(12, 'LT', '938193045')];

    const accepted = acceptRegisterBuyerSuggestion(bare, saved);
    expect(accepted.party_id).toBe(12);
    expect(accepted.party_match).toBe('orgnr');
    expect(accepted.buyer_name).toBe('LT');
    expect(accepted.buyer_register_suggestion).toBeNull();
  });

  it('dismisses the AS suggestion without altering the bare buyer name', () => {
    const bare = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_register_suggestion: AS_SUGGESTION,
    });

    const dismissed = dismissRegisterBuyerSuggestion(bare);
    expect(dismissed.buyer_name).toBe('Lindeman Technologies');
    expect(dismissed.buyer_orgnr).toBeNull();
    expect(dismissed.buyer_register_suggestion).toBeNull();
  });

  it('auto-accepts the AS suggestion when the form already holds that confirmed orgnr', () => {
    const bare = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const alreadyConfirmed = blankForm({
      buyer_name: 'LINDEMAN TECHNOLOGIES AS',
      buyer_orgnr: '938 193 045',
    });
    alreadyConfirmed.untouched.buyer_name = 'LINDEMAN TECHNOLOGIES AS';
    alreadyConfirmed.untouched.buyer_orgnr = '938 193 045';

    expect(shouldAutoAcceptRegisterBuyerSuggestion(bare, alreadyConfirmed)).toBe(true);
    expect(shouldAutoAcceptRegisterBuyerSuggestion(bare, blankForm())).toBe(false);
  });

  it('does not ask for AS confirmation when the proposal already carries an orgnr and treats whitespace address as empty', () => {
    const withOrgnr = proposal({
      buyer_name: 'LINDEMAN TECHNOLOGIES AS',
      buyer_orgnr: '938193045',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const plan = planFill(withOrgnr, blankForm({ buyer_orgnr: '938193045' }), []);
    expect(shouldAskRegisterBuyerSuggestion(withOrgnr, plan)).toBe(false);

    const blankAddr = proposal({
      buyer_name: 'Lindeman Technologies',
      buyer_address_line: '   ',
      buyer_postal_code: '',
      buyer_city: '  ',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const accepted = acceptRegisterBuyerSuggestion(blankAddr, []);
    expect(accepted.buyer_address_line).toBe('Kaigata 4');
    expect(accepted.buyer_postal_code).toBe('7010');
    expect(accepted.buyer_city).toBe('TRONDHEIM');
  });

  it('does not ask for AS confirmation when a saved party is already matched or when only a suggestion arrives over a typed buyer', () => {
    const matchedParty = proposal({
      party_id: 7,
      buyer_name: 'Fjord AS',
      buyer_register_suggestion: AS_SUGGESTION,
    });
    const samePartyForm: FormState = { ...blankForm(), partyId: '7', untouchedPartyId: '7' };
    const samePartyPlan = planFill(matchedParty, samePartyForm, [customer(7, 'Fjord AS')]);
    expect(shouldAskRegisterBuyerSuggestion(matchedParty, samePartyPlan)).toBe(false);

    const suggestionOnly = proposal({ buyer_register_suggestion: AS_SUGGESTION });
    const typedBuyerPlan = planFill(suggestionOnly, blankForm({ buyer_name: 'Typed AS' }), []);
    expect(typedBuyerPlan.buyerKept).toBe(true);
    expect(shouldAskRegisterBuyerSuggestion(suggestionOnly, typedBuyerPlan)).toBe(false);
  });

  it('updates buyer_is_business on untouched buyer even when buyer_name stays unchanged', () => {
    const form = blankForm({ buyer_name: 'Kari Nordmann' });
    form.untouched.buyer_name = 'Kari Nordmann';
    const plan = planFill(
      proposal({ buyer_name: 'Kari Nordmann', buyer_is_business: false }),
      form,
      [],
    );
    expect(plan.fields).toEqual({});
    expect(plan.business).toBe(false);
  });
});

describe('free text (note) fill', () => {
  it('fills note, refills untouched KI note, and never overwrites a user-typed note', () => {
    const said = proposal({ note: 'Her kommer den månedelige kostnaden for Qwen 3.8' });

    const fresh = planFill(said, blankForm(), []);
    expect(fresh.fields).toEqual({ note: 'Her kommer den månedelige kostnaden for Qwen 3.8' });
    expect(describeFill(fresh, 1)).toBe('Fylte inn friteksten og en linje.');

    const fromEarlierKi = blankForm({ note: 'Gammel KI-tekst' });
    fromEarlierKi.untouched.note = 'Gammel KI-tekst';
    expect(planFill(said, fromEarlierKi, []).fields).toEqual({
      note: 'Her kommer den månedelige kostnaden for Qwen 3.8',
    });

    const userTyped = blankForm({ note: 'Min egen melding' });
    expect(planFill(said, userTyped, []).fields).toEqual({});
  });

  it('does not treat an earlier KI-selected customer as a conflict on re-click', () => {
    const parties = [customer(7, 'Fjord Aluminium AS', '910000039')];
    const form: FormState = { ...blankForm(), partyId: '7', untouchedPartyId: '7' };
    const plan = planFill({ ...FROM_EMAIL, party_id: 7, party_match: 'orgnr' }, form, parties);

    expect(plan.partyId).toBeNull();
    expect(plan.buyerKept).toBe(false);
  });
});

describe('planLineFill', () => {
  const kiLine: DraftedLine = {
    description: 'månedelig ki',
    quantity: '1',
    unit_code: 'MON',
    unit_price: '10',
    tax_code: '3',
  };

  it('replaces blank rows on first click and replaces untouched KI rows across repeated clicks', () => {
    // Click 1: form starts with one blank row.
    let rows: ExistingFormLine[] = [
      { description: '', quantity: '1', unit_code: 'EA', unit_price: '', tax_code: '3' },
    ];
    for (let click = 1; click <= 5; click += 1) {
      const plan = planLineFill(rows, [kiLine]);
      const next = rows.filter((_, idx) => !plan.removeIndices.includes(idx));
      for (const added of plan.linesToAdd) {
        next.push({ ...added, source: 'ki' });
      }
      rows = next;
    }

    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      description: 'månedelig ki',
      unit_price: '10',
      source: 'ki',
    });
  });

  it('keeps user-typed or edited lines while replacing previous KI lines', () => {
    const rows: ExistingFormLine[] = [
      {
        description: 'Oppsett',
        quantity: '1',
        unit_code: 'EA',
        unit_price: '500',
        tax_code: '3',
      },
      {
        description: 'månedelig ki',
        quantity: '1',
        unit_code: 'MON',
        unit_price: '10',
        tax_code: '3',
        source: 'ki',
      },
    ];
    const updated: DraftedLine = { ...kiLine, unit_price: '25' };

    const plan = planLineFill(rows, [updated]);
    expect(plan.removeIndices).toEqual([1]);
    expect(plan.linesToAdd).toEqual([updated]);
    expect(plan.replacedKiLines).toBe(true);
  });

  it('does not append exact duplicates over lines loaded from a saved draft', () => {
    // Loaded draft rows have no data-source="ki", yet re-running the same prompt must not double them.
    const rows: ExistingFormLine[] = [
      {
        description: 'månedelig ki',
        quantity: '1,00',
        unit_code: 'MON',
        unit_price: '10,00',
        tax_code: '3',
      },
    ];

    const plan = planLineFill(rows, [kiLine]);
    expect(plan.removeIndices).toEqual([]);
    expect(plan.linesToAdd).toEqual([]);
  });

  it('leaves existing lines untouched when a proposal carries no lines', () => {
    const rows: ExistingFormLine[] = [
      { ...kiLine, source: 'ki' },
    ];
    const plan = planLineFill(rows, []);
    expect(plan.removeIndices).toEqual([]);
    expect(plan.linesToAdd).toEqual([]);
    expect(plan.replacedKiLines).toBe(false);
  });

  it('uses exact Decimal normalization without float loss and never removes non-blank unparseable price rows', () => {
    // Beyond Number.MAX_SAFE_INTEGER: float conversion would falsely equate .01 and .02.
    const hugeKept: ExistingFormLine = {
      description: 'Stort beløp',
      quantity: '1',
      unit_code: 'EA',
      unit_price: '9007199254740993.01',
      tax_code: '3',
    };
    const hugeProposed: DraftedLine = {
      description: 'Stort beløp',
      quantity: '1',
      unit_code: 'EA',
      unit_price: '9007199254740993.02',
      tax_code: '3',
    };
    const planHuge = planLineFill([hugeKept], [hugeProposed]);
    expect(planHuge.removeIndices).toEqual([]);
    expect(planHuge.linesToAdd).toEqual([hugeProposed]);

    // A row where the user typed an unparseable non-empty unit_price is NOT blank and must be kept.
    const halfTyped: ExistingFormLine = {
      description: '',
      quantity: '1',
      unit_code: 'EA',
      unit_price: '500 kr?',
      tax_code: '3',
    };
    const planHalfTyped = planLineFill([halfTyped], [kiLine]);
    expect(planHalfTyped.removeIndices).toEqual([]);
    expect(planHalfTyped.linesToAdd).toEqual([kiLine]);
  });

  it('parses canonical 3-decimal API lines with allowThousandsDot: false (no 1000x duplication or collision)', () => {
    // Canonical API quantity "1.000" and unit_price "1.500" must match form "1" and "1,50" (not 1000 and 1500).
    const keptFormRow: ExistingFormLine = {
      description: 'Konsulenttime',
      quantity: '1',
      unit_code: 'HUR',
      unit_price: '1,50',
      tax_code: '3',
    };
    const apiCanonicalLine: DraftedLine = {
      description: 'Konsulenttime',
      quantity: '1.000',
      unit_code: 'HUR',
      unit_price: '1.500',
      tax_code: '3',
    };
    const samePlan = planLineFill([keptFormRow], [apiCanonicalLine]);
    expect(samePlan.removeIndices).toEqual([]);
    expect(samePlan.linesToAdd).toEqual([]);

    // Conversely, a user line for 1000 units at 1500 NOK must NOT collide with canonical 1.000 at 1.500.
    const keptThousandRow: ExistingFormLine = {
      description: 'Konsulenttime',
      quantity: '1000',
      unit_code: 'HUR',
      unit_price: '1500',
      tax_code: '3',
    };
    const distinctPlan = planLineFill([keptThousandRow], [apiCanonicalLine]);
    expect(distinctPlan.removeIndices).toEqual([]);
    expect(distinctPlan.linesToAdd).toEqual([apiCanonicalLine]);
  });
});
