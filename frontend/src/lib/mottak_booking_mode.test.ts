import { afterEach, describe, expect, it, vi } from 'vitest';

import * as api from './api';
import {
  parseMailBookingMode,
  parseMailPaymentMethod,
  parsePaidByRole,
  privateOutlayHintText,
} from './mottak_booking_mode';
import { wireBookedSupplierInvoicePayButton } from './mottak_ehf_actions';
import { resolvePrivateOutlayContra } from './mottak_posting_preview';
import * as psd2 from './psd2_pay_flow';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('mottak_booking_mode helpers', () => {
  it('parses booking mode, payment method, and payer role safely', () => {
    expect(parseMailBookingMode('private_outlay')).toBe('private_outlay');
    expect(parseMailBookingMode('supplier_invoice')).toBe('supplier_invoice');
    expect(parseMailBookingMode('paid')).toBe('paid');
    expect(parseMailBookingMode('unknown')).toBe('paid');

    expect(parseMailPaymentMethod('kredittkort')).toBe('kredittkort');
    expect(parseMailPaymentMethod('kontant')).toBe('kontant');
    expect(parseMailPaymentMethod('bank')).toBe('bank');

    expect(parsePaidByRole('ansatt')).toBe('ansatt');
    expect(parsePaidByRole('eier')).toBe('eier');
  });

  it('resolves private-outlay contra accounts for ENK vs AS', () => {
    expect(resolvePrivateOutlayContra('ENK', 'eier').accountNumber).toBe('2060');
    expect(resolvePrivateOutlayContra('ENK', 'ansatt').accountNumber).toBe('2910');
    expect(resolvePrivateOutlayContra('AS', 'eier').accountNumber).toBe('2915');
    expect(resolvePrivateOutlayContra('AS', 'ansatt').accountNumber).toBe('2910');
    expect(resolvePrivateOutlayContra('AS', null).accountNumber).toBe('2910');

    expect(privateOutlayHintText('ENK', 'eier')).toContain('2060 Privatkonto');
    expect(privateOutlayHintText('AS', 'eier')).toContain('2915 Kortsiktig gjeld til aksjonær');
    expect(privateOutlayHintText('AS', 'ansatt')).toContain('2910 Gjeld til ansatte');
  });
});

describe('wireBookedSupplierInvoicePayButton stale-selection guard', () => {
  it('ignores resolved getSupplierInvoice when user switched to another document in flight', async () => {
    let resolveInv!: (inv: api.SupplierInvoice) => void;
    vi.spyOn(api, 'getSupplierInvoice').mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveInv = resolve;
        }),
    );
    const openDialogSpy = vi.spyOn(psd2, 'openPsd2PayDialog').mockImplementation(() => undefined);

    let clickHandler: (() => void) | null = null;
    const button = {
      disabled: false,
      addEventListener: (_ev: string, fn: () => void) => {
        clickHandler = fn;
      },
    } as unknown as HTMLButtonElement;
    const statusEl = {
      textContent: '',
      hidden: true,
      dataset: {} as Record<string, string>,
    } as unknown as HTMLParagraphElement;

    let activeTarget: { id: number; supplier_invoice_id: number | null } | null = {
      id: 101,
      supplier_invoice_id: 501,
    };

    wireBookedSupplierInvoicePayButton({
      button,
      statusEl,
      getCompanyId: () => 12,
      getTarget: () => activeTarget,
      canPayViaPsd2: () => true,
      getPsd2Readiness: () => ({
        ready: true,
        paymentsEnabled: true,
        accounts: [],
        defaultAccountId: null,
        feeStatus: null,
        feeAgreementRequired: false,
        feeAgreementAccepted: true,
        canManageBilling: true,
        user: null,
      }),
    });

    clickHandler!();
    expect(button.disabled).toBe(true);

    // User switches to a different invoice before getSupplierInvoice resolves
    activeTarget = { id: 102, supplier_invoice_id: 502 };
    resolveInv({
      id: 501,
      invoice_number: 'F-101',
      supplier_name: 'Old Supplier AS',
      outstanding: '1000.00',
      currency: 'NOK',
      due_date: '2026-12-30',
      payment_reference: null,
      supplier_bank_account: '12345678901',
      supplier_country: 'NO',
      is_credit_note: false,
      payment_state: 'ubetalt',
    } as unknown as api.SupplierInvoice);

    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(openDialogSpy).not.toHaveBeenCalled();
    expect(button.disabled).toBe(false);
    expect(statusEl.hidden).toBe(true);
  });
});
