import { describe, expect, it } from 'vitest';
import { postedReceipt, submitLabel, submittingLabel } from './cashflow-form';

describe('submitLabel', () => {
  it('says Registrer inntekt when penger inn is chosen', () => {
    expect(submitLabel('inn', false)).toBe('Registrer inntekt');
  });

  it('says Registrer betaling when penger ut or nothing is chosen', () => {
    expect(submitLabel('ut', false)).toBe('Registrer betaling');
    expect(submitLabel(null, false)).toBe('Registrer betaling');
  });

  it('keeps Lagre endringer while editing an existing entry regardless of direction', () => {
    expect(submitLabel('inn', true)).toBe('Lagre endringer');
    expect(submitLabel('ut', true)).toBe('Lagre endringer');
    expect(submitLabel(null, true)).toBe('Lagre endringer');
  });
});

describe('submittingLabel', () => {
  it('names the direction while posting', () => {
    expect(submittingLabel('inn', false)).toBe('Fører inntekten …');
    expect(submittingLabel('ut', false)).toBe('Fører betalingen …');
    expect(submittingLabel(null, false)).toBe('Fører betalingen …');
    expect(submittingLabel('inn', true)).toBe('Lagrer endringene …');
  });
});

describe('postedReceipt', () => {
  it('confirms an outgoing payment with amount, category, description and file count', () => {
    const receipt = postedReceipt(
      {
        voucher_no: '2026-0042',
        direction: 'ut',
        gross_amount: '7760.02',
        type_label: 'Programvare og datakostnad',
        description: 'Faktura INV/2026/00138, Peppol Basic Plan',
      },
      { uploadedCount: 1 },
    );

    expect(receipt.title).toBe('Betaling registrert · Bilag 2026-0042');
    expect(receipt.meta).toContain('ut');
    expect(receipt.meta).toContain('Programvare og datakostnad');
    expect(receipt.meta).toContain('Faktura INV/2026/00138, Peppol Basic Plan');
    expect(receipt.meta).toContain('1 bilagsfil lagret');
  });

  it('confirms an incoming payment as Inntekt registrert', () => {
    const receipt = postedReceipt(
      {
        voucher_no: '2026-0043',
        direction: 'inn',
        gross_amount: '12500.00',
        type_label: 'Salg med 25 % mva',
        description: 'Konsulenttimer',
      },
      { uploadedCount: 2 },
    );

    expect(receipt.title).toBe('Inntekt registrert · Bilag 2026-0043');
    expect(receipt.meta).toContain('inn');
    expect(receipt.meta).toContain('2 bilagsfiler lagret');
  });

  it('names both old and new voucher numbers after editing an entry', () => {
    const receipt = postedReceipt(
      {
        voucher_no: '2026-0045',
        direction: 'ut',
        gross_amount: '7760.02',
        type_label: 'Programvare og datakostnad',
        description: 'Peppol Basic Plan',
      },
      { editedVoucherNo: '2026-0042' },
    );

    expect(receipt.title).toBe('Bilag 2026-0042 er rettet · Nytt bilag 2026-0045');
  });
});
