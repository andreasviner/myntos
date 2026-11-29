/**
 * Pure presentation helpers for supplier invoices and accounts payable (leverandørreskontro).
 *
 * Kept free of DOM and network calls so the status labels, category filters and
 * action eligibility rules can be unit-tested directly with Vitest.
 */

import type {
  CashFlowType,
  SupplierInvoice,
  SupplierPaymentState,
  SupplierPrepayment,
  SupplierPrepaymentStatus,
} from './api';

export function supplierStateLabel(state: SupplierPaymentState): string {
  switch (state) {
    case 'ubetalt':
      return 'Ubetalt';
    case 'delvis_betalt':
      return 'Delvis betalt';
    case 'betalt':
      return 'Betalt';
    case 'forfalt':
      return 'Forfalt';
    case 'reversert':
      return 'Reversert';
  }
}

export function supplierStateTone(
  state: SupplierPaymentState,
): 'ok' | 'warn' | 'danger' | 'muted' {
  switch (state) {
    case 'betalt':
      return 'ok';
    case 'forfalt':
      return 'danger';
    case 'delvis_betalt':
    case 'ubetalt':
      return 'warn';
    case 'reversert':
      return 'muted';
  }
}

export function isOpenSupplierState(state: SupplierPaymentState): boolean {
  return state === 'ubetalt' || state === 'delvis_betalt' || state === 'forfalt';
}

/**
 * Filter the company's cash-flow catalogue to purchase-side categories eligible
 * for a supplier invoice (outgoing purchase categories) or supplier credit note
 * (purchase categories or their refunds).
 */
export function purchaseCategories(types: CashFlowType[], isCreditNote: boolean): CashFlowType[] {
  if (isCreditNote) {
    // Prefer standard cost categories first so the user picks the same category
    // they originally bought under, then refunds if needed.
    const primary = types.filter((t) => t.direction === 'ut' && t.books_as === 'ut');
    const refunds = types.filter((t) => t.direction === 'inn' && t.books_as === 'ut');
    return [...primary, ...refunds];
  }
  return types.filter((t) => t.direction === 'ut' && t.books_as === 'ut');
}

export function canPaySupplierInvoice(
  invoice: Pick<SupplierInvoice, 'payment_state'>,
): boolean {
  return isOpenSupplierState(invoice.payment_state);
}

export function canReverseSupplierInvoice(
  invoice: Pick<SupplierInvoice, 'payment_state' | 'payments'>,
): boolean {
  return invoice.payment_state !== 'reversert' && invoice.payments.length === 0;
}

export function prepaymentStatusLabel(status: SupplierPrepaymentStatus): string {
  switch (status) {
    case 'apen':
      return 'Åpen';
    case 'delvis_avregnet':
      return 'Delvis avregnet';
    case 'avregnet':
      return 'Avregnet';
    case 'reversert':
      return 'Reversert';
  }
}

export function prepaymentStatusTone(
  status: SupplierPrepaymentStatus,
): 'ok' | 'warn' | 'danger' | 'muted' {
  switch (status) {
    case 'avregnet':
      return 'ok';
    case 'apen':
    case 'delvis_avregnet':
      return 'warn';
    case 'reversert':
      return 'muted';
  }
}

export function canApplyPrepayment(
  prepayment: Pick<SupplierPrepayment, 'status' | 'remaining_amount'>,
): boolean {
  if (prepayment.status !== 'apen' && prepayment.status !== 'delvis_avregnet') return false;
  return Number(prepayment.remaining_amount) > 0;
}

export function canReversePrepayment(
  prepayment: Pick<SupplierPrepayment, 'status' | 'applications'>,
): boolean {
  if (prepayment.status === 'reversert') return false;
  return prepayment.applications.every((app) => app.reversed_by_voucher_id !== null);
}

export function matchingOpenInvoicesForPrepayment(
  prepayment: Pick<SupplierPrepayment, 'party_id'>,
  invoices: ReadonlyArray<SupplierInvoice>,
): SupplierInvoice[] {
  return invoices.filter(
    (inv) =>
      inv.party_id === prepayment.party_id &&
      !inv.is_credit_note &&
      isOpenSupplierState(inv.payment_state) &&
      Number(inv.outstanding) > 0,
  );
}
