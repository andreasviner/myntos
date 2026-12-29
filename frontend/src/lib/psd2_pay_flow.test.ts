import { describe, expect, it } from 'vitest';

import { ApiError } from './api';
import type { ConnectedBankAccount, Psd2FeeStatus, Psd2PaymentInstruction } from './api_bank_payments';
import {
  buildPsd2FeeConfirmMessage,
  buildPsd2FeeScheduleLine,
  buildPsd2WorkflowCallbackUrl,
  canBookPsd2Instruction,
  classifyPsd2ReturnOutcome,
  defaultDueDateIso,
  defaultSupplierFallbackMessage,
  earliestCrossBorderQuoteExpiry,
  estimatePsd2TargetFee,
  filterActivePsd2Accounts,
  formatConnectedAccountOption,
  formatFxQuoteCountdown,
  formatMoneyWithCurrency,
  formatPsd2FeeRate,
  groupApprovalBatches,
  inferSkattekravPurposeCode,
  isAmountExceedingBalance,
  isOcrNotSupportedError,
  isPsd2FeeConfirmHidden,
  parsePsd2PaymentReturnParams,
  pickDefaultPsd2AccountId,
  PSD2_FEE_AGREEMENT_HREF,
  rememberPsd2FeeConfirmHidden,
  safeQrImageSrc,
  stripPsd2CallbackParams,
} from './psd2_pay_flow';

function makeAccount(overrides: Partial<ConnectedBankAccount> = {}): ConnectedBankAccount {
  return {
    id: 1,
    company_id: 10,
    consent_id: 20,
    company_bank_account_id: 5,
    company_bank_account: '12345678903',
    provider: 'ztl',
    external_account_id: 'ext-1',
    name: 'Driftskonto',
    bic: 'DNBANOKK',
    bban: '12345678903',
    iban: 'NO6512345678903',
    country: 'NO',
    account_type: 'CURRENT',
    currency: 'NOK',
    owner_name: 'Test AS',
    booked_balance: '100000.00',
    available_balance: '95000.00',
    balance_currency: 'NOK',
    balance_fetched_at: '2026-05-13T08:00:00Z',
    last_synced_at: '2026-05-13T08:00:00Z',
    last_auto_sync_at: null,
    consent_status: 'aktiv',
    ...overrides,
  };
}

function makeInstruction(overrides: Partial<Psd2PaymentInstruction> = {}): Psd2PaymentInstruction {
  return {
    id: 101,
    company_id: 10,
    provider: 'ztl',
    kind: 'domestic',
    basket_group_id: null,
    payment_batch_id: null,
    consent_id: 20,
    connected_account_id: 1,
    payroll_run_id: null,
    supplier_invoice_id: null,
    mva_filing_id: null,
    settled_transaction_pk: null,
    external_payment_id: 'ztl-pay-1',
    external_approval_id: null,
    end_to_end_id: 'MYN-1',
    source_account: '12345678903',
    source_currency: 'NOK',
    creditor_name: 'Leverandør AS',
    creditor_account: '98765432103',
    creditor_bic: null,
    creditor_country: 'NO',
    amount: '2500.00',
    currency: 'NOK',
    due_date: '2026-05-20',
    remittance_type: 'ocr',
    kid: '2026112512',
    message: null,
    purpose_code: 'SUPP',
    cost_amount: null,
    cost_currency: null,
    exchange_rate: null,
    quote_expires_at: null,
    is_forward: false,
    fx_terms_accepted: false,
    insufficient_balance_warned: false,
    status: 'Unsigned',
    status_reason: null,
    status_reason_text: null,
    approval_status: null,
    approval_url: null,
    cancellation_status: null,
    cancellation_url: null,
    payroll_transactions: null,
    error_code: null,
    error_detail: null,
    last_ztl_request_id: null,
    last_status_at: null,
    created_at: '2026-05-13T08:00:00Z',
    updated_at: '2026-05-13T08:00:00Z',
    ...overrides,
  };
}

