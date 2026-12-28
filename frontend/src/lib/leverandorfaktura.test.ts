import { describe, expect, it } from 'vitest';
import type { CashFlowType, SupplierInvoice } from './api';
import {
  canApplyPrepayment,
  canOffsetCreditNote,
  canPaySupplierInvoice,
  canReversePrepayment,
  canReverseSupplierInvoice,
  estimateNokFromForeign,
  estimateSupplierPaymentFxDiff,
  formatCurrencyAmount,
  formatExchangeRate,
  isOpenSupplierState,
  matchingOpenInvoicesForCreditNote,
  matchingOpenInvoicesForPrepayment,
  minDecimalAmount,
  prepaymentStatusLabel,
  prepaymentStatusTone,
  purchaseCategories,
  revaluationKindLabel,
  supplierStateLabel,
  supplierStateTone,
} from './leverandorfaktura';

const SAMPLE_TYPES: CashFlowType[] = [
  {
    code: 'varekjop',
    label: 'Varekjøp',
    direction: 'ut',
    books_as: 'ut',
    account_number: '4000',
    default_tax_code: '1',
    note: '',
    reverses: null,
  },
  {
    code: 'retur_varekjop',
    label: 'Retur varekjøp',
    direction: 'inn',
    books_as: 'ut',
    account_number: '4000',
    default_tax_code: '1',
    note: '',
    reverses: 'varekjop',
  },
  {
    code: 'salg_tjenester',
    label: 'Salg tjenester',
    direction: 'inn',
    books_as: 'inn',
    account_number: '3000',
    default_tax_code: '3',
    note: '',
    reverses: null,
  },
  {
    code: 'kreditnota_tjenester',
    label: 'Kreditnota tjenester',
    direction: 'ut',
    books_as: 'inn',
    account_number: '3000',
    default_tax_code: '3',
    note: '',
    reverses: 'salg_tjenester',
  },
];

