import { describe, expect, it } from 'vitest';
import {
  canOfferWriteOff,
  defaultReminderKind,
  formatRatePercent,
  reminderKindHint,
  reminderKindLabel,
  reminderRowActionLabel,
  reminderSubmitLabel,
  summarizeReminderPosting,
} from './purring';

describe('purring helpers', () => {
  it('formats annual decimal rate fractions into exact Norwegian percentages', () => {
    expect(formatRatePercent('0.120000')).toBe('12 %');
    expect(formatRatePercent('0.122500')).toBe('12,25 %');
    expect(formatRatePercent('0.125000')).toBe('12,5 %');
    expect(formatRatePercent('0.000000')).toBe('0 %');
    expect(formatRatePercent('-0.000000')).toBe('0 %');
    expect(formatRatePercent('+0.1225')).toBe('12,25 %');
    expect(formatRatePercent('0.0975')).toBe('9,75 %');
  });

  it('picks sensible default reminder kinds based on statutory eligibility', () => {
    expect(
      defaultReminderKind({
        fee_allowed: false,
        inkassovarsel_allowed: false,
        fee_bearing_notices_sent: 0,
      }),
    ).toBe('betalingspaminnelse');

    expect(
      defaultReminderKind({
        fee_allowed: true,
        inkassovarsel_allowed: true,
        fee_bearing_notices_sent: 0,
      }),
    ).toBe('purring');

    expect(
      defaultReminderKind({
        fee_allowed: true,
        inkassovarsel_allowed: true,
        fee_bearing_notices_sent: 1,
      }),
    ).toBe('inkassovarsel');
  });

  it('offers reminder and write-off actions only on eligible sales invoices', () => {
    expect(
      reminderRowActionLabel({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'ubetalt',
        overdue: true,
      }),
    ).toBe('Purring / inkassovarsel');

    expect(
      reminderRowActionLabel({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'betalt',
        overdue: false,
      }),
    ).toBe('Purringer');

    expect(
      reminderRowActionLabel({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'tapsfort',
        overdue: false,
      }),
    ).toBe('Purringer');

    expect(
      reminderRowActionLabel({
        status: 'utkast',
        document_type: 'faktura',
        payment_state: null,
        overdue: false,
      }),
    ).toBeNull();

    expect(
      reminderRowActionLabel({
        status: 'utstedt',
        document_type: 'kreditnota',
        payment_state: null,
        overdue: false,
      }),
    ).toBeNull();

    expect(
      canOfferWriteOff({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'delvis_betalt',
      }),
    ).toBe(true);

    expect(
      canOfferWriteOff({
        status: 'utstedt',
        document_type: 'faktura',
        payment_state: 'tapsfort',
      }),
    ).toBe(false);
  });

  it('provides clear labels, hints, and posting summaries', () => {
    expect(reminderKindLabel('inkassovarsel')).toBe('Inkassovarsel');
    expect(reminderKindLabel('toString' as never)).toBe('toString');
    expect(reminderKindLabel('constructor' as never)).toBe('constructor');
    expect(reminderKindHint('purring')).toContain('14 dager');
    expect(reminderSubmitLabel('betalingspaminnelse')).toContain('PDF');

    expect(
      summarizeReminderPosting({
        will_post_voucher: false,
        fee_amount: '0.00',
        interest_amount: '0.00',
      }),
    ).toContain('uten nytt bilag');

    expect(
      summarizeReminderPosting({
        will_post_voucher: true,
        fee_amount: '38.00',
        interest_amount: '15.20',
      }),
    ).toContain('3900');

    expect(
      summarizeReminderPosting({
        will_post_voucher: true,
        fee_amount: '0.00',
        interest_amount: '15.20',
      }),
    ).toContain('8050');
  });
});
