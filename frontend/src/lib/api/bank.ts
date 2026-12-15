import type { Direction } from './cashflow';
import { API_BASE_URL, json, request } from './core';
import type { PaymentState } from './faktura';
import type { MailDocumentSource, SenderTrust, SupplierPaymentState } from './peppol_mottak';

// --- Bank -----------------------------------------------------------------------
//
// camt.053 import and reconciliation. Matching only ever links a bank line to a
// voucher; posting from a line goes through the register's own path. Nothing
// here can change a posted voucher.

export interface BankStatement {
  id: number;
  company_id: number;
  bank_account_id: number;
  account: string;
  account_label: string | null;
  statement_ref: string;
  from_date: string;
  to_date: string;
  /** Signed: a balance is a position, and an overdrawn account is negative. */
  opening_balance: string;
  closing_balance: string;
  /** False for balance-less CSV exports (or PSD2 syncs where the bank omitted balance). */
  has_verified_balance?: boolean;
  lines_new: number;
  lines_known: number;
  filename: string;
  camt_version: string;
  sha256: string;
  imported_at: string;
}

export interface CsvColumnMapping {
  date_column?: string | null;
  value_date_column?: string | null;
  amount_column?: string | null;
  in_column?: string | null;
  out_column?: string | null;
  description_column?: string | null;
  counterparty_column?: string | null;
  kid_column?: string | null;
  reference_column?: string | null;
  balance_column?: string | null;
  currency_column?: string | null;
  type_column?: string | null;
  status_column?: string | null;
  delimiter?: string | null;
  invert_amount_sign?: boolean;
  skip_rows?: number | null;
}

export interface CsvPreviewLine {
  booking_date: string;
  value_date: string | null;
  direction: Direction;
  amount: string;
  currency: string;
  counterparty_name: string | null;
  remittance: string | null;
  kid: string | null;
  bank_reference: string | null;
  additional_info: string | null;
  status: 'ny' | 'finnes' | 'overlapp';
}

export interface CsvStatementPreview {
  company_id: number;
  filename: string;
  detected_bank: string;
  delimiter: string;
  encoding: string;
  headers: string[];
  mapping: CsvColumnMapping;
  detected_account_number: string | null;
  suggested_bank_account_id: number | null;
  from_date: string;
  to_date: string;
  currency: string;
  total_rows: number;
  new_rows: number;
  known_rows: number;
  overlap_skipped_rows: number;
  existing_in_period_rows: number;
  skipped_unbooked: number;
  opening_balance: string | null;
  closing_balance: string | null;
  has_verified_balance: boolean;
  already_imported: boolean;
  warnings: string[];
  sample_lines: CsvPreviewLine[];
}

export interface BankImport {
  statements: BankStatement[];
  /** The same file had been imported before; nothing new was stored. */
  already_imported: boolean;
  /** Entries the bank had not booked yet, left out. */
  skipped_unbooked: number;
}

