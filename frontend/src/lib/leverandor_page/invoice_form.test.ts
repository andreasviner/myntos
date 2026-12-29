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

  it('asks for duplicate confirmation and retries with allow_duplicate=true when confirmed', async () => {
    const createInvoice = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError(
          409,
          'leverandørfaktura LF-2026-10 fra Kontor AS er allerede registrert.',
          'duplicate_supplier_invoice',
        ),
      )
      .mockResolvedValueOnce(CREATED_INVOICE);
    const attachDocument = vi.fn().mockResolvedValueOnce({ id: 701 });
    const confirmDuplicate = vi.fn(async () => true);

    const submitter = new SupplierInvoiceSubmitter({
      createInvoice,
      attachDocument,
      confirmDuplicate,
    });
    const pdf = new File(['%PDF-1.7'], 'faktura.pdf', { type: 'application/pdf' });

    const result = await submitter.submit(12, SAMPLE_PAYLOAD, [pdf]);
    expect(result.status).toBe('completed');
    expect(result.created?.id).toBe(88);
    expect(confirmDuplicate).toHaveBeenCalledTimes(1);
    expect(createInvoice).toHaveBeenCalledTimes(2);
    expect(createInvoice).toHaveBeenNthCalledWith(1, 12, SAMPLE_PAYLOAD);
    expect(createInvoice).toHaveBeenNthCalledWith(2, 12, {
      ...SAMPLE_PAYLOAD,
      allow_duplicate: true,
    });
    expect(attachDocument).toHaveBeenCalledTimes(1);
  });

  it('returns cancelled without retrying when duplicate confirmation is declined', async () => {
    const createInvoice = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError(409, 'Allerede registrert.', 'duplicate_supplier_invoice'),
      );
    const attachDocument = vi.fn();
    const confirmDuplicate = vi.fn(async () => false);

    const submitter = new SupplierInvoiceSubmitter({
      createInvoice,
      attachDocument,
      confirmDuplicate,
    });

    const result = await submitter.submit(12, SAMPLE_PAYLOAD, []);
    expect(result.status).toBe('cancelled');
    expect(result.created).toBeNull();
    expect(submitter.pending).toBeNull();
    expect(createInvoice).toHaveBeenCalledTimes(1);
    expect(attachDocument).not.toHaveBeenCalled();
  });

  it('rejects concurrent overlapping submit() calls while a request is in flight', async () => {
    let resolveCreate!: (inv: SupplierInvoiceFx) => void;
    const createInvoice = vi.fn(
      () =>
        new Promise<SupplierInvoiceFx>((resolve) => {
          resolveCreate = resolve;
        }),
    );
    const attachDocument = vi.fn();

    const submitter = new SupplierInvoiceSubmitter({ createInvoice, attachDocument });
    const firstPromise = submitter.submit(12, SAMPLE_PAYLOAD, []);
    expect(submitter.busy).toBe(true);

    // Concurrent second submit must be ignored rather than firing a second POST.
    const secondResult = await submitter.submit(12, SAMPLE_PAYLOAD, []);
    expect(secondResult).toEqual({ status: 'cancelled', created: null });
    expect(createInvoice).toHaveBeenCalledTimes(1);

    resolveCreate(CREATED_INVOICE);
    const firstResult = await firstPromise;
    expect(firstResult.status).toBe('completed');
    expect(submitter.busy).toBe(false);
  });
});