describe('psd2_pay_flow helpers', () => {
  it('filters only active and expiring-soon PSD2 consents and picks linked NOK default', () => {
    const accounts = [
      makeAccount({ id: 1, consent_status: 'utlopt' }),
      makeAccount({ id: 2, consent_status: 'aktiv', company_bank_account_id: null, currency: 'EUR' }),
      makeAccount({ id: 3, consent_status: 'utlop_snart', company_bank_account_id: 9, currency: 'NOK' }),
      makeAccount({ id: 4, consent_status: 'tilbakekalt' }),
    ];
    const active = filterActivePsd2Accounts(accounts);
    expect(active.map((a) => a.id)).toEqual([2, 3]);
    expect(pickDefaultPsd2AccountId(active)).toBe(3);
    expect(pickDefaultPsd2AccountId([])).toBeNull();
  });

  it('formats connected account options with Norwegian account number and available balance', () => {
    const label = formatConnectedAccountOption(makeAccount({ available_balance: '12500.50' }));
    expect(label).toContain('Driftskonto');
    expect(label).toContain('1234.56.78903');
    expect(label).toContain('Disponibelt:');
    expect(label).not.toContain('\u2014');
  });

  it('compares amounts against available balance using exact integer ore', () => {
    expect(isAmountExceedingBalance('95000.01', '95000.00', 'NOK', 'NOK')).toBe(true);
    expect(isAmountExceedingBalance('95000.00', '95000.00', 'NOK', 'NOK')).toBe(false);
    expect(isAmountExceedingBalance('100.00', null, 'NOK', 'NOK')).toBe(false);
    // Different currency does not trigger misleading direct comparison.
    expect(isAmountExceedingBalance('500000.00', '1000.00', 'EUR', 'NOK')).toBe(false);
  });

  it('clamps past due dates to today and preserves future dates', () => {
    expect(defaultDueDateIso('2026-04-01', '2026-05-13')).toBe('2026-05-13');
    expect(defaultDueDateIso('2026-06-10', '2026-05-13')).toBe('2026-06-10');
    expect(defaultDueDateIso(null, '2026-05-13')).toBe('2026-05-13');
  });

  it('infers VATX for MVA claims and TAXS for other Skatteetaten claims', () => {
    expect(inferSkattekravPurposeCode('MVA', 'Merverdiavgift 1. termin')).toBe('VATX');
    expect(inferSkattekravPurposeCode('ukjent', 'Value added tax')).toBe('VATX');
    expect(inferSkattekravPurposeCode('AGA', 'Arbeidsgiveravgift 2. termin')).toBe('TAXS');
  });

  it('formats FX quote countdowns accurately', () => {
    const now = Date.parse('2026-05-13T10:00:00Z');
    expect(formatFxQuoteCountdown('2026-05-13T10:02:15Z', now)).toEqual({
      expired: false,
      label: 'Kurs utløper om 2 min 15 sek',
    });
    expect(formatFxQuoteCountdown('2026-05-13T09:59:55Z', now)).toEqual({
      expired: true,
      label: 'Valutakursen har utløpt',
    });
  });

  it('picks earliest valid cross-border quote expiry by numeric epoch and ignores Failed rows', () => {
    expect(
      earliestCrossBorderQuoteExpiry([
        // Failed row with an already-expired timestamp must not poison active instructions.
        makeInstruction({
          id: 1,
          kind: 'cross_border',
          status: 'Failed',
          quote_expires_at: '2026-05-13T09:00:00Z',
        }),
        // 11:30+02:00 === 09:30Z (earlier than 10:00Z despite lexicographically greater string!).
        makeInstruction({
          id: 2,
          kind: 'cross_border',
          status: 'Unsigned',
          quote_expires_at: '2026-05-13T11:30:00+02:00',
        }),
        makeInstruction({
          id: 3,
          kind: 'cross_border',
          status: 'Unsigned',
          quote_expires_at: '2026-05-13T10:00:00Z',
        }),
        // Domestic or invalid timestamps are ignored.
        makeInstruction({
          id: 4,
          kind: 'domestic',
          status: 'Unsigned',
          quote_expires_at: '2026-05-13T08:00:00Z',
        }),
        makeInstruction({
          id: 5,
          kind: 'cross_border',
          status: 'Unsigned',
          quote_expires_at: 'not-a-timestamp',
        }),
      ]),
    ).toBe('2026-05-13T11:30:00+02:00');

    expect(
      earliestCrossBorderQuoteExpiry([
        makeInstruction({
          id: 1,
          kind: 'cross_border',
          status: 'Failed',
          quote_expires_at: '2026-05-13T09:00:00Z',
        }),
      ]),
    ).toBeNull();
  });

  it('groups payroll instructions separately from domestic and cross-border payments', () => {
    const groups = groupApprovalBatches([
      makeInstruction({ id: 1, kind: 'payroll', status: 'Unsigned' }),
      makeInstruction({ id: 2, kind: 'cross_border', status: 'Unsigned' }),
      makeInstruction({ id: 3, kind: 'domestic', status: 'Unsigned' }),
      makeInstruction({ id: 4, kind: 'domestic', status: 'Failed' }),
    ]);
    expect(groups).toEqual({
      payrollIds: [1],
      otherIds: [2, 3],
      hasCrossBorder: true,
    });
  });

  it('only accepts safe base64/data-image QR payloads', () => {
    expect(safeQrImageSrc('javascript:alert(1)')).toBeNull();
    expect(safeQrImageSrc('data:image/svg+xml;base64,PHN2Zz4=')).toBeNull();
    expect(safeQrImageSrc('data:image/png;base64,iVBORw0KGgo=')).toBe(
      'data:image/png;base64,iVBORw0KGgo=',
    );
  });

  it('estimates PSD2 transaction fees accurately for domestic, payroll, and cross-border targets', () => {
    const supplierEst = estimatePsd2TargetFee(
      {
        kind: 'supplier_invoices',
        companyId: 1,
        invoices: [
          {
            id: 1,
            invoice_number: 'F1',
            supplier_name: 'Norsk AS',
            amount: '1000.00',
            currency: 'NOK',
            due_date: '2026-12-20',
            payment_reference: null,
            supplier_bank_account: '12345678903',
            country: 'NO',
          },
          {
            id: 2,
            invoice_number: 'F2',
            supplier_name: 'GmbH',
            amount: '500.00',
            currency: 'EUR',
            due_date: '2026-12-20',
            payment_reference: null,
            supplier_bank_account: 'DE89370400440532013000',
            country: 'DE',
          },
        ],
      },
      null,
    );
    expect(supplierEst.domesticCount).toBe(1);
    expect(supplierEst.internationalCount).toBe(1);
    expect(supplierEst.totalExclVat).toBe('2.50');

    const payrollEst = estimatePsd2TargetFee(
      {
        kind: 'payroll_run',
        companyId: 1,
        runId: 9,
        period: '2026-12',
        payday: '2026-12-20',
        employeeCount: 3,
        totalNet: '90000.00',
        totalForskuddstrekk: '25000.00',
      },
      null,
      true,
    );
    expect(payrollEst.payrollCount).toBe(3);
    expect(payrollEst.domesticCount).toBe(1);
    expect(payrollEst.totalExclVat).toBe('17.50');
    expect(payrollEst.summaryText).not.toContain('\u2014');
  });

  it('uses backend env fee rates dynamically without hardcoding in schedule, estimates, or confirmation copy', () => {
    const customFeeStatus: Psd2FeeStatus = {
      company_id: 1,
      domestic_fee_nok: '3.75',
      payroll_fee_nok: '6.50',
      international_fee_nok: '1.25',
      billing_threshold_nok: '150.00',
      terms_version: 'psd2-fees-2026-12',
      fee_agreement_required: true,
      accepted: true,
      accepted_at: '2026-12-13T05:00:00Z',
      accepted_terms_version: 'psd2-fees-2026-12',
      billing_email: null,
      needs_reacceptance: false,
      unbilled_total_excl_vat: '14.75',
      unbilled_total_incl_vat: '18.44',
      unbilled_domestic_count: 2,
      unbilled_payroll_count: 0,
      unbilled_international_count: 1,
      remaining_to_threshold_nok: '135.25',
      threshold_reached: false,
      billed_total_excl_vat: '0.00',
      recent_entries: [],
    };

    expect(formatPsd2FeeRate('0.00')).toBe('0 kr');
    expect(formatPsd2FeeRate('3.75')).toContain('3,75');
    expect(PSD2_FEE_AGREEMENT_HREF).toBe('/organisasjon/#bankgebyr');

    const scheduleLine = buildPsd2FeeScheduleLine(customFeeStatus);
    expect(scheduleLine).toContain('3,75');
    expect(scheduleLine).toContain('6,50');
    expect(scheduleLine).toContain('1,25');
    expect(scheduleLine).toContain('150,00');
    expect(scheduleLine).not.toContain('2,50');
    expect(scheduleLine).not.toContain('5,00');
    expect(scheduleLine).not.toContain('\u2014');

    const est = estimatePsd2TargetFee(
      {
        kind: 'supplier_invoices',
        companyId: 1,
        invoices: [
          {
            id: 1,
            invoice_number: '5',
            supplier_name: 'Lindeman Technologies AS',
            amount: '61.25',
            currency: 'NOK',
            due_date: '2026-12-14',
            payment_reference: '2026113056',
            supplier_bank_account: '15203491244',
            country: 'NO',
          },
        ],
      },
      customFeeStatus,
    );
    expect(est.totalExclVat).toBe('3.75');

    const msgPaid = buildPsd2FeeConfirmMessage('61,25 kr', est.totalExclVat, est.totalExclVatOre);
    expect(msgPaid).toContain('61,25 kr');
    expect(msgPaid).toContain('3,75');
    expect(msgPaid).toContain('transaksjonsgebyr');
    expect(msgPaid).not.toContain('\u2014');

    const msgFree = buildPsd2FeeConfirmMessage('500,00 €', '0.00', 0n);
    expect(msgFree).toBe('Er du sikker? Dette vil koste 500,00 € + 0 kr i transaksjonsgebyr.');
  });

  it('tracks the per-user "Ikke vis denne igjen" fee confirmation preference cleanly', () => {
    const store = new Map<string, string>();
    const prevWindow = globalThis.window;
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        localStorage: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => {
            store.set(k, v);
          },
        },
      },
    });
    try {
      expect(isPsd2FeeConfirmHidden(null)).toBe(false);
      expect(isPsd2FeeConfirmHidden({ id: 7, hide_psd2_payment_fee_confirm: false })).toBe(false);
      expect(isPsd2FeeConfirmHidden({ id: 7, hide_psd2_payment_fee_confirm: true })).toBe(true);

      rememberPsd2FeeConfirmHidden(42);
      expect(isPsd2FeeConfirmHidden({ id: 42, hide_psd2_payment_fee_confirm: false })).toBe(true);
      expect(isPsd2FeeConfirmHidden({ id: 99, hide_psd2_payment_fee_confirm: false })).toBe(false);
    } finally {
      Object.defineProperty(globalThis, 'window', {
        configurable: true,
        value: prevWindow,
      });
    }
  });

  it('builds safe fallback messages and detects open_banking_ocr_not_supported errors', () => {
    expect(defaultSupplierFallbackMessage('5')).toBe('Faktura 5');
    expect(defaultSupplierFallbackMessage('Faktura 2026-0005')).toBe('Faktura 2026-0005');
    expect(defaultSupplierFallbackMessage('   ')).toBe('Faktura');

    const ocrErr = new ApiError(422, 'KID avvist', 'open_banking_ocr_not_supported');
    const otherErr = new ApiError(422, 'Annen feil', 'invalid_open_banking_request');
    expect(isOcrNotSupportedError(ocrErr)).toBe(true);
    expect(isOcrNotSupportedError(otherErr)).toBe(false);
    expect(isOcrNotSupportedError(new Error('network'))).toBe(false);
  });

  it('builds and strips BankID workflow callback URLs while preserving page context', () => {
    const cb = buildPsd2WorkflowCallbackUrl(
      'https://myntos.no/innkommende/?ehf=2&status=old#section',
      [42, 42, 43, -1, 0],
    );
    expect(cb).toBe('https://myntos.no/innkommende/?ehf=2&bank_flow=approve&bank_ids=42%2C43');

    const parsed = parsePsd2PaymentReturnParams('?ehf=2&bank_flow=approve&bank_ids=42,43&status=success');
    expect(parsed).toEqual({
      flow: 'approve',
      instructionIds: [42, 43],
      callbackStatus: 'success',
    });
    expect(parsePsd2PaymentReturnParams('?ehf=2&bank_flow=consent')).toBeNull();
    expect(parsePsd2PaymentReturnParams('?ehf=2')).toBeNull();

    expect(
      stripPsd2CallbackParams(
        'https://myntos.no/innkommende/?ehf=2&bank_flow=approve&bank_ids=42&status=success',
      ),
    ).toBe('/innkommende/?ehf=2');

    expect(
      stripPsd2CallbackParams(
        'https://myntos.no/mva/?bank_flow=approve&bank_ids=51',
        '#2026-t5',
      ),
    ).toBe('/mva/#2026-t5');

    // Rejects invalid hash fragments with spaces or missing leading '#'.
    expect(
      stripPsd2CallbackParams('https://myntos.no/mva/?bank_flow=approve', 'bad hash'),
    ).toBe('/mva/');
  });

  it('classifies BankID return outcomes cleanly for every bank status', () => {
    const scheduled = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'InProgress', due_date: '2026-12-14' })],
      'success',
      '2026-12-13',
    );
    expect(scheduled.kind).toBe('approved');
    expect(scheduled.tone).toBe('info');
    expect(scheduled.titleNb).toBe('Betalingen er godkjent i banken');
    expect(scheduled.messageNb).toContain('14. des. 2026');
    expect(scheduled.messageNb).not.toContain('\u2014');

    const immediate = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'Authorized', due_date: '2026-12-13' })],
      null,
      '2026-12-13',
    );
    expect(immediate.kind).toBe('approved');
    expect(immediate.messageNb).toContain('behandling i banken');

    const completed = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'Completed', settled_transaction_pk: null })],
      'success',
      '2026-12-13',
    );
    expect(completed.kind).toBe('completed');
    expect(completed.titleNb).toBe('Betalingen er gjennomført');

    const booked = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'Completed', settled_transaction_pk: 777 })],
      'success',
      '2026-12-13',
    );
    expect(booked.kind).toBe('completed');
    expect(booked.titleNb).toBe('Betalingen er gjennomført og bokført');

    const partly = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'CustomerActionRequired', status_reason: 'PartlySigned' })],
      'success',
      '2026-12-13',
    );
    expect(partly.kind).toBe('partly_signed');
    expect(partly.tone).toBe('warn');

    const aborted = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'Unsigned' })],
      'cancelled',
      '2026-12-13',
    );
    expect(aborted.kind).toBe('cancelled');
    expect(aborted.tone).toBe('warn');

    const rejected = classifyPsd2ReturnOutcome(
      [makeInstruction({ status: 'Rejected' })],
      'rejected',
      '2026-12-13',
    );
    expect(rejected.kind).toBe('rejected');
    expect(rejected.tone).toBe('err');

    const mixed = classifyPsd2ReturnOutcome(
      [
        makeInstruction({ id: 1, status: 'Completed' }),
        makeInstruction({ id: 2, status: 'Unsigned' }),
      ],
      null,
      '2026-12-13',
    );
    expect(mixed.kind).toBe('mixed');
    expect(mixed.messageNb).toContain('1 godkjent eller betalt, og 1 krever fortsatt oppfølging');

    const emptyCancelled = classifyPsd2ReturnOutcome([], 'cancelled', '2026-12-13');
    expect(emptyCancelled.kind).toBe('cancelled');
    const emptyUnknown = classifyPsd2ReturnOutcome([], null, '2026-12-13');
    expect(emptyUnknown.kind).toBe('unknown');
  });

  it('allows 1-click booking only for completed unbooked linked instructions', () => {
    expect(
      canBookPsd2Instruction(
        makeInstruction({ status: 'Completed', supplier_invoice_id: 9, settled_transaction_pk: null }),
      ),
    ).toBe(true);
    expect(
      canBookPsd2Instruction(
        makeInstruction({ status: 'InProgress', supplier_invoice_id: 9, settled_transaction_pk: null }),
      ),
    ).toBe(false);
    expect(
      canBookPsd2Instruction(
        makeInstruction({ status: 'Completed', supplier_invoice_id: 9, settled_transaction_pk: 123 }),
      ),
    ).toBe(false);
    expect(
      canBookPsd2Instruction(
        makeInstruction({ status: 'Completed', supplier_invoice_id: null, mva_filing_id: null, payroll_run_id: null }),
      ),
    ).toBe(false);
    // Optional link fields omitted (undefined) must never evaluate `undefined !== null` as true.
    const unlinkedOmitted = makeInstruction({ status: 'Completed', payroll_run_id: null });
    delete unlinkedOmitted.supplier_invoice_id;
    delete unlinkedOmitted.mva_filing_id;
    expect(canBookPsd2Instruction(unlinkedOmitted)).toBe(false);

    // Negative zero in foreign currencies must normalize to positive zero without a minus sign.
    const eurZero = formatMoneyWithCurrency('-0.00', 'EUR');
    expect(eurZero).not.toContain('-');
    expect(eurZero).not.toContain('\u2212');
  });
});
