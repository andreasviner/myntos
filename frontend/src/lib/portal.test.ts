import { afterEach, describe, expect, it, vi } from 'vitest';
import type { InkassoCase } from './api_portal';
import {
  formatCurrencyAmount,
  formatTimestampNb,
  paymentStatusMeta,
  quoteStatusMeta,
  readReceiptSummary,
  reminderKindLabel,
  shareLinkStatusMeta,
  summarizeInkassoCases,
  validateAutoPurringDays,
} from './portal';

describe('portal helpers', () => {
  it('maps invoice payment statuses to bokmål badges', () => {
    expect(paymentStatusMeta('betalt')).toEqual({ label: 'Betalt', tone: 'ok' });
    expect(paymentStatusMeta('delvis_betalt')).toEqual({ label: 'Delvis betalt', tone: 'warn' });
    expect(paymentStatusMeta('ubetalt')).toEqual({ label: 'Ubetalt', tone: 'warn' });
    expect(paymentStatusMeta('kreditert')).toEqual({ label: 'Kreditert', tone: 'neutral' });
    expect(paymentStatusMeta('tapsfort')).toEqual({ label: 'Tapsført', tone: 'neutral' });
  });

  it('maps quote statuses and handles expired open quotes', () => {
    expect(quoteStatusMeta('sendt', false)).toEqual({ label: 'Venter på svar', tone: 'warn' });
    expect(quoteStatusMeta('sendt', true)).toEqual({ label: 'Utløpt', tone: 'danger' });
    expect(quoteStatusMeta('akseptert', true)).toEqual({ label: 'Akseptert', tone: 'ok' });
    expect(quoteStatusMeta('avslatt', false)).toEqual({ label: 'Avslått', tone: 'danger' });
  });

  it('formats share link status and read receipts cleanly', () => {
    expect(shareLinkStatusMeta({ is_active: true, revoked_at: null })).toEqual({
      label: 'Aktiv',
      tone: 'ok',
    });
    expect(shareLinkStatusMeta({ is_active: false, revoked_at: '2026-05-01T10:00:00Z' })).toEqual({
      label: 'Tilbakekalt',
      tone: 'neutral',
    });
    expect(shareLinkStatusMeta({ is_active: false, revoked_at: null })).toEqual({
      label: 'Utløpt',
      tone: 'warn',
    });

    expect(readReceiptSummary({ view_count: 0, first_viewed_at: null })).toBe('Ikke åpnet ennå');
    expect(readReceiptSummary({ view_count: 1, first_viewed_at: '2026-05-01T10:00:00Z' })).toBe(
      'Åpnet 1 gang',
    );
    expect(readReceiptSummary({ view_count: 4, first_viewed_at: '2026-05-01T10:00:00Z' })).toBe(
      'Åpnet 4 ganger',
    );
  });

  it('enforces Norwegian 14-day statutory rules in auto-purring validation', () => {
    expect(
      validateAutoPurringDays({ reminderDays: 7, purringDays: 15, inkassovarselDays: 30 }),
    ).toBeNull();
    expect(
      validateAutoPurringDays({ reminderDays: 7, purringDays: 14, inkassovarselDays: 28 }),
    ).toBeNull();

    expect(
      validateAutoPurringDays({ reminderDays: 5, purringDays: 10, inkassovarselDays: 30 }),
    ).toContain('14 dager');
    expect(
      validateAutoPurringDays({ reminderDays: 16, purringDays: 15, inkassovarselDays: 30 }),
    ).toContain('før formell purring');
    expect(
      validateAutoPurringDays({ reminderDays: 7, purringDays: 15, inkassovarselDays: 25 }),
    ).toContain('minst 14 dager etter formell purring');
  });

  it('labels reminder kinds and summarizes inkasso readiness', () => {
    expect(reminderKindLabel('betalingspaminnelse')).toBe('Betalingspåminnelse');
    expect(reminderKindLabel('purring')).toBe('Purring');
    expect(reminderKindLabel('inkassovarsel')).toBe('Inkassovarsel');

    const sampleCases = [
      { ready_for_inkasso: true } as InkassoCase,
      { ready_for_inkasso: false } as InkassoCase,
      { ready_for_inkasso: true } as InkassoCase,
    ];
    expect(summarizeInkassoCases(sampleCases)).toEqual({
      totalCases: 3,
      readyCount: 2,
      notReadyCount: 1,
    });
  });

  it('formats timestamps and currencies safely', () => {
    expect(formatTimestampNb(null)).toBe('–');
    expect(formatTimestampNb('2026-06-15T12:30:00Z')).toMatch(/2026/);
    expect(formatCurrencyAmount('1250.00', 'NOK')).toContain('1');
    expect(formatCurrencyAmount('500.50', 'EUR')).toBe('EUR 500,50');
    expect(formatCurrencyAmount('500.50', ' eur ')).toBe('EUR 500,50');
    expect(formatCurrencyAmount('', 'NOK')).toBe('');
    expect(formatCurrencyAmount('-0.00', 'NOK')).not.toContain('-');
    expect(formatCurrencyAmount('-0.00', 'EUR')).toBe('EUR 0,00');
    expect(readReceiptSummary({ view_count: -1, first_viewed_at: '2026-05-01T10:00:00Z' })).toBe(
      'Ikke åpnet ennå',
    );
  });

  it('localizes auto-purring validation messages in English mode', () => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang: 'en' } } });
    expect(
      validateAutoPurringDays({ reminderDays: 0, purringDays: 14, inkassovarselDays: 28 }),
    ).toContain('between 1 and 180 days');
    expect(
      validateAutoPurringDays({ reminderDays: 7, purringDays: 10, inkassovarselDays: 28 }),
    ).toContain('Debt Collection Regulation § 1-2');
    expect(
      validateAutoPurringDays({ reminderDays: 7, purringDays: 15, inkassovarselDays: 20 }),
    ).toContain('Debt Collection Regulation § 1-3');
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});
