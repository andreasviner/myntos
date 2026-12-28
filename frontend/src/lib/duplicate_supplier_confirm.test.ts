import { describe, expect, it, vi } from 'vitest';

import { ApiError } from './api';
import {
  isDuplicateSupplierInvoiceError,
  postWithDuplicateConfirm,
} from './duplicate_supplier_confirm';

describe('duplicate_supplier_confirm', () => {
  it('detects 409 duplicate_supplier_invoice ApiError only', () => {
    expect(
      isDuplicateSupplierInvoiceError(
        new ApiError(409, 'Faktura 42 er allerede registrert.', 'duplicate_supplier_invoice'),
      ),
    ).toBe(true);
    expect(
      isDuplicateSupplierInvoiceError(new ApiError(409, 'Allerede bokført.', 'already_booked')),
    ).toBe(false);
    expect(isDuplicateSupplierInvoiceError(new Error('network'))).toBe(false);
  });

  it('returns posted directly when the first attempt succeeds', async () => {
    const post = vi.fn(async () => ({ id: 10 }));
    const confirm = vi.fn(async () => true);

    const result = await postWithDuplicateConfirm(post, confirm);
    expect(result).toEqual({ status: 'posted', value: { id: 10 } });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith(false);
    expect(confirm).not.toHaveBeenCalled();
  });

  it('retries with allowDuplicate=true only after confirmation on duplicate_supplier_invoice', async () => {
    const duplicateMessage =
      'leverandørfaktura 42 fra Leverandør AS er allerede registrert (bilag KJOP 2026-0001).';
    const post = vi
      .fn()
      .mockRejectedValueOnce(new ApiError(409, duplicateMessage, 'duplicate_supplier_invoice'))
      .mockResolvedValueOnce({ id: 22 });
    const confirm = vi.fn(async () => true);

    const result = await postWithDuplicateConfirm(post, confirm);
    expect(result).toEqual({ status: 'posted', value: { id: 22 } });
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledWith(duplicateMessage);
    expect(post).toHaveBeenCalledTimes(2);
    expect(post).toHaveBeenNthCalledWith(1, false);
    expect(post).toHaveBeenNthCalledWith(2, true);
  });

  it('returns cancelled without retrying when the user cancels the duplicate prompt', async () => {
    const post = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiError(409, 'Allerede registrert.', 'duplicate_supplier_invoice'),
      );
    const confirm = vi.fn(async () => false);

    const result = await postWithDuplicateConfirm(post, confirm);
    expect(result).toEqual({ status: 'cancelled' });
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith(false);
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('rethrows non-duplicate errors without prompting', async () => {
    const other = new ApiError(422, 'Ugyldig dato.', 'invalid_date');
    const post = vi.fn().mockRejectedValueOnce(other);
    const confirm = vi.fn(async () => true);

    await expect(postWithDuplicateConfirm(post, confirm)).rejects.toBe(other);
    expect(confirm).not.toHaveBeenCalled();
  });
});

