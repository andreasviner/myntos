import { json } from './core';

// --- Payment-service settlements and daily cash Z-reports (oppgjør) ----------------

export interface OppgjorVoucherLine {
  account_number: string;
  account_description: string;
  description: string;
  debit: string;
  credit: string;
  tax_code: string | null;
  tax_rate: string | null;
  tax_base: string | null;
  debit_tax_amount: string | null;
  credit_tax_amount: string | null;
}

export interface BookedOppgjorVoucher {
  company_id: number;
  voucher_id: number;
  voucher_no: string;
  journal_id: string;
  voucher_type: string;
  settlement_date: string;
  description: string;
  source_document_id: string | null;
  total_debit: string;
  total_credit: string;
  lines: OppgjorVoucherLine[];
}

export type ZReportPaymentMethod = 'kontant' | 'bankkort' | 'vipps' | 'gavekort' | 'annet';

export interface ZReportSaleLineInput {
  tax_code: string;
  gross_amount: string;
  income_account?: string | null;
  description?: string | null;
}

export interface ZReportPaymentLineInput {
  method: ZReportPaymentMethod;
  amount: string;
  account_number?: string | null;
  description?: string | null;
}

export interface ZReportRequest {
  settlement_date: string;
  z_number?: string | null;
  description?: string;
  sales_lines: ZReportSaleLineInput[];
  payment_lines: ZReportPaymentLineInput[];
  allow_variance?: boolean;
  variance_tolerance?: string;
  variance_reason?: string | null;
}

export interface ZReportPreview {
  company_id: number;
  settlement_date: string;
  z_number: string | null;
  description: string;
  total_sales_gross: string;
  total_sales_net: string;
  total_vat: string;
  total_payments: string;
  variance: string;
  variance_account: string | null;
  total_debit: string;
  total_credit: string;
  is_balanced: boolean;
  lines: OppgjorVoucherLine[];
  warnings: string[];
  will_create_accounts: string[];
}

export type SettlementRowKind = 'sale' | 'refund' | 'fee' | 'payout' | 'adjustment';

export interface SettlementRow {
  row_number: number;
  row_date: string | null;
  kind: SettlementRowKind;
  raw_type: string;
  reference: string;
  description: string;
  gross_amount: string;
  fee_amount: string;
  net_amount: string;
  currency: string;
}

export const previewZReport = (
  companyId: number,
  payload: ZReportRequest,
): Promise<ZReportPreview> =>
  json<ZReportPreview>(
    `/api/v1/companies/${companyId}/oppgjor/dagsoppgjor/forhandsvis`,
    'POST',
    payload,
  );

export const bookZReport = (
  companyId: number,
  payload: ZReportRequest,
): Promise<BookedOppgjorVoucher> =>
  json<BookedOppgjorVoucher>(`/api/v1/companies/${companyId}/oppgjor/dagsoppgjor`, 'POST', payload);
