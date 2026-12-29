import { describe, expect, it } from 'vitest';

import {
  analyzeExistingKids,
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
  stripAlphanumericPrefix,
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

    // Custom alphanumeric prefixes (including prefixes containing digits like B2B-) are stripped
    // before building numeric KIDs, matching backend `kid._strip_alphanumeric_prefix`.
    expect(stripAlphanumericPrefix('INV-2026-0001')).toBe('2026-0001');
    expect(stripAlphanumericPrefix('B2B-1001')).toBe('1001');
    expect(stripAlphanumericPrefix('TEST-A2-2026-0005')).toBe('2026-0005');
    expect(
      buildKidPreview('B2B-1001', {
        issueDate: '2026-11-30',
        format: 'dato_faktura',
        length: null,
        modulus: 'mod10',
      }),
    ).toBe(
      buildKidPreview('1001', {
        issueDate: '2026-11-30',
        format: 'dato_faktura',
        length: null,
        modulus: 'mod10',
      }),
    );
    expect(
      buildKidPreview('INV-2026-0042', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: 10,
        modulus: 'mod10',
      }),
    ).toBe(aarYearly);
    expect(
      buildKidPreview('INV2026-0042', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: 10,
        modulus: 'mod10',
      }),
    ).toBe(aarYearly);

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
    expect(varGuide.hint).not.toContain('\u2014');
    expect(varGuide.warning).toBeNull();

    const yearSpec = ocrBankFormSpec({ format: 'aar_faktura', length: 10, modulus: 'mod10' });
    expect(yearSpec.modulusLabel).toBe('Modulus 10');
    expect(yearSpec.kidLengthsLabel).toContain('KID 1 lengde = 10');
    expect(yearSpec.warning).toBeNull();

    const fixed10Guide = ocrBankGuide({ format: 'dato_faktura', length: 10, modulus: 'mod10' });
    expect(fixed10Guide.hint).toContain('KID 1 lengde = 10');
    expect(fixed10Guide.warning).toContain('1–9');
    expect(fixed10Guide.warning).not.toContain('\u2014');
  });

  it('detects existing OCR KID length and modulus from pasted old KIDs', () => {
    // 8-digit MOD10 KID (e.g. from Fiken / another system).
    const base8 = '0001043';
    const kid8Mod10 = base8 + mod10CheckDigit(base8);
    expect(mod11CheckDigit(base8)).not.toBe(kid8Mod10.slice(-1));
    const res8 = analyzeExistingKids(kid8Mod10);
    expect(res8.status).toBe('matched');
    expect(res8.detectedModulus).toBe('mod10');
    expect(res8.suggested).toEqual({ format: 'unik', length: 8, modulus: 'mod10' });
    expect(res8.summary).toContain('8 siffer');
    expect(res8.summary).toContain('Modulus 10');
    expect(res8.summary).not.toContain('\u2014');

    // Short 7-digit MOD11 KID switches format from unik (min 8) to faktura (min 4).
    const base7 = '100421';
    const mod11Digit = mod11CheckDigit(base7);
    expect(mod11Digit).not.toBeNull();
    expect(mod10CheckDigit(base7)).not.toBe(mod11Digit);
    const kid7Mod11 = base7 + mod11Digit!;
    const res7 = analyzeExistingKids(kid7Mod11, 'unik');
    expect(res7.status).toBe('matched');
    expect(res7.detectedModulus).toBe('mod11');
    expect(res7.suggested).toEqual({ format: 'faktura', length: 7, modulus: 'mod11' });
    expect(res7.summary).toContain('7 siffer');
    expect(res7.summary).toContain('Modulus 11');
    expect(res7.summary).toContain('Kun fakturanummer');

    // Single KID whose check digit satisfies both MOD10 and MOD11 stays ambiguous
    // rather than guessing, and a second sample resolves it cleanly.
    const bothBase = '0001042';
    expect(mod10CheckDigit(bothBase)).toBe(mod11CheckDigit(bothBase));
    const bothKid = bothBase + mod10CheckDigit(bothBase);
    const ambig = analyzeExistingKids(bothKid);
    expect(ambig.status).toBe('ambiguous');
    expect(ambig.detectedModulus).toBeNull();
    expect(ambig.suggested).toBeNull();
    expect(ambig.summary).not.toContain('én');

    const resolved = analyzeExistingKids(`${bothKid} ${kid8Mod10}`);
    expect(resolved.status).toBe('matched');
    expect(resolved.detectedModulus).toBe('mod10');
    expect(resolved.lengths).toEqual([8]);

    // Invalid check digit is rejected clearly.
    const wrongDigit = String((Number(kid8Mod10.slice(-1)) + 3) % 10);
    const bad = analyzeExistingKids(base8 + wrongDigit);
    expect(bad.status).toBe('invalid');
    expect(bad.suggested).toBeNull();

    // Empty input resets cleanly.
    expect(analyzeExistingKids('   ').status).toBe('empty');
  });

  it('preserves years in non-hyphen prefixes, honors explicit prefix, and avoids aar_faktura unseparated collisions', () => {
    // Non-greedy stripping keeps the 4-digit year before `-seq` so yearly invoices never collide.
    expect(stripAlphanumericPrefix('INV2026-0001')).toBe('2026-0001');
    expect(stripAlphanumericPrefix('INV2027-0001')).toBe('2027-0001');
    expect(stripAlphanumericPrefix('B2B2026-0042')).toBe('2026-0042');
    expect(
      buildKidPreview('INV2026-0001', { format: 'faktura', length: null, modulus: 'mod10' }),
    ).not.toBe(
      buildKidPreview('INV2027-0001', { format: 'faktura', length: null, modulus: 'mod10' }),
    );
    expect(
      buildKidPreview('INV2026-0001', { format: 'faktura', length: 10, modulus: 'mod10' }),
    ).not.toBe(
      buildKidPreview('INV2027-0001', { format: 'faktura', length: 10, modulus: 'mod10' }),
    );

    // Explicit company prefix ending in a digit strips cleanly without leaking digits.
    expect(stripAlphanumericPrefix('B2B10001', 'B2B1')).toBe('0001');
    expect(stripAlphanumericPrefix('TEST-B2B10001', 'B2B1')).toBe('0001');
    expect(
      buildKidPreview('B2B10001', {
        issueDate: '2026-11-25',
        format: 'dato_faktura',
        length: null,
        modulus: 'mod10',
        prefix: 'B2B1',
      }),
    ).toBe(
      buildKidPreview('1', {
        issueDate: '2026-11-25',
        format: 'dato_faktura',
        length: null,
        modulus: 'mod10',
      }),
    );

    // Unseparated year_separator="" numbers (`20260001`, `F20260001`) strip the leading year
    // under `aar_faktura` instead of duplicating `2026` or colliding with `202660001`.
    const aarFixed1 = buildKidPreview('2026-0001', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod10',
    });
    expect(
      buildKidPreview('20260001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: 10,
        modulus: 'mod10',
      }),
    ).toBe(aarFixed1);
    expect(
      buildKidPreview('F20260001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: 10,
        modulus: 'mod10',
      }),
    ).toBe(aarFixed1);
    expect(
      buildKidPreview('20260001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: 10,
        modulus: 'mod10',
      }),
    ).not.toBe(
      buildKidPreview('202660001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: 10,
        modulus: 'mod10',
      }),
    );

    const aarVar1 = buildKidPreview('1', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: null,
      modulus: 'mod10',
    });
    expect(
      buildKidPreview('20260001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: null,
        modulus: 'mod10',
      }),
    ).toBe(aarVar1);
    expect(
      buildKidPreview('F20260001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: null,
        modulus: 'mod10',
      }),
    ).toBe(aarVar1);
    // Trims leading space left after stripping an explicit prefix before unseparated year digits.
    expect(
      buildKidPreview('INV 20260001', {
        issueDate: '2026-11-25',
        format: 'aar_faktura',
        length: null,
        modulus: 'mod10',
        prefix: 'INV',
      }),
    ).toBe(aarVar1);

    // Fixed-length MOD11 remainder-1 fallback uses '9' (not '1') to stay collision-free with
    // backend `_complete_mod11` across low/high invoice number pairs.
    const aarMod11Low = buildKidPreview('2026-0001', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod11',
    });
    const aarMod11High = buildKidPreview('2026-10001', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: 10,
      modulus: 'mod11',
    });
    expect(aarMod11Low).not.toBe(aarMod11High);
    expect(mod11CheckDigit(aarMod11Low.slice(0, -1))).toBe(aarMod11Low.slice(-1));

    const datoMod11Low = buildKidPreview('8', {
      issueDate: '2026-11-25',
      format: 'dato_faktura',
      length: 11,
      modulus: 'mod11',
    });
    const datoMod11High = buildKidPreview('18', {
      issueDate: '2026-11-25',
      format: 'dato_faktura',
      length: 11,
      modulus: 'mod11',
    });
    expect(datoMod11Low).not.toBe(datoMod11High);

    const fakturaMod11Low = buildKidPreview('6', {
      issueDate: '2026-11-25',
      format: 'faktura',
      length: 5,
      modulus: 'mod11',
    });
    const fakturaMod11High = buildKidPreview('1006', {
      issueDate: '2026-11-25',
      format: 'faktura',
      length: 5,
      modulus: 'mod11',
    });
    expect(fakturaMod11Low).not.toBe(fakturaMod11High);

    // Variable-length MOD11 at max length (24-digit base with remainder 1) must
    // match backend `_complete_mod11` rather than falling back to MOD10.
    const dato24 = buildKidPreview('1000000000000013', {
      issueDate: '2026-11-25',
      format: 'dato_faktura',
      length: null,
      modulus: 'mod11',
    });
    expect(dato24).toBe('2026112590000000000000133');
    expect(dato24).toHaveLength(25);
    expect(mod11CheckDigit(dato24.slice(0, -1))).toBe(dato24.slice(-1));

    const aar24 = buildKidPreview('10000000000000000008', {
      issueDate: '2026-11-25',
      format: 'aar_faktura',
      length: null,
      modulus: 'mod11',
    });
    expect(aar24).toBe('2026900000000000000000088');
    expect(aar24).toHaveLength(25);
    expect(mod11CheckDigit(aar24.slice(0, -1))).toBe(aar24.slice(-1));
  });

  it('rejects non-ASCII-digit input in check-digit helpers', () => {
    expect(() => mod10CheckDigit('123a')).toThrow(RangeError);
    expect(() => mod10CheckDigit('١٢٣')).toThrow(RangeError);
    expect(mod11CheckDigit('')).toBeNull();
    expect(mod11CheckDigit('123a')).toBeNull();
    expect(mod11CheckDigit('١٢٣')).toBeNull();
  });
});