describe('supplier invoice presentation helpers', () => {
  it('maps every derived payment state to a Norwegian label and tone', () => {
    expect(supplierStateLabel('ubetalt')).toBe('Ubetalt');
    expect(supplierStateLabel('delvis_betalt')).toBe('Delvis betalt');
    expect(supplierStateLabel('betalt')).toBe('Betalt');
    expect(supplierStateLabel('forfalt')).toBe('Forfalt');
    expect(supplierStateLabel('reversert')).toBe('Reversert');

    expect(supplierStateTone('betalt')).toBe('ok');
    expect(supplierStateTone('forfalt')).toBe('danger');
    expect(supplierStateTone('ubetalt')).toBe('warn');
    expect(supplierStateTone('delvis_betalt')).toBe('warn');
    expect(supplierStateTone('reversert')).toBe('muted');
  });

  it('treats ubetalt, delvis_betalt and forfalt as open and payable', () => {
    expect(isOpenSupplierState('ubetalt')).toBe(true);
    expect(isOpenSupplierState('delvis_betalt')).toBe(true);
    expect(isOpenSupplierState('forfalt')).toBe(true);
    expect(isOpenSupplierState('betalt')).toBe(false);
    expect(isOpenSupplierState('reversert')).toBe(false);

    expect(canPaySupplierInvoice({ payment_state: 'forfalt' })).toBe(true);
    expect(canPaySupplierInvoice({ payment_state: 'betalt' })).toBe(false);
    expect(canPaySupplierInvoice({ payment_state: 'reversert' })).toBe(false);
  });

  it('allows reversing only when not already reversed and no payments stand', () => {
    expect(canReverseSupplierInvoice({ payment_state: 'ubetalt', payments: [] })).toBe(true);
    expect(canReverseSupplierInvoice({ payment_state: 'forfalt', payments: [] })).toBe(true);
    expect(canReverseSupplierInvoice({ payment_state: 'reversert', payments: [] })).toBe(false);
    expect(
      canReverseSupplierInvoice({
        payment_state: 'delvis_betalt',
        payments: [
          {
            voucher_id: 1,
            voucher_no: '2026-0001',
            paid_on: '2026-06-01',
            amount: '500.00',
            payment_account: '1920',
          },
        ],
      }),
    ).toBe(false);
  });

  it('filters purchase categories separately for invoices and credit notes', () => {
    expect(purchaseCategories(SAMPLE_TYPES, false).map((t) => t.code)).toEqual(['varekjop']);
    expect(purchaseCategories(SAMPLE_TYPES, true).map((t) => t.code)).toEqual([
      'varekjop',
      'retur_varekjop',
    ]);
  });

  it('maps supplier prepayment statuses and enforces application/reversal guards', () => {
    expect(prepaymentStatusLabel('apen')).toBe('Åpen');
    expect(prepaymentStatusLabel('delvis_avregnet')).toBe('Delvis avregnet');
    expect(prepaymentStatusLabel('avregnet')).toBe('Avregnet');
    expect(prepaymentStatusLabel('reversert')).toBe('Reversert');
    expect(prepaymentStatusTone('avregnet')).toBe('ok');
    expect(prepaymentStatusTone('apen')).toBe('warn');
    expect(prepaymentStatusTone('reversert')).toBe('muted');

    expect(canApplyPrepayment({ status: 'apen', remaining_amount: '5000.00' })).toBe(true);
    expect(canApplyPrepayment({ status: 'delvis_avregnet', remaining_amount: '1500.00' })).toBe(
      true,
    );
    expect(canApplyPrepayment({ status: 'avregnet', remaining_amount: '0.00' })).toBe(false);
    expect(canApplyPrepayment({ status: 'reversert', remaining_amount: '0.00' })).toBe(false);

    expect(canReversePrepayment({ status: 'apen', applications: [] })).toBe(true);
    expect(canReversePrepayment({ status: 'reversert', applications: [] })).toBe(false);
    expect(
      canReversePrepayment({
        status: 'delvis_avregnet',
        applications: [
          {
            id: 1,
            prepayment_id: 10,
            supplier_invoice_id: 5,
            supplier_invoice_number: 'F-1',
            applied_amount: '1000.00',
            applied_date: '2026-04-10',
            voucher_id: 99,
            voucher_no: '2026-0010',
            reversed_by_voucher_id: null,
            reversed_by_voucher_no: null,
            created_at: '2026-04-10T10:00:00Z',
          },
        ],
      }),
    ).toBe(false);
    expect(
      canReversePrepayment({
        status: 'apen',
        applications: [
          {
            id: 1,
            prepayment_id: 10,
            supplier_invoice_id: 5,
            supplier_invoice_number: 'F-1',
            applied_amount: '1000.00',
            applied_date: '2026-04-10',
            voucher_id: 99,
            voucher_no: '2026-0010',
            reversed_by_voucher_id: 100,
            reversed_by_voucher_no: '2026-0011',
            created_at: '2026-04-10T10:00:00Z',
          },
        ],
      }),
    ).toBe(true);

    const sampleInvoices = [
      { id: 1, party_id: 7, is_credit_note: false, payment_state: 'ubetalt', outstanding: '3000.00' },
      { id: 2, party_id: 7, is_credit_note: true, payment_state: 'ubetalt', outstanding: '500.00' },
      { id: 3, party_id: 8, is_credit_note: false, payment_state: 'ubetalt', outstanding: '2000.00' },
      { id: 4, party_id: 7, is_credit_note: false, payment_state: 'betalt', outstanding: '0.00' },
    ] as unknown as SupplierInvoice[];
    expect(matchingOpenInvoicesForPrepayment({ party_id: 7 }, sampleInvoices).map((i) => i.id)).toEqual([
      1,
    ]);
  });

  it('formats foreign currencies, estimates NOK, and computes realized FX gain/loss on 8060/8160', () => {
    expect(formatCurrencyAmount('1250.50', 'EUR')).toContain('EUR');
    expect(formatCurrencyAmount('1250.50', 'EUR')).toContain('250,50');
    expect(formatExchangeRate('11.452500')).toBe('11,4525');
    expect(formatExchangeRate('0.068125')).toBe('0,068125');

    expect(estimateNokFromForeign('100,00', '11,4525')).toBe('1145.25');
    expect(estimateNokFromForeign('0', '11.50')).toBeNull();

    // Regular supplier invoice: lower actual NOK paid = gain on 8060; higher = loss on 8160.
    expect(estimateSupplierPaymentFxDiff('1150.00', '1100.00', false)).toEqual({
      kind: 'gain',
      amount: '50.00',
      account: '8060',
    });
    expect(estimateSupplierPaymentFxDiff('1150.00', '1200.00', false)).toEqual({
      kind: 'loss',
      amount: '50.00',
      account: '8160',
    });
    expect(estimateSupplierPaymentFxDiff('1150.00', '1150.00', false)).toEqual({
      kind: 'none',
      amount: '0.00',
      account: null,
    });

    // Supplier credit note: higher actual NOK refunded = gain on 8060; lower = loss on 8160.
    expect(estimateSupplierPaymentFxDiff('1000.00', '1040.00', true)).toEqual({
      kind: 'gain',
      amount: '40.00',
      account: '8060',
    });
    expect(estimateSupplierPaymentFxDiff('1000.00', '960.00', true)).toEqual({
      kind: 'loss',
      amount: '40.00',
      account: '8160',
    });

    expect(revaluationKindLabel('kundefordring')).toBe('Kundefordring (1500)');
    expect(revaluationKindLabel('leverandorgjeld')).toBe('Leverandørgjeld (2400)');
  });

  it('filters matching open supplier invoices for credit-note offset and picks exact decimal minimum', () => {
    expect(
      canOffsetCreditNote({
        is_credit_note: true,
        reversed_by_voucher_id: null,
        payment_state: 'ubetalt',
        outstanding: '500.00',
      }),
    ).toBe(true);
    expect(
      canOffsetCreditNote({
        is_credit_note: false,
        reversed_by_voucher_id: null,
        payment_state: 'ubetalt',
        outstanding: '500.00',
      }),
    ).toBe(false);
    expect(
      canOffsetCreditNote({
        is_credit_note: true,
        reversed_by_voucher_id: 99,
        payment_state: 'reversert',
        outstanding: '0.00',
      }),
    ).toBe(false);

    const invoices = [
      {
        id: 10,
        party_id: 7,
        currency: 'NOK',
        is_credit_note: false,
        reversed_by_voucher_id: null,
        payment_state: 'ubetalt',
        outstanding: '1200.50',
      },
      {
        id: 11,
        party_id: 7,
        currency: 'EUR',
        is_credit_note: false,
        reversed_by_voucher_id: null,
        payment_state: 'ubetalt',
        outstanding: '400.00',
      },
      {
        id: 12,
        party_id: 8,
        currency: 'NOK',
        is_credit_note: false,
        reversed_by_voucher_id: null,
        payment_state: 'ubetalt',
        outstanding: '900.00',
      },
      {
        id: 13,
        party_id: 7,
        currency: 'NOK',
        is_credit_note: true,
        reversed_by_voucher_id: null,
        payment_state: 'ubetalt',
        outstanding: '300.00',
      },
    ] as unknown as SupplierInvoice[];

    expect(
      matchingOpenInvoicesForCreditNote({ id: 13, party_id: 7, currency: 'NOK' }, invoices).map(
        (i) => i.id,
      ),
    ).toEqual([10]);
    expect(minDecimalAmount('500.00', '1200.50')).toBe('500.00');
    expect(minDecimalAmount('1200.50', '350.25')).toBe('350.25');
  });
});
