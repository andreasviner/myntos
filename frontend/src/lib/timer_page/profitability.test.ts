import { describe, expect, it } from 'vitest';
import type { InvoiceProjectResult } from '../api';
import { formatProjectInvoiceBannerText } from './profitability';

const BASE_RESULT: InvoiceProjectResult = {
  company_id: 1,
  document_id: 42,
  status: 'utkast',
  buyer_name: 'Thames Advisory Ltd',
  project_id: 7,
  project_code: 'P-GBP',
  project_name: 'UK Advisory',
  billed_entry_count: 2,
  billed_hours: '10.00',
  billed_expense_count: 1,
  net_total: '1200.00',
  vat_total: '0.00',
  gross_total: '1200.00',
  line_count: 2,
  attached_receipt_count: 0,
  currency_code: 'GBP',
  exchange_rate: '13.5000',
};

describe('timer_page/profitability', () => {
  it('formats foreign-currency billing banner with GBP amounts and exchange rate', () => {
    const text = formatProjectInvoiceBannerText(BASE_RESULT);
    expect(text).toContain('P-GBP UK Advisory');
    expect(text).toContain('1 utlegg');
    expect(text).toContain('GBP 1');
    expect(text).toContain('200,00');
    expect(text).toContain('Kurs 1 GBP = 13,5000 NOK');
  });

  it('formats NOK billing banner without exchange rate suffix', () => {
    const text = formatProjectInvoiceBannerText({
      ...BASE_RESULT,
      currency_code: 'NOK',
      exchange_rate: null,
      billed_expense_count: 0,
    });
    expect(text).not.toContain('Kurs');
    expect(text).not.toContain('utlegg');
    expect(text).toContain('kr');
  });

  it('uses exact billed_duration_seconds when provided by the backend', () => {
    const text = formatProjectInvoiceBannerText({
      ...BASE_RESULT,
      currency_code: 'NOK',
      exchange_rate: null,
      billed_entry_count: 3,
      billed_hours: '4.00',
      billed_duration_seconds: 14400,
      billed_duration_display: '4 t 00 min',
      billed_expense_count: 0,
    });
    expect(text).toContain('3 timeregistreringer (4 t 00 min)');
  });
});
