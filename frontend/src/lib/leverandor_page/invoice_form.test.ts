import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api';
import type { SupplierInvoiceFx, CreateSupplierInvoiceFxPayload } from '../api_valuta_oppgjor';
import { SupplierInvoiceSubmitter } from './invoice_form';

const SAMPLE_PAYLOAD: CreateSupplierInvoiceFxPayload = {
  party_id: 7,
  invoice_number: 'LF-2026-10',
  invoice_date: '2026-04-01',
  due_date: '2026-04-15',
  payment_reference: null,
  supplier_bank_account: null,
  currency: 'NOK',
  exchange_rate: null,
  exchange_rate_date: null,
  is_credit_note: false,
  description: 'Kontorrekvisita',
  lines: [{ type_code: 'kontor', gross_amount: '1500', tax_code: '1', description: null }],
};

const CREATED_INVOICE = {
  id: 88,
  invoice_number: 'LF-2026-10',
  voucher_no: '2026-0042',
  currency: 'NOK',
  gross_amount: '1500.00',
  nok_gross_total: '1500.00',
  exchange_rate: '1.000000',
  is_credit_note: false,
} as unknown as SupplierInvoiceFx;

describe('SupplierInvoiceSubmitter (no duplicate invoice on refused attachment)', () => {
  it('reuses the created invoice id on retry instead of POSTing a second supplier invoice', async () => {
    const createInvoice = vi.fn(async () => CREATED_INVOICE);
    const attachDocument = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(415, 'Filtypen støttes ikke.', 'unsupported_media_type'))
      .mockResolvedValueOnce({ id: 501 });

    const submitter = new SupplierInvoiceSubmitter({ createInvoice, attachDocument });
    const badFile = new File(['bad'], 'virus.exe', { type: 'application/octet-stream' });
    const goodFile = new File(['%PDF-1.7'], 'faktura.pdf', { type: 'application/pdf' });

    const first = await submitter.submit(12, SAMPLE_PAYLOAD, [badFile]);
    expect(first.status).toBe('attachment_failed');
    expect(first.created?.id).toBe(88);
    expect(first.failedFileName).toBe('virus.exe');
    expect(submitter.pending?.id).toBe(88);
    expect(createInvoice).toHaveBeenCalledTimes(1);

    // Retrying with a valid replacement file attaches to invoice 88 without creating a duplicate.
    const second = await submitter.submit(12, null, [goodFile]);
    expect(second.status).toBe('completed');
    expect(second.created?.id).toBe(88);
    expect(submitter.pending).toBeNull();
    expect(createInvoice).toHaveBeenCalledTimes(1);
    expect(attachDocument).toHaveBeenCalledTimes(2);
    expect(attachDocument).toHaveBeenNthCalledWith(2, 12, 88, goodFile);
  });

  it('skips already-uploaded files when retrying a multi-file upload', async () => {
    const createInvoice = vi.fn(async () => CREATED_INVOICE);
    const file1 = new File(['%PDF'], 'side1.pdf', { type: 'application/pdf' });
    const file2 = new File(['%PDF'], 'side2.pdf', { type: 'application/pdf' });
    const attachDocument = vi
      .fn()
      .mockResolvedValueOnce({ id: 1 })
      .mockRejectedValueOnce(new ApiError(500, 'Midlertidig feil', null))
      .mockResolvedValueOnce({ id: 2 });

    const submitter = new SupplierInvoiceSubmitter({ createInvoice, attachDocument });

    const first = await submitter.submit(12, SAMPLE_PAYLOAD, [file1, file2]);
    expect(first.status).toBe('attachment_failed');
    expect(first.failedFileName).toBe('side2.pdf');

    const second = await submitter.submit(12, null, [file1, file2]);
    expect(second.status).toBe('completed');
    expect(createInvoice).toHaveBeenCalledTimes(1);
    expect(attachDocument).toHaveBeenCalledTimes(3);
    expect(attachDocument).toHaveBeenNthCalledWith(3, 12, 88, file2);
  });

  it('finishes cleanly without creating a duplicate if the user clears the rejected file', async () => {
    const createInvoice = vi.fn(async () => CREATED_INVOICE);
    const attachDocument = vi.fn().mockRejectedValueOnce(new ApiError(400, 'For stor fil', null));

    const submitter = new SupplierInvoiceSubmitter({ createInvoice, attachDocument });
    const badFile = new File(['x'], 'huge.pdf', { type: 'application/pdf' });

    const first = await submitter.submit(12, SAMPLE_PAYLOAD, [badFile]);
    expect(first.status).toBe('attachment_failed');

    const second = await submitter.submit(12, null, []);
    expect(second.status).toBe('completed');
    expect(second.created?.id).toBe(88);
    expect(submitter.pending).toBeNull();
    expect(createInvoice).toHaveBeenCalledTimes(1);
  });
});
