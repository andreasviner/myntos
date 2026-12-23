import { describe, expect, it } from 'vitest';
import {
  buildSafeLocalPreview,
  canShowCompactBookingCard,
  compactBookingTitle,
} from './compact_card';

describe('canShowCompactBookingCard', () => {
  it('returns true for a complete new single-line suggestion', () => {
    expect(
      canShowCompactBookingCard({
        isEditingExisting: false,
        isSplitting: false,
        userOpenedEditor: false,
        direction: 'ut',
        typeCode: 'reklame',
        occurredOn: '2026-11-13',
        grossAmount: '2236.00',
      }),
    ).toBe(true);
  });

  it('returns false when editing an existing voucher, splitting, or editor was manually opened', () => {
    const base = {
      isEditingExisting: false,
      isSplitting: false,
      userOpenedEditor: false,
      direction: 'ut' as const,
      typeCode: 'reklame',
      occurredOn: '2026-11-13',
      grossAmount: '2236.00',
    };
    expect(canShowCompactBookingCard({ ...base, isEditingExisting: true })).toBe(false);
    expect(canShowCompactBookingCard({ ...base, isSplitting: true })).toBe(false);
    expect(canShowCompactBookingCard({ ...base, userOpenedEditor: true })).toBe(false);
  });

  it('returns false when required booking fields are missing or invalid', () => {
    const base = {
      isEditingExisting: false,
      isSplitting: false,
      userOpenedEditor: false,
      direction: 'ut' as const,
      typeCode: 'reklame',
      occurredOn: '2026-11-13',
      grossAmount: '2236.00',
    };
    expect(canShowCompactBookingCard({ ...base, direction: null })).toBe(false);
    expect(canShowCompactBookingCard({ ...base, typeCode: '' })).toBe(false);
    expect(canShowCompactBookingCard({ ...base, grossAmount: '' })).toBe(false);
    expect(canShowCompactBookingCard({ ...base, grossAmount: '0' })).toBe(false);
  });

  it('allows compact card for complete AI-proposed composite vouchers and rejects incomplete ones', () => {
    const base = {
      isEditingExisting: false,
      isSplitting: true,
      userOpenedEditor: false,
      direction: null,
      typeCode: '',
      occurredOn: '2026-11-13',
      grossAmount: '',
    };
    expect(
      canShowCompactBookingCard({
        ...base,
        composite: {
          lineCount: 2,
          allComplete: true,
          netDirection: 'ut',
          netAmount: '1124.00',
        },
      }),
    ).toBe(true);
    expect(
      canShowCompactBookingCard({
        ...base,
        composite: {
          lineCount: 2,
          allComplete: false,
          netDirection: 'ut',
          netAmount: '1124.00',
        },
      }),
    ).toBe(false);
    expect(
      canShowCompactBookingCard({
        ...base,
        composite: {
          lineCount: 2,
          allComplete: true,
          netDirection: null,
          netAmount: '0.00',
        },
      }),
    ).toBe(false);
    expect(
      canShowCompactBookingCard({
        ...base,
        isEditingExisting: true,
        composite: {
          lineCount: 2,
          allComplete: true,
          netDirection: 'ut',
          netAmount: '1124.00',
        },
      }),
    ).toBe(false);
  });
});

describe('compactBookingTitle', () => {
  it('prefers counterparty name, then description, then category label', () => {
    expect(compactBookingTitle('HubSpot', 'Annonse', 'Reklamekostnad')).toBe('HubSpot');
    expect(compactBookingTitle('', 'Skjerm til kontoret', 'Kontorutstyr')).toBe(
      'Skjerm til kontoret',
    );
    expect(compactBookingTitle('', '', 'Kontorutstyr')).toBe('Kontorutstyr');
  });
});

describe('buildSafeLocalPreview', () => {
  it('refuses crafted .pdf files with HTML or SVG MIME types', () => {
    const htmlAsPdf = new File(['<script>alert(1)</script>'], 'faktura.pdf', {
      type: 'text/html',
    });
    const svgAsPdf = new File(['<svg onload="alert(1)"/>'], 'kvittering.pdf', {
      type: 'image/svg+xml',
    });
    expect(buildSafeLocalPreview(htmlAsPdf)).toBeNull();
    expect(buildSafeLocalPreview(svgAsPdf)).toBeNull();
  });

  it('refuses SVG and non-raster image or document types', () => {
    const svg = new File(['<svg xmlns="http://www.w3.org/2000/svg"/>'], 'logo.svg', {
      type: 'image/svg+xml',
    });
    const html = new File(['<html><body>hi</body></html>'], 'doc.html', {
      type: 'text/html',
    });
    const unknown = new File(['plain'], 'notes.txt', { type: 'text/plain' });
    expect(buildSafeLocalPreview(svg)).toBeNull();
    expect(buildSafeLocalPreview(html)).toBeNull();
    expect(buildSafeLocalPreview(unknown)).toBeNull();
  });

  it('creates type-pinned application/pdf blobs for valid PDFs and extension-only PDFs', () => {
    const pdf = new File(['%PDF-1.7'], 'faktura.pdf', { type: 'application/pdf' });
    const extOnlyPdf = new File(['%PDF-1.7'], 'FAKTURA.PDF', { type: '' });

    const res1 = buildSafeLocalPreview(pdf);
    expect(res1?.kind).toBe('pdf');
    expect(res1?.blob.type).toBe('application/pdf');

    const res2 = buildSafeLocalPreview(extOnlyPdf);
    expect(res2?.kind).toBe('pdf');
    expect(res2?.blob.type).toBe('application/pdf');
  });

  it('creates raster image preview blobs only for allowlisted raster MIME types', () => {
    for (const mime of [
      'image/png',
      'image/jpeg',
      'image/webp',
      'image/gif',
      'image/heic',
      'image/heif',
    ]) {
      const img = new File([new Uint8Array([1, 2, 3])], 'kvittering', { type: mime });
      const res = buildSafeLocalPreview(img);
      expect(res?.kind).toBe('image');
      expect(res?.blob.type).toBe(mime);
    }
  });
});