export interface BankSuggestion {
  voucher_id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  party_name: string | null;
  type_label: string | null;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export interface MatchedBankVoucher {
  voucher_id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  amount: string;
  direction: Direction;
  reversed: boolean;
}

export interface UnmatchedBankVoucher {
  voucher_id: number;
  voucher_no: string;
  occurred_on: string;
  description: string;
  amount: string;
  direction: Direction;
  bank_account: string;
  party_name: string | null;
}

export interface LinePsd2Payment {
  instruction_id: number;
  kind: string;
  status: string;
  creditor_name: string;
  amount: string;
  currency: string;
  cost_amount: string | null;
  cost_currency: string | null;
  exchange_rate: string | null;
  supplier_invoice_id: number | null;
  payroll_run_id: number | null;
  mva_filing_id: number | null;
  payment_batch_id: number | null;
  settled_transaction_pk: number | null;
  can_book: boolean;
}

export interface BankLine {
  id: number;
  company_id: number;
  statement_id: number;
  bank_account_id: number;
  booking_date: string;
  value_date: string | null;
  amount: string;
  direction: Direction;
  counterparty_name: string | null;
  remittance: string | null;
  kid: string | null;
  bank_reference: string | null;
  additional_info: string | null;
  voucher_id: number | null;
  voucher_no: string | null;
  match_kind: 'bekreftet' | 'opprettet' | 'flere_bilag' | null;
  matched_at: string | null;
  /** Any matched voucher has been reversed since; the line is no longer explained. */
  voucher_reversed: boolean;
  /** All vouchers linked to this bank line (1 for single match, 2+ for multi-voucher match). */
  matched_vouchers: MatchedBankVoucher[];
  suggestions: BankSuggestion[];
  /** The line's KID belongs to an issued invoice: a customer paying it, as the invoice stands now. */
  invoice: {
    document_id: number;
    document_number: string | null;
    buyer_name: string;
    outstanding: string;
    payment_state: PaymentState;
  } | null;
  /** Ranked open supplier invoices matching an outgoing bank line (KID, amount, name). */
  supplier_invoice_suggestions: BankSupplierInvoiceSuggestion[];
  /** Ranked unhandled incoming EHF invoices/credit notes (status=ny) matching this bank line. */
  incoming_ehf_suggestions: IncomingEhfSuggestion[];
  /** Ranked unhandled Mottatt receipts/e-mails (status=ny) matching this bank line. */
  incoming_mail_suggestions: IncomingMailSuggestion[];
  /** First matching active bank rule when no voucher or invoice match already won. */
  rule_suggestion: BankRuleSuggestion | null;
  /** Provenance when this bank line matches a PSD2 payment initiated in Myntos. */
  psd2_payment?: LinePsd2Payment | null;
  /** Connected PSD2 account ID when extended entry details can be fetched for this line. */
  connected_account_id?: number | null;
}

export type BankRuleDirection = 'inn' | 'ut' | 'begge';

export interface BankRuleSuggestion {
  rule_id: number;
  rule_name: string;
  type_code: string;
  type_label: string;
  tax_code: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  description: string;
}

export interface BankRule {
  id: number;
  company_id: number;
  name: string;
  priority: number;
  direction: BankRuleDirection;
  match_text: string | null;
  match_counterparty: string | null;
  min_amount: string | null;
  max_amount: string | null;
  type_code: string;
  type_label: string | null;
  tax_code: string | null;
  party_id: number | null;
  party_name: string | null;
  dimension_value_ids: number[];
  description_template: string | null;
  active: boolean;
  created_at: string;
}

export interface StarterBankRulesResult {
  company_id: number;
  created: BankRule[];
  skipped: number;
  rules: BankRule[];
}

export interface BankRuleLineProposal {
  line_id: number;
  company_id: number;
  booking_date: string;
  amount: string;
  direction: Direction;
  counterparty_name: string | null;
  remittance: string | null;
  additional_info: string | null;
  rule_suggestion: BankRuleSuggestion;
}

export interface CreateBankRulePayload {
  name: string;
  priority?: number;
  direction: BankRuleDirection;
  match_text?: string | null;
  match_counterparty?: string | null;
  min_amount?: string | null;
  max_amount?: string | null;
  type_code: string;
  tax_code?: string | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  description_template?: string | null;
  active?: boolean;
}

export interface UpdateBankRulePayload {
  name?: string;
  priority?: number;
  direction?: BankRuleDirection;
  match_text?: string | null;
  match_counterparty?: string | null;
  min_amount?: string | null;
  max_amount?: string | null;
  type_code?: string;
  tax_code?: string | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  description_template?: string | null;
  active?: boolean;
}

export interface MultiMatchInvoicesPayload {
  allocations?: { document_id: number; amount: string }[];
  supplier_allocations?: { supplier_invoice_id: number; amount: string }[];
  description?: string | null;
}

export interface CompositeFromBankLineItemPayload {
  type_code: string;
  direction?: Direction | null;
  gross_amount: string;
  tax_code?: string | null;
  account_number?: string | null;
  party_id?: number | null;
  dimension_value_ids?: number[];
  description?: string | null;
}

export interface CompositeFromBankLinePayload {
  description: string;
  lines: CompositeFromBankLineItemPayload[];
  party_id?: number | null;
}

export interface BankSupplierInvoiceSuggestion {
  supplier_invoice_id: number;
  invoice_number: string;
  supplier_name: string;
  due_date: string;
  gross_amount: string;
  outstanding: string;
  payment_reference: string | null;
  payment_state: SupplierPaymentState;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export interface IncomingEhfSuggestion {
  incoming_id: number;
  document_type: 'faktura' | 'kreditnota';
  invoice_number: string;
  seller_name: string;
  seller_orgnr: string | null;
  issue_date: string | null;
  due_date: string | null;
  currency: string;
  gross_amount: string;
  payment_reference: string | null;
  suggested_tax_code: string;
  suggested_party_id: number | null;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export interface IncomingMailSuggestion {
  mail_id: number;
  source_kind: MailDocumentSource;
  filename: string;
  content_type: string;
  subject: string;
  sender_name: string | null;
  sender_email: string;
  sender_trust: SenderTrust;
  security_warnings: string[];
  received_at: string;
  hint_gross_amount: string | null;
  hint_date: string | null;
  hint_vendor: string | null;
  hint_invoice_number: string | null;
  hint_kid: string | null;
  score: number;
  confidence: 'sterk' | 'mulig';
  reasons: string[];
}

export type BankLineFilter = 'alle' | 'uavstemt' | 'avstemt';

/** The account in the file is not one of the company's; the page links to where accounts are added. */
export const UNKNOWN_STATEMENT_ACCOUNT = 'unknown_statement_account';

export const importBankStatement = (companyId: number, file: File): Promise<BankImport> => {
  const form = new FormData();
  form.append('file', file);
  // No Content-Type header: the browser must set the multipart boundary itself.
  return request<BankImport>(`/api/v1/companies/${companyId}/bank/kontoutskrifter`, {
    method: 'POST',
    body: form,
  });
};

export interface CsvStatementOptions {
  bank_account_id?: number | null;
  mapping?: CsvColumnMapping | null;
  skip_existing_matches?: boolean;
  exchange_rate?: string | null;
}

export const previewBankStatementCsv = (
  companyId: number,
  file: File,
  options: CsvStatementOptions = {},
): Promise<CsvStatementPreview> => {
  const form = new FormData();
  form.append('file', file);
  if (options.bank_account_id != null) {
    form.append('bank_account_id', String(options.bank_account_id));
  }
  if (options.mapping) {
    form.append('mapping_json', JSON.stringify(options.mapping));
  }
  if (options.skip_existing_matches !== undefined) {
    form.append('skip_existing_matches', options.skip_existing_matches ? 'true' : 'false');
  }
  if (options.exchange_rate) {
    form.append('exchange_rate', options.exchange_rate);
  }
  return request<CsvStatementPreview>(
    `/api/v1/companies/${companyId}/bank/kontoutskrifter/forhandsvis-csv`,
    {
      method: 'POST',
      body: form,
    },
  );
};

export const importBankStatementCsv = (
  companyId: number,
  file: File,
  bankAccountId: number,
  options: Omit<CsvStatementOptions, 'bank_account_id'> = {},
): Promise<BankImport> => {
  const form = new FormData();
  form.append('file', file);
  form.append('bank_account_id', String(bankAccountId));
  if (options.mapping) {
    form.append('mapping_json', JSON.stringify(options.mapping));
  }
  if (options.skip_existing_matches !== undefined) {
    form.append('skip_existing_matches', options.skip_existing_matches ? 'true' : 'false');
  }
  if (options.exchange_rate) {
    form.append('exchange_rate', options.exchange_rate);
  }
  return request<BankImport>(`/api/v1/companies/${companyId}/bank/kontoutskrifter/csv`, {
    method: 'POST',
    body: form,
  });
};

export const listBankStatements = (
  companyId: number,
  options?: { limit?: number; offset?: number },
): Promise<BankStatement[]> => {
  const params = new URLSearchParams();
  if (options?.limit != null) params.set('limit', String(options.limit));
  if (options?.offset != null && options.offset > 0) params.set('offset', String(options.offset));
  const qs = params.toString();
  return request<BankStatement[]>(
    `/api/v1/companies/${companyId}/bank/kontoutskrifter${qs ? `?${qs}` : ''}`,
  );
};

export const bankStatementFileUrl = (companyId: number, statementId: number): string =>
  `${API_BASE_URL}/api/v1/companies/${companyId}/bank/kontoutskrifter/${statementId}/fil`;

export interface BankLineListOptions {
  status?: BankLineFilter;
  limit?: number;
  offset?: number;
  fra?: string | null;
  til?: string | null;
  bank_account_id?: number | null;
  sok?: string | null;
}

export const listBankLines = (
  companyId: number,
  filterOrOptions: BankLineFilter | BankLineListOptions = 'alle',
): Promise<BankLine[]> => {
  const opts: BankLineListOptions =
    typeof filterOrOptions === 'string' ? { status: filterOrOptions } : filterOrOptions;
  const params = new URLSearchParams({ status: opts.status ?? 'alle' });
  if (opts.limit != null) params.set('limit', String(opts.limit));
  if (opts.offset != null && opts.offset > 0) params.set('offset', String(opts.offset));
  if (opts.fra) params.set('fra', opts.fra);
  if (opts.til) params.set('til', opts.til);
  if (opts.bank_account_id != null) params.set('bank_account_id', String(opts.bank_account_id));
  if (opts.sok && opts.sok.trim() !== '') params.set('sok', opts.sok.trim());
  return request<BankLine[]>(`/api/v1/companies/${companyId}/bank/linjer?${params.toString()}`);
};

export const confirmBankMatch = (companyId: number, lineId: number, voucherId: number): Promise<BankLine> =>
  json<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/avstemming`, 'POST', {
    voucher_id: voucherId,
  });

export const removeBankMatch = (companyId: number, lineId: number): Promise<BankLine> =>
  request<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/avstemming`, {
    method: 'DELETE',
  });

/** Post a voucher for the line. Amount, date and direction are the bank's and are not sent. */
export const createFromBankLine = (
  companyId: number,
  lineId: number,
  payload: {
    type_code: string;
    description: string;
    tax_code?: string | null;
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
  },
): Promise<BankLine> =>
  json<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/bilag`, 'POST', payload);

/** Post a voucher from a bank line, archive 1-10 receipt files, and reconcile atomically. */
export const createFromBankLineWithAttachments = (
  companyId: number,
  lineId: number,
  payload: {
    type_code: string;
    description: string;
    tax_code?: string | null;
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
  },
  files: readonly File[],
): Promise<BankLine> => {
  const form = new FormData();
  form.append('type_code', payload.type_code);
  form.append('description', payload.description);
  if (payload.tax_code) form.append('tax_code', payload.tax_code);
  if (payload.party_id != null) form.append('party_id', String(payload.party_id));
  if (payload.account_number) form.append('account_number', payload.account_number);
  if (payload.dimension_value_ids && payload.dimension_value_ids.length > 0) {
    form.append('dimension_value_ids', JSON.stringify(payload.dimension_value_ids));
  }
  for (const file of files) {
    form.append('files', file, file.name);
  }
  return request<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/bilag-med-vedlegg`,
    { method: 'POST', body: form },
  );
};

