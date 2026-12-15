import { describe, expect, it } from 'vitest';
import {
  DEFAULT_MISSING_BILAG_MESSAGE,
  activeFormDirection,
  aiFillLabel,
  descriptionPlaceholder,
  directionMismatchMessage,
  formTitleLabel,
  missingBilagWarning,
  postedReceipt,
  submitLabel,
  submittingLabel,
} from './cashflow-form';

describe('activeFormDirection', () => {
  it('returns inn when money in is selected and ut on the default utgift page', () => {
    expect(activeFormDirection('inn')).toBe('inn');
    expect(activeFormDirection('ut')).toBe('ut');
    expect(activeFormDirection(null)).toBe('ut');
  });
});

describe('formTitleLabel', () => {
  it('says Registrer en inntekt when penger inn is active', () => {
    expect(formTitleLabel('inn')).toBe('Registrer en inntekt');
    expect(formTitleLabel('inn', null)).toBe('Registrer en inntekt');
  });

  it('says Registrer en utgift when penger ut or nothing is chosen', () => {
    expect(formTitleLabel('ut')).toBe('Registrer en utgift');
    expect(formTitleLabel(null)).toBe('Registrer en utgift');
  });

  it('names the edited voucher regardless of direction', () => {
    expect(formTitleLabel('inn', '2026-0042')).toBe('Rediger bilag 2026-0042');
    expect(formTitleLabel('ut', '2026-0042')).toBe('Rediger bilag 2026-0042');
    expect(formTitleLabel(null, '2026-0042')).toBe('Rediger bilag 2026-0042');
  });
});

describe('descriptionPlaceholder', () => {
  it('asks about the income when penger inn is chosen', () => {
    expect(descriptionPlaceholder('inn')).toBe('Hva gjaldt inntekten?');
  });

  it('asks about the expense when penger ut or nothing is chosen', () => {
    expect(descriptionPlaceholder('ut')).toBe('Hva gjaldt utgiften?');
    expect(descriptionPlaceholder(null)).toBe('Hva gjaldt utgiften?');
  });
});

describe('aiFillLabel', () => {
  it('says Fyll ut med KI before the form has been filled', () => {
    expect(aiFillLabel(false)).toBe('Fyll ut med KI');
  });

  it('says Oppdater once the form already has values', () => {
    expect(aiFillLabel(true)).toBe('Oppdater');
  });
});

describe('directionMismatchMessage', () => {
  it('asks to confirm when the document looks like an expense on an income form', () => {
    expect(directionMismatchMessage('ut', 'inn')).toBe(
      'Dette ser ut som en utgift (penger ut), ikke en inntekt. Hva vil du registrere det som?',
    );
  });

  it('asks to confirm when the document looks like income on an expense form', () => {
    expect(directionMismatchMessage('inn', 'ut')).toBe(
      'Dette ser ut som en inntekt (penger inn), ikke en utgift. Hva vil du registrere det som?',
    );
  });

  it('asks the user to choose when the model is genuinely unsure (unknown)', () => {
    expect(directionMismatchMessage(null, 'ut')).toBe(
      'KI er usikker på om dette er en inntekt eller en utgift. Hva vil du registrere det som?',
    );
    expect(directionMismatchMessage(null, null)).toBe(
      'KI er usikker på om dette er en inntekt eller en utgift. Hva vil du registrere det som?',
    );
  });
});

describe('submitLabel', () => {
  it('says Registrer inntekt when penger inn is chosen', () => {
    expect(submitLabel('inn', false)).toBe('Registrer inntekt');
  });

  it('says Registrer utgift when penger ut or nothing is chosen', () => {
    expect(submitLabel('ut', false)).toBe('Registrer utgift');
    expect(submitLabel(null, false)).toBe('Registrer utgift');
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
    expect(submittingLabel('ut', false)).toBe('Fører utgiften …');
    expect(submittingLabel(null, false)).toBe('Fører utgiften …');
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

    expect(receipt.title).toBe('Utgift registrert · Bilag 2026-0042');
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

describe('missingBilagWarning', () => {
  const catalogue = [
    { code: 'annen_kostnad', requires_bilag: true },
    { code: 'varekjop', requires_bilag: true },
    { code: 'bankgebyr', requires_bilag: false },
    { code: 'egenkapitalinnskudd', requires_bilag: false },
  ];

  it('requires a bilag and surfaces the AI warning for a text-only coffee purchase', () => {
    const result = missingBilagWarning({
      fileCount: 0,
      typeCodes: ['annen_kostnad'],
      catalogueTypes: catalogue,
      suggestion: {
        bilag_required: true,
        bilag_warning: 'Kaffekjøp på Starbucks krever kvittering etter bokføringsloven.',
      },
    });
    expect(result.required).toBe(true);
    expect(result.message).toBe('Kaffekjøp på Starbucks krever kvittering etter bokføringsloven.');
  });

  it('still blocks manual purchase entries without AI when no file is attached', () => {
    const result = missingBilagWarning({
      fileCount: 0,
      typeCodes: ['varekjop'],
      catalogueTypes: catalogue,
      suggestion: null,
    });
    expect(result.required).toBe(true);
    expect(result.message).toBe(DEFAULT_MISSING_BILAG_MESSAGE);
  });

  it('blocks composite vouchers if any line requires documentation', () => {
    const result = missingBilagWarning({
      fileCount: 0,
      typeCodes: ['bankgebyr', 'varekjop'],
      catalogueTypes: catalogue,
      suggestion: null,
    });
    expect(result.required).toBe(true);
  });

  it('allows exempt bank/equity types when AI did not raise a warning', () => {
    const result = missingBilagWarning({
      fileCount: 0,
      typeCodes: ['egenkapitalinnskudd'],
      catalogueTypes: catalogue,
      suggestion: { bilag_required: false, bilag_warning: null },
    });
    expect(result.required).toBe(false);
    expect(result.message).toBeNull();
  });

  it('respects an AI warning even if the user switched to an exempt category', () => {
    const result = missingBilagWarning({
      fileCount: 0,
      typeCodes: ['bankgebyr'],
      catalogueTypes: catalogue,
      suggestion: {
        bilag_required: true,
        bilag_warning: 'Dette ser ut som et vanlig kjøp som krever kvittering.',
      },
    });
    expect(result.required).toBe(true);
    expect(result.message).toBe('Dette ser ut som et vanlig kjøp som krever kvittering.');
  });

  it('never blocks when at least one document is attached', () => {
    const result = missingBilagWarning({
      fileCount: 1,
      typeCodes: ['annen_kostnad'],
      catalogueTypes: catalogue,
      suggestion: {
        bilag_required: true,
        bilag_warning: 'Mangler bilag.',
      },
    });
    expect(result.required).toBe(false);
    expect(result.message).toBeNull();
  });
});
