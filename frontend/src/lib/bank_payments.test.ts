import { describe, expect, it } from 'vitest';
import type { BankAccountBalanceComparison } from './api_bank_payments';
import {
  buildLegacyBankkoblingRedirect,
  safePain001Filename,
  validatePaymentAccountInput,
} from './betalinger_page/labels';
import {
  SUPPORTED_PAYMENT_CURRENCIES,
  bankAccountDisplayName,
  batchKindLabel,
  batchStatusBadge,
  canDownloadPaymentProofPdf,
  canExportPain001,
  canUploadPain002,
  consentStatusBadge,
  evaluateBatchApproval,
  formatAutoSettledSentence,
  formatCountdownMmSs,
  formatSharedLedgerSummary,
  formatSingleAccountSyncSummary,
  formatSyncAllSummary,
  getBankUserIdGuide,
  groupSharedLedgerAccounts,
  hasSyncablePsd2Account,
  isPsd2Approvable,
  isPsd2Cancellable,
  isValidBic,
  isValidIban,
  isValidKid,
  isValidNorwegianAccount,
  itemKindLabel,
  needsInitialConsentSync,
  normaliseAndValidateBankUserId,
  ocrFormatLabel,
  ocrMatchBadge,
  onboardingStatusBadge,
  psd2PaymentKindLabel,
  psd2PaymentStatusBadge,
  psd2StatusReasonLabel,
  reconciliationBadge,
  remainingQuoteSeconds,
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
    expect(isValidNorwegianAccount('NO93 8601 1117 947')).toBe(true);
    expect(isValidNorwegianAccount('NO0015062033158')).toBe(false); // bad IBAN mod-97 check digits
    expect(isValidNorwegianAccount('7694.05.24802')).toBe(true);
    expect(isValidNorwegianAccount('15062033518')).toBe(false);
    expect(isValidNorwegianAccount('12345')).toBe(false);
  });

  it('validates payment form accounts (including NO IBANs), pain.001 filenames, and legacy redirects', () => {
    expect(validatePaymentAccountInput('1506.20.33158', 'NO')).toBeNull();
    expect(validatePaymentAccountInput('NO6515062033158', 'NO')).toBeNull();
    expect(validatePaymentAccountInput('DE89370400440532013000', 'DE')).toBeNull();
    expect(validatePaymentAccountInput('NO0015062033158', 'NO')).not.toBeNull();
    expect(validatePaymentAccountInput('NO9312345', 'NO')).not.toBeNull();
    expect(validatePaymentAccountInput('15062033518', 'NO')).not.toBeNull();
    expect(validatePaymentAccountInput('12345', 'NO')).not.toBeNull();
    expect(validatePaymentAccountInput('150620331580', 'NO')).not.toBeNull();
    expect(validatePaymentAccountInput('12345678', 'US')).toBeNull();
    expect(validatePaymentAccountInput('DE89370400440532013001', 'DE')).not.toBeNull();

    expect(safePain001Filename('BUNT-2026-001')).toBe('pain001-BUNT-2026-001.xml');
    expect(safePain001Filename('../bad/ref\r\n')).toBe('pain001-bad-ref.xml');
    expect(safePain001Filename('   ')).toBe('pain001-bunt.xml');

    expect(buildLegacyBankkoblingRedirect('', '')).toBeNull();
    expect(buildLegacyBankkoblingRedirect('', '#bankkobling')).toBe(
      '/organisasjon/#bankintegrasjon',
    );
    expect(
      buildLegacyBankkoblingRedirect('?bank_flow=approve&bank_ids=12,bad,-1,34&status=ok', ''),
    ).toBe('/organisasjon/?bank_flow=approve&status=ok&bank_ids=12%2C34#bankintegrasjon');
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

  it('allows single-person approval for managers when two-person control is turned off and blocks non-managers', () => {
    const batch = {
      status: 'utkast' as const,
      require_two_person_approval: false,
      created_by_user_id: 10,
    };
    expect(evaluateBatchApproval(batch, 10, true)).toEqual({ allowed: true, reason: null });
    const blocked = evaluateBatchApproval(batch, 10, false);
    expect(blocked.allowed).toBe(false);
    expect(blocked.reason).toBe('Bare Administrator eller Eier kan godkjenne betalingsbunter.');
    expect(blocked.reason).not.toContain('\u2014');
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
});

describe('PSD2 ZTL V2 status badges, FX countdowns, and action gates', () => {
  it('maps onboarding, payment, reason, and kind labels cleanly to bokmål', () => {
    expect(onboardingStatusBadge('Accepted')).toEqual({ label: 'Godkjent', tone: 'ok' });
    expect(onboardingStatusBadge('ManualHandling')).toEqual({
      label: 'Manuell gjennomgang',
      tone: 'warn',
    });
    expect(onboardingStatusBadge('Rejected')).toEqual({ label: 'Avvist / avbrutt', tone: 'error' });
    expect(onboardingStatusBadge('Cancelled')).toEqual({ label: 'Avsluttet', tone: 'neutral' });

    expect(psd2PaymentStatusBadge('Unsigned')).toEqual({
      label: 'Klar for godkjenning',
      tone: 'warn',
    });
    expect(psd2PaymentStatusBadge('PartlySigned')).toEqual({
      label: 'Venter på 2. godkjenner',
      tone: 'warn',
    });
    expect(psd2PaymentStatusBadge('Completed')).toEqual({ label: 'Betalt', tone: 'ok' });
    expect(psd2PaymentStatusBadge('Failed')).toEqual({
      label: 'Feilet ved opprettelse',
      tone: 'error',
    });

    expect(psd2StatusReasonLabel('InsufficientFunds')).toContain('dekning');
    expect(psd2StatusReasonLabel('CancelledByUser')).toContain('Kansellert');
    expect(psd2StatusReasonLabel(null)).toBeNull();

    expect(psd2PaymentKindLabel('domestic')).toBe('Innenlandsbetaling');
    expect(psd2PaymentKindLabel('cross_border')).toBe('Utland / valuta');
    expect(psd2PaymentKindLabel('payroll')).toBe('Lønnsutbetaling');
  });

  it('computes live FX quote countdown and mm:ss formatting', () => {
    const now = Date.parse('2026-12-11T10:00:00Z');
    expect(remainingQuoteSeconds(null, now)).toBeNull();
    expect(remainingQuoteSeconds('not-a-date', now)).toBeNull();
    expect(remainingQuoteSeconds('2026-12-11T10:03:05Z', now)).toBe(185);
    expect(remainingQuoteSeconds('2026-12-11T09:59:50Z', now)).toBe(0);

    expect(formatCountdownMmSs(185)).toBe('03:05');
    expect(formatCountdownMmSs(0)).toBe('00:00');
    expect(formatCountdownMmSs(-10)).toBe('00:00');
  });

  it('gates BankID approval and cancellation strictly by ZTL lifecycle state', () => {
    expect(isPsd2Approvable('Unsigned', null)).toBe(true);
    expect(isPsd2Approvable('PartlySigned', null)).toBe(true);
    expect(isPsd2Approvable('CustomerActionRequired', 'PartlySigned')).toBe(true);
    expect(isPsd2Approvable('CustomerActionRequired', 'SmsConfirmationRequired')).toBe(false);
    expect(isPsd2Approvable('Authorized', null)).toBe(false);
    expect(isPsd2Approvable('Completed', null)).toBe(false);
    expect(isPsd2Approvable('Failed', null)).toBe(false);

    expect(isPsd2Cancellable('Unsigned')).toBe(true);
    expect(isPsd2Cancellable('Scheduled')).toBe(true);
    expect(isPsd2Cancellable('Authorized')).toBe(true);
    expect(isPsd2Cancellable('Completed')).toBe(false);
    expect(isPsd2Cancellable('Cancelled')).toBe(false);
    expect(isPsd2Cancellable('Rejected')).toBe(false);
  });

  it('allows payment proof PDF download only for cross-border FX payments in progress or completed', () => {
    expect(
      canDownloadPaymentProofPdf({
        kind: 'cross_border',
        external_payment_id: 'fx-1',
        status: 'InProgress',
      }),
    ).toBe(true);
    expect(
      canDownloadPaymentProofPdf({
        kind: 'cross_border',
        external_payment_id: 'fx-1',
        status: 'Completed',
      }),
    ).toBe(true);
    expect(
      canDownloadPaymentProofPdf({
        kind: 'cross_border',
        external_payment_id: 'fx-1',
        status: 'Unsigned',
      }),
    ).toBe(false);
    expect(
      canDownloadPaymentProofPdf({
        kind: 'cross_border',
        external_payment_id: null,
        status: 'Completed',
      }),
    ).toBe(false);
    expect(
      canDownloadPaymentProofPdf({
        kind: 'domestic',
        external_payment_id: 'pay-1',
        status: 'Completed',
      }),
    ).toBe(false);
  });

  it('returns tailored userId guidance and validates DNB Bedrift format upfront', () => {
    const dnbBiz = getBankUserIdGuide({ bic: 'DNBANOKK', platform: 'DNB', usage: 'BUSINESS' });
    expect(dnbBiz.dnbBusinessFormatRequired).toBe(true);
    expect(dnbBiz.placeholder).toContain('TB12345');
    expect(dnbBiz.steps.length).toBeGreaterThanOrEqual(2);

    const dnbPriv = getBankUserIdGuide({ bic: 'DNBANOKK', platform: 'DNB', usage: 'PRIVATE' });
    expect(dnbPriv.dnbBusinessFormatRequired).toBe(false);
    expect(dnbPriv.label).toContain('Fødselsnummer');

    const danskeDist = getBankUserIdGuide({ bic: 'DABANO22', branch: 'DISTRICT' });
    expect(danskeDist.title).toContain('District');

    const evry = getBankUserIdGuide({ bic: 'SGFSNO21', platform: 'EVRY', country: 'NO' });
    expect(evry.label).toContain('Fødselsnummer');

    expect(
      normaliseAndValidateBankUserId({
        rawValue: '010190 12345',
        bic: 'DNBANOKK',
        usage: 'BUSINESS',
      }).error,
    ).toContain('7-tegns bruker-ID');

    expect(
      normaliseAndValidateBankUserId({
        rawValue: 'tb 12345',
        bic: 'DNBANOKK',
        usage: 'BUSINESS',
      }),
    ).toEqual({ value: 'TB12345', error: null });

    expect(
      normaliseAndValidateBankUserId({
        rawValue: '010190 12345',
        bic: 'SGFSNO21',
        platform: 'EVRY',
        usage: 'BUSINESS',
      }),
    ).toEqual({ value: '01019012345', error: null });
  });

  it('detects syncable PSD2 accounts and when initial consent sync is needed', () => {
    expect(hasSyncablePsd2Account(null)).toBe(false);
    expect(
      hasSyncablePsd2Account({
        configured: false,
        active_consents_count: 1,
        connected_accounts: [
          { company_bank_account_id: 4, consent_status: 'aktiv' } as never,
        ],
      }),
    ).toBe(false);
    expect(
      hasSyncablePsd2Account({
        configured: true,
        active_consents_count: 1,
        connected_accounts: [
          { company_bank_account_id: null, consent_status: 'aktiv' } as never,
        ],
      }),
    ).toBe(false);
    expect(
      hasSyncablePsd2Account({
        configured: true,
        active_consents_count: 1,
        connected_accounts: [
          { company_bank_account_id: 4, consent_status: 'aktiv' } as never,
        ],
      }),
    ).toBe(true);

    expect(
      needsInitialConsentSync([{ company_bank_account_id: null, last_synced_at: null }]),
    ).toBe(false);
    expect(
      needsInitialConsentSync([
        { company_bank_account_id: 4, last_synced_at: '2026-12-13T04:00:00Z' },
      ]),
    ).toBe(false);
    expect(
      needsInitialConsentSync([{ company_bank_account_id: 4, last_synced_at: null }]),
    ).toBe(true);
  });

  it('formats AIS sync and auto-settled KID invoice summaries cleanly', () => {
    expect(formatAutoSettledSentence(0, 0)).toBe('');
    expect(formatAutoSettledSentence(1, 0)).toBe(
      '1 faktura ble automatisk merket som betalt (KID og beløp).',
    );
    expect(formatAutoSettledSentence(2, 0)).toBe(
      '2 fakturaer ble automatisk merket som betalt (KID og beløp).',
    );
    expect(formatAutoSettledSentence(0, 1)).toBe(
      '1 leverandørfaktura ble automatisk merket som betalt (KID og beløp).',
    );
    expect(formatAutoSettledSentence(1, 2)).toBe(
      '1 faktura og 2 leverandørfakturaer ble automatisk merket som betalt (KID og beløp).',
    );

    const summary = formatSyncAllSummary(
      {
        accounts_synced: 1,
        accounts_skipped: 0,
        accounts_failed: 0,
        total_lines_new: 3,
        total_lines_known: 5,
        kid_invoice_matches_count: 2,
        auto_settled_invoices_count: 1,
        auto_settled_supplier_invoices_count: 0,
      },
      { prefix: 'Tilbake fra banken.', includeKnown: true },
    );
    expect(summary).toContain('Tilbake fra banken.');
    expect(summary).toContain('Synkroniserte 1 konto: 3 nye bevegelser (5 fantes fra før).');
    expect(summary).toContain('1 faktura ble automatisk merket som betalt (KID og beløp).');
    expect(summary).toContain('1 KID-treff krever gjennomgang under Bankavstemming.');
    expect(summary).not.toContain('\u2014');

    const single = formatSingleAccountSyncSummary({
      from_date: '2026-12-01',
      to_date: '2026-12-13',
      lines_new: 1,
      lines_known: 2,
      skipped_unbooked: 1,
      auto_settled_invoices_count: 1,
      auto_settled_supplier_invoices_count: 0,
    });
    expect(single).toContain('Synkronisert (2026-12-01–2026-12-13): 1 ny bevegelse');
    expect(single).toContain('1 faktura ble automatisk merket som betalt (KID og beløp).');
  });
});

describe('shared GL account balance grouping (Samlet under)', () => {
  const makeRow = (
    overrides: Partial<BankAccountBalanceComparison>,
  ): BankAccountBalanceComparison => ({
    company_id: 1,
    bank_account_id: 1,
    account: '15062033158',
    label: 'Driftskonto',
    currency: 'NOK',
    ledger_account_number: '1920',
    ledger_account_description: 'Bankinnskudd',
    as_of: '2026-03-31',
    gl_balance: '15000.00',
    statement_closing_balance: '10000.00',
    statement_date: '2026-03-31',
    statement_id: 10,
    difference: '0.00',
    unmatched_line_count: 0,
    status: 'avstemt',
    shared_ledger_account: true,
    shared_bank_account_count: 2,
    combined_bank_balance: '15000.00',
    combined_difference: '0.00',
    ...overrides,
  });

  it('ignores single accounts on distinct GL accounts and groups shared accounts accurately', () => {
    const solo = makeRow({
      bank_account_id: 9,
      ledger_account_number: '1921',
      shared_ledger_account: false,
      shared_bank_account_count: 1,
      gl_balance: '5000.00',
      statement_closing_balance: '5000.00',
      combined_bank_balance: '5000.00',
      combined_difference: '0.00',
    });
    const drift = makeRow({
      bank_account_id: 1,
      account: '15062033158',
      label: 'Driftskonto',
      statement_closing_balance: '10000.10',
      gl_balance: '15000.30',
      combined_bank_balance: '15000.30',
      combined_difference: '0.00',
    });
    const spare = makeRow({
      bank_account_id: 2,
      account: '98765432103',
      label: 'Sparekonto',
      statement_closing_balance: '5000.20',
      gl_balance: '15000.30',
      combined_bank_balance: '15000.30',
      combined_difference: '0.00',
    });

    const groups = groupSharedLedgerAccounts([solo, drift, spare]);
    expect(groups).toHaveLength(1);
    const group = groups[0]!;
    expect(group.ledgerAccountNumber).toBe('1920');
    expect(group.accounts.map((a) => a.bank_account_id)).toEqual([1, 2]);
    expect(group.combinedBankBalance).toBe('15000.30');
    expect(group.combinedDifference).toBe('0.00');
    expect(group.status).toBe('avstemt');
    expect(group.missingStatementCount).toBe(0);

    const summary = formatSharedLedgerSummary(group);
    expect(summary).toContain('Driftskonto og Sparekonto');
    expect(summary).toContain('1920');
    expect(summary).toContain('Samlet banksaldo');
    expect(summary).not.toContain('\u2014');
  });

  it('computes exact øre discrepancy and tracks missing statements gracefully', () => {
    const drift = makeRow({
      bank_account_id: 1,
      label: null,
      account: '15062033158',
      gl_balance: '12000.00',
      statement_closing_balance: '10000.00',
      combined_bank_balance: undefined,
      combined_difference: undefined,
    });
    const spare = makeRow({
      bank_account_id: 2,
      label: 'Sparekonto',
      account: '98765432103',
      gl_balance: '12000.00',
      statement_closing_balance: null,
      statement_date: null,
      statement_id: null,
      difference: null,
      status: 'mangler_utskrift',
      combined_bank_balance: undefined,
      combined_difference: undefined,
    });

    expect(bankAccountDisplayName(drift)).toBe('1506.20.33158');
    expect(bankAccountDisplayName(spare)).toBe('Sparekonto');

    const groups = groupSharedLedgerAccounts([drift, spare]);
    expect(groups).toHaveLength(1);
    const group = groups[0]!;
    expect(group.combinedBankBalance).toBe('10000.00');
    expect(group.combinedDifference).toBe('2000.00');
    expect(group.status).toBe('avvik');
    expect(group.missingStatementCount).toBe(1);
    expect(formatSharedLedgerSummary(group)).toContain('1 mangler kontoutskrift');
  });
});
