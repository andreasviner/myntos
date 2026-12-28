import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AnalysisDocumentLine } from '../api';
import { boxesOf, lineFrom, NEW_LINE, type Box } from './document_lines';

afterEach(() => vi.unstubAllGlobals());

// As the database gives them: every decimal the column has.
const PAPER: AnalysisDocumentLine = {
  tekst: 'Kopipapir A4',
  belop: '1250.50',
  antall: '2.5000',
  enhet: 'pk',
  enhetspris: '500.2000',
};
/** A discount on the line itself: the unit price is right, and does not multiply out. */
const DISCOUNTED: AnalysisDocumentLine = { ...PAPER, belop: '900.00', antall: '10.0000', enhetspris: '100.0000' };
const FREIGHT: AnalysisDocumentLine = { tekst: 'Frakt', belop: '-99.00', antall: null, enhet: null, enhetspris: null };

const corrected = (stored: AnalysisDocumentLine, typed: Partial<Record<Box, string>>): AnalysisDocumentLine => {
  const line = lineFrom(stored, { ...boxesOf(stored), ...typed });
  if (typeof line === 'string') throw new Error(`the box ${line} was refused`);
  return line;
};

/** With numbers as numbers: «2.5000» and «2.5» are the same quantity. */
const plain = (line: AnalysisDocumentLine): object => ({
  ...line,
  belop: Number(line.belop),
  antall: line.antall === null ? null : Number(line.antall),
});

describe('a line nobody touched', () => {
  it.each(['nb', 'en'])('is sent back as it came (%s)', (lang) => {
    vi.stubGlobal('document', { documentElement: { dataset: { lang } } });
    for (const line of [PAPER, DISCOUNTED, FREIGHT]) expect(plain(corrected(line, {}))).toEqual(plain(line));
  });

  it('keeps a field the panel knows nothing about', () => {
    const line = { ...PAPER, varenummer: '4711' };
    expect(corrected(line, { tekst: 'Papir' })).toMatchObject({ tekst: 'Papir', varenummer: '4711' });
  });
});

describe('the unit price', () => {
  it('stays when only the words were wrong', () => {
    expect(corrected(DISCOUNTED, { tekst: 'Papir A3', enhet: 'eske' }).enhetspris).toBe('100.0000');
  });

  it('goes when it no longer fits what was corrected', () => {
    expect(corrected(PAPER, { antall: '3' }).enhetspris).toBeNull();
    expect(corrected(PAPER, { belop: '1 250,00' }).enhetspris).toBeNull();
    expect(corrected(PAPER, { antall: '' }).enhetspris).toBeNull();
    expect(corrected(DISCOUNTED, { belop: '800' }).enhetspris).toBeNull();
  });

  it('stays when the correction is what makes it fit', () => {
    expect(corrected(DISCOUNTED, { belop: '1 000,00' })).toMatchObject({ belop: '1000.00', enhetspris: '100.0000' });
    expect(corrected({ ...PAPER, antall: '3' }, { antall: '2,5' }).enhetspris).toBe('500.2000');
  });
});

describe('lineFrom', () => {
  it('says which box has to be filled in', () => {
    const typed = boxesOf(NEW_LINE);
    expect(lineFrom(NEW_LINE, typed)).toBe('tekst');
    expect(lineFrom(NEW_LINE, { ...typed, tekst: 'Papir' })).toBe('belop');
    expect(lineFrom(NEW_LINE, { ...typed, tekst: 'Papir', belop: '100', antall: 'mange' })).toBe('antall');
    expect(lineFrom(NEW_LINE, { ...typed, tekst: 'Papir', belop: '100' })).toEqual({ ...NEW_LINE, tekst: 'Papir', belop: '100' });
  });
});