/** Book an unhandled incoming EHF directly from a bank line, archive its PDF, and reconcile atomically. */
export const bookIncomingEhfFromBankLine = (
  companyId: number,
  lineId: number,
  incomingId: number,
  payload: {
    type_code: string;
    description?: string | null;
    tax_code?: string | null;
    party_id?: number | null;
    create_supplier?: boolean;
    account_number?: string | null;
    dimension_value_ids?: number[];
  },
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/ehf/${incomingId}`,
    'POST',
    payload,
  );

/** Book an unhandled Mottatt e-mail or uploaded receipt directly from a bank line and reconcile atomically. */
export const bookIncomingMailFromBankLine = (
  companyId: number,
  lineId: number,
  mailId: number,
  payload: {
    type_code: string;
    description?: string | null;
    tax_code?: string | null;
    party_id?: number | null;
    account_number?: string | null;
    dimension_value_ids?: number[];
  },
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/mottak/${mailId}`,
    'POST',
    payload,
  );

/**
 * Register an incoming line as the customer's payment of an invoice, and
 * reconcile it. The line's date and amount are the payment's; nothing else is sent.
 */
export const settleInvoiceFromBankLine = (
  companyId: number,
  lineId: number,
  documentId: number,
): Promise<BankLine> =>
  request<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/faktura/${documentId}`, {
    method: 'POST',
  });

/**
 * Register an outgoing bank line as payment of an open supplier invoice (or an
 * incoming bank line as refund of a supplier credit note), and reconcile it.
 */
export const settleSupplierInvoiceFromBankLine = (
  companyId: number,
  lineId: number,
  supplierInvoiceId: number,
): Promise<BankLine> =>
  request<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/leverandorfaktura/${supplierInvoiceId}`,
    { method: 'POST' },
  );

