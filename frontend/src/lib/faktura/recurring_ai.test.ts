import { describe, expect, it } from 'vitest';

import {
  evaluateRecurringMissingItems,
  summarizePartMissingBadge,
  type RecurringMissingSnapshot,
} from './recurring_ai_markers';

function completeSnapshot(
  overrides: Partial<RecurringMissingSnapshot> = {},
): RecurringMissingSnapshot {
  return {
    title: 'Månedlig driftsavtale',
    intervalUnconfirmed: false,
    nextIssueDate: '2027-01-01',
    modeUnconfirmed: false,
    automationMode: 'auto_send',
    deliveryChannel: 'epost',
    customers: [{ partyId: 10, name: 'Nordlys Drift AS', recipientEmail: 'faktura@nordlys.no' }],
    pendingUnregisteredCustomerName: null,
    lines: [{ description: 'Drift {måned}', unitPrice: '5000,00' }],
    ...overrides,
  };
}

describe('evaluateRecurringMissingItems', () => {
  it('returns an empty list when every required field is complete and confirmed', () => {
    const items = evaluateRecurringMissingItems(completeSnapshot());
    expect(items).toEqual([]);
    expect(summarizePartMissingBadge(items, 1)).toBeNull();
    expect(summarizePartMissingBadge(items, 2)).toBeNull();
    expect(summarizePartMissingBadge(items, 3)).toBeNull();
  });

  it('flags missing fields in Part 1 (title, interval, date, soft mode check)', () => {
    const items = evaluateRecurringMissingItems(
      completeSnapshot({
        title: '   ',
        intervalUnconfirmed: true,
        nextIssueDate: '',
        modeUnconfirmed: true,
      }),
    );
    expect(items.map((i) => [i.key, i.part, i.required])).toEqual([
      ['title', 1, true],
      ['interval', 1, true],
      ['next_issue_date', 1, true],
      ['automation_mode', 1, false],
    ]);
    expect(summarizePartMissingBadge(items, 1)).toBe('3 felt mangler');
  });

  it('shows a soft delivery check badge when only automation_mode is unconfirmed', () => {
    const items = evaluateRecurringMissingItems(completeSnapshot({ modeUnconfirmed: true }));
    expect(items).toHaveLength(1);
    expect(items[0].required).toBe(false);
    expect(summarizePartMissingBadge(items, 1)).toBe('Sjekk utsending');
  });

  it('flags unregistered customers and missing emails on auto_send email channels', () => {
    const unregistered = evaluateRecurringMissingItems(
      completeSnapshot({
        customers: [],
        pendingUnregisteredCustomerName: 'Ny Kunde AS',
      }),
    );
    expect(unregistered.map((i) => i.key)).toEqual(['customer_unregistered']);
    expect(summarizePartMissingBadge(unregistered, 2)).toBe('Mangler kunde');

    const missingEmail = evaluateRecurringMissingItems(
      completeSnapshot({
        automationMode: 'auto_send',
        deliveryChannel: 'auto',
        customers: [{ partyId: 10, name: 'Nordlys Drift AS', recipientEmail: '' }],
      }),
    );
    expect(missingEmail).toEqual([
      expect.objectContaining({
        key: 'recipient_email',
        part: 2,
        partyId: 10,
        required: true,
      }),
    ]);
    expect(summarizePartMissingBadge(missingEmail, 2)).toBe('Mangler e-post');

    // Draft-only mode or EHF-only channel does NOT require an email address.
    expect(
      evaluateRecurringMissingItems(
        completeSnapshot({
          automationMode: 'auto_utkast',
          deliveryChannel: 'epost',
          customers: [{ partyId: 10, name: 'Nordlys Drift AS', recipientEmail: '' }],
        }),
      ),
    ).toEqual([]);
    expect(
      evaluateRecurringMissingItems(
        completeSnapshot({
          automationMode: 'auto_send',
          deliveryChannel: 'ehf',
          customers: [{ partyId: 10, name: 'Nordlys Drift AS', recipientEmail: '' }],
        }),
      ),
    ).toEqual([]);
  });

  it('flags missing lines, missing description, and zero/blank prices in Part 3', () => {
    const noLines = evaluateRecurringMissingItems(completeSnapshot({ lines: [] }));
    expect(noLines.map((i) => i.key)).toEqual(['lines']);
    expect(summarizePartMissingBadge(noLines, 3)).toBe('Mangler linjer');

    const partialLines = evaluateRecurringMissingItems(
      completeSnapshot({
        lines: [
          { description: 'Drift', unitPrice: '' },
          { description: '', unitPrice: '0' },
        ],
      }),
    );
    expect(partialLines.map((i) => [i.key, i.lineIndex])).toEqual([
      ['line_price', 0],
      ['line_description', 1],
      ['line_price', 1],
    ]);
    expect(summarizePartMissingBadge(partialLines, 3)).toBe('3 felt mangler');

    const missingPriceOnly = evaluateRecurringMissingItems(
      completeSnapshot({
        lines: [{ description: 'Drift', unitPrice: '0,00' }],
      }),
    );
    expect(summarizePartMissingBadge(missingPriceOnly, 3)).toBe('Mangler pris');

    // Unselected VAT code (conflict on VAT-registered company) asks for clarification
    const clarifyVat = evaluateRecurringMissingItems(
      completeSnapshot({
        lines: [
          { description: 'Hosting', unitPrice: '159,00', taxCode: '' },
          { description: 'SEO', unitPrice: '900,00', taxCode: '' },
        ],
      }),
    );
    expect(clarifyVat.map((i) => [i.key, i.required, i.lineIndex])).toEqual([
      ['line_vat', true, 0],
      ['line_vat', true, 1],
    ]);
    expect(summarizePartMissingBadge(clarifyVat, 3)).toBe('Avklar mva');

    // Soft VAT check (unregistered company asked for VAT) also surfaces 'Avklar mva'
    const softVat = evaluateRecurringMissingItems(
      completeSnapshot({
        lines: [
          { description: 'Hosting', unitPrice: '159,00', taxCode: '0', taxNeedsClarification: true },
        ],
      }),
    );
    expect(softVat).toEqual([
      expect.objectContaining({ key: 'line_vat', required: false, part: 3 }),
    ]);
    expect(summarizePartMissingBadge(softVat, 3)).toBe('Avklar mva');
  });
});
