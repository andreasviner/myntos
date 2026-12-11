import { describe, expect, it } from 'vitest';
import type { BankConsent } from './api_bank_payments';
import {
  SUPPORTED_PAYMENT_CURRENCIES,
  batchKindLabel,
  batchStatusBadge,
  canExportPain001,
  canUploadPain002,
  consentStatusBadge,
  countRenewableConsents,
  evaluateBatchApproval,
  isValidBic,
  isValidIban,
  isValidKid,
  isValidNorwegianAccount,
  itemKindLabel,
  ocrFormatLabel,
  ocrMatchBadge,
  reconciliationBadge,
  sumDecimalStrings,
} from './bank_payments';

describe('sumDecimalStrings (exact BigInt øre arithmetic)', () => {
  it('sums decimals without floating-point drift', () => {
    expect(sumDecimalStrings(['0.10', '0.20'])).toBe('0.30');
    expect(sumDecimalStrings(['1250.50', '49.50', '10000.01'])).toBe('11300.01');
  });

  it('handles Norwegian comma notation, spaces, negatives, and empty list', () => {
    expect(sumDecimalStrings([])).toBe('0.00');
    expect(sumDecimalStrings(['1 250,50', '-250,50'])).toBe('1000.00');
    expect(sumDecimalStrings(['-10.25', '-5.75'])).toBe('-16.00');
  });
});

describe('Norwegian mod-11 bank account & KID validation', () => {
  it('validates Norwegian accounts including Skatteetaten 7694.05.24802 and Norwegian IBAN', () => {
    expect(isValidNorwegianAccount('15062033158')).toBe(true);
    expect(isValidNorwegianAccount('1506.20.33158')).toBe(true);
    expect(isValidNorwegianAccount('NO6515062033158')).toBe(true);
    expect(isValidNorwegianAccount('7694.05.24802')).toBe(true);
    expect(isValidNorwegianAccount('15062033518')).toBe(false);
    expect(isValidNorwegianAccount('12345')).toBe(false);
  });

  it('validates MOD10 and MOD11 KID references', () => {
    expect(isValidKid('2026112512')).toBe(true); // MOD10
    expect(isValidKid('2026112519')).toBe(true); // MOD11
    expect(isValidKid('202603051000')).toBe(true);
    expect(isValidKid('2026112515')).toBe(false);
    expect(isValidKid('1')).toBe(false);
    expect(isValidKid('abc')).toBe(false);
  });

  it('validates international IBANs (mod-97) and BIC/SWIFT codes', () => {
    expect(isValidIban('NO93 8601 1117 947')).toBe(true);
    expect(isValidIban('DE89370400440532013000')).toBe(true);
    expect(isValidIban('DE89370400440532013001')).toBe(false);
    expect(isValidIban('15062033158')).toBe(false);

    expect(isValidBic('DNBANOKK')).toBe(true);
    expect(isValidBic('COBADEFFXXX')).toBe(true);
    expect(isValidBic('dnba nokk')).toBe(true);
    expect(isValidBic('BAD')).toBe(false);
    expect(isValidBic('12345678')).toBe(false);

    expect(SUPPORTED_PAYMENT_CURRENCIES).toContain('NOK');
    expect(SUPPORTED_PAYMENT_CURRENCIES).toContain('EUR');
    expect(SUPPORTED_PAYMENT_CURRENCIES).toContain('USD');
  });
});

describe('payment batch approval and export rules', () => {
  it('blocks self-approval when two-person control is required', () => {
    const batch = {
      status: 'utkast' as const,
      require_two_person_approval: true,
      created_by_user_id: 10,
    };
    expect(evaluateBatchApproval(batch, 10, true).allowed).toBe(false);
    expect(evaluateBatchApproval(batch, 10, true).reason).toContain('To-personers godkjenning');
    expect(evaluateBatchApproval(batch, 11, true)).toEqual({ allowed: true, reason: null });
  });

  it('allows single-person approval when two-person control is turned off', () => {
    const batch = {
      status: 'utkast' as const,
      require_two_person_approval: false,
      created_by_user_id: 10,
    };
    expect(evaluateBatchApproval(batch, 10, true)).toEqual({ allowed: true, reason: null });
    expect(evaluateBatchApproval(batch, 10, false).allowed).toBe(false);
  });

  it('gates pain.001 export and pain.002 upload on lifecycle status', () => {
    expect(canExportPain001({ status: 'utkast' })).toBe(false);
    expect(canExportPain001({ status: 'avvist' })).toBe(false);
    expect(canExportPain001({ status: 'godkjent' })).toBe(true);
    expect(canExportPain001({ status: 'eksportert' })).toBe(true);

    expect(canUploadPain002({ status: 'utkast' })).toBe(false);
    expect(canUploadPain002({ status: 'eksportert' })).toBe(true);
  });
});

describe('labels and Open Banking renewal reminders', () => {
  it('renders bokmål labels for batch, OCR, reconciliation, and consent states', () => {
    expect(batchStatusBadge('godkjent')).toEqual({ label: 'Godkjent', tone: 'ok' });
    expect(ocrMatchBadge('treff')).toEqual({ label: 'Treff på faktura', tone: 'ok' });
    expect(reconciliationBadge('avvik')).toEqual({ label: 'Avvik', tone: 'error' });
    expect(consentStatusBadge('utlop_snart')).toEqual({ label: 'Utløper snart', tone: 'warn' });
    expect(batchKindLabel('lonn')).toBe('Lønn og skattetrekk');
    expect(itemKindLabel('forskuddstrekk')).toBe('Forskuddstrekk (Skatteetaten)');
    expect(ocrFormatLabel('camt054')).toBe('ISO 20022 camt.054');
    expect(ocrFormatLabel('nets_ocr')).toBe('Nets OCR Giro');
  });

  it('counts consents needing renewal reminders', () => {
    const base: BankConsent = {
      id: 1,
      company_id: 1,
      provider: 'ztl',
      bank_account_id: 1,
      bank_account: '15062033158',
      external_consent_id: 'c1',
      status: 'aktiv',
      effective_status: 'aktiv',
      consent_url: null,
      valid_days: 180,
      granted_at: null,
      expires_at: null,
      last_synced_at: null,
      days_until_expiry: 120,
      needs_renewal_reminder: false,
      renewal_message: null,
      created_at: '2026-01-01T00:00:00Z',
    };
    expect(
      countRenewableConsents([
        base,
        { ...base, id: 2, needs_renewal_reminder: true, effective_status: 'utlop_snart' },
      ]),
    ).toBe(1);
  });
});