/** List per-company bank rules ordered by priority (lowest runs first). */
export const listBankRules = (companyId: number): Promise<BankRule[]> =>
  request<BankRule[]>(`/api/v1/companies/${companyId}/bank/regler`);

/** Create a per-company bank rule. Rules only suggest postings until confirmed. */
export const createBankRule = (
  companyId: number,
  payload: CreateBankRulePayload,
): Promise<BankRule> =>
  json<BankRule>(`/api/v1/companies/${companyId}/bank/regler`, 'POST', payload);

/** Install starter bank rules (Bankgebyr, Kontohold, Renteinntekt, Rentekostnad) idempotently. */
export const installStarterBankRules = (companyId: number): Promise<StarterBankRulesResult> =>
  request<StarterBankRulesResult>(`/api/v1/companies/${companyId}/bank/regler/standard`, {
    method: 'POST',
  });

/** Update a bank rule. Only supplied fields change. */
export const updateBankRule = (
  companyId: number,
  ruleId: number,
  payload: UpdateBankRulePayload,
): Promise<BankRule> =>
  json<BankRule>(`/api/v1/companies/${companyId}/bank/regler/${ruleId}`, 'PATCH', payload);

/** Delete a bank rule. Never affects vouchers already posted from it. */
export const deleteBankRule = (companyId: number, ruleId: number): Promise<void> =>
  request<void>(`/api/v1/companies/${companyId}/bank/regler/${ruleId}`, {
    method: 'DELETE',
  });

