import { describe, expect, it } from 'vitest';

import {
  buildKidPreview,
  describeKidRule,
  effectiveKidLength,
  formatOcrSummaryBadge,
  hasCustomKidSettings,
  minKidLengthForFormat,
  mod10CheckDigit,
  mod11CheckDigit,
  ocrBankFormSpec,
  ocrBankGuide,
} from './kid';

describe('kid preview and OCR helpers', () => {
  it('computes MOD10 and MOD11 check digits matching Norwegian bank rules', () => {
    expect(mod10CheckDigit('000001')).toBe('8');
    expect(mod10CheckDigit('7992739871')).toBe('3');
    expect(mod11CheckDigit('123456')).toBe('0');
  });

  it('builds dato_faktura and faktura previews in variable and fixed lengths', () => {
    expect(
      buildKidPreview('5', {
        issueDate: '2026-11-30',
        format: 'dato_faktura',
        length: null,
        modulus: 'mod10',
      }),
    ).toBe('2026113056');

    const fixed12 = buildKidPreview('5', {
      issueDate: '2026-11-25',
      format: 'dato_faktura',
      length: 12,
      modulus: 'mod10',
    });
    expect(fixed12).toHaveLength(12);
    expect(fixed12.startsWith('20261125005')).toBe(true);

    const faktura10 = buildKidPreview('5', {
      issueDate: '2026-11-25',
      format: 'faktura',
      length: 10,
      modulus: 'mod10',
    });
    expect(faktura10).toHaveLength(10);
    expect(faktura10.startsWith('000000005')).toBe(true);

    const fakturaVar = buildKidPreview('5', {
      format: 'faktura',
      length: null,
      modulus: 'mod10',
    });
    expect(fakturaVar).toHaveLength(4);
    expect(fakturaVar.startsWith('005')).toBe(true);

    const mod11Fixed = buildKidPreview('42', {
      issueDate: '2026-11-25',
      format: 'faktura',
      length: 10,
      modulus: 'mod11',
    });
    expect(mod11Fixed).toHaveLength(10);
    expect(mod11CheckDigit(mod11Fixed.slice(0, -1))).toBe(mod11Fixed.slice(-1));

    const aar10 = buildKidPreview('5', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod10',
    });
    expect(aar10).toHaveLength(10);
    expect(aar10.startsWith('202600005')).toBe(true);

    // Yearly formatted invoice numbers avoid repeating the year prefix.
    const aarYearly = buildKidPreview('2026-0042', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod10',
    });
    expect(aarYearly).toHaveLength(10);
    expect(aarYearly.startsWith('202600042')).toBe(true);

    const aarVar = buildKidPreview('42', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: null,
      modulus: 'mod10',
    });
    expect(aarVar).toHaveLength(7);
    expect(aarVar.startsWith('202642')).toBe(true);

    // Variable-length MOD11 handles remainder-1 bases cleanly without collisions.
    for (const fmt of ['faktura', 'aar_faktura'] as const) {
      const seen = new Set<string>();
      for (let n = 1; n <= 120; n += 1) {
        const val = buildKidPreview(String(n), {
          issueDate: '2026-11-25',
          format: fmt,
          length: null,
          modulus: 'mod11',
        });
        expect(mod11CheckDigit(val.slice(0, -1))).toBe(val.slice(-1));
        seen.add(val);
      }
      expect(seen.size).toBe(120);
    }
  });

  it('enforces minimum fixed lengths per format and detects custom configs', () => {
    expect(minKidLengthForFormat('dato_faktura')).toBe(10);
    expect(minKidLengthForFormat('aar_faktura')).toBe(6);
    expect(minKidLengthForFormat('unik')).toBe(8);
    expect(minKidLengthForFormat('faktura')).toBe(4);
    expect(effectiveKidLength('unik', null)).toBe(10);
    expect(effectiveKidLength('unik', 12)).toBe(12);
    expect(effectiveKidLength('dato_faktura', null)).toBeNull();
    expect(hasCustomKidSettings({})).toBe(false);
    expect(
      hasCustomKidSettings({ ocr_kid_format: 'unik', ocr_kid_length: 10, ocr_kid_modulus: 'mod10' }),
    ).toBe(false);
    expect(
      hasCustomKidSettings({ ocr_kid_format: 'unik', ocr_kid_length: null, ocr_kid_modulus: 'mod10' }),
    ).toBe(false);
    expect(
      hasCustomKidSettings({ ocr_kid_format: 'unik', ocr_kid_length: 12, ocr_kid_modulus: 'mod10' }),
    ).toBe(true);
    expect(
      hasCustomKidSettings({
        ocr_kid_format: 'dato_faktura',
        ocr_kid_length: null,
        ocr_kid_modulus: 'mod10',
      }),
    ).toBe(true);
    expect(
      hasCustomKidSettings({
        ocr_kid_format: 'aar_faktura',
        ocr_kid_length: 10,
        ocr_kid_modulus: 'mod10',
      }),
    ).toBe(true);
  });

  it('builds unik non-pattern KID previews matching backend vectors and bank rules', () => {
    // Must match backend `kid.preview_for_next('5', date(2026,11,25))` (default 10-digit unik MOD10).
    const defaultVector = buildKidPreview('5', {
      issueDate: '2026-11-25',
      format: 'unik',
      length: null,
      modulus: 'mod10',
    });
    expect(defaultVector).toBe('5200546959');
    expect(defaultVector).toHaveLength(10);
    expect(mod10CheckDigit(defaultVector.slice(0, -1))).toBe(defaultVector.slice(-1));

    // Must match backend `kid.preview_for_next('5', date(2026,11,25), KidConfig('unik', 12, 'mod10'))`.
    const vector12 = buildKidPreview('5', {
      issueDate: '2026-11-25',
      format: 'unik',
      length: 12,
      modulus: 'mod10',
    });
    expect(vector12).toBe('911889004956');
    expect(vector12).toHaveLength(12);
    expect(mod10CheckDigit(vector12.slice(0, -1))).toBe(vector12.slice(-1));

    const mod11Sample = buildKidPreview('42', {
      issueDate: '2026-11-25',
      format: 'unik',
      length: 10,
      modulus: 'mod11',
    });
    expect(mod11Sample).toHaveLength(10);
    expect(mod11Sample.startsWith('0')).toBe(false);
    expect(mod11CheckDigit(mod11Sample.slice(0, -1))).toBe(mod11Sample.slice(-1));

    const unikSpec = ocrBankFormSpec({ format: 'unik', length: null, modulus: 'mod10' });
    expect(unikSpec.kidLengthsLabel).toContain('KID 1 lengde = 10');
    expect(unikSpec.warning).toBeNull();

    expect(describeKidRule({ format: 'unik', length: null, modulus: 'mod10' })).toContain(
      'unikt referansenummer uten mønster og kontrollsiffer (10 siffer, MOD10)',
    );
    expect(
      formatOcrSummaryBadge({
        ocr_kid_format: 'unik',
        ocr_kid_length: null,
        ocr_kid_modulus: 'mod10',
      }),
    ).toBe('OCR-avtale (KID · 10 siffer · MOD10)');
  });

  it('formats OCR badges, rule descriptions, and DNB bank setup guides without em dashes', () => {
    expect(
      formatOcrSummaryBadge({
        ocr_kid_format: 'dato_faktura',
        ocr_kid_length: 12,
        ocr_kid_modulus: 'mod10',
      }),
    ).toBe('OCR-avtale (KID · 12 siffer · MOD10)');

    expect(
      formatOcrSummaryBadge({
        ocr_kid_format: 'dato_faktura',
        ocr_kid_length: null,
        ocr_kid_modulus: 'mod11',
      }),
    ).toBe('OCR-avtale (KID · MOD11)');

    expect(
      describeKidRule({ format: 'faktura', length: 10, modulus: 'mod10' }),
    ).toContain('10 siffer, MOD10');
    expect(
      describeKidRule({ format: 'aar_faktura', length: 10, modulus: 'mod10' }),
    ).toContain('år, fakturanummer og kontrollsiffer (10 siffer, MOD10)');

    const varGuide = ocrBankGuide({ format: 'dato_faktura', length: null, modulus: 'mod10' });
    expect(varGuide.hint).toContain('10, 11 og 12');
    expect(varGuide.hint).not.toContain('—');
    expect(varGuide.warning).toBeNull();

    const yearSpec = ocrBankFormSpec({ format: 'aar_faktura', length: 10, modulus: 'mod10' });
    expect(yearSpec.modulusLabel).toBe('Modulus 10');
    expect(yearSpec.kidLengthsLabel).toContain('KID 1 lengde = 10');
    expect(yearSpec.warning).toBeNull();

    const fixed10Guide = ocrBankGuide({ format: 'dato_faktura', length: 10, modulus: 'mod10' });
    expect(fixed10Guide.hint).toContain('KID 1 lengde = 10');
    expect(fixed10Guide.warning).toContain('1–9');
    expect(fixed10Guide.warning).not.toContain('—');
  });
});
