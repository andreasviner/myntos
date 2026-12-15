import { describe, expect, it } from 'vitest';
import {
  DEFAULT_PDF_STYLE,
  PDF_STYLE_VALUES,
  normalizePdfStyle,
  pdfStyleLabel,
} from './pdfstyle';

describe('pdfstyle helpers', () => {
  it('accepts all five supported styles and falls back to standard for unknown values', () => {
    for (const style of PDF_STYLE_VALUES) {
      expect(normalizePdfStyle(style)).toBe(style);
    }
    expect(normalizePdfStyle(null)).toBe(DEFAULT_PDF_STYLE);
    expect(normalizePdfStyle(undefined)).toBe(DEFAULT_PDF_STYLE);
    expect(normalizePdfStyle('neon')).toBe(DEFAULT_PDF_STYLE);
  });

  it('returns Norwegian labels for every style preset', () => {
    expect(pdfStyleLabel('standard')).toBe('Standard');
    expect(pdfStyleLabel('moderne')).toBe('Moderne');
    expect(pdfStyleLabel('klassisk')).toBe('Klassisk');
    expect(pdfStyleLabel('minimalistisk')).toBe('Minimalistisk');
    expect(pdfStyleLabel('kontrast')).toBe('Kontrast');
  });
});
