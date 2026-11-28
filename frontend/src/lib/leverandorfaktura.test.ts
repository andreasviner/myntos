import { describe, expect, it } from 'vitest';
import type { CashFlowType } from './api';
import {
  canPaySupplierInvoice,
  canReverseSupplierInvoice,
  isOpenSupplierState,
  purchaseCategories,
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
});
