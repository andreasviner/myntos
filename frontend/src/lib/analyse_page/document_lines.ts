/** The items on a document as boxes to correct, and back again. */

import type { AnalysisDocumentLine } from '../api';
import { decimalFrom, multipliesTo } from '../analyse_figures';
import { formatDecimalInput, formatPriceInput } from '../format';

export type Box = 'tekst' | 'antall' | 'enhet' | 'belop';

/** A line somebody adds. */
export const NEW_LINE: AnalysisDocumentLine = { tekst: '', belop: '', antall: null, enhet: null, enhetspris: null };

export function boxesOf(line: AnalysisDocumentLine): Record<Box, string> {
  return {
    tekst: line.tekst,
    antall: formatDecimalInput(line.antall),
    enhet: line.enhet ?? '',
    belop: formatPriceInput(line.belop),
  };
}

/**
 * The line as corrected, or the box that has to be filled in first.
 *
 * It starts from the stored line, since saving replaces that one whole: what
 * has no box is kept rather than lost. The unit price is the one such field
 * that a correction can make wrong. It stays when neither the quantity nor the
 * amount was touched (a discount may keep them from multiplying out on the
 * document itself), or when it goes with the new ones.
 */
export function lineFrom(stored: AnalysisDocumentLine, typed: Record<Box, string>): AnalysisDocumentLine | Box {
  const tekst = typed.tekst.trim();
  const belop = decimalFrom(typed.belop, 2);
  const antall = typed.antall.trim() === '' ? null : decimalFrom(typed.antall, 4);
  if (tekst === '') return 'tekst';
  if (belop === null) return 'belop';
  if (antall === null && typed.antall.trim() !== '') return 'antall';
  const shown = boxesOf(stored);
  const untouched = typed.antall === shown.antall && typed.belop === shown.belop;
  const keepsPrice = untouched || multipliesTo(antall, stored.enhetspris, belop);
  return {
    ...stored,
    tekst,
    belop,
    antall,
    enhet: typed.enhet.trim() || null,
    enhetspris: keepsPrice ? stored.enhetspris : null,
  };
}