/** List unmatched bank lines with an active bank rule proposal. */
export const listBankRuleProposals = (companyId: number): Promise<BankRuleLineProposal[]> =>
  request<BankRuleLineProposal[]>(`/api/v1/companies/${companyId}/bank/regler/forslag`);

/** Post one bank line using its matching (or explicitly chosen) bank rule. */
export const applyBankRuleToLine = (
  companyId: number,
  lineId: number,
  payload: { rule_id?: number | null; description?: string | null; tax_code?: string | null } = {},
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/bokfor-regel`,
    'POST',
    payload,
  );

/** Post multiple explicitly confirmed bank-rule proposals atomically. */
export const applyBankRulesBatch = (
  companyId: number,
  items: { line_id: number; rule_id: number; description?: string | null }[],
): Promise<BankLine[]> =>
  json<BankLine[]>(`/api/v1/companies/${companyId}/bank/regler/bokfor-forslag`, 'POST', {
    items,
  });

/** List standing posted bank vouchers not yet matched to any bank statement line. */
export const listUnmatchedBankVouchers = (
  companyId: number,
  options?: { retning?: Direction; fra_dato?: string; til_dato?: string; limit?: number },
): Promise<UnmatchedBankVoucher[]> => {
  const params = new URLSearchParams();
  if (options?.retning) params.set('retning', options.retning);
  if (options?.fra_dato) params.set('fra_dato', options.fra_dato);
  if (options?.til_dato) params.set('til_dato', options.til_dato);
  if (options?.limit !== undefined) params.set('limit', String(options.limit));
  const query = params.toString();
  return request<UnmatchedBankVoucher[]>(
    `/api/v1/companies/${companyId}/bank/uavstemte-bilag${query ? `?${query}` : ''}`,
  );
};

/** Reconcile one bank statement line against two or more pre-existing bank vouchers. */
export const matchMultipleVouchersToBankLine = (
  companyId: number,
  lineId: number,
  voucherIds: number[],
): Promise<BankLine> =>
  json<BankLine>(`/api/v1/companies/${companyId}/bank/linjer/${lineId}/flere-bilag`, 'POST', {
    voucher_ids: voucherIds,
  });

/** Settle multiple open customer or supplier invoices with one bank line in a single voucher. */
export const settleMultipleInvoicesFromBankLine = (
  companyId: number,
  lineId: number,
  payload: MultiMatchInvoicesPayload,
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/flere-fakturaer`,
    'POST',
    payload,
  );

/** Split one bank line directly into a composite multi-line voucher and reconcile it atomically. */
export const createCompositeFromBankLine = (
  companyId: number,
  lineId: number,
  payload: CompositeFromBankLinePayload,
): Promise<BankLine> =>
  json<BankLine>(
    `/api/v1/companies/${companyId}/bank/linjer/${lineId}/sammensatt`,
    'POST',
    payload,
  );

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
